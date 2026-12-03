"""FastAPI backend for the BriefLine web app."""
from __future__ import annotations

import os
import shutil
import threading
import time
import uuid
from pathlib import Path

import pymupdf
from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .apply.engine import Applier, annotate, annotate_findings
from .brief.guidance import ask as ask_row, design_guidance
from .export.brief import audit_json, brief_pdf, brief_xlsx, validation_pdf
from .ingest.convert import UploadError, to_pdf
from .ingest.sheet import read_sheet, write_sheet_updates
from .llm.client import LLMClient
from .harness import Trace
from .pipeline import Session
from .verify import cv
from .verify.validate import validate_only, verify

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
RUNS.mkdir(exist_ok=True)
SAMPLE_ART = ROOT / "samples" / "DancingFish_BerryCrunch_480g_US_Carton.pdf"
SAMPLE_SHEET = ROOT / "samples" / "DancingFish_BerryCrunch_US_Content_Sheet.xlsx"
EMAILS = ROOT / "eval" / "emails"
PACKS_DIR = ROOT / "samples" / "categories"
# sample packs beyond food: fictional brands with planted errors (scripts/make_category_samples.py)
PACKS = {
    "perfume": {"name": "Eau de parfum carton", "category": "cosmetics", "art": "MaisonVelours_Nocturne_EDP_50mL_Carton.pdf",
                "sheet": None, "email": "c1_perfume_size.txt", "brand": "Maison Velours Nocturne"},
    "shoebox": {"name": "Running-shoe box", "category": "general", "art": "Strideform_AeroPace3_ShoeBox.pdf",
                "sheet": "Strideform_AeroPace3_Content_Sheet.xlsx", "email": "c2_shoe_colourway.txt",
                "brand": "Strideform AeroPace 3"},
    "rx": {"name": "Prescription drug carton", "category": "pharma", "art": "NovaGen_Zelvora_10mg_30tab_Carton.pdf",
           "sheet": None, "email": "c3_rx_strength.txt", "brand": "NovaGen Zelvora 10 mg"},
    "toy": {"name": "Children's toy box", "category": "general", "art": "PebblePals_RoboBuddy_ToyBox.pdf",
            "sheet": None, "email": "c4_toy_colour.txt", "brand": "Pebble Pals Robo Buddy"},
    "cleaner": {"name": "Disinfecting spray label", "category": "household", "art": "BrightNest_Disinfecting_Spray_Label.pdf",
                "sheet": None, "email": "c5_cleaner_scent.txt", "brand": "BrightNest Multi-Surface Spray"},
}
PACK_EMAILS = ROOT / "eval" / "categories" / "emails"
BENCH = ROOT / "samples" / "benchmark"
WEB = ROOT / "web"

app = FastAPI(title="BriefLine")
SESSIONS: dict[str, dict] = {}
LOCK = threading.Lock()


RATE_PER_HOUR = int(os.getenv("BRIEFLINE_RATE_PER_HOUR", "20"))
LIVE_PER_DAY = int(os.getenv("BRIEFLINE_LIVE_SESSIONS_PER_DAY", "80"))
SESSION_TTL_H = float(os.getenv("BRIEFLINE_SESSION_TTL_HOURS", "8"))
_hits: dict[str, list[float]] = {}
_live_day = {"day": "", "n": 0}


def _client(passcode: str | None) -> LLMClient:
    want = os.getenv("BRIEFLINE_PROVIDER", "mock").lower()
    need = os.getenv("BRIEFLINE_PASSCODE")
    if want != "mock" and need and passcode != need:
        return LLMClient(provider="mock")  # visitors without the passcode get the recorded demo
    if want != "mock":
        today = time.strftime("%Y-%m-%d")
        if _live_day["day"] != today:
            _live_day.update(day=today, n=0)
        if _live_day["n"] >= LIVE_PER_DAY:
            return LLMClient(provider="mock")  # protect the API budget; the UI says so
        _live_day["n"] += 1
    return LLMClient(provider=want)


def _rate_limit(ip: str):
    now = time.time()
    hits = [t for t in _hits.get(ip, []) if now - t < 3600]
    if len(hits) >= RATE_PER_HOUR:
        raise HTTPException(429, "Too many new revisions from this address in the last hour. Please try again later.")
    hits.append(now)
    _hits[ip] = hits


def _cleanup():
    cutoff = time.time() - SESSION_TTL_H * 3600
    for d in RUNS.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
                SESSIONS.pop(d.name, None)
        except OSError:
            pass


def _get(sid: str) -> dict:
    st = SESSIONS.get(sid)
    if not st:
        raise HTTPException(404, "Session expired. Start again from Inputs.")
    return st


def _row_dict(r, guidance):
    d = r.model_dump()
    d["guidance"] = guidance.get(r.id)
    return d


def _state(st: dict) -> dict:
    if st.get("job") == "running":
        raise HTTPException(409, "Still analysing; follow /progress.")
    if st.get("job") == "error":
        raise HTTPException(400, st["session"].trace.error or "The analysis failed.")
    s: Session = st["session"]
    b = s.brief()
    st["brief"] = b
    art = s.art
    log = s.client.log
    totals = s.client.totals()
    answered = sum(1 for q in b.questions if q.answer)
    rows = [_row_dict(r, st.get("guidance", {})) for r in b.rows]
    decided = sum(1 for r in b.rows if r.status != "pending")
    return {
        "sid": st["sid"], "title": st["title"], "input": st.get("input", {}), "mode": st.get("mode", "revise"),
        "provider": {"label": s.client.label, "provider": s.client.provider, "model": s.client.model},
        "artwork": {"width": art.width, "height": art.height, "panels": [p.model_dump() for p in art.panels],
                    "elements": [dict(e.model_dump(exclude={"lines"}), location=e.location, lines=len(e.lines))
                                 for e in art.elements]},
        "email": s.email, "changes": [c.model_dump() for c in b.changes], "notes": b.ai_notes,
        "rows": rows, "questions": [q.model_dump() for q in b.questions],
        "keep": [k.model_dump() for k in b.keep], "findings": [f.model_dump() for f in b.findings],
        "harness": {"mode": s.harness, "asks": s.asks, "links": s.links, "uncovered": getattr(s, "uncovered", []),
                    "judged_out": [{"element": x.get("element"), "new": x.get("new"), "reason": x.get("judge")} for x in s.judged_out],
                    "trace": s.trace.snapshot() if s.trace else None},
        "category": {"key": b.category, "label": b.category_label, "evidence": b.category_evidence,
                     "source": b.category_source},
        "llm": {"log": log, "totals": totals},
        "progress": {"questions": len(b.questions), "answered": answered, "rows": len(b.rows), "decided": decided},
        "report": st.get("report"), "applied": st.get("applied", False), "downloads": st.get("downloads", []),
    }


@app.get("/api/health")
def health():
    c = LLMClient()
    return {"ok": True, "provider": c.provider, "model": c.model, "label": c.label,
            "passcode": bool(os.getenv("BRIEFLINE_PASSCODE"))}


@app.get("/api/samples")
def samples():
    out = []
    for p in sorted(EMAILS.glob("*.txt")):
        name = p.stem.split("_", 1)[-1].replace("_", " ").capitalize()
        out.append({"id": p.stem, "name": name, "text": p.read_text().strip()})
    return out


@app.get("/api/sample-packs")
def sample_packs():
    from .categories import get as cat
    return [{"id": k, "name": v["name"], "category": v["category"], "category_label": cat(v["category"]).label,
             "brand": v["brand"], "thumb": f"assets/packs/{k}.jpg", "email": (PACK_EMAILS / v["email"]).read_text().strip()}
            for k, v in PACKS.items()]


@app.post("/api/session/{sid}/category")
def set_category(sid: str, payload: dict):
    st = _get(sid)
    key = str(payload.get("category", "auto"))
    s: Session = st["session"]
    from .categories import CATEGORIES
    s.set_category(key if key in CATEGORIES else "auto")
    if st.get("mode") == "validate":
        _validate(st)
    else:
        _guidance(st)
    return _state(st)


@app.get("/api/sample-products")
def sample_products():
    import json
    idx = BENCH / "index.json"
    return json.loads(idx.read_text()) if idx.exists() else []


@app.post("/api/session")
def create(request: Request, email: str = Form(""), artwork: UploadFile | None = File(None),
           sheet: UploadFile | None = File(None), mode: str = Form("revise"), sample_product: str = Form(""),
           sample_pack: str = Form(""), category: str = Form("auto"), stream: str = Form(""),
           request_file: UploadFile | None = File(None), x_passcode: str | None = Header(None)):
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
    _rate_limit(ip)
    _cleanup()
    email = (email or "").strip()
    mode = "validate" if mode == "validate" else "revise"
    from .ingest.inputs import SHEET_EXT, read_request, route_attachments
    att_art = att_sheet = None
    req_note = ""
    if request_file is not None and request_file.filename:  # .eml, .msg, .docx, .pdf brief, .txt
        try:
            text, atts, what = read_request(request_file.filename, request_file.file.read())
        except UploadError as e:
            raise HTTPException(400, str(e))
        email = (email + "\n\n" + text).strip() if email else text
        att_art, att_sheet, other = route_attachments(atts)
        req_note = f"Request read from {what}." + (f" Artwork taken from the attachment {att_art[0]}." if att_art else "") + (
            f" Content sheet taken from the attachment {att_sheet[0]}." if att_sheet else "") + (
            f" Not used: {', '.join(other)}." if other else "")
    if mode == "revise" and len(email) < 10:
        raise HTTPException(400, "Describe the change (at least a sentence), or paste the email from your product team.")
    if len(email) > 12000:
        raise HTTPException(400, "The change request is too long (12,000 characters max).")
    sid = uuid.uuid4().hex[:10]
    d = RUNS / sid
    d.mkdir(parents=True)
    sheet_name = sheet.filename if sheet is not None and sheet.filename else (att_sheet[0] if att_sheet else "sheet.xlsx")
    sheet_ext = Path(sheet_name).suffix.lower()
    if sheet_ext not in SHEET_EXT:
        sheet_ext = ".xlsx"
    art_path, sheet_path = d / "v1.pdf", d / f"sheet{sheet_ext}"
    info = {"kind": "pdf", "note": req_note, "sample": False}
    has_art = (artwork is not None and artwork.filename) or att_art
    try:
        bench = ""
        if sample_product:
            if not (sample_product.replace("-", "").isalnum() and (BENCH / f"{sample_product}.pdf").exists()):
                raise UploadError("Unknown sample product.")
            bench = sample_product
        pack = PACKS.get(sample_pack) if sample_pack else None
        if sample_pack and not pack:
            raise UploadError("Unknown sample pack.")
        if pack and not has_art:
            shutil.copy(PACKS_DIR / pack["art"], art_path)
            info["sample"] = f"pack:{sample_pack}"
            if pack["sheet"] and not (sheet is not None and sheet.filename):
                shutil.copy(PACKS_DIR / pack["sheet"], sheet_path)
            elif not (sheet is not None and sheet.filename):
                sheet_path = None
        elif bench:
            info.update(to_pdf((BENCH / f"{bench}.pdf").read_bytes(), f"{bench}.pdf", art_path))
            shutil.copy(BENCH / f"{bench}.xlsx", sheet_path)
            info["sample"] = bench
        elif artwork is not None and artwork.filename:
            info.update(to_pdf(artwork.file.read(), artwork.filename, art_path))
        elif att_art:
            note = info["note"]
            info.update(to_pdf(att_art[1], att_art[0], art_path))
            info["note"] = (note + " " + info["note"]).strip()
        else:
            shutil.copy(SAMPLE_ART, art_path)
            info["sample"] = True
        if bench or (pack and not (sheet is not None and sheet.filename)):
            pass
        elif (sheet is not None and sheet.filename) or att_sheet:
            data = sheet.file.read() if sheet is not None and sheet.filename else att_sheet[1]
            if len(data) > 10 * 1024 * 1024:
                raise UploadError("The content sheet is larger than 10 MB.")
            sheet_path.write_bytes(data)
            try:
                read_sheet(str(sheet_path))
            except UploadError:
                raise
            except Exception:
                raise UploadError("The content sheet must be an Excel workbook (.xlsx), CSV or JSON.")
        elif info["sample"] is True:
            shutil.copy(SAMPLE_SHEET, sheet_path)
        else:
            sheet_path = None
    except UploadError as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, str(e))
    from .categories import CATEGORIES
    category = category if category in CATEGORIES else "auto"
    client = _client(x_passcode)
    s = Session(str(art_path), str(sheet_path) if sheet_path else None, email, client, category=category,
                trace=Trace(mode, client))
    st = {"sid": sid, "dir": d, "session": s, "title": Path(art_path).stem, "input": info, "mode": mode, "job": "running"}
    if stream:  # answer at once; the page polls /progress and shows each stage as it runs
        with LOCK:
            SESSIONS[sid] = st
        threading.Thread(target=_run_job, args=(st,), daemon=True).start()
        return {"sid": sid, "job": "running", "progress": s.trace.snapshot()}
    try:
        _work(st)
    except RuntimeError as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, str(e))
    with LOCK:
        SESSIONS[sid] = st
        if len(SESSIONS) > 300:
            SESSIONS.pop(next(iter(SESSIONS)))
    return _state(st)


def _run_job(st: dict):
    try:
        _work(st)
        st["job"] = "done"
        st["session"].trace.finish()
    except Exception as e:  # shown on the loading screen; the session stays for a retry
        st["job"] = "error"
        st["session"].trace.finish(str(e) if isinstance(e, (RuntimeError, UploadError)) else f"Something went wrong: {e}")


def _work(st: dict):
    s: Session = st["session"]
    mode, info = st["mode"], st["input"]
    s.load()
    if mode == "revise":
        s.analyse()
    info["raster"] = s.art.raster
    if s.art.raster:
        info["note"] = (info["note"] + " " if info["note"] else "") + \
            "Image artwork: text was read by OCR, edits are applied as patches and must be re-made in the native file."
    if not [e for e in s.art.elements if not e.hidden]:
        info["note"] = (info["note"] + " " if info["note"] else "") + "No readable text was found on the artwork."
    st["title"] = _title(s)
    if mode == "validate":
        _validate(st)
    else:
        _guidance(st)
    st["job"] = "done"


@app.get("/api/session/{sid}/progress")
def progress(sid: str):
    st = _get(sid)
    snap = st["session"].trace.snapshot()
    return {"sid": sid, "job": st.get("job", "done"), "progress": snap}


def _validate(st: dict):
    s: Session = st["session"]
    d: Path = st["dir"]
    T = s.trace
    T.start("checks", "Running the rule pack and the approved-content match")
    rep = validate_only(s.artwork_path, s.art, s.sheet, s.sheet_path)
    rules_f = rep.after
    T.done("checks", f"{sum(f.status == 'pass' for f in rules_f)} passed, {sum(f.status == 'fail' for f in rules_f)} failed, "
           f"{sum(f.status == 'review' for f in rules_f)} for review",
           [f"{'✗' if f.status == 'fail' else '?'} {f.check}: {f.message[:70]}" for f in rules_f if f.status != "pass"])
    for f in [f for f in rules_f if f.status == "fail"][:6]:
        T.note(f"{f.check}: {f.message[:70]}", "bad")
    T.start("cv", "Decoding the barcode and measuring type")
    bc = rep.barcode or {}
    T.done("cv", (f"Barcode {bc.get('pretty')} decoded" if bc.get("ok") else "Barcode not decoded" if bc else "No barcode")
           + f"; {len(rep.cv)} print measurements", [f"{f.check}: {f.message[:70]}" for f in rep.cv])
    T.start("report", "Marking findings on the proof")
    n = annotate_findings(s.artwork_path, str(d / "proof_marked.pdf"), rep.after + rep.cv, s.art)
    rd = rep.model_dump()
    validation_pdf(str(d / "launch_check.pdf"), st["title"], rd)
    audit_json(str(d / "audit.json"), {"title": st["title"], "mode": "validate", "report": rd})
    st["report"] = dict(rd, apply={}, removed={}, marked=n)
    st["applied"] = True
    T.done("report", f"{n} findings numbered on the proof; verdict: {rep.verdict.headline}")
    st["downloads"] = [{"file": "launch_check.pdf", "label": "Launch-check report (PDF)"},
                       {"file": "proof_marked.pdf", "label": "Artwork with numbered findings"},
                       {"file": "audit.json", "label": "Audit trail (JSON)"}]


def _title(s: Session) -> str:
    def get(*labels):
        for lab in labels:
            f = s.sheet.get(lab) if s.sheet else None
            if f and f.value:
                return f.value
        return ""
    name = get("Product Name", "product_name") or next((e.text for e in s.art.elements if e.kind == "brand_copy"), "") \
        or Path(s.artwork_path).stem
    brand = get("Brand", "brand")
    return f"{brand} {name}".strip() if brand and brand.lower() not in name.lower() else name


def _guidance(st: dict):
    """Dry-run apply to measure fit, then ask the LLM for designer guidance with that context."""
    s: Session = st["session"]
    T = s.trace
    b = s.brief()
    rows = [r.model_copy() for r in b.rows]
    for r in rows:
        if r.status == "pending":
            r.status = "accepted"
    T.start("fit", "Dry-run of every edit in the pack's own fonts")
    try:
        res = Applier(s.artwork_path, s.art).run(rows, str(st["dir"] / "_dryrun.pdf"))
        fits = {x.row_id: {"mode": x.mode, "note": x.note, "size_pt": x.size} for x in res}
    except Exception as e:  # never block the brief on the dry run
        fits = {"error": str(e)}
    st["fits"] = fits
    modes = [v.get("mode") for v in fits.values() if isinstance(v, dict)]
    T.done("fit", f"{sum(m in ('exact_font', 'stand_in_font') for m in modes)} edits fit, "
           f"{sum(m == 'marked_only' for m in modes)} designer notes",
           [f"{k}: {v.get('note', '')[:70]}" for k, v in fits.items() if isinstance(v, dict)][:10])
    T.start("guidance", "Writing instructions for the designer")
    st["guidance"] = design_guidance(b.rows, s.art, fits, s.email, s.client)
    T.done("guidance", f"Instructions for {len(st['guidance'])} rows")


@app.get("/api/session/{sid}")
def get_state(sid: str):
    return _state(_get(sid))


@app.post("/api/session/{sid}/answers")
def answers(sid: str, payload: dict):
    st = _get(sid)
    s: Session = st["session"]
    for k, v in payload.items():
        if v is None or v == "":
            s.answers.pop(k, None)
        else:
            s.answers[k] = str(v)
    st.pop("report", None)
    st["applied"] = False
    return _state(st)


@app.post("/api/session/{sid}/decide")
def decide(sid: str, payload: dict):
    st = _get(sid)
    s: Session = st["session"]
    b = s.brief()
    ids = payload.get("row_ids") or [payload.get("row_id")]
    status = payload.get("status", "accepted")
    for r in b.rows:
        if r.id in ids:
            s.decide(r, status, payload.get("new"))
    return _state(st)


@app.post("/api/session/{sid}/ask")
def ask(sid: str, payload: dict):
    st = _get(sid)
    s: Session = st["session"]
    b = s.brief()
    row = next((r for r in b.rows if r.id == payload.get("row_id")), None)
    if row is None:
        raise HTTPException(404, "Row not found")
    ans = ask_row(row, s.art, b.findings, payload.get("question", ""), s.email, s.client,
                  st.get("fits", {}).get(row.id))
    return {"answer": ans, "llm": {"log": s.client.log, "totals": s.client.totals()}}


@app.post("/api/session/{sid}/apply")
def apply(sid: str):
    st = _get(sid)
    s: Session = st["session"]
    b = s.brief()
    d: Path = st["dir"]
    if not any(r.status in ("accepted", "edited") for r in b.rows):
        raise HTTPException(400, "Accept at least one row first.")
    v1, v2 = d / "v1.pdf", d / "v2.pdf"
    ap = Applier(str(v1), s.art)
    results = ap.run(b.rows, str(v2))
    annotate(str(v2), str(d / "v2_marked.pdf"), b.rows, s.art, results)
    annotate(str(v1), str(d / "redline.pdf"), b.rows, s.art, None)
    sheet_v2 = d / "content_sheet_v2.xlsx"
    xl = s.sheet_path if s.sheet_path and s.sheet_path.lower().endswith((".xlsx", ".xlsm")) else None
    if xl:
        updates = {r.apply_params["ref"]: r.apply_params.get("value", r.new) for r in b.rows
                   if r.status in ("accepted", "edited") and r.apply_mode == "sheet_only" and r.apply_params.get("ref")}
        write_sheet_updates(s.sheet_path, str(sheet_v2), updates)
    report, art2 = verify(str(v1), str(v2), s.art, b.rows, results, s.sheet,
                          (s.sheet_path, str(sheet_v2)) if xl else None)
    downloads = [("v2_marked.pdf", "Draft v2 artwork (with review marks)"), ("v2.pdf", "Draft v2 artwork (clean)"),
                 ("redline.pdf", "Redline proof of the current artwork")]
    if xl:
        downloads.append(("content_sheet_v2.xlsx", "Content sheet v2"))
    vr = {rc.row_id: rc.status for rc in report.rows}
    brief_xlsx(str(d / "revision_brief.xlsx"), b, st.get("guidance", {}), vr)
    brief_pdf(str(d / "revision_brief.pdf"), b, st.get("guidance", {}), st["title"], report.verdict.model_dump())
    downloads = [("revision_brief.pdf", "Revision brief (PDF)"), ("revision_brief.xlsx", "Revision brief (Excel)")] + downloads
    ok = [r.bbox for r in report.diff if r.expected]
    bad = [r.bbox for r in report.diff if not r.expected]
    (d / "diff.png").write_bytes(cv.diff_overlay_png(str(v1), str(v2), ok, bad))
    res_map = {x.row_id: {"mode": x.mode, "note": x.note, "rect": x.rect} for x in results}
    st["report"] = dict(report.model_dump(), apply=res_map, removed=getattr(ap, "removed", {}))
    audit_json(str(d / "audit.json"), {"title": st["title"], "email": s.email, "answers": s.answers,
                                       "rows": [r.model_dump() for r in b.rows], "apply": res_map,
                                       "report": report.model_dump(), "llm": s.client.log})
    downloads.append(("audit.json", "Audit trail (JSON)"))
    st["downloads"] = [{"file": f, "label": l} for f, l in downloads]
    st["applied"] = True
    return _state(st)


@app.get("/api/session/{sid}/render/{which}")
def render(sid: str, which: str, dpi: int = 72):
    st = _get(sid)
    d: Path = st["dir"]
    if which == "diff":
        p = d / "diff.png"
        if not p.exists():
            raise HTTPException(404, "Apply first")
        return Response(p.read_bytes(), media_type="image/png")
    src = d / ("v2.pdf" if which == "v2" else "v1.pdf")
    if not src.exists():
        raise HTTPException(404, "Not available yet")
    dpi = max(36, min(dpi, 200))
    cache = d / f"_{which}_{dpi}.png"
    if not cache.exists() or cache.stat().st_mtime < src.stat().st_mtime:
        pix = pymupdf.open(src)[0].get_pixmap(dpi=dpi, annots=False)
        cache.write_bytes(pix.tobytes("png"))
    return Response(cache.read_bytes(), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/session/{sid}/download/{name}")
def download(sid: str, name: str):
    st = _get(sid)
    if name not in {x["file"] for x in st.get("downloads", [])}:
        raise HTTPException(404, "Not available")
    return FileResponse(st["dir"] / name, filename=f"{st['title'].replace(' ', '_')}_{name}")


@app.exception_handler(Exception)
async def errors(request, exc):
    if isinstance(exc, HTTPException):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return JSONResponse({"detail": f"Something went wrong: {exc}"}, status_code=500)


if WEB.exists():
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
