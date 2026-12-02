"""Read a product content sheet (xlsx) into label/value fields with cell references."""
from __future__ import annotations

import openpyxl

from ..models import ContentSheet, SheetField


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def read_sheet(path: str) -> ContentSheet:
    wb = openpyxl.load_workbook(path, data_only=True)
    fields: list[SheetField] = []
    for ws in wb.worksheets:
        in_nutrition = False
        for row in ws.iter_rows():
            cells = {c.column_letter: c for c in row if c.value is not None}
            a = _s(cells["A"].value) if "A" in cells else ""
            if a.lower().startswith("nutrient composition"):
                in_nutrition = True
                continue
            if in_nutrition and a and "B" in cells:
                pct = _s(cells["C"].value) if "C" in cells else ""
                fields.append(SheetField(sheet=ws.title, cell=cells["B"].coordinate, label=f"Nutrition: {a}",
                                         value=_s(cells["B"].value), note=f"%DV {pct}" if pct else ""))
                continue
            # label/value/note triplets in A-B-C and D-E-F
            for lab, val, note in (("A", "B", "C"), ("D", "E", "F")):
                if lab in cells and val in cells:
                    fields.append(SheetField(
                        sheet=ws.title, cell=cells[val].coordinate, label=_s(cells[lab].value),
                        value=_s(cells[val].value), note=_s(cells[note].value) if note in cells else ""))
    return ContentSheet(path=path, fields=fields)


def write_sheet_updates(src: str, dst: str, updates: dict[str, str]) -> list[str]:
    """Write new values into a copy of the content sheet. `updates` maps 'Sheet!B3' -> value."""
    wb = openpyxl.load_workbook(src)
    done = []
    for ref, value in updates.items():
        sheet, cell = ref.split("!", 1)
        ws = wb[sheet]
        ws[cell].value = value
        done.append(ref)
    wb.save(dst)
    return done
