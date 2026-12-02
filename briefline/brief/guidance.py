"""Designer guidance and row Q&A: the LLM works on a full, structured context assembled by code.

Context per row: the element's geometry in mm, font, size, colour and alignment; what sits above,
below, left and right of it (with gaps); the measured fit from the apply dry-run; the regulation
entries behind the row. The model returns a fixed schema; ids and fonts are checked by code.
"""
from __future__ import annotations

import json

from .. import knowledge
from ..llm.client import LLMClient, mock_key_for
from ..models import Artwork, BriefRow, Element

MM = 25.4 / 72

GUIDE_SYSTEM = """You are the artwork studio lead writing instructions for the designer who will update a
packaging file. For each row you get the requested change, its reason, the element's exact geometry and
typography, its neighbours in every direction, the measured fit of the new copy, and the regulation text.

Write instructions a designer can follow without asking: what to change, where exactly, in which font,
size and colour, how to align it relative to its neighbours, what must stay untouched around it, and
what to check afterwards. Respect the regulation text you are given and cite it. Do not invent
numbers that are not in the context; if something must be confirmed, say so."""

GUIDE_TOOL = {
    "name": "submit_guidance",
    "description": "Submit designer instructions for each row.",
    "input_schema": {
        "type": "object",
        "properties": {
            "guidance": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "row_id": {"type": "string"},
                        "instruction": {"type": "string"},
                        "typography": {"type": "string"},
                        "placement": {"type": "string"},
                        "keep_clear": {"type": "string"},
                        "check_after": {"type": "string"},
                        "cite": {"type": "string"},
                    },
                    "required": ["row_id", "instruction", "typography", "placement", "keep_clear", "check_after", "cite"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["guidance"],
        "additionalProperties": False,
    },
}

ASK_SYSTEM = """You answer questions from a brand manager about one row of a packaging revision brief.
Use only the context given: the row, the artwork element, the evidence, the regulation entries and the
check results. Be direct and short (under 120 words). If the context does not answer the question, say
what is missing. Cite the regulation entry you rely on."""

ASK_TOOL = {
    "name": "submit_answer",
    "description": "Submit the answer.",
    "input_schema": {
        "type": "object",
        "properties": {"answer": {"type": "string"}, "cites": {"type": "array", "items": {"type": "string"}},
                       "confidence": {"type": "string", "enum": ["high", "medium", "low"]}},
        "required": ["answer", "cites", "confidence"],
        "additionalProperties": False,
    },
}


def neighbours(art: Artwork, el: Element) -> dict:
    """Nearest printed element in each direction within the same panel, with the gap in mm."""
    x0, y0, x1, y1 = el.bbox
    best: dict[str, tuple[float, Element]] = {}
    for o in art.elements:
        if o.id == el.id or o.hidden or o.panel != el.panel:
            continue
        a0, b0, a1, b1 = o.bbox
        h_overlap = min(x1, a1) - max(x0, a0) > 0
        v_overlap = min(y1, b1) - max(y0, b0) > 0
        cands = []
        if h_overlap and b1 <= y0 + 1:
            cands.append(("above", y0 - b1))
        if h_overlap and b0 >= y1 - 1:
            cands.append(("below", b0 - y1))
        if v_overlap and a1 <= x0 + 1:
            cands.append(("left", x0 - a1))
        if v_overlap and a0 >= x1 - 1:
            cands.append(("right", a0 - x1))
        for side, gap in cands:
            if side not in best or gap < best[side][0]:
                best[side] = (gap, o)
    return {side: {"id": o.id, "kind": o.kind, "text": o.text[:50], "gap_mm": round(max(0.0, g) * MM, 1)}
            for side, (g, o) in best.items()}


def row_context(row: BriefRow, art: Artwork, fit: dict | None = None) -> dict:
    el = art.by_id(row.element_ids[0]) if row.element_ids else None
    ctx = {"row_id": row.id, "element": row.element, "current": row.current, "new": row.new, "location": row.location,
           "reason": row.reason, "source": row.source_ref, "mode": row.apply_mode,
           "regulation": knowledge.lookup([row.source_ref, row.reason])}
    if el:
        x0, y0, x1, y1 = el.bbox
        ctx["geometry"] = {"panel": el.panel, "zone": el.zone, "x_mm": round(x0 * MM, 1), "y_mm": round(y0 * MM, 1),
                           "w_mm": round((x1 - x0) * MM, 1), "h_mm": round((y1 - y0) * MM, 1)}
        ctx["typography"] = {"font": el.font, "size_pt": round(el.size, 2), "colour": f"#{el.color:06x}",
                             "alignment": el.align, "lines": len(el.lines)}
        ctx["neighbours"] = neighbours(art, el)
    if fit:
        ctx["fit"] = fit
    return ctx


def design_guidance(rows: list[BriefRow], art: Artwork, fits: dict[str, dict], email: str,
                    client: LLMClient) -> dict[str, dict]:
    target = [r for r in rows if r.status != "rejected" and r.apply_mode != "sheet_only"]
    ctx = [row_context(r, art, fits.get(r.id)) for r in target]
    res = client.run("design_guidance", GUIDE_SYSTEM, json.dumps(ctx, ensure_ascii=False), GUIDE_TOOL,
                     mock_key=mock_key_for(email), fallback=lambda: {"guidance": [_template(c) for c in ctx]})
    by_id = {r.id: r for r in target}
    out = {}
    for g in res.data.get("guidance", []):
        r = by_id.get(g.get("row_id"))
        if r is None:
            continue
        out[r.id] = g
    # rows the model skipped get the template so every row has guidance
    for c in ctx:
        out.setdefault(c["row_id"], _template(c))
    return out


def _template(c: dict) -> dict:
    t = c.get("typography", {})
    g = c.get("geometry", {})
    n = c.get("neighbours", {})
    near = "; ".join(f"{k}: {v['text'][:24]} ({v['gap_mm']} mm)" for k, v in n.items())
    return {"row_id": c["row_id"],
            "instruction": f"Change “{c['current'][:60]}” to “{c['new'][:80]}”." if c["mode"] != "note_only" else c["new"],
            "typography": f"{t.get('font', 'existing font')}, {t.get('size_pt', '')} pt, {t.get('colour', '')}, {t.get('alignment', '')}".strip(", "),
            "placement": f"{g.get('panel', c['location'])}, {g.get('zone', '')}; keep the existing position" if g else c["location"],
            "keep_clear": near or "Keep existing spacing",
            "check_after": "Proof the line against the brief and the regulation note.",
            "cite": (c.get("regulation") or [{}])[0].get("cite", "")}


def ask(row: BriefRow, art: Artwork, findings: list, question: str, email: str, client: LLMClient,
        fit: dict | None = None) -> dict:
    ctx = row_context(row, art, fit)
    related = [f.model_dump(include={"check", "status", "message", "cite"}) for f in findings
               if set(f.element_ids) & set(row.element_ids)][:6]
    user = json.dumps({"row": ctx, "related_checks": related, "question": question}, ensure_ascii=False)
    key = mock_key_for(email + "|" + row.element + "|" + question.strip().lower())

    def fallback():
        regs = ctx["regulation"]
        ans = f"{row.reason}"
        if regs:
            ans += f" The relevant rule: {regs[0]['text']}"
        if related:
            ans += " Related checks: " + "; ".join(f"{r['check']} ({r['status']})" for r in related[:2]) + "."
        return {"answer": ans, "cites": [r["cite"] for r in regs[:2]], "confidence": "medium"}

    res = client.run("ask_row", ASK_SYSTEM, user, ASK_TOOL, mock_key=key, fallback=fallback)
    return res.data
