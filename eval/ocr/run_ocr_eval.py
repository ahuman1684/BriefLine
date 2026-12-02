"""Word-level OCR benchmark on real packaging photos (PaddleOCR-style labels: image<TAB>[{transcription, points}]).

    python -m eval.ocr.run_ocr_eval <folder with images + labels.txt> [gemini]

Reports word recall (labelled words we read) and precision (words we read that are labelled) for
Tesseract (our image pipeline) and, if a vision provider is given, the vision model.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pymupdf  # noqa: E402

from briefline.ingest.artwork import read_artwork  # noqa: E402
from briefline.ingest.convert import to_pdf  # noqa: E402
from briefline.ingest.vision_ocr import read_lines  # noqa: E402
from briefline.llm.client import LLMClient  # noqa: E402


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9%]+", text.lower()) if len(w) >= 2]


def score(gt: list[str], got: list[str]) -> tuple[int, int, int]:
    pool = list(got)
    hit = 0
    for w in gt:
        if w in pool:
            pool.remove(w)
            hit += 1
    return hit, len(gt), len(got)


def main(folder: Path, provider: str | None):
    labels = [l.split("\t", 1) for l in (folder / "labels.txt").read_text().splitlines() if "\t" in l]
    out_dir = ROOT / "out" / "ocr_eval"
    out_dir.mkdir(parents=True, exist_ok=True)
    client = LLMClient(provider=provider) if provider else None
    rows, tot = [], {"t": [0, 0, 0], "v": [0, 0, 0]}
    for name, js in labels:
        gt = [w for d in json.loads(js) if d["transcription"] not in ("###", "") for w in words(d["transcription"])]
        pdf = out_dir / f"{Path(name).stem}.pdf"
        to_pdf((folder / name).read_bytes(), name, pdf)
        t0 = time.time()
        art = read_artwork(str(pdf))
        tw = words(" ".join(e.text for e in art.elements))
        th = score(gt, tw)
        t_s = time.time() - t0
        vh, v_s = (0, len(gt), 0), 0.0
        if client:
            page = pymupdf.open(pdf)[0]
            png = page.get_pixmap(dpi=150).tobytes("png")
            t0 = time.time()
            try:
                vl = read_lines(png, page.rect.width, page.rect.height, client)
                vh = score(gt, words(" ".join(x["text"] for x in vl)))
            except Exception as e:
                print(name, "vision error:", e)
            v_s = time.time() - t0
        for k, h in (("t", th), ("v", vh)):
            for i in range(3):
                tot[k][i] += h[i]
        rows.append((name, len(gt), th, vh, t_s, v_s))
        print(f"{name}: {len(gt)} words · tesseract {th[0]}/{th[1]} · vision {vh[0]}/{vh[1]}", flush=True)
    r = lambda h: h[0] / h[1] if h[1] else 0
    p = lambda h: h[0] / h[2] if h[2] else 0
    md = [f"# OCR on real packaging photos ({len(rows)} images, {tot['t'][1]} labelled words)", "",
          "| Engine | Word recall | Word precision |", "|---|---|---|",
          f"| Tesseract (sparse mode + cleanup) | {r(tot['t']):.0%} | {p(tot['t']):.0%} |"]
    if client:
        md.append(f"| Vision: {client.label} | {r(tot['v']):.0%} | {p(tot['v']):.0%} |")
    md += ["", "| Image | Words | Tesseract | Vision |", "|---|---|---|---|"]
    md += [f"| {n} | {g} | {t[0]}/{t[1]} | {v[0]}/{v[1]} |" for n, g, t, v, _, _ in rows]
    (ROOT / "eval" / "ocr" / "results.md").write_text("\n".join(md) + "\n")
    print("\n".join(md[:6]))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else None)
