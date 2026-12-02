"""Apply approved brief rows to the artwork PDF and produce a draft v2 + a redline proof.

Typesetting is done here, not by the LLM:
- the new copy is set in the font embedded in the PDF (subset fonts are checked glyph by glyph;
  words with missing glyphs fall back to a metric-close stand-in and are flagged);
- a fit solver finds the free space around the element (other elements, images and logos are
  obstacles, panel edges keep a safety margin) and shrinks the size only if it has to;
- paragraphs (the ingredient list) are re-broken and justified like the original.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pymupdf

from ..models import Artwork, BriefRow, Element

SAFE_MARGIN = 6.0  # pt kept clear of creases/cuts
MIN_SIZE = 5.5
DESIGN_LAYERS = {"DESIGN", "Main Design", "Artwork panel", "Artwork Panels", "UPC A"}


@dataclass
class ApplyResult:
    row_id: str
    mode: str  # exact_font | stand_in_font | partial_stand_in | cleared | marked_only | sheet | skipped | failed
    note: str = ""
    rect: tuple | None = None  # where the change landed (PDF pt)
    touched: list[tuple] = field(default_factory=list)  # every rect we removed or wrote
    font: str = ""
    size: float = 0.0
    original_size: float = 0.0


def _rgb(c: int):
    return ((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255


def _base(name: str) -> str:
    """Font identity without the subset prefix; spacing and hyphens vary between the font dict and the text layer
    ("Nimbus Sans Regular" vs "NimbusSans-Regular")."""
    return re.sub(r"[\s\-_,]", "", name.split("+")[-1]).lower()


def _disp(name: str) -> str:
    return name.split("+")[-1]


class FontBook:
    """Embedded fonts by base name, with glyph coverage checks and stand-ins."""

    def __init__(self, doc: pymupdf.Document, page: pymupdf.Page):
        self.page = page
        self.fonts: dict[str, tuple[bytes, pymupdf.Font]] = {}
        self.inserted: dict[str, str] = {}
        for f in doc.get_page_fonts(0, full=True):
            xref, base = f[0], _base(f[3])
            if base in self.fonts:
                continue
            try:
                buf = doc.extract_font(xref)[3]
                if buf:
                    self.fonts[base] = (buf, pymupdf.Font(fontbuffer=buf))
            except Exception:
                pass

    @staticmethod
    def stand_in(name: str) -> str:
        n = name.lower()
        bold = any(k in n for k in ("bold", "black", "semibold", "heavy"))
        return "hebo" if bold else "helv"

    def covers(self, name: str, text: str) -> bool:
        f = self.fonts.get(_base(name))
        if not f:
            return False
        return all(ch == " " or f[1].has_glyph(ord(ch)) for ch in text)

    def resolve(self, name: str, text: str) -> tuple[str, pymupdf.Font, bool]:
        """Return (page font alias, Font for metrics, is_exact)."""
        base = _base(name)
        if self.covers(base, text):
            alias = self.inserted.get(base)
            if not alias:
                alias = f"BL{len(self.inserted)}"
                self.page.insert_font(fontname=alias, fontbuffer=self.fonts[base][0])
                self.inserted[base] = alias
            return alias, self.fonts[base][1], True
        si = self.stand_in(base)
        return si, pymupdf.Font(si), False


def _drawings(page: pymupdf.Page):
    if not hasattr(page, "_bl_drawings"):
        page._bl_drawings = [d for d in page.get_drawings() if (d.get("layer") or "DESIGN") in DESIGN_LAYERS]
    return page._bl_drawings


def _core(b) -> pymupdf.Rect:
    """Text boxes include ascender/descender space; use the ink core so stacked lines don't block each other."""
    r = pymupdf.Rect(b)
    dy = max(0.8, 0.2 * r.height)
    return pymupdf.Rect(r.x0 + 0.5, r.y0 + dy, r.x1 - 0.5, r.y1 - dy)


def _obstacles(page: pymupdf.Page, art: Artwork, skip_ids: set[str], seed: pymupdf.Rect | None = None) -> list[pymupdf.Rect]:
    """Everything printed that new text must not run into: other text, images, logos and vector art.

    Shapes that contain the seed are containers (frames, cards, badges), not obstacles."""
    obs = [_core(e.bbox) for e in art.elements if not e.hidden and e.id not in skip_ids]
    area = page.rect.width * page.rect.height
    for img in page.get_image_info():
        r = pymupdf.Rect(img["bbox"])
        if r.width * r.height < 0.08 * area and not (seed and r.contains(seed)):
            obs.append(r)
    for d in _drawings(page):
        r = pymupdf.Rect(d["rect"])
        a = r.width * r.height
        if a < 8 or a > 0.03 * area or (seed and (r.contains(seed) or (r & seed).get_area() > 0.6 * seed.get_area())):
            continue
        if d.get("fill") is None and (d.get("width") or 0) < 0.6 and min(r.width, r.height) < 1.5:
            continue  # hairlines and rules are not blockers for sideways growth
        obs.append(r)
    return obs


def _container(page: pymupdf.Page, seed: pymupdf.Rect, panel: pymupdf.Rect) -> pymupdf.Rect:
    """Innermost filled shape that holds the element (e.g. the Nutrition Facts card)."""
    best = panel
    for d in _drawings(page):
        r = pymupdf.Rect(d["rect"])
        if d.get("fill") is None or not r.contains(seed + (-0.5, -0.5, 0.5, 0.5)):
            continue
        if r.get_area() < best.get_area() and r.get_area() > seed.get_area() * 1.5:
            best = r
    return best if best == panel else (best + (2, 2, -2, -2)) & panel


def _panel_rect(art: Artwork, el: Element) -> pymupdf.Rect:
    p = next((p for p in art.panels if p.name == el.panel), None)
    r = pymupdf.Rect(p.bbox) if p else pymupdf.Rect(0, 0, art.width, art.height)
    return r + (SAFE_MARGIN, SAFE_MARGIN, -SAFE_MARGIN, -SAFE_MARGIN)


def _free_box(seed: pymupdf.Rect, panel: pymupdf.Rect, obstacles: list[pymupdf.Rect], align: str,
              ink=None) -> pymupdf.Rect:
    """Grow the seed box sideways and downward until it touches an obstacle or the safe panel edge.
    `ink(rect)` (image artwork) reports printed pixels in a rect outside the seed."""
    box = pymupdf.Rect(seed)

    def blocked(r):
        if ink is not None and ink(r, seed):
            return True
        return any(r.intersects(o) and (r & o).get_area() > 0.5 for o in obstacles)

    step = 2.0
    grow_left = align in ("center", "right")
    for _ in range(400):
        moved = False
        cand = pymupdf.Rect(box.x0, box.y0, min(box.x1 + step, panel.x1), box.y1)
        if cand.x1 > box.x1 and not blocked(cand):
            box, moved = cand, True
        if grow_left:
            cand = pymupdf.Rect(max(box.x0 - step, panel.x0), box.y0, box.x1, box.y1)
            if cand.x0 < box.x0 and not blocked(cand):
                box, moved = cand, True
        if not moved:
            break
    for _ in range(200):
        cand = pymupdf.Rect(box.x0, box.y0, box.x1, min(box.y1 + step, panel.y1))
        # growing downward must clear the full height of the text below, not just its ink core
        if cand.y1 > box.y1 and not any(cand.intersects(o + (0, -2.5, 0, 0)) and (cand & (o + (0, -2.5, 0, 0))).get_area() > 0.5
                                        for o in obstacles):
            box = cand
        else:
            break
    if align == "center":  # keep the visual centre of the original element
        c = (seed.x0 + seed.x1) / 2
        half = min(c - box.x0, box.x1 - c)
        box = pymupdf.Rect(c - half, box.y0, c + half, box.y1)
    return box


def _wrap(words: list[str], font: pymupdf.Font, size: float, width: float) -> list[list[str]]:
    lines, cur = [], []
    for w in words:
        trial = " ".join(cur + [w])
        if cur and font.text_length(trial, fontsize=size) > width:
            lines.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def _balanced(text: str, font, size, width, max_lines: int | None) -> list[str]:
    """Line breaks with minimum raggedness: same number of lines as a greedy wrap, but the
    narrowest measure that keeps that count and the most even line lengths (no widows)."""
    words = re.findall(r"\([^)]*\)|\S+", text)  # keep "(1 LB 5.2 OZ)" together
    greedy = _wrap(words, font, size, width)
    if len(greedy) < 2:
        return [" ".join(l) for l in greedy]
    best, best_cost = greedy, None
    w = width
    while w > width * 0.45:
        cand = _wrap(words, font, size, w)
        if len(cand) != len(greedy):
            break
        lens = [font.text_length(" ".join(l), fontsize=size) for l in cand]
        cost = sum((max(lens) - x) ** 2 for x in lens[:-1]) + 0.5 * (max(lens) - lens[-1]) ** 2
        if best_cost is None or cost < best_cost:
            best, best_cost = cand, cost
        w -= 1.0
    return [" ".join(l) for l in best]


class Applier:
    def __init__(self, src: str, art: Artwork):
        self.src, self.art = src, art
        self.doc = pymupdf.open(src)
        self.page = self.doc[0]
        self.fonts = FontBook(self.doc, self.page)
        self.results: list[ApplyResult] = []

    # ------------------------------------------------------------ planning
    def run(self, rows: list[BriefRow], out_pdf: str) -> list[ApplyResult]:
        active = [r for r in rows if r.status in ("accepted", "edited")]
        # an insertion with no position yet is not applied (and its paragraph is not touched for it)
        for r in [r for r in active if r.apply_mode == "replace_in_paragraph"
                  and not r.apply_params.get("old") and not r.apply_params.get("insert_after")]:
            self.results.append(ApplyResult(r.id, "skipped", "Waiting for an answer: where the new ingredient goes in the list"))
            active.remove(r)
        plans = []
        clear_rects, text_rects = [], []
        replaced_ids = {eid for r in active if r.apply_mode in ("replace_text", "replace_in_paragraph", "clear_area")
                        for eid in r.element_ids}
        for r in active:
            if r.apply_mode == "sheet_only":
                self.results.append(ApplyResult(r.id, "sheet", "Applied to the content sheet copy"))
                continue
            if r.apply_mode == "note_only" or not r.element_ids:
                self.results.append(ApplyResult(r.id, "marked_only", "Instruction for the designer; marked on the proof",
                                                rect=self._row_rect(r)))
                continue
            el = self.art.by_id(r.element_ids[0])
            if el is None:
                self.results.append(ApplyResult(r.id, "skipped", "Element not found"))
                continue
            if r.apply_mode == "clear_area":
                rect = pymupdf.Rect(el.bbox)
                if el.kind == "barcode":
                    rect += (-6, -4, 6, 4)  # include the symbol's quiet-zone backing
                else:
                    core = pymupdf.Rect(el.bbox)
                    for dr in self.page.get_drawings():
                        if (dr.get("layer") or "") in ("Cut", "Crease", "Dimensions and text", "Glue", "Bleed"):
                            continue
                        dr_r = pymupdf.Rect(dr["rect"])
                        if dr_r.intersects(core) and dr_r.get_area() < 9 * core.get_area():
                            rect |= dr_r
                    rect += (-3, -3, 3, 3)  # stroke widths extend past path rects
                clear_rects.append(rect)
                plans.append((r, el, rect))
            elif r.apply_mode == "replace_text":
                lines = self._target_lines(r, el)
                for ln in lines:
                    text_rects.append(pymupdf.Rect(ln.bbox) + (0.2, 0.2, -0.2, -0.2))
                plans.append((r, el, lines))
            elif r.apply_mode == "replace_in_paragraph" and self.art.raster:
                self.results.append(ApplyResult(r.id, "marked_only", "Image artwork: paragraph edits are given to the designer "
                                                "as a marked instruction (OCR paragraphs are not reliable enough to re-set)",
                                                rect=tuple(el.bbox)))
                continue
            elif r.apply_mode == "replace_in_paragraph" and el.align != "justify" and self._line_of(el, r):
                ln = self._line_of(el, r)
                text_rects.append(pymupdf.Rect(ln.bbox) + (0.2, 0.2, -0.2, -0.2))
                plans.append((r, el, ("line", ln)))
            elif r.apply_mode == "replace_in_paragraph":
                for ln in el.lines:
                    text_rects.append(pymupdf.Rect(ln.bbox) + (0.2, 0.2, -0.2, -0.2))
                plans.append((r, el, None))
        if self.art.raster:
            # image artwork: there are no text operators to remove, so cover the old copy with a patch
            # in the sampled local background colour (flagged for the designer)
            self.removed = {"patches": self._patch(text_rects + clear_rects)}
        else:
            # phase 1+2: byte-preserving removal (see surgery.py); no page-wide content rewrite
            from .surgery import remove_in_rects
            self.removed = remove_in_rects(self.doc, self.page, text_rects, clear_rects)
        # phase 3: set new content (paragraph edits for one element are merged)
        para_done: set[str] = set()
        for r, el, extra in plans:
            if r.apply_mode == "clear_area":
                self.results.append(self._placeholder(r, el, extra))
            elif r.apply_mode == "replace_text":
                self.results.append(self._replace_text(r, el, extra, replaced_ids))
            elif r.apply_mode == "replace_in_paragraph" and isinstance(extra, tuple) and extra[0] == "line":
                self.results.append(self._rewrite_line(r, el, extra[1]))
            elif r.apply_mode == "replace_in_paragraph":
                if el.id in para_done:
                    continue
                para_done.add(el.id)
                group = [p[0] for p in plans if p[0].apply_mode == "replace_in_paragraph" and p[1].id == el.id]
                self.results.extend(self._paragraph(group, el, replaced_ids))
        self.doc.save(out_pdf, garbage=3, deflate=True)
        return self.results

    def _ink_test(self):
        """Free space on image artwork = pixels that match the background around the old copy."""
        import numpy as np
        if not hasattr(self, "_ink_img"):
            src = pymupdf.open(self.src)[0]
            pix = src.get_pixmap(dpi=50, colorspace=pymupdf.csGRAY)
            self._ink_img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).astype(int)
        img, k = self._ink_img, 50 / 72

        def ink(r: pymupdf.Rect, seed: pymupdf.Rect) -> bool:
            x0, y0, x1, y1 = [int(v * k) for v in r]
            sx0, sy0, sx1, sy1 = [int(v * k) for v in seed]
            region = img[max(0, y0):y1 + 1, max(0, x0):x1 + 1].copy()
            if region.size == 0:
                return True
            # ignore the seed (the copy being replaced)
            region[max(0, sy0 - y0):max(0, sy1 - y0 + 1), max(0, sx0 - x0):max(0, sx1 - x0 + 1)] = -1
            vals = region[region >= 0]
            if vals.size == 0:
                return False
            ring = img[max(0, sy0 - 2):sy1 + 3, max(0, sx0 - 2):sx1 + 3]
            bg = np.median(np.concatenate([ring[0], ring[-1]])) if ring.size else 255
            return bool((np.abs(vals - bg) > 40).mean() > 0.01)
        return ink

    def _patch(self, rects) -> int:
        import numpy as np
        dpi = 100
        pix = self.page.get_pixmap(dpi=dpi)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].astype(int)
        k = dpi / 72
        fills = []
        for r in rects:
            r = pymupdf.Rect(r) + (-1.2, -1.2, 1.2, 1.2)
            o = r + (-3, -3, 3, 3)
            x0, y0, x1, y1 = [int(v * k) for v in o]
            ix0, iy0, ix1, iy1 = [int(v * k) for v in r]
            ring = np.concatenate([img[max(0, y0):iy0, max(0, x0):x1].reshape(-1, 3), img[iy1:y1, max(0, x0):x1].reshape(-1, 3),
                                   img[iy0:iy1, max(0, x0):ix0].reshape(-1, 3), img[iy0:iy1, ix1:x1].reshape(-1, 3)])
            c = np.median(ring, axis=0) / 255 if len(ring) else np.array([1, 1, 1])
            fills.append((r, tuple(float(v) for v in c)))
        for r, c in fills:
            self.page.draw_rect(r, color=None, fill=c, overlay=True)
        return len(fills)

    @staticmethod
    def _line_of(el: Element, r: BriefRow):
        old = r.apply_params.get("old", "")
        if not old or not r.apply_params.get("new", ""):
            return None  # removals re-set the paragraph so list commas and the closing full stop stay right
        hits = [ln for ln in el.lines if old in ln.text]
        return hits[0] if len(hits) == 1 else None

    def _rewrite_line(self, r: BriefRow, el: Element, ln) -> ApplyResult:
        """Rewrite one line run by run: the run holding the old words is edited, every other run keeps its
        own font, and the line keeps its left edge and baseline."""
        old, new = r.apply_params.get("old", ""), r.apply_params.get("new", "")
        runs = [list(x) for x in (ln.spans or [(ln.text, ln.font)])]
        done = False
        for run in runs:
            if old in run[0]:
                run[0] = run[0].replace(old, new, 1)
                done = True
                break
        if not done:  # old spans several runs: put the whole line in the main font
            runs = [[ln.text.replace(old, new, 1), ln.font]]
        x, y, size, color = ln.bbox[0], ln.origin_y, ln.size, _rgb(ln.color)
        exact_all, placed = True, None
        for text, font in runs:
            if not text:
                continue
            alias, f, exact = self.fonts.resolve(font, text)
            exact_all &= exact
            self.page.insert_text((x, y), text, fontname=alias, fontsize=size, color=color)
            w = f.text_length(text, fontsize=size)
            rr = pymupdf.Rect(x, y - size * 0.8, x + w, y + size * 0.25)
            placed = rr if placed is None else placed | rr
            x += w
        note = f"Line rewritten run by run at {size:g} pt" + ("" if exact_all else "; stand-in font for missing glyphs")
        return ApplyResult(r.id, "exact_font" if exact_all else "stand_in_font", note, rect=tuple(placed),
                           touched=[tuple(ln.bbox), tuple(placed)], size=size, original_size=size)

    def _row_rect(self, r: BriefRow):
        if r.apply_params.get("bbox"):
            return tuple(r.apply_params["bbox"])
        boxes = [self.art.by_id(e).bbox for e in r.element_ids if self.art.by_id(e)]
        if not boxes:
            return None
        return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))

    def _target_lines(self, r: BriefRow, el: Element):
        pat = r.apply_params.get("line_match")
        if not pat:
            return list(el.lines)
        return [l for l in el.lines if re.search(pat, l.text, re.I)] or list(el.lines)

    # ------------------------------------------------------------ operations
    def _placeholder(self, r: BriefRow, el: Element, rect: pymupdf.Rect) -> ApplyResult:
        label = r.apply_params.get("label", "")
        if self.art.raster and not label:
            return ApplyResult(r.id, "cleared", "Covered with a background patch; the designer should remove it in the native file",
                               rect=tuple(rect), touched=[tuple(rect)])
        if label:
            box = pymupdf.Rect(el.bbox)
            shape = self.page.new_shape()
            shape.draw_rect(box)
            shape.finish(color=(0.55, 0.55, 0.55), fill=(1, 1, 1), dashes="[3 2] 0", width=0.6)
            shape.commit()
            fs = 6.5
            tw = pymupdf.get_text_length(label, fontname="hebo", fontsize=fs)
            self.page.insert_text((box.x0 + (box.width - tw) / 2, box.y0 + box.height / 2 + fs / 3), label,
                                  fontname="hebo", fontsize=fs, color=(0.35, 0.35, 0.35))
            note = f"Old barcode removed; placeholder “{label}” drawn at the same size"
        else:
            note = "Badge removed; an outline ring in a nested artwork group may remain, so the designer should delete it and rebalance the badges"
        return ApplyResult(r.id, "cleared", note, rect=tuple(rect), touched=[tuple(rect)])

    def _replace_text(self, r: BriefRow, el: Element, lines, replaced_ids) -> ApplyResult:
        new = r.apply_params.get("new_line") or r.apply_params.get("new_text", r.new)
        if r.apply_params.get("new_text") == "":
            new = ""
        first = lines[0]
        old_rect = pymupdf.Rect(lines[0].bbox)
        for ln in lines[1:]:
            old_rect |= pymupdf.Rect(ln.bbox)
        if not new.strip():
            return ApplyResult(r.id, "cleared", "Text removed", rect=tuple(old_rect), touched=[tuple(old_rect)])
        alias, font, exact = self.fonts.resolve(first.font, new)
        size0 = first.size
        pitch = (lines[1].origin_y - lines[0].origin_y) if len(lines) > 1 else size0 * 1.2
        align = el.align if len(lines) > 1 else ("left" if r.apply_params.get("line_match") else el.align)
        # the line being replaced may share its element with other lines that stay
        keep_lines = [l for l in el.lines if l not in lines]
        obstacles = _obstacles(self.page, self.art, {el.id}, old_rect) + [_core(l.bbox) for l in keep_lines]
        panel = _container(self.page, old_rect, _panel_rect(self.art, el))
        box = _free_box(old_rect, panel, obstacles, align, self._ink_test() if self.art.raster else None)
        size, out_lines = size0, []
        while size >= MIN_SIZE:
            ratio = size / size0
            out_lines = _balanced(new, font, size, box.width, max(1, len(lines)))
            lp = pitch * ratio if len(lines) > 1 else size * 1.15
            need_h = size * 0.95 + (len(out_lines) - 1) * lp + size * 0.22
            widest = max(font.text_length(t, fontsize=size) for t in out_lines)
            if widest <= box.width + 0.1 and need_h <= box.height + 0.5:
                break
            size = round(size - 0.25, 2)
        else:
            return ApplyResult(r.id, "failed", f"New text does not fit in the free space ({box.width:.0f}×{box.height:.0f} pt) "
                               f"even at {MIN_SIZE} pt; left for the designer", rect=tuple(old_rect),
                               touched=[tuple(old_rect)], original_size=size0)
        ratio = size / size0
        lp = pitch * ratio if len(lines) > 1 else size * 1.15
        # keep the original baseline when the line count holds; otherwise hang new lines from the top
        y = first.origin_y if len(out_lines) <= len(lines) else old_rect.y0 + size * 0.95
        color = _rgb(first.color)
        placed = None
        for t in out_lines:
            w = font.text_length(t, fontsize=size)
            if align == "center":
                x = (old_rect.x0 + old_rect.x1) / 2 - w / 2
            elif align == "right":
                x = old_rect.x1 - w
            else:
                x = old_rect.x0
            self.page.insert_text((x, y), t, fontname=alias, fontsize=size, color=color)
            lr = pymupdf.Rect(x, y - size * 0.8, x + w, y + size * 0.25)
            placed = lr if placed is None else placed | lr
            y += lp
        mode = "exact_font" if exact else "stand_in_font"
        note = f"Set in {_disp(first.font) if exact else 'Helvetica (stand-in for ' + _disp(first.font) + ')'} " \
               f"{size:g} pt, {len(out_lines)} line{'s' if len(out_lines) > 1 else ''}"
        if size < size0:
            note += f"; reduced from {size0:g} pt to fit the free space"
        if not exact:
            missing = sorted({ch for ch in new if ch != " " and not self.fonts.covers(first.font, ch)})
            note += f"; embedded font lacks {''.join(missing[:12]) or 'a usable character map'}"
        return ApplyResult(r.id, mode, note, rect=tuple(placed), touched=[tuple(old_rect), tuple(placed)],
                           font=alias, size=size, original_size=size0)

    def _paragraph(self, group: list[BriefRow], el: Element, replaced_ids) -> list[ApplyResult]:
        text = " ".join(el.text.split())
        notes = []
        for r in group:
            old, new = r.apply_params.get("old", ""), r.apply_params.get("new", "")
            if old and old in text:
                if new:
                    text = text.replace(old, new, 1)
                else:
                    text = re.sub(r",?\s*" + re.escape(old), "", text, count=1)
                    if old.rstrip().endswith(".") and not text.rstrip().endswith("."):
                        text = text.rstrip() + "."  # the last item of a list carried the full stop
            elif r.apply_params.get("insert_after"):
                anchor = r.apply_params["insert_after"].replace("After ", "")
                text = text.replace(anchor, f"{anchor}, {new}", 1) if anchor in text else text.rstrip(".") + f", {new}."
            else:
                notes.append(f"{r.id}: “{old}” not found in paragraph")
        bold_head = re.match(r"^([A-Z][A-Z ]+:)", text)
        head = bold_head.group(1) if bold_head else ""
        body = text[len(head):].strip()
        first = el.lines[0]
        runs = [sp for ln in el.lines for sp in (ln.spans or [(ln.text, ln.font)])]
        head_font_name = next((f for t, f in runs if head and t.strip() and t.strip() in head), first.font)
        body_font_name = next((f for t, f in runs if t.strip() and not (head and t.strip() in head)), first.font)
        body_line = next((l for l in el.lines if any(f == body_font_name for _, f in (l.spans or [(l.text, l.font)]))), el.lines[-1])
        size0 = body_line.size
        pitches = [b.origin_y - a.origin_y for a, b in zip(el.lines, el.lines[1:]) if b.origin_y - a.origin_y > 0.5]
        pitch = sorted(pitches)[len(pitches) // 2] if pitches else size0 * 1.2
        box = pymupdf.Rect(el.bbox)
        obstacles = _obstacles(self.page, self.art, {el.id}, box)
        below = [o for o in obstacles if o.y0 >= box.y1 - 0.5 and o.x0 < box.x1 and o.x1 > box.x0]
        limit_y = min([o.y0 for o in below] + [_panel_rect(self.art, el).y1]) - 1.5
        words = ([head] if head else []) + body.split()
        exact_all = True
        missing_words = []
        size = size0

        def measure(w, s):
            fname = head_font_name if (head and w == head) else body_font_name
            alias, font, exact = self.fonts.resolve(fname, w)
            return alias, font, exact, font.text_length(w, fontsize=s)

        while size >= size0 - 1.0:
            ratio = size / size0
            space = measure(" ", size)[3] or size * 0.25
            lines, cur, cur_w = [], [], 0.0
            for w in words:
                ww = measure(w, size)[3]
                add = ww if not cur else cur_w + space + ww
                if cur and add > box.width:
                    lines.append(cur)
                    cur, cur_w = [w], ww
                else:
                    cur.append(w)
                    cur_w = add
            if cur:
                lines.append(cur)
            bottom = first.origin_y + (len(lines) - 1) * pitch * ratio + size * 0.3
            if bottom <= limit_y:
                break
            size = round(size - 0.1, 2)
        y = first.origin_y
        ratio = size / size0
        color = _rgb(body_line.color)
        for i, ln in enumerate(lines):
            widths = []
            for w in ln:
                alias, font, exact, ww = measure(w, size)
                widths.append((w, alias, ww, exact))
                if not exact:
                    exact_all = False
                    missing_words.append(w)
            natural = sum(x[2] for x in widths)
            last = i == len(lines) - 1
            gap = space if last or len(ln) == 1 else (box.width - natural) / (len(ln) - 1)
            x = box.x0
            for k, (w, alias, ww, _) in enumerate(widths):
                # a trailing space glyph keeps word boundaries for text extraction; it is invisible
                txt = w + (" " if k < len(widths) - 1 else "")
                self.page.insert_text((x, y), txt, fontname=alias, fontsize=size, color=color)
                x += ww + gap
            y += pitch * ratio
        placed = pymupdf.Rect(box.x0, first.origin_y - size, box.x1, y - pitch * ratio + size * 0.3)
        mode = "exact_font" if exact_all else "partial_stand_in"
        note = f"Paragraph re-set and justified in {_disp(body_font_name)} {size:g} pt, {len(lines)} lines (was {len(el.lines)})"
        if size < size0:
            note += f"; tightened from {size0:g} pt to stay above the next block"
        if missing_words:
            note += f"; stand-in font for: {', '.join(sorted(set(missing_words))[:4])}"
        if notes:
            note += "; " + "; ".join(notes)
        return [ApplyResult(r.id, mode, note, rect=tuple(placed), touched=[tuple(box), tuple(placed)], size=size,
                            original_size=size0) for r in group]


def annotate(pdf_in: str, pdf_out: str, rows: list[BriefRow], art: Artwork, results: list[ApplyResult] | None = None):
    """Numbered review marks (real PDF annotations, visible in Acrobat/Illustrator) for each active row."""
    doc = pymupdf.open(pdf_in)
    page = doc[0]
    res = {r.row_id: r for r in (results or [])}
    n = 0
    for row in rows:
        if row.status == "rejected" or row.apply_mode == "sheet_only":
            continue
        rect = None
        if row.id in res and res[row.id].rect:
            rect = pymupdf.Rect(res[row.id].rect)
        else:
            boxes = [art.by_id(e).bbox for e in row.element_ids if art.by_id(e)]
            if row.apply_params.get("bbox"):
                boxes.append(tuple(row.apply_params["bbox"]))
            if boxes:
                rect = pymupdf.Rect(boxes[0])
                for b in boxes[1:]:
                    rect |= pymupdf.Rect(b)
        if rect is None:
            continue
        n += 1
        rect = rect + (-3, -3, 3, 3)
        color = (0.86, 0.15, 0.15) if row.blocking else (0.95, 0.45, 0.05) if row.apply_mode == "note_only" else (0.1, 0.45, 0.85)
        a = page.add_rect_annot(rect)
        a.set_colors(stroke=color)
        a.set_border(width=1.1)
        a.set_info(title=f"BriefLine {row.id}", content=f"{row.id} · {row.element}\nNew: {row.new}\nWhy: {row.reason}")
        a.update()
        tag = pymupdf.Rect(rect.x0 - 1, rect.y0 - 11, rect.x0 + 9 + 4 * len(row.id), rect.y0)
        ft = page.add_freetext_annot(tag, row.id, fontsize=7, fontname="Helv", text_color=(1, 1, 1),
                                     fill_color=color, align=pymupdf.TEXT_ALIGN_CENTER)
        ft.update()
    doc.save(pdf_out, garbage=3, deflate=True)
    return n


def annotate_findings(pdf_in: str, pdf_out: str, findings, art: Artwork) -> int:
    """Numbered review marks for launch-check findings (fail = red, review = amber)."""
    doc = pymupdf.open(pdf_in)
    page = doc[0]
    n = 0
    for f in findings:
        if f.status == "pass":
            continue
        boxes = [art.by_id(e).bbox for e in f.element_ids if art.by_id(e)]
        if not boxes:
            continue
        rect = pymupdf.Rect(boxes[0])
        for b in boxes[1:]:
            rect |= pymupdf.Rect(b)
        n += 1
        color = (0.86, 0.15, 0.15) if f.status == "fail" else (0.85, 0.5, 0.0)
        a = page.add_rect_annot(rect + (-3, -3, 3, 3))
        a.set_colors(stroke=color)
        a.set_border(width=1.1)
        a.set_info(title=f"BriefLine {n}", content=f"{f.check}\n{f.message}\n{f.cite}")
        a.update()
        tag = pymupdf.Rect(rect.x0 - 4, rect.y0 - 14, rect.x0 + 12, rect.y0 - 3)
        ft = page.add_freetext_annot(tag, str(n), fontsize=7, fontname="Helv", text_color=(1, 1, 1), fill_color=color,
                                     align=pymupdf.TEXT_ALIGN_CENTER)
        ft.update()
    doc.save(pdf_out, garbage=3, deflate=True)
    return n
