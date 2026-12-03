"""Normalise artwork uploads to one PDF page: PDF and PDF-compatible .ai pass through (2-4 pages imposed),
SVG converts as vector, images (PNG, JPG, WEBP, TIFF incl. multi-page) become a one-page PDF.
Native or PostScript files get a clear message saying how to export them."""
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
    if ext in (".eps", ".ps") or data[:4] == b"%!PS":
        raise UploadError("EPS/PostScript is not read directly. Export the artwork as PDF (PDF/X) from your design tool.")
    if ext in (".indd", ".psd", ".cdr"):
        raise UploadError(f"{ext} is a native design file. Export it as PDF (PDF/X) and upload that.")
    if ext == ".ai" and not data.lstrip()[:5].startswith(b"%PDF"):
        raise UploadError("This Illustrator file was saved without PDF compatibility. Re-save with "
                          "‘Create PDF Compatible File’ on, or export as PDF.")
    if ext == ".svg" or data.lstrip()[:5] in (b"<?xml", b"<svg ") and b"<svg" in data[:2000]:
        try:
            svg = pymupdf.open(stream=data, filetype="svg")
            pdf = pymupdf.open("pdf", svg.convert_to_pdf())  # vector paths and text stay vector
        except Exception as e:
            raise UploadError(f"The SVG could not be read ({e}).")
        info["kind"] = "svg"
        pdf.save(str(out), garbage=1, deflate=True)
        return info
    if ext in IMAGE_TYPES or data[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1", b"RIFF"):
        try:
            img = pymupdf.open(stream=data, filetype=IMAGE_TYPES.get(ext, "png"))
            if img.page_count > 1:  # multi-page TIFF: first page
                info["note"] = f"The image has {img.page_count} pages; the first is used."
                img.select([0])
            pdf = pymupdf.open("pdf", img.convert_to_pdf())
        except Exception as e:
            raise UploadError(f"The image could not be read ({e}).")
        info["kind"] = "image"
    else:
        try:
            pdf = pymupdf.open(stream=data, filetype="pdf")
        except Exception:
            raise UploadError("The artwork must be a PDF, an Illustrator file saved PDF-compatible, an SVG, "
                              "or an image (PNG, JPG, WEBP, TIFF).")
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
