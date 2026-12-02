"""Artwork vs approved content sheet: field-level comparison (Problem 2).

Reads an approved content workbook (Product Info / Ingredients & Allergens / Nutrition / Claims & Storage),
extracts the same fields from the artwork (vector text, or OCR for images), and compares them field by
field. Characters that the source renders ambiguously ("?") never cause an automatic FAIL: the finding
goes to human REVIEW, as a careful reviewer would.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

import openpyxl
import pymupdf

NUTRIENT_NAMES = ["Calories", "Total Fat", "Saturated Fat", "Trans Fat", "Cholesterol", "Sodium", "Total Carbohydrate",
                  "Dietary Fiber", "Total Sugars", "Added Sugars", "Protein", "Vitamin D", "Calcium", "Iron", "Potassium"]
HEADERS = ("FRONT PANEL", "BACK PANEL", "INGREDIENTS", "NUTRITION FACTS", "STORAGE", "MANUFACTURED FOR",
           "FRONT-OF-PACK CLAIMS", "SYNTHETIC")


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def is_approved_workbook(path: str) -> bool:
    try:
        names = set(openpyxl.load_workbook(path, read_only=True).sheetnames)
    except Exception:
        return False
    return {"Product Info", "Nutrition"} <= names


def read_approved(path: str) -> dict:
    wb = openpyxl.load_workbook(path, data_only=True)
    kv = lambda ws: {(_s(r[0])): r[1] for r in ws.iter_rows(min_row=2, values_only=True) if r and r[0] is not None}
    pi = kv(wb["Product Info"])
    product = {k: (_s(v) if k != "servings_per_container" else v) for k, v in pi.items()}
    ia = kv(wb["Ingredients & Allergens"]) if "Ingredients & Allergens" in wb.sheetnames else {}
    ingredients = {"list": [x.strip() for x in _s(ia.get("Ingredient list")).split("|") if x.strip()],
                   "declared_text": _s(ia.get("Declared ingredient text"))}
    allergens = {"contains_statement": _s(ia.get("Contains statement")) or None,
                 "may_contain_statement": _s(ia.get("May contain statement")) or None}
    nut = {"nutrients": []}
    ws = wb["Nutrition"]
    table = False
    for r in ws.iter_rows(values_only=True):
        if not r or r[0] is None:
            continue
        a = _s(r[0])
        if a == "Nutrient":
            table = True
            continue
        if not table:
            nut[{"Panel name": "panel_name", "Serving size": "serving_size",
                 "Servings per container": "servings_per_container"}.get(a, a)] = r[1]
        else:
            nut["nutrients"].append({"name": a, "amount": _s(r[1]), "unit": _s(r[2]),
                                     "daily_value_pct": r[3] if len(r) > 3 else None})
    cs = kv(wb["Claims & Storage"]) if "Claims & Storage" in wb.sheetnames else {}
    claims = [x.strip() for x in re.split(r"\s*[|;]\s*", _s(cs.get("Approved claims"))) if x.strip()]
    return {"product": product, "ingredients": ingredients, "allergens": allergens, "nutrition": nut, "claims": claims,
            "storage_instructions": _s(cs.get("Storage instructions")),
            "manufacturer": {"name": _s(cs.get("Manufacturer")), "address": _s(cs.get("Manufacturer address"))}}


# ----------------------------------------------------------------------------------- artwork

def artwork_lines(path: str) -> list[tuple[int, str]]:
    import json
    doc = pymupdf.open(path)
    out = []
    kw = doc.metadata.get("keywords") or ""
    regions = [(0, pymupdf.Rect(r)) for r in json.loads(kw.split(":", 1)[1])] if kw.startswith("briefline-impose:") \
        else [(i, None) for i in range(len(doc))]
    for i, (pno, clip) in enumerate(regions):
        page = doc[pno]
        text = page.get_text("text", sort=True, clip=clip) if clip is not None else page.get_text("text", sort=True)
        if len(text.strip()) < 20:  # image page: OCR it
            try:
                tp = page.get_textpage_ocr(language="eng", dpi=300, full=True)
                text = page.get_text("text", textpage=tp, sort=True)
            except Exception:
                text = ""
        for ln in text.splitlines():
            ln = " ".join(ln.split())
            if ln:
                out.append((i, ln))
    return out


def extract_observed(path: str) -> dict:
    lines = artwork_lines(path)
    texts = [t for _, t in lines]

    def after(label: str, page: int | None = None) -> str | None:
        for p, t in lines:
            if (page is None or p == page) and t.lower().startswith(label.lower()):
                return t[len(label):].strip(" :")
        return None

    def section(header: str) -> list[str]:
        out, on = [], False
        for t in texts:
            up = t.upper()
            if up == header or up.startswith(header + " "):
                on = True
                continue
            if on and (any(up.startswith(h) for h in HEADERS) or up.startswith("UPC")):
                break
            if on:
                out.append(t)
        return out

    product = {"product_name": after("Product:", 0) or after("Product:"),
               "brand": after("Brand:"), "net_quantity": after("Net quantity:"),
               "package_type": after("Package type:"), "barcode": (after("UPC:") or "").replace(" ", "") or None}
    claims = [re.sub(r"^[•\-\*]\s*", "", t) for t in section("FRONT-OF-PACK CLAIMS") if t.startswith(("•", "-", "*"))]
    ing_text = next((t for t in texts if t.lower().startswith("ingredients:")), "")
    ing_list = [x.strip(" .") for x in ing_text.split(":", 1)[1].split(",")] if ing_text else []
    contains = next((t for t in texts if t.lower().startswith("contains:")), None)
    may = next((t for t in texts if t.lower().startswith("may contain")), None)
    nutrition = {"serving_size": after("Serving size"), "nutrients": []}
    m = next((re.match(r"(\d+(?:\.\d+)?)\s+servings? per container", t, re.I) for t in texts
              if re.match(r"\d+(?:\.\d+)?\s+servings? per container", t, re.I)), None)
    nutrition["servings_per_container"] = float(m.group(1)) if m else None
    nut_rx = re.compile(r"^([A-Za-z?][A-Za-z ?]+?)\s+(\d+(?:\.\d+)?)\s?(kcal|mg|mcg|g)\b\s*(\d+%|—|-)?")
    in_nut = False
    for t in texts:
        if t.upper().startswith("NUTRITION FACTS"):
            in_nut = True
            continue
        if in_nut and (t.upper().startswith("STORAGE") or t.upper().startswith("MANUFACTURED")):
            break
        mm = nut_rx.match(t) if in_nut else None
        if mm:
            pct = mm.group(4)
            nutrition["nutrients"].append({"name": mm.group(1).strip(), "amount": mm.group(2), "unit": mm.group(3),
                                           "daily_value_pct": int(pct[:-1]) if pct and pct.endswith("%") else None})
    storage = " ".join(section("STORAGE")) or ""
    return {"product": product, "ingredients": {"list": ing_list, "declared_text": ing_text},
            "allergens": {"contains_statement": contains, "may_contain_statement": may},
            "nutrition": nutrition, "claims": claims, "storage_instructions": storage,
            "_lines": len(lines)}


# ----------------------------------------------------------------------------------- compare

def _norm(s) -> str:
    return " ".join(str(s or "").lower().replace("’", "'").split()).strip(" .")


def _qty(s) -> str:
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]+)", str(s or ""))
    return f"{float(m.group(1)):g} {m.group(2).lower()}" if m else _norm(s)


def _ambiguous_match(expected: str, observed: str) -> bool:
    """observed differs from expected only where it has '?' (unreadable characters)."""
    e, o = str(expected or ""), str(observed or "")
    if "?" not in o or len(e) != len(o):
        return False
    return all(a == b or b == "?" for a, b in zip(e.lower(), o.lower()))


def compare(approved: dict, observed: dict) -> dict:
    F = []

    def add(rule, field, status, expected, obs, issue=""):
        F.append({"rule_id": rule, "field_path": field, "predicted_status": status, "expected": expected,
                  "observed": obs, "issue_type": issue})

    ap, ob = approved["product"], observed["product"]
    # product name
    e, o = ap.get("product_name"), ob.get("product_name")
    if _ambiguous_match(e, o):
        add("OCR_CONFIDENCE_REVIEW", "product.product_name", "REVIEW", e, o, "OCR_AMBIGUITY")
    elif _norm(e) != _norm(o):
        add("MATCH_PRODUCT_NAME", "product.product_name", "FAIL", e, o, "PRODUCT_NAME_MISMATCH")
    if _qty(ap.get("net_quantity")) != _qty(ob.get("net_quantity")):
        add("MATCH_NET_QUANTITY", "product.net_quantity", "FAIL", ap.get("net_quantity"), ob.get("net_quantity"),
            "NET_QUANTITY_MISMATCH")
    if re.sub(r"\D", "", str(ap.get("barcode") or "")) != re.sub(r"\D", "", str(ob.get("barcode") or "")):
        add("MATCH_BARCODE", "product.barcode", "FAIL", ap.get("barcode"), ob.get("barcode"), "BARCODE_MISMATCH")
    # ingredients
    ea, oa = approved["ingredients"]["list"], observed["ingredients"]["list"]
    amb = [(x, y) for x in ea for y in oa if _ambiguous_match(x, y)]
    if amb:
        add("OCR_CONFIDENCE_REVIEW", "ingredients.list", "REVIEW", amb[0][0], amb[0][1], "OCR_AMBIGUITY")
    en = {_norm(x) for x in ea} - {_norm(a) for a, _ in amb}
    on = {_norm(x) for x in oa} - {_norm(b) for _, b in amb}
    if en != on:
        add("MATCH_INGREDIENT_LIST", "ingredients.list", "FAIL", ea, oa,
            "INGREDIENT_MISSING" if en - on else "INGREDIENT_ADDED")
    # allergens
    ec, oc = approved["allergens"].get("contains_statement"), observed["allergens"].get("contains_statement")
    if ec and _norm(ec) != _norm(oc):
        add("MATCH_ALLERGEN_DECLARATION", "allergens.contains_statement", "FAIL", ec, oc,
            "ALLERGEN_STATEMENT_MISSING" if not oc else "ALLERGEN_STATEMENT_MISMATCH")
    # nutrition
    an, on_ = approved["nutrition"], observed["nutrition"]
    if _qty(an.get("serving_size")) != _qty(on_.get("serving_size")):
        add("MATCH_SERVING_SIZE", "nutrition.serving_size", "FAIL", an.get("serving_size"), on_.get("serving_size"),
            "SERVING_SIZE_MISMATCH")
    obs_n = {x["name"]: x for x in on_["nutrients"]}
    for n in an["nutrients"]:
        o = obs_n.get(n["name"])
        if o is None:
            amb_name = next((k for k in obs_n if _ambiguous_match(n["name"], k)), None)
            if amb_name:
                add("OCR_CONFIDENCE_REVIEW", f"nutrition.{n['name']}", "REVIEW", n["name"], amb_name, "OCR_AMBIGUITY")
                continue
            add("MATCH_NUTRIENT_SET", f"nutrition.{n['name']}", "FAIL", n, None, "NUTRIENT_MISSING")
            continue
        if _qty(f"{n['amount']} {n['unit']}") != _qty(f"{o['amount']} {o['unit']}"):
            add("MATCH_NUTRITION_VALUE", f"nutrition.{n['name']}", "FAIL", f"{n['amount']} {n['unit']}",
                f"{o['amount']} {o['unit']}", "NUTRITION_VALUE_MISMATCH")
    # claims
    ecl, ocl = {_norm(x) for x in approved["claims"]}, {_norm(x) for x in observed["claims"]}
    if ecl != ocl:
        add("MATCH_APPROVED_CLAIMS", "claims", "FAIL", approved["claims"], observed["claims"],
            "CLAIM_ADDED" if ocl - ecl else "CLAIM_MISSING")
    # storage
    es, os_ = approved.get("storage_instructions"), observed.get("storage_instructions")
    if es and (not os_ or SequenceMatcher(None, _norm(es), _norm(os_)).ratio() < 0.9):
        add("MATCH_STORAGE_INSTRUCTIONS", "storage_instructions", "FAIL", es, os_ or "",
            "STORAGE_INSTRUCTION_MISSING" if not os_ else "STORAGE_INSTRUCTION_MISMATCH")
    status = "FAIL" if any(f["predicted_status"] == "FAIL" for f in F) else ("REVIEW" if F else "PASS")
    return {"predicted_status": status, "findings": F}


def validate_files(artwork_pdf: str, approved_xlsx: str) -> dict:
    approved = read_approved(approved_xlsx)
    observed = extract_observed(artwork_pdf)
    res = compare(approved, observed)
    res["approved"], res["observed"] = approved, observed
    return res
