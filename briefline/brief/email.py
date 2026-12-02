"""Email -> list of requested changes. The LLM extracts; code verifies every quote against the email."""
from __future__ import annotations

import re

from ..domain import norm
from ..llm.client import LLMClient, mock_key_for
from ..llm.prompts import EXTRACT_SYSTEM, EXTRACT_TOOL
from ..models import RequestedChange

QUOTE_RE = r"[\"“”']([^\"“”]{3,200})[\"“”']"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def heuristic_extract(email: str) -> dict:
    """Rule-based fallback used offline or when the live model fails. Covers common phrasings only."""
    changes = []
    for s in _sentences(email):
        low = s.lower()
        m = re.search(r"from\s+(\d+(?:[.,]\d+)?\s?(?:g|kg|oz|lb|ml|l))\s+to\s+(\d+(?:[.,]\d+)?\s?(?:g|kg|oz|lb|ml|l))", low)
        if m:
            changes.append({"type": "net_quantity", "old_text": m.group(1), "new_text": m.group(2), "quote": s, "details": ""})
        for m in re.finditer(r"replac\w*\s+(?:the\s+)?([a-z][a-z \-]+?)\s+with\s+([a-z][a-z \-]+?)(?=[,.;]|$|\s+and\s)", low):
            changes.append({"type": "ingredient_replace", "old_text": m.group(1).strip(), "new_text": m.group(2).strip(), "quote": s, "details": ""})
        m = re.search(r"(?:the\s+)?([a-z]+)\s+is now\s+([a-z ]+?)(?:\s+only)?(?=[,.;]|$|\s+and\s)", low)
        if m:
            changes.append({"type": "ingredient_replace", "old_text": m.group(1), "new_text": m.group(2).strip(), "quote": s, "details": "only"})
        quotes = re.findall(QUOTE_RE, s)
        if "remove" in low and quotes:
            if len(quotes) >= 2 or "replac" in low or "new copy" in low:
                changes.append({"type": "copy_replace", "old_text": quotes[0], "new_text": quotes[-1], "quote": s, "details": ""})
            else:
                changes.append({"type": "copy_remove", "old_text": quotes[0], "new_text": "", "quote": s, "details": ""})
        elif ("add" in low) and quotes:
            changes.append({"type": "copy_add", "old_text": "", "new_text": quotes[0], "quote": s, "details": ""})
        if "barcode" in low and re.search(r"empty|blank|tbc|leave", low):
            changes.append({"type": "barcode", "old_text": "", "new_text": "", "quote": s,
                            "details": "New barcode to follow; leave empty for now"})
    return {"changes": changes, "ambiguities": []}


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
