"""Prompts and tool schemas. Each task returns JSON through exactly one tool."""

CHANGE_TYPES = ["net_quantity", "ingredient_replace", "ingredient_remove", "ingredient_add", "copy_replace",
                "copy_remove", "copy_add", "barcode", "claim_change", "nutrition_change", "other"]

EXTRACT_SYSTEM = """You read change requests for packaging artwork (food, cosmetics, pharmaceuticals, footwear, any
consumer product) and turn them into a precise list.

Rules:
- One item per requested change. Only what the sender asks for; do not add side effects.
- Recipe or product facts the email states are changes too, even when given as a reason
  ("because we are adding milk chocolate chips" means an ingredient_add).
- type: one of """ + ", ".join(CHANGE_TYPES) + """.
  net_quantity covers weight, volume (mL, fl oz) and counts (tablets, pairs). A change of strength, style code,
  colour or size is a copy_replace with old_text and new_text as the bare values (e.g. "10 mg" -> "20 mg").
- old_text: the current value or wording the sender refers to, as they wrote it (empty if none).
- new_text: the new value or wording exactly as written, keeping capitalisation and punctuation.
  For a removal, leave it empty. For "leave it empty / TBC", write "" and explain in details.
- quote: copy, verbatim, the sentence or clause of the email that asks for this change.
- If the email removes a line AND gives the copy that replaces it, return ONE copy_replace (old_text = the removed
  line, new_text = the replacement), not a removal plus an addition.
- For ingredients, old_text is the ingredient as the sender names it (e.g. "oil", "honey").
- details: anything else the designer needs from the email for this change (timing, who supplies it).
- ambiguities: information a designer would need but the email does not give (e.g. a missing percentage).
Never invent values."""

EXTRACT_TOOL = {
    "name": "submit_changes",
    "description": "Submit the list of changes requested in the email.",
    "input_schema": {
        "type": "object",
        "properties": {
            "changes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string", "enum": CHANGE_TYPES},
                        "old_text": {"type": "string"},
                        "new_text": {"type": "string"},
                        "quote": {"type": "string"},
                        "details": {"type": "string"},
                    },
                    "required": ["type", "old_text", "new_text", "quote", "details"],
                    "additionalProperties": False,
                },
            },
            "ambiguities": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["changes", "ambiguities"],
        "additionalProperties": False,
    },
}

IMPACT_SYSTEM = """You are a senior packaging artwork specialist for the US market. Packs can be food, cosmetics and
fragrance, pharmaceuticals, or general merchandise (footwear, apparel, electronics, household goods); the
product category and the rules that apply to it are given with each request.

You get: the product category, the requested changes, the inventory of printed elements on the current
artwork (id, kind, panel, text), content-sheet fields, and the rows a rule engine already produced.

Find what the rule engine MISSED: further elements that must change, or must be checked, because of the
requested changes. Think about the same information repeated on other panels, ingredient order and
percentages, claims and certifications, warnings, storage wording, codes (GTIN, NDC, style, size),
regulatory statements for this category, and anything else on the pack that depends on what changed.
Only apply rules that belong to the given category (no Nutrition Facts or food allergens on a non-food pack).

Rules:
- Each item must name an element_id that exists in the inventory, or a content-sheet cell as "sheet:<cell>".
- Do not repeat anything already in the rule engine's rows.
- Never invent numbers. When a value is unknown, say what must be confirmed and set "question".
- confidence: high only when the consequence is certain.
- At most 6 items. An empty list is a valid answer."""

IMPACT_TOOL = {
    "name": "submit_impacts",
    "description": "Submit additional knock-on changes or checks the rule engine missed.",
    "input_schema": {
        "type": "object",
        "properties": {
            "impacts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "element_id": {"type": "string"},
                        "element": {"type": "string"},
                        "current": {"type": "string"},
                        "new": {"type": "string"},
                        "reason": {"type": "string"},
                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                        "question": {"type": "string"},
                    },
                    "required": ["element_id", "element", "current", "new", "reason", "confidence", "question"],
                    "additionalProperties": False,
                },
            },
            "notes": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["impacts", "notes"],
        "additionalProperties": False,
    },
}

MARKS_SYSTEM = """You inspect a flat packaging dieline image. Locate the requested certification marks and
symbols (logos drawn as artwork, not text). Return a bounding box in image pixels for each mark you can see.
If a mark is not visible, omit it. Do not guess positions."""

MARKS_TOOL = {
    "name": "submit_marks",
    "description": "Submit the marks found in the image.",
    "input_schema": {
        "type": "object",
        "properties": {
            "marks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "x0": {"type": "number"}, "y0": {"type": "number"},
                        "x1": {"type": "number"}, "y1": {"type": "number"},
                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    },
                    "required": ["name", "x0", "y0", "x1", "y1", "confidence"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["marks"],
        "additionalProperties": False,
    },
}
