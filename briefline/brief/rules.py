"""Deterministic knock-on rules: requested changes + artwork + content sheet -> brief rows and questions.

Pure function of its inputs (including the user's answers), so it can be re-run after every answer
without calling the LLM again.
"""
from __future__ import annotations

import re

from .. import domain as d
from ..models import Artwork, BriefRow, ContentSheet, Element, KeepItem, Question, RequestedChange

KIND_LABEL = {
    "marketing_copy": "Marketing tagline", "claim_badge": "Claim badge", "claim_text": "Claim statement",
    "dietary": "Dietary statement", "allergen": "Allergen statement", "ingredients": "Ingredient list",
    "net_weight": "Net weight", "storage": "Storage instructions", "producer": "Producer line",
    "brand_copy": "Brand copy", "nfp": "Nutrition Facts", "nutrition_badges": "Nutrition badges",
    "barcode": "Barcode", "logo": "Logo / certification mark", "text": "Text",
}


class Builder:
    def __init__(self, art: Artwork, sheet: ContentSheet | None, answers: dict[str, str]):
        self.art, self.sheet, self.answers = art, sheet, answers
        self.rows: list[BriefRow] = []
        self.questions: list[Question] = []
        self.notes: list[str] = []
        self.near_miss: list[KeepItem] = []
        self._rule_once: set[str] = set()

    # ---------------------------------------------------------------- helpers
    def ans(self, key: str, default: str = "") -> str:
        return (self.answers.get(key) or default).strip()

    def row(self, **kw) -> BriefRow:
        r = BriefRow(id=f"R{len(self.rows) + 1}", **kw)
        self.rows.append(r)
        return r

    def ask(self, key: str, kind: str, text: str, options: list[str], recommended: str = "",
            evidence: str = "", affects: list[str] | None = None) -> Question:
        q = next((q for q in self.questions if q.key == key), None)
        if q:
            q.affects = sorted(set(q.affects + (affects or [])))
            return q
        q = Question(id=f"Q{len(self.questions) + 1}", key=key, kind=kind, text=text, options=options,
                     recommended=recommended or (options[0] if options else ""), evidence=evidence,
                     answer=self.answers.get(key, ""), affects=affects or [])
        self.questions.append(q)
        return q

    def once(self, rule_id: str) -> bool:
        if rule_id in self._rule_once:
            return False
        self._rule_once.add(rule_id)
        return True

    def pdp(self):
        return next((p for p in self.art.panels if "principal" in p.name.lower()), None)

    def find_text(self, text: str, kinds: tuple[str, ...] = ()) -> tuple[Element | None, float]:
        el, sc = self._find_single(text, kinds)
        if sc >= 0.9 or not text:
            return el, sc
        # the quoted copy may run over two stacked lines that were read as separate elements (common on photos)
        best_pair, best_sc = None, sc
        vis = [e for e in self.art.elements if not e.hidden and e.kind not in ("logo", "barcode")]
        for a in vis:
            for b in vis:
                if a is b or a.panel != b.panel:
                    continue
                gap = b.bbox[1] - a.bbox[3]
                over = min(a.bbox[2], b.bbox[2]) - max(a.bbox[0], b.bbox[0])
                if -2 <= gap <= max(a.size, b.size) * 1.2 and over > 0:
                    s2 = d.similarity(text, a.text + " " + b.text)
                    if s2 > best_sc + 0.1:
                        best_pair, best_sc = (a, b), s2
        if best_pair and best_sc >= 0.8:
            a, b = best_pair
            a.lines = list(a.lines) + list(b.lines)
            a.text = a.text + " " + b.text
            a.bbox = (min(a.bbox[0], b.bbox[0]), min(a.bbox[1], b.bbox[1]), max(a.bbox[2], b.bbox[2]), max(a.bbox[3], b.bbox[3]))
            a.align = "center" if abs((a.lines[0].bbox[0] + a.lines[0].bbox[2]) - (a.lines[-1].bbox[0] + a.lines[-1].bbox[2])) < 6 else a.align
            self.art.elements.remove(b)
            return a, best_sc
        return el, sc

    def _find_single(self, text: str, kinds: tuple[str, ...] = ()) -> tuple[Element | None, float]:
        best, score = None, 0.0
        for e in self.art.elements:
            if e.hidden or (kinds and e.kind not in kinds):
                continue
            s = d.similarity(text, e.text)
            if d.norm(text) and d.norm(text) in d.norm(e.text):
                s = max(s, 0.9 if len(d.norm(text)) > 0.6 * len(d.norm(e.text)) else 0.75)
            if s > score:
                best, score = e, s
        return best, score

    def sheet_rows(self, needle_re: str, repl, reason: str, src_kind: str, src_ref: str, change_id: str):
        if not self.sheet:
            return
        for f in self.sheet.fields:
            if f.label.startswith("Nutrition:") or not re.search(needle_re, f.value, re.I):
                continue
            new = re.sub(needle_re, repl, f.value, flags=re.I)
            if new == f.value:
                continue
            self.row(element=f"Content sheet: {f.label}", current=f.value, new=new,
                     location=f"Content sheet, cell {f.cell}", reason=reason, source_kind=src_kind,
                     source_ref=src_ref, origin="knock_on", rule_id="SHEET-SYNC", change_id=change_id,
                     apply_mode="sheet_only", apply_params={"ref": f"{f.sheet}!{f.cell}", "value": new})

    def has_vegan_claim(self) -> list[Element]:
        return [e for e in self.art.elements if not e.hidden and "vegan" in e.text.lower()
                and e.kind in ("dietary", "claim_text", "claim_badge", "logo")]

    def sheet_claims(self) -> str:
        f = self.sheet.get("Front/Back Panel Claims & Certifications") if self.sheet else None
        return f.value if f else ""

    # ---------------------------------------------------------------- change handlers
    def net_quantity(self, c: RequestedChange):
        old_g, new_g = d.parse_grams(c.old_text), d.parse_grams(c.new_text)
        if not new_g:
            self.ask(f"netq:{c.id}", "missing", "What is the new net quantity?", ["Enter value"],
                     evidence=f"Email: “{c.quote}”")
            return
        stmt, working = d.us_net_weight(new_g)
        nets = self.art.of_kind("net_weight")
        if old_g and nets and not any(abs((d.parse_grams(e.text) or 0) - old_g) < 1 for e in nets):
            shown = ", ".join(e.text for e in nets)
            self.ask(f"netq_conflict:{c.id}", "conflict",
                     f"The email says the pack is {c.old_text}, but the artwork shows {shown}. Which is right?",
                     [f"Artwork is right ({shown}); change it to {c.new_text}", f"Email is right; the artwork file is out of date"],
                     evidence=f"Email: “{c.quote}” · Artwork: {shown} at {nets[0].location}")
        for e in nets:
            q = re.search(r"\d+(?:[.,]\d+)?\s?(?:kg|g|oz|lb)\b", e.text, re.I)
            # a labelled field ("Net quantity: 200 g") keeps its label; a full statement ("NET WT 7 OZ (198g)") is replaced whole
            labelled = q and re.search(r"[A-Za-z][A-Za-z ]{2,}:\s*$", e.text[:q.start()]) is not None
            if labelled:  # a labelled field ("Net quantity: 200 g"): change only the value, keep the label
                newval = f"{d._round1(new_g)} g ({d._round1(new_g / d.G_PER_OZ)} oz)"
                self.row(element="Net weight", current=e.text, new=e.text[:q.start()] + newval + e.text[q.end():],
                         location=e.location, reason=f"Pack size change. US labels state metric and US units "
                         f"(21 CFR 101.105). {working}.", source_kind="email", source_ref=c.quote, change_id=c.id,
                         element_ids=[e.id], apply_mode="replace_in_paragraph",
                         apply_params={"old": q.group(0), "new": newval}, rule_id="NETQ-STATEMENT")
                continue
            self.row(element="Net weight", current=e.text, new=stmt, location=e.location,
                     reason=f"Pack size change. US labels state net quantity in metric and US units; packs of 1–4 lb also "
                            f"give pounds and ounces (21 CFR 101.105). {working}.",
                     source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[e.id],
                     apply_mode="replace_text", rule_id="NETQ-STATEMENT")
        pdp = self.pdp()
        if pdp and not any(e.panel == pdp.name for e in nets):
            r = self.row(element="Net weight on front panel", current="Not present on the front panel", new=stmt,
                         location=f"{pdp.name}, bottom 30%",
                         reason="US law requires the net quantity on the principal display panel, in the bottom 30% "
                                "(21 CFR 101.105(e), (f)). Today it appears only on the back panel.",
                         source_kind="rule", source_ref="21 CFR 101.105", origin="knock_on", rule_id="NETQ-PDP",
                         change_id=c.id, apply_mode="note_only", apply_params={"bbox": _bottom30(pdp.bbox)},
                         confidence="medium")
            q = self.ask("netq_pdp", "confirm", "The front panel has no net weight, which US law requires. Add it while this change is made?",
                         ["Yes, add it to the bottom of the front panel", "No, leave the front panel as it is"],
                         evidence=f"Net weight found only at {nets[0].location}" if nets else "No net weight found", affects=[r.id])
            if q.answer.startswith("No"):
                r.status = "rejected"
        # servings per container
        nfp = next((e for e in self.art.of_kind("nfp") if "servings per container" in e.text), None)
        if nfp:
            parsed = d.parse_nfp(" ".join(e.text for e in self.art.of_kind("nfp")))
            ss = parsed.get("serving_size")
            unit = parsed.get("serving_unit")
            ans = self.ans("serving_size")
            if ans:
                ss = d.parse_grams(ans) or ss
            if ss:
                txt, val, w = d.servings_statement(new_g, ss)
                cur_line = next((l.text for l in nfp.lines if "servings per container" in l.text), "")
                old_check = ""
                if parsed.get("servings") and old_g and abs(parsed["servings"] * ss - old_g) > ss / 2:
                    old_check = (f" The current figure is already inconsistent: {d._round1(parsed['servings'])} × "
                                 f"{d._round1(ss)} g = {d._round1(parsed['servings'] * ss)} g, not {d._round1(old_g)} g.")
                r = self.row(element="Servings per container", current=cur_line, new=txt, location=nfp.location,
                             reason=f"Follows from the new net weight; per-serving values stay per serving and must not be "
                                    f"scaled. {w}.{old_check}",
                             source_kind="rule", source_ref="21 CFR 101.9(b)(8)", origin="knock_on", rule_id="NETQ-SERVINGS",
                             change_id=c.id, element_ids=[nfp.id], apply_mode="replace_text",
                             apply_params={"line_match": "servings per container"},
                             confidence="high" if unit or ans else "medium")
                if not unit:
                    q = self.ask("serving_size", "missing",
                                 f"The Nutrition Facts panel shows the serving size as “{d._round1(ss)}” with no unit. What is the serving size?",
                                 [f"{d._round1(ss)}g", "A different serving size (type it)"],
                                 evidence=f"{nfp.location}: “Serving size {d._round1(ss)}”", affects=[r.id])
                    r2 = self.row(element="Serving size", current=f"Serving size {d._round1(ss)}",
                                  new=f"Serving size {d._round1(ss)}g, plus a household measure (e.g. 1 cup) to confirm",
                                  location=nfp.location, reason="The serving size has no unit. FDA requires a household measure "
                                  "followed by the metric quantity (21 CFR 101.9(b)(7)).", source_kind="rule",
                                  source_ref="21 CFR 101.9(b)(7)", origin="knock_on", rule_id="NFP-SERVING-UNIT",
                                  change_id=c.id, element_ids=[nfp.id], apply_mode="replace_text",
                                  apply_params={"line_match": rf"^{re.escape(d._round1(ss))}$", "new_line": f"{d._round1(ss)}g"},
                                  confidence="medium")
                    q.affects.append(r2.id)
        # GTIN
        if not any(x.type == "barcode" for x in self.changes):
            bc = self.art.of_kind("barcode")
            r = self.row(element="Barcode (GTIN)", current="Current barcode", new="New GTIN needed",
                         location=bc[0].location if bc else "Not found", reason="Any change to declared net content needs a new GTIN "
                         "(GS1 GTIN Management Standard). The email does not mention the barcode.", source_kind="rule",
                         source_ref="GS1 GTIN Management Standard", origin="knock_on", rule_id="GTIN-NETQ", change_id=c.id,
                         element_ids=[b.id for b in bc], apply_mode="note_only", blocking=True)
            self.ask("gtin", "conflict", "The pack size changes but the email says nothing about the barcode. GS1 requires a new GTIN. Who supplies it?",
                     ["GS1 team will supply a new GTIN; leave a placeholder", "Keep the current barcode (not allowed by GS1)"], affects=[r.id])
        # carton
        if old_g and new_g / old_g >= 1.15 and self.once("CARTON"):
            r = self.row(element="Carton size / dieline", current=f"Current carton for {c.old_text}",
                         new="Confirm the carton still fits the product, or supply the new dieline",
                         location="Whole carton", reason=f"The product grows by {round((new_g / old_g - 1) * 100)}%. "
                         "A bigger carton changes every panel's size and layout.", source_kind="rule",
                         source_ref="Pack engineering check", origin="knock_on", rule_id="NETQ-CARTON", change_id=c.id,
                         apply_mode="note_only", confidence="medium")
            self.ask("carton", "missing", f"Does {c.new_text} still fit the current carton?",
                     ["Yes, same carton and dieline", "No, a new dieline will follow"], affects=[r.id])
        printed = next((e.text for e in nets if d.parse_grams(e.text)), "")
        old_num = re.escape(re.sub(r"\D", "", printed or c.old_text) or "")  # sync from what is actually printed
        new_num = re.sub(r"\D", "", c.new_text)
        if old_num:
            self.sheet_rows(rf"\b{old_num}\s?(g|G)\b", lambda m: f"{new_num}{m.group(1)}",
                            "Keep the product record in sync with the new pack size.", "email", c.quote, c.id)
        if self.sheet:  # fields named as the net quantity follow the new value even when their old value differs
            done = {r.apply_params.get("ref") for r in self.rows}
            for f in self.sheet.fields:
                if re.search(r"net.?(quantity|weight|contents)|package size", f.label, re.I) and \
                        f"{f.sheet}!{f.cell}" not in done and d.parse_grams(f.value) and abs(d.parse_grams(f.value) - new_g) > 0.5:
                    val = f"{d._round1(new_g)} g"
                    self.row(element=f"Content sheet: {f.label}", current=f.value, new=val, location=f"Content sheet, cell {f.cell}",
                             reason="The approved net quantity must match the new pack.", source_kind="email", source_ref=c.quote,
                             origin="knock_on", rule_id="SHEET-SYNC", change_id=c.id, apply_mode="sheet_only",
                             apply_params={"ref": f"{f.sheet}!{f.cell}", "value": val})
        if self.sheet and nfp and ss:
            f = self.sheet.get("Number of Servings per Package")
            if f:
                _, val, _ = d.servings_statement(new_g, ss)
                self.row(element=f"Content sheet: {f.label}", current=f.value, new=f"about {d._round1(val)}",
                         location=f"Content sheet, cell {f.cell}", reason="Servings change with the new net weight.",
                         source_kind="rule", source_ref="21 CFR 101.9(b)(8)", origin="knock_on", rule_id="SHEET-SYNC",
                         change_id=c.id, apply_mode="sheet_only",
                         apply_params={"ref": f"{f.sheet}!{f.cell}", "value": f"about {d._round1(val)}"})

    def ingredient_replace(self, c: RequestedChange):
        ing = next(iter(self.art.of_kind("ingredients")), None)
        if not ing:
            self.ask(f"ing_missing:{c.id}", "conflict", "No ingredient list was found on the artwork.", ["Point me to it"])
            return
        header, items = d.split_ingredients(ing.text)
        idx, score, near = d.match_item(items, c.old_text)
        if idx < 0 or score < 0.25:
            self.ask(f"ing_notfound:{c.id}", "conflict",
                     f"The email changes “{c.old_text}”, but no matching ingredient is on the artwork. Which ingredient is meant?",
                     items[:8], evidence=f"Ingredient list at {ing.location}")
            return
        old_item = items[idx]
        new_name = d.title_ingredient(c.new_text)
        pct = d.quid(old_item)
        new_item = new_name
        if pct:
            a = self.ans(f"quid:{c.id}")
            m = re.search(r"(\d+(?:\.\d+)?)", a or "")
            new_item = f"{new_name} ({m.group(1)}%)" if m else f"{new_name} (TBC%)"
        r = self.row(element="Ingredient list", current=old_item, new=new_item,
                     location=f"{ing.location} (item {idx + 1} of {len(items)})",
                     reason=f"Recipe change. Ingredients are listed by weight, highest first (21 CFR 101.4(a)); "
                            f"place {new_name} by its weight.",
                     source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[ing.id],
                     apply_mode="replace_in_paragraph", apply_params={"old": old_item, "new": new_item},
                     confidence="high" if score > 0.6 else "medium")
        if pct:
            self.ask(f"quid:{c.id}", "missing",
                     f"The label declares “{old_item}”. What percentage of {new_name.lower()} goes into the new recipe?",
                     ["Not known yet: mark TBC and block print", "Type the percentage (e.g. 5%)"],
                     evidence=f"{ing.location}: “{old_item}”", affects=[r.id])
        for n in near:
            self.near_miss.append(KeepItem(element="Ingredient list", text=items[n], location=ing.location,
                                           note=f"Similar wording to “{c.old_text}”; not part of this change"))
        # sheet sync
        if self.sheet:
            f = self.sheet.get("Ingredient List")
            if f:
                if not hasattr(self, "_sheet_ing"):
                    self._sheet_ing = d.split_ingredients(f.value)
                    self._sheet_ing_row = None
                h2, it2 = self._sheet_ing
                j, s2, _ = d.match_item(it2, c.old_text)
                if j >= 0 and s2 > 0.25:
                    sheet_pct = d.quid(it2[j])
                    if pct and sheet_pct and sheet_pct != pct and self.once(f"SHEETCONF-{c.id}"):
                        self.ask(f"sheetconf:{c.id}", "conflict",
                                 f"“{old_item}” on the artwork, but “{it2[j]}” in the content sheet. Which was the approved value?",
                                 [f"Artwork ({pct}%)", f"Content sheet ({sheet_pct}%)"],
                                 evidence=f"Artwork {ing.location} vs content sheet cell {f.cell}")
                    it2[j] = new_item
                    joined = d.join_ingredients(h2, it2)
                    if self._sheet_ing_row is None:
                        self._sheet_ing_row = self.row(
                            element="Content sheet: Ingredient List", current=f.value, new=joined,
                            location=f"Content sheet, cell {f.cell}", reason="Keep the product record in sync.",
                            source_kind="email", source_ref=c.quote, origin="knock_on", rule_id="SHEET-SYNC",
                            change_id=c.id, apply_mode="sheet_only", apply_params={"ref": f"{f.sheet}!{f.cell}", "value": joined})
                    else:
                        self._sheet_ing_row.new = joined
                        self._sheet_ing_row.apply_params["value"] = joined
                        self._sheet_ing_row.source_ref += " · " + c.quote
            base = re.sub(r"\(.*?\)", "", old_item).strip()
            if base and len(base) > 3:
                self._sheet_rows_except(base, new_name, c)
        self._recipe_knockons(c, old_item, new_item)

    def _sheet_rows_except(self, base, new_name, c):
        if not self.sheet:
            return
        for f in self.sheet.fields:
            if f.label in ("Ingredient List",) or f.label.startswith("Nutrition:"):
                continue
            if re.search(rf"\b{re.escape(base)}\b", f.value, re.I):
                new = re.sub(rf"\b{re.escape(base)}\b", new_name, f.value, flags=re.I)
                self.row(element=f"Content sheet: {f.label}", current=f.value, new=new,
                         location=f"Content sheet, cell {f.cell}", reason="Keep the product record in sync.",
                         source_kind="email", source_ref=c.quote, origin="knock_on", rule_id="SHEET-SYNC",
                         change_id=c.id, apply_mode="sheet_only", apply_params={"ref": f"{f.sheet}!{f.cell}", "value": new})

    def ingredient_add(self, c: RequestedChange):
        ing = next(iter(self.art.of_kind("ingredients")), None)
        if not ing:
            return
        header, items = d.split_ingredients(ing.text)
        new_item = d.title_ingredient(c.new_text)
        pos = self.ans(f"pos:{c.id}")
        r = self.row(element="Ingredient list", current="(not present)", new=new_item, location=ing.location,
                     reason="New ingredient. Place it by weight, highest first (21 CFR 101.4(a)).", source_kind="email",
                     source_ref=c.quote, change_id=c.id, element_ids=[ing.id], apply_mode="replace_in_paragraph",
                     apply_params={"insert_after": pos, "new": new_item}, confidence="medium")
        self.ask(f"pos:{c.id}", "missing", f"Where does {new_item} go in the ingredient list (by weight)?",
                 [f"After {it}" for it in items[:6]], affects=[r.id])
        self._recipe_knockons(c, "", new_item)

    def ingredient_remove(self, c: RequestedChange):
        ing = next(iter(self.art.of_kind("ingredients")), None)
        if not ing:
            return
        header, items = d.split_ingredients(ing.text)
        idx, score, near = d.match_item(items, c.old_text)
        if idx < 0 or score < 0.25:
            return
        self.row(element="Ingredient list", current=items[idx], new="(remove)", location=ing.location,
                 reason="Recipe change.", source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[ing.id],
                 apply_mode="replace_in_paragraph", apply_params={"old": items[idx], "new": ""})
        self._recipe_knockons(c, items[idx], "")

    def _recipe_knockons(self, c: RequestedChange, old_item: str, new_item: str):
        # nutrition values
        if self.once("NFP-TBC"):
            nfp = self.art.of_kind("nfp")
            r = self.row(element="Nutrition Facts values", current="Values for the current recipe",
                         new="New values from the product team for the new recipe (mark TBC until supplied)",
                         location=nfp[0].location if nfp else "Nutrition Facts panel",
                         reason="The recipe changes, so fat, sugars and calories change. Values are never estimated here.",
                         source_kind="rule", source_ref="21 CFR 101.9", origin="knock_on", rule_id="NFP-TBC",
                         change_id=c.id, element_ids=[e.id for e in nfp], apply_mode="note_only", blocking=True)
            q = self.ask("nutrition", "missing", "The recipe changes. Send updated Nutrition Facts values, or mark the panel TBC for now?",
                         ["Mark TBC and block print until values arrive", "Values are unchanged (R&D confirmed)"], affects=[r.id])
            if q.answer.startswith("Values are unchanged"):
                r.status = "rejected"
            badges = self.art.of_kind("nutrition_badges")
            for b in badges:
                r2 = self.row(element="Nutrition badges", current=b.text[:80] + ("…" if len(b.text) > 80 else ""),
                              new="Update to match the new nutrition values", location=b.location,
                              reason="These badges repeat per-serving nutrition values, which change with the recipe.",
                              source_kind="rule", source_ref="Consistency with Nutrition Facts", origin="knock_on",
                              rule_id="NFP-BADGES", change_id=c.id, element_ids=[b.id], apply_mode="note_only")
                q.affects.append(r2.id)
        # allergens
        allergen_el = next(iter(self.art.of_kind("allergen")), None)
        added = {k: v for k, v in d.allergens_in(new_item).items() if k not in d.allergens_in(old_item)}
        for grp, terms in added.items():
            stmt = allergen_el.text if allergen_el else ""
            if grp.lower() not in stmt.lower() or "may contain" in stmt.lower():
                self.row(element="Allergen statement", current=stmt or "(none)",
                         new=f"Add “Contains: {grp}” for {', '.join(terms)}",
                         location=allergen_el.location if allergen_el else "Back panel, near ingredients",
                         reason=f"{grp} is a major food allergen and must be declared (FALCPA, 21 U.S.C. 343(w)).",
                         source_kind="rule", source_ref="FALCPA 21 U.S.C. 343(w)", origin="knock_on", rule_id="ALLERGEN-ADD",
                         change_id=c.id, element_ids=[allergen_el.id] if allergen_el else [], apply_mode="note_only",
                         blocking=True)
        # vegan
        vegan_els = self.has_vegan_claim()
        sheet_vegan = "vegan" in self.sheet_claims().lower()
        old_nv, new_nv = d.has_term(old_item, d.NON_VEGAN_TERMS), d.has_term(new_item, d.NON_VEGAN_TERMS)
        if old_nv and not new_nv and (vegan_els or sheet_vegan) and self.once("VEGAN-OK"):
            r = self.row(element="Vegan claims", current="“Suitable for Vegans” and the Certified Vegan mark, while the "
                         f"recipe contains {', '.join(old_nv)} (a contradiction today)",
                         new="Keep: the claims become true once honey is removed", location="; ".join(
                             sorted({e.location for e in vegan_els})) or "Dietary statement and vegan mark",
                         reason=f"{', '.join(old_nv).capitalize()} is not vegan. Replacing it fixes an existing contradiction.",
                         source_kind="rule", source_ref="Claim consistency", origin="knock_on", rule_id="VEGAN-FIXED",
                         change_id=c.id, element_ids=[e.id for e in vegan_els], apply_mode="note_only", confidence="medium")
            self.ask("vegan_cert", "confirm", "Does the vegan certification (vegan.org) cover the new recipe?",
                     ["Yes, certification is updated", "Not yet; keep the claims and flag them", "Remove the vegan claims"],
                     affects=[r.id])
        if new_nv and (vegan_els or sheet_vegan) and self.once("VEGAN-BROKEN"):
            self.row(element="Vegan claims", current="; ".join(e.text[:60] for e in vegan_els) or "Certified Vegan mark",
                     new="Remove all vegan claims and the vegan mark", location="; ".join(sorted({e.location for e in vegan_els})),
                     reason=f"{', '.join(new_nv).capitalize()} is not vegan.", source_kind="rule", source_ref="Claim consistency",
                     origin="knock_on", rule_id="VEGAN-BROKEN", change_id=c.id, element_ids=[e.id for e in vegan_els],
                     apply_mode="note_only", blocking=True)
        # added sugars vs "no added sugar"
        if d.has_term(new_item, d.ADDED_SUGAR_TERMS) and self.once("NAS"):
            for b in [e for e in self.art.of_kind("claim_badge") if "ADDED SUGAR" in e.text.upper()]:
                remove = not self.ans("nas_badge").startswith("Keep")
                r = self.row(element="“No added sugar” badge", current=b.text,
                             new="Remove the badge" if remove else "Keep (user decision; not compliant)",
                             location=b.location,
                             reason=f"{new_item.split('(')[0].strip()} is an added sugar, so “no added sugar” is not allowed "
                                    "(21 CFR 101.60(c)(2)). The claim was already false with coconut sugar and cane sugar.",
                             source_kind="rule", source_ref="21 CFR 101.60(c)(2)", origin="knock_on", rule_id="NAS-CLAIM",
                             change_id=c.id, element_ids=[b.id], apply_mode="clear_area" if remove else "note_only",
                             apply_params={"pad": round(b.size * 1.9, 1)})
                self.ask("nas_badge", "conflict", "“NO ADDED SUGAR” is not allowed once date syrup is added (it was already false). Remove the badge?",
                         ["Remove the badge", "Keep it (not compliant)"], evidence=f"Badge at {b.location}", affects=[r.id])
        # organic
        if ("organic" in self.sheet_claims().lower() or any("organic" in e.text.lower() for e in self.art.of_kind("claim_text"))) \
                and new_item and self.once(f"ORGANIC-{c.id}"):
            q = self.ask(f"organic:{c.id}", "confirm", f"Is the {new_item.split('(')[0].strip().lower()} certified organic? "
                         "The pack carries the USDA Organic seal.", ["Yes, organic", "No, review the organic claims"])
            if q.answer.startswith("No"):
                self.row(element="Organic claims", current="USDA Organic seal and “certified organic” text",
                         new="Review: a non-organic ingredient may break the organic claim", location="Back panel",
                         reason="Products labelled organic need at least 95% organic ingredients (7 CFR 205.301).",
                         source_kind="user", source_ref=f"Answer to {q.id}", origin="knock_on", rule_id="ORGANIC",
                         change_id=c.id, apply_mode="note_only", blocking=True)

    def copy_change(self, c: RequestedChange):
        el, score = self.find_text(c.old_text) if c.old_text else (None, 0)
        if c.type == "copy_add" or not c.old_text:
            r = self.row(element="New copy", current="(not present)", new=c.new_text,
                         location=self.ans(f"where:{c.id}") or "To be confirmed", reason="New copy requested.",
                         source_kind="email", source_ref=c.quote, change_id=c.id, apply_mode="note_only", confidence="medium")
            self.ask(f"where:{c.id}", "missing", f"Where should “{c.new_text}” go?",
                     [p.name for p in self.art.panels if p.row == "main"][:4], affects=[r.id])
            return
        if (not el or score < 0.6) and c.new_text:
            # the sender paraphrased the old text; the new copy names its statement ("Contains: ...", "Store ...")
            kind = next((k for rx, k in ((r"^\s*contains\s*:", "allergen"), (r"^\s*ingredients?\s*:", "ingredients"),
                                         (r"^\s*(store|keep)\b", "storage"), (r"^\s*dietary", "dietary"))
                         if re.search(rx, c.new_text, re.I)), None)
            target = next(iter(self.art.of_kind(kind)), None) if kind else None
            if target:
                r = self.row(element=KIND_LABEL.get(target.kind, "Text"), current=target.text, new=c.new_text,
                             location=target.location, reason=f"Statement change requested. The email describes the old text as "
                             f"“{c.old_text}”, so the target was matched by statement type; please confirm.",
                             source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[target.id],
                             apply_mode="replace_text", confidence="medium")
                self.ask(f"copy_target:{c.id}", "confirm", f"Replace the whole {KIND_LABEL.get(target.kind, 'statement').lower()} "
                         f"with “{c.new_text}”?", ["Yes, replace the whole statement", "No, only part of it (I'll edit the row)"],
                         evidence=f"{target.location}: “{target.text[:90]}”", affects=[r.id])
                return
        if not el or score < 0.6:
            self.ask(f"copy_notfound:{c.id}", "conflict",
                     f"The email quotes “{c.old_text}”, which is not on the artwork. Which text is meant?",
                     ["Ignore this change", "I'll point to it"], evidence=f"Closest match: “{el.text[:80]}”" if el else "")
            return
        label = KIND_LABEL.get(el.kind, "Text")
        if c.type == "copy_remove":
            mode = "clear_area" if el.kind == "claim_badge" else "replace_text"
            self.row(element=label, current=el.text, new="(remove)", location=el.location, reason="Removal requested.",
                     source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[el.id], apply_mode=mode,
                     apply_params={"new_text": "", "pad": round(el.size * 1.9, 1)})
            return
        exact = d.norm(c.old_text) == d.norm(el.text)
        part = None if exact else re.search(r"\s*".join(re.escape(w) for w in c.old_text.split()), el.text, re.I)
        if part:  # replace only the quoted words; the rest of the element (e.g. a bold label) stays as set
            full = el.text[:part.start()] + c.new_text + el.text[part.end():]
            r = self.row(element=label, current=el.text, new=full, location=el.location, reason="Copy change requested.",
                         source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[el.id],
                         apply_mode="replace_in_paragraph", apply_params={"old": part.group(0), "new": c.new_text})
        else:
            bullet = re.match(r"^\s*([•\-\*·])\s*", el.text)
            if bullet and not c.new_text.lstrip().startswith(bullet.group(1)):
                c = c.model_copy(update={"new_text": f"{bullet.group(1)} {c.new_text}"})  # keep list bullets
            r = self.row(element=label, current=el.text, new=c.new_text, location=el.location,
                         reason="Marketing copy change requested." if el.kind == "marketing_copy" else "Copy change requested.",
                         source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[el.id],
                         apply_mode="replace_text", confidence="high" if exact else "medium")
        old_end, new_end = el.text.strip()[-1:], c.new_text.strip()[-1:]
        if old_end in "!." and new_end.isalnum():
            self.ask(f"punct:{c.id}", "confirm",
                     f"The old line ends with “{old_end}”; the new line has no closing punctuation. Use it exactly as written?",
                     ["Exactly as written in the email", f"Add “{old_end}” at the end"], affects=[r.id])
            if self.ans(f"punct:{c.id}").startswith("Add"):
                r.new = c.new_text.rstrip() + old_end
        if self.sheet:
            for f in self.sheet.fields:
                if d.similarity(f.value, el.text) > 0.85:
                    self.row(element=f"Content sheet: {f.label}", current=f.value, new=r.new,
                             location=f"Content sheet, cell {f.cell}", reason="Keep the product record in sync.",
                             source_kind="email", source_ref=c.quote, origin="knock_on", rule_id="SHEET-SYNC",
                             change_id=c.id, apply_mode="sheet_only", apply_params={"ref": f"{f.sheet}!{f.cell}", "value": r.new})

    def barcode(self, c: RequestedChange):
        bc = self.art.of_kind("barcode")
        upc = self.sheet.get("UPC / Barcode").value if self.sheet and self.sheet.get("UPC / Barcode") else "current UPC"
        self.row(element="Barcode (UPC-A)", current=f"UPC {upc}" if upc[0].isdigit() else upc,
                 new="Remove the old barcode; leave a marked empty area “BARCODE TBC (GS1)” until the new GTIN arrives",
                 location=bc[0].location if bc else "Not found on artwork",
                 reason="Requested. The old code must not stay on the pack: a net-content change needs a new GTIN "
                        "(GS1 GTIN Management Standard). Print is blocked until the new number is supplied.",
                 source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[b.id for b in bc],
                 apply_mode="clear_area" if bc else "note_only", apply_params={"label": "BARCODE TBC (GS1)"}, blocking=True)
        if self.sheet and self.sheet.get("UPC / Barcode"):
            f = self.sheet.get("UPC / Barcode")
            self.row(element="Content sheet: UPC / Barcode", current=f.value, new="TBC (new GTIN from GS1)",
                     location=f"Content sheet, cell {f.cell}", reason="Old code is retired with the pack size change.",
                     source_kind="email", source_ref=c.quote, origin="knock_on", rule_id="SHEET-SYNC", change_id=c.id,
                     apply_mode="sheet_only", apply_params={"ref": f"{f.sheet}!{f.cell}", "value": "TBC (new GTIN from GS1)"})

    def other(self, c: RequestedChange):
        el, score = self.find_text(c.old_text) if c.old_text else (None, 0)
        self.row(element=KIND_LABEL.get(el.kind, "Text") if el and score > 0.6 else "Other change",
                 current=el.text if el and score > 0.6 else c.old_text, new=c.new_text or c.details,
                 location=el.location if el and score > 0.6 else "To be confirmed", reason=c.details or "Requested.",
                 source_kind="email", source_ref=c.quote, change_id=c.id,
                 element_ids=[el.id] if el and score > 0.6 else [], apply_mode="note_only", confidence="medium")

    # ---------------------------------------------------------------- run
    def build(self, changes: list[RequestedChange]):
        self.changes = changes
        order = {"net_quantity": 0, "ingredient_replace": 1, "ingredient_remove": 1, "ingredient_add": 1,
                 "copy_replace": 2, "copy_remove": 2, "copy_add": 2, "claim_change": 2, "barcode": 3}
        for c in sorted(changes, key=lambda c: order.get(c.type, 4)):
            {"net_quantity": self.net_quantity, "ingredient_replace": self.ingredient_replace,
             "ingredient_add": self.ingredient_add, "ingredient_remove": self.ingredient_remove,
             "copy_replace": self.copy_change, "copy_remove": self.copy_change, "copy_add": self.copy_change,
             "claim_change": self.copy_change if c.old_text else self.other, "barcode": self.barcode,
             }.get(c.type, self.other)(c)
        # requested rows first, knock-ons after, sheet rows last
        rank = {"requested": 0, "knock_on": 1, "ai_suggestion": 2}
        self.rows.sort(key=lambda r: (r.apply_mode == "sheet_only", rank[r.origin], int(r.id[1:])))
        idmap = {}
        for i, r in enumerate(self.rows, 1):
            idmap[r.id] = f"R{i}"
            r.id = f"R{i}"
        for q in self.questions:
            q.affects = sorted({idmap.get(a, a) for a in q.affects}, key=lambda s: int(s[1:]) if s[1:].isdigit() else 0)
        return self


def _bottom30(b):
    x0, y0, x1, y1 = b
    return (x0 + 20, y1 - 0.3 * (y1 - y0), x1 - 20, y1 - 8)


def keep_list(art: Artwork, rows: list[BriefRow], near_miss: list[KeepItem]) -> list[KeepItem]:
    touched = {eid for r in rows if r.status != "rejected" and r.apply_mode != "note_only" for eid in r.element_ids}
    noted = {eid for r in rows if r.status != "rejected" for eid in r.element_ids}
    out = []
    for e in art.elements:
        if e.hidden or e.id in touched:
            continue
        note = "Only part of this element changes; keep the rest as is" if e.id in noted else ""
        out.append(KeepItem(element=KIND_LABEL.get(e.kind, e.kind.replace("_", " ").capitalize()),
                            text=e.text if len(e.text) < 140 else e.text[:137] + "…", location=e.location, note=note))
    return near_miss + out


def build_brief(changes, art, sheet, answers):
    b = Builder(art, sheet, answers).build(changes)
    return b
