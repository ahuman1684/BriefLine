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


# ------------------------------------------------------------------ staged harness: one narrow job per call

ASK_KINDS = ["copy", "formula", "quantity", "code", "claim", "regulatory", "layout", "question", "other"]

PLAN_SYSTEM = """You split a packaging change request into its atomic asks. You do not interpret them yet.

Rules:
- One ask per distinct thing the sender wants changed, added, removed or checked on the pack.
- quote: copy, verbatim, the shortest clause of the request that carries the ask.
- kind: copy (wording), formula (ingredients, recipe, materials), quantity (net weight, volume, count, size),
  code (barcode, GTIN, NDC, style, SKU, model), claim (claims, certifications, logos), regulatory (warnings,
  mandatory statements), layout (position, colour, font, image), question (the sender asks something),
  other.
- has_new_value: true only when the request states the new value or wording.
- Greetings, sign-offs, timing and people are not asks; put useful context (deadlines, who supplies what)
  in context_notes. A sentence that only says someone will supply or confirm something later
  ("Regulatory will confirm the NDC", "the new barcode follows next week") is context, not an ask,
  unless it also says what to do on the pack now (e.g. "leave the barcode area empty").
Never invent asks."""

PLAN_TOOL = {
    "name": "submit_plan",
    "description": "Submit the atomic asks found in the request.",
    "input_schema": {
        "type": "object",
        "properties": {
            "asks": {"type": "array", "items": {"type": "object", "properties": {
                "quote": {"type": "string"}, "summary": {"type": "string"},
                "kind": {"type": "string", "enum": ASK_KINDS}, "has_new_value": {"type": "boolean"}},
                "required": ["quote", "summary", "kind", "has_new_value"], "additionalProperties": False}},
            "context_notes": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["asks", "context_notes"],
        "additionalProperties": False,
    },
}

GROUND_SYSTEM = """You link each requested change to the printed element it refers to on a packaging artwork.

For every change you get a short list of candidate elements (id, panel, kind, text), found by search.
Pick the one element the change refers to, or "none" when no candidate fits. Then copy, character for
character, the exact part of that element's text that the change replaces (old_exact). If the whole element
is replaced, copy the whole text. Never write text that is not in the element."""

GROUND_TOOL = {
    "name": "submit_links",
    "description": "Submit the element each change refers to.",
    "input_schema": {
        "type": "object",
        "properties": {"links": {"type": "array", "items": {"type": "object", "properties": {
            "change_id": {"type": "string"}, "element_id": {"type": "string"}, "old_exact": {"type": "string"},
            "why": {"type": "string"}}, "required": ["change_id", "element_id", "old_exact", "why"],
            "additionalProperties": False}}},
        "required": ["links"],
        "additionalProperties": False,
    },
}

CONSISTENCY_SYSTEM = """You are a packaging proof-reader. A product team changed some information on a pack.
Your only job: find OTHER places on the same pack, or in its content sheet, that state the same fact in a
different form and would now disagree (a size in a spray line, a strength in a side-panel title, a colour
in a product name, a count in a layout sentence, a claim that repeats an ingredient, a sheet cell).

Rules:
- Each item names an element_id from the inventory, or a content-sheet cell as "sheet:<cell>".
- Skip anything the rule engine rows already cover.
- current: the element's text as printed. new: the corrected text, only if it follows with certainty from
  the requested changes; otherwise leave new empty and ask in "question".
- At most 5 items. An empty list is a good answer when the pack is already consistent."""

JUDGE_SYSTEM = """You review AI suggestions for a packaging revision brief before a designer sees them.

For each suggestion decide:
- keep: it names a real consequence of the requested changes, supported by the element text it cites.
- drop: it repeats another row, is generic advice, invents values, or does not follow from the changes.
Drop any suggestion that rewrites a mandatory warning or regulated statement to follow a marketing change
(for example changing "Not for children under 3 yrs." because the age grade changed): that wording is fixed
by regulation, not by the product team.
Give a one-line reason. Be strict: a designer's time is expensive, but never drop a real regulatory risk."""

JUDGE_TOOL = {
    "name": "submit_verdicts",
    "description": "Submit a verdict for each suggestion.",
    "input_schema": {
        "type": "object",
        "properties": {"verdicts": {"type": "array", "items": {"type": "object", "properties": {
            "index": {"type": "integer"}, "verdict": {"type": "string", "enum": ["keep", "drop"]},
            "reason": {"type": "string"}}, "required": ["index", "verdict", "reason"], "additionalProperties": False}}},
        "required": ["verdicts"],
        "additionalProperties": False,
    },
}
