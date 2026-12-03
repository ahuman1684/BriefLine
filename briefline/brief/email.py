"""Email -> list of requested changes. The LLM extracts; code verifies every quote against the email."""
from __future__ import annotations

import re

from ..domain import norm
from ..llm.client import LLMClient, mock_key_for
from ..llm.prompts import EXTRACT_SYSTEM, EXTRACT_TOOL
from ..models import RequestedChange

QUOTE_RE = r"[\"“”]([^\"“”]{2,240})[\"“”]"
UNIT_RE = r"\d+(?:[.,]\d+)?\s?(?:g|kg|oz|lb|ml|l)\b"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“])|\n+", text) if s.strip()]


def heuristic_extract(email: str) -> dict:
    """Rule-based fallback used offline or when the live model fails. Covers the common phrasings."""
    changes = []
    for s in _sentences(email):
        low = s.lower()
        quotes = re.findall(QUOTE_RE, s)
        used = False
        spans = []
        m = re.search(rf"from\s+({UNIT_RE})\s+to\s+({UNIT_RE})", s, re.I)
        if m:
            changes.append({"type": "net_quantity", "old_text": m.group(1), "new_text": m.group(2), "quote": s, "details": ""})
            spans.append(m.span())
            used = True
        if len(quotes) >= 2 and re.search(r"replac|change|swap|instead|with|to\b", low):
            changes.append({"type": "copy_replace", "old_text": quotes[0], "new_text": quotes[-1], "quote": s, "details": ""})
            pre = s[:s.find(quotes[0]) - 1]
            m = None if used else re.search(r"(?:change|update|move)\s+(?:the\s+)?(?:[\w ]+?\s+)?from\s+(.+?)\s+to\s+(.+?)(?:[.;,](?!\d)|\s+and\s|$)", pre, re.I)
            if m:
                changes.append({"type": "copy_replace", "old_text": m.group(1).strip(), "new_text": m.group(2).strip(), "quote": s, "details": ""})
            used = True
        elif len(quotes) == 1 and re.search(r"\b(remove|delete|drop|take off|take out)\b", low):
            changes.append({"type": "copy_remove", "old_text": quotes[0], "new_text": "", "quote": s, "details": ""})
            used = True
        elif len(quotes) == 1 and re.search(r"\badd\b", low):
            changes.append({"type": "copy_add", "old_text": "", "new_text": quotes[0], "quote": s, "details": ""})
            used = True
        for m in ([] if quotes else re.finditer(r"replac\w*\s+(?:the\s+)?([a-z][a-z \-]+?)\s+with\s+([a-z][a-z \-]+?)(?=[,.;]|$|\s+and\s)", low)):
            changes.append({"type": "ingredient_replace", "old_text": m.group(1).strip(), "new_text": m.group(2).strip(), "quote": s, "details": ""})
            used = True
        m = re.search(r"(?:the\s+)?([a-z]+)\s+is now\s+([a-z ]+?)(?:\s+only)?(?=[,.;]|$|\s+and\s)", low)
        if m:
            changes.append({"type": "ingredient_replace", "old_text": m.group(1), "new_text": m.group(2).strip(), "quote": s, "details": "only"})
            used = True
        m = re.search(r"\badd(?:ing)?\s+([a-z][a-z \-]+?)\s+to\s+the\s+(?:ingredients|recipe|ingredient list)", low)
        if m:
            changes.append({"type": "ingredient_add", "old_text": "", "new_text": m.group(1).strip(), "quote": s, "details": ""})
            used = True
        m = re.search(r"\b(?:remove|take off|drop)\s+the\s+([a-z][a-z \-]+?)\s+(?:badge|claim|logo)", low)
        if m:
            changes.append({"type": "copy_remove", "old_text": m.group(1).strip().upper(), "new_text": "", "quote": s, "details": ""})
            used = True
        if "barcode" in low and re.search(r"empty|blank|tbc|leave|placeholder|new barcode", low):
            changes.append({"type": "barcode", "old_text": "", "new_text": "", "quote": s,
                            "details": "New barcode to follow; leave empty for now"})
            used = True
        for m in ([] if quotes else re.finditer(r"\b(?:becomes?|is now|use|uses|to)\s+(?:the\s+)?([A-Z][\w' -]{1,40}?)\s+instead of\s+(?:the\s+)?([A-Z][\w' -]{1,40}?)(?=[,.;]|\s+and\s|$)", s)):
            changes.append({"type": "copy_replace", "old_text": m.group(2).strip(), "new_text": m.group(1).strip(), "quote": s, "details": ""})
            used = True
        if (not used or spans) and not quotes and re.search(r"\b(chang|updat|mov|switch|replac)\w*", low):
            # every "<field> from X to Y" clause: "the strength from 10 mg to 20 mg throughout, and the pack size from ..."
            for m in re.finditer(r"\bfrom\s+(.+?)\s+to\s+(.+?)(?=\s+(?:throughout|everywhere|on (?:all|every) panels?)\b|"
                                 r"[.;,](?!\d)|\s+and\s|$)", s, re.I):
                if any(a < m.end() and m.start() < b for a, b in spans):
                    continue
                old, new = m.group(1).strip(" \"“”"), m.group(2).strip(" \"“”")
                if len(old) > 60 or len(new) > 60 or re.match(r"(the|our|my|your)\b", old, re.I):
                    continue
                changes.append({"type": "copy_replace", "old_text": old, "new_text": new, "quote": s, "details": ""})
    return {"changes": changes, "ambiguities": [] if changes else ["No specific change could be read from the request."]}


def _merge_remove_add(changes: list[dict]) -> list[dict]:
    """Some models split "remove X, replacing it with Y" into a removal and an addition. Join them when they
    come from the same sentence, so the designer gets one replacement in place."""
    out, used = [], set()
    for i, a in enumerate(changes):
        if i in used:
            continue
        if a.get("type") == "copy_remove":
            for j, b in enumerate(changes):
                if j != i and j not in used and b.get("type") == "copy_add" and (
                        norm(b.get("quote", ""))[:60] in norm(a.get("quote", "")) or norm(a.get("quote", ""))[:60] in norm(b.get("quote", ""))
                        or norm(a.get("quote", "")) == norm(b.get("quote", ""))):
                    a = dict(a, type="copy_replace", new_text=b.get("new_text", ""),
                             quote=a.get("quote") if len(a.get("quote", "")) >= len(b.get("quote", "")) else b.get("quote"))
                    used.add(j)
                    break
        out.append(a)
    return out


def verify_quote(quote: str, email: str) -> bool:
    q, e = norm(quote), norm(email)
    if not q:
        return False
    if q in e:
        return True
    # tolerate small differences (quotes, spacing) by checking a sliding window
    from difflib import SequenceMatcher
    n = len(q)
    best = 0.0
    step = max(1, n // 6)
    for i in range(0, max(1, len(e) - n + 1), step):
        best = max(best, SequenceMatcher(None, q, e[i:i + n]).ratio())
        if best > 0.92:
            return True
    return False


def extract_changes(email: str, client: LLMClient, asks_checklist: str = "") -> tuple[list[RequestedChange], list[str]]:
    user = f"Email from the product team:\n\n{email.strip()}"
    if asks_checklist:  # from the planning step: every ask must end up in at least one change
        user += ("\n\nCHECKLIST: the request contains these asks. Cover each ask that requests a change on the pack "
                 "(an ask may need several changes). Do not create changes the request does not ask for, such as "
                 "barcode or code changes for something a team will only confirm later:\n" + asks_checklist)
    res = client.run("extract_changes", EXTRACT_SYSTEM, user,
                     EXTRACT_TOOL, mock_key=mock_key_for(email), fallback=lambda: heuristic_extract(email))
    raw = _merge_remove_add(list(res.data.get("changes", [])))
    # Backstop: recipe and pack-size facts found by the rule parser but missed by the model are added
    # (models differ on whether "because we are adding X" counts as a change; the pack must change either way).
    if client.provider != "mock":
        def covered(h):
            return any(d.get("type", "").startswith(h["type"].split("_")[0]) and
                       norm(h.get("new_text", "")) and norm(h["new_text"]) in norm(d.get("new_text", "") + " " + d.get("quote", ""))
                       for d in raw)
        for h in heuristic_extract(email)["changes"]:
            if h["type"] in ("ingredient_add", "ingredient_replace", "ingredient_remove", "net_quantity") and not covered(h):
                raw.append(dict(h, details=(h.get("details") or "") + " (added by the rule backstop)", source="backstop"))
    for c in raw:  # "change X to nothing" is a removal, whatever type the model picked
        if c.get("type") in ("copy_replace", "claim_change", "other") and c.get("old_text") and not (c.get("new_text") or "").strip():
            c["type"] = "copy_remove"
    out: list[RequestedChange] = []
    for i, c in enumerate(raw, 1):
        try:
            rc = RequestedChange(id=f"C{i}", source=c.get("source", "email"),
                                 **{k: c.get(k, "") for k in ("type", "old_text", "new_text", "quote", "details")})
        except Exception:
            continue
        rc.quote_verified = verify_quote(rc.quote, email)
        out.append(rc)
    verified = sum(c.quote_verified for c in out)
    client.log[-1]["note"] = (client.log[-1].get("note", "") + f" · {verified}/{len(out)} quotes found in email").strip(" ·")
    return out, list(res.data.get("ambiguities", []))
