"""Read text from a packaging photo with a vision model (structured output, boxes on a 0-1000 grid).

Used for image artwork when a vision-capable provider is configured: phone photos defeat classic OCR
(perspective, glare, curved packs), while vision models read them well. Boxes are approximate, so the
apply step still treats image edits as patches for the designer.
"""
from __future__ import annotations

import hashlib

from ..llm.client import LLMClient

VISION_OCR_SYSTEM = """You read the text printed on consumer packaging in an image.
Return every legible group of words as one line, in reading order, with its bounding box as
[ymin, xmin, ymax, xmax] scaled to 0-1000 of the image height and width.
Copy the text exactly as printed (case, digits, units, punctuation). Do not translate, correct or guess:
skip text you cannot read."""

VISION_OCR_TOOL = {
    "name": "submit_text",
    "description": "Submit the text lines read from the image.",
    "input_schema": {
        "type": "object",
        "properties": {
            "lines": {"type": "array", "items": {
                "type": "object",
                "properties": {"text": {"type": "string"},
                               "box": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4}},
                "required": ["text", "box"], "additionalProperties": False}},
        },
        "required": ["lines"],
        "additionalProperties": False,
    },
}

VISION_PROVIDERS = ("gemini", "deepseek", "anthropic")


def can_read_images(client: LLMClient | None) -> bool:
    return bool(client) and client.provider in VISION_PROVIDERS


def read_lines(png: bytes, width_pt: float, height_pt: float, client: LLMClient) -> list[dict]:
    """Return [{"text", "bbox": (x0, y0, x1, y1) in page points}]."""
    key = hashlib.sha1(png).hexdigest()[:10]
    res = client.run("vision_ocr", VISION_OCR_SYSTEM, "Read all text on this packaging.", VISION_OCR_TOOL,
                     mock_key=key, images=[png], fallback=lambda: {"lines": []})
    if not res.data.get("lines"):  # free tiers occasionally return an empty answer: ask once more
        res = client.run("vision_ocr", VISION_OCR_SYSTEM, "Read all visible text on this packaging image, line by line.",
                         VISION_OCR_TOOL, mock_key=key, images=[png], fallback=lambda: {"lines": []})
    out = []
    for ln in res.data.get("lines", []):
        t = (ln.get("text") or "").strip()
        b = ln.get("box") or []
        if not t or len(b) != 4:
            continue
        y0, x0, y1, x1 = [max(0.0, min(1000.0, float(v))) for v in b]
        if x1 <= x0 or y1 <= y0:
            continue
        out.append({"text": t, "bbox": (x0 / 1000 * width_pt, y0 / 1000 * height_pt, x1 / 1000 * width_pt, y1 / 1000 * height_pt)})
    return out
