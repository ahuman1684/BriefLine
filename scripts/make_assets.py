"""Build homepage images from real engine output (run after changing the engine)."""
import io
import sys
from pathlib import Path

import pymupdf
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from briefline.apply.engine import Applier  # noqa: E402
from briefline.llm.client import LLMClient  # noqa: E402
from briefline.pipeline import run  # noqa: E402

ART = ROOT / "samples" / "DancingFish_BerryCrunch_480g_US_Carton.pdf"
SHEET = ROOT / "samples" / "DancingFish_BerryCrunch_US_Content_Sheet.xlsx"
OUT = ROOT / "web" / "assets"
OUT.mkdir(parents=True, exist_ok=True)


def jpg(page, path, dpi, clip=None, q=84):
    pix = page.get_pixmap(dpi=dpi, clip=clip, annots=False)
    Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(path, "JPEG", quality=q, optimize=True)


s, b = run(str(ART), str(SHEET), (ROOT / "eval" / "emails" / "01_sample_official.txt").read_text(), LLMClient(provider="mock"))
for r in b.rows:
    r.status = "accepted" if r.origin != "ai_suggestion" else "pending"
v2 = ROOT / "out" / "assets_v2.pdf"
v2.parent.mkdir(exist_ok=True)
Applier(str(ART), s.art).run(b.rows, str(v2))
p1, p2 = pymupdf.open(ART)[0], pymupdf.open(v2)[0]
jpg(p1, OUT / "carton_hero.jpg", 110)
pymupdf.open(ART)[0].get_pixmap(dpi=40).save(str(OUT / "sample_thumb.png"))
back = pymupdf.Rect(46, 401, 443, 854)
jpg(p1, OUT / "back_before.jpg", 150, back)
jpg(p2, OUT / "back_after.jpg", 150, back)
print("assets written:", sorted(x.name for x in OUT.iterdir()))
