"""Packaging domain helpers: units, ingredient lists, Nutrition Facts parsing, US reference data.

Every value here is deterministic code so the brief and the checks can show their working.
"""
from __future__ import annotations

import math
import re
from difflib import SequenceMatcher

G_PER_OZ = 28.349523125

# FDA Daily Values for adults and children >= 4 years (21 CFR 101.9(c)(8)(iv) and (c)(9))
DAILY_VALUES = {
    "Total Fat": (78, "g"), "Saturated Fat": (20, "g"), "Cholesterol": (300, "mg"), "Sodium": (2300, "mg"),
    "Total Carbohydrate": (275, "g"), "Dietary Fiber": (28, "g"), "Added Sugars": (50, "g"),
    "Protein": (50, "g"), "Vitamin D": (20, "mcg"), "Calcium": (1300, "mg"), "Iron": (18, "mg"),
    "Potassium": (4700, "mg"),
}
NFP_NUTRIENTS = ["Total Fat", "Saturated Fat", "Trans Fat", "Cholesterol", "Sodium", "Total Carbohydrate",
                 "Dietary Fiber", "Total Sugars", "Added Sugars", "Protein", "Vitamin D", "Calcium", "Iron",
                 "Potassium"]

# Major food allergens, US (FALCPA + FASTER Act): term -> allergen group
ALLERGEN_TERMS = {
    "milk": "Milk", "butter": "Milk", "cream": "Milk", "whey": "Milk", "casein": "Milk", "yogurt": "Milk",
    "cheese": "Milk", "egg": "Egg", "fish": "Fish", "shrimp": "Crustacean shellfish", "crab": "Crustacean shellfish",
    "lobster": "Crustacean shellfish", "almond": "Tree nuts", "pecan": "Tree nuts", "walnut": "Tree nuts",
    "cashew": "Tree nuts", "hazelnut": "Tree nuts", "pistachio": "Tree nuts", "brazil nut": "Tree nuts",
    "macadamia": "Tree nuts", "peanut": "Peanuts", "wheat": "Wheat", "soy": "Soy",
    "soya": "Soy", "sesame": "Sesame",
}
NON_VEGAN_TERMS = ["honey", "milk", "butter", "cream", "whey", "casein", "egg", "gelatin", "gelatine",
                   "beeswax", "carmine", "lanolin", "yogurt", "cheese", "fish", "anchovy", "shellac"]
ADDED_SUGAR_TERMS = ["sugar", "syrup", "honey", "nectar", "molasses", "dextrose", "glucose", "fructose",
                     "sucrose", "maltose", "treacle", "juice concentrate", "date paste", "agave"]
STOP = {"and", "or", "in", "of", "the", "varying", "proportions", "with", "a", "an", "only", "now", "is"}


# ----------------------------------------------------------------------------------- quantity

def parse_grams(text: str) -> float | None:
    metric = re.search(r"(\d+(?:[.,]\d+)?)\s?(kg|g)\b", text, re.I)  # the metric figure is the declared one
    m = metric or re.search(r"(\d+(?:[.,]\d+)?)\s?(kg|g|oz|lb)\b", text, re.I)
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    unit = m.group(2).lower()
    return {"g": v, "kg": v * 1000, "oz": v * G_PER_OZ, "lb": v * 453.59237}[unit]


ML_PER_FLOZ = 29.5735295625  # US fluid ounce
COUNT_UNITS = r"tablets?|capsules?|caplets?|softgels?|vials?|ampoules?|sachets?|patches|pairs?|pieces|pcs|count|ct|wipes|pods"


def parse_ml(text: str) -> float | None:
    """Volume in mL from "50 mL", "1.7 FL OZ", "1 L" (the metric figure wins when both are given)."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s?(ml|l)\b", text, re.I)
    if m:
        v = float(m.group(1).replace(",", "."))
        return v * (1000 if m.group(2).lower() == "l" else 1)
    m = re.search(r"(\d+(?:[.,]\d+)?)\s?fl\.?\s?oz\b", text, re.I)
    return float(m.group(1).replace(",", ".")) * ML_PER_FLOZ if m else None


def parse_floz(text: str) -> float | None:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s?fl\.?\s?oz\b", text, re.I)
    return float(m.group(1).replace(",", ".")) if m else None


def parse_count(text: str) -> tuple[int, str] | None:
    m = re.search(rf"\b(\d+)\s*({COUNT_UNITS})\b", text, re.I)
    return (int(m.group(1)), m.group(2)) if m else None


def quantity_kind(text: str) -> str:
    """"volume", "weight", "count" or "" for a net quantity statement."""
    if re.search(r"\d\s?(ml|l)\b|fl\.?\s?oz", text, re.I):
        return "volume"
    if re.search(r"\d\s?(kg|g|oz|lb)\b", text, re.I):
        return "weight"
    if parse_count(text):
        return "count"
    return ""


def floz_for(ml: float) -> float:
    """US fluid ounces declared for a metric volume: rounded down to 2 decimals as printed, shown to 1-2 places."""
    return math.floor(ml / ML_PER_FLOZ * 100) / 100


def us_net_volume(ml: float, style: str = "") -> tuple[str, str]:
    """Net contents for a liquid (21 CFR 701.13 / 101.105): "100 mL / 3.38 FL OZ". `style` is a printed example to follow."""
    exact = ml / ML_PER_FLOZ
    m = re.search(r"\d+(?:\.(\d+))?\s?fl\.?\s?oz", style or "", re.I)
    places = len(m.group(1) or "") if m else 2  # follow the precision already printed on the pack
    oz_txt = f"{exact:.{places}f}"
    oz_txt = oz_txt.rstrip("0").rstrip(".") if "." in oz_txt and places == 2 else oz_txt
    ml_txt = _round1(ml)
    working = f"{ml_txt} mL ÷ 29.5735 = {exact:.3f} fl oz → {oz_txt} fl oz"
    unit_ml = "mL" if not style or "mL" in style or "ml" not in style.lower() else re.search(r"ml", style, re.I).group(0)
    upper = bool(style) and re.search(r"FL\.?\s?OZ", style) is not None
    fl = "FL OZ" if upper or not style else re.search(r"fl\.?\s?oz\.?", style, re.I).group(0) if re.search(r"fl\.?\s?oz", style, re.I) else "fl oz"
    if style and style.lower().find("ml") > style.lower().find("oz") >= 0:
        stmt = f"{oz_txt} {fl} ({ml_txt} {unit_ml})"
    else:
        sep = " / " if "/" in style or not style else " "
        stmt = f"{ml_txt} {unit_ml}{sep}{oz_txt} {fl}"
    pre = re.match(r"^\s*(net\s*(?:contents|vol\.?|wt\.?)\s*:?\s*|℮\s*)", style or "", re.I)
    return (pre.group(1) if pre else "") + stmt, working


def _round1(x: float) -> str:
    s = f"{x:.1f}"
    return s[:-2] if s.endswith(".0") else s


def us_net_weight(grams: float) -> tuple[str, str]:
    """US net quantity statement (21 CFR 101.105). Returns (statement, working)."""
    oz = grams / G_PER_OZ
    g_txt = f"{_round1(grams)}g"
    working = f"{_round1(grams)} g ÷ 28.3495 = {oz:.2f} oz"
    if 16 <= oz < 64:  # 1 lb to under 4 lb: ounces and pounds-plus-ounces (101.105(j)(1))
        lb = int(oz // 16)
        rem = oz - lb * 16
        stmt = f"NET WT {_round1(oz)} OZ ({lb} LB {_round1(rem)} OZ) {g_txt}"
        working += f" = {lb} lb {rem:.1f} oz"
    else:
        stmt = f"NET WT {_round1(oz)} OZ ({g_txt})"
    return stmt, working


def servings_statement(net_g: float, serving_g: float) -> tuple[str, float, str]:
    """Servings per container with FDA rounding (21 CFR 101.9(b)(8)(i)). Returns (text, value, working)."""
    raw = net_g / serving_g
    if raw > 5:
        val = float(round(raw))
    elif raw >= 2:
        val = round(raw * 2) / 2
    else:
        val = round(raw, 1)
    exact = math.isclose(raw, val, abs_tol=0.01)
    num = _round1(val)
    text = f"{num} servings per container" if exact else f"About {num} servings per container"
    working = f"{_round1(net_g)} g ÷ {_round1(serving_g)} g = {raw:.2f} → {'' if exact else 'about '}{num}"
    return text, val, working


# ---------------------------------------------------------------------------------- ingredients

def split_ingredients(text: str) -> tuple[str, list[str]]:
    """'INGREDIENTS: A, B (x, y), C.' -> ('INGREDIENTS:', ['A', 'B (x, y)', 'C.'])"""
    header = ""
    m = re.match(r"\s*(ingredients\s*:)\s*", text, re.I)
    if m:
        header, text = m.group(1), text[m.end():]
    items, depth, cur = [], 0, ""
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            items.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        items.append(cur.strip())
    return header, items


def join_ingredients(header: str, items: list[str]) -> str:
    return (header + " " if header else "") + ", ".join(items)


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z]+", s.lower()) if t not in STOP and len(t) > 1}


def match_item(items: list[str], old: str) -> tuple[int, float, list[int]]:
    """Best ingredient for `old`. Returns (index, score, near_miss_indexes)."""
    want = _tokens(old)
    scores = []
    for i, it in enumerate(items):
        have = _tokens(re.sub(r"\(\s*\d+(?:\.\d+)?\s*%\s*\)", "", it))
        if not have or not want:
            scores.append(0.0)
            continue
        overlap = len(want & have) / len(want | have)
        contain = len(want & have) / len(want)  # every word the sender used appears in the item ("oil")
        fuzzy = SequenceMatcher(None, old.lower(), it.lower()).ratio()
        scores.append(0.45 * overlap + 0.35 * contain + 0.2 * fuzzy)
    if not scores:
        return -1, 0.0, []
    best = max(range(len(scores)), key=lambda i: scores[i])
    near = [i for i, s in enumerate(scores) if i != best and s > 0 and (_tokens(items[i]) & want)]
    return best, scores[best], near


def quid(item: str) -> str | None:
    m = re.search(r"\((\d+(?:\.\d+)?)\s*%\)", item)
    return m.group(1) if m else None


def title_ingredient(name: str) -> str:
    return " ".join(w if w.isupper() else w[:1].upper() + w[1:] for w in name.strip().split())


# plant-based compounds that contain an animal or dairy word but are not dairy/animal products
NOT_DAIRY = re.compile(r"\b(peanut|cocoa|shea|almond|cashew|nut|seed|apple|sunflower)\s+butter\b|"
                       r"\b(coconut|oat|almond|soy|rice|cashew)\s+milk\b|\bbutternut\b|\bbuttermilk\s+substitute\b")


def _clean(text: str) -> str:
    return NOT_DAIRY.sub(" ", text.lower())


def has_term(text: str, terms) -> list[str]:
    low = _clean(text)
    return [t for t in terms if re.search(rf"\b{re.escape(t)}", low)]


def allergens_in(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    low = _clean(text) + " " + " ".join(m.group(1) or m.group(2) or "" for m in NOT_DAIRY.finditer(text.lower()))
    for term, grp in ALLERGEN_TERMS.items():
        if re.search(rf"\b{re.escape(term)}", low):
            out.setdefault(grp, []).append(term)
    return out


# ------------------------------------------------------------------------------ nutrition facts

def parse_nfp(text: str) -> dict:
    """Parse a US Nutrition Facts panel from its extracted text."""
    t = " ".join(text.split())
    out: dict = {"nutrients": {}}
    m = re.search(r"(?:about\s+)?(\d+(?:\.\d+)?)\s+servings per container", t, re.I)
    if m:
        out["servings"] = float(m.group(1))
    m = re.search(r"Serving size\s+([\d.]+)\s*(g|ml)?", t, re.I)
    if m:
        out["serving_size"] = float(m.group(1))
        out["serving_unit"] = m.group(2) or ""
    m = re.search(r"Calories\s+(\d+)", t)
    if m:
        out["calories"] = float(m.group(1))
    for n in NFP_NUTRIENTS:
        label = "Incl\\. ?[\\d.]+\\s*g Added Sugars" if n == "Added Sugars" else re.escape(n)
        if n == "Added Sugars":
            mm = re.search(r"Incl\.\s*([\d.]+)\s*(g)\s*Added Sugars\s*(\d+(?:\.\d+)?)?%?", t)
        else:
            mm = re.search(label + r"\s+([\d.]+)\s*(mcg|mg|g)\b(?:\s+(\d+(?:\.\d+)?)%)?", t)
        if mm:
            out["nutrients"][n] = {"amount": float(mm.group(1)), "unit": mm.group(2),
                                   "pct": float(mm.group(3)) if mm.group(3) else None}
    return out


def dv_percent(name: str, amount: float) -> float | None:
    if name not in DAILY_VALUES:
        return None
    return amount / DAILY_VALUES[name][0] * 100


def fda_round_pct(p: float) -> int:
    return int(math.floor(p + 0.5))


def norm(s: str) -> str:
    s = s.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    return " ".join(re.sub(r"[^\w%&'\".,!?()/-]", " ", s.lower()).split())


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, norm(a), norm(b)).ratio()
