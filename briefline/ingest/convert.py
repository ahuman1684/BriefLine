"""Normalise uploads: PDFs pass through (first page used); images become a one-page PDF."""
from __future__ import annotations

from pathlib import Path

import pymupdf

IMAGE_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp", ".tif": "tiff", ".tiff": "tiff"}
MAX_BYTES = 25 * 1024 * 1024


class UploadError(ValueError):
    pass


def to_pdf(data: bytes, filename: str, out: Path) -> dict:
    if len(data) > MAX_BYTES:
        raise UploadError("The file is larger than 25 MB.")
    ext = Path(filename or "").suffix.lower()
    info = {"kind": "pdf", "pages": 1, "note": ""}
    if ext in IMAGE_TYPES or data[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1", b"RIFF"):
        try:
            img = pymupdf.open(stream=data, filetype=IMAGE_TYPES.get(ext, "png"))
            pdf = pymupdf.open("pdf", img.convert_to_pdf())
        except Exception as e:
            raise UploadError(f"The image could not be read ({e}).")
        info["kind"] = "image"
    else:
        try:
            pdf = pymupdf.open(stream=data, filetype="pdf")
        except Exception:
            raise UploadError("The artwork must be a PDF or an image (PNG, JPG, WEBP, TIFF).")
        if pdf.needs_pass:
            raise UploadError("The PDF is password-protected.")
        if pdf.page_count == 0:
            raise UploadError("The PDF has no pages.")
        info["pages"] = pdf.page_count
        if 1 < pdf.page_count <= 4:
            pdf = impose(pdf)
            info["note"] = f"{info['pages']} pages laid side by side on one sheet so every panel is checked together."
        elif pdf.page_count > 4:
            info["note"] = f"The PDF has {pdf.page_count} pages; the first page is used."
            pdf.select([0])
    pdf.save(str(out), garbage=1, deflate=True)
    return info


def impose(src: pymupdf.Document, gap: float = 24.0) -> pymupdf.Document:
    """Lay pages 1..n side by side on one sheet (vector content kept as page objects). The page boxes
    are recorded in the metadata so the reader can name each one as a panel."""
    rects, x = [], 0.0
    h = max(p.rect.height for p in src)
    for p in src:
        rects.append(pymupdf.Rect(x, (h - p.rect.height) / 2, x + p.rect.width, (h + p.rect.height) / 2))
        x += p.rect.width + gap
    out = pymupdf.open()
    page = out.new_page(width=x - gap, height=h)
    for i, r in enumerate(rects):
        page.show_pdf_page(r, src, i)
    import json
    out.set_metadata({"keywords": "briefline-impose:" + json.dumps([[round(v, 2) for v in r] for r in rects])})
    return out
