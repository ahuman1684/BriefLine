"""Run trace for the staged pipeline: what each stage did, how long it took, what it found.

The web app polls this while a job runs (live loading screen), and the brief keeps it as an audit of
how every row was reached. Each stage is one narrow job: code where code can do it, one focused model
call where it cannot, with a code check after every model call.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

REVISE_STAGES = [
    ("read", "Read the artwork", "Vector text, fonts, layers and dieline panels (OCR or vision for images)"),
    ("sheet", "Read the content sheet", "Approved product data, any layout"),
    ("category", "Recognise the product type", "Picks the rule pack: food, cosmetics, pharma, supplements, household, general"),
    ("plan", "Split the request into asks", "One focused model call: atomic asks with verbatim quotes"),
    ("extract", "Turn the asks into precise changes", "Typed changes with old and new values; quotes checked against the request"),
    ("coverage", "Check every ask is covered", "Code audit; a targeted call repairs any ask left out"),
    ("ground", "Link changes to printed elements", "Search finds candidates, the model only picks among them"),
    ("rules", "Trace knock-on changes", "Rule engine with citations: quantities, codes, claims, every panel"),
    ("critics", "Independent reviews", "Regulatory critic and consistency critic, each with its own brief"),
    ("judge", "Judge the AI suggestions", "A separate call keeps only suggestions backed by the artwork"),
    ("fit", "Measure fit on the artwork", "Dry-run of every edit in the pack's own fonts"),
    ("guidance", "Write designer instructions", "Typography, placement and checks for each row"),
]
VALIDATE_STAGES = [
    ("read", "Read the artwork", "Vector text, fonts, layers and dieline panels (OCR or vision for images)"),
    ("sheet", "Read the approved content", "Approved product data, any layout"),
    ("category", "Recognise the product type", "Picks the rule pack and conditional rules"),
    ("checks", "Run the rule pack", "Required statements, arithmetic, codes, claims"),
    ("cv", "Measure the print", "Barcode decoded from bars, type size, contrast"),
    ("report", "Write the launch check", "Findings marked on the proof"),
]


class Trace:
    def __init__(self, mode: str = "revise", client=None, on_event: Optional[Callable[[dict], None]] = None):
        self.mode = mode
        self.client = client
        self.on_event = on_event
        self.lock = threading.Lock()
        stages = REVISE_STAGES if mode == "revise" else VALIDATE_STAGES
        self.stages = {k: {"id": k, "title": t, "about": a, "status": "pending", "summary": "", "items": [], "ms": 0,
                           "calls": 0, "tokens": 0} for k, t, a in stages}
        self.order = [k for k, _, _ in stages]
        self.feed: list[dict] = []  # short live findings for the loading screen
        self._t0: dict[str, float] = {}
        self._log0: dict[str, int] = {}
        self.started = time.time()
        self.status = "running"
        self.error = ""

    # ------------------------------------------------------------------ stage lifecycle
    def start(self, stage: str, summary: str = ""):
        with self.lock:
            s = self.stages.setdefault(stage, {"id": stage, "title": stage, "about": "", "status": "pending", "summary": "",
                                               "items": [], "ms": 0, "calls": 0, "tokens": 0})
            s["status"], s["summary"] = "running", summary
            self._current = stage
            self._t0[stage] = time.time()
            self._log0[stage] = len(self.client.log) if self.client else 0
        self._emit()

    def done(self, stage: str, summary: str, items: list[str] | None = None, status: str = "done"):
        with self.lock:
            s = self.stages[stage]
            s["status"], s["summary"] = status, summary
            if items is not None:
                s["items"] = [str(x) for x in items][:12]
            s["ms"] = int((time.time() - self._t0.get(stage, time.time())) * 1000)
            fell_back = []
            if self.client:
                new = self.client.log[self._log0.get(stage, len(self.client.log)):]
                s["calls"] = len(new)
                s["tokens"] = sum((x.get("input_tokens") or 0) + (x.get("output_tokens") or 0) for x in new)
                fell_back = [x for x in new if "fallback" in (x.get("note") or "") and x.get("provider") != "mock"]
        for x in fell_back:  # honest about degraded answers: the user sees it while it runs
            self.note(f"AI call “{x['task']}” was rate-limited or failed; a rule-based fallback was used", "warn")
        self._emit()

    def skip(self, stage: str, why: str):
        with self.lock:
            if stage in self.stages:
                self.stages[stage].update(status="skipped", summary=why)
        self._emit()

    def note(self, text: str, kind: str = "info"):
        """A live finding for the feed ("Matched “honey” → Ingredient list · Back panel")."""
        with self.lock:
            self.feed.append({"t": round(time.time() - self.started, 1), "text": text, "kind": kind,
                              "stage": getattr(self, "_current", "")})
            self.feed = self.feed[-40:]
        self._emit()

    def finish(self, error: str = ""):
        self.status = "error" if error else "done"
        self.error = error
        self._emit()

    # ------------------------------------------------------------------ views
    def snapshot(self) -> dict:
        with self.lock:
            log = self.client.log if self.client else []
            return {"mode": self.mode, "status": self.status, "error": self.error,
                    "elapsed": round(time.time() - self.started, 1),
                    "stages": [dict(self.stages[k]) for k in self.order if k in self.stages],
                    "feed": list(self.feed), "calls": len(log),
                    "tokens": sum((x.get("input_tokens") or 0) + (x.get("output_tokens") or 0) for x in log)}

    def _emit(self):
        if self.on_event:
            try:
                self.on_event(self.snapshot())
            except Exception:
                pass


class NullTrace(Trace):
    """Used when nobody is watching (tests, eval)."""

    def __init__(self, client=None):
        super().__init__("revise", client)
