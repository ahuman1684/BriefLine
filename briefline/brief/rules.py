"""Deterministic knock-on rules: requested changes + artwork + content sheet -> brief rows and questions.

Pure function of its inputs (including the user's answers), so it can be re-run after every answer
without calling the LLM again.
"""
from __future__ import annotations

import re

from .. import categories as cats
from .. import domain as d
from ..models import Artwork, BriefRow, ContentSheet, Element, KeepItem, Question, RequestedChange

KIND_LABEL = {
    "marketing_copy": "Marketing tagline", "claim_badge": "Claim badge", "claim_text": "Claim statement",
    "dietary": "Dietary statement", "allergen": "Allergen statement", "ingredients": "Ingredient list",
    "net_weight": "Net weight", "storage": "Storage instructions", "producer": "Producer line",
    "brand_copy": "Brand copy", "nfp": "Nutrition Facts", "nutrition_badges": "Nutrition badges",
    "barcode": "Barcode", "logo": "Logo / certification mark", "text": "Text",
    "active_ingredient": "Active ingredient / strength", "warning": "Warning statement", "ndc": "NDC",
    "rx_only": "Rx only legend", "lot_exp": "Lot / expiry area", "origin": "Country of origin",
    "directions": "Directions", "spec_field": "Product data field",
}
NDC_CODE = re.compile(r"\b\d{4,5}-\d{3,4}-\d{1,2}\b")
STRENGTH = re.compile(r"\d+(?:\.\d+)?\s?(mg|mcg|µg|g|%|mg/ml|iu)\b", re.I)


def phrase_re(text: str) -> str:
    """Regex for a quoted phrase as a whole: "10 mg" must not match inside "110 mg"."""
    body = r"\s*".join(re.escape(w) for w in text.split())
    return (r"(?<![\w.])" if text[:1].isalnum() else "") + body + (r"(?![\w])" if text[-1:].isalnum() else "")


class Builder:
    def __init__(self, art: Artwork, sheet: ContentSheet | None, answers: dict[str, str]):
        self.art, self.sheet, self.answers = art, sheet, answers
        self.rows: list[BriefRow] = []
        self.questions: list[Question] = []
        self.notes: list[str] = []
        self.near_miss: list[KeepItem] = []
        self._rule_once: set[str] = set()
        self.cat = cats.category_of(art, sheet)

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
        kind = d.quantity_kind(c.new_text) or d.quantity_kind(c.old_text)
        if kind in ("volume", "count"):
            return self.net_other(c, kind)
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
        self.gtin_knockon(c, "Any change to declared net content needs a new GTIN")
        if old_g:
            self.carton_knockon(c, new_g / old_g)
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

    def gtin_knockon(self, c: RequestedChange, why: str):
        if any(x.type == "barcode" for x in self.changes) or not self.once("GTIN"):
            return
        bc = self.art.of_kind("barcode")
        digits = [e for e in self.art.elements if not e.hidden and len(re.sub(r"\D", "", e.text)) in (8, 12, 13, 14)
                  and len(re.sub(r"\D", "", e.text)) >= 0.75 * len(re.sub(r"\s", "", e.text))]  # human-readable number
        bc = bc + digits
        r = self.row(element="Barcode (GTIN)", current="Current barcode" + (f" {digits[0].text}" if digits else ""),
                     new="New GTIN needed: bars and the printed number",
                     location=bc[0].location if bc else "Not found", reason=f"{why} (GS1 GTIN Management Standard). "
                     "The email does not mention the barcode.", source_kind="rule",
                     source_ref="GS1 GTIN Management Standard", origin="knock_on", rule_id="GTIN-NETQ", change_id=c.id,
                     element_ids=[b.id for b in bc], apply_mode="note_only", blocking=True)
        self.ask("gtin", "conflict", "This change needs a new GTIN under GS1 rules, but the email says nothing about the barcode. "
                 "Who supplies it?", ["GS1 team will supply a new GTIN; leave a placeholder",
                                      "Keep the current barcode (not allowed by GS1)"], affects=[r.id])

    def carton_knockon(self, c: RequestedChange, ratio: float):
        if ratio < 1.15 or not self.once("CARTON"):
            return
        r = self.row(element="Carton size / dieline", current=f"Current carton for {c.old_text}",
                     new="Confirm the carton still fits the product, or supply the new dieline",
                     location="Whole carton", reason=f"The product grows by {round((ratio - 1) * 100)}%. "
                     "A bigger carton changes every panel's size and layout.", source_kind="rule",
                     source_ref="Pack engineering check", origin="knock_on", rule_id="NETQ-CARTON", change_id=c.id,
                     apply_mode="note_only", confidence="medium")
        self.ask("carton", "missing", f"Does {c.new_text} still fit the current carton?",
                 ["Yes, same carton and dieline", "No, a new dieline will follow"], affects=[r.id])

    def ndc_knockon(self, c: RequestedChange, what: str):
        """Pharma: a new strength needs a new NDC product code; a new pack size a new package code (21 CFR 207.35)."""
        if self.cat != "pharma":
            return
        whats = getattr(self, "_ndc_what", [])
        if what in whats:
            return
        self._ndc_what = whats + [what]
        if len(self._ndc_what) > 1:  # strength and pack size both change: product and package codes
            for r in self.rows:
                if r.rule_id == "NDC-CHANGE":
                    r.reason = ("A new strength and a new pack size: the NDC product code and package code both change "
                                "(21 CFR 207.35). The NDC is also encoded in the barcode and the DSCSA 2D code.")
                    if r.apply_mode == "note_only":
                        r.new = "New NDC: product and package codes change"
            q = next((q for q in self.questions if q.key == "ndc"), None)
            if q:
                q.text = "The strength and the pack size change, so the NDC changes. What is the new NDC?"
            return
        els = [e for e in self.art.elements if not e.hidden and NDC_CODE.search(e.text) and "ndc" in e.text.lower()]
        part = "product code (middle segment)" if what == "strength" else "package code (last segment)"
        typed = NDC_CODE.search(self.ans("ndc"))
        rows = []
        for e in els:
            old = NDC_CODE.search(e.text).group(0)
            rows.append(self.row(element="NDC", current=e.text, new=e.text.replace(old, typed.group(0)) if typed else
                                 f"New NDC: {part} changes",
                                 location=e.location, reason=f"A new {what} is a new drug listing: the NDC {part} must change "
                                 "(21 CFR 207.35). The NDC is also encoded in the barcode and the DSCSA 2D code.",
                                 source_kind="rule", source_ref="21 CFR 207.35", origin="knock_on", rule_id="NDC-CHANGE",
                                 change_id=c.id, element_ids=[e.id],
                                 apply_mode="replace_in_paragraph" if typed else "note_only",
                                 apply_params={"old": old, "new": typed.group(0)} if typed else {},
                                 blocking=not typed))
        if not els:
            rows.append(self.row(element="NDC", current="(not found on the artwork)", new=f"New NDC: {part} changes",
                                 location="To be confirmed", reason="21 CFR 207.35", source_kind="rule", source_ref="21 CFR 207.35",
                                 origin="knock_on", rule_id="NDC-CHANGE", change_id=c.id, apply_mode="note_only", blocking=True))
        self.ask("ndc", "missing", f"The {what} changes, so the NDC {part} changes too. What is the new NDC?",
                 ["Regulatory will supply it; mark NDC TBC and block print", "Type the new NDC (e.g. 71234-205-90)"],
                 evidence="; ".join(f"{e.location}: {e.text[:40]}" for e in els[:3]), affects=[r.id for r in rows])
        self.gtin_knockon(c, "The NDC is part of the drug's GTIN, so a new NDC needs a new GTIN")

    def also_elsewhere(self, c: RequestedChange, first: Element, old: str, new: str, label_reason: str = ""):
        """The same copy printed on other panels changes too, so the panels never disagree."""
        if len(d.norm(old)) < 2:
            return []
        rx = phrase_re(old)
        out = []
        for e in self.art.elements:
            if e is first or e.hidden or e.kind in ("logo", "barcode") or not re.search(rx, e.text, re.I):
                continue
            exact = d.norm(e.text) == d.norm(old)
            m = re.search(rx, e.text, re.I)
            out.append(self.row(element=KIND_LABEL.get(e.kind, "Text"), current=e.text,
                                new=new if exact else e.text[:m.start()] + new + e.text[m.end():], location=e.location,
                                reason=f"The same {label_reason or 'copy'} is printed here too; it changes everywhere so the "
                                       "panels stay consistent.", source_kind="email", source_ref=c.quote, change_id=c.id,
                                element_ids=[e.id], rule_id="COPY-ALL",
                                apply_mode="replace_text" if exact else "replace_in_paragraph",
                                apply_params={} if exact else {"old": m.group(0), "new": new}))
        return out

    def net_other(self, c: RequestedChange, kind: str):
        """Net contents by volume (mL / fl oz) or by count (tablets, pairs...)."""
        nets = [e for e in self.art.of_kind("net_weight") if d.quantity_kind(e.text) == kind]
        if kind == "volume":
            old_v, new_v = d.parse_ml(c.old_text), d.parse_ml(c.new_text)
        else:
            oc, nc = d.parse_count(c.old_text), d.parse_count(c.new_text)
            old_v, new_v = (oc[0] if oc else None), (nc[0] if nc else None)
        if not new_v:
            self.ask(f"netq:{c.id}", "missing", "What is the new net quantity?", ["Enter value"], evidence=f"Email: “{c.quote}”")
            return
        parse = d.parse_ml if kind == "volume" else (lambda t: (d.parse_count(t) or (None,))[0])
        if old_v and nets and not any(abs((parse(e.text) or 0) - old_v) < 0.6 for e in nets):
            shown = ", ".join(e.text for e in nets)
            self.ask(f"netq_conflict:{c.id}", "conflict",
                     f"The email says the pack is {c.old_text}, but the artwork shows {shown}. Which is right?",
                     [f"Artwork is right ({shown}); change it to {c.new_text}", "Email is right; the artwork file is out of date"],
                     evidence=f"Email: “{c.quote}” · Artwork: {shown} at {nets[0].location}")
        cite = {"cosmetics": "21 CFR 701.13", "pharma": "21 CFR 201.51, 201.100(b)(2)"}.get(self.cat, "21 CFR 101.105")
        done = set()
        for e in nets:
            if kind == "volume":
                stmt, working = d.us_net_volume(new_v, e.text)
                self.row(element="Net contents", current=e.text, new=stmt, location=e.location,
                         reason=f"Pack size change. Liquids state net contents in metric and US fluid ounces ({cite}). {working}.",
                         source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[e.id],
                         apply_mode="replace_text", rule_id="NETQ-STATEMENT")
            else:
                m = re.search(rf"\b{old_v if old_v else '\\d+'}(\s*)({d.COUNT_UNITS})\b", e.text, re.I) or \
                    re.search(rf"\b\d+(\s*)({d.COUNT_UNITS})\b", e.text, re.I)
                newtxt = f"{new_v}{m.group(1)}{m.group(2)}"
                self.row(element="Quantity", current=e.text, new=e.text[:m.start()] + newtxt + e.text[m.end():],
                         location=e.location, reason=f"Pack count change ({cite}).", source_kind="email", source_ref=c.quote,
                         change_id=c.id, element_ids=[e.id], apply_mode="replace_in_paragraph",
                         apply_params={"old": m.group(0), "new": newtxt}, rule_id="NETQ-STATEMENT")
            done.add(e.id)
        # the old quantity quoted inside other copy ("Each carton contains 30 tablets", "VAPORISATEUR 50 mL")
        if old_v:
            unit_rx = r"(ml|mL|ML)" if kind == "volume" else rf"({d.COUNT_UNITS})"
            rx = rf"(?<![\d.]){d._round1(old_v)}(\s*){unit_rx}\b"
            for e in self.art.elements:
                if e.id in done or e.hidden or e.kind in ("logo", "barcode"):
                    continue
                m = re.search(rx, e.text, re.I if kind == "count" else 0)
                if not m:
                    continue
                newtxt = f"{d._round1(new_v)}{m.group(1)}{m.group(2)}"
                full = e.text[:m.start()] + newtxt + e.text[m.end():]
                reason = "The pack size is also stated here; it changes with the net contents."
                lay = re.search(r"(\d+)(\s+[^\d×x]*?\s*[x×]\s*)(\d+)", e.text[m.end():]) if kind == "count" else None
                conf, q = "high", None
                if lay and int(lay.group(1)) * int(lay.group(3)) == old_v:  # "(3 blister strips × 10 tablets)" must still add up
                    per = int(lay.group(3))
                    a = self.ans(f"blister:{c.id}")
                    typed = re.match(r"\s*(\d+)\s*[x×]\s*(\d+)", a or "")
                    n_strips = int(typed.group(1)) if typed else (new_v // per if new_v % per == 0 else None)
                    per = int(typed.group(2)) if typed else per
                    if n_strips:
                        off = m.end() - m.start() - len(newtxt)
                        st, en = lay.start(1) + m.end() - off, lay.end(3) + m.end() - off
                        full = full[:st] + f"{n_strips}{lay.group(2)}{per}" + full[en:]
                        reason += f" The layout must add up: {n_strips} × {per} = {n_strips * per}."
                    conf = "medium"
                    q = self.ask(f"blister:{c.id}", "confirm" if n_strips else "missing",
                                 f"“{e.text[:70]}” gives a pack layout. Is {n_strips} × {per} right for {new_v}?" if n_strips
                                 else f"“{e.text[:70]}” gives a pack layout. What is the layout for {new_v}?",
                                 ["Yes" if n_strips else "Layout to follow from packaging engineering", "Type it (e.g. 9 × 10)"],
                                 evidence=e.location)
                old_seg = e.text[m.start():(m.end() + lay.end(3)) if lay and conf == "medium" else m.end()]
                new_seg = full[m.start():m.start() + len(old_seg) + (len(full) - len(e.text))]
                r = self.row(element=KIND_LABEL.get(e.kind, "Text"), current=e.text, new=full, location=e.location, reason=reason,
                             source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[e.id], rule_id="NETQ-ALSO",
                             apply_mode="replace_in_paragraph", apply_params={"old": old_seg, "new": new_seg}, confidence=conf)
                if q:
                    q.affects.append(r.id)
        self.gtin_knockon(c, "Any change to declared net content needs a new GTIN")
        if self.cat == "pharma":
            self.ndc_knockon(c, "package size")
        if old_v:
            self.carton_knockon(c, new_v / old_v)
        if self.sheet:
            for f in self.sheet.fields:
                if re.search(r"net.?(quantity|weight|contents)|package size|pack size|count|volume", f.label, re.I) and parse(f.value) \
                        and abs(parse(f.value) - new_v) > 0.5:
                    val = re.sub(rf"{d._round1(parse(f.value))}" if kind == "count" else r"\d+(?:[.,]\d+)?(?=\s?m?l\b)",
                                 d._round1(new_v), f.value, count=1, flags=re.I)
                    self.row(element=f"Content sheet: {f.label}", current=f.value, new=val, location=f"Content sheet, cell {f.cell}",
                             reason="The approved net quantity must match the new pack.", source_kind="email", source_ref=c.quote,
                             origin="knock_on", rule_id="SHEET-SYNC", change_id=c.id, apply_mode="sheet_only",
                             apply_params={"ref": f"{f.sheet}!{f.cell}", "value": val})

    def ing_rule(self) -> str:
        return {"cosmetics": "Cosmetic ingredients are listed in descending order of predominance; those at 1% or less may "
                             "follow in any order (21 CFR 701.3(a), (f))",
                "pharma": "Inactive ingredients on OTC Drug Facts are listed in alphabetical order (21 CFR 201.66(c)(8))",
                }.get(self.cat, "Ingredients are listed by weight, highest first (21 CFR 101.4(a))")

    def ingredient_replace(self, c: RequestedChange):
        ing = next(iter(self.art.of_kind("ingredients")), None)
        if not ing:
            self.ask(f"ing_missing:{c.id}", "conflict", "No ingredient list was found on the artwork.", ["Point me to it"])
            return
        header, items = d.split_ingredients(ing.text)
        pct_only = re.fullmatch(r"\s*\d+(?:\.\d+)?\s*%\s*", c.old_text or "") and re.fullmatch(r"\s*\d+(?:\.\d+)?\s*%\s*", c.new_text or "")
        if pct_only:  # "Oat flakes go from 79% to 72%": the ingredient is named in the quote, not in old_text
            return self.ingredient_percent(c, ing, items)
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
                     reason=f"Recipe change. {self.ing_rule()}; place {new_name} accordingly.",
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

    def ingredient_percent(self, c: RequestedChange, ing: Element, items: list[str]):
        """A declared percentage changes (QUID); the item is the one the quote names and that carries the old figure."""
        old_p = re.sub(r"\s", "", c.old_text)
        name_part = re.sub(r"\d+(?:\.\d+)?\s*%|\b(go(es)?|from|to|of|the|recipe|now|is|are|change[sd]?)\b", " ", c.quote, flags=re.I)
        cands = [i for i, it in enumerate(items) if old_p in re.sub(r"\s", "", it)] or list(range(len(items)))
        idx, score, _ = d.match_item([items[i] for i in cands], name_part)
        if idx < 0:
            self.ask(f"ing_notfound:{c.id}", "conflict", f"Which ingredient goes from {c.old_text} to {c.new_text}?",
                     [it for it in items if "%" in it][:6] or items[:6], evidence=f"Ingredient list at {ing.location}")
            return
        item = items[cands[idx]]
        m = re.search(re.escape(c.old_text.strip()).replace("\\ ", r"\s*"), item) or re.search(r"\d+(?:\.\d+)?\s*%", item)
        new_item = item[:m.start()] + c.new_text.strip() + item[m.end():]
        self.row(element="Ingredient list", current=item, new=new_item, location=f"{ing.location} (item {cands[idx] + 1} of {len(items)})",
                 reason=f"Declared percentage change. {self.ing_rule()}; check the order still holds.",
                 source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[ing.id], apply_mode="replace_in_paragraph",
                 apply_params={"old": item, "new": new_item}, confidence="high" if score > 0.4 else "medium")
        if self.sheet:
            f = self.sheet.get("Ingredient List")
            if f and item.split("(")[0].strip().lower() in f.value.lower():
                base = re.escape(item.split("(")[0].strip())
                val = re.sub(base + r"\s*\(\s*\d+(?:\.\d+)?\s*%\s*\)", item.split("(")[0].strip() + f" ({c.new_text.strip()})", f.value,
                             count=1, flags=re.I)
                if val != f.value:
                    self.row(element="Content sheet: Ingredient List", current=f.value, new=val, location=f"Content sheet, cell {f.cell}",
                             reason="Keep the product record in sync.", source_kind="email", source_ref=c.quote, origin="knock_on",
                             rule_id="SHEET-SYNC", change_id=c.id, apply_mode="sheet_only", apply_params={"ref": f"{f.sheet}!{f.cell}", "value": val})
        self._recipe_knockons(c, item, new_item)

    def ingredient_add(self, c: RequestedChange):
        ing = next(iter(self.art.of_kind("ingredients")), None)
        if not ing:
            return
        header, items = d.split_ingredients(ing.text)
        new_item = d.title_ingredient(c.new_text)
        pos = self.ans(f"pos:{c.id}")
        r = self.row(element="Ingredient list", current="(not present)", new=new_item, location=ing.location,
                     reason=f"New ingredient. {self.ing_rule()}.", source_kind="email",
                     source_ref=c.quote, change_id=c.id, element_ids=[ing.id], apply_mode="replace_in_paragraph",
                     apply_params={"insert_after": pos, "new": new_item}, confidence="medium")
        self.ask(f"pos:{c.id}", "missing", f"Where does {new_item} go in the ingredient list"
                 f"{' (by weight)' if self.cat == 'food' else ''}?",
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
        # nutrition values (food only: other categories carry no Nutrition Facts)
        if (self.cat == "food" or self.art.of_kind("nfp")) and self.once("NFP-TBC"):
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
        added = {k: v for k, v in d.allergens_in(new_item).items() if k not in d.allergens_in(old_item)} \
            if self.cat == "food" else {}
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
        if self.cat == "cosmetics" and re.search(r"\balcohol|ethanol", new_item, re.I) and \
                not any("flammable" in e.text.lower() for e in self.art.elements) and self.once("FLAMMABLE"):
            self.row(element="Warning statement", current="(none)", new="Add “Flammable. Keep away from heat and flame.”",
                     location="Back panel, near the ingredients", reason="Alcohol-based cosmetics carry a flammability warning "
                     "(21 CFR 740.1).", source_kind="rule", source_ref="21 CFR 740.1", origin="knock_on", rule_id="COS-FLAM",
                     change_id=c.id, apply_mode="note_only", blocking=True)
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
        hinted = self.art.by_id(c.target_id) if c.target_id else None
        if hinted and not hinted.hidden and (not el or score < 0.6 or el.id != hinted.id and score < 0.9):
            el, score = hinted, max(score, 0.7)  # grounding picked it among search candidates; text checked by code
        if c.type == "copy_add" or not c.old_text:
            said = f"{c.quote} {c.details}".lower()
            named = next((p.name for p in self.art.panels if p.row == "main" and
                          re.search(r"\b" + re.escape(p.name.split(" (")[0].lower().replace(" panel", "")) + r"\b(\s+panel)?", said)
                          and p.name.split(" (")[0].lower().replace(" panel", "") not in ("glue flap",)), None)
            if not named and re.search(r"\bfront\b", said):
                named = next((p.name for p in self.art.panels if "principal" in p.name.lower()), None)
            r = self.row(element="New copy", current="(not present)", new=c.new_text,
                         location=self.ans(f"where:{c.id}") or (f"{named} (as the email says; exact position to confirm)" if named
                                                                 else "To be confirmed"),
                         reason="New copy requested." + (" The adverse-event contact is required on cosmetics (MoCRA, FD&C Act 604)."
                                                         if self.cat == "cosmetics" and re.search(r"\d{3}[\s.-]\d{4}|www|\.com|@", c.new_text)
                                                         else ""),
                         source_kind="email", source_ref=c.quote, change_id=c.id, apply_mode="note_only", confidence="medium")
            if not named:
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
        if (not el or score < 0.6) and c.new_text:
            # the sender names the field but not its old value ("the size line should read US 10 UK 9 ...")
            fm = re.search(r"\b(size|style|colou?r(?:way)?|sku|model)\b", f"{c.quote} {c.old_text}", re.I)
            lab = fm.group(1).lower().replace("color", "colour").replace("colourway", "colour") if fm else ""
            target = next((e for e in self.art.of_kind("spec_field")
                           if lab and re.match(lab.replace("colour", "colou?r(?:way)?"), e.text, re.I)), None)
            if target:
                mm = re.match(r"^([^:]+:\s*)(.*)$", target.text)
                new_val = re.sub(r"^[^:]+:\s*", "", c.new_text) if re.match(rf"^{lab}", c.new_text, re.I) else c.new_text
                r = self.row(element=KIND_LABEL["spec_field"], current=target.text, new=mm.group(1) + new_val,
                             location=target.location, reason=f"The email names the {lab} field; the printed value is replaced. "
                             "Please confirm.", source_kind="email", source_ref=c.quote, change_id=c.id, element_ids=[target.id],
                             apply_mode="replace_in_paragraph", apply_params={"old": mm.group(2), "new": new_val}, confidence="medium")
                more = self.also_elsewhere(c, target, mm.group(2), new_val, lab)
                self.ask(f"copy_target:{c.id}", "confirm", f"Replace “{mm.group(2)}” with “{new_val}”?",
                         ["Yes", "No, I'll edit the row"], evidence=f"{target.location}: “{target.text}”",
                         affects=[r.id] + [x.id for x in more])
                self.gtin_knockon(c, "Each colour, size and style variant has its own GTIN")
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
        part = None if exact else re.search(phrase_re(c.old_text), el.text, re.I)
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
        is_strength = bool(STRENGTH.fullmatch(c.old_text.strip()) and STRENGTH.fullmatch(c.new_text.strip()))
        is_spec = el.kind == "spec_field" or bool(re.search(r"\b(style|colou?r(way)?|sku|model|size)\b",
                                                             el.text[:part.start()] if part else "", re.I))
        if self.cat != "food" or is_strength or is_spec:  # product data printed on several panels must agree
            more = self.also_elsewhere(c, el, c.old_text, c.new_text, "strength" if is_strength else "")
            is_spec = is_spec or any(self.art.by_id(x.element_ids[0]).kind == "spec_field" for x in more)
            if self.sheet:
                done = {x.apply_params.get("ref") for x in self.rows}
                for f in self.sheet.fields:
                    m = re.search(phrase_re(c.old_text), f.value, re.I)
                    if m and f"{f.sheet}!{f.cell}" not in done and d.similarity(f.value, el.text) <= 0.85:
                        val = f.value[:m.start()] + c.new_text + f.value[m.end():]
                        self.row(element=f"Content sheet: {f.label}", current=f.value, new=val,
                                 location=f"Content sheet, cell {f.cell}", reason="Keep the product record in sync.",
                                 source_kind="email", source_ref=c.quote, origin="knock_on", rule_id="SHEET-SYNC",
                                 change_id=c.id, apply_mode="sheet_only", apply_params={"ref": f"{f.sheet}!{f.cell}", "value": val})
        for x in self.rows:  # name rows by what they are, not by how the text was styled
            if x.change_id == c.id and x.element in ("Brand copy", "Marketing tagline", "Text") and x.apply_mode != "sheet_only":
                x.element = "Strength" if is_strength else ("Product copy" if self.cat != "food" and x.rule_id == "COPY-ALL"
                                                            else x.element)
        if is_strength:
            self.ndc_knockon(c, "strength")
        elif is_spec:
            self.gtin_knockon(c, "Each colour, size and style variant has its own GTIN")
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
        if c.target_id and self.art.by_id(c.target_id) and score < 0.6:
            el, score = self.art.by_id(c.target_id), 0.7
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
        nets = self.art.of_kind("net_weight")
        for i, c in enumerate(changes):  # "change 30 tablets to 90 tablets" is a net-quantity change, however it was phrased
            k_old, k_new = d.quantity_kind(c.old_text), d.quantity_kind(c.new_text)
            if c.type in ("copy_replace", "other", "claim_change") and k_old and k_old == k_new and \
                    len(c.old_text) < 30 and any(d.quantity_kind(e.text) == k_old for e in nets):
                changes[i] = c.model_copy(update={"type": "net_quantity"})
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
