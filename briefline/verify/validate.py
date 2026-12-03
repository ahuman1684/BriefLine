"""Verify the draft v2 against the approved brief, then run the launch-readiness gate (Problem 2).

1. Re-read v2 with the same extractor and confirm each approved row landed (new text present,
   old text gone, inside its panel's safe area, no collisions).
2. Pixel-diff v1 vs v2: every changed region must lie inside an approved change. Anything else is an
   unexpected edit.
3. CV checks (barcode decode, type size, contrast) and the regulatory/consistency checks on v2.
4. Verdict: Ready / Ready with warnings / Blocked, each reason with evidence.
"""
from __future__ import annotations

import copy
import re

import pymupdf
from pydantic import BaseModel, Field

from .. import domain as d
from ..apply.engine import ApplyResult
from ..checks.calc import run_checks
from ..ingest.artwork import read_artwork
from ..models import Artwork, BriefRow, ContentSheet, Finding
from . import cv

REQUIRED_O_HEIGHT_IN = 1 / 16  # 21 CFR 101.2(c)
O_HEIGHT_KINDS = ("ingredients", "allergen", "producer")
SAFE_PT = 8.5  # 3 mm from creases and cuts
NETQ_MIN_IN = [(5, 1 / 16), (25, 1 / 8), (100, 3 / 16), (400, 1 / 4), (1e9, 1 / 2)]  # 21 CFR 101.105(i)


class RowCheck(BaseModel):
    row_id: str
    status: str  # verified | needs_designer | failed | marked | sheet
    checks: list[str] = Field(default_factory=list)


class DiffRegion(BaseModel):
    bbox: tuple
    row_id: str = ""
    expected: bool = True


class Verdict(BaseModel):
    status: str  # ready | warnings | blocked
    headline: str
    blockers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    passed: int = 0
    failed: int = 0
    review: int = 0


class Report(BaseModel):
    rows: list[RowCheck]
    diff: list[DiffRegion]
    cv: list[Finding]
    before: list[Finding]
    after: list[Finding]
    resolved: list[str]
    new_issues: list[str]
    verdict: Verdict
    barcode: dict = Field(default_factory=dict)


def cv_checks(pdf: str, art: Artwork, changed_ids: set[str] | None = None) -> tuple[list[Finding], dict]:
    page = pymupdf.open(pdf)[0]
    out: list[Finding] = []

    def f(check, status, message, **kw):
        out.append(Finding(id=f"V{len(out) + 1}", check=check, status=status, message=message, **kw))

    from ..categories import category_of
    cat = category_of(art)
    bc = next(iter(art.of_kind("barcode")), None)
    barcode = {}
    if bc:
        barcode = cv.decode_upca(page, bc.bbox)
        if barcode.get("ok"):
            f("Barcode decodes", "pass" if barcode["check_ok"] else "fail",
              f"Decoded {barcode.get('symbology', 'UPC-A')} {barcode['pretty']} from the bar geometry; check digit "
              f"{'valid' if barcode['check_ok'] else 'INVALID'}",
              evidence=f"module {barcode['module_mm']} mm, magnification {barcode['magnification']:.0%}, width {barcode['width_mm']} mm",
              cite="GS1 General Specifications", element_ids=[bc.id])
            if barcode["magnification"] < 0.8:
                f("Barcode size", "fail", f"Magnification {barcode['magnification']:.0%} is below the 80% minimum",
                  cite="GS1 General Specifications 5.2.3.4", element_ids=[bc.id])
        else:
            f("Barcode decodes", "fail", f"Barcode could not be decoded ({barcode.get('reason')})", element_ids=[bc.id])
    for e in art.elements:
        if e.hidden or e.kind not in O_HEIGHT_KINDS:
            continue
        h = cv.lowercase_height_in(page, e.bbox)
        if h is None:
            continue
        ok = h >= REQUIRED_O_HEIGHT_IN - 0.002
        f("Minimum type size", "pass" if ok else ("fail" if cat in ("food", "cosmetics") else "review"),
          f"{e.kind.capitalize()}: lowercase “o” is {h * 25.4:.2f} mm, minimum is 1.59 mm (1/16 in)",
          evidence=f"Measured from rendered glyphs at 1200 dpi in {e.location}", expected="≥ 1.59 mm",
          found=f"{h * 25.4:.2f} mm", cite={"food": "21 CFR 101.2(c)", "cosmetics": "21 CFR 701.2(b)"}.get(cat, "Legibility; 1/16 in house minimum"),
          element_ids=[e.id])
    pdp = next((p for p in art.panels if "principal" in p.name.lower()), None)
    for e in art.of_kind("net_weight"):
        if pdp and e.panel == pdp.name:
            area = (pdp.bbox[2] - pdp.bbox[0]) * (pdp.bbox[3] - pdp.bbox[1]) / 72 / 72
            need = next(v for lim, v in NETQ_MIN_IN if area <= lim)
            h = cv.cap_height_in(page, e.bbox)
            if h:
                f("Net quantity type size", "pass" if h >= need else "fail",
                  f"Net quantity is {h * 25.4:.1f} mm tall; a {area:.0f} sq in front panel needs {need * 25.4:.1f} mm",
                  cite={"cosmetics": "21 CFR 701.13(i)", "pharma": "21 CFR 201.62(i)", "general": "16 CFR 500.21",
                        "household": "16 CFR 500.21"}.get(
                      cat, "21 CFR 101.105(i)"), element_ids=[e.id])
    for e in art.elements:
        if e.hidden or e.kind in ("logo", "barcode", "hidden_text"):
            continue
        if changed_ids is not None and e.id not in changed_ids:
            continue
        rgb = ((e.color >> 16) & 255, (e.color >> 8) & 255, e.color & 255)
        cr = cv.text_contrast(page, e.bbox, rgb)
        if cr is not None and cr < 3.0:
            f("Text contrast", "review", f"“{e.text[:40]}” contrast {cr:.1f}:1 against its background (aim for 4.5:1)",
              evidence=e.location, element_ids=[e.id])
    return out, barcode


def _core(b) -> pymupdf.Rect:
    r = pymupdf.Rect(b)
    dy = max(0.6, 0.2 * r.height)
    return pymupdf.Rect(r.x0 + 0.5, r.y0 + dy, r.x1 - 0.5, r.y1 - dy)


def _safe(art: Artwork, rect) -> bool:
    r = pymupdf.Rect(rect)
    for p in art.panels:
        pr = pymupdf.Rect(p.bbox)
        if pr.contains(pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)):
            return (pr + (SAFE_PT, SAFE_PT, -SAFE_PT, -SAFE_PT)).contains(r)
    return False


def sheet_after(sheet: ContentSheet | None, rows: list[BriefRow]) -> ContentSheet | None:
    if not sheet:
        return None
    s2 = copy.deepcopy(sheet)
    for r in rows:
        if r.status in ("accepted", "edited") and r.apply_mode == "sheet_only":
            ref = r.apply_params.get("ref", "")
            cell = ref.split("!")[-1]
            for f in s2.fields:
                if f.cell == cell:
                    f.value = r.apply_params.get("value", r.new)
    return s2


def approved_findings(pdf: str, art: Artwork, approved_xlsx: str | None) -> list[Finding]:
    """Artwork vs the approved content workbook (when the uploaded sheet is one), located on the artwork."""
    from ..checks.content_match import is_approved_workbook, validate_files
    if not approved_xlsx or not is_approved_workbook(approved_xlsx):
        return []
    res = validate_files(pdf, approved_xlsx)
    out = []
    label = {"MATCH_PRODUCT_NAME": "product name", "MATCH_NET_QUANTITY": "net quantity", "MATCH_BARCODE": "barcode",
             "MATCH_INGREDIENT_LIST": "ingredient list", "MATCH_ALLERGEN_DECLARATION": "allergen statement",
             "MATCH_NUTRITION_VALUE": "nutrition value", "MATCH_NUTRIENT_SET": "nutrient", "MATCH_SERVING_SIZE": "serving size",
             "MATCH_APPROVED_CLAIMS": "claims", "MATCH_STORAGE_INSTRUCTIONS": "storage instructions",
             "OCR_CONFIDENCE_REVIEW": "unreadable text"}
    for f in res["findings"]:
        def fmt(v):
            if isinstance(v, list):
                return ", ".join(map(str, v))
            if isinstance(v, dict):
                return f"{v.get('name')} {v.get('amount')} {v.get('unit')}"
            return "(missing)" if v in (None, "") else str(v)
        exp, obs = fmt(f["expected"]), fmt(f["observed"])
        if f["rule_id"] == "MATCH_APPROVED_CLAIMS":
            e_set = set(f["expected"] or []); o_set = set(f["observed"] or [])
            msg = "; ".join(x for x in [f"not approved: {', '.join(sorted(o_set - e_set))}" if o_set - e_set else "",
                                        f"missing: {', '.join(sorted(e_set - o_set))}" if e_set - o_set else ""] if x)
        elif f["rule_id"] == "MATCH_INGREDIENT_LIST":
            e_set = set(f["expected"] or []); o_set = set(f["observed"] or [])
            msg = "; ".join(x for x in [f"missing: {', '.join(sorted(e_set - o_set))}" if e_set - o_set else "",
                                        f"not approved: {', '.join(sorted(o_set - e_set))}" if o_set - e_set else ""] if x)
        elif f["rule_id"] == "OCR_CONFIDENCE_REVIEW":
            msg = f"“{obs}” cannot be read with confidence (approved: “{exp}”). A person must check the artwork"
        else:
            msg = f"artwork shows “{obs}”, approved content says “{exp}”"
        needle = obs if isinstance(f["observed"], str) and f["observed"] else exp
        el = next((e for e in art.elements if not e.hidden and needle and needle.lower()[:30] in e.text.lower()), None)
        if el is None:  # nothing printed to point at: anchor to the section where it belongs
            anchors = {"claims": ("claim",), "ingredients": ("ingredients",), "allergens": ("contains", "ingredients"),
                       "nutrition": ("nutrition facts",), "storage_instructions": ("storage",), "product": ("product:",)}
            for word in anchors.get(f["field_path"].split(".")[0], ()):
                el = next((e for e in art.elements if not e.hidden and word in e.text.lower()), None)
                if el:
                    break
        name = label.get(f["rule_id"], f["rule_id"])
        if f["field_path"].startswith("nutrition.") and f["field_path"] not in ("nutrition.serving_size",):
            name = f"{name} ({f['field_path'].split('.', 1)[1]})"
        out.append(Finding(id=f"A{len(out) + 1}", check=f"Approved content: {name}",
                           status="review" if f["predicted_status"] == "REVIEW" else "fail",
                           message=f"{name.capitalize()}: {msg}", expected=exp, found=obs,
                           evidence=f"Field {f['field_path']} · rule {f['rule_id']}", cite="Approved content sheet",
                           element_ids=[el.id] if el else []))
    if not out:
        out.append(Finding(id="A0", check="Approved content", status="pass",
                           message="Every approved field matches the artwork", cite="Approved content sheet"))
    return out


def _verdict(blockers, warnings, all_f) -> Verdict:
    status = "blocked" if blockers else ("warnings" if warnings else "ready")
    headline = {"blocked": "Not ready to print", "warnings": "Ready, with items a person must sign off",
                "ready": "Ready to print"}[status]
    return Verdict(status=status, headline=headline, blockers=blockers, warnings=warnings,
                   passed=sum(f.status == "pass" for f in all_f), failed=sum(f.status == "fail" for f in all_f),
                   review=sum(f.status == "review" for f in all_f))


def validate_only(pdf: str, art: Artwork, sheet: ContentSheet | None, approved_xlsx: str | None) -> Report:
    """Launch check of an artwork as it is (no revision): rules, CV checks and approved-content match."""
    found = run_checks(art, sheet if not (approved_xlsx and approved_xlsx.endswith(".xlsx") and _is_wb(approved_xlsx)) else None)
    found += approved_findings(pdf, art, approved_xlsx)
    cvf, barcode = cv_checks(pdf, art, None)
    allf = found + cvf
    blockers = [f"{f.check}: {f.message}" for f in allf if f.status == "fail"]
    warnings = [f"{f.check}: {f.message}" for f in allf if f.status == "review"]
    return Report(rows=[], diff=[], cv=cvf, before=found, after=found, resolved=[], new_issues=[],
                  verdict=_verdict(blockers, warnings, allf), barcode=barcode)


def _is_wb(path: str) -> bool:
    from ..checks.content_match import is_approved_workbook
    return is_approved_workbook(path)


def verify(v1: str, v2: str, art1: Artwork, rows: list[BriefRow], results: list[ApplyResult],
           sheet: ContentSheet | None, approved_xlsx: str | None = None) -> tuple[Report, Artwork]:
    art2 = read_artwork(v2, ocr="force" if art1.raster else "auto")  # raster: verify what is actually visible
    art2.category = art1.category  # same rulebook before and after
    res = {r.row_id: r for r in results}
    text2 = " ".join(d.norm(e.text) for e in art2.elements if not e.hidden)
    if art1.raster:  # the new copy is real text on top of the photo: read it exactly as well as by OCR
        page2 = pymupdf.open(v2)[0]
        text2 += " " + d.norm(page2.get_text("text"))
    checks: list[RowCheck] = []
    active = [r for r in rows if r.status in ("accepted", "edited")]
    for r in active:
        ar = res.get(r.id)
        if r.apply_mode == "sheet_only":
            checks.append(RowCheck(row_id=r.id, status="sheet", checks=["Written to the content sheet copy"]))
            continue
        if ar is None or ar.mode in ("marked_only", "skipped"):
            checks.append(RowCheck(row_id=r.id, status="marked", checks=["Designer instruction, marked on the proof"]))
            continue
        c: list[str] = []
        status = "verified"
        if ar.mode == "failed":
            checks.append(RowCheck(row_id=r.id, status="failed", checks=[ar.note]))
            continue
        if r.apply_mode in ("replace_text", "replace_in_paragraph"):
            new = r.apply_params.get("new_line") or (r.apply_params["new"] if "new" in r.apply_params else r.new)
            removal = r.apply_params.get("old") and not new and r.apply_mode == "replace_in_paragraph"
            if removal:
                gone = not re.search(rf"(?<![a-z0-9]){re.escape(d.norm(r.apply_params['old']))}(?![a-z0-9])", text2)
                c.append(f"Removed from v2: “{r.apply_params['old'][:50]}”" if gone else
                         f"Still on v2: “{r.apply_params['old'][:50]}”")
                status = status if gone else "failed"
            if new:
                if d.norm(new) in text2 or d.similarity(new, text2[:0]) > 0.9 or all(
                        w in text2 for w in d.norm(new).split()):
                    c.append(f"New text found on v2: “{new[:50]}”")
                else:
                    c.append(f"New text NOT found on v2: “{new[:50]}”")
                    status = "failed"
            old = r.apply_params.get("old") or (r.current if r.apply_mode == "replace_text" and not r.apply_params.get("line_match") else "")
            if art1.raster and old:
                c.append("Old copy covered by a background patch (image artwork)")
                old = ""
            if old and len(d.norm(old)) > 6 and not removal:
                # look where this row edited: the same words may rightly stay in another element (its own row, or kept)
                boxes = [pymupdf.Rect(e.bbox) for e in (art1.by_id(i) for i in r.element_ids) if e] + \
                    ([pymupdf.Rect(ar.rect)] if ar.rect else [])
                local = " ".join(d.norm(e.text) for e in art2.elements if not e.hidden and
                                 any(pymupdf.Rect(e.bbox).intersects(b) for b in boxes)) if boxes else text2
                # old copy may legitimately survive inside the new copy ("No artificial colors" -> "... or flavors")
                n_old, n_new = d.norm(old), d.norm(new or "")
                if local.count(n_old) > n_new.count(n_old) * max(1, local.count(n_new)):
                    c.append(f"Old text still present: “{old[:50]}”")
                    status = "failed"
                else:
                    c.append("Old text removed")
        if r.apply_mode == "clear_area":
            leftovers = [e for e in art2.elements if not e.hidden and ar.rect and pymupdf.Rect(ar.rect).contains(
                pymupdf.Rect(e.bbox)) and e.kind != "text" and "TBC" not in e.text]
            if r.element_ids and art1.by_id(r.element_ids[0]) and art1.by_id(r.element_ids[0]).kind == "barcode":
                still = art2.of_kind("barcode")
                c.append("Old barcode bars removed" if not still else "Barcode bars still present")
                status = "failed" if still else status
            elif leftovers:
                c.append(f"Something remains in the cleared area: {leftovers[0].text[:30]}")
                status = "needs_designer"
            else:
                c.append("Area cleared")
        if ar.rect:
            if not _safe(art2, ar.rect):
                c.append("Within 3 mm of a crease or cut: designer to check")
                status = "needs_designer" if status == "verified" else status
            else:
                c.append("Inside the panel's safe area")
            own_kinds = {art1.by_id(i).kind for i in r.element_ids if art1.by_id(i)}
            core = _core(ar.rect)
            hits = [e for e in art2.elements if not e.hidden and e.kind not in own_kinds and e.kind != "logo"
                    and _core(e.bbox).intersects(core) and (_core(e.bbox) & core).get_area() > 2
                    and not pymupdf.Rect(ar.rect).contains(pymupdf.Rect(e.bbox))]
            hits = [e for e in hits if d.norm(e.text) not in d.norm(r.new) and d.similarity(e.text, r.new) < 0.6]
            if hits:
                c.append(f"Touches {hits[0].kind.replace('_', ' ')} “{hits[0].text[:30]}”")
                status = "needs_designer" if status == "verified" else status
        if art1.raster and r.apply_mode != "note_only":
            c.append("Image artwork: applied as a patch; re-make in the native file")
            status = "needs_designer" if status == "verified" else status
        if ar.mode in ("stand_in_font", "partial_stand_in"):
            c.append("Stand-in font used: re-set in the original typeface")
            status = "needs_designer" if status == "verified" else status
        if ar.size and ar.original_size and ar.size < ar.original_size - 0.01:
            c.append(f"Size reduced {ar.original_size:g} → {ar.size:g} pt to fit")
            status = "needs_designer" if status == "verified" else status
        if "may remain" in ar.note:
            status = "needs_designer" if status == "verified" else status
            c.append("Outline ring of the badge may remain")
        checks.append(RowCheck(row_id=r.id, status=status, checks=c))

    # pixel containment
    p1, p2 = pymupdf.open(v1)[0], pymupdf.open(v2)[0]
    regions, _ = cv.diff_regions(p1, p2)
    allowed = []
    for ar in results:
        for t in ar.touched:
            allowed.append((ar.row_id, pymupdf.Rect(t) + (-4, -4, 4, 4)))
    diff: list[DiffRegion] = []
    for reg in regions:
        rr = pymupdf.Rect(reg["bbox"])
        # share of the changed pixels (3x3 px cells) that fall inside an approved change
        cells = reg["cells"]
        covered = sum(1 for x, y in cells if any(a[1].contains(pymupdf.Point(x, y)) for a in allowed)) / max(1, len(cells))
        hits = sorted({a[0] for a in allowed if a[1].intersects(rr)}, key=lambda t: int(t[1:]) if t[1:].isdigit() else 0)
        diff.append(DiffRegion(bbox=tuple(round(v, 1) for v in rr), row_id=", ".join(hits) if covered >= 0.95 else "",
                               expected=covered >= 0.95))

    # regulatory + CV on v1 and v2
    s2 = sheet_after(sheet, rows)
    before = run_checks(art1, sheet)
    after = run_checks(art2, s2)
    if approved_xlsx:  # the approved workbook as updated by the accepted content-sheet rows
        before += approved_findings(v1, art1, approved_xlsx[0])
        after += approved_findings(v2, art2, approved_xlsx[1])
    changed = {e.id for e in art2.elements if any(
        ar.rect and pymupdf.Rect(ar.rect).intersects(pymupdf.Rect(e.bbox)) for ar in results)}
    cv_after, barcode = cv_checks(v2, art2, None)
    # the same check on the same subject failing before and after is "still failing", not new
    key = lambda f: (f.check, f.message.split(":")[0] if ":" in f.message[:40] else "")
    bf = {key(f) for f in before if f.status == "fail"}
    af = {key(f) for f in after if f.status == "fail"}
    resolved = sorted({f.message for f in before if f.status == "fail" and key(f) not in af})
    new_issues = sorted({f.message for f in after if f.status == "fail" and key(f) not in bf})

    # verdict
    blockers, warnings = [], []
    open_inputs = [r for r in active if r.blocking]
    for r in open_inputs:
        blockers.append(f"Waiting for input: {r.element} ({r.id})")
    for rc in checks:
        if rc.status == "failed":
            blockers.append(f"{rc.row_id} did not apply cleanly: {rc.checks[-1] if rc.checks else ''}")
        elif rc.status == "needs_designer":
            warnings.append(f"{rc.row_id} needs the designer: {'; '.join(x for x in rc.checks if 'font' in x or 'reduced' in x or 'crease' in x or 'Touches' in x or 'ring' in x)}")
    for dr in diff:
        if not dr.expected:
            blockers.append(f"Unexpected change at {tuple(round(v) for v in dr.bbox)} not covered by any approved row")
    for f_ in after + cv_after:
        if f_.status == "fail":
            blockers.append(f"{f_.check}: {f_.message}")
        elif f_.status == "review":
            warnings.append(f"{f_.check}: {f_.message}")
    verdict = _verdict(blockers, warnings, after + cv_after)
    return Report(rows=checks, diff=diff, cv=cv_after, before=before, after=after, resolved=resolved,
                  new_issues=new_issues, verdict=verdict, barcode=barcode), art2
