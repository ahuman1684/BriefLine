"""Staged reading of a change request: plan -> extract -> coverage audit and repair -> grounding.

Each step is one narrow job. Code checks every model answer before the next step uses it:
quotes must be in the request, element ids must be among the candidates code offered, and copied
text must really be printed in that element.
"""
from __future__ import annotations

import json
import re

from .. import domain as d
from ..llm.client import LLMClient, mock_key_for
from ..llm.prompts import (EXTRACT_SYSTEM, EXTRACT_TOOL, GROUND_SYSTEM, GROUND_TOOL, JUDGE_SYSTEM, JUDGE_TOOL,
                           PLAN_SYSTEM, PLAN_TOOL)
from ..models import Artwork, RequestedChange
from .email import heuristic_extract, verify_quote

CHANGE_VERB = re.compile(r"\b(chang|updat|replac|remov|delet|drop|add|swap|mov|switch|make|use|put|show|read|"
                         r"increas|decreas|reduc|introduc|launch|retir|includ|correct|fix|need|should)\w*", re.I)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+|(?:^|\n)\s*(?:[-•*]|\d+[.)])\s+", text)
    return [p.strip() for p in parts if p and len(p.strip()) > 8]


def heuristic_plan(email: str) -> dict:
    asks = []
    for s in _sentences(email):
        if re.match(r"^(hi|hello|dear|thanks|thank you|cheers|regards|best)\b", s, re.I) and len(s) < 40:
            continue
        if CHANGE_VERB.search(s):
            asks.append({"quote": s, "summary": s[:80], "kind": "other", "has_new_value": bool(re.search(r"\bto\b|\bwith\b|[\"“]", s))})
    return {"asks": asks, "context_notes": []}


# ------------------------------------------------------------------------------------- plan

def plan_asks(email: str, client: LLMClient) -> tuple[list[dict], list[str]]:
    res = client.run("plan_asks", PLAN_SYSTEM, f"Change request:\n\n{email.strip()}", PLAN_TOOL,
                     mock_key=mock_key_for(email), fallback=lambda: heuristic_plan(email))
    asks = []
    for a in res.data.get("asks", []):
        q = str(a.get("quote", "")).strip()
        if q and verify_quote(q, email):  # an ask must be in the request, word for word
            asks.append({"quote": q, "summary": a.get("summary", ""), "kind": a.get("kind", "other"),
                         "has_new_value": bool(a.get("has_new_value"))})
    dropped = len(res.data.get("asks", [])) - len(asks)
    if dropped:
        client.log[-1]["note"] = (client.log[-1].get("note", "") + f" · {dropped} ask(s) dropped: quote not in the request").strip(" ·")
    return asks, list(res.data.get("context_notes", []))


def checklist(asks: list[dict]) -> str:
    return "\n".join(f"{i}. [{a['kind']}] “{a['quote']}”" for i, a in enumerate(asks, 1))


# ------------------------------------------------------------------------------------- coverage

def _overlap(a: str, b: str) -> float:
    na, nb = d.norm(a), d.norm(b)
    if not na or not nb:
        return 0.0
    if na in nb or nb in na:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    return len(ta & tb) / max(1, min(len(ta), len(tb)))


def coverage(asks: list[dict], changes: list[RequestedChange]) -> tuple[list[tuple[dict, list[str]]], list[dict]]:
    """Which ask is served by which change; asks with no change are returned for repair."""
    covered, missing = [], []
    for a in asks:
        hits = [c.id for c in changes if _overlap(a["quote"], c.quote) >= 0.6
                or (c.old_text and d.norm(c.old_text) in d.norm(a["quote"]))
                or (c.new_text and len(d.norm(c.new_text)) > 3 and d.norm(c.new_text) in d.norm(a["quote"]))]
        (covered.append((a, hits)) if hits else missing.append(a))
    return covered, missing


def repair(missing: list[dict], email: str, client: LLMClient, start: int) -> list[RequestedChange]:
    """One focused extraction per uncovered ask: just that clause, with the request as context."""
    out: list[RequestedChange] = []
    for a in missing:
        if a["kind"] == "question":
            continue
        user = (f"Extract ONLY the change(s) asked in this clause:\n“{a['quote']}”\n\n"
                f"The full request, for context only:\n{email.strip()}")
        res = client.run("extract_focused", EXTRACT_SYSTEM, user, EXTRACT_TOOL, mock_key=mock_key_for(a["quote"]),
                         fallback=lambda q=a["quote"]: heuristic_extract(q))
        for c in res.data.get("changes", []):
            try:
                rc = RequestedChange(id=f"C{start + len(out)}", source="repair",
                                     **{k: c.get(k, "") for k in ("type", "old_text", "new_text", "quote", "details")})
            except Exception:
                continue
            if not rc.quote:
                rc.quote = a["quote"]
            rc.quote_verified = verify_quote(rc.quote, email)
            if rc.quote_verified and (rc.old_text or rc.new_text):
                out.append(rc)
    return out


# ------------------------------------------------------------------------------------- grounding

def candidates(art: Artwork, text: str, k: int = 8) -> list[tuple[float, object]]:
    """Retrieve: printed elements ranked by fuzzy match, word overlap and containment."""
    want = set(w for w in d.norm(text).split() if len(w) > 2)
    scored = []
    for e in art.elements:
        if e.hidden or e.kind in ("logo", "barcode"):
            continue
        en = d.norm(e.text)
        s = d.similarity(text, e.text)
        if want:
            s = max(s, 0.8 * len(want & set(en.split())) / len(want))
        if d.norm(text) and d.norm(text) in en:
            s = max(s, 0.9)
        scored.append((s, e))
    scored.sort(key=lambda x: -x[0])
    return scored[:k]


def ground(changes: list[RequestedChange], art: Artwork, client: LLMClient, email: str) -> list[dict]:
    """Link each change to the element it edits. Easy cases by code; hard cases: the model picks among
    candidates (retrieve, then select). Returns one record per change for the audit trail."""
    links, hard = [], []
    for c in changes:
        if c.type not in ("copy_replace", "copy_remove", "claim_change", "other") or not (c.old_text or c.quote):
            continue  # ingredients, quantities and barcodes are located by the rule engine's own parsers
        cands = candidates(art, c.old_text or c.quote)
        if c.old_text and cands and cands[0][0] >= 0.75:
            c.target_id = cands[0][1].id
            links.append({"change": c.id, "element": cands[0][1].id, "by": "code", "score": round(cands[0][0], 2),
                          "text": cands[0][1].text[:60], "panel": cands[0][1].panel})
            continue
        # search again with the whole clause: "the size line should read ..." names the field, not its value
        more = candidates(art, c.quote, 6)
        pool = {id(e): (s, e) for s, e in cands + more}
        hard.append((c, sorted(pool.values(), key=lambda x: -x[0])[:8]))
    if hard:
        payload = [{"change_id": c.id, "type": c.type, "old_text": c.old_text, "new_text": c.new_text, "quote": c.quote,
                    "candidates": [{"id": e.id, "panel": e.panel, "kind": e.kind, "text": e.text[:160]} for _, e in cs]}
                   for c, cs in hard]
        res = client.run("ground_changes", GROUND_SYSTEM, json.dumps(payload, ensure_ascii=False), GROUND_TOOL,
                         mock_key=mock_key_for(email), fallback=lambda: {"links": []})
        allowed = {c.id: {e.id: e for _, e in cs} for c, cs in hard}
        by_id = {c.id: c for c, _ in hard}
        for ln in res.data.get("links", []):
            cid, eid = str(ln.get("change_id", "")), str(ln.get("element_id", ""))
            if cid not in allowed or eid not in allowed[cid]:
                continue  # only a candidate code offered may be picked
            e = allowed[cid][eid]
            exact = str(ln.get("old_exact", ""))
            if exact and exact not in e.text:
                m = re.search(r"\s*".join(re.escape(w) for w in exact.split()), e.text, re.I)
                exact = m.group(0) if m else ""
            c = by_id[cid]
            c.target_id = e.id
            if exact and d.norm(exact) != d.norm(c.old_text):
                c.details = (c.details + " " if c.details else "") + f"(printed as “{exact}”)"
                c.old_text = exact
            links.append({"change": cid, "element": e.id, "by": "model", "text": e.text[:60], "panel": e.panel,
                          "why": str(ln.get("why", ""))[:120]})
    return links


# ------------------------------------------------------------------------------------- judge

def judge(impacts: list[dict], changes: list[RequestedChange], art: Artwork, client: LLMClient, email: str
          ) -> tuple[list[dict], list[dict]]:
    """Evaluator pass over AI suggestions. Code first (empty or placeholder suggestions), then one call."""
    pre, dropped = [], []
    for it in impacts:
        new, q = str(it.get("new", "")).strip(), str(it.get("question", "")).strip()
        if not it.get("reason") or (not new and not q) or new.lower() in ("question", "n/a", "tbd", "-"):
            if not q:
                dropped.append(dict(it, judge="dropped by code: no change and no question"))
                continue
            it = dict(it, new="")
        pre.append(it)
    if not pre:
        return [], dropped
    payload = {"requested_changes": [c.model_dump(include={"type", "old_text", "new_text", "quote"}) for c in changes],
               "suggestions": [{"index": i, "element": it.get("element"), "element_text": (
                   art.by_id(it.get("element_id", "")).text[:200] if art.by_id(it.get("element_id", "")) else it.get("current", "")),
                   "new": it.get("new"), "reason": it.get("reason"), "question": it.get("question")}
                   for i, it in enumerate(pre)]}
    res = client.run("judge_suggestions", JUDGE_SYSTEM, json.dumps(payload, ensure_ascii=False), JUDGE_TOOL,
                     mock_key=mock_key_for(email), fallback=lambda: {"verdicts": []})
    verdict = {int(v.get("index", -1)): v for v in res.data.get("verdicts", []) if isinstance(v.get("index"), int)}
    kept = []
    for i, it in enumerate(pre):
        v = verdict.get(i)
        if v and v.get("verdict") == "drop":
            dropped.append(dict(it, judge=f"dropped: {v.get('reason', '')}"))
        else:
            kept.append(dict(it, judge=(v or {}).get("reason", "")))
    return kept, dropped
