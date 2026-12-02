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
        if pdf.page_count > 1:
            info["note"] = f"The PDF has {pdf.page_count} pages; the first page is used."
            pdf.select([0])
    pdf.save(str(out), garbage=1, deflate=True)
    return info
