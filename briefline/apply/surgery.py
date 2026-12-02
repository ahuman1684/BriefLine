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
GUIDE_LAYERS = {"Dimensions and text", "Cut", "Crease", "Glue", "Glue Code", "3D Assist", "Other", "Overall Dimensions",
                "Dimensions", "Bleed", "Outside Bleed"}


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
    """Delete text-show ops whose origin lies in text_rects (or clear_rects), path paint sequences
    fully inside clear_rects, and whole form XObjects fully inside clear_rects. Follows nested form
    XObjects (e.g. imposed pages) with their transformation matrices. Returns counts."""
    to_page = page.transformation_matrix
    removed = {"text": 0, "paths": 0, "forms": 0}
    by_invoker: dict[int, dict[bytes, tuple]] = {}
    for xref, name, invoker, bbox in page.get_xobjects():
        mt = doc.xref_get_key(xref, "Matrix")
        m = pymupdf.Matrix(*[float(v) for v in mt[1].strip("[]").split()]) if mt[0] == "array" else pymupdf.Matrix(1, 0, 0, 1, 0, 0)
        by_invoker.setdefault(invoker, {})[name.encode()] = (xref, pymupdf.Rect(bbox), m)
    uses: dict[int, int] = {}
    for forms in by_invoker.values():
        for xref, _, _ in forms.values():
            uses[xref] = uses.get(xref, 0) + 1
    done: set[int] = set()

    def layer_name(owner_xref: int, prop: str) -> str:
        for key in (f"Resources/Properties/{prop}", f"Properties/{prop}"):
            t, v = doc.xref_get_key(owner_xref, key)
            if t == "xref":
                ocg = int(v.split()[0])
                t2, name = doc.xref_get_key(ocg, "Name")
                if t2 == "string":
                    return name
        return ""

    def form_layer(fx: int) -> str:
        t, v = doc.xref_get_key(fx, "OC")
        if t == "xref":
            t2, name = doc.xref_get_key(int(v.split()[0]), "Name")
            return name if t2 == "string" else ""
        return ""

    def process(xref: int, ctm0: pymupdf.Matrix, forms: dict, owner: int):
        data = doc.xref_stream(xref)
        if not data:
            return
        cuts: list[tuple[int, int]] = []
        ctm = pymupdf.Matrix(ctm0)
        stack: list[pymupdf.Matrix] = []
        tm = tlm = pymupdf.Matrix(1, 0, 0, 1, 0, 0)
        leading = 0.0
        path_start, path_pts = None, []
        oc: list[bool] = []  # marked-content stack: True where the content belongs to a guide layer
        for op, args, s_, e in operations(data):
            nums = [float(a.val) for a in args if a.kind == "num"]
            if op in (b"BDC", b"BMC"):
                guide = False
                if op == b"BDC" and len(args) >= 2 and args[0].val == b"/OC" and args[1].kind == "name":
                    guide = layer_name(owner, args[1].val.decode().lstrip("/")) in GUIDE_LAYERS
                oc.append(guide or (bool(oc) and oc[-1]))
                continue
            if op == b"EMC":
                if oc:
                    oc.pop()
                continue
            in_guide = bool(oc) and oc[-1]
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
            if op == b"Do" and args:
                f = forms.get(args[0].val.lstrip(b"/"))
                if f:
                    fx, fbox, fm = f
                    bb = None
                    for corner in (fbox.tl, fbox.tr, fbox.bl, fbox.br):
                        q = corner * fm * ctm * to_page
                        bb = pymupdf.Rect(q, q) if bb is None else bb | q
                    if clear_rects and any((r + (-0.5, -0.5, 0.5, 0.5)).contains(bb) for r in clear_rects):
                        cuts.append((s_, e))
                        removed["forms"] += 1
                    elif (fx not in done and uses.get(fx, 0) == 1 and not in_guide and form_layer(fx) not in GUIDE_LAYERS
                          and any(bb.intersects(r) for r in text_rects + clear_rects)):
                        done.add(fx)
                        process(fx, fm * ctm, by_invoker.get(fx, {}), fx)
            if in_guide:
                if op in PATH_PAINT:
                    path_start, path_pts = None, []
                continue
            if op in TEXT_SHOW:
                pt = pymupdf.Point(0, 0) * tm * ctm * to_page
                if any((r + (-1, -1, 1, 1)).contains(pt) for r in text_rects + clear_rects):
                    cuts.append((s_, e))
                    removed["text"] += 1
            elif op in PATH_CONSTRUCT:
                if path_start is None:
                    path_start = s_
                for k in range(0, len(nums) - (len(nums) % 2), 2):
                    if op == b"re" and k == 0 and len(nums) == 4:
                        x, y, w, h = nums
                        for px, py in ((x, y), (x + w, y + h)):
                            path_pts.append(pymupdf.Point(px, py) * ctm * to_page)
                        break
                    path_pts.append(pymupdf.Point(nums[k], nums[k + 1]) * ctm * to_page)
            elif op in PATH_PAINT or op in (b"W", b"W*"):
                if op in (b"W", b"W*"):
                    path_start, path_pts = None, []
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
            for a, b in sorted(cuts):
                if a < last:
                    continue
                out.append(data[last:a])
                out.append(b" ")
                last = b
            out.append(data[last:])
            doc.update_stream(xref, b"".join(out))

    for xref in page.get_contents():
        process(xref, pymupdf.Matrix(1, 0, 0, 1, 0, 0), by_invoker.get(0, {}), page.xref)
    return removed
