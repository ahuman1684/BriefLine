"""Run the content-match validator over the Esko AIForge 500-product benchmark and score it with the
benchmark's own evaluator logic (status accuracy, finding precision/recall/F1) per split.

    python -m eval.benchmark.run_benchmark /path/to/esko_aiforge_benchmark_500
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from briefline.checks.content_match import validate_files  # noqa: E402


def _one(args):
    base, rec = args
    sf = rec["source_files"]
    t = time.time()
    res = validate_files(str(base / sf["artwork_pdf"]), str(base / sf["approved_content_xlsx"]))
    return {"record_id": rec["record_id"], "predicted_status": res["predicted_status"], "findings": res["findings"],
            "seconds": round(time.time() - t, 3)}


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def main(base: Path):
    recs = [json.loads(l) for l in open(base / "benchmark.jsonl", encoding="utf-8") if l.strip()]
    t0 = time.time()
    with ProcessPoolExecutor() as ex:
        preds = {p["record_id"]: p for p in ex.map(_one, [(base, r) for r in recs], chunksize=8)}
    elapsed = time.time() - t0
    out = ROOT / "eval" / "benchmark"
    with open(out / "predictions.jsonl", "w") as f:
        for r in recs:
            f.write(json.dumps({k: v for k, v in preds[r["record_id"]].items() if k != "seconds"}) + "\n")
    rows, confusion, per_issue = [], Counter(), defaultdict(lambda: [0, 0])
    for split in ("train", "validation", "test", "all"):
        sub = [r for r in recs if split == "all" or r["split"] == split]
        ok = tp = fp = fn = 0
        pass_fp = pass_n = 0
        for r in sub:
            ev, pr = r["expected_validation"], preds[r["record_id"]]
            ok += pr["predicted_status"] == ev["status"]
            exp = {(f["rule_id"], f["field_path"], f["status"]) for f in ev["findings"]}
            got = {(f["rule_id"], f["field_path"], f["predicted_status"]) for f in pr["findings"]}
            tp += len(exp & got); fp += len(got - exp); fn += len(exp - got)
            if ev["status"] == "PASS":
                pass_n += 1
                pass_fp += pr["predicted_status"] != "PASS"
            if split == "all":
                confusion[(ev["status"], pr["predicted_status"])] += 1
                for f in ev["findings"]:
                    per_issue[f["issue_type"]][1] += 1
                    per_issue[f["issue_type"]][0] += (f["rule_id"], f["field_path"], f["status"]) in got
        p, rc, f1 = prf(tp, fp, fn)
        rows.append((split, len(sub), ok / len(sub), p, rc, f1, pass_fp / pass_n if pass_n else 0))
    md = ["# Esko AIForge 500-product benchmark", "",
          f"Validator: `briefline.checks.content_match` (no LLM). {len(recs)} records in {elapsed:.1f}s "
          f"({elapsed / len(recs) * 1000:.0f} ms per product, parallel).", "",
          "| Split | Records | Status accuracy | Finding precision | Finding recall | F1 | False alarms on PASS |",
          "|---|---|---|---|---|---|---|"]
    for s, n, acc, p, rc, f1, fpr in rows:
        md.append(f"| {s} | {n} | {acc:.1%} | {p:.1%} | {rc:.1%} | {f1:.1%} | {fpr:.1%} |")
    md += ["", "| Issue type | Detected |", "|---|---|"]
    for k, (hit, tot) in sorted(per_issue.items()):
        md.append(f"| {k} | {hit}/{tot} |")
    md += ["", "Status confusion (expected → predicted): " + ", ".join(f"{a}→{b}: {n}" for (a, b), n in sorted(confusion.items()))]
    (out / "results.md").write_text("\n".join(md) + "\n")
    summary = {"records": len(recs), "seconds": round(elapsed, 1),
               **{f"{s}_{k}": round(v, 4) for s, n, acc, p, rc, f1, fpr in rows
                  for k, v in (("status_accuracy", acc), ("precision", p), ("recall", rc), ("f1", f1), ("pass_false_alarm", fpr))}}
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print("\n".join(md))


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / "Downloads" / "esko_aiforge_benchmark_500"))
