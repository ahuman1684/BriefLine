"""LLM second pass: knock-on changes the rules missed, and logo/mark location by vision.

Everything the model returns is checked by code: element ids must exist, nothing may duplicate a
rule row, and every AI row starts as an unapproved suggestion.
"""
from __future__ import annotations

import hashlib
import json
import re

from .. import categories as cats
from .. import domain as d
from ..llm.client import LLMClient, mock_key_for
from ..llm.prompts import IMPACT_SYSTEM, IMPACT_TOOL, MARKS_SYSTEM, MARKS_TOOL
from ..models import Artwork, BriefRow, ContentSheet, Element, Question, RequestedChange


def _inventory(art: Artwork) -> str:
    rows = []
    for e in art.elements:
        if e.hidden:
            continue
        rows.append({"id": e.id, "kind": e.kind, "panel": e.location, "text": e.text[:300]})
    return json.dumps(rows, ensure_ascii=False)


def ai_impacts(changes: list[RequestedChange], art: Artwork, sheet: ContentSheet | None, rule_rows: list[BriefRow],
               email: str, client: LLMClient, category: str = "", system: str = IMPACT_SYSTEM,
               task: str = "impact_review", prior: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    cat = cats.get(category or cats.category_of(art, sheet))
    user = (
        f"PRODUCT CATEGORY\n{cat.label} ({cat.examples})\nRules that apply: {cat.regulations}\n\n"
        "REQUESTED CHANGES\n" + json.dumps([c.model_dump(include={"type", "old_text", "new_text", "quote"}) for c in changes], ensure_ascii=False)
        + "\n\nARTWORK ELEMENTS\n" + _inventory(art)
        + "\n\nCONTENT SHEET\n" + json.dumps([{"cell": f.cell, "label": f.label, "value": f.value[:200]}
                                              for f in (sheet.fields if sheet else [])], ensure_ascii=False)
        + "\n\nROWS ALREADY FOUND BY THE RULE ENGINE\n" + json.dumps(
            [{"element": r.element, "element_ids": r.element_ids, "new": r.new} for r in rule_rows], ensure_ascii=False))
    if prior:
        user += "\n\nSUGGESTIONS ALREADY MADE BY ANOTHER REVIEWER (do not repeat)\n" + json.dumps(
            [{"element_id": p.get("element_id"), "new": p.get("new")} for p in prior], ensure_ascii=False)
    res = client.run(task, system, user, IMPACT_TOOL, mock_key=mock_key_for(email), reasoning=True,
                     fallback=lambda: {"impacts": [], "notes": []})
    kept, dropped = [], 0
    ids = {e.id for e in art.elements}
    cells = {f.cell for f in (sheet.fields if sheet else [])}
    covered = {(eid, r.element.lower()) for r in rule_rows for eid in r.element_ids}
    codes = re.compile(r"\b(gtin|upc|ean|barcode|ndc)\b", re.I)
    for it in res.data.get("impacts", []):
        eid = str(it.get("element_id", ""))
        ok = eid in ids or (eid.startswith("sheet:") and eid[6:] in cells)
        dup = any(eid == c_eid and d.similarity(it.get("element", ""), c_el) > 0.8 for c_eid, c_el in covered)
        about = f"{it.get('element', '')} {it.get('new', '')} {it.get('reason', '')}"
        for r in rule_rows:
            if eid not in r.element_ids:
                continue
            new_ai = d.norm(it.get("new", ""))
            if new_ai and len(new_ai) > 2 and new_ai in d.norm(r.new):
                dup = True  # the rules already write this value into this element
            if codes.search(about) and codes.search(f"{r.element} {r.new}"):
                dup = True  # same code (GTIN / NDC) already flagged on this element
        if eid.startswith("sheet:"):  # content-sheet cells the rules already update
            dup = dup or any(str(r.apply_params.get("ref", "")).endswith("!" + eid[6:]) for r in rule_rows)
        for p in prior or []:  # the other critic already said it
            if p.get("element_id") == eid and (d.similarity(str(p.get("new", "")), str(it.get("new", ""))) > 0.6
                                               or d.similarity(str(p.get("element", "")), str(it.get("element", ""))) > 0.6):
                dup = True
        if not ok or dup:
            dropped += 1
            continue
        kept.append(dict(it, critic=task))
    client.log[-1]["note"] = (client.log[-1].get("note", "") + f" · kept {len(kept)}, dropped {dropped} (unknown element or duplicate)").strip(" ·")
    return kept, list(res.data.get("notes", []))


def ai_rows(impacts: list[dict], art: Artwork, start: int, answers: dict[str, str]) -> tuple[list[BriefRow], list[Question]]:
    rows, qs = [], []
    for i, it in enumerate(impacts):
        eid = it["element_id"]
        el = art.by_id(eid)
        rid = f"R{start + i}"
        rows.append(BriefRow(id=rid, element=it.get("element") or (el.kind if el else eid), current=it.get("current", ""),
                             new=it.get("new", ""), location=el.location if el else f"Content sheet, cell {eid[6:]}",
                             reason=it.get("reason", ""), source_kind="ai", source_ref={"impact_review": "AI regulatory critic", "impact_consistency": "AI consistency critic"}.get(
                                 it.get("critic", ""), "AI review") + (f" · judge: {it['judge'][:90]}" if it.get("judge") else "")
                             + " (check before accepting)",
                             origin="ai_suggestion", rule_id="AI", element_ids=[eid] if el else [],
                             apply_mode="note_only", confidence=it.get("confidence", "medium")))
        if it.get("question"):
            key = f"ai:{hashlib.sha1(it['question'].encode()).hexdigest()[:8]}"
            qs.append(Question(id="", key=key, kind="confirm", text=it["question"], options=["Yes", "No", "Not sure yet"],
                               recommended="", evidence=f"AI suggestion for {rid}", answer=answers.get(key, ""), affects=[rid]))
    return rows, qs


# ------------------------------------------------------------------------------- vision: marks

def locate_marks(art: Artwork, sheet: ContentSheet | None, client: LLMClient, png: bytes, dpi: int) -> list[Element]:
    claims = sheet.get("Front/Back Panel Claims & Certifications").value if sheet and sheet.get(
        "Front/Back Panel Claims & Certifications") else ""
    wanted = [c.strip() for c in claims.split(";") if c.strip()]
    wanted = [w for w in wanted if any(k in w.lower() for k in ("organic", "vegan", "recycl", "kosher", "fair", "gluten"))]
    if not wanted:
        return []
    key = hashlib.sha1(png).hexdigest()[:10]
    user = ("Marks to find: " + "; ".join(wanted) + f"\nImage size: see attached. Coordinates in pixels of this image.")
    res = client.run("locate_marks", MARKS_SYSTEM, user, MARKS_TOOL, mock_key=key, images=[png],
                     fallback=lambda: {"marks": []})
    from ..ingest.artwork import panel_of, zone_of
    out = []
    k = 72.0 / dpi
    for m in res.data.get("marks", []):
        bb = (m["x0"] * k, m["y0"] * k, m["x1"] * k, m["y1"] * k)
        if bb[2] <= bb[0] or bb[3] <= bb[1]:
            continue
        p = panel_of(art.panels, bb)
        out.append(Element(id="", kind="logo", text=m["name"], panel=p.name, zone=zone_of(p, bb), bbox=bb))
    return out
