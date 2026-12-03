"""End-to-end orchestration: read inputs, ask the LLM, run the rules, assemble the brief."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from . import categories as cats
from .brief import rules
from .brief.ai_review import ai_impacts, ai_rows, locate_marks
from .brief.email import extract_changes
from .brief.stages import coverage, ground, judge, plan_asks, repair, checklist
from .checks.calc import run_checks
from .harness import NullTrace, Trace
from .llm.prompts import CONSISTENCY_SYSTEM
from .ingest.artwork import read_artwork, render_png
from .ingest.sheet import read_sheet
from .llm.client import LLMClient
from .models import Artwork, BriefResult, ContentSheet, RequestedChange

VISION_DPI = 40


@dataclass
class Session:
    artwork_path: str
    sheet_path: str | None
    email: str
    client: LLMClient
    art: Artwork | None = None
    sheet: ContentSheet | None = None
    changes: list[RequestedChange] = field(default_factory=list)
    ambiguities: list[str] = field(default_factory=list)
    ai_impacts: list[dict] = field(default_factory=list)
    ai_notes: list[str] = field(default_factory=list)
    answers: dict[str, str] = field(default_factory=dict)
    decisions: dict[str, dict] = field(default_factory=dict)  # row id -> {status, new}
    category: str = "auto"  # auto | food | cosmetics | pharma | general
    category_evidence: list[str] = field(default_factory=list)
    trace: Trace | None = None
    asks: list[dict] = field(default_factory=list)
    links: list[dict] = field(default_factory=list)
    judged_out: list[dict] = field(default_factory=list)
    harness: str = field(default_factory=lambda: os.getenv("BRIEFLINE_HARNESS", "staged"))  # staged | single

    def __post_init__(self):
        if self.trace is None:
            self.trace = NullTrace(self.client)

    # ------------------------------------------------------------------ steps
    def load(self, use_vision: bool = True):
        T = self.trace
        T.start("read", "Reading text, fonts and layers")
        self.art = read_artwork(self.artwork_path)
        if self.art.raster and use_vision:
            from .ingest.vision_ocr import can_read_images, read_lines
            if can_read_images(self.client):
                import pymupdf
                T.note("Image artwork: asking the vision model to read every line")
                page = pymupdf.open(self.artwork_path)[0]
                lines = read_lines(page.get_pixmap(dpi=150).tobytes("png"), page.rect.width, page.rect.height, self.client)
                if len(lines) >= 3:
                    self.art = read_artwork(self.artwork_path, vision_lines=lines)
                    self.reader = "vision"
        self.reader = getattr(self, "reader", "ocr" if self.art.raster else "vector")
        vis = [e for e in self.art.elements if not e.hidden]
        hidden = len(self.art.elements) - len(vis)
        main = [p for p in self.art.panels if p.row == "main" and not p.name.startswith("Glue")]
        T.done("read", f"{len(vis)} printed elements on {len(main)} panels ({self.reader})" + (f", {hidden} hidden" if hidden else ""),
               [f"{p.name}" for p in main])
        for e in vis:
            if e.kind in ("net_weight", "ingredients", "ndc", "nfp", "warning", "spec_field", "active_ingredient") and len(T.feed) < 8:
                T.note(f"Found {e.kind.replace('_', ' ')}: “{e.text[:50]}” · {e.panel.split(' (')[0]}")
        T.start("sheet", "Reading the content sheet")
        self.sheet = read_sheet(self.sheet_path) if self.sheet_path else None
        if self.sheet:
            T.done("sheet", f"{len(self.sheet.fields)} fields read", [f"{f.label}: {f.value[:40]}" for f in self.sheet.fields[:8]])
        else:
            T.skip("sheet", "No content sheet given")
        T.start("category", "Matching the pack against the rule packs")
        self.set_category(self.category)
        cat = cats.get(self.category)
        T.done("category", f"{cat.label} ({self.category_source})", self.category_evidence)
        T.note(f"Rule pack: {cat.label}", "good")
        if use_vision and self.client.provider != "groq":  # Groq's free tier has no image models
            png = render_png(self.artwork_path, dpi=VISION_DPI)
            marks = locate_marks(self.art, self.sheet, self.client, png, VISION_DPI)
            for i, m in enumerate(marks, 1):
                m.id = f"M{i:02d}"
                T.note(f"Vision located the {m.text} mark · {m.panel.split(' (')[0]}")
            self.art.elements.extend(marks)
        return self

    def set_category(self, key: str):
        """Pick the rulebook: the user's choice, or detection from the pack and the content sheet."""
        if key in cats.CATEGORIES:
            self.category, self.category_source = key, "chosen"
            self.category_evidence = ["Chosen by the user"]
        else:
            self.category, self.category_evidence = cats.detect(self.art, self.sheet)
            self.category_source = "detected"
        self.art.category = self.category

    def analyse(self, use_ai_review: bool = True):
        T = self.trace
        staged = self.harness != "single"
        asks_text = ""
        if staged:
            T.start("plan", "Splitting the request into atomic asks")
            self.asks, ctx = plan_asks(self.email, self.client)
            asks_text = checklist(self.asks)
            T.done("plan", f"{len(self.asks)} asks", [f"[{a['kind']}] {a['quote'][:90]}" for a in self.asks])
            for a in self.asks[:6]:
                T.note(f"Ask: {a['summary'][:80] or a['quote'][:80]}")
        else:
            T.skip("plan", "Single-call mode")
        T.start("extract", "Typing each change with old and new values")
        self.changes, self.ambiguities = extract_changes(self.email, self.client, asks_text)
        T.done("extract", f"{len(self.changes)} changes, {sum(c.quote_verified for c in self.changes)} quotes found in the request",
               [f"{c.type}: {c.old_text[:30] or '—'} → {c.new_text[:40] or '(remove)'}" for c in self.changes])
        if staged and self.asks:
            T.start("coverage", "Auditing that every ask became a change")
            covered, missing = coverage(self.asks, self.changes)
            fixed = []
            if missing:
                T.note(f"{len(missing)} ask(s) not covered yet: running a focused extraction for each", "warn")
                fixed = repair(missing, self.email, self.client, len(self.changes) + 1)
                self.changes += fixed
                covered, missing = coverage(self.asks, self.changes)
            T.done("coverage", f"{len(covered)}/{len(self.asks)} asks covered" + (f", {len(fixed)} repaired" if fixed else ""),
                   [f"✗ {a['quote'][:80]}" for a in missing] + [f"✓ {a['quote'][:60]} → {', '.join(h)}" for a, h in covered],
                   status="warn" if missing else "done")
            self.uncovered = missing
            T.start("ground", "Linking each change to the element it edits")
            self.links = ground(self.changes, self.art, self.client, self.email)
            T.done("ground", f"{len(self.links)} changes linked ({sum(1 for l in self.links if l['by'] == 'model')} by model choice)",
                   [f"{l['change']} → {l['element']} “{l['text'][:40]}” ({l['by']})" for l in self.links])
            for l in self.links[:6]:
                T.note(f"Linked {l['change']} → “{l['text'][:40]}” · {l['panel'].split(' (')[0]}")
        else:
            T.skip("coverage", "Single-call mode")
            T.skip("ground", "Single-call mode")
        T.start("rules", "Running the rule engine")
        base = rules.build_brief(self.changes, self.art, self.sheet, self.answers)
        req = sum(1 for r in base.rows if r.origin == "requested")
        T.done("rules", f"{len(base.rows)} rows ({req} requested, {len(base.rows) - req} knock-on), {len(base.questions)} questions",
               [f"{r.element}: {r.new[:60]}" for r in base.rows if r.origin != "requested"][:10])
        for r in [r for r in base.rows if r.origin == "knock_on"][:5]:
            T.note(f"Knock-on: {r.element} ({r.source_ref[:40]})", "good")
        if use_ai_review:
            T.start("critics", "Regulatory critic, then consistency critic")
            a1, n1 = ai_impacts(self.changes, self.art, self.sheet, base.rows, self.email, self.client, category=self.category)
            a2, n2 = [], []
            if staged:
                a2, n2 = ai_impacts(self.changes, self.art, self.sheet, base.rows, self.email, self.client, category=self.category,
                                    system=CONSISTENCY_SYSTEM, task="impact_consistency", prior=a1)
            T.done("critics", f"{len(a1)} regulatory + {len(a2)} consistency suggestions",
                   [f"{x.get('element', '')}: {str(x.get('new') or x.get('question'))[:60]}" for x in a1 + a2])
            impacts = a1 + a2
            if staged and impacts:
                T.start("judge", f"Reviewing {len(impacts)} suggestions against the artwork")
                impacts, self.judged_out = judge(impacts, self.changes, self.art, self.client, self.email)
                T.done("judge", f"kept {len(impacts)}, dropped {len(self.judged_out)}",
                       [f"✗ {x.get('element', '')}: {x.get('judge', '')[:80]}" for x in self.judged_out]
                       + [f"✓ {x.get('element', '')}" for x in impacts])
            else:
                T.skip("judge", "No AI suggestions to judge" if staged else "Single-call mode")
            self.ai_impacts, self.ai_notes = impacts, n1 + n2
        else:
            T.skip("critics", "AI review off")
            T.skip("judge", "AI review off")
        return self

    def brief(self) -> BriefResult:
        b = rules.build_brief(self.changes, self.art, self.sheet, self.answers)
        extra_rows, extra_qs = ai_rows(self.ai_impacts, self.art, len(b.rows) + 1, self.answers)
        rows = b.rows + extra_rows
        questions = b.questions + extra_qs
        for i, q in enumerate(questions, 1):
            q.id = f"Q{i}"
        for r in rows:
            dec = self.decisions.get(r.id)
            if dec and dec.get("fingerprint") == _fp(r):
                r.status = dec["status"]
                if dec.get("new") is not None and dec["status"] == "edited":
                    r.new = dec["new"]
            elif r.status == "pending" and r.origin != "ai_suggestion" and r.confidence == "high":
                pass
        keep = rules.keep_list(self.art, rows, b.near_miss)
        findings = run_checks(self.art, self.sheet)
        return BriefResult(email=self.email, changes=self.changes, rows=rows, questions=questions, keep=keep,
                           findings=findings, ai_notes=self.ambiguities + self.ai_notes, llm_log=list(self.client.log),
                           category=self.category, category_label=cats.get(self.category).label,
                           category_evidence=self.category_evidence, category_source=getattr(self, "category_source", ""))

    def decide(self, row, status: str, new: str | None = None):
        self.decisions[row.id] = {"status": status, "new": new, "fingerprint": _fp(row)}


def _fp(r) -> str:
    return f"{r.element}|{r.current}|{r.rule_id}|{r.change_id}"


def run(artwork_path: str, sheet_path: str | None, email: str, client: LLMClient | None = None,
        answers: dict | None = None, category: str = "auto", harness: str | None = None) -> tuple[Session, BriefResult]:
    s = Session(artwork_path, sheet_path, email, client or LLMClient(), answers=answers or {}, category=category)
    if harness:
        s.harness = harness
    s.load().analyse()
    return s, s.brief()
