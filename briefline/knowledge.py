"""A small regulatory knowledge base (summaries in our own words), retrieved by rule id or citation.

The LLM never answers regulatory questions from memory alone: the relevant entries are put in its
context, and every answer must cite one of them.
"""
from __future__ import annotations

KB = {
    "21 CFR 101.105": ("Net quantity of contents",
                       "Declare net weight on the principal display panel, in the bottom 30%, parallel to the base, in metric "
                       "and US customary units. Packages of at least 1 lb and under 4 lb also state pounds with remaining "
                       "ounces, e.g. NET WT 24 OZ (1 LB 8 OZ). Minimum figure height depends on the display panel area: "
                       "1/16 in up to 5 sq in, 1/8 in up to 25, 3/16 in up to 100, 1/4 in up to 400, 1/2 in above."),
    "21 CFR 101.9(b)(8)": ("Servings per container",
                           "Round servings per container to the nearest whole number above 5, to the nearest 0.5 between 2 "
                           "and 5, and say 'about' when the figure is not exact."),
    "21 CFR 101.9(b)(7)": ("Serving size",
                           "State the serving size in a common household measure followed by the metric quantity in "
                           "parentheses, e.g. 2/3 cup (55g)."),
    "21 CFR 101.9": ("Nutrition Facts panel",
                     "Nutrient amounts are per serving and come from analysis or validated calculation for the actual "
                     "recipe. %DV = amount / Daily Value, rounded per the rounding rules."),
    "21 CFR 101.4(a)": ("Ingredient statement",
                        "List every ingredient by common name in descending order of predominance by weight."),
    "21 CFR 101.60(c)(2)": ("'No added sugar' claims",
                            "'No added sugar' is allowed only if no sugars or sugar-containing ingredients (syrups, "
                            "honey, juice concentrates) are added during processing."),
    "FALCPA 21 U.S.C. 343(w)": ("Major food allergens",
                                "Declare the nine major allergens (milk, egg, fish, crustacean shellfish, tree nuts, "
                                "peanuts, wheat, soy, sesame) in the ingredient list or a 'Contains' statement. "
                                "Precautionary 'may contain' wording does not replace the declaration."),
    "21 CFR 101.2(c)": ("Minimum type size",
                        "Required information on the principal display panel or information panel must be at least "
                        "1/16 inch high, measured on the lowercase letter o."),
    "21 CFR 101.5": ("Manufacturer statement",
                     "Give the name and place of business (street address unless listed, city, state, ZIP) of the "
                     "manufacturer, packer or distributor, with a qualifying phrase when not the manufacturer."),
    "7 CFR 205.303": ("USDA Organic labelling",
                      "Products sold as organic need at least 95% organic ingredients and must name the certifying "
                      "agent below the handler's name ('Certified organic by ...')."),
    "GS1 GTIN Management Standard": ("GTIN changes",
                                     "Any change to the declared net content requires a new GTIN. The old barcode must not "
                                     "be reused on the new pack size."),
    "Claim consistency": ("Claims must be true for the recipe",
                          "A vegan claim cannot appear on a product containing animal-derived ingredients such as honey "
                          "or milk; certification marks must reflect the current recipe."),
}


def lookup(refs: list[str]) -> list[dict]:
    out, seen = [], set()
    for ref in refs:
        for key, (title, text) in KB.items():
            if key in seen:
                continue
            if key.lower() in (ref or "").lower() or (ref or "").lower() in key.lower() and len(ref or "") > 6:
                out.append({"cite": key, "title": title, "text": text})
                seen.add(key)
    return out
