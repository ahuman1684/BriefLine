"""End-to-end tests on the official sample (offline, mock provider)."""
from pathlib import Path

import pymupdf
import pytest

from briefline import domain as d
from briefline.apply.engine import Applier
from briefline.checks.calc import upc_check_digit
from briefline.ingest.artwork import read_artwork
from briefline.llm.client import LLMClient
from briefline.pipeline import run
from briefline.verify import cv
from briefline.verify.validate import verify

ROOT = Path(__file__).resolve().parents[1]
ART = str(ROOT / "samples" / "DancingFish_BerryCrunch_480g_US_Carton.pdf")
SHEET = str(ROOT / "samples" / "DancingFish_BerryCrunch_US_Content_Sheet.xlsx")
EMAIL = (ROOT / "eval" / "emails" / "01_sample_official.txt").read_text()


@pytest.fixture(scope="module")
def sample():
    return run(ART, SHEET, EMAIL, LLMClient(provider="mock"))


def test_reads_panels_hidden_text_and_kinds():
    a = read_artwork(ART)
    names = {p.name for p in a.panels if p.row == "main"}
    assert {"Back panel", "Front panel (principal display panel)", "Left panel"} <= names
    assert sum(e.hidden for e in a.elements) == 3
    kinds = {e.kind for e in a.elements}
    assert {"ingredients", "allergen", "net_weight", "nfp", "barcode", "claim_badge"} <= kinds
    assert not any("orientation" in e.text.lower() for e in a.elements), "dieline guide text must be filtered"


def test_units_and_servings():
    assert d.us_net_weight(600)[0] == "NET WT 21.2 OZ (1 LB 5.2 OZ) 600g"
    assert d.servings_statement(600, 85)[0] == "About 7 servings per container"


def test_ingredient_match_avoids_sunflower_seeds():
    _, items = d.split_ingredients(read_artwork(ART).of_kind("ingredients")[0].text)
    i, score, near = d.match_item(items, "vegetable oil (rapeseed and sunflower)")
    assert items[i].startswith("Vegetable Oil") and "Sunflower Seeds" in [items[n] for n in near]


def test_no_false_dairy_from_peanut_butter():
    assert d.allergens_in("Peanut Butter Clusters") == {"Peanuts": ["peanut"]}
    assert d.has_term("Peanut Butter Clusters", d.NON_VEGAN_TERMS) == []


def test_brief_has_hidden_knock_ons(sample):
    _, b = sample
    els = {r.element for r in b.rows}
    assert {"Net weight", "Servings per container", "Vegan claims", "Nutrition Facts values"} <= els
    assert all(c.quote_verified for c in b.changes)


def test_barcode_decodes_from_bars():
    a = read_artwork(ART)
    res = cv.decode_upca(pymupdf.open(ART)[0], a.of_kind("barcode")[0].bbox)
    assert res["code"] == "120000000036" and res["check_ok"]
    assert upc_check_digit("1 20000 00003 6") == (True, 6)


def test_apply_changes_only_approved_regions(sample, tmp_path):
    s, b = sample
    for r in b.rows:
        r.status = "accepted" if r.origin != "ai_suggestion" else "pending"
    v2 = tmp_path / "v2.pdf"
    res = Applier(ART, s.art).run(b.rows, str(v2))
    rep, art2 = verify(ART, str(v2), s.art, b.rows, res, s.sheet)
    assert all(dd.expected for dd in rep.diff), "every changed pixel must belong to an approved row"
    assert not any(x.status == "failed" for x in rep.rows)
    text = " ".join(e.text for e in art2.elements)
    assert "Berry good mornings" in text and "Start tapping" not in text
    assert not art2.of_kind("barcode")


# ---------------------------------------------------------------- benchmark products (2-page vector proofs)
BENCH = ROOT / "samples" / "benchmark"


def test_content_match_on_benchmark_samples():
    import json
    from briefline.checks.content_match import validate_files
    for rec in json.loads((BENCH / "index.json").read_text()):
        res = validate_files(str(BENCH / f"{rec['record_id']}.pdf"), str(BENCH / f"{rec['record_id']}.xlsx"))
        assert res["predicted_status"] == rec["status"], rec["record_id"]


def test_revision_on_two_page_proof(tmp_path):
    from briefline.ingest.convert import to_pdf
    from briefline.pipeline import Session
    pdf = tmp_path / "v1.pdf"
    to_pdf((BENCH / "AF-0004.pdf").read_bytes(), "AF-0004.pdf", pdf)
    s = Session(str(pdf), str(BENCH / "AF-0004.xlsx"),
                'Please change the net quantity from 200 g to 250 g and replace "No artificial colors" with '
                '"No artificial colors or flavors".', LLMClient(provider="mock"))
    s.load().analyse()
    b = s.brief()
    assert {p.name for p in s.art.panels} == {"Front panel (principal display panel)", "Back panel"}
    for r in b.rows:
        r.status = "accepted"
    res = Applier(str(pdf), s.art).run(b.rows, str(tmp_path / "v2.pdf"))
    rep, art2 = verify(str(pdf), str(tmp_path / "v2.pdf"), s.art, b.rows, res, s.sheet)
    assert all(dd.expected for dd in rep.diff)
    text = " ".join(e.text for e in art2.elements)
    assert "Net quantity: 250 g (8.8 oz)" in text and "No artificial colors or flavors" in text
