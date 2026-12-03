"""Calculation and consistency checks on an artwork (the Problem 2 slice). Pure code, shows its working.

Used twice: on the current artwork (pre-existing issues) and on the revised draft (did the edit land,
and is the revised pack still consistent?).
"""
from __future__ import annotations

import re

from .. import categories as cats
from .. import domain as d
from ..models import Artwork, ContentSheet, Finding


def _f(findings, check, status, message, **kw):
    findings.append(Finding(id=f"F{len(findings) + 1}", check=check, status=status, message=message, **kw))


def gtin_check_digit(code: str) -> tuple[bool, int | None]:
    """GS1 mod-10 check digit for GTIN-8, UPC-A (GTIN-12), EAN-13 and GTIN-14."""
    digits = [int(c) for c in re.sub(r"\D", "", code)]
    if len(digits) not in (8, 12, 13, 14):
        return False, None
    body = digits[:-1]
    s = sum(v * (3 if i % 2 == 0 else 1) for i, v in enumerate(reversed(body)))
    cd = (10 - s % 10) % 10
    return cd == digits[-1], cd


upc_check_digit = gtin_check_digit  # kept for callers that predate EAN/GTIN-14 support

GTIN_NAMES = {8: "GTIN-8", 12: "UPC-A", 13: "EAN-13", 14: "GTIN-14"}
NDC_RE = re.compile(r"\bNDC[:#\s]*((\d{4,5})-(\d{3,4})-(\d{1,2}))\b", re.I)


def _ndc_ok(code: str) -> bool:
    a, b, c = code.split("-")
    return (len(a), len(b), len(c)) in ((4, 4, 2), (5, 3, 2), (5, 4, 1), (5, 4, 2))


def run_checks(art: Artwork, sheet: ContentSheet | None = None) -> list[Finding]:
    F: list[Finding] = []
    visible = [e for e in art.elements if not e.hidden and e.kind not in ("logo", "barcode")]
    all_text = " ".join(e.text for e in visible)
    few = len(visible) < 6 or len(all_text) < 120
    if few:
        _f(F, "Readable text", "review", f"Only {len(visible)} text blocks could be read" +
           (" from this image. Photos and low-resolution images limit OCR; upload the PDF artwork or a flat export for a full check."
            if art.raster else "."), cite="Reading confidence")
    cat_key = cats.category_of(art, sheet)
    cat = cats.get(cat_key)
    for req in cat.required:
        hit = re.search(req.pattern, all_text, re.I)
        if hit:
            _f(F, "Required statement", "pass", f"{req.name} found", cite=req.cite)
        else:
            _f(F, "Required statement", "review" if (art.raster or few or req.severity == "review") else "fail",
               f"{req.name} not found" + (" (it may be present but unreadable)" if art.raster else "") +
               ("; required when it applies to this product" if req.severity == "review" and not art.raster else ""),
               cite=req.cite, evidence=f"Rule pack: {cat.label}")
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
    net_cite = {"cosmetics": "21 CFR 701.13", "pharma": "21 CFR 201.51"}.get(cat_key, "21 CFR 101.105(b)")
    for e in nets:
        kind = d.quantity_kind(e.text)
        if kind == "count":
            continue  # a count ("30 tablets", "1 pair") needs no second unit
        if kind == "volume":
            ml, floz = (d.parse_ml(re.sub(r"\d+(?:[.,]\d+)?\s?fl\.?\s?oz", "", e.text, flags=re.I)),
                        d.parse_floz(e.text))
            both = bool(ml) and floz is not None
            _f(F, "Net quantity in metric and US units", "pass" if both else "fail",
               f"“{e.text}” states mL and fl oz" if both else f"“{e.text}” needs both mL and fluid ounces",
               cite=net_cite, element_ids=[e.id])
            if both:
                exact = ml / d.ML_PER_FLOZ
                places = len(re.search(r"\d+(?:\.(\d+))?\s?fl", e.text, re.I).group(1) or "")
                tol = 0.5 * 10 ** -places + 1e-9
                ok = abs(exact - floz) <= tol
                _f(F, "Metric and US units agree", "pass" if ok else "fail",
                   f"{d._round1(ml)} mL is {exact:.2f} fl oz; the pack says {d._round1(floz)} fl oz" if not ok
                   else f"{d._round1(ml)} mL = {d._round1(floz)} fl oz", expected=f"{exact:.{max(places, 1)}f} fl oz",
                   found=f"{d._round1(floz)} fl oz", evidence=f"{d._round1(ml)} ÷ 29.5735 = {exact:.3f}", cite=net_cite,
                   element_ids=[e.id])
            continue
        has_oz = bool(re.search(r"\boz\b", e.text, re.I))
        _f(F, "Net quantity in metric and US units", "pass" if has_oz else "fail",
           f"“{e.text}” has no ounce declaration" if not has_oz else f"“{e.text}” states both units",
           cite=net_cite, element_ids=[e.id])
        g = re.search(r"(\d+(?:[.,]\d+)?)\s?(kg|g)\b", e.text, re.I)
        oz = re.search(r"(\d+(?:[.,]\d+)?)\s?oz\b", e.text, re.I)
        if g and oz and not re.search(r"\blb\b", e.text, re.I):
            grams = float(g.group(1).replace(",", ".")) * (1000 if g.group(2).lower() == "kg" else 1)
            exact = grams / d.G_PER_OZ
            places = len(oz.group(1).split(".")[1]) if "." in oz.group(1) else 0
            ok = abs(exact - float(oz.group(1))) <= 0.5 * 10 ** -places + 0.05
            _f(F, "Metric and US units agree", "pass" if ok else "fail",
               f"{d._round1(grams)} g is {exact:.1f} oz; the pack says {oz.group(1)} oz" if not ok
               else f"{d._round1(grams)} g = {oz.group(1)} oz", evidence=f"{d._round1(grams)} ÷ 28.3495 = {exact:.2f}",
               cite=net_cite, element_ids=[e.id])
    pdp = next((p for p in art.panels if "principal" in p.name.lower()), None)
    if pdp and cat_key in ("food", "cosmetics"):
        on_pdp = [e for e in nets if e.panel == pdp.name]
        _f(F, "Net quantity on principal display panel", "pass" if on_pdp else "fail",
           "Net quantity is on the front panel" if on_pdp else "No net quantity on the front (principal display) panel",
           cite="21 CFR 701.13(a)" if cat_key == "cosmetics" else "21 CFR 101.105(a), (f)")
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
    present = d.allergens_in(ing_text) if cat_key in ("food", "supplements") else {}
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
    _category_checks(F, art, sheet, cat_key, all_text, ing_text, items)
    for rule, ok, why in cats.conditional_findings(all_text, cat_key):  # rules any pack can trigger
        _f(F, rule.name, "pass" if ok else ("review" if art.raster else rule.severity),
           f"{rule.name}: present" if ok else rule.message, cite=rule.cite,
           evidence=f"Applies because the pack says “{why}”")
    # --- content sheet vs artwork
    if sheet:
        f = sheet.get("UPC / Barcode") or next((x for x in sheet.fields if re.search(r"\b(upc|gtin|ean|barcode)\b", x.label, re.I)), None)
        if f and len(re.sub(r"\D", "", f.value)) < 8:
            _f(F, "UPC check digit", "review", f"No GTIN yet in the content sheet (“{f.value}”)", evidence=f"Content sheet {f.cell}")
        elif f:
            ok, cd = gtin_check_digit(f.value)
            kind = GTIN_NAMES.get(len(re.sub(r"\D", "", f.value)), "GTIN")
            _f(F, "UPC check digit", "pass" if ok else "fail",
               f"{kind} {f.value} check digit is valid" if ok else (f"{kind} {f.value} check digit should be {cd}" if cd is not None
                                                                     else f"“{f.value}” is not 8, 12, 13 or 14 digits"),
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
                   "Serving size unit", "Allergen declaration", "Net quantity in metric and US units",
                   "Flammability warning", "Rx only legend", "Lot and expiry area", "Inactive ingredients order"}
        for f in F:
            if f.status == "fail" and f.check in absence:
                f.status = "review"
                f.evidence = (f.evidence + " · " if f.evidence else "") + "image read by OCR; confirm on the artwork"
    return F


# ------------------------------------------------------------------------------ category checks

ALCOHOL_RE = re.compile(r"\balcohol( denat\.?)?\b|\bethanol\b|\bsd alcohol\b", re.I)


def _strengths(text: str) -> list[str]:
    return [f"{d._round1(float(v))} {u.lower()}" for v, u in re.findall(r"(\d+(?:\.\d+)?)\s?(mg|mcg|µg)\b", text, re.I)]


def _category_checks(F, art: Artwork, sheet, cat_key: str, all_text: str, ing_text: str, items: list[str]):
    vis = [e for e in art.elements if not e.hidden]
    # --- GTIN printed under the barcode (every category)
    for e in vis:
        digits = re.sub(r"\D", "", e.text)
        if len(digits) in (8, 12, 13, 14) and len(digits) >= 0.75 * len(re.sub(r"\s", "", e.text)) and \
                not re.search(r"ndc|lot|exp|tel|phone|\+", e.text, re.I):
            ok, cd = gtin_check_digit(digits)
            name = GTIN_NAMES[len(digits)]
            _f(F, "Barcode number check digit", "pass" if ok else "fail",
               f"{name} {e.text.strip()} has a valid check digit" if ok else f"{name} {e.text.strip()}: check digit should be {cd}",
               expected=str(cd), found=digits[-1], evidence=f"GS1 mod-10 over {digits[:-1]}", cite="GS1 General Specifications 7.9",
               element_ids=[e.id])
    if cat_key == "pharma":
        ndcs = [(e, m.group(1)) for e in vis for m in NDC_RE.finditer(e.text)]
        for e, code in ndcs:
            ok = _ndc_ok(code)
            _f(F, "NDC format", "pass" if ok else "fail",
               f"NDC {code} uses a valid 10-digit configuration" if ok else f"NDC {code} is not 4-4-2, 5-3-2 or 5-4-1 (or 5-4-2)",
               cite="21 CFR 207.35", element_ids=[e.id])
        codes = sorted({c for _, c in ndcs})
        if len(codes) > 1:
            _f(F, "NDC consistent on every panel", "fail", f"Different NDCs on one carton: {', '.join(codes)}",
               evidence="; ".join(f"{e.location}: NDC {c}" for e, c in ndcs), cite="21 CFR 201.2, 207.35",
               element_ids=[e.id for e, _ in ndcs])
        elif codes:
            _f(F, "NDC consistent on every panel", "pass", f"NDC {codes[0]} on {len(ndcs)} panel(s)", element_ids=[e.id for e, _ in ndcs])
        for e in vis:  # a US drug UPC carries the NDC: 3 + 10 NDC digits + check digit
            digits = re.sub(r"\D", "", e.text)
            if len(digits) == 12 and digits[0] == "3" and codes and len(digits) >= 0.75 * len(re.sub(r"\s", "", e.text)):
                inner = digits[1:11]
                match = [c for c in codes if re.sub(r"\D", "", c) == inner]
                _f(F, "Barcode carries the NDC", "pass" if match else "fail",
                   f"UPC {e.text.strip()} encodes NDC {match[0]}" if match else
                   f"UPC {e.text.strip()} encodes {inner}, which matches no NDC printed on the carton",
                   evidence=f"UPC digits 2-11 = {inner}; NDCs on pack: {', '.join(codes)}", cite="21 CFR 207.35; GS1 US Healthcare",
                   element_ids=[e.id])
        otc = bool(re.search(r"drug facts", all_text, re.I))
        if not otc:
            rx = [e for e in vis if re.search(r"\bRx\s*only\b", e.text, re.I)]
            _f(F, "Rx only legend", "pass" if rx else "fail",
               "“Rx only” is on the label" if rx else "Prescription drug without the “Rx only” legend",
               cite="21 CFR 201.100(b)(1)", element_ids=[e.id for e in rx])
        else:
            inactive = next((e for e in vis if re.match(r"inactive ingredients", e.text, re.I)), None)
            if inactive:
                _, its = d.split_ingredients(re.sub(r"^inactive ingredients\s*:?", "Ingredients:", inactive.text, flags=re.I))
                names = [re.sub(r"\(.*?\)", "", x).strip().lower() for x in its if x.strip()]
                ok = names == sorted(names)
                _f(F, "Inactive ingredients order", "pass" if ok else "fail",
                   "Inactive ingredients are in alphabetical order" if ok else "Inactive ingredients are not in alphabetical order",
                   expected=", ".join(sorted(names))[:120], cite="21 CFR 201.66(c)(8)", element_ids=[inactive.id])
        prominent = [e for e in vis if e.kind in ("active_ingredient", "brand_copy", "marketing_copy", "text", "net_weight")
                     and re.search(r"tablet|capsule|caplet|mg\b|mcg\b", e.text, re.I)]
        found = {}
        for e in prominent:
            for st in _strengths(e.text):
                found.setdefault(st, []).append(e)
        if len(found) > 1:
            _f(F, "Strength consistent on every panel", "review",
               f"More than one strength on the carton: {', '.join(found)}",
               evidence="; ".join(f"{v[0].location}: {k}" for k, v in found.items()),
               cite="21 CFR 201.100(b)(4)", element_ids=[e.id for v in found.values() for e in v])
        elif found:
            k, v = next(iter(found.items()))
            _f(F, "Strength consistent on every panel", "pass", f"Strength {k} on {len({e.panel for e in v})} panel(s)",
               element_ids=[e.id for e in v])
    if cat_key == "cosmetics":
        alcohol = ALCOHOL_RE.search(ing_text or "")
        aerosol = re.search(r"\baerosol|pressuri[sz]ed|propellant|butane|propane\b", all_text, re.I)
        if alcohol or aerosol:
            warn = [e for e in vis if re.search(r"flammable", e.text, re.I)]
            _f(F, "Flammability warning", "pass" if warn else ("fail" if aerosol else "review"),
               "Flammability warning present" if warn else
               ("Aerosol without the required flammability warning" if aerosol else
                f"Contains {alcohol.group(0)} but has no “Flammable” warning"),
               cite="21 CFR 740.11" if aerosol else "21 CFR 740.1; FHSA practice for alcohol-based fragrance",
               element_ids=[e.id for e in warn])
    if cat_key in ("general", "pharma", "cosmetics"):
        by_label: dict[str, dict[str, list]] = {}
        for e in vis:
            for m in re.finditer(r"\b(STYLE|COLOU?R(?:WAY)?|SKU|MODEL|ART\.?\s?NO\.?)\s*(?:NO\.?|#|CODE)?\s*:\s*([A-Z0-9][\w/ .-]{1,30}?)"
                                 r"(?=\s{2,}|\s+(?:STYLE|COLOU?R|SIZE|SKU|MODEL|MADE)\b|$)", e.text, re.I):
                lab = re.sub(r"[^A-Z]", "", m.group(1).upper()).replace("COLOR", "COLOUR").replace("COLOURWAY", "COLOUR")
                by_label.setdefault(lab, {}).setdefault(m.group(2).strip().upper(), []).append(e)
        for lab, vals in by_label.items():
            if len(vals) > 1:
                _f(F, "Product data consistent on every panel", "fail",
                   f"{lab.capitalize()} differs between panels: {', '.join(vals)}",
                   evidence="; ".join(f"{v[0].location}: {k}" for k, v in vals.items()),
                   element_ids=[e.id for v in vals.values() for e in v])
        if sheet:
            low = " ".join(all_text.split()).lower()
            for f in sheet.fields:
                if not re.search(r"\b(style|colou?r(way)?|sku|model|size|ndc|strength|net contents|count|country of origin)\b",
                                 f.label, re.I) or not f.value.strip():
                    continue
                v = " ".join(f.value.split()).lower()
                ok = v in low or re.sub(r"[^a-z0-9]", "", v) in re.sub(r"[^a-z0-9]", "", low)
                _f(F, "Content sheet vs artwork", "pass" if ok else "review",
                   f"{f.label} “{f.value}” is on the artwork" if ok else f"{f.label} “{f.value}” from the content sheet is not on the artwork",
                   evidence=f"Content sheet {f.cell}")
