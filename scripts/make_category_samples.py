"""Build vector test cartons for non-food categories (fictional brands) with planted errors.

    .venv/bin/python scripts/make_category_samples.py

Writes samples/categories/*.pdf (+ one content sheet). Each carton has a real dieline (red cut lines,
guide labels on a "Dimensions and text" layer), embedded fonts, a vector barcode and known errors:

- Maison Velours "Nocturne" eau de parfum: fl oz does not match mL; no adverse-event contact (MoCRA).
- Strideform "AeroPace 3" running-shoe box: UPC check digit wrong on the end label.
- NovaGen "Zelvora" 10 mg Rx tablets: NDC on the side panel transposed (71234-150-30 vs 71234-105-30).
"""
from __future__ import annotations

import sys
from pathlib import Path

import openpyxl
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "samples" / "categories"
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
from briefline.checks.calc import gtin_check_digit  # noqa: E402

RED = (0.93, 0.11, 0.14)
GUIDE = (0.22, 0.33, 0.64)
BUILTIN = {"R": "helv", "B": "hebo", "T": "tiro", "TB": "tibo", "TI": "tiit"}
FONTS = {k: f"BL{k}" for k in BUILTIN}  # page aliases for the embedded copies (real print files embed their fonts)

# --- layout: glue flap + four panels, top and bottom flaps
M, GLUE, TOP, H = 24, 28, 110, 400


def layout(widths):
    xs = [M, M + GLUE]
    for w in widths:
        xs.append(xs[-1] + w)
    W = xs[-1] + M
    ys = (M, M + TOP, M + TOP + H, M + 2 * TOP + H)
    return xs, ys, W, ys[-1] + M


# --- barcodes (vector bars: one filled rect per bar)
L = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"]
G = ["0100111", "0110011", "0011011", "0100001", "0011101", "0111001", "0000101", "0010001", "0001001", "0010111"]
R = ["1110010", "1100110", "1101100", "1000010", "1011100", "1001110", "1010000", "1000100", "1001000", "1110100"]
PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]


def modules(code: str) -> str:
    d = [int(c) for c in code]
    if len(d) == 12:  # UPC-A
        return "101" + "".join(L[x] for x in d[:6]) + "01010" + "".join(R[x] for x in d[6:]) + "101"
    par = PARITY[d[0]]  # EAN-13
    left = "".join((L if p == "L" else G)[x] for p, x in zip(par, d[1:7]))
    return "101" + left + "01010" + "".join(R[x] for x in d[7:]) + "101"


def barcode(page, x, y, code, oc, font, module=1.0, height=52):
    bits = modules(code)
    i = 0
    while i < len(bits):
        if bits[i] == "1":
            j = i
            while j < len(bits) and bits[j] == "1":
                j += 1
            page.draw_rect(pymupdf.Rect(x + i * module, y, x + j * module, y + height), color=None, fill=(0, 0, 0))
            i = j
        else:
            i += 1
    w = len(bits) * module
    page.draw_rect(pymupdf.Rect(x - 9, y - 4, x + w + 9, y + height + 14), color=None, fill=None)
    human = (f"{code[0]} {code[1:6]} {code[6:11]} {code[11]}" if len(code) == 12 else f"{code[0]} {code[1:7]} {code[7:]}")
    put(page, x - 6, y + height + 10, human, 8, "R")
    return w


def put(page, x, y, text, size, f="R", color=(0, 0, 0)):
    page.insert_text((x, y), text, fontname=FONTS[f], fontsize=size, color=color)


def box(page, rect, text, size, f="R", align=0, color=(0, 0, 0)):
    r = pymupdf.Rect(rect)
    while True:  # dry-run the fit first so nothing half-written stays on the page
        probe = pymupdf.open().new_page(width=page.rect.width, height=page.rect.height)
        probe.insert_font(fontname=FONTS[f], fontbuffer=pymupdf.Font(BUILTIN[f]).buffer)
        if probe.insert_textbox(r, text, fontname=FONTS[f], fontsize=size, align=align, lineheight=1.18) >= 0:
            break
        size -= 0.5
        assert size > 5, text
    page.insert_textbox(r, text, fontname=FONTS[f], fontsize=size, align=align, color=color, lineheight=1.18)


def carton(name, widths, labels, pdp_index):
    doc = pymupdf.open()
    xs, ys, W, Hh = layout(widths)
    page = doc.new_page(width=W, height=Hh)
    for k, v in FONTS.items():
        page.insert_font(fontname=v, fontbuffer=pymupdf.Font(BUILTIN[k]).buffer)
    oc = doc.add_ocg("Dimensions and text", on=True)
    cut = doc.add_ocg("Cut", on=True)
    # dieline
    for x in xs:
        page.draw_line((x, ys[1]), (x, ys[2]), color=RED, width=0.5, oc=cut)
    for y in (ys[1], ys[2]):
        page.draw_line((xs[0], y), (xs[-1], y), color=RED, width=0.5, oc=cut)
    for i in range(1, len(xs) - 1):  # flaps above and below each panel
        page.draw_rect(pymupdf.Rect(xs[i] + 4, ys[0], xs[i + 1] - 4, ys[1]), color=RED, width=0.5, oc=cut)
        page.draw_rect(pymupdf.Rect(xs[i] + 4, ys[2], xs[i + 1] - 4, ys[3]), color=RED, width=0.5, oc=cut)
    for i, lab in enumerate(labels):
        cx = (xs[i + 1] + xs[i + 2]) / 2
        page.insert_text((cx - 30, ys[2] - 6), lab, fontname="helv", fontsize=6, color=GUIDE, oc=oc)
        if i == pdp_index:
            page.insert_text((cx - 40, ys[2] - 14), "Principal display panel", fontname="helv", fontsize=6, color=GUIDE, oc=oc)
    page.insert_text((xs[0] + 2, ys[2] - 6), "Glue", fontname="helv", fontsize=6, color=GUIDE, oc=oc)
    page.insert_text((M, Hh - 8), f"{name} · dieline guide · not for print", fontname="helv", fontsize=6, color=GUIDE, oc=oc)
    return doc, page, xs, ys, oc


def panel_rect(xs, ys, i, pad=14):
    return (xs[i + 1] + pad, ys[1] + pad, xs[i + 2] - pad, ys[2] - pad)


# ------------------------------------------------------------------------------------- perfume
def perfume():
    doc, pg, xs, ys, oc = carton("Nocturne EDP 50 mL", [150, 210, 150, 210],
                                 ["Left side panel", "Front panel", "Right side panel", "Back panel"], 1)
    pg.draw_rect(pymupdf.Rect(xs[1], ys[1], xs[-1], ys[2]), color=None, fill=(0.07, 0.06, 0.12), overlay=False)
    gold, ivory = (0.83, 0.69, 0.42), (0.96, 0.94, 0.9)
    x0, y0, x1, y1 = panel_rect(xs, ys, 1)
    box(pg, (x0, y0 + 40, x1, y0 + 70), "MAISON VELOURS", 18, "TB", 1, gold)
    box(pg, (x0, y0 + 120, x1, y0 + 170), "NOCTURNE", 34, "T", 1, ivory)
    box(pg, (x0, y0 + 178, x1, y0 + 196), "EAU DE PARFUM", 11, "R", 1, gold)
    box(pg, (x0, y0 + 232, x1, y0 + 252), "A whisper of midnight jasmine", 12, "TI", 1, ivory)
    box(pg, (x0, y1 - 26, x1, y1 - 8), "50 mL / 1.5 FL OZ", 10, "R", 1, ivory)
    x0, y0, x1, y1 = panel_rect(xs, ys, 0)
    box(pg, (x0, y0 + 90, x1, y0 + 118), "NOCTURNE", 20, "T", 1, ivory)
    box(pg, (x0, y0 + 124, x1, y0 + 140), "EAU DE PARFUM", 9, "R", 1, gold)
    box(pg, (x0, y0 + 250, x1, y0 + 280), "VAPORISATEUR NATURAL SPRAY 50 mL", 8, "R", 1, ivory)
    x0, y0, x1, y1 = panel_rect(xs, ys, 2)
    box(pg, (x0, y0 + 90, x1, y0 + 112), "MAISON VELOURS", 12, "TB", 1, gold)
    box(pg, (x0, y0 + 120, x1, y0 + 136), "PARIS · NEW YORK", 8, "R", 1, ivory)
    box(pg, (x0, y0 + 200, x1, y0 + 250), "Notes of night-blooming jasmine, black plum and vetiver.", 9, "TI", 1, ivory)
    x0, y0, x1, y1 = panel_rect(xs, ys, 3)
    box(pg, (x0, y0 + 10, x1, y0 + 80), "INGREDIENTS: ALCOHOL DENAT., PARFUM (FRAGRANCE), AQUA (WATER), LIMONENE, "
        "LINALOOL, COUMARIN, CITRAL, BENZYL SALICYLATE, BHT.", 7.5, "R", 0, ivory)
    box(pg, (x0, y0 + 96, x1, y0 + 150), "WARNING: FLAMMABLE. Keep away from heat and flame. Avoid spraying in eyes. "
        "Discontinue use if irritation occurs.", 7.5, "R", 0, ivory)
    box(pg, (x0, y0 + 166, x1, y0 + 200), "Distributed by Maison Velours Inc., 120 Mercer Street, New York, NY 10012",
        7.5, "R", 0, ivory)
    box(pg, (x0, y0 + 212, x1, y0 + 226), "Made in France", 7.5, "R", 0, ivory)
    code = "376012345001"
    code += str(gtin_check_digit(code + "0")[1])
    pg.draw_rect(pymupdf.Rect(x0 + 20, y1 - 96, x0 + 140, y1 - 10), color=None, fill=(1, 1, 1))
    barcode(pg, x0 + 33, y1 - 88, code, oc, "R", 0.95, 50)
    doc.set_metadata({"title": "Maison Velours Nocturne EDP carton (BriefLine test file, fictional brand)"})
    doc.save(OUT / "MaisonVelours_Nocturne_EDP_50mL_Carton.pdf", garbage=3, deflate=True)


# ------------------------------------------------------------------------------------- shoe box
def shoes():
    doc, pg, xs, ys, oc = carton("AeroPace 3 shoe box", [140, 260, 140, 260],
                                 ["End panel", "Lid panel", "Side panel", "Back panel"], 1)
    orange = (0.98, 0.36, 0.1)
    x0, y0, x1, y1 = panel_rect(xs, ys, 1)
    pg.draw_rect(pymupdf.Rect(xs[2], ys[1], xs[3], ys[2]), color=None, fill=(0.1, 0.1, 0.1))
    box(pg, (x0, y0 + 110, x1, y0 + 150), "STRIDEFORM", 30, "B", 1, (1, 1, 1))
    box(pg, (x0, y0 + 158, x1, y0 + 184), "AeroPace 3", 20, "R", 1, orange)
    box(pg, (x0, y0 + 230, x1, y0 + 248), "Engineered for the long run.", 11, "R", 1, (1, 1, 1))
    x0, y0, x1, y1 = panel_rect(xs, ys, 0, 10)
    pg.draw_rect(pymupdf.Rect(x0, y0 + 40, x1, y0 + 330), color=(0, 0, 0), width=0.6, fill=(1, 1, 1))
    box(pg, (x0 + 8, y0 + 50, x1 - 6, y0 + 66), "STRIDEFORM AEROPACE 3", 8, "B")
    box(pg, (x0 + 8, y0 + 80, x1 - 6, y0 + 94), "STYLE: AP3-104", 8, "R")
    box(pg, (x0 + 8, y0 + 104, x1 - 6, y0 + 118), "COLOUR: BLACK/VOLT", 8, "R")
    box(pg, (x0 + 8, y0 + 128, x1 - 6, y0 + 142), "SIZE: US 9  UK 8  EUR 42.5  CM 27", 7, "B")
    box(pg, (x0 + 8, y0 + 152, x1 - 6, y0 + 166), "1 PAIR", 8, "R")
    box(pg, (x0 + 8, y0 + 176, x1 - 6, y0 + 190), "MADE IN VIETNAM", 7, "R")
    code = "084512330716"  # planted: correct check digit is computed below and is not 6
    assert not gtin_check_digit(code)[0]
    barcode(pg, x0 + 13, y0 + 214, code, oc, "R", 0.95, 48)
    x0, y0, x1, y1 = panel_rect(xs, ys, 2)
    box(pg, (x0, y0 + 120, x1, y0 + 150), "AeroPace 3 · BLACK/VOLT", 10, "B", 1)
    box(pg, (x0, y0 + 160, x1, y0 + 176), "STYLE: AP3-104", 8, "R", 1)
    x0, y0, x1, y1 = panel_rect(xs, ys, 3)
    box(pg, (x0, y0 + 40, x1, y0 + 100), "Responsive foam. Breathable knit upper. Built for every mile.", 11, "R", 0)
    box(pg, (x0, y0 + 120, x1, y0 + 150), "Care: wipe clean with a damp cloth. Do not machine wash.", 8, "R", 0)
    box(pg, (x0, y0 + 170, x1, y0 + 200), "Distributed by Strideform Athletics LLC, 410 NW 14th Ave, Portland, OR 97209",
        8, "R", 0)
    box(pg, (x0, y0 + 220, x1, y0 + 236), "Box made from 90% recycled board. Please recycle.", 8, "R", 0)
    doc.set_metadata({"title": "Strideform AeroPace 3 shoe box (BriefLine test file, fictional brand)"})
    doc.save(OUT / "Strideform_AeroPace3_ShoeBox.pdf", garbage=3, deflate=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Product"
    rows = [("Product category", "General merchandise (footwear)"), ("Brand", "Strideform"), ("Product name", "AeroPace 3"),
            ("Style", "AP3-104"), ("Colourway", "BLACK/VOLT"), ("Size", "US 9 / UK 8 / EUR 42.5 / CM 27"),
            ("UPC / Barcode", code), ("Country of origin", "Vietnam")]
    for r in rows:
        ws.append(list(r))
    wb.save(OUT / "Strideform_AeroPace3_Content_Sheet.xlsx")


# ------------------------------------------------------------------------------------- Rx carton
def pharma():
    doc, pg, xs, ys, oc = carton("Zelvora 10 mg 30 tablets", [120, 220, 120, 220],
                                 ["Left side panel", "Front panel", "Right side panel", "Back panel"], 1)
    teal = (0.0, 0.45, 0.5)
    x0, y0, x1, y1 = panel_rect(xs, ys, 1)
    pg.draw_rect(pymupdf.Rect(xs[2], ys[1], xs[3], ys[1] + 56), color=None, fill=teal)
    box(pg, (x0, y0 + 6, x1, y0 + 20), "NDC 71234-105-30", 9, "B", 0, (1, 1, 1))
    box(pg, (x0, y0 + 80, x1, y0 + 112), "ZELVORA", 26, "B", 0, teal)
    box(pg, (x0, y0 + 116, x1, y0 + 132), "(velnatrin) tablets", 11, "R", 0)
    box(pg, (x0, y0 + 150, x1, y0 + 176), "10 mg", 20, "B", 0)
    box(pg, (x0, y0 + 210, x1, y0 + 226), "30 Tablets", 11, "R", 0)
    box(pg, (x0, y0 + 300, x1, y0 + 314), "Rx only", 10, "B", 0)
    box(pg, (x0, y1 - 22, x1, y1 - 8), "NovaGen Pharma", 9, "R", 0, teal)
    x0, y0, x1, y1 = panel_rect(xs, ys, 0, 10)
    box(pg, (x0, y0 + 30, x1, y0 + 90), "Each film-coated tablet contains velnatrin hydrochloride equivalent to 10 mg "
        "velnatrin.", 7.5, "R", 0)
    box(pg, (x0, y0 + 110, x1, y0 + 140), "Dosage: see full prescribing information.", 7.5, "R", 0)
    box(pg, (x0, y0 + 160, x1, y0 + 230), "Store at 20° to 25°C (68° to 77°F); excursions permitted to 15° to 30°C. "
        "Protect from moisture.", 7.5, "R", 0)
    x0, y0, x1, y1 = panel_rect(xs, ys, 2, 10)
    box(pg, (x0, y0 + 30, x1, y0 + 44), "NDC 71234-150-30", 8, "B", 0)
    box(pg, (x0, y0 + 60, x1, y0 + 76), "ZELVORA 10 mg", 10, "B", 0, teal)
    box(pg, (x0, y0 + 100, x1, y0 + 150), "Keep this and all medications out of the reach of children.", 7.5, "R", 0)
    box(pg, (x0, y0 + 200, x1, y0 + 214), "LOT:", 8, "B", 0)
    box(pg, (x0, y0 + 230, x1, y0 + 244), "EXP:", 8, "B", 0)
    x0, y0, x1, y1 = panel_rect(xs, ys, 3)
    box(pg, (x0, y0 + 20, x1, y0 + 50), "Each carton contains 30 tablets (3 blister strips × 10 tablets).", 8, "R", 0)
    box(pg, (x0, y0 + 70, x1, y0 + 100), "Manufactured for: NovaGen Pharma Inc., 600 College Road East, Princeton, NJ 08540",
        8, "R", 0)
    box(pg, (x0, y0 + 112, x1, y0 + 126), "Made in India", 8, "R", 0)
    code = "37123410530"
    code += str(gtin_check_digit(code + "0")[1])
    barcode(pg, x0 + 20, y0 + 180, code, oc, "R", 0.95, 50)
    doc.set_metadata({"title": "NovaGen Zelvora 10 mg carton (BriefLine test file, fictional brand and drug)"})
    doc.save(OUT / "NovaGen_Zelvora_10mg_30tab_Carton.pdf", garbage=3, deflate=True)


# ------------------------------------------------------------------------------------- toy box
def toy():
    """Pebble Pals light-up robot: button cells with no ingestion warning, Bluetooth with no FCC line."""
    doc, pg, xs, ys, oc = carton("Pebble Pals Robo Buddy box", [150, 230, 150, 230],
                                 ["Left side panel", "Front panel", "Right side panel", "Back panel"], 1)
    sky, ink = (0.14, 0.45, 0.85), (0.1, 0.1, 0.2)
    pg.draw_rect(pymupdf.Rect(xs[2], ys[1], xs[3], ys[2]), color=None, fill=(0.93, 0.96, 1.0))
    x0, y0, x1, y1 = panel_rect(xs, ys, 1, 18)
    box(pg, (x0, y0 + 10, x1, y0 + 40), "PEBBLE PALS", 22, "B", 1, sky)
    box(pg, (x0, y0 + 50, x1, y0 + 80), "Robo Buddy", 20, "R", 1, ink)
    box(pg, (x0, y0 + 90, x1, y0 + 108), "Light-up, app-connected robot", 11, "R", 1, ink)
    box(pg, (x0, y0 + 200, x1, y0 + 216), "Colour: OCEAN BLUE", 10, "B", 1, sky)
    box(pg, (x0, y1 - 60, x1, y1 - 44), "Ages 3+", 12, "B", 0, ink)
    box(pg, (x0, y1 - 36, x1, y1 - 8), "WARNING: CHOKING HAZARD - Small parts. Not for children under 3 yrs.", 7.5, "B", 0, ink)
    x0, y0, x1, y1 = panel_rect(xs, ys, 0, 16)
    box(pg, (x0, y0 + 40, x1, y0 + 70), "Robo Buddy · OCEAN BLUE", 9, "B", 1, sky)
    box(pg, (x0, y0 + 90, x1, y0 + 150), "Connects by Bluetooth to the free Pebble Pals app. Requires 3 x LR44 button cell batteries (included).", 7.5, "R", 0, ink)
    x0, y0, x1, y1 = panel_rect(xs, ys, 2, 16)
    box(pg, (x0, y0 + 40, x1, y0 + 120), "Dance mode, light shows and 20 sound effects. Ages 3+.", 9, "R", 0, ink)
    x0, y0, x1, y1 = panel_rect(xs, ys, 3)
    box(pg, (x0, y0 + 10, x1, y0 + 60), "Contents: 1 robot, 3 x LR44 batteries, quick-start guide.", 8, "R", 0, ink)
    box(pg, (x0, y0 + 70, x1, y0 + 100), "Distributed by Pebble Pals Toys LLC, 88 Harbor Way, Oakland, CA 94607", 8, "R", 0, ink)
    box(pg, (x0, y0 + 108, x1, y0 + 122), "Made in China", 8, "R", 0, ink)
    box(pg, (x0, y0 + 130, x1, y0 + 144), "Batch PP-2611 · 11/2026", 7, "R", 0, ink)
    code = "08451299001"
    code += str(gtin_check_digit(code + "0")[1])
    barcode(pg, x0 + 20, y0 + 200, code, oc, "R", 0.95, 50)
    doc.set_metadata({"title": "Pebble Pals Robo Buddy box (BriefLine test file, fictional brand)"})
    doc.save(OUT / "PebblePals_RoboBuddy_ToyBox.pdf", garbage=3, deflate=True)


# ------------------------------------------------------------------------------------- cleaner
def cleaner():
    """BrightNest disinfecting spray: germ-kill claim with no EPA Reg. No., no first-aid statement."""
    doc, pg, xs, ys, oc = carton("BrightNest spray label", [130, 220, 130, 220],
                                 ["Left side panel", "Front panel", "Right side panel", "Back panel"], 1)
    green, ink = (0.05, 0.55, 0.35), (0.1, 0.12, 0.12)
    x0, y0, x1, y1 = panel_rect(xs, ys, 1, 18)
    box(pg, (x0, y0 + 20, x1, y0 + 48), "BRIGHTNEST", 22, "B", 1, green)
    box(pg, (x0, y0 + 56, x1, y0 + 80), "Disinfecting Multi-Surface Spray", 13, "R", 1, ink)
    box(pg, (x0, y0 + 100, x1, y0 + 118), "Fresh Linen", 12, "TI", 1, green)
    box(pg, (x0, y0 + 150, x1, y0 + 168), "Kills 99.9% of germs", 12, "B", 1, ink)
    box(pg, (x0, y1 - 60, x1, y1 - 44), "KEEP OUT OF REACH OF CHILDREN", 8, "B", 1, ink)
    box(pg, (x0, y1 - 40, x1, y1 - 26), "CAUTION", 9, "B", 1, ink)
    box(pg, (x0, y1 - 22, x1, y1 - 8), "22 FL OZ (650 mL)", 9, "R", 1, ink)
    x0, y0, x1, y1 = panel_rect(xs, ys, 0, 16)
    box(pg, (x0, y0 + 40, x1, y0 + 120), "Directions: spray 6 inches from surface until wet. Leave for 5 minutes, then wipe.", 7.5, "R", 0, ink)
    x0, y0, x1, y1 = panel_rect(xs, ys, 2, 16)
    box(pg, (x0, y0 + 40, x1, y0 + 120), "Fresh Linen scent. Safe on sealed stone, glass and laminate.", 8, "R", 0, ink)
    x0, y0, x1, y1 = panel_rect(xs, ys, 3)
    box(pg, (x0, y0 + 10, x1, y0 + 50), "Active ingredient: Alkyl dimethyl benzyl ammonium chloride 0.3%. Other ingredients 99.7%.", 7.5, "R", 0, ink)
    box(pg, (x0, y0 + 60, x1, y0 + 110), "PRECAUTIONARY STATEMENTS: Hazards to humans. CAUTION: causes moderate eye irritation. "
        "Avoid contact with eyes.", 7.5, "R", 0, ink)
    box(pg, (x0, y0 + 120, x1, y0 + 150), "Distributed by BrightNest Home Inc., 400 Lake St, Chicago, IL 60607", 7.5, "R", 0, ink)
    code = "08451277001"
    code += str(gtin_check_digit(code + "0")[1])
    barcode(pg, x0 + 20, y0 + 200, code, oc, "R", 0.95, 50)
    doc.set_metadata({"title": "BrightNest disinfecting spray label (BriefLine test file, fictional brand)"})
    doc.save(OUT / "BrightNest_Disinfecting_Spray_Label.pdf", garbage=3, deflate=True)


def thumbs():
    from PIL import Image
    dst = ROOT / "web" / "assets" / "packs"
    dst.mkdir(parents=True, exist_ok=True)
    for key, name in (("perfume", "MaisonVelours_Nocturne_EDP_50mL_Carton.pdf"), ("shoebox", "Strideform_AeroPace3_ShoeBox.pdf"),
                      ("rx", "NovaGen_Zelvora_10mg_30tab_Carton.pdf"), ("toy", "PebblePals_RoboBuddy_ToyBox.pdf"),
                      ("cleaner", "BrightNest_Disinfecting_Spray_Label.pdf")):
        pix = pymupdf.open(OUT / name)[0].get_pixmap(dpi=36)
        Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(dst / f"{key}.jpg", "JPEG", quality=82, optimize=True)


if __name__ == "__main__":
    perfume()
    shoes()
    pharma()
    toy()
    cleaner()
    thumbs()
    print(sorted(p.name for p in OUT.iterdir()))
