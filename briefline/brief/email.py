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
        m = re.search(rf"from\s+({UNIT_RE})\s+to\s+({UNIT_RE})", low)
        if m:
            changes.append({"type": "net_quantity", "old_text": m.group(1), "new_text": m.group(2), "quote": s, "details": ""})
            used = True
        if len(quotes) >= 2 and re.search(r"replac|change|swap|instead|with|to\b", low):
            changes.append({"type": "copy_replace", "old_text": quotes[0], "new_text": quotes[-1], "quote": s, "details": ""})
            pre = s[:s.find(quotes[0]) - 1]
            m = None if used else re.search(r"(?:change|update|move)\s+(?:the\s+)?(?:[\w ]+?\s+)?from\s+(.+?)\s+to\s+(.+?)(?:[.;,](?!\d)|\s+and\s|$)", pre, re.I)
            if m:
                changes.append({"type": "copy_replace", "old_text": m.group(1).strip(), "new_text": m.group(2).strip(), "quote": s, "details": ""})
            continue
        if len(quotes) == 1 and re.search(r"\b(remove|delete|drop|take off|take out)\b", low):
            changes.append({"type": "copy_remove", "old_text": quotes[0], "new_text": "", "quote": s, "details": ""})
            continue
        if len(quotes) == 1 and re.search(r"\badd\b", low):
            changes.append({"type": "copy_add", "old_text": "", "new_text": quotes[0], "quote": s, "details": ""})
            continue
        for m in re.finditer(r"replac\w*\s+(?:the\s+)?([a-z][a-z \-]+?)\s+with\s+([a-z][a-z \-]+?)(?=[,.;]|$|\s+and\s)", low):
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
        if not used:
            m = re.search(r"(?:change|update|move)\s+(?:the\s+)?(?:[\w ]+?\s+)?from\s+(.+?)\s+to\s+(.+?)(?:[.;,](?!\d)|\s+and\s|$)", s, re.I)
            if m:
                changes.append({"type": "copy_replace", "old_text": m.group(1).strip(" \"“”"), "new_text": m.group(2).strip(" \"“”"),
                                "quote": s, "details": ""})
    return {"changes": changes, "ambiguities": [] if changes else ["No specific change could be read from the request."]}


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


def extract_changes(email: str, client: LLMClient) -> tuple[list[RequestedChange], list[str]]:
    res = client.run("extract_changes", EXTRACT_SYSTEM, f"Email from the product team:\n\n{email.strip()}",
                     EXTRACT_TOOL, mock_key=mock_key_for(email), fallback=lambda: heuristic_extract(email))
    out: list[RequestedChange] = []
    for i, c in enumerate(res.data.get("changes", []), 1):
        try:
            rc = RequestedChange(id=f"C{i}", **{k: c.get(k, "") for k in ("type", "old_text", "new_text", "quote", "details")})
        except Exception:
            continue
        rc.quote_verified = verify_quote(rc.quote, email)
        out.append(rc)
    verified = sum(c.quote_verified for c in out)
    client.log[-1]["note"] = (client.log[-1].get("note", "") + f" · {verified}/{len(out)} quotes found in email").strip(" ·")
    return out, list(res.data.get("ambiguities", []))
