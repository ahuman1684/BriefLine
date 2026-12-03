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
    "supplements": Category(
        "supplements", "Dietary supplements", "vitamins, protein powders, herbal capsules",
        "US dietary supplement labelling: statement of identity with the words 'dietary supplement' (21 CFR 101.3(g)), "
        "Supplement Facts panel (21 CFR 101.36), other ingredients (101.4), net quantity (101.105), name and place of "
        "business (101.5), domestic address or phone for serious adverse-event reports (21 U.S.C. 379aa-1), the FDA "
        "disclaimer for structure/function claims (21 CFR 101.93), botanical part of plant (101.4(h)), FALCPA allergens.",
        (Required("Statement of identity (“dietary supplement”)", r"\b(dietary|herbal|vitamin|mineral|protein)\s+supplement\b", "21 CFR 101.3(g)"),
         Required("Supplement Facts panel", r"supplement\s+facts", "21 CFR 101.36"),
         Required("Net quantity statement", NET_QTY + r"|\b\d+\s*(capsules?|tablets?|softgels?|gummies|servings)\b", "21 CFR 101.105"),
         Required("Manufacturer, packer or distributor", MAKER, "21 CFR 101.5"),
         Required("Adverse-event contact (US address or phone)",
                  r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b|\b[A-Z]{2}\s*\d{5}\b", "21 U.S.C. 379aa-1"))),
    "household": Category(
        "household", "Household chemicals", "cleaners, detergents, bleach, air fresheners, disinfectants",
        "US household chemical labelling under the FHSA (16 CFR 1500.121): signal word (DANGER, WARNING or CAUTION), "
        "statement of the hazard, precautionary statements, first-aid instructions, 'Keep out of reach of children', "
        "name and place of business; child-resistant packaging under the PPPA where required; disinfectant or "
        "antimicrobial claims make the product a pesticide under FIFRA (40 CFR 156.10: EPA Reg. No., EPA Est. No., "
        "ingredient statement, 'It is a violation of Federal law to use this product in a manner inconsistent with its "
        "labeling'); net contents under the FPLA (16 CFR 500).",
        (Required("Signal word (DANGER / WARNING / CAUTION)", r"\b(DANGER|WARNING|CAUTION)\b", "16 CFR 1500.121(c)"),
         Required("“Keep out of reach of children”", r"keep\s+out\s+of\s+(the\s+)?reach\s+of\s+children", "16 CFR 1500.121(c)(1)"),
         Required("First-aid instructions", r"first\s+aid|if\s+(swallowed|in\s+eyes|on\s+skin)", "16 CFR 1500.3(b)(14)"),
         Required("Net contents statement", NET_QTY, "16 CFR 500.7"),
         Required("Manufacturer, packer or distributor", MAKER, "16 CFR 1500.121"))),
    "general": Category(
        "general", "General merchandise", "footwear, apparel, electronics, toys, household goods",
        "US consumer-goods labelling: country of origin marking on imported goods (19 U.S.C. 1304, 19 CFR 134), "
        "name of manufacturer, importer or distributor, FTC rules for textiles where they apply (16 CFR 303), "
        "GS1 GTIN rules (each colour and size variant has its own GTIN), consistency of style, colour and size data "
        "between all panels and labels. Mandatory warning texts are fixed by regulation and do not follow marketing "
        "changes: the small-parts warning reads 'Not for children under 3 yrs.' whatever the age grade (16 CFR 1500.19).",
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
    "supplements": [r"supplement facts", r"dietary supplement", r"\bvitamin\b", r"\bcapsules?\b", r"\bsoftgels?\b",
                    r"\bgumm(y|ies)\b", r"\bprobiotic", r"\bprotein powder", r"\bherbal\b", r"not been evaluated by the food",
                    r"\b% ?daily value\b", r"other ingredients"],
    "household": [r"\bdisinfect", r"\bbleach\b", r"\bdetergent\b", r"\bcleaner\b", r"\bkills 99", r"\bgerms\b",
                  r"first aid", r"precautionary statements?", r"hazards? to humans", r"\bepa reg", r"\bsurfaces?\b",
                  r"\blaundry\b", r"\bdishwash", r"\bsodium hypochlorite\b"],
    "general": [r"\bmade in\b", r"\bstyle\b", r"\bsize\b", r"\bcolou?r(way)?\b", r"\bus\s?\d{1,2}(\.5)?\b", r"\buk\s?\d",
                r"\beu[r]?\s?\d{2}", r"\bsku\b", r"\bmodel\b", r"\bfootwear|shoes?|sneakers?|trainers?|apparel|garment\b",
                r"\bbatter(y|ies)\b", r"\bwarranty\b", r"\bpairs?\b", r"\bitem\s?(no|#)"],
}
STRONG = {"food": r"nutrition facts", "cosmetics": r"eau de (parfum|toilette)|alcohol denat|\bparfum\b",
          "pharma": r"\bndc\b|\brx only\b|drug facts", "supplements": r"supplement facts|dietary supplement",
          "household": r"\bepa reg|precautionary statements|hazards to humans|\bdisinfect",
          "general": r"\bfootwear\b|\bus\s?\d{1,2}(\.5)?\s+uk\s?\d"}


@dataclass(frozen=True)
class Conditional:
    """A rule that applies to any pack when its trigger is printed (or in the content sheet)."""
    key: str
    name: str
    trigger: str
    require: str
    cite: str
    severity: str  # fail | review
    message: str


CONDITIONAL = (
    Conditional("button_cell", "Button or coin battery warning", r"\b(button|coin)\s*(cell|batter)|\bcr\s?20\d\d\b|\blr\s?4[134]\b",
                r"(swallow|ingest)\w*.{0,80}(serious|death|injur)|keep.{0,30}batter\w*.{0,30}away from children",
                "16 CFR 1263 (Reese's Law); ANSI/UL 4200A", "fail",
                "Button or coin batteries need the ingestion warning on the package"),
    Conditional("small_parts", "Choking hazard warning", r"\bages?\s*[3-9]\s*\+|\bfor ages\b|\btoy\b|\bplayset\b",
                r"choking\s+hazard", "16 CFR 1500.19", "review",
                "Toys for ages 3-6 with small parts, balls or balloons need the choking-hazard warning"),
    Conditional("tracking", "Children's product tracking label", r"\bages?\s*(0|1|2|3|4|5|6|7|8|9|10|11|12)\s*(\+|months|-)|\btoy\b|\bkids?'?\b|children'?s",
                r"\b(batch|lot)\b|date code|\bmfd\b|manufactured (in|on)|\b20\d\d\b", "CPSIA §103(a)", "review",
                "Children's products carry tracking information (maker, place, date, batch) on the package"),
    Conditional("fcc", "FCC identification", r"\bwi-?fi\b|\bbluetooth\b|\bwireless\b|\b2\.4\s?ghz\b|\bnfc\b",
                r"\bfcc\b", "47 CFR 2.925, 15.19", "review",
                "Radio devices carry an FCC ID or compliance statement (on the device; often repeated on the box)"),
    Conditional("prop65", "Proposition 65 warning format", r"prop(osition)?\s*65|p65warnings|known to the state of california",
                r"www\.p65warnings\.ca\.gov", "27 CCR 25602-25603", "fail",
                "A Prop 65 warning must point to www.P65Warnings.ca.gov"),
    Conditional("aerosol", "Pressurised container warning", r"\baerosol\b|\bpressuri[sz]ed\b|\bpropellant\b",
                r"contents under pressure|do not (puncture|incinerate)|flammable", "16 CFR 1500.130; 21 CFR 740.11", "fail",
                "Aerosols need the pressurised-container warning (do not puncture or incinerate)"),
    Conditional("pesticide", "EPA registration for germ-kill claims", r"kills?\s+(99(\.9)?\s*%|germs|bacteria|viruses)|\bdisinfect(s|ant|ing)\b|\bsanitiz",
                r"\bepa\s*reg(istration)?\.?\s*(no\.?|number)?\s*\d", "FIFRA; 40 CFR 156.10", "fail",
                "Germ-kill or disinfectant claims make the product a pesticide: the EPA Reg. No. must be printed"),
    Conditional("recyclable", "Recyclable claim qualification", r"\brecyclable\b|\b100\s*%\s*recycl",
                r"check locally|where facilities exist|not recyclable in all|how2recycle|widely recyclable|store drop-?off",
                "FTC Green Guides, 16 CFR 260.12", "review",
                "Unqualified “recyclable” claims are allowed only when facilities exist for most consumers"),
    Conditional("made_usa", "“Made in USA” claim", r"made in (the )?u\.?s\.?a\.?\b|made in america",
                r"$^", "16 CFR 323", "review",
                "An unqualified “Made in USA” claim needs all or virtually all of the product made in the US; confirm"),
    Conditional("textile", "Textile fibre content and identity", r"\b\d{1,3}\s*%\s*(cotton|polyester|nylon|wool|elastane|spandex|viscose|rayon|acrylic|linen|silk)\b",
                r"\bRN\s*\d{4,6}\b|\b(inc|llc|ltd|co)\b\.?|made in", "16 CFR 303.16", "review",
                "Textile labels give fibre content, country of origin and the maker or RN number"),
    Conditional("structure_function", "FDA disclaimer for structure/function claims",
                r"\bsupports?\s+(healthy|immune|joint|heart|brain|digestive|energy)|\bpromotes?\s+(healthy|restful)|\bboosts?\s+(immun|energy)",
                r"not been evaluated by the food and drug administration", "21 CFR 101.93(b)-(c)", "fail",
                "Structure/function claims on supplements need the FDA disclaimer"),
)


def conditional_findings(text: str, category: str) -> list[tuple[Conditional, bool, str]]:
    """(rule, satisfied, trigger evidence) for every conditional rule the pack triggers."""
    out = []
    for c in CONDITIONAL:
        if c.key == "structure_function" and category not in ("supplements", "food"):
            continue
        m = re.search(c.trigger, text, re.I)
        if not m:
            continue
        ok = bool(re.search(c.require, text, re.I | re.S)) if c.require != "$^" else False
        out.append((c, ok, m.group(0)))
    return out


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
