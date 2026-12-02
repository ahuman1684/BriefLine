"""Byte-preserving content-stream surgery.

Standard PDF redaction runs a content sanitiser over the whole page, which subtly changes unrelated
artwork (on the sample it thinned the outline stroke of the GRANOLA headline). Here we interpret the
page's content stream just enough to know where each text-show and path-paint operator lands on the
page, and delete only the byte ranges of operators inside the target areas. Every other byte of the
stream is kept as is.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import pymupdf

WS = b" \t\r\n\f\x00"
DELIM = b"()<>[]{}/%"
PATH_CONSTRUCT = {b"m", b"l", b"c", b"v", b"y", b"h", b"re"}
PATH_PAINT = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"}
TEXT_SHOW = {b"Tj", b"TJ", b"'", b'"'}


@dataclass
class Tok:
    kind: str  # num, name, str, op, arr_open, arr_close, dict_open, dict_close
    val: bytes
    start: int
    end: int


def tokenize(data: bytes):
    i, n = 0, len(data)
    while i < n:
        c = data[i:i + 1]
        if c in (b" ", b"\t", b"\r", b"\n", b"\f", b"\x00"):
            i += 1
            continue
        if c == b"%":
            while i < n and data[i:i + 1] not in (b"\r", b"\n"):
                i += 1
            continue
        s = i
        if c == b"(":
            depth, i = 1, i + 1
            while i < n and depth:
                ch = data[i:i + 1]
                if ch == b"\\":
                    i += 2
                    continue
                if ch == b"(":
                    depth += 1
                elif ch == b")":
                    depth -= 1
                i += 1
            yield Tok("str", data[s:i], s, i)
            continue
        if c == b"<":
            if data[i + 1:i + 2] == b"<":
                yield Tok("dict_open", b"<<", s, i + 2)
                i += 2
                continue
            j = data.index(b">", i)
            yield Tok("str", data[s:j + 1], s, j + 1)
            i = j + 1
            continue
        if c == b">" and data[i + 1:i + 2] == b">":
            yield Tok("dict_close", b">>", s, i + 2)
            i += 2
            continue
        if c == b"[":
            yield Tok("arr_open", c, s, i + 1)
            i += 1
            continue
        if c == b"]":
            yield Tok("arr_close", c, s, i + 1)
            i += 1
            continue
        if c == b"/":
            i += 1
            while i < n and data[i:i + 1] not in WS and data[i:i + 1] not in DELIM:
                i += 1
            yield Tok("name", data[s:i], s, i)
            continue
        while i < n and data[i:i + 1] not in WS and data[i:i + 1] not in DELIM:
            i += 1
        word = data[s:i]
        if re.fullmatch(rb"[+-]?(\d+\.?\d*|\.\d+)", word):
            yield Tok("num", word, s, i)
        else:
            yield Tok("op", word, s, i)
            if word == b"ID":  # inline image data: skip to EI
                m = re.compile(rb"\sEI(?=[\s]|$)").search(data, i)
                i = m.end() if m else n


def _mat(nums):
    return pymupdf.Matrix(*[float(x) for x in nums])


def operations(data: bytes):
    """Yield (op, operands, start, end) with byte ranges covering operands + operator."""
    operands: list[Tok] = []
    depth = 0
    for t in tokenize(data):
        if t.kind in ("arr_open", "dict_open"):
            depth += 1
            operands.append(t)
        elif t.kind in ("arr_close", "dict_close"):
            depth -= 1
            operands.append(t)
        elif t.kind == "op" and depth == 0:
            start = operands[0].start if operands else t.start
            yield t.val, operands, start, t.end
            operands = []
        else:
            operands.append(t)


def remove_in_rects(doc: pymupdf.Document, page: pymupdf.Page, text_rects: list[pymupdf.Rect],
                    clear_rects: list[pymupdf.Rect]) -> dict:
    """Delete text-show ops whose origin lies in text_rects (or clear_rects), and path paint sequences
    whose bounds lie fully inside clear_rects. Returns counts."""
    to_page = page.transformation_matrix
    removed = {"text": 0, "paths": 0, "forms": 0}
    forms = {}
    for xref, name, invoker, bbox in page.get_xobjects():
        if invoker != 0:
            continue
        mt = doc.xref_get_key(xref, "Matrix")
        m = pymupdf.Matrix(*[float(v) for v in mt[1].strip("[]").split()]) if mt[0] == "array" else pymupdf.Matrix(1, 0, 0, 1, 0, 0)
        forms[name.encode()] = (pymupdf.Rect(bbox), m)
    for xref in page.get_contents():
        data = doc.xref_stream(xref)
        cuts: list[tuple[int, int]] = []
        ctm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
        stack: list[pymupdf.Matrix] = []
        tm = tlm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
        leading = 0.0
        path_start, path_pts = None, []
        for op, args, s, e in operations(data):
            nums = [float(a.val) for a in args if a.kind == "num"]
            if op == b"q":
                stack.append(pymupdf.Matrix(ctm))
            elif op == b"Q":
                ctm = stack.pop() if stack else ctm
            elif op == b"cm" and len(nums) == 6:
                ctm = _mat(nums) * ctm
            elif op == b"BT":
                tm = tlm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
            elif op == b"Tm" and len(nums) == 6:
                tm = tlm = _mat(nums)
            elif op in (b"Td", b"TD") and len(nums) == 2:
                if op == b"TD":
                    leading = -nums[1]
                tlm = pymupdf.Matrix(1, 0, 0, 1, nums[0], nums[1]) * tlm
                tm = tlm
            elif op == b"TL" and nums:
                leading = nums[0]
            elif op in (b"T*", b"'", b'"'):
                tlm = pymupdf.Matrix(1, 0, 0, 1, 0, -leading) * tlm
                tm = tlm
            if op == b"Do" and args and clear_rects:
                f = forms.get(args[0].val.lstrip(b"/"))
                if f:
                    bb = None
                    for corner in (f[0].tl, f[0].tr, f[0].bl, f[0].br):
                        q = corner * f[1] * ctm * to_page
                        bb = pymupdf.Rect(q, q) if bb is None else bb | q
                    if any((r + (-0.5, -0.5, 0.5, 0.5)).contains(bb) for r in clear_rects):
                        cuts.append((s, e))
                        removed["forms"] += 1
            if op in TEXT_SHOW:
                pt = pymupdf.Point(0, 0) * tm * ctm * to_page
                if any((r + (-1, -1, 1, 1)).contains(pt) for r in text_rects + clear_rects):
                    cuts.append((s, e))
                    removed["text"] += 1
            elif op in PATH_CONSTRUCT:
                if path_start is None:
                    path_start = s
                for k in range(0, len(nums) - (len(nums) % 2), 2):
                    if op == b"re" and k == 0 and len(nums) == 4:
                        x, y, w, h = nums
                        for px, py in ((x, y), (x + w, y + h)):
                            path_pts.append(pymupdf.Point(px, py) * ctm * to_page)
                        break
                    path_pts.append(pymupdf.Point(nums[k], nums[k + 1]) * ctm * to_page)
            elif op in PATH_PAINT or op in (b"W", b"W*"):
                if op in (b"W", b"W*"):
                    path_start, path_pts = None, []  # clipping paths are never removed
                    continue
                if path_start is not None and path_pts and op != b"n" and clear_rects:
                    bb = pymupdf.Rect(path_pts[0], path_pts[0])
                    for p in path_pts[1:]:
                        bb |= p
                    if any((r + (-0.5, -0.5, 0.5, 0.5)).contains(bb) for r in clear_rects):
                        cuts.append((path_start, e))
                        removed["paths"] += 1
                path_start, path_pts = None, []
        if cuts:
            out, last = [], 0
            for s, e in sorted(cuts):
                if s < last:
                    continue
                out.append(data[last:s])
                out.append(b" ")
                last = e
            out.append(data[last:])
            doc.update_stream(xref, b"".join(out))
    return removed
