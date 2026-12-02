"""Designer pack exports: revision brief (XLSX + PDF) and an audit JSON."""
from __future__ import annotations

import html
import json
from datetime import datetime

import openpyxl
import pymupdf
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import BriefResult

HEAD = PatternFill("solid", fgColor="2B2350")
STATUS_FILL = {"accepted": "E6F4EA", "edited": "E8F0FE", "rejected": "FCE8E6", "pending": "FFF7E0"}


def _sheet(ws, headers, rows, widths):
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEAD
        c.alignment = Alignment(vertical="center", wrap_text=True)
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"


def brief_xlsx(path: str, b: BriefResult, guidance: dict, verify_rows: dict | None = None, title: str = ""):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Revision brief"
    rows = []
    for r in b.rows:
        if r.status == "rejected":
            continue
        g = guidance.get(r.id, {})
        rows.append([r.id, r.element, r.current, r.new, r.location, r.reason,
                     f"{r.source_kind.upper()}: {r.source_ref}", r.status, "Yes" if r.blocking else "",
                     g.get("instruction", ""), g.get("typography", ""), g.get("placement", ""),
                     (verify_rows or {}).get(r.id, "")])
    _sheet(ws, ["#", "Element", "Current value on artwork", "New value", "Location on artwork", "Reason for change",
                "Source", "Decision", "Blocks print", "Designer instruction", "Typography", "Placement", "Verified on draft"],
           rows, [6, 22, 34, 34, 26, 44, 40, 11, 10, 48, 32, 32, 22])
    for row in ws.iter_rows(min_row=2):
        st = row[7].value
        if st in STATUS_FILL:
            row[7].fill = PatternFill("solid", fgColor=STATUS_FILL[st])
    _sheet(wb.create_sheet("Do not change"), ["Element", "Text", "Location", "Note"],
           [[k.element, k.text, k.location, k.note] for k in b.keep], [24, 70, 30, 40])
    _sheet(wb.create_sheet("Questions & answers"), ["#", "Type", "Question", "Answer", "Affects"],
           [[q.id, q.kind, q.text, q.answer or "(open)", ", ".join(q.affects)] for q in b.questions], [6, 10, 70, 40, 16])
    _sheet(wb.create_sheet("Rejected"), ["#", "Element", "Proposed", "Reason"],
           [[r.id, r.element, r.new, r.reason] for r in b.rows if r.status == "rejected"], [6, 24, 40, 60])
    _sheet(wb.create_sheet("Existing issues"), ["Check", "Status", "Finding", "Evidence", "Rule"],
           [[f.check, f.status, f.message, f.evidence, f.cite] for f in b.findings if f.status != "pass"], [28, 9, 60, 50, 22])
    _sheet(wb.create_sheet("AI usage"), ["Task", "Provider", "Model", "Input tokens", "Output tokens", "Cost USD", "Note"],
           [[l["task"], l["provider"], l["model"], l["input_tokens"], l["output_tokens"], l["cost_usd"], l["note"]]
            for l in b.llm_log], [18, 10, 18, 12, 12, 10, 70])
    wb.save(path)


CSS = """
body { font-family: sans-serif; font-size: 8pt; color: #1b1830; }
h1 { font-size: 16pt; margin: 0 0 2pt 0; color: #2b2350; }
h2 { font-size: 11pt; margin: 12pt 0 4pt 0; color: #2b2350; }
.meta { color: #6b6880; font-size: 8pt; margin-bottom: 8pt; }
table { border-collapse: collapse; width: 100%; }
th { background: #2b2350; color: white; text-align: left; padding: 3pt; font-size: 7.5pt; }
td { border-bottom: 0.5pt solid #dcd9e6; padding: 3pt; vertical-align: top; font-size: 7.5pt; }
.new { color: #1a5f3a; font-weight: bold; }
.cur { color: #8a1c1c; }
.chip { color: #5b3991; font-weight: bold; }
.g { color: #44415a; font-size: 7pt; font-weight: normal; margin-top: 3pt; }
"""


def brief_pdf(path: str, b: BriefResult, guidance: dict, title: str, verdict: dict | None = None):
    e = html.escape
    rows_html = ""
    for r in b.rows:
        if r.status == "rejected":
            continue
        g = guidance.get(r.id, {})
        gtxt = f"<div class='g'><b>Do:</b> {e(g.get('instruction', ''))}<br/><b>Type:</b> {e(g.get('typography', ''))}" \
               f"<br/><b>Where:</b> {e(g.get('placement', ''))}<br/><b>Keep clear:</b> {e(g.get('keep_clear', ''))}</div>" if g else ""
        rows_html += (f"<tr><td class='chip'>{r.id}</td><td><b>{e(r.element)}</b><br/>{e(r.location)}</td>"
                      f"<td class='cur'>{e(r.current)}</td><td class='new'>{e(r.new)}{gtxt}</td>"
                      f"<td>{e(r.reason)}</td><td>{e(r.source_kind.upper())}: {e(r.source_ref[:160])}</td></tr>")
    keep = "".join(f"<tr><td>{e(k.element)}</td><td>{e(k.text[:110])}</td><td>{e(k.location)}</td><td>{e(k.note)}</td></tr>"
                   for k in b.keep)
    qa = "".join(f"<tr><td class='chip'>{q.id}</td><td>{e(q.text)}</td><td>{e(q.answer or 'Open')}</td></tr>" for q in b.questions)
    v = ""
    if verdict:
        v = f"<h2>Launch check: {e(verdict.get('headline', ''))}</h2><p>{verdict.get('failed', 0)} failed · " \
            f"{verdict.get('review', 0)} need review · {verdict.get('passed', 0)} passed</p>"
    doc_html = f"""<h1>Revision brief · {e(title)}</h1>
<div class='meta'>Generated by BriefLine on {datetime.now():%d %b %Y %H:%M}. Every row shows its source:
EMAIL (quoted line), RULE (regulation), USER (answer) or AI (suggestion approved by a person).</div>
{v}
<h2>Changes</h2>
<table><tr><th>#</th><th>Element / location</th><th>Current value on artwork</th><th>New value</th><th>Reason</th><th>Source</th></tr>{rows_html}</table>
<h2>Do not change</h2>
<table><tr><th>Element</th><th>Text</th><th>Location</th><th>Note</th></tr>{keep}</table>
<h2>Questions and answers</h2>
<table><tr><th>#</th><th>Question</th><th>Answer</th></tr>{qa}</table>"""
    story = pymupdf.Story(html=doc_html, user_css=CSS)
    writer = pymupdf.DocumentWriter(path)
    mediabox = pymupdf.paper_rect("a4-l")
    where = mediabox + (28, 28, -28, -28)
    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()


def audit_json(path: str, payload: dict):
    with open(path, "w") as f:
        json.dump(payload, f, indent=2, default=str)


def validation_pdf(path: str, title: str, report: dict):
    e = html.escape
    v = report["verdict"]
    allf = report["after"] + report["cv"]
    def rows(status):
        return "".join(f"<tr><td><b>{e(f['check'])}</b></td><td>{e(f['message'])}</td><td>{e(f.get('evidence') or '')}</td>"
                       f"<td>{e(f.get('cite') or '')}</td></tr>" for f in allf if f["status"] == status)
    body = f"""<h1>Launch check · {e(title)}</h1>
<div class='meta'>Generated by BriefLine on {datetime.now():%d %b %Y %H:%M}. Regulatory rules, computer-vision checks
and the approved content sheet were compared with the artwork. Items under review need a person's sign-off.</div>
<h2>{e(v['headline'])}</h2><p>{v['failed']} failed · {v['review']} need review · {v['passed']} passed</p>
<h2>Failed</h2><table><tr><th>Check</th><th>Finding</th><th>Evidence</th><th>Rule</th></tr>{rows('fail')}</table>
<h2>Needs review</h2><table><tr><th>Check</th><th>Finding</th><th>Evidence</th><th>Rule</th></tr>{rows('review')}</table>
<h2>Passed</h2><table><tr><th>Check</th><th>Finding</th><th>Evidence</th><th>Rule</th></tr>{rows('pass')}</table>"""
    story = pymupdf.Story(html=body, user_css=CSS)
    writer = pymupdf.DocumentWriter(path)
    mediabox = pymupdf.paper_rect("a4-l")
    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(mediabox + (28, 28, -28, -28))
        story.draw(dev)
        writer.end_page()
    writer.close()
