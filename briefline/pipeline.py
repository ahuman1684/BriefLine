"""End-to-end orchestration: read inputs, ask the LLM, run the rules, assemble the brief."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import categories as cats
from .brief import rules
from .brief.ai_review import ai_impacts, ai_rows, locate_marks
from .brief.email import extract_changes
from .checks.calc import run_checks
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

    # ------------------------------------------------------------------ steps
    def load(self, use_vision: bool = True):
        self.art = read_artwork(self.artwork_path)
        if self.art.raster and use_vision:
            from .ingest.vision_ocr import can_read_images, read_lines
            if can_read_images(self.client):
                import pymupdf
                page = pymupdf.open(self.artwork_path)[0]
                lines = read_lines(page.get_pixmap(dpi=150).tobytes("png"), page.rect.width, page.rect.height, self.client)
                if len(lines) >= 3:
                    self.art = read_artwork(self.artwork_path, vision_lines=lines)
                    self.reader = "vision"
        self.reader = getattr(self, "reader", "ocr" if self.art.raster else "vector")
        self.sheet = read_sheet(self.sheet_path) if self.sheet_path else None
        self.set_category(self.category)
        if use_vision and self.client.provider != "groq":  # Groq's free tier has no image models
            png = render_png(self.artwork_path, dpi=VISION_DPI)
            marks = locate_marks(self.art, self.sheet, self.client, png, VISION_DPI)
            for i, m in enumerate(marks, 1):
                m.id = f"M{i:02d}"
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
        self.changes, self.ambiguities = extract_changes(self.email, self.client)
        if use_ai_review:
            base = rules.build_brief(self.changes, self.art, self.sheet, self.answers)
            self.ai_impacts, self.ai_notes = ai_impacts(self.changes, self.art, self.sheet, base.rows, self.email, self.client,
                                                        category=self.category)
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
        answers: dict | None = None, category: str = "auto") -> tuple[Session, BriefResult]:
    s = Session(artwork_path, sheet_path, email, client or LLMClient(), answers=answers or {}, category=category)
    s.load().analyse()
    return s, s.brief()
