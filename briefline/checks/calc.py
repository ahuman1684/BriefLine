"""Calculation and consistency checks on an artwork (the Problem 2 slice). Pure code, shows its working.

Used twice: on the current artwork (pre-existing issues) and on the revised draft (did the edit land,
and is the revised pack still consistent?).
"""
from __future__ import annotations

import re

from .. import domain as d
from ..models import Artwork, ContentSheet, Finding


def _f(findings, check, status, message, **kw):
    findings.append(Finding(id=f"F{len(findings) + 1}", check=check, status=status, message=message, **kw))


def upc_check_digit(code: str) -> tuple[bool, int | None]:
    digits = [int(c) for c in re.sub(r"\D", "", code)]
    if len(digits) != 12:
        return False, None
    s = 3 * sum(digits[0:11:2]) + sum(digits[1:11:2])
    cd = (10 - s % 10) % 10
    return cd == digits[11], cd


REQUIRED = [
    ("Net quantity statement", r"\bnet\s*(wt|weight|quantity|contents)\b|\b\d+(?:\.\d+)?\s?(?:g|kg|oz|lb|ml|fl oz|l)\b", "21 CFR 101.105"),
    ("Ingredient statement", r"\bingredients?\b", "21 CFR 101.4"),
    ("Nutrition Facts panel", r"nutrition\s+facts|supplement\s+facts", "21 CFR 101.9"),
    ("Manufacturer, packer or distributor", r"manufactured|distributed|packed\s+(for|by)|produced\s+(for|by)|made\s+(for|by)", "21 CFR 101.5"),
]


def run_checks(art: Artwork, sheet: ContentSheet | None = None) -> list[Finding]:
    F: list[Finding] = []
    visible = [e for e in art.elements if not e.hidden and e.kind not in ("logo", "barcode")]
    all_text = " ".join(e.text for e in visible)
    few = len(visible) < 6 or len(all_text) < 120
    if few:
        _f(F, "Readable text", "review", f"Only {len(visible)} text blocks could be read" +
           (" from this image. Photos and low-resolution images limit OCR; upload the PDF artwork or a flat export for a full check."
            if art.raster else "."), cite="Reading confidence")
    for name, rx, cite in REQUIRED:
        hit = re.search(rx, all_text, re.I)
        if hit:
            _f(F, "Required statement", "pass", f"{name} found", cite=cite)
        else:
            _f(F, "Required statement", "review" if (art.raster or few) else "fail",
               f"{name} not found" + (" (it may be present but unreadable)" if art.raster else ""), cite=cite)
    nfp_els = art.of_kind("nfp")
    nfp = d.parse_nfp(" ".join(e.text for e in nfp_els)) if nfp_els else {}
    nfp_ids = [e.id for e in nfp_els]
    nets = art.of_kind("net_weight")
    ing = next(iter(art.of_kind("ingredients")), None)
    ing_text = ing.text if ing else ""
    _, items = d.split_ingredients(ing_text)

    # --- %DV arithmetic
    for name, v in nfp.get("nutrients", {}).items():
        if v["pct"] is None or name not in d.DAILY_VALUES:
            continue
        exp = d.dv_percent(name, v["amount"])
        exp_r = d.fda_round_pct(exp)
        ok = abs(exp_r - v["pct"]) <= 1
        dv, unit = d.DAILY_VALUES[name]
        work = f"{d._round1(v['amount'])} {v['unit']} ÷ {dv} {unit} = {exp:.1f}% → {exp_r}%"
        _f(F, "Nutrition Facts %DV", "pass" if ok else "fail",
           f"{name}: printed {d._round1(v['pct'])}%, should be {exp_r}%" if not ok else f"{name} %DV is correct",
           expected=f"{exp_r}%", found=f"{d._round1(v['pct'])}%", evidence=work, cite="21 CFR 101.9(c)", element_ids=nfp_ids)
    # --- calories from macros
    n = nfp.get("nutrients", {})
    if nfp.get("calories") and all(k in n for k in ("Total Fat", "Total Carbohydrate", "Protein")):
        kcal = 9 * n["Total Fat"]["amount"] + 4 * n["Total Carbohydrate"]["amount"] + 4 * n["Protein"]["amount"]
        ok = abs(kcal - nfp["calories"]) <= max(20, 0.2 * kcal)
        _f(F, "Calories vs macronutrients", "pass" if ok else "fail",
           f"Calories printed {d._round1(nfp['calories'])}, but fat, carbs and protein add up to {round(kcal)} kcal",
           expected=f"≈{round(kcal)} kcal", found=f"{d._round1(nfp['calories'])}",
           evidence=f"9×{d._round1(n['Total Fat']['amount'])} + 4×{d._round1(n['Total Carbohydrate']['amount'])} + "
                    f"4×{d._round1(n['Protein']['amount'])} = {round(kcal)}", cite="21 CFR 101.9(c)(1)", element_ids=nfp_ids)
    # --- serving size unit, servings x size vs net weight
    if nfp.get("serving_size") is not None and not nfp.get("serving_unit"):
        _f(F, "Serving size unit", "fail", f"Serving size “{d._round1(nfp['serving_size'])}” has no unit or household measure",
           cite="21 CFR 101.9(b)(7)", element_ids=nfp_ids)
    net_g = next((d.parse_grams(e.text) for e in nets if d.parse_grams(e.text)), None)
    if nfp.get("servings") and nfp.get("serving_size") and net_g:
        total = nfp["servings"] * nfp["serving_size"]
        ok = abs(total - net_g) <= nfp["serving_size"] * 0.5 + 1
        _, _, w = d.servings_statement(net_g, nfp["serving_size"])
        _f(F, "Servings × serving size vs net weight", "pass" if ok else "fail",
           f"{d._round1(nfp['servings'])} servings × {d._round1(nfp['serving_size'])} g = {d._round1(total)} g, but the pack is {d._round1(net_g)} g"
           if not ok else "Servings match the net weight",
           evidence=w, cite="21 CFR 101.9(b)(8)", element_ids=nfp_ids + [e.id for e in nets])
    # --- net quantity format and placement
    for e in nets:
        has_oz = bool(re.search(r"\boz\b", e.text, re.I))
        _f(F, "Net quantity in metric and US units", "pass" if has_oz else "fail",
           f"“{e.text}” has no ounce declaration" if not has_oz else f"“{e.text}” states both units",
           cite="21 CFR 101.105(b)", element_ids=[e.id])
    pdp = next((p for p in art.panels if "principal" in p.name.lower()), None)
    if pdp:
        on_pdp = [e for e in nets if e.panel == pdp.name]
        _f(F, "Net quantity on principal display panel", "pass" if on_pdp else "fail",
           "Net quantity is on the front panel" if on_pdp else "No net quantity on the front (principal display) panel",
           cite="21 CFR 101.105(a), (f)")
    # --- claims vs ingredients
    vegan_els = [e for e in art.elements if not e.hidden and "vegan" in e.text.lower()]
    nv = d.has_term(ing_text, d.NON_VEGAN_TERMS)
    if vegan_els:
        _f(F, "Vegan claim vs ingredients", "fail" if nv else "pass",
           f"Vegan claim on pack, but ingredients contain {', '.join(nv)}" if nv else "Vegan claim is consistent with the ingredients",
           evidence="; ".join(f"{e.location}: “{e.text[:60]}”" for e in vegan_els[:2]), element_ids=[e.id for e in vegan_els])
    sugars = [it for it in items if d.has_term(it, d.ADDED_SUGAR_TERMS)]
    nas = [e for e in art.of_kind("claim_badge") if "ADDED SUGAR" in e.text.upper()]
    if nas:
        _f(F, "“No added sugar” claim", "fail" if sugars else "pass",
           f"“{nas[0].text}” while the ingredients include {', '.join(sugars)}" if sugars else "No sugar-type ingredients found",
           cite="21 CFR 101.60(c)(2)", element_ids=[nas[0].id] + ([ing.id] if ing else []))
    added = n.get("Added Sugars")
    if added is not None and added["amount"] == 0 and sugars:
        _f(F, "Added sugars line", "fail", f"Nutrition Facts says 0 g added sugars, but the ingredients include {', '.join(sugars)}",
           cite="21 CFR 101.9(c)(6)(iii)", element_ids=nfp_ids)
    # --- allergens
    alg = next(iter(art.of_kind("allergen")), None)
    present = d.allergens_in(ing_text)
    if present:
        stmt = alg.text.lower() if alg else ""
        for grp, terms in present.items():
            declared_contains = re.search(r"contains[^.]*" + grp.split()[0].lower(), stmt) or any(
                re.search(r"contains[^.]*" + t, stmt) and "may contain" not in stmt[max(0, stmt.find(t) - 14):stmt.find(t)] for t in terms)
            only_may = all(re.search(r"may contain\s+" + t, stmt) for t in terms if t in stmt)
            ok = bool(declared_contains) and not only_may
            _f(F, "Allergen declaration", "pass" if ok else "fail",
               f"{grp} ({', '.join(terms)}) are ingredients but are only listed as “May contain”" if not ok
               else f"{grp} declared", cite="FALCPA, 21 U.S.C. 343(w)", element_ids=[alg.id] if alg else [])
    # --- hidden text, producer address, organic certifier
    for e in art.elements:
        if e.hidden:
            _f(F, "Hidden text", "review", f"Text hidden under other artwork: “{e.text[:60]}”",
               evidence=f"{e.location}; drawn before an opaque shape that covers it", element_ids=[e.id])
    prod = next(iter(art.of_kind("producer")), None)
    if prod:
        text = prod.text
        if len(text) < 30:  # a heading such as "MANUFACTURED FOR": the address is the block below it
            below = sorted((e for e in art.elements if e.panel == prod.panel and not e.hidden and e.bbox[1] >= prod.bbox[3] - 1
                            and e.bbox[0] < prod.bbox[2] and e.bbox[2] > prod.bbox[0]), key=lambda e: e.bbox[1])
            if below and below[0].bbox[1] - prod.bbox[3] < 30:
                text += " " + below[0].text
        has_addr = bool(re.search(r"\b[A-Z]{2}\s*\d{5}\b", text))
        _f(F, "Manufacturer address", "pass" if has_addr else "fail",
           "Name and place of business present" if has_addr else f"“{text[:60]}” has no city, state and ZIP code",
           cite="21 CFR 101.5", element_ids=[prod.id])
    org = [e for e in art.elements if not e.hidden and "organic" in e.text.lower()]
    if org and not any("certified organic by" in e.text.lower() for e in art.elements):
        _f(F, "Organic certifier statement", "fail", "Organic claims but no “Certified organic by …” statement",
           cite="7 CFR 205.303(b)(2)", element_ids=[e.id for e in org])
    badges = art.of_kind("nutrition_badges")
    for b in badges:
        if re.search(r"\bkJ\b|\bSalt\b", b.text):
            _f(F, "Front-of-pack nutrition format", "review",
               "Badges use EU style (kJ, “Salt”) on a US pack; US labels declare sodium", element_ids=[b.id])
    # --- content sheet vs artwork
    if sheet:
        f = sheet.get("UPC / Barcode")
        if f and len(re.sub(r"\D", "", f.value)) < 12:
            _f(F, "UPC check digit", "review", f"No GTIN yet in the content sheet (“{f.value}”)", evidence=f"Content sheet {f.cell}")
        elif f:
            ok, cd = upc_check_digit(f.value)
            _f(F, "UPC check digit", "pass" if ok else "fail",
               f"UPC {f.value} check digit is valid" if ok else f"UPC {f.value} check digit should be {cd}",
               cite="GS1 General Specifications", evidence=f"Content sheet {f.cell}")
        for name, v in n.items():
            sf = sheet.get(f"Nutrition: {name}") or sheet.get(f"Nutrition: Incl. {name}")
            if not sf:
                continue
            m = re.match(r"([\d.]+)", sf.value)
            if m and abs(float(m.group(1)) - v["amount"]) > 1e-6:
                _f(F, "Content sheet vs artwork", "review",
                   f"{name}: artwork {d._round1(v['amount'])}{v['unit']}, content sheet {sf.value}",
                   evidence=f"Content sheet {sf.cell}", element_ids=nfp_ids)
        sf = sheet.get("Ingredient List")
        if sf and ing:
            _, sitems = d.split_ingredients(sf.value)
            a = {re.sub(r"\(.*?\)|\.", "", x).strip().lower() for x in items}
            b = {re.sub(r"\(.*?\)|\.", "", x).strip().lower() for x in sitems}
            only_a, only_b = sorted(a - b), sorted(b - a)
            if only_a or only_b:
                _f(F, "Content sheet vs artwork", "review", "Ingredient lists differ between artwork and content sheet",
                   evidence=f"Only on artwork: {', '.join(only_a) or '—'}. Only in sheet: {', '.join(only_b) or '—'}",
                   element_ids=[ing.id])
            for x in items:
                p = d.quid(x)
                if not p:
                    continue
                base = re.sub(r"\(.*?\)", "", x).strip().lower()
                y = next((s for s in sitems if re.sub(r"\(.*?\)", "", s).strip().lower() == base), None)
                if y and d.quid(y) and d.quid(y) != p:
                    _f(F, "Content sheet vs artwork", "review", f"{x} on the artwork, {y} in the content sheet",
                       evidence=f"Content sheet {sf.cell}", element_ids=[ing.id])
    if art.raster:  # on images, "not found" may just mean "not read": absence-based failures go to a person
        absence = {"Organic certifier statement", "Manufacturer address", "Net quantity on principal display panel",
                   "Serving size unit", "Allergen declaration", "Net quantity in metric and US units"}
        for f in F:
            if f.status == "fail" and f.check in absence:
                f.status = "review"
                f.evidence = (f.evidence + " · " if f.evidence else "") + "image read by OCR; confirm on the artwork"
    return F
