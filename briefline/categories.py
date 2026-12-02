"""Product categories: which rulebook applies to a pack.

A cereal carton, a perfume box, a shoe box and a prescription-drug carton share the same artwork
mechanics (panels, copy, barcodes, net quantity) but answer to different rules. The category picks
the required statements and the category-specific checks; everything else in the engine is shared.

Detection is a transparent keyword score over the printed copy and the content sheet, and it can
always be overridden by the user.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Artwork, ContentSheet


@dataclass(frozen=True)
class Required:
    name: str
    pattern: str
    cite: str
    severity: str = "fail"  # "fail" when the law always requires it, "review" when it depends on the product


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    examples: str
    regulations: str  # given to the AI reviewer as context
    required: tuple[Required, ...]


NET_QTY = r"\bnet\s*(wt|weight|quantity|contents|vol)\b|\b\d+(?:\.\d+)?\s?(?:g|kg|oz|lb|ml|mL|fl\.?\s?oz|l)\b"
MAKER = (r"manufactured|distributed|packed\s+(for|by)|produced\s+(for|by)|made\s+(for|by)|marketed\s+by|imported\s+by|"
         r"\bmfd\.?\s+(for|by)|dist\.?\s+by")

CATEGORIES: dict[str, Category] = {
    "food": Category(
        "food", "Food & beverage", "cereal, snacks, drinks, confectionery",
        "US FDA food labelling: 21 CFR 101 (101.4 ingredients by weight, 101.9 Nutrition Facts, 101.105 net quantity on "
        "the principal display panel in metric and US units, 101.60 nutrient content claims), FALCPA/FASTER Act allergens, "
        "USDA organic 7 CFR 205, GS1 GTIN rules.",
        (Required("Net quantity statement", NET_QTY, "21 CFR 101.105"),
         Required("Ingredient statement", r"\bingredients?\b", "21 CFR 101.4"),
         Required("Nutrition Facts panel", r"nutrition\s+facts|supplement\s+facts", "21 CFR 101.9"),
         Required("Manufacturer, packer or distributor", MAKER, "21 CFR 101.5"))),
    "cosmetics": Category(
        "cosmetics", "Cosmetics & fragrance", "perfume, skincare, shampoo, make-up",
        "US cosmetics labelling: 21 CFR 701 (701.3 ingredients in descending order of predominance using INCI names, "
        "701.11 statement of identity, 701.12 name and place of business, 701.13 net contents in metric and US units, "
        "fluid ounces for liquids), 21 CFR 740 warning statements (740.11 aerosols, flammable), MoCRA 2022 (FD&C Act "
        "604: a US address, phone number or electronic contact for adverse-event reports), GS1 GTIN rules.",
        (Required("Net contents statement", NET_QTY, "21 CFR 701.13"),
         Required("Ingredient declaration", r"\bingredients?\b|\bingrédients\b", "21 CFR 701.3"),
         Required("Manufacturer, packer or distributor", MAKER, "21 CFR 701.12"),
         Required("Adverse-event contact (phone, web or e-mail)",
                  r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b|\b1-8\d\d-|www\.|https?://|\b[\w.]+@[\w.]+\.\w+|\.com\b",
                  "MoCRA, FD&C Act 604(a)"))),
    "pharma": Category(
        "pharma", "Pharmaceutical", "Rx and OTC medicines, tablets, injectables",
        "US drug labelling: 21 CFR 201 (201.1 manufacturer, 201.2 and 207.35 NDC format, 201.10 established name, "
        "201.17 and 211.137 lot number and expiration date, 201.100(b) prescription drugs: 'Rx only', strength, quantity, "
        "route, 201.66 Drug Facts for OTC with inactive ingredients in alphabetical order), USP storage statements, "
        "DSCSA product identifier (2D Data Matrix with GTIN, serial, lot, expiry), GS1 GTIN rules. Any change of "
        "strength or package size needs a new NDC product or package code.",
        (Required("National Drug Code (NDC)", r"\bNDC\b", "21 CFR 201.2, 207.35"),
         Required("Quantity of contents", r"\b\d+\s*(tablets?|capsules?|caplets?|softgels?|vials?|ampoules?|sachets?|"
                  r"patches|mL|ml|g)\b|\bnet\s*(wt|contents)\b", "21 CFR 201.51, 201.100(b)(2)"),
         Required("Manufacturer, packer or distributor", MAKER, "21 CFR 201.1"),
         Required("Lot number and expiration date", r"\b(lot|batch)\b.*|\bexp(iry|iration)?\b", "21 CFR 201.17, 211.137"),
         Required("Storage conditions", r"\bstore\b|\bstorage\b", "USP <659>", "review"))),
    "general": Category(
        "general", "General merchandise", "footwear, apparel, electronics, toys, household goods",
        "US consumer-goods labelling: country of origin marking on imported goods (19 U.S.C. 1304, 19 CFR 134), "
        "name of manufacturer, importer or distributor, FTC rules for textiles where they apply (16 CFR 303), "
        "GS1 GTIN rules (each colour and size variant has its own GTIN), consistency of style, colour and size data "
        "between all panels and labels.",
        (Required("Country of origin", r"\b(made|manufactured|assembled|printed|produced)\s+in\b|\bproduct\s+of\b",
                  "19 U.S.C. 1304, 19 CFR 134.11", "review"),
         Required("Manufacturer, importer or distributor", MAKER + r"|\b(inc|llc|ltd|gmbh|co)\b\.?", "FTC; 16 CFR 303.16",
                  "review"))),
}

# keyword evidence, scored over printed copy + content sheet
SIGNALS = {
    "food": [r"nutrition facts", r"calories", r"serving size", r"best (before|by)", r"allergen", r"contains:\s*(milk|wheat|soy|egg|peanut)",
             r"\bsugars?\b", r"\bprotein\b", r"gluten", r"\bvegan\b", r"\bnet wt\b", r"\bgranola|cereal|snack|biscuit|chocolate\b"],
    "cosmetics": [r"eau de (parfum|toilette|cologne)", r"\bparfum\b", r"\bfragrance\b", r"alcohol denat", r"\baqua\b",
                  r"\blinalool|limonene|citral|coumarin|geraniol\b", r"\bcosmetic", r"\bshampoo|conditioner|lotion|serum|"
                  r"moisturi[sz]er|cream|mascara|lipstick\b", r"for external use", r"\bspf\b", r"\bdermatolog", r"\bspray\b",
                  r"\bfl\.?\s?oz\b"],
    "pharma": [r"\bndc\b", r"\brx only\b", r"\btablets?\b", r"\bcapsules?\b", r"\bdosage\b", r"prescribing information",
               r"each (tablet|capsule|ml) contains", r"active ingredient", r"drug facts", r"\bmg\b", r"\bexp\b", r"\blot\b",
               r"out of (the )?reach of children", r"\bpharma", r"\busp\b"],
    "general": [r"\bmade in\b", r"\bstyle\b", r"\bsize\b", r"\bcolou?r(way)?\b", r"\bus\s?\d{1,2}(\.5)?\b", r"\buk\s?\d",
                r"\beu[r]?\s?\d{2}", r"\bsku\b", r"\bmodel\b", r"\bfootwear|shoes?|sneakers?|trainers?|apparel|garment\b",
                r"\bbatter(y|ies)\b", r"\bwarranty\b", r"\bpairs?\b", r"\bitem\s?(no|#)"],
}
STRONG = {"food": r"nutrition facts", "cosmetics": r"eau de (parfum|toilette)|alcohol denat|\bparfum\b",
          "pharma": r"\bndc\b|\brx only\b|drug facts", "general": r"\bfootwear\b|\bus\s?\d{1,2}(\.5)?\s+uk\s?\d"}


def detect(art: Artwork, sheet: ContentSheet | None = None) -> tuple[str, list[str]]:
    """Return (category key, evidence). Ties and weak evidence fall back to general merchandise."""
    text = " ".join(e.text for e in art.elements if not e.hidden)
    if sheet:
        text += " " + " ".join(f"{f.label}: {f.value}" for f in sheet.fields)
        for f in sheet.fields:  # an explicit category in the product record wins
            if re.search(r"^(product\s+)?(category|type|class)$", f.label.strip(), re.I):
                for k, c in CATEGORIES.items():
                    if k in f.value.lower() or c.label.lower().split(" ")[0] in f.value.lower():
                        return k, [f"Content sheet {f.cell}: {f.label} = “{f.value}”"]
    low = text.lower()
    scores, hits = {}, {}
    for k, pats in SIGNALS.items():
        found = [p for p in pats if re.search(p, low)]
        strong = bool(re.search(STRONG[k], low))
        scores[k] = len(found) + (4 if strong else 0)
        hits[k] = [re.search(p, low).group(0) for p in found][:5]
    best = max(scores, key=scores.get)
    if scores[best] < 3:
        return "general", ["Few category cues on the pack; general merchandise rules apply"]
    return best, [f"“{h}”" for h in hits[best]]


def get(key: str | None) -> Category:
    return CATEGORIES.get(key or "", CATEGORIES["general"])


def category_of(art: Artwork, sheet: ContentSheet | None = None) -> str:
    return art.category or detect(art, sheet)[0]
