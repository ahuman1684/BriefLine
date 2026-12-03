"""Score the brief against hand-written answer keys for each test email.

    python -m eval.run_eval            # provider from BRIEFLINE_PROVIDER (default mock)
    BRIEFLINE_PROVIDER=deepseek DEEPSEEK_API_KEY=... python -m eval.run_eval

Writes eval/results.md. Rows: recall of expected brief rows; questions: recall of expected questions;
must-not: things that must never appear (e.g. touching Sunflower Seeds, a false milk allergen).
Apply: every row accepted, applied to the PDF and verified.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from briefline.apply.engine import Applier  # noqa: E402
from briefline.llm.client import LLMClient  # noqa: E402
from briefline.pipeline import run  # noqa: E402
from briefline.verify.validate import verify  # noqa: E402

ART = ROOT / "samples" / "DancingFish_BerryCrunch_480g_US_Carton.pdf"
SHEET = ROOT / "samples" / "DancingFish_BerryCrunch_US_Content_Sheet.xlsx"


def hit(row, spec) -> bool:
    if "element" in spec and not re.search(spec["element"], row.element, re.I):
        return False
    if "new" in spec and not re.search(spec["new"], row.new, re.I):
        return False
    if "current" in spec and not re.search(spec["current"], row.current, re.I):
        return False
    return True


def main():
    out_dir = ROOT / "out" / "eval"
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = ["| Email | Rows found | Questions found | Must-not violations | Rows total | Verified / designer / failed | Unexpected pixel changes | AI calls | Asks covered | AI kept / judged out | Time |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    details = []
    tot = {"r": 0, "rn": 0, "q": 0, "qn": 0, "bad": 0, "f": 0, "fn": 0}
    base = ROOT / "eval" / (sys.argv[1] if len(sys.argv) > 1 else "")
    for email_path in sorted((base / "emails").glob("*.txt")):
        key = json.loads((base / "keys" / f"{email_path.stem}.json").read_text())
        t0 = time.time()
        client = LLMClient()
        art = ROOT / key["artwork"] if key.get("artwork") else ART
        sheet = (ROOT / key["sheet"] if key.get("sheet") else None) if "artwork" in key else SHEET
        s, b = run(str(art), str(sheet) if sheet else None, email_path.read_text(), client)
        got_cat = b.category
        if key.get("category") and key["category"] != got_cat:
            details.append(f"- **{email_path.stem}**: category {got_cat}, expected {key['category']}")
        got_rows = [spec["label"] for spec in key["rows"] if any(hit(r, spec) for r in b.rows)]
        got_q = [q["label"] for q in key["questions"] if any(re.search(q["text"], x.text, re.I) for x in b.questions)
                 or any(re.search(q["text"], n, re.I) for n in b.ai_notes)]
        bad = [m["label"] for m in key["must_not"] if any(hit(r, m) for r in b.rows)]
        for r in b.rows:
            r.status = "accepted"
        v2 = out_dir / f"{email_path.stem}_v2.pdf"
        res = Applier(str(art), s.art).run(b.rows, str(v2))
        rep, _ = verify(str(art), str(v2), s.art, b.rows, res, s.sheet)
        if key.get("findings"):  # planted errors the checks must catch on the current artwork
            fails = [f for f in b.findings if f.status in ("fail", "review")]
            for spec in key["findings"]:
                ok = any(re.search(spec["check"], f.check, re.I) and re.search(spec.get("message", ""), f.message, re.I) for f in fails)
                tot["f"] += ok
                tot["fn"] += 1
                if not ok:
                    details.append(f"- **{email_path.stem}**: planted error not caught: {spec['label']}")
        n = lambda st: sum(1 for x in rep.rows if x.status == st)
        unexpected = sum(1 for dd in rep.diff if not dd.expected)
        cost = client.totals()["cost_usd"]
        dt = time.time() - t0
        calls = len(client.log)
        asks = len(s.asks)
        unc = len(getattr(s, "uncovered", []))
        ai_kept = sum(1 for r in b.rows if r.origin == "ai_suggestion")
        lines.append(f"| {email_path.stem} | {len(got_rows)}/{len(key['rows'])} | {len(got_q)}/{len(key['questions'])} | {len(bad)} | "
                     f"{len(b.rows)} | {n('verified')} / {n('needs_designer')} / {n('failed')} | {unexpected} | "
                     f"{calls} | {f'{asks - unc}/{asks}' if asks else 'n/a'} | {ai_kept} / {len(s.judged_out)} | {dt:.1f}s |")
        tot["calls"] = tot.get("calls", 0) + calls
        missed = [s_["label"] for s_ in key["rows"] if s_["label"] not in got_rows] + \
                 [q["label"] for q in key["questions"] if q["label"] not in got_q]
        details.append(f"- **{email_path.stem}**: missed {', '.join(missed) or 'nothing'}; violations {', '.join(bad) or 'none'}")
        tot["r"] += len(got_rows); tot["rn"] += len(key["rows"]); tot["q"] += len(got_q); tot["qn"] += len(key["questions"]); tot["bad"] += len(bad)
    pct = lambda a, b: f"{a / b:.0%}" if b else "n/a"
    summary = (f"Rows recall {tot['r']}/{tot['rn']} ({pct(tot['r'], tot['rn'])}) · questions recall {tot['q']}/{tot['qn']} "
               f"({pct(tot['q'], tot['qn'])}) · must-not violations {tot['bad']}"
               + (f" · planted errors caught {tot['f']}/{tot['fn']}" if tot["fn"] else ""))
    import os
    harness = os.getenv("BRIEFLINE_HARNESS", "staged")
    md = (f"# Evaluation\n\nProvider: `{LLMClient().label}` · harness: `{harness}` · {tot.get('calls', 0)} AI calls\n\n{summary}\n\n"
          + "\n".join(lines) + "\n\n" + "\n".join(details) + "\n")
    tag = os.getenv("BRIEFLINE_EVAL_TAG")
    (base / (f"results_{tag}.md" if tag else "results.md")).write_text(md)
    print(md)


if __name__ == "__main__":
    main()
