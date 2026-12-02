"""Computer-vision checks on rendered artwork and its vector geometry.

- UPC-A / EAN-13 decoding straight from the bar geometry (no barcode library, no guessing).
- Lowercase "o" / x-height measured from rendered ink, in inches (21 CFR 101.2(c): at least 1/16 in).
- Text/background contrast from sampled pixels (WCAG ratio).
- Pixel diff between two versions with connected components, to prove only approved regions changed.
"""
from __future__ import annotations

from collections import deque

import numpy as np
import pymupdf

L_CODES = {"0001101": 0, "0011001": 1, "0010011": 2, "0111101": 3, "0100011": 4,
           "0110001": 5, "0101111": 6, "0111011": 7, "0110111": 8, "0001011": 9}
R_CODES = {"".join("1" if b == "0" else "0" for b in k): v for k, v in L_CODES.items()}
G_CODES = {k[::-1]: v for k, v in R_CODES.items()}  # EAN-13 even-parity set
EAN_FIRST = {"LLLLLL": 0, "LLGLGG": 1, "LLGGLG": 2, "LLGGGL": 3, "LGLLGG": 4, "LGGLLG": 5, "LGGGLL": 6, "LGLGLG": 7,
             "LGLGGL": 8, "LGGLGL": 9}


def _img(page: pymupdf.Page, dpi: int, clip=None, gray=False) -> np.ndarray:
    pix = page.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB, annots=False)
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    return arr[:, :, 0] if gray else arr[:, :, :3]


# ------------------------------------------------------------------------------- barcode

def decode_upca(page: pymupdf.Page, bbox) -> dict:
    """Decode a UPC-A symbol from its filled bar rectangles."""
    region = pymupdf.Rect(bbox)
    bars = sorted((pymupdf.Rect(d["rect"]) for d in page.get_drawings()
                   if d.get("fill") is not None and region.contains(d["rect"]) and d["rect"].height > 10),
                  key=lambda r: r.x0)
    if len(bars) < 20:
        return {"ok": False, "reason": "bars not found"}
    merged = [pymupdf.Rect(bars[0])]
    for r in bars[1:]:
        if r.x0 - merged[-1].x1 < 0.05:
            merged[-1] |= r
        else:
            merged.append(pymupdf.Rect(r))
    x0, x1 = merged[0].x0, merged[-1].x1
    mod = (x1 - x0) / 95.0
    bits = []
    for i in range(95):
        cx = x0 + (i + 0.5) * mod
        bits.append("1" if any(b.x0 <= cx <= b.x1 for b in merged) else "0")
    s = "".join(bits)
    if s[:3] != "101" or s[45:50] != "01010" or s[92:] != "101":
        return {"ok": False, "reason": "guard patterns not found", "module_pt": round(mod, 3)}
    digits, parity = [], ""
    for i in range(6):
        seg = s[3 + 7 * i: 10 + 7 * i]
        digits.append(L_CODES.get(seg, G_CODES.get(seg)))
        parity += "L" if seg in L_CODES else "G"
    for i in range(6):
        digits.append(R_CODES.get(s[50 + 7 * i: 57 + 7 * i]))
    first = EAN_FIRST.get(parity)
    if None in digits or first is None:
        return {"ok": False, "reason": "unreadable symbol", "module_pt": round(mod, 3)}
    full = ([first] if first else []) + digits  # all-L parity is UPC-A (EAN-13 with a leading 0)
    body = full[:-1]
    check = (10 - sum(v * (3 if i % 2 == 0 else 1) for i, v in enumerate(reversed(body))) % 10) % 10
    code = "".join(map(str, full))
    x_mag = mod / (0.33 * 72 / 25.4)  # nominal module 0.33 mm
    pretty = f"{code[0]} {code[1:6]} {code[6:11]} {code[11]}" if len(code) == 12 else f"{code[0]} {code[1:7]} {code[7:]}"
    return {"ok": True, "code": code, "symbology": "UPC-A" if len(code) == 12 else "EAN-13", "pretty": pretty,
            "check_ok": check == full[-1], "module_mm": round(mod * 25.4 / 72, 3), "magnification": round(x_mag, 2),
            "width_mm": round((x1 - x0) * 25.4 / 72, 1)}


# ------------------------------------------------------------------------------- type size

def lowercase_height_in(page: pymupdf.Page, bbox, dpi: int = 1200) -> float | None:
    """Height of the lowercase "o" measured from rendered ink (21 CFR 101.2(c) measures this letter).

    Each "o" glyph is located through the PDF character boxes, rendered alone at high resolution, and
    its ink rows counted. Falls back to other x-height letters when the text has no "o"."""
    raw = page.get_text("rawdict", clip=pymupdf.Rect(bbox) + (-1, -1, 1, 1))
    chars = [c for b in raw["blocks"] for l in b.get("lines", []) for sp in l["spans"] for c in sp["chars"]]
    for letters in ("o", "xzvwnmuace"):
        picks = [c for c in chars if c["c"] in letters][:8]
        if picks:
            break
    else:
        return None
    heights = []
    for c in picks:
        r = pymupdf.Rect(c["bbox"])
        g = _img(page, dpi, clip=r, gray=True)
        if g.size == 0:
            continue
        ink = np.abs(g.astype(int) - int(np.percentile(g, 90))) > 70
        cols = ink.sum(axis=1)
        rows = np.where(cols > 0)[0]
        if len(rows):
            heights.append((rows[-1] - rows[0] + 1) / dpi)
    return float(np.median(heights)) if heights else None


def cap_height_in(page: pymupdf.Page, bbox, dpi: int = 600) -> float | None:
    g = _img(page, dpi, clip=pymupdf.Rect(bbox), gray=True)
    if g.size == 0:
        return None
    ink = np.abs(g.astype(int) - int(np.median(g))) > 60
    rows = np.where(ink.sum(axis=1) > 0)[0]
    return (rows[-1] - rows[0] + 1) / dpi if len(rows) else None


# ------------------------------------------------------------------------------- contrast

def _lin(c):
    c = c / 255.0
    return np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def luminance(rgb) -> float:
    r, g, b = _lin(np.array(rgb, dtype=float))
    return float(0.2126 * r + 0.7152 * g + 0.0722 * b)


def contrast_ratio(a, b) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def text_contrast(page: pymupdf.Page, bbox, text_rgb) -> float | None:
    img = _img(page, 72, clip=pymupdf.Rect(bbox))
    if img.size == 0:
        return None
    px = img.reshape(-1, 3).astype(int)
    tr = np.array(text_rgb)
    far = px[np.abs(px - tr).sum(axis=1) > 90]
    if len(far) < 5:
        return None
    vals, counts = np.unique((far // 8) * 8 + 4, axis=0, return_counts=True)
    bg = vals[counts.argmax()]
    return contrast_ratio(text_rgb, bg)


# ------------------------------------------------------------------------------- pixel diff

def diff_regions(a: pymupdf.Page, b: pymupdf.Page, dpi: int = 50, block: int = 3, thresh: int = 36):
    """Changed regions between two renders, as PDF-point rectangles (connected components on a block grid)."""
    ia, ib = _img(a, dpi), _img(b, dpi)
    h, w = min(ia.shape[0], ib.shape[0]), min(ia.shape[1], ib.shape[1])
    d = np.abs(ia[:h, :w].astype(int) - ib[:h, :w].astype(int)).max(axis=2) > thresh
    gh, gw = h // block, w // block
    grid = d[:gh * block, :gw * block].reshape(gh, block, gw, block).any(axis=(1, 3))
    seen = np.zeros_like(grid, dtype=bool)
    k = 72.0 / dpi * block
    regions = []
    for y in range(gh):
        for x in range(gw):
            if grid[y, x] and not seen[y, x]:
                q = deque([(y, x)])
                seen[y, x] = True
                ys, xs = [y], [x]
                while q:
                    cy, cx = q.popleft()
                    for ny in range(cy - 2, cy + 3):  # 2-block reach joins letters of one word
                        for nx in range(cx - 2, cx + 3):
                            if 0 <= ny < gh and 0 <= nx < gw and grid[ny, nx] and not seen[ny, nx]:
                                seen[ny, nx] = True
                                q.append((ny, nx))
                                ys.append(ny)
                                xs.append(nx)
                regions.append({"bbox": (min(xs) * k, min(ys) * k, (max(xs) + 1) * k, (max(ys) + 1) * k),
                                "cells": [((x_ + 0.5) * k, (y_ + 0.5) * k) for y_, x_ in zip(ys, xs)]})
    mask = d
    return regions, mask


def diff_overlay_png(a_pdf: str, b_pdf: str, regions_ok, regions_bad, dpi: int = 60) -> bytes:
    """Render v2 with changed pixels tinted, approved regions boxed green, unexpected ones red."""
    da, db = pymupdf.open(a_pdf)[0], pymupdf.open(b_pdf)[0]
    ia, ib = _img(da, dpi), _img(db, dpi)
    h, w = min(ia.shape[0], ib.shape[0]), min(ia.shape[1], ib.shape[1])
    d = np.abs(ia[:h, :w].astype(int) - ib[:h, :w].astype(int)).max(axis=2) > 36
    out = (ib[:h, :w].astype(float) * 0.45 + 255 * 0.55).astype(np.uint8)
    out[d] = (np.array([255, 60, 140]) * 0.85 + ib[:h, :w][d] * 0.15).astype(np.uint8)
    pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, out.tobytes(), False)
    doc = pymupdf.open()
    page = doc.new_page(width=w, height=h)
    page.insert_image(page.rect, pixmap=pix)
    k = dpi / 72.0
    for rects, col in ((regions_ok, (0.05, 0.6, 0.3)), (regions_bad, (0.85, 0.1, 0.1))):
        for r in rects:
            page.draw_rect(pymupdf.Rect(r[0] * k, r[1] * k, r[2] * k, r[3] * k), color=col, width=1.4)
    return page.get_pixmap().tobytes("png")
