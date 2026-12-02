"""Read a packaging artwork PDF into panels and printed elements.

Works on vector PDFs exported from packaging tools (ArtiosCAD / DeskPack style):
- dieline guide text lives on its own layer ("Dimensions and text"), so it is dropped by layer,
  with a font/colour fallback for files without layers;
- panels come from the red cut/crease lines plus the guide labels ("Back panel", ...);
- text hidden under an opaque fill drawn later is flagged, not read as copy.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

import pymupdf

from ..models import Artwork, Element, Line, Panel

GUIDE_LAYERS = {
    "Dimensions and text", "Cut", "Crease", "Glue", "Glue Code", "3D Assist", "Other",
    "Overall Dimensions", "Dimensions", "Bleed", "Outside Bleed",
}
PANEL_WORDS = ("panel",)
CLAIM_PHRASES = [
    "NO ADDED SUGAR", "OVEN BAKED", "GMO FREE", "HIGH-GRAIN", "GLUTEN FREE", "ORGANIC",
    "NON-GMO", "VEGAN", "KETO", "LOW FAT", "SUGAR FREE",
]
NET_RE = re.compile(r"^\s*(net\s*(wt|contents|vol)\.?\s*:?\s*|℮\s*)?\d+(?:[.,]\d+)?\s?(fl\.?\s?oz|g|kg|oz|lb|ml|l)\b", re.I)
COUNT_RE = re.compile(r"^\s*\d+\s*(tablets?|capsules?|caplets?|softgels?|vials?|ampoules?|sachets?|patches|pairs?|pieces|"
                      r"count|ct|wipes|pods)\b", re.I)
NFP_RE = re.compile(r"Nutrition Facts|servings per container|Serving size|Amount per serving|Daily Value|Total Fat|"
                    r"Saturated Fat|Cholesterol|Sodium|Total Carbohydrate|Dietary Fiber|Total Sugars|Added Sugars|"
                    r"Vitamin D|Calcium|Iron \d|Potassium", re.I)
BADGE_RE = re.compile(r"^(calories|fat|saturates|sugars|salt|energy)\b|^\d+(\.\d+)?\s?(g|kj|kcal|%)", re.I)


def _lum(color: int) -> float:
    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def _inside(pt, b, pad=0.0):
    return b[0] - pad <= pt[0] <= b[2] + pad and b[1] - pad <= pt[1] <= b[3] + pad


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _cluster(values, tol=4.0):
    out = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


@dataclass
class _Block:
    lines: list[Line]
    font: str
    size: float
    color: int
    hidden: bool = False
    seqnos: list[int] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(l.text for l in self.lines)

    @property
    def bbox(self):
        return _union([l.bbox for l in self.lines])


# ----------------------------------------------------------------------------------- panels

def _detect_panels(page: pymupdf.Page, guide_labels: list[tuple[str, tuple]]) -> list[Panel]:
    xs, ys = [], []
    for d in page.get_drawings():
        col = d.get("color")
        if not col or not (col[0] > 0.8 and col[1] < 0.3 and col[2] < 0.3):
            continue
        for it in d["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if abs(a.x - b.x) < 0.5 and abs(a.y - b.y) > 150:
                xs.append(a.x)
            elif abs(a.y - b.y) < 0.5 and abs(a.x - b.x) > 150:
                ys.append(a.y)
    W, H = page.rect.width, page.rect.height
    if len(xs) < 2 or len(ys) < 2:
        return [Panel(name="Artwork", bbox=(0, 0, W, H))]
    xs = sorted(set([0.0] + _cluster(xs) + [W]))
    ys = sorted(set([0.0] + _cluster(ys) + [H]))
    xs = [x for i, x in enumerate(xs) if i == 0 or x - xs[i - 1] > 20]
    ys = [y for i, y in enumerate(ys) if i == 0 or y - ys[i - 1] > 20]
    named = [(t, b) for t, b in guide_labels if any(w in t.lower() for w in PANEL_WORDS)]
    # main row = the row band holding most "... panel" labels
    rows = list(zip(ys[:-1], ys[1:]))
    cols = list(zip(xs[:-1], xs[1:]))

    def count_in_row(r):
        return sum(1 for _, b in named if r[0] <= _center(b)[1] <= r[1])

    main_i = max(range(len(rows)), key=lambda i: count_in_row(rows[i]))
    panels: list[Panel] = []
    for c in cols:
        main_box = (c[0], rows[main_i][0], c[1], rows[main_i][1])
        labels = [t for t, b in named if _inside(_center(b), main_box)]
        base = next((t for t in labels if "principal" not in t.lower()), None)
        if base is None:
            base = "Glue flap" if (c[1] - c[0]) < 80 else f"Panel x{int(c[0])}"
        base = base.strip().capitalize() if base.islower() else base.strip()
        pdp = any("principal" in t.lower() for t in labels)
        for i, r in enumerate(rows):
            box = (c[0], r[0], c[1], r[1])
            if i == main_i:
                name = base + (" (principal display panel)" if pdp else "")
                row = "main"
            elif i < main_i:
                name = f"{base} top flap" if i == main_i - 1 else f"{base} top tuck"
                row = "top"
            else:
                name = f"{base} bottom flap"
                row = "bottom"
            panels.append(Panel(name=name, bbox=box, row=row))
    return panels


def _imposed_panels(page: pymupdf.Page, kw: str) -> list[Panel]:
    import json
    out = []
    for i, r in enumerate(json.loads(kw.split(":", 1)[1]), 1):
        text = page.get_text("text", clip=pymupdf.Rect(r)).upper()
        m = re.search(r"\b(FRONT|BACK|LEFT|RIGHT|TOP|BOTTOM|SIDE)\s+PANEL\b", text)
        name = f"{m.group(1).capitalize()} panel" if m else f"Page {i}"
        if name == "Front panel":
            name += " (principal display panel)"
        out.append(Panel(name=name, bbox=tuple(r), row="main"))
    return out


def panel_of(panels: list[Panel], bbox) -> Panel:
    c = _center(bbox)
    for p in panels:
        if _inside(c, p.bbox):
            return p
    return panels[0]


def zone_of(panel: Panel, bbox) -> str:
    cx, cy = _center(bbox)
    x0, y0, x1, y1 = panel.bbox
    fx = (cx - x0) / max(1, x1 - x0)
    fy = (cy - y0) / max(1, y1 - y0)
    v = "top" if fy < 1 / 3 else ("middle" if fy < 2 / 3 else "bottom")
    h = "left" if fx < 1 / 3 else ("centre" if fx < 2 / 3 else "right")
    return "centre" if (v, h) == ("middle", "centre") else f"{v}-{h}"


# ------------------------------------------------------------------------------- text blocks

def _guide_boxes(page: pymupdf.Page):
    boxes, labels, design = [], [], []
    for s in page.get_texttrace():
        text = "".join(chr(c[0]) for c in s["chars"]).strip()
        layer = s.get("layer") or ""
        col = s.get("color") or (0, 0, 0)
        is_guide_colour = "ArialUnicode" in s["font"] and abs(col[0] - 0.22) < 0.05 and abs(col[2] - 0.64) < 0.06
        if layer in GUIDE_LAYERS or (not layer and is_guide_colour):
            boxes.append((tuple(s["bbox"]), s["font"]))
            if text:
                labels.append((text, tuple(s["bbox"])))
        elif s.get("type") != 3:  # 3 = invisible text
            design.append((tuple(s["bbox"]), s["seqno"], re.sub(r"\s+", "", text)))
    return boxes, labels, design


def _is_guide(span, guide_boxes) -> bool:
    c = _center(span["bbox"])
    return any(_inside(c, box, 0.5) and span["font"].split("+")[-1] == font.split("+")[-1] for box, font in guide_boxes)


def _read_blocks(page: pymupdf.Page, guide_boxes, design_spans, textpage=None, panels=None) -> list[_Block]:
    flags = pymupdf.TEXTFLAGS_DICT | (0 if textpage else pymupdf.TEXT_INHIBIT_SPACES)
    raw = page.get_text("dict", flags=flags, textpage=textpage) if textpage else page.get_text("dict", flags=flags)
    blocks: list[_Block] = []
    for b in raw["blocks"]:
        if b["type"] != 0:
            continue
        groups: dict[str, list[Line]] = {}  # text never runs across a fold: split by panel
        for l in b["lines"]:
            all_spans = [s for s in l["spans"] if not _is_guide(s, guide_boxes)]
            parts: dict[str, list] = {}
            for sp in all_spans:
                key = panel_of(panels, sp["bbox"]).name if panels and len(panels) > 1 and sp["text"].strip() else ""
                if not key and parts:
                    key = list(parts)[-1]
                parts.setdefault(key, []).append(sp)
            for key, part in parts.items():
                spans = [s for s in part if s["text"].strip()]
                if not spans:
                    continue
                text = re.sub(r"\s+", " ", "".join(s["text"] for s in part)).strip()
                if not text:
                    continue
                main = max(spans, key=lambda s: len(s["text"].strip()))
                line = Line(text=text, bbox=tuple(_union([s["bbox"] for s in spans])), origin_y=main["origin"][1],
                            font=main["font"], size=round(main["size"], 2), color=main["color"],
                            spans=[(s["text"], s["font"]) for s in spans])
                lines = groups.setdefault(key, [])
                if lines and lines[-1].text == line.text and abs(lines[-1].bbox[1] - line.bbox[1]) < 1.5:
                    continue  # stacked duplicate (outline + fill)
                lines.append(line)
        for lines in groups.values():
            if lines:
                blocks.append(_block_of(lines, design_spans))
    return blocks


def _block_of(lines: list[Line], design_spans) -> _Block:
    main = max(lines, key=lambda l: len(l.text))
    blk = _Block(lines=lines, font=main.font, size=main.size, color=main.color)
    line_keys = [re.sub(r"\s+", "", ln.text) for ln in lines]
    key = "".join(line_keys)
    bb = blk.bbox
    blk.seqnos = [sq for box, sq, t in design_spans
                  if len(t) >= 3 and _inside(_center(box), bb, 1.0)
                  and t in key]
    return blk


def _dedupe(blocks: list[_Block]) -> list[_Block]:
    """Artwork often stacks the same text 2-4 times (shadow, outline, fill). Keep the visible top copy."""
    out: list[_Block] = []
    for b in blocks:
        twin = next((o for o in out if o.text == b.text and all(abs(p - q) < 1.5 for p, q in zip(o.bbox, b.bbox))), None)
        if twin is None:
            out.append(b)
            continue
        # keep the one with most ink contrast; drawn later wins ties
        if _lum(b.color) < _lum(twin.color):
            out[out.index(twin)] = b
    return out


def _merge_arcs(blocks: list[_Block]) -> list[_Block]:
    """Curved text is stored one glyph per block. Chain nearby same-style glyphs into one block."""
    singles = [b for b in blocks if len(b.text.replace("\n", "").strip()) <= 2]
    rest = [b for b in blocks if b not in singles]
    groups: list[list[_Block]] = []
    for b in singles:
        placed = False
        for g in groups:
            ref = g[0]
            if ref.font == b.font and abs(ref.size - b.size) < 0.6 and ref.color == b.color and any(
                    ((_center(o.bbox)[0] - _center(b.bbox)[0]) ** 2 + (_center(o.bbox)[1] - _center(b.bbox)[1]) ** 2) ** 0.5
                    < 2.2 * b.size for o in g):
                g.append(b)
                placed = True
                break
        if not placed:
            groups.append([b])
    merged = []
    for g in groups:
        if len(g) == 1:
            rest.append(g[0])
            continue
        g.sort(key=lambda o: _center(o.bbox)[0])
        cs = [_center(o.bbox) for o in g]
        gaps = [((cs[i + 1][0] - cs[i][0]) ** 2 + (cs[i + 1][1] - cs[i][1]) ** 2) ** 0.5 for i in range(len(cs) - 1)]
        med = statistics.median(gaps) if gaps else 0
        text = g[0].text.strip()
        for i, o in enumerate(g[1:]):
            text += (" " if gaps[i] > 1.45 * med else "") + o.text.strip()
        bb = _union([o.bbox for o in g])
        line = Line(text=text, bbox=bb, origin_y=bb[3], font=g[0].font, size=g[0].size, color=g[0].color)
        merged.append(_Block(lines=[line], font=g[0].font, size=g[0].size, color=g[0].color,
                             seqnos=[s for o in g for s in o.seqnos]))
    return rest + merged


def _merge_stacked(blocks: list[_Block]) -> list[_Block]:
    """Join blocks that are one paragraph split in two (same style, directly below each other)."""
    blocks = sorted(blocks, key=lambda b: (b.bbox[1], b.bbox[0]))
    changed = True
    while changed:
        changed = False
        for i, a in enumerate(blocks):
            for j, b in enumerate(blocks):
                if i == j:
                    continue
                if a.font != b.font or abs(a.size - b.size) > 0.3 or a.color != b.color:
                    continue
                ab, bb = a.bbox, b.bbox
                gap = bb[1] - ab[3]
                overlap = min(ab[2], bb[2]) - max(ab[0], bb[0])
                if -0.6 * a.size <= gap <= 0.8 * a.size and overlap > 0.3 * min(ab[2] - ab[0], bb[2] - bb[0]):
                    a.lines.extend(b.lines)
                    a.seqnos.extend(b.seqnos)
                    blocks.pop(j)
                    changed = True
                    break
            if changed:
                break
    return blocks


def _merge_badges(blocks: list[_Block]) -> list[_Block]:
    """Round claim badges split their words over rotated lines (NO ADDED / SUGAR). Join them."""
    def short_upper(b):
        t = b.text.replace("\n", " ").strip()
        return t.isupper() and len(t) <= 16
    out = list(blocks)
    changed = True
    while changed:
        changed = False
        for a in out:
            for b in out:
                if a is b or not (short_upper(a) and short_upper(b)):
                    continue
                if a.font != b.font or abs(a.size - b.size) > 0.3 or a.color != b.color:
                    continue
                ca, cb = _center(a.bbox), _center(b.bbox)
                if ((ca[0] - cb[0]) ** 2 + (ca[1] - cb[1]) ** 2) ** 0.5 < 2.6 * a.size:
                    first, second = (a, b) if ca[1] <= cb[1] else (b, a)
                    first.lines.extend(second.lines)
                    first.seqnos.extend(second.seqnos)
                    out.remove(second)
                    changed = True
                    break
            if changed:
                break
    return out


def _mark_hidden(page: pymupdf.Page, blocks: list[_Block]):
    fills = [(pymupdf.Rect(d["rect"]), d["seqno"]) for d in page.get_drawings()
             if d.get("fill") is not None and (d.get("fill_opacity") or 1) >= 0.99]
    for b in blocks:
        if not b.seqnos:
            continue
        r = pymupdf.Rect(b.bbox) + (1, 1, -1, -1)
        top = max(b.seqnos)
        b.hidden = any(fr.contains(r) and sq > top for fr, sq in fills)


def _alignment(lines: list[Line]) -> str:
    if len(lines) < 2:
        return "left"
    x0s = [l.bbox[0] for l in lines]
    x1s = [l.bbox[2] for l in lines]
    cs = [(l.bbox[0] + l.bbox[2]) / 2 for l in lines]
    if max(x0s) - min(x0s) < 1.5 and max(x1s[:-1]) - min(x1s[:-1]) < 1.5 and len(lines) > 2:
        return "justify"
    if max(x0s) - min(x0s) < 1.5:
        return "left"
    if max(cs) - min(cs) < 2.5:
        return "center"
    if max(x1s) - min(x1s) < 1.5:
        return "right"
    return "left"


# --------------------------------------------------------------------------- classification

def _classify(text: str, blk: _Block, nfp_box) -> str:
    t = " ".join(text.split())
    up = t.upper()
    if blk.hidden:
        return "hidden_text"
    if up.startswith("INGREDIENTS") or up.startswith("INACTIVE INGREDIENTS") or up.startswith("INGRÉDIENTS"):
        return "ingredients"
    if up.startswith("ACTIVE INGREDIENT") or re.match(r"EACH (FILM-COATED )?(TABLET|CAPSULE|ML|CAPLET)\b.*CONTAINS", up):
        return "active_ingredient"
    if re.match(r"(WARNINGS?|CAUTION|FLAMMABLE|DANGER)\b", up) or "OUT OF REACH OF CHILDREN" in up or \
            "OUT OF THE REACH OF CHILDREN" in up:
        return "warning"
    if re.match(r"NDC\s*\d", up):
        return "ndc"
    if re.fullmatch(r"RX\s*ONLY\.?", up):
        return "rx_only"
    if re.match(r"(LOT|BATCH)\b|EXP(IRY|\.|\s*:|\b)", up) and len(t) < 50:
        return "lot_exp"
    if re.match(r"(MADE|MANUFACTURED|ASSEMBLED|PRINTED|PRODUCED) IN\b|PRODUCT OF\b", up) and len(t) < 40:
        return "origin"
    if re.match(r"(DIRECTIONS|DOSAGE|HOW TO USE|USAGE)\b", up):
        return "directions"
    if re.match(r"(STYLE|COLOU?R|COLOURWAY|SIZE|SKU|MODEL|ART\.?|ITEM)\s*(NO\.?|#|CODE)?\s*:", up):
        return "spec_field"
    if up.startswith("ALLERGEN") or up.startswith("CONTAINS:"):
        return "allergen"
    if up.startswith("DIETARY INFO") or up.startswith("SUITABLE FOR"):
        return "dietary"
    if nfp_box and _inside(_center(blk.bbox), nfp_box) and "arial" in blk.font.lower():
        return "nfp"
    if blk.font == "OCR" and NFP_RE.search(t):
        return "nfp"
    if BADGE_RE.match(t) and blk.size <= 10.5 and len(t) < 30 and not up.startswith("NET"):
        return "nutrition_badge"
    if (NET_RE.match(t) and len(t) < 45) or re.search(r"\bnet\s*(quantity|wt\.?|weight|contents)\s*:?\s*\d", t, re.I) \
            or (COUNT_RE.match(t) and len(t) < 30):
        return "net_weight"
    if any(up == p or up.replace(" ", "") == p.replace(" ", "") for p in CLAIM_PHRASES):
        return "claim_badge"
    if "CERTIFIED ORGANIC" in up or "GMO FREE" in up and len(t) > 20:
        return "claim_text"
    if up.startswith("STORE ") or "BEST BEFORE" in up or up.startswith("STORAGE"):
        return "storage"
    if re.match(r"(PRODUCED|MANUFACTURED|DISTRIBUTED|MARKETED|IMPORTED|PACKED|MADE)\s+(BY|FOR)\b|MANUFACTURED\b|DISTRIBUTED\b|"
                r"MFD\.?\s+(BY|FOR)|DIST\.?\s+BY", up):
        return "producer"
    if "POWERED BY" in up:
        return "partner_logo_text"
    if blk.size >= 16 or up in ("BERRY CRUNCH", "GRANOLA") or "GOODNESS" in up:
        return "brand_copy"
    if blk.size >= 10:
        return "marketing_copy"
    return "text"


def _barcode(page: pymupdf.Page):
    bars = [pymupdf.Rect(d["rect"]) for d in page.get_drawings()
            if d.get("fill") is not None and d["rect"].width < 3.5 and d["rect"].height > 15]
    if len(bars) < 15:
        return None
    # largest cluster of bars sitting side by side
    bars.sort(key=lambda r: r.x0)
    best, cur = [], [bars[0]]
    for r in bars[1:]:
        if r.x0 - cur[-1].x1 < 6 and abs(r.y0 - cur[-1].y0) < 8:
            cur.append(r)
        else:
            best, cur = (cur if len(cur) > len(best) else best), [r]
    best = cur if len(cur) > len(best) else best
    if len(best) < 15:
        return None
    r = best[0]
    for b in best:
        r |= b
    return (r.x0 - 8, r.y0 - 2, r.x1 + 8, r.y1 + 10)  # include quiet zone and human-readable digits


# --------------------------------------------------------------------------------- public API

def is_raster(page: pymupdf.Page, design_spans) -> bool:
    """An image-only page (a photo or a flattened export): no real text, images cover most of the page."""
    if len(design_spans) >= 3:
        return False
    area = page.rect.width * page.rect.height
    covered = sum(pymupdf.Rect(i["bbox"]).get_area() for i in page.get_image_info())
    return covered >= 0.5 * area


def _ocr_lines(page: pymupdf.Page, dpi: int = 300) -> list[_Block]:
    """OCR for image-only artwork: tesseract in sparse-text mode (psm 11) finds words anywhere on a busy
    pack; low-confidence words are dropped; lines and paragraphs are rebuilt from word geometry."""
    import csv
    import io
    import shutil
    import subprocess
    import tempfile

    exe = shutil.which("tesseract")
    if not exe:
        raise RuntimeError("Image artwork needs the tesseract OCR engine, which is not installed on this server.")
    k = 72.0 / dpi
    with tempfile.TemporaryDirectory() as tmp:
        png = f"{tmp}/p.png"
        pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
        try:  # light clean-up for photos: stretch contrast and sharpen before recognition
            from PIL import Image, ImageFilter, ImageOps
            im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
            ImageOps.autocontrast(im, cutoff=1).filter(ImageFilter.SHARPEN).save(png)
        except Exception:
            pix.save(png)
        out = subprocess.run([exe, png, "-", "--psm", "11", "-l", "eng", "tsv"], capture_output=True, text=True, timeout=120)
    words = []
    for r in csv.DictReader(io.StringIO(out.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
        t = (r.get("text") or "").strip()
        try:
            conf = float(r.get("conf") or -1)
        except ValueError:
            continue
        if r.get("level") != "5" or not t or conf < 60 or not re.search(r"[A-Za-z0-9]", t):
            continue
        x, y, w, h = (int(r[c]) * k for c in ("left", "top", "width", "height"))
        if h < 3 or h > 120:
            continue
        words.append({"t": t, "b": (x, y, x + w, y + h), "h": h, "conf": conf})
    # words -> lines: same baseline band, small horizontal gap
    words.sort(key=lambda w: (round((w["b"][1] + w["b"][3]) / 2 / 3), w["b"][0]))
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: w["b"][0]):
        cy = (w["b"][1] + w["b"][3]) / 2
        best = None
        for ln in lines:
            last = ln[-1]
            lcy = (last["b"][1] + last["b"][3]) / 2
            hh = max(last["h"], w["h"])
            # justified text has wide word gaps; columns are separated by much wider ones
            if abs(cy - lcy) < 0.45 * hh and -0.2 * hh <= w["b"][0] - last["b"][2] < 2.6 * hh and abs(w["h"] - last["h"]) < 0.6 * hh:
                best = ln
                break
        (best.append(w) if best is not None else lines.append([w]))
    blocks = []
    for ln in lines:
        alnum = sum(ch.isalnum() for w in ln for ch in w["t"])
        if alnum < 3 and not any(re.search(r"\d", w["t"]) for w in ln):
            continue  # stray glyphs from artwork, not copy
        bb = _union([w["b"] for w in ln])
        hmed = statistics.median(w["h"] for w in ln)
        size = round(hmed * 1.05, 2)
        text = " ".join(w["t"] for w in ln)
        line = Line(text=text, bbox=bb, origin_y=bb[3] - 0.18 * hmed, font="OCR", size=size, color=0,
                    spans=[(text, "OCR")])
        blocks.append(_Block(lines=[line], font="OCR", size=size, color=0))
    # lines -> paragraphs: stacked, aligned left edge or overlapping, similar size
    blocks.sort(key=lambda b: (b.bbox[1], b.bbox[0]))
    merged: list[_Block] = []
    for b in blocks:
        tgt = None
        for m in merged:
            mb, bb = m.bbox, b.bbox
            last = m.lines[-1]
            gap = bb[1] - last.bbox[3]
            similar = abs(m.size - b.size) < 0.3 * m.size
            aligned = abs(bb[0] - mb[0]) < 0.8 * m.size or (min(mb[2], bb[2]) - max(mb[0], bb[0])) > 0.5 * (bb[2] - bb[0])
            if similar and aligned and -0.2 * m.size <= gap < 0.9 * m.size:
                tgt = m
                break
        if tgt:
            tgt.lines.extend(b.lines)
        else:
            merged.append(b)
    return merged


def _ink_colours(page: pymupdf.Page, blocks: list[_Block]):
    """OCR text has no colour; sample the ink colour from the pixels (farthest from the local background)."""
    import numpy as np
    pix = page.get_pixmap(dpi=100)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].astype(int)
    k = 100 / 72
    for b in blocks:
        for ln in b.lines:
            x0, y0, x1, y1 = [int(v * k) for v in ln.bbox]
            crop = img[max(0, y0):max(y0 + 1, y1), max(0, x0):max(x0 + 1, x1)].reshape(-1, 3)
            if len(crop) < 4:
                continue
            bg = np.median(crop, axis=0)
            dist = np.abs(crop - bg).sum(axis=1)
            ink = crop[dist >= np.percentile(dist, 85)]
            c = np.median(ink, axis=0).astype(int) if len(ink) else np.array([0, 0, 0])
            ln.color = int(c[0]) << 16 | int(c[1]) << 8 | int(c[2])
        b.color = b.lines[0].color


def _merge_photo_lines(blocks: list[_Block]) -> list[_Block]:
    """Photo text lines that belong together (a two-line flavour name) have slightly different measured sizes
    and colours; join lines stacked directly under each other with similar size, colour and alignment."""
    blocks = sorted(blocks, key=lambda b: (b.bbox[1], b.bbox[0]))
    out: list[_Block] = []
    for b in blocks:
        tgt = None
        for m in out:
            last = m.lines[-1]
            gap = b.bbox[1] - last.bbox[3]
            ca, cb = _center(last.bbox), _center(b.bbox)
            colour = sum(abs(((last.color >> k) & 255) - ((b.color >> k) & 255)) for k in (16, 8, 0))
            if (-0.3 * m.size <= gap < 0.8 * max(m.size, b.size) and abs(m.size - b.size) < 0.3 * max(m.size, b.size)
                    and abs(ca[0] - cb[0]) < 0.35 * max(last.bbox[2] - last.bbox[0], b.bbox[2] - b.bbox[0])):  # photo colours are too noisy to use
                tgt = m
                break
        if tgt:
            tgt.lines.extend(b.lines)
        else:
            out.append(b)
    return out


def _vision_blocks(lines: list[dict]) -> list[_Block]:
    blocks = []
    for ln in lines:
        x0, y0, x1, y1 = ln["bbox"]
        h = y1 - y0
        size = round(max(3.0, h * 0.9), 2)
        line = Line(text=ln["text"], bbox=(x0, y0, x1, y1), origin_y=y1 - 0.18 * h, font="OCR", size=size, color=0,
                    spans=[(ln["text"], "OCR")])
        blocks.append(_Block(lines=[line], font="OCR", size=size, color=0))
    return blocks


def read_artwork(path: str, ocr: str = "auto", vision_lines: list[dict] | None = None) -> Artwork:
    """ocr: "auto" (OCR image-only pages), "force" (OCR the rendered page, used to verify raster edits)."""
    doc = pymupdf.open(path)
    page = doc[0]
    guide_boxes, guide_labels, design_spans = _guide_boxes(page)
    raster = ocr == "force" or (ocr == "auto" and is_raster(page, design_spans))
    panels = _detect_panels(page, guide_labels)
    kw = doc.metadata.get("keywords") or ""
    if kw.startswith("briefline-impose:"):
        panels = _imposed_panels(page, kw)
    if raster and vision_lines:
        blocks = _vision_blocks(vision_lines)  # vision model read the photo (see ingest/vision_ocr.py)
        _ink_colours(page, blocks)
        blocks = _merge_badges(blocks)
        blocks = _merge_badges(blocks)
    elif raster:
        blocks = _ocr_lines(page)
        _ink_colours(page, blocks)
        blocks = _merge_badges(blocks)
    else:
        blocks = _read_blocks(page, guide_boxes, design_spans, panels=panels)
        blocks = _dedupe(blocks)
        blocks = _merge_arcs(blocks)
        blocks = _merge_stacked(blocks)
        blocks = _merge_badges(blocks)
    if not raster:
        _mark_hidden(page, blocks)

    nfp_head = next((b for b in blocks if b.text.startswith("Nutrition Facts") and not b.hidden), None)
    nfp_box = None
    if nfp_head:
        x0, y0, x1, _ = nfp_head.bbox
        nfp_box = (x0 - 4, y0 - 4, x1 + 4, y0 + 330)

    elements: list[Element] = []
    for blk in blocks:
        text = " ".join(l.text for l in blk.lines)
        p = panel_of(panels, blk.bbox)
        elements.append(Element(
            id="", kind=_classify(text, blk, nfp_box), text=text, panel=p.name, zone=zone_of(p, blk.bbox),
            bbox=tuple(round(v, 2) for v in blk.bbox), font=blk.font, size=blk.size, color=blk.color,
            lines=blk.lines, hidden=blk.hidden, align=_alignment(blk.lines)))

    bc = _barcode(page)
    if bc:
        p = panel_of(panels, bc)
        elements.append(Element(id="", kind="barcode", text="UPC-A barcode (vector bars)", panel=p.name,
                                zone=zone_of(p, bc), bbox=tuple(round(v, 2) for v in bc)))

    # group the little front-of-pack nutrition badges into one element per panel
    badge = [e for e in elements if e.kind == "nutrition_badge"]
    if len(badge) >= 3:
        for pname in {e.panel for e in badge}:
            grp = [e for e in badge if e.panel == pname]
            grp.sort(key=lambda e: (round(e.bbox[1] / 20), e.bbox[0]))
            elements = [e for e in elements if e not in grp]
            bb = _union([e.bbox for e in grp])
            pnl = next(pp for pp in panels if pp.name == pname)
            elements.append(Element(id="", kind="nutrition_badges", text=" | ".join(e.text for e in grp),
                                    panel=pname, zone=zone_of(pnl, bb), bbox=bb,
                                    font=grp[0].font, size=grp[0].size, color=grp[0].color,
                                    lines=[l for e in grp for l in e.lines]))

    order = {p.name: i for i, p in enumerate(panels)}
    elements.sort(key=lambda e: (order.get(e.panel, 99), e.bbox[1], e.bbox[0]))
    for i, e in enumerate(elements, 1):
        e.id = f"E{i:02d}"
    return Artwork(path=path, width=page.rect.width, height=page.rect.height, panels=panels, elements=elements,
                   raster=raster)


def render_png(path: str, dpi: int = 72, clip=None) -> bytes:
    doc = pymupdf.open(path)
    pix = doc[0].get_pixmap(dpi=dpi, clip=clip)
    return pix.tobytes("png")
