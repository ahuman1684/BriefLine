"""Read change requests and product data in whatever form they arrive.

Change requests: typed text, .eml e-mails (body and attachments), .msg (Outlook, when the optional
reader is installed), .docx briefs, PDF briefs, .txt/.md/.html. Attachments in an e-mail are routed by
type: artwork (PDF, AI, SVG, images) and content sheets (XLSX, CSV, JSON).

Content sheets: label/value workbooks in any column pair, header-row tables (one product per row),
CSV, and JSON objects. Every value keeps a reference (sheet!cell, row:col or JSON path) for the audit.
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from email import policy
from email.parser import BytesParser
from html import unescape
from pathlib import Path

from ..models import ContentSheet, SheetField
from .convert import UploadError

ARTWORK_EXT = {".pdf", ".ai", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}
SHEET_EXT = {".xlsx", ".xlsm", ".csv", ".json"}
MAX_REQUEST = 15 * 1024 * 1024


def _html_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", html)
    return unescape(re.sub(r"<[^>]+>", " ", html))


def _clean(text: str) -> str:
    text = text.replace("\r", "")
    out = []
    for line in text.split("\n"):
        if re.match(r"^\s*>", line):  # quoted reply history
            continue
        if re.match(r"^\s*(On .+ wrote:|-----Original Message-----|From: .+@)", line):
            break
        out.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _docx_text(data: bytes) -> str:
    """Word text without extra dependencies: paragraphs and table cells from word/document.xml."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"</w:tc>", " | ", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    return unescape(re.sub(r"<[^>]+>", "", xml))


def read_request(name: str, data: bytes) -> tuple[str, list[tuple[str, bytes]], str]:
    """Return (request text, attachments [(filename, bytes)], what was read)."""
    if len(data) > MAX_REQUEST:
        raise UploadError("The request file is larger than 15 MB.")
    ext = Path(name or "").suffix.lower()
    if ext == ".eml" or (not ext and data[:200].lower().find(b"subject:") >= 0):
        msg = BytesParser(policy=policy.default).parsebytes(data)
        body = msg.get_body(preferencelist=("plain", "html"))
        text = ""
        if body is not None:
            text = body.get_content()
            if body.get_content_type() == "text/html":
                text = _html_text(text)
        atts = [(p.get_filename() or "attachment", p.get_payload(decode=True) or b"") for p in msg.iter_attachments()]
        subject = msg.get("subject", "")
        head = f"Subject: {subject}\n\n" if subject else ""
        return head + _clean(text), [a for a in atts if a[1]], f"e-mail from {msg.get('from', 'unknown sender')}" + (
            f" with {len(atts)} attachment(s)" if atts else "")
    if ext == ".msg":
        try:
            import extract_msg  # optional
        except ImportError:
            raise UploadError("Outlook .msg files need the optional reader. Save the e-mail as .eml, or paste its text.")
        m = extract_msg.Message(io.BytesIO(data))
        atts = [(a.longFilename or a.shortFilename or "attachment", a.data) for a in m.attachments if getattr(a, "data", None)]
        return f"Subject: {m.subject}\n\n" + _clean(m.body or ""), atts, "Outlook e-mail"
    if ext == ".docx":
        try:
            return _clean(_docx_text(data)), [], "Word brief"
        except Exception:
            raise UploadError("The Word file could not be read.")
    if ext == ".pdf":
        import pymupdf
        doc = pymupdf.open(stream=data, filetype="pdf")
        text = "\n".join(p.get_text("text") for p in doc)
        if len(text.strip()) < 20:
            raise UploadError("The PDF brief has no readable text (is it a scan?). Paste the request instead.")
        return _clean(text), [], f"PDF brief, {doc.page_count} page(s)"
    if ext in (".html", ".htm"):
        return _clean(_html_text(data.decode("utf8", "ignore"))), [], "HTML"
    if ext in ("", ".txt", ".md", ".text"):
        return _clean(data.decode("utf8", "ignore")), [], "text"
    raise UploadError(f"{ext} is not a request format. Use an e-mail (.eml), Word (.docx), PDF or text file.")


def route_attachments(atts: list[tuple[str, bytes]]) -> tuple[tuple[str, bytes] | None, tuple[str, bytes] | None, list[str]]:
    """Pick the artwork and the content sheet among e-mail attachments; the largest artwork wins."""
    arts = [a for a in atts if Path(a[0]).suffix.lower() in ARTWORK_EXT]
    sheets = [a for a in atts if Path(a[0]).suffix.lower() in SHEET_EXT]
    other = [a[0] for a in atts if a not in arts and a not in sheets]
    art = max(arts, key=lambda a: (Path(a[0]).suffix.lower() in (".pdf", ".ai"), len(a[1]))) if arts else None
    return art, (sheets[0] if sheets else None), other


# ------------------------------------------------------------------------------------- sheets

def _fields_from_rows(rows: list[list[str]], sheet: str, ref) -> list[SheetField]:
    """Header-row table: first non-empty row = labels, the next row with values = the product."""
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        return []
    head = rows[0]
    first = rows[1]
    out = []
    for j, lab in enumerate(head):
        val = first[j] if j < len(first) else ""
        if lab.strip() and val.strip():
            out.append(SheetField(sheet=sheet, cell=ref(1, j), label=lab.strip(), value=val.strip(),
                                  note=f"{len(rows) - 1} product rows; first used" if len(rows) > 2 else ""))
    return out


def read_csv(data: bytes, name: str = "sheet.csv") -> ContentSheet:
    text = data.decode("utf-8-sig", "ignore")
    try:
        dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [list(r) for r in csv.reader(io.StringIO(text), dialect)]
    two_col = rows and all(len([c for c in r if c.strip()]) <= 2 for r in rows[:30]) and len(rows) > 2
    if two_col:  # label,value pairs
        fields = [SheetField(sheet="csv", cell=f"row {i + 1}", label=r[0].strip(), value=r[1].strip())
                  for i, r in enumerate(rows) if len(r) >= 2 and r[0].strip() and r[1].strip()
                  and not (i == 0 and re.fullmatch(r"(field|label|attribute|name|key)", r[0].strip(), re.I))]
    else:
        fields = _fields_from_rows(rows, "csv", lambda i, j: f"row {i + 1}, col {j + 1}")
    return ContentSheet(path=name, fields=fields)


def read_json(data: bytes, name: str = "sheet.json") -> ContentSheet:
    try:
        obj = json.loads(data.decode("utf-8-sig"))
    except Exception:
        raise UploadError("The JSON content sheet could not be parsed.")
    if isinstance(obj, list):
        obj = obj[0] if obj else {}
    fields = []

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(o, list) and all(not isinstance(x, (dict, list)) for x in o):
            fields.append(SheetField(sheet="json", cell=path, label=path.split(".")[-1].replace("_", " ").capitalize(),
                                     value="; ".join(str(x) for x in o)))
        elif isinstance(o, list):
            for i, x in enumerate(o):
                walk(x, f"{path}[{i}]")
        elif o not in (None, ""):
            fields.append(SheetField(sheet="json", cell=path, label=path.split(".")[-1].replace("_", " ").capitalize(),
                                     value=str(o)))
    walk(obj, "")
    return ContentSheet(path=name, fields=fields)


def xlsx_table_fields(path: str) -> list[SheetField]:
    """Fallback for workbooks laid out as a table (labels across the first row)."""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = []
    for ws in wb.worksheets:
        rows = [[("" if v is None else str(v)) for v in r] for r in ws.iter_rows(values_only=True, max_row=50)]
        from openpyxl.utils import get_column_letter
        out += _fields_from_rows(rows, ws.title, lambda i, j: f"{get_column_letter(j + 1)}{i + 1}")
    return out
