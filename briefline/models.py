"""Shared data models for BriefLine."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

BBox = tuple[float, float, float, float]


class Line(BaseModel):
    text: str
    bbox: BBox
    origin_y: float  # baseline
    font: str
    size: float
    color: int
    spans: list[tuple[str, str]] = Field(default_factory=list)  # (text, font) runs in reading order


class Element(BaseModel):
    """A piece of printed content on the artwork (a text block, a badge, a barcode...)."""

    id: str
    kind: str  # ingredients, allergen, dietary, net_weight, nfp, copy, claim_badge, barcode, ...
    text: str
    panel: str
    zone: str
    bbox: BBox
    font: str = ""
    size: float = 0.0
    color: int = 0
    lines: list[Line] = Field(default_factory=list)
    hidden: bool = False
    align: Literal["left", "center", "right", "justify"] = "left"

    @property
    def location(self) -> str:
        return f"{self.panel}, {self.zone}"


class Panel(BaseModel):
    name: str
    bbox: BBox
    row: Literal["top", "main", "bottom", "side"] = "main"


class Artwork(BaseModel):
    path: str
    width: float
    height: float
    panels: list[Panel]
    elements: list[Element]
    raster: bool = False  # True when the artwork is an image (text read by OCR, edits are patches)
    category: str = ""  # food | cosmetics | pharma | general (see categories.py); "" = detect

    def by_id(self, eid: str) -> Optional[Element]:
        return next((e for e in self.elements if e.id == eid), None)

    def of_kind(self, kind: str) -> list[Element]:
        return [e for e in self.elements if e.kind == kind and not e.hidden]


class SheetField(BaseModel):
    sheet: str
    cell: str
    label: str
    value: str
    note: str = ""


class ContentSheet(BaseModel):
    path: str
    fields: list[SheetField]

    def get(self, label: str) -> Optional[SheetField]:
        lab = label.lower()
        return next((f for f in self.fields if f.label.lower() == lab), None)

    def find(self, needle: str) -> list[SheetField]:
        n = needle.lower()
        return [f for f in self.fields if n in f.value.lower()]


ChangeType = Literal[
    "net_quantity",
    "ingredient_replace",
    "ingredient_remove",
    "ingredient_add",
    "copy_replace",
    "copy_remove",
    "copy_add",
    "barcode",
    "claim_change",
    "nutrition_change",
    "other",
]


class RequestedChange(BaseModel):
    id: str
    type: ChangeType
    old_text: str = ""
    new_text: str = ""
    quote: str = ""
    details: str = ""
    quote_verified: bool = False
    source: str = "email"  # email | ai | backstop | repair
    target_id: str = ""  # printed element this change edits, when grounding resolved it


class BriefRow(BaseModel):
    id: str
    element: str
    current: str
    new: str
    location: str
    reason: str
    source_kind: Literal["email", "rule", "user", "ai", "artwork"]
    source_ref: str
    origin: Literal["requested", "knock_on", "ai_suggestion"] = "requested"
    rule_id: str = ""
    element_ids: list[str] = Field(default_factory=list)
    change_id: str = ""
    apply_mode: Literal[
        "replace_text", "replace_in_paragraph", "clear_area", "note_only", "sheet_only"
    ] = "note_only"
    apply_params: dict = Field(default_factory=dict)
    confidence: Literal["high", "medium", "low"] = "high"
    status: Literal["pending", "accepted", "edited", "rejected"] = "pending"
    blocking: bool = False
    applied: str = ""  # exact_font | stand_in_font | marked_only | sheet_updated | skipped | failed
    apply_note: str = ""
    verified: str = ""  # verified | needs_designer | failed | n/a
    verify_note: str = ""


class Question(BaseModel):
    id: str
    kind: Literal["missing", "conflict", "confirm"]
    text: str
    evidence: str = ""
    options: list[str] = Field(default_factory=list)
    recommended: str = ""
    answer: str = ""
    affects: list[str] = Field(default_factory=list)  # brief row ids
    key: str = ""  # machine key used by the rules to read the answer


class Finding(BaseModel):
    id: str
    check: str
    status: Literal["fail", "review", "pass"]
    message: str
    evidence: str = ""
    expected: str = ""
    found: str = ""
    cite: str = ""
    element_ids: list[str] = Field(default_factory=list)


class KeepItem(BaseModel):
    element: str
    text: str
    location: str
    note: str = ""


class BriefResult(BaseModel):
    email: str
    changes: list[RequestedChange]
    rows: list[BriefRow]
    questions: list[Question]
    keep: list[KeepItem]
    findings: list[Finding]
    ai_notes: list[str] = Field(default_factory=list)
    llm_log: list[dict] = Field(default_factory=list)
    category: str = ""
    category_label: str = ""
    category_evidence: list[str] = Field(default_factory=list)
    category_source: str = ""  # "detected" or "chosen"
