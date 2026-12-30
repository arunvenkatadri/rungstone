"""
rung_page_check.py - an independent reader for the what-changed visual page (rung_page.py).

It reads ONLY the emitted HTML and the drawn SVG (coordinates of rails, wires, element glyphs, boxes and text) and
rebuilds the logic a person would read from the picture: which elements are in series, which in parallel, what
each element is (from its glyph: contact, negated contact, coil, latch, unlatch, box) and what its operands are.
It never imports or calls Rungstone's layout, model or diff code. The rung text and the PLCopen XML are parsed
here with their own small parsers, so a mistake in Rungstone's reading is not repeated on both sides.

What it checks:
- picture logic == text logic (L5X rungs): the circuit drawn between the two rails, reduced to a series/parallel
  tree by its geometry alone, equals the tree parsed from the rung text, element by element, in order.
- picture wiring == XML wiring (PLCopen LD bodies): every wire drawn joins the same element pins that the XML's
  connections join, and every element is drawn with the glyph and label the XML gives it.
- geometry: both rails present, no two element glyphs or boxes overlap, every wire end touches a pin, a junction
  or a rail, no text is outside its box or the viewBox, nothing is drawn outside the viewBox.
- marks: which elements carry a change mark, and of which kind (from the stroke colour drawn, cross-checked with
  the element's class).

Text widths are estimated at 0.6 em per character for the 11 px monospace font (6.6 px) and 1 em for wide
(East Asian) characters; the browser check measures the real widths.

Command line (Python 3.6+, standard library only):
  python3 -I tools/rung_page_check.py PAGE.html [--source FILE ...] [--json OUT]
"""

import argparse
import json
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET

SVG_NS = "{http://www.w3.org/2000/svg}"
TOL = 0.15          # coordinates are written with one decimal; a touch is within this
CHAR_W = 6.6        # 11 px monospace, 0.6 em
WIDE_W = 11.0       # a wide (East Asian) character, 1 em
FONT_ASCENT, FONT_DESCENT = 9.0, 3.0

# change-mark colours as a person sees them (stroke of the element)
MARK_COLOURS = {"#1a7f37": "added", "#cf222e": "removed", "#9a6700": "changed", "#8250df": "rewired",
                "#24292f": None}


# --------------------------------------------------------------------------
# Text measures
# --------------------------------------------------------------------------

def text_width(s):
    w = 0.0
    for ch in s or "":
        if unicodedata.combining(ch):
            continue
        w += WIDE_W if unicodedata.east_asian_width(ch) in ("W", "F") else CHAR_W
    return w


def text_box(t):
    """(x1, y1, x2, y2) of an SVG <text> element, from its anchor and an estimated width."""
    x, y = float(t.get("x")), float(t.get("y"))
    s = t.text or ""
    w = text_width(s)
    a = t.get("text-anchor") or "start"
    x1 = x - w / 2 if a == "middle" else (x - w if a == "end" else x)
    return (x1, y - FONT_ASCENT, x1 + w, y + FONT_DESCENT)


def overlap(a, b, slack=0.5):
    return a[0] < b[2] - slack and b[0] < a[2] - slack and a[1] < b[3] - slack and b[1] < a[3] - slack


def inside(a, b, slack=0.5):
    return a[0] >= b[0] - slack and a[1] >= b[1] - slack and a[2] <= b[2] + slack and a[3] <= b[3] + slack


# --------------------------------------------------------------------------
# SVG path reading
# --------------------------------------------------------------------------

_PATH_TOK = re.compile(r"[MHVLQZmhvlqz]|-?\d+(?:\.\d+)?(?:e-?\d+)?")


def path_subpaths(d):
    """A path's subpaths as lists of drawing steps: ("L", (x1, y1), (x2, y2)) straight, ("Q", start, end) curve."""
    toks = _PATH_TOK.findall(d or "")
    i, cmd, cur, start = 0, None, None, None
    subs, sub = [], None
    while i < len(toks):
        t = toks[i]
        if t.isalpha():
            cmd = t
            i += 1
            if t in "Zz" and sub is not None and cur is not None:
                sub.append(("L", cur, start))
                cur = start
            continue

        def num(k):
            return float(toks[i + k])
        if cmd == "M":
            cur = start = (num(0), num(1))
            sub = []
            subs.append(sub)
            i += 2
            cmd = "L"
        elif cmd == "L":
            p = (num(0), num(1))
            sub.append(("L", cur, p))
            cur = p
            i += 2
        elif cmd == "H":
            p = (num(0), cur[1])
            sub.append(("L", cur, p))
            cur = p
            i += 1
        elif cmd == "V":
            p = (cur[0], num(0))
            sub.append(("L", cur, p))
            cur = p
            i += 1
        elif cmd == "Q":
            p = (num(2), num(3))
            sub.append(("Q", cur, p, (num(0), num(1))))
            cur = p
            i += 4
        else:
            raise ValueError("path command %r not read" % cmd)
    return [s for s in subs if s]


def path_points(d):
    pts = []
    for sub in path_subpaths(d):
        for st in sub:
            pts += [st[1], st[2]] + ([st[3]] if st[0] == "Q" else [])
    return pts


def sub_ends(sub):
    return sub[0][1], sub[-1][2]


def is_h(sub):
    return all(s[0] == "L" and abs(s[1][1] - s[2][1]) < 1e-6 for s in sub)


def is_v(sub):
    return all(s[0] == "L" and abs(s[1][0] - s[2][0]) < 1e-6 for s in sub)


# --------------------------------------------------------------------------
# The page: drawn networks
# --------------------------------------------------------------------------

_CARD = re.compile(r'<div class="panel net"><div class="phead">(.*?)</div>(.*?)(?=<div class="panel net">|<h3>|<h2 )',
                   re.S)
_H3 = re.compile(r"<h3>(.*?) <span class=\"mono\">\(([^,]*), ([^)]*)\)</span></h3>", re.S)
_SVG = re.compile(r"<svg\b.*?</svg>", re.S)
_TAG = re.compile(r"<[^>]+>")


def unescape(s):
    import html
    return html.unescape(s)


def page_cards(page):
    """Every network card on the page: routine, heading, status, the before and after SVG (or None) and the
    rung texts it quotes, in page order."""
    heads = [(m.start(), unescape(m.group(1)), m.group(2), m.group(3)) for m in _H3.finditer(page)]
    cards = []
    for m in _CARD.finditer(page):
        routine = lang = fmt = None
        for pos, r, l, f in heads:
            if pos < m.start():
                routine, lang, fmt = r, l, f
        head = m.group(1)
        body = m.group(2)
        badge = re.search(r'<span class="badge b-([a-z]+)">', head)
        title = unescape(_TAG.sub("", head.split("<span", 1)[0])).strip()
        sides = {}
        for side in ("Before", "After"):
            k = body.find('<div class="lab">%s:' % side)
            if k < 0:
                sides[side] = None
                continue
            nxt = body.find('<div class="lab">', k + 10)
            chunk = body[k:nxt if nxt > 0 else len(body)]
            sv = _SVG.search(chunk)
            sides[side] = sv.group(0) if sv else None
        texts = dict((w, unescape(t)) for w, t in re.findall(r"<div>Rung text (before|after): <code>(.*?)</code></div>",
                                                            body, re.S))
        fallback = re.search(r'<div class="fallback"><b>Not drawn, shown as text:</b>(.*?)</div>', body, re.S)
        changes = [unescape(x) for x in re.findall(r"<li>(.*?)</li>",
                                                    (re.search(r'<ul class="changes">(.*?)</ul>', body, re.S)
                                                     or re.match("", "")).group(0) or "")]
        num = re.search(r"(?:Rung|[A-Z][a-z]+) (\S+)(?: \(was (\S+)\))?", title)
        cards.append({"routine": routine, "language": lang, "format": fmt, "title": title,
                      "number": num.group(1) if num else None, "was": num.group(2) if num else None,
                      "status": badge.group(1) if badge else None, "before": sides["Before"], "after": sides["After"],
                      "texts": texts, "fallback": unescape(_TAG.sub("", fallback.group(1))).strip() if fallback else None,
                      "changes": changes, "html": m.group(0)})
    return cards


# --------------------------------------------------------------------------
# Logix rung text: an independent parser
# --------------------------------------------------------------------------

def rung_text_tree(text):
    """The rung text as ("S", [items]) with items ("E", MNEMONIC, [args]) or ("P", [legs]); raises ValueError.
    The keyword branch form BST ... NXB ... BND (no parentheses) is read as [ ... , ... ]."""
    s = text or ""
    if re.search(r"\b(BST|NXB|BND)\b(?!\s*\()", s):
        out, depth, i = [], 0, 0
        for m in re.finditer(r"\b(BST|NXB|BND)\b(?!\s*\()|\(|\)", s):
            if m.group(0) == "(":
                depth += 1
            elif m.group(0) == ")":
                depth -= 1
            elif depth == 0:
                out.append(s[i:m.start()] + {"BST": "[", "NXB": ",", "BND": "]"}[m.group(1)])
                i = m.end()
        s = "".join(out) + s[i:]
    i = [0]
    n = len(s)

    def ws():
        while i[0] < n and s[i[0]] in " \t\r\n":
            i[0] += 1

    def args():
        # at "(": read to the matching ")", splitting at top-level commas
        assert s[i[0]] == "("
        i[0] += 1
        depth, out, cur, q = 0, [], [], None
        while i[0] < n:
            c = s[i[0]]
            if q:
                cur.append(c)
                if c == q:
                    q = None
            elif c in "'\"":
                q = c
                cur.append(c)
            elif c in "([":
                depth += 1
                cur.append(c)
            elif c in ")]":
                if depth == 0 and c == ")":
                    i[0] += 1
                    out.append("".join(cur))
                    if out == [""]:
                        return []
                    return out
                depth -= 1
                cur.append(c)
            elif c == "," and depth == 0:
                out.append("".join(cur))
                cur = []
            else:
                cur.append(c)
            i[0] += 1
        raise ValueError("operand list not closed")

    def seq(stops, depth=0):
        if depth > 100:
            raise ValueError("branches nested more than 100 deep")
        items = []
        while True:
            ws()
            if i[0] >= n:
                return items
            c = s[i[0]]
            if c in stops or c == ";":
                return items
            if c == "[":
                i[0] += 1
                legs = []
                while True:
                    legs.append(("S", seq(",]", depth + 1)))
                    ws()
                    if i[0] >= n:
                        raise ValueError("branch not closed")
                    c2 = s[i[0]]
                    i[0] += 1
                    if c2 == "]":
                        break
                    if c2 != ",":
                        raise ValueError("unexpected %r" % c2)
                items.append(("P", legs))
                continue
            if c in ",]":
                raise ValueError("unexpected %r" % c)
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", s[i[0]:])
            if not m:
                raise ValueError("unexpected %r at %d" % (c, i[0]))
            i[0] += m.end()
            ws()
            a = args() if i[0] < n and s[i[0]] == "(" else []
            items.append(("E", m.group(0), a))
    tree = ("S", seq(""))
    ws()
    if i[0] < n and s[i[0]] != ";":
        raise ValueError("unexpected %r" % s[i[0]])
    return tree


def norm_arg(a):
    return " ".join((a or "").split())


def canon(t):
    """A series/parallel tree in canonical form: nested series flattened, empty series as a plain wire, one-item
    series as the item, nested parallels flattened (leg order kept)."""
    if t[0] == "E":
        return ("E", t[1], tuple(norm_arg(a) for a in t[2]))
    if t[0] == "W":
        return ("W",)
    if t[0] == "S":
        items = []
        for x in t[1]:
            c = canon(x)
            if c[0] == "S":
                items += list(c[1])
            elif c[0] != "W":
                items.append(c)
        if not items:
            return ("W",)
        if len(items) == 1:
            return items[0]
        return ("S", tuple(items))
    if t[0] == "P":
        legs = []
        for x in t[1]:
            c = canon(x)
            if c[0] == "P":
                legs += list(c[1])
            else:
                legs.append(c)
        if len(legs) == 1:
            return legs[0]
        return ("P", tuple(legs))
    raise ValueError(t)


def unordered(t):
    """The same tree with parallel legs sorted: equal when the logic is the same up to leg order."""
    if t[0] == "S":
        return ("S", tuple(unordered(x) for x in t[1]))
    if t[0] == "P":
        return ("P", tuple(sorted((unordered(x) for x in t[1]), key=repr)))
    return t


def elements(t):
    if t[0] == "E":
        return [t]
    if t[0] in ("S", "P"):
        return [e for x in t[1] for e in elements(x)]
    return []


def show(t):
    if t[0] == "E":
        return "%s(%s)" % (t[1], ",".join(t[2]))
    if t[0] == "W":
        return "-"
    if t[0] == "S":
        return " ".join(show(x) for x in t[1])
    return "[" + ",".join(show(x) for x in t[1]) + "]"


# --------------------------------------------------------------------------
# Reading a drawn Logix rung back from its SVG
# --------------------------------------------------------------------------

class UF(object):
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.p[b] = a


def pt(p):
    return (round(p[0], 1), round(p[1], 1))


def svg_root(svg):
    return ET.fromstring(svg)


def colour_status(c):
    return MARK_COLOURS.get((c or "").lower(), "unknown colour %s" % c)


def read_element(g, split_wraps=False):
    """One drawn element (an <g class="el ...">) read from its glyph: kind, mnemonic, operands, pins, box, mark."""
    paths = [(p.get("d"), p.get("stroke"), p.get("stroke-width")) for p in g.iter(SVG_NS + "path")]
    rects = list(g.iter(SVG_NS + "rect"))
    texts = list(g.iter(SVG_NS + "text"))
    cls = (g.get("class") or "").split()
    title = g.find(SVG_NS + "title")
    el = {"class": cls, "title": title.text if title is not None else None, "problems": []}
    box = [r for r in rects if r.get("rx") == "2"]
    dashed = [r for r in rects if r.get("stroke-dasharray")]
    strokes = set(p[1] for p in paths if p[1]) | set(r.get("stroke") for r in box if r.get("stroke"))
    strokes |= set(t.get("fill") for t in texts if t.get("fill"))
    el["colours"] = sorted(strokes)
    marks = set(colour_status(c) for c in strokes)
    el["mark"] = marks.pop() if len(marks) == 1 else ("mixed: %s" % sorted(map(str, marks)))
    el["highlight"] = bool(dashed) or any((r.get("stroke-width") or "") == "2.5" for r in box) or \
        any((p[2] or "") == "2.5" for p in paths)
    el["mark_box"] = None
    if dashed:
        r = dashed[0]
        x, y, w, h = (float(r.get(k)) for k in ("x", "y", "width", "height"))
        el["mark_box"] = (x, y, x + w, y + h)
    if box:
        r = box[0]
        x, y, w, h = (float(r.get(k)) for k in ("x", "y", "width", "height"))
        el["kind"] = "box"
        el["box"] = (x, y, x + w, y + h)
        bold = [t for t in texts if t.get("font-weight") == "bold"]
        el["mnemonic"] = bold[0].text if bold else None
        rows = {}
        for t in texts:
            if t in bold:
                continue
            rows.setdefault(round(float(t.get("y")), 1), []).append(t)
        ops = []
        lab_x = x + 5
        for y in sorted(rows):
            ts = sorted(rows[y], key=lambda t: float(t.get("x")))
            label = ""
            if len(ts) == 2:
                label, value = ts[0].text or "", ts[1].text or ""
            elif len(ts) == 1:
                value = ts[0].text or ""
                if abs(float(ts[0].get("x")) - lab_x) > TOL and not ops:
                    pass
            else:
                el["problems"].append("a row with %d texts" % len(ts))
                value = " ".join(t.text or "" for t in ts)
            ops.append([label, value])
        # operands: a labelled row starts one; an unlabelled row continues the previous one when that one filled
        # its whole row (40 characters), else it starts a new one
        operands = []
        for label, value in ops:
            if operands and not label and len(operands[-1][1].split("\n")[-1]) == 40 and not split_wraps:
                operands[-1][1] += "\n" + value
            else:
                operands.append([label, value])
        el["rows"] = ops
        el["operands"] = [v.replace("\n", "") for _, v in operands]
        el["labels"] = [l for l, _ in operands]
        stubs = [s for d, _, _ in paths for s in path_subpaths(d) if is_h(s)]
        ly = None
        if stubs:
            ends = [p for s in stubs for p in sub_ends(s)]
            el["pins"] = (min(ends), max(ends))
            ly = el["pins"][0][1]
        else:
            el["pins"] = None
            el["problems"].append("box with no lead wires")
        el["texts"] = [(t.text or "", text_box(t)) for t in texts]
        el["glyph_box"] = el["box"]
        return el
    # contact or coil, from its strokes
    subs = [s for d, _, _ in paths for s in path_subpaths(d)]
    curves = [s for s in subs if any(st[0] == "Q" for st in s)]
    bars = [s for s in subs if is_v(s) and len(s) == 1]
    diag = [s for s in subs if all(st[0] == "L" for st in s) and not is_h(s) and not is_v(s)]
    leads = [s for s in subs if is_h(s)]
    if not leads:
        el["kind"] = "?"
        el["problems"].append("element with no lead wires")
        el["pins"] = None
        return el
    ends = [p for s in leads for p in sub_ends(s)]
    left, right = min(ends), max(ends)
    el["pins"] = (left, right)
    ly = left[1]
    inner = [(t.text or "", float(t.get("y")), t) for t in texts]
    label = [t for t in inner if t[1] < ly - 3]
    letter = [t for t in inner if t[1] >= ly - 3]
    if curves and not bars:
        el["kind"] = "coil"
        lt = letter[0][0] if letter else ""
        el["mnemonic"] = {"": "OTE", "L": "OTL", "U": "OTU"}.get(lt, "coil marked %r" % lt)
    elif len(bars) == 2 and not curves:
        el["kind"] = "contact"
        el["mnemonic"] = "XIO" if diag else "XIC"
        if letter:
            el["problems"].append("text inside a contact: %r" % letter[0][0])
    else:
        el["kind"] = "?"
        el["mnemonic"] = None
        el["problems"].append("glyph not read (%d bars, %d curves)" % (len(bars), len(curves)))
    if len(label) > 1:
        el["problems"].append("%d labels above one element" % len(label))
    el["operands"] = [label[0][0]] if label else []
    el["texts"] = [(t.text or "", text_box(t)) for t in texts]
    ys = [p[1] for s in subs for st in s for p in st[1:3]]
    el["glyph_box"] = (left[0], min(ys), right[0], max(ys))
    return el


def read_rll_svg(svg, split_wraps=False):
    """The rung read back from its drawing: {"tree", "elements", "geometry": [problems], "logic_problems": [...]}."""
    root = svg_root(svg)
    vb = [float(v) for v in root.get("viewBox").split()]
    W, H = float(root.get("width")), float(root.get("height"))
    geo, logic = [], []
    if (vb[2], vb[3]) != (W, H) or vb[:2] != [0, 0]:
        geo.append("viewBox %s differs from size %sx%s" % (vb, W, H))
    rails, wires_h, wires_v, els, loose_text = [], [], [], [], []
    for ch in root:
        tag = ch.tag.replace(SVG_NS, "")
        if tag == "rect":
            x, y, w, h = (float(ch.get(k)) for k in ("x", "y", "width", "height"))
            if (x, y, w, h) == (0, 0, W, H):
                continue
            if w <= 6 and h > w:
                rails.append((x, y, x + w, y + h))
            else:
                geo.append("unexpected rectangle at %s,%s" % (x, y))
        elif tag == "path":
            for s in path_subpaths(ch.get("d")):
                a, b = sub_ends(s)
                if pt(a) == pt(b):
                    continue          # a zero-length line (a one-leg branch) draws nothing
                if is_h(s):
                    wires_h.append(sub_ends(s))
                elif is_v(s):
                    wires_v.append(sub_ends(s))
                else:
                    geo.append("wire that is neither horizontal nor vertical")
        elif tag == "g":
            els.append(read_element(ch, split_wraps))
        elif tag == "text":
            loose_text.append(ch.text)
        elif tag != "title":
            geo.append("unexpected <%s>" % tag)
    if loose_text:
        geo.append("text outside any element: %r" % loose_text)
    rails.sort()
    if len(rails) != 2:
        geo.append("%d rails drawn (2 expected)" % len(rails))
        return {"tree": None, "elements": els, "geometry": geo, "logic_problems": ["rails not found"], "order": []}
    L, R = rails
    for e in els:
        logic += ["%s: %s" % (e.get("mnemonic"), p) for p in e["problems"]]

    # nodes: every wire end and pin; joined where they share a point, lie on a vertical line, or touch a rail
    uf = UF()
    ends = []
    for a, b in wires_h:
        ends += [("w", a), ("w", b)]
    for e in els:
        if e.get("pins"):
            ends += [("p", e["pins"][0]), ("p", e["pins"][1])]
    for _, p in ends:
        uf.find(pt(p))
    touched = dict((pt(p), 0) for _, p in ends)
    for k, p in ends:
        touched[pt(p)] += 1
    on_v = set()
    for (a, b) in wires_v:
        y1, y2 = min(a[1], b[1]), max(a[1], b[1])
        vid = ("v", pt(a), pt(b))
        hit = 0
        for _, p in ends:
            if abs(p[0] - a[0]) <= TOL and y1 - TOL <= p[1] <= y2 + TOL:
                uf.union(vid, pt(p))
                on_v.add(pt(p))
                hit += 1
        if hit < 2:
            geo.append("vertical line at x=%.1f joins %d wire(s)" % (a[0], hit))
    rail_gap = []
    for name, r in (("L", L), ("R", R)):
        for _, p in ends:
            if r[1] - TOL <= p[1] <= r[3] + TOL:
                if r[0] - TOL <= p[0] <= r[2] + TOL:
                    uf.union(name, pt(p))
                    on_v.add(pt(p))
                elif (name == "L" and r[2] < p[0] <= r[2] + 3.0) or (name == "R" and r[0] - 3.0 <= p[0] < r[0]):
                    rail_gap.append((name, round(abs(p[0] - (r[2] if name == "L" else r[0])), 1)))
                    uf.union(name, pt(p))
                    on_v.add(pt(p))
    for name, gap in sorted(set(rail_gap)):
        geo.append("the rung wire ends %.1f px short of the %s rail" % (gap, "left" if name == "L" else "right"))
    for p, c in touched.items():
        if c < 2 and p not in on_v:
            geo.append("a wire end at %.1f,%.1f touches nothing" % p)

    # edges: elements and plain wires between nodes
    edges = []
    for a, b in wires_h:
        edges.append([uf.find(pt(a)), uf.find(pt(b)), ("W",), (min(a[0], b[0]), a[1])])
    for idx, e in enumerate(els):
        if not e.get("pins"):
            continue
        a, b = e["pins"]
        item = ("E", e.get("mnemonic") or "?", tuple(e.get("operands") or ()), idx)
        edges.append([uf.find(pt(a)), uf.find(pt(b)), item, (a[0], a[1])])
    nL, nR = uf.find("L"), uf.find("R")
    if nL == nR:
        logic.append("the two rails are joined by a plain wire")
    tree = sp_reduce(edges, nL, nR, logic)
    order = [t[3] for t in elements(tree)] if tree else []
    # geometry: overlaps and text placement
    boxes = [(e.get("mnemonic"), e["glyph_box"]) for e in els if e.get("glyph_box")]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            if overlap(boxes[i][1], boxes[j][1]):
                geo.append("elements %s and %s overlap" % (boxes[i][0], boxes[j][0]))
    alltext = []
    for e in els:
        for t, tb in e.get("texts", []):
            alltext.append((t, tb, e))
            if not inside(tb, (0, 0, W, H)):
                geo.append("text %r is outside the drawing (%.0f..%.0f of %.0f)" % (t, tb[0], tb[2], W))
            if e.get("kind") == "box" and not inside(tb, e["box"]):
                geo.append("text %r sticks out of its %s box" % (t, e.get("mnemonic")))
        for (t, tb, o) in alltext:
            pass
    for i in range(len(alltext)):
        for j in range(i + 1, len(alltext)):
            if overlap(alltext[i][1], alltext[j][1], slack=1.0):
                geo.append("texts %r and %r overlap" % (alltext[i][0], alltext[j][0]))
    for t, tb, e in alltext:
        for o in els:
            if o is e or not o.get("glyph_box"):
                continue
            if overlap(tb, o["glyph_box"], slack=1.0):
                geo.append("text %r of %s runs into element %s" % (t, e.get("mnemonic"), o.get("mnemonic")))
    for ch in root.iter():
        for p in path_points(ch.get("d")) if ch.tag == SVG_NS + "path" else []:
            if not (-TOL <= p[0] <= W + TOL and -TOL <= p[1] <= H + TOL):
                geo.append("a line is drawn outside the drawing at %.1f,%.1f" % p)
                break
    for r in rails + [e["box"] for e in els if e.get("box")]:
        if not inside(r, (0, 0, W, H)):
            geo.append("a rail or box is drawn outside the drawing")
    return {"tree": canon(tree) if tree else None, "elements": els, "geometry": geo, "logic_problems": logic,
            "order": order}


def sp_reduce(edges, L, R, problems):
    """Series/parallel reduction of the drawn circuit between the rails; returns a tree or None. Each edge is
    [node, node, tree, (x, y)]; series items are kept in x order and parallel legs in y order."""
    def mk(kind, parts):
        items = []
        for t, pos in parts:
            if t[0] == kind:
                items += list(t[2])
            else:
                items.append((t, pos))
        items.sort(key=lambda p: p[1][0] if kind == "S" else p[1][1])
        pos = (min(p[1][0] for p in parts), min(p[1][1] for p in parts))
        return (kind, None, items), pos

    def plain(t):
        if t[0] in ("S", "P"):
            return (t[0], [plain(x[0]) for x in t[2]])
        return t
    edges = [list(e) for e in edges]
    for e in [e for e in edges if e[0] == e[1]]:
        if e[2][0] != "W":
            problems.append("%s has both ends on one node (shorted)" % show(canon(plain(e[2]))))
        edges.remove(e)
    changed = True
    while changed and len(edges) > 1:
        changed = False
        deg = {}
        for e in edges:
            for v in (e[0], e[1]):
                deg[v] = deg.get(v, 0) + 1
        for v, d in deg.items():
            if d == 1 and v not in (L, R):
                e = next(x for x in edges if v in (x[0], x[1]))
                problems.append("a dead-end leg: %s goes nowhere" % show(canon(plain(e[2]))))
                edges.remove(e)
                changed = True
                break
        if changed:
            continue
        seen = {}
        for e in edges:
            k = frozenset((e[0], e[1]))
            if k in seen:
                o = seen[k]
                t, pos = mk("P", [(o[2], o[3]), (e[2], e[3])])
                edges.remove(o)
                edges.remove(e)
                edges.append([o[0], o[1], t, pos])
                changed = True
                break
            seen[k] = e
        if changed:
            continue
        for v, d in deg.items():
            if d == 2 and v not in (L, R):
                a, b = [x for x in edges if v in (x[0], x[1])]
                if a[0] == a[1] or b[0] == b[1]:
                    continue
                o1 = a[1] if a[0] == v else a[0]
                o2 = b[1] if b[0] == v else b[0]
                t, pos = mk("S", [(a[2], a[3]), (b[2], b[3])])
                edges.remove(a)
                edges.remove(b)
                edges.append([o1, o2, t, pos])
                changed = True
                break
    if len(edges) == 1 and set((edges[0][0], edges[0][1])) == set((L, R)):
        return plain(edges[0][2])
    if len(edges) >= 2 and all(set((e[0], e[1])) == set((L, R)) for e in edges):
        t, _ = mk("P", [(e[2], e[3]) for e in edges])
        return plain(t)
    problems.append("the drawing does not reduce to one series/parallel circuit between the rails (%d parts left)"
                    % len(edges))
    return None


def compare_rll(svg, text):
    """(ok, detail) for one drawn rung against its rung text."""
    got = read_rll_svg(svg)
    try:
        want = canon(rung_text_tree(text))
    except ValueError as ex:
        return {"ok": False, "kind": "text not parsed", "detail": str(ex), "geometry": got["geometry"]}
    pic = got["tree"]
    res = {"geometry": got["geometry"], "logic_problems": got["logic_problems"], "elements": got["elements"]}
    if pic is None:
        res.update(ok=False, kind="picture not read", detail="; ".join(got["logic_problems"]))
        return res
    if pic == want:
        res.update(ok=True, kind="same")
        return res
    if casefold_tree(pic) == casefold_tree(want):
        res.update(ok=True, kind="same, letter case differs", detail="picture %s | text %s" % (show(pic), show(want)))
        return res
    if unordered(pic) == unordered(want):
        res.update(ok=False, kind="same logic, branch legs in another order", detail="picture %s | text %s" % (
            show(pic), show(want)))
        return res
    alt = read_rll_svg(svg, split_wraps=True)["tree"]
    if alt is not None and (alt == want or casefold_tree(alt) == casefold_tree(want)):
        res.update(ok=False, kind="picture ambiguous: a 40-character operand row then an unlabelled row",
                   detail="read as one wrapped operand: %s | text %s" % (show(pic), show(want)))
        return res
    pe, we = elements(pic), elements(want)
    if len(pe) == len(we) and all(a[1].upper() == b[1].upper() and "".join(a[2]) == "".join(b[2]) for a, b in zip(pe, we)) \
            and unordered(strip_args(pic)) == unordered(strip_args(want)):
        res.update(ok=False, kind="picture ambiguous: a 40-character operand row then an unlabelled row",
                   detail="the rows read as other operand boundaries: %s | text %s" % (show(pic), show(want)))
        return res
    if [(e[1]) for e in pe] == [(e[1]) for e in we] and [e[2] for e in pe] != [e[2] for e in we]:
        kind = "operands differ"
    elif len(pe) != len(we):
        kind = "element count differs (%d drawn, %d in text)" % (len(pe), len(we))
    else:
        kind = "structure or instructions differ"
    res.update(ok=False, kind=kind, detail="picture %s | text %s" % (show(pic), show(want)))
    return res


def strip_args(t):
    if t[0] == "E":
        return ("E", t[1].upper(), ())
    if t[0] in ("S", "P"):
        return (t[0], tuple(strip_args(x) for x in t[1]))
    return t


def casefold_tree(t):
    if t[0] == "E":
        return ("E", t[1].upper(), tuple(a.upper() for a in t[2]))
    if t[0] in ("S", "P"):
        return (t[0], tuple(casefold_tree(x) for x in t[1]))
    return t


# --------------------------------------------------------------------------
# Source files: L5X rungs and PLCopen LD bodies, parsed here
# --------------------------------------------------------------------------

def l5x_rungs(path):
    """{(container/routine, rung number): (text, comment)} for every RLL rung of an L5X file."""
    out = {}
    root = ET.parse(path).getroot()
    for parent in root.iter():
        tag = parent.tag
        if tag not in ("Program", "AddOnInstructionDefinition"):
            continue
        rs = parent.find("Routines")
        if rs is None:
            continue
        for r in rs.findall("Routine"):
            if r.get("Type") != "RLL":
                continue
            content = r.find("RLLContent")
            if content is None:
                continue
            for rung in content.findall("Rung"):
                t = rung.find("Text")
                c = rung.find("Comment")
                owner = parent.get("Name") if tag == "Program" else "AOI:%s" % parent.get("Name")
                out[("%s/%s" % (owner, r.get("Name")), rung.get("Number"))] = (
                    (t.text or "") if t is not None else "", (c.text or "") if c is not None else "")
    return out


def check_page_rll(page, sources, before_sources=None):
    """Every drawn L5X rung on the page checked against the rung text in the source files: `sources` for the
    after side, `before_sources` (default: the same) for the before side. Where a rung is not found in a source,
    the text the page quotes is used and from_source is False. Returns a list of result dicts."""
    def load(files):
        got = {}
        for f in files:
            try:
                got.update(l5x_rungs(f))
            except (ET.ParseError, OSError):
                pass
        return got
    after = load(sources)
    before = after if before_sources is None else load(before_sources)
    results = []
    for c in page_cards(page):
        if c["format"] is None or "rockwell-l5x" not in c["format"] or c["language"] != "RLL":
            continue
        for side in ("before", "after"):
            svg = c[side]
            if not svg:
                continue
            num = (c["was"] or c["number"]) if side == "before" else c["number"]
            quoted = c["texts"].get(side)
            src = (before if side == "before" else after).get((c["routine"], num))
            text = src[0] if src else quoted
            r = compare_rll(svg, text)
            r.update(routine=c["routine"], rung=num, side=side, text=text, from_source=bool(src),
                     quoted_matches=(quoted is None or src is None or norm_arg(quoted) == norm_arg(src[0])))
            r["marks"] = [(e.get("mnemonic"), tuple(e.get("operands") or ()), e["mark"], e["highlight"],
                           [x for x in e["class"] if x != "el"]) for e in r.pop("elements", [])]
            results.append(r)
    return results


# --------------------------------------------------------------------------
# PLCopen LD: reading the drawn body back, and the XML, independently
# --------------------------------------------------------------------------

def strip_ns(tag):
    return tag.split("}", 1)[-1]


def read_ld_element(g):
    """One drawn PLCopen element from its glyph: kind, label, flags, pins [(name, side, (x, y))], box."""
    paths = [p for p in g.iter(SVG_NS + "path")]
    rects = list(g.iter(SVG_NS + "rect"))
    texts = [t for t in g.iter(SVG_NS + "text")]
    el = {"problems": [], "class": (g.get("class") or "").split()}
    strokes = set(p.get("stroke") for p in paths if p.get("stroke")) | set(
        r.get("stroke") for r in rects if r.get("stroke")) | set(t.get("fill") for t in texts if t.get("fill"))
    strokes |= set(r.get("fill") for r in rects if r.get("width") == "4")
    marks = set(colour_status(c) for c in strokes)
    el["mark"] = marks.pop() if len(marks) == 1 else "mixed: %s" % sorted(map(str, marks))
    el["texts"] = [(t.text or "", text_box(t)) for t in texts]
    solid = [r for r in rects if not r.get("stroke-dasharray")]
    dashed = [r for r in rects if r.get("stroke-dasharray")]
    subs = [sb for p in paths for sb in path_subpaths(p.get("d"))]

    def rb(r):
        x, y, w, h = (float(r.get(k)) for k in ("x", "y", "width", "height"))
        return (x, y, x + w, y + h)
    if len(solid) == 1 and solid[0].get("width") == "4" and not texts and not subs:
        b = rb(solid[0])
        el.update(kind="rail", label="", box=b, glyph_box=b, pins=[])
        return el
    if dashed and dashed[0].get("fill") == "#f6f8fa" and not subs:
        b = rb(dashed[0])
        el.update(kind="comment", label=" ".join(t[0] for t in el["texts"]), box=b, glyph_box=b, pins=[])
        return el
    if solid and not subs:
        b = rb(solid[0])
        bold = [t for t in texts if t.get("font-weight") == "bold"]
        if bold:
            above = [t for t in texts if float(t.get("y")) < b[1]]
            el.update(kind="block", label=bold[0].text or "", instance=above[0].text if above else "", box=b,
                      glyph_box=b)
            pins = []
            for t in texts:
                if t in bold or t in above:
                    continue
                y = float(t.get("y")) - 4
                name = t.text or ""
                neg = name.startswith("NOT ")
                edge = re.search(r" \((rising|falling)\)$", name)
                core = name[4:] if neg else name
                core = core[:edge.start() - (4 if neg else 0)] if edge else core
                side = "in" if t.get("text-anchor") == "start" else "out"
                pins.append({"name": core, "side": side, "at": (b[0] if side == "in" else b[2], y), "negated": neg,
                             "edge": edge.group(1) if edge else None, "label_box": text_box(t)})
            el["pins"] = pins
            return el
        rx = solid[0].get("rx")
        label = texts[0].text if texts else ""
        if rx != "8":
            if label.startswith("JMP "):
                el["jump"], label = True, label[4:]
            elif label.endswith(":"):
                label = label[:-1]
            elif label == "RETURN":
                label = ""
        el.update(kind="var" if rx == "8" else "other", label=label or "", box=b, glyph_box=b)
        el["pins"] = [{"name": "in", "side": "in", "at": (b[0], None)}, {"name": "out", "side": "out", "at": (b[2], None)}]
        return el
    curves = [sb for sb in subs if any(st[0] == "Q" for st in sb)]
    bars = [sb for sb in subs if is_v(sb) and len(sb) == 1]
    diag = [sb for sb in subs if all(st[0] == "L" for st in sb) and not is_h(sb) and not is_v(sb)]
    leads = [sb for sb in subs if is_h(sb)]
    if not leads:
        el.update(kind="?", label="", pins=[], box=None, glyph_box=None)
        el["problems"].append("element glyph not read")
        return el
    ends = [q for sb in leads for q in sub_ends(sb)]
    left, right = min(ends), max(ends)
    cy = left[1]
    above = [t for t in texts if float(t.get("y")) < cy - 3]
    inner = [t for t in texts if float(t.get("y")) >= cy - 3]
    letter = inner[0].text if inner else ""
    ys = [q[1] for sb in subs for st in sb for q in st[1:3]]
    el["glyph_box"] = (left[0], min(ys), right[0], max(ys))
    el["box"] = el["glyph_box"]
    el["label"] = above[0].text or "" if above else ""
    if curves and not bars:
        el["kind"] = "coil"
        el["flag"] = {"": None, "S": "set", "R": "reset", "/": "negated", "P": "rising", "N": "falling"}.get(
            letter, "unread %r" % letter)
    elif len(bars) == 2:
        el["kind"] = "contact"
        el["negated"] = bool(diag)
        el["flag"] = {"": None, "P": "rising", "N": "falling"}.get(letter, "unread %r" % letter)
    else:
        el["kind"] = "?"
        el["problems"].append("glyph not read")
    el["pins"] = [{"name": "in", "side": "in", "at": left}, {"name": "out", "side": "out", "at": right}]
    return el


def read_ld_svg(svg):
    root = svg_root(svg)
    W, H = float(root.get("width")), float(root.get("height"))
    els, wires, geo = [], [], []
    for ch in root:
        tag = strip_ns(ch.tag)
        if tag == "g":
            els.append(read_ld_element(ch))
        elif tag == "path":
            pts = path_points(ch.get("d"))
            title = ch.find(SVG_NS + "title")
            wires.append({"pts": pts, "mark": colour_status(ch.get("stroke")), "class": ch.get("class"),
                          "title": title.text if title is not None else None})
        elif tag == "rect" and (float(ch.get("width")), float(ch.get("height"))) == (W, H):
            continue
        else:
            geo.append("unexpected top-level <%s>" % tag)
    # every wire end to the element pin it touches (exactly, or the nearest within 6 px, reported)
    for w in wires:
        w["ends"] = []
        for q in (w["pts"][0], w["pts"][-1]) if w["pts"] else ():
            best = None
            for i, e in enumerate(els):
                for pn in pin_candidates(e, q):
                    if best is None or pn[0] < best[0]:
                        best = (pn[0], i, pn[1])
            if best is None or best[0] > 6.0:
                geo.append("a wire end at %.1f,%.1f touches no pin" % q)
                w["ends"].append(None)
            else:
                if best[0] > TOL + 0.05:
                    geo.append("a wire end at %.1f,%.1f misses the %s pin of %s %s by %.1f px" % (
                        q[0], q[1], best[2], els[best[1]]["kind"], els[best[1]].get("label"), best[0]))
                w["ends"].append((best[1], best[2]))
    # geometry
    glyphs = [(e["kind"], e.get("label"), e["glyph_box"]) for e in els if e.get("glyph_box") and e["kind"] != "comment"]
    for a in range(len(glyphs)):
        for b in range(a + 1, len(glyphs)):
            if overlap(glyphs[a][2], glyphs[b][2]):
                geo.append("%s %s and %s %s overlap" % (glyphs[a][0], glyphs[a][1], glyphs[b][0], glyphs[b][1]))
    tx = [(t, tb, e) for e in els for t, tb in e["texts"]]
    for t, tb, e in tx:
        if not inside(tb, (0, 0, W, H)):
            geo.append("text %r is outside the drawing" % t)
        if e["kind"] == "block" and tb[1] >= e["box"][1] - 0.5 and not inside(tb, e["box"]):
            geo.append("text %r sticks out of block %s" % (t, e.get("label")))
        if e["kind"] in ("var", "other", "comment") and not inside(tb, e["box"]):
            geo.append("text %r sticks out of its %s box" % (t, e["kind"]))
    for a in range(len(tx)):
        for b in range(a + 1, len(tx)):
            if overlap(tx[a][1], tx[b][1], slack=1.0):
                geo.append("texts %r and %r overlap" % (tx[a][0], tx[b][0]))
    for w in wires:
        for q in w["pts"]:
            if not (-TOL <= q[0] <= W + TOL and -TOL <= q[1] <= H + TOL):
                geo.append("a wire is drawn outside the drawing")
                break
    for e in els:
        if e.get("glyph_box") and not inside(e["glyph_box"], (0, 0, W, H)):
            geo.append("%s %s is drawn outside the drawing" % (e["kind"], e.get("label")))
    return {"elements": els, "wires": wires, "geometry": geo, "size": (W, H)}


def pin_candidates(e, q):
    """(distance, pin name) for each pin of element e that wire end q could meet."""
    out = []
    k = e["kind"]
    if k == "rail":
        b = e["box"]
        dx = 0 if b[0] - TOL <= q[0] <= b[2] + TOL else min(abs(q[0] - b[0]), abs(q[0] - b[2]))
        dy = 0 if b[1] - TOL <= q[1] <= b[3] + TOL else min(abs(q[1] - b[1]), abs(q[1] - b[3]))
        out.append((max(dx, dy), "rail"))
    elif k in ("var", "other"):
        b = e["box"]
        dy = 0 if b[1] - TOL <= q[1] <= b[3] + TOL else min(abs(q[1] - b[1]), abs(q[1] - b[3]))
        out.append((max(abs(q[0] - b[0]), dy), "in"))
        out.append((max(abs(q[0] - b[2]), dy), "out"))
    else:
        for p in e.get("pins", []):
            out.append((max(abs(q[0] - p["at"][0]), abs(q[1] - p["at"][1])), p["name"] if k == "block" else p["side"]
                        if k != "block" else p["name"]))
    return out


def plcopen_ld_bodies(path):
    """{pou name: {"elements": [...], "wires": [((id, pin), (id, pin)), ...]}} for every LD body, parsed here."""
    root = ET.parse(path).getroot()
    out = {}
    for pou in root.iter():
        if strip_ns(pou.tag) != "pou":
            continue
        for body in pou:
            if strip_ns(body.tag) != "body":
                continue
            for ld in body:
                if strip_ns(ld.tag) != "LD":
                    continue
                out[pou.get("name")] = ld_body(ld)
        for grp, item in (("actions", "action"), ("transitions", "transition")):
            g = _child(pou, grp)
            for a in _children(g, item) if g is not None else []:
                b = _child(a, "body")
                ld = _child(b, "LD") if b is not None else None
                if ld is not None:
                    out["%s/%s" % (pou.get("name"), a.get("name"))] = ld_body(ld)
    return out


def _child(e, name):
    for c in e:
        if strip_ns(c.tag) == name:
            return c
    return None


def _children(e, name):
    return [c for c in e if strip_ns(c.tag) == name]


def ld_body(ld):
    els, wires = [], []
    KIND = {"leftPowerRail": "rail", "rightPowerRail": "rail", "contact": "contact", "coil": "coil",
            "block": "block", "inVariable": "var", "outVariable": "var", "inOutVariable": "var", "comment": "comment"}
    outs = {}
    for e in ld:
        tag = strip_ns(e.tag)
        lid = e.get("localId")
        pos = _child(e, "position")
        x, y = (float(pos.get("x")), float(pos.get("y"))) if pos is not None else (None, None)
        w, h = float(e.get("width") or 0), float(e.get("height") or 0)
        el = {"id": lid, "tag": tag, "kind": KIND.get(tag, "other"), "x": x, "y": y, "w": w, "h": h}
        if tag in ("contact", "coil"):
            v = _child(e, "variable")
            el["label"] = (v.text or "").strip() if v is not None else ""
            el["negated"] = e.get("negated") == "true"
            el["edge"] = e.get("edge") if e.get("edge") in ("rising", "falling") else None
            el["storage"] = e.get("storage") if e.get("storage") in ("set", "reset") else None
            sinks = [("in", _child(e, "connectionPointIn"))]
        elif tag == "block":
            el["label"] = e.get("typeName") or ""
            el["instance"] = e.get("instanceName") or ""
            sinks = []
            ins = []
            for grp in ("inputVariables", "inOutVariables"):
                g = _child(e, grp)
                for v in _children(g, "variable") if g is not None else []:
                    sinks.append((v.get("formalParameter"), _child(v, "connectionPointIn")))
                    ins.append((v.get("formalParameter"), v.get("negated") == "true", v.get("edge")))
            g = _child(e, "outputVariables")
            el["outputs"] = [v.get("formalParameter") for v in _children(g, "variable")] if g is not None else []
            el["inputs"] = ins
        elif tag in ("inVariable", "outVariable", "inOutVariable"):
            ex = _child(e, "expression")
            el["label"] = (ex.text or "").strip() if ex is not None else ""
            el["negated"] = e.get("negated") == "true"
            sinks = [("in", _child(e, "connectionPointIn"))]
        elif tag == "rightPowerRail":
            el["label"] = ""
            sinks = [("rail", c) for c in _children(e, "connectionPointIn")]
        elif tag == "leftPowerRail":
            el["label"] = ""
            sinks = []
        elif tag == "comment":
            el["label"] = ""
            sinks = []
        else:
            el["label"] = e.get("name") or e.get("label") or ""
            if tag == "return":
                el["label"] = ""
            sinks = [("in", _child(e, "connectionPointIn"))]
        els.append(el)
        for pin, cp in sinks:
            if cp is None:
                continue
            for c in _children(cp, "connection"):
                wires.append(((c.get("refLocalId"), c.get("formalParameter")), (lid, pin)))
    return {"elements": els, "wires": wires}


def export_route_problems(path):
    """{pou: [problems]}: connections whose stored route does not start and end at the pin positions the same
    export gives (element position + relPosition). A drawing that follows the stored route then shows a wire
    ending away from its pin; that is the export's inconsistency, not the drawing's."""
    root = ET.parse(path).getroot()
    out = {}
    for pou in root.iter():
        if strip_ns(pou.tag) != "pou":
            continue
        for ld in pou.iter():
            if strip_ns(ld.tag) != "LD":
                continue
            pos, outs = {}, {}
            for e in ld:
                q = _child(e, "position")
                if q is None:
                    continue
                pos[e.get("localId")] = (float(q.get("x")), float(q.get("y")))
                for cpo in e.iter():
                    if strip_ns(cpo.tag) == "connectionPointOut":
                        rp = _child(cpo, "relPosition")
                        if rp is not None:
                            par = None
                            # the formalParameter is on the enclosing <variable> for blocks
                            for v in e.iter():
                                if cpo in list(v):
                                    par = v.get("formalParameter")
                            outs[(e.get("localId"), par)] = (float(rp.get("x")), float(rp.get("y")))
            probs = []
            for e in ld:
                lid = e.get("localId")
                if lid not in pos:
                    continue
                for cpi in e.iter():
                    if strip_ns(cpi.tag) != "connectionPointIn":
                        continue
                    rp = _child(cpi, "relPosition")
                    for c in _children(cpi, "connection"):
                        pts = [(float(q.get("x")), float(q.get("y"))) for q in _children(c, "position")]
                        if len(pts) < 2:
                            continue
                        if rp is not None:
                            want = (pos[lid][0] + float(rp.get("x")), pos[lid][1] + float(rp.get("y")))
                            if max(abs(want[0] - pts[0][0]), abs(want[1] - pts[0][1])) > 1:
                                probs.append("route to %s starts at %s, its pin is at %s" % (lid, pts[0], want))
                        src = c.get("refLocalId")
                        o = outs.get((src, c.get("formalParameter"))) or outs.get((src, None))
                        if o is not None and src in pos:
                            want = (pos[src][0] + o[0], pos[src][1] + o[1])
                            if max(abs(want[0] - pts[-1][0]), abs(want[1] - pts[-1][1])) > 1:
                                probs.append("route from %s ends at %s, its pin is at %s" % (src, pts[-1], want))
            out[pou.get("name")] = probs
    return out


def compare_ld(svg, body):
    """Picture wiring and glyphs against the XML body: a list of differences (empty when they agree)."""
    pic = read_ld_svg(svg)
    diffs = []
    xml_els = [e for e in body["elements"] if e["x"] is not None]
    by_id = dict((e["id"], e) for e in xml_els)

    def pkey(e):
        if e["kind"] in ("contact", "coil"):
            return (e["glyph_box"] and e["pins"][0]["at"][1], e["pins"][0]["at"][0])
        return (e["box"][1], e["box"][0])

    def xkey(e):
        if e["kind"] in ("contact", "coil"):
            return (e["y"] + (e["h"] or 20) / 2.0, e["x"])
        return (e["y"], e["x"])

    def label(e):
        return norm_arg(e.get("label") or "")
    groups_p, groups_x = {}, {}
    for i, e in enumerate(pic["elements"]):
        groups_p.setdefault((e["kind"], label(e) if e["kind"] != "comment" else ""), []).append(i)
    for e in xml_els:
        groups_x.setdefault((e["kind"], label(e) if e["kind"] != "comment" else ""), []).append(e)
    match = {}
    for k in dict.fromkeys(list(groups_p) + list(groups_x)):
        ps = sorted(groups_p.get(k, []), key=lambda i: pkey(pic["elements"][i]))
        xs = sorted(groups_x.get(k, []), key=xkey)
        if len(ps) != len(xs):
            diffs.append("%s %r: %d drawn, %d in the XML" % (k[0], k[1], len(ps), len(xs)))
        for i, e in zip(ps, xs):
            match[e["id"]] = i
            pe = pic["elements"][i]
            if e["kind"] == "contact":
                if pe.get("negated") != e["negated"]:
                    diffs.append("contact %s drawn %snegated" % (e["label"], "" if pe.get("negated") else "not "))
                if pe.get("flag") != e["edge"]:
                    diffs.append("contact %s drawn with %s, XML edge %s" % (e["label"], pe.get("flag"), e["edge"]))
            if e["kind"] == "coil":
                want = e["storage"] or ("negated" if e["negated"] else None) or e["edge"]
                if pe.get("flag") != want:
                    diffs.append("coil %s drawn as %s, XML %s" % (e["label"], pe.get("flag"), want))
            if e["kind"] == "block":
                if norm_arg(pe.get("instance")) != norm_arg(e["instance"]):
                    diffs.append("block %s instance drawn %r, XML %r" % (e["label"], pe.get("instance"), e["instance"]))
                pins_in = sorted(p["name"] for p in pe["pins"] if p["side"] == "in")
                pins_out = sorted(p["name"] for p in pe["pins"] if p["side"] == "out")
                want_in = sorted(n for n, _, _ in e["inputs"])
                if pins_in != want_in or pins_out != sorted(e["outputs"] + [n for n, _, _ in e["inputs"] if False]):
                    if not (set(want_in) <= set(pins_in + pins_out) and set(e["outputs"]) <= set(pins_out)):
                        diffs.append("block %s pins drawn %s / %s, XML %s / %s" % (e["label"], pins_in, pins_out,
                                                                                  want_in, e["outputs"]))
                drawn = dict((p["name"], p) for p in pe["pins"] if p["side"] == "in")
                for n, neg, edge in e["inputs"]:
                    p = drawn.get(n)
                    if p and (p["negated"] != neg or (p["edge"] or None) != (edge if edge in ("rising", "falling") else None)):
                        diffs.append("block %s pin %s drawn negated=%s edge=%s, XML negated=%s edge=%s" % (
                            e["label"], n, p["negated"], p["edge"], neg, edge))
    # wires, as unordered pin pairs on picture element indices
    def pic_pin(i, pin):
        e = pic["elements"][i]
        return (i, "rail" if e["kind"] == "rail" else pin)

    def xml_end(ref, pin, source):
        e = by_id.get(ref)
        if e is None or ref not in match:
            return None
        k = e["kind"]
        if k == "rail":
            return (match[ref], "rail")
        if k == "block":
            if source:
                outs = e.get("outputs") or []
                return (match[ref], pin or (outs[0] if len(outs) == 1 else "?"))
            return (match[ref], pin)
        if k == "var":
            return (match[ref], "out" if source else "in")
        return (match[ref], "out" if source else "in")
    got = sorted(tuple(sorted(w["ends"])) for w in pic["wires"] if None not in w["ends"])
    want = []
    for (sref, spin), (dref, dpin) in body["wires"]:
        a, b = xml_end(sref, spin, True), xml_end(dref, dpin, False)
        if a is None or b is None:
            diffs.append("XML connection %s.%s -> %s.%s has no drawn element" % (sref, spin, dref, dpin))
            continue
        want.append(tuple(sorted([a, b])))
    want.sort()
    if got != want:
        from collections import Counter
        g, w = Counter(got), Counter(want)
        name = lambda t: "%s %s.%s" % (pic["elements"][t[0]]["kind"], pic["elements"][t[0]].get("label"), t[1])
        for t in (g - w):
            diffs.append("drawn wire not in the XML: %s -- %s" % (name(t[0]), name(t[1])))
        for t in (w - g):
            diffs.append("XML connection not drawn: %s -- %s" % (name(t[0]), name(t[1])))
    return {"ok": not diffs, "diffs": diffs, "geometry": pic["geometry"], "picture": pic}


def check_page_ld(page, sources, before_sources=None):
    """Every drawn PLCopen LD body on the page checked against the XML: `sources` for the after side,
    `before_sources` for the before side (geometry only for a side without a source)."""
    def load(files):
        got = {}
        for f in files or []:
            try:
                got.update(plcopen_ld_bodies(f))
            except (ET.ParseError, OSError, ValueError):  # unreadable source: its bodies count as not parsed
                pass
        return got
    srcs = {"after": load(sources), "before": load(before_sources) if before_sources is not None else {}}
    results = []
    for c in page_cards(page):
        if c["format"] is None or "plcopen" not in c["format"] or c["language"] != "LD":
            continue
        for side in ("before", "after"):
            svg = c[side]
            if not svg:
                continue
            body = srcs[side].get(c["routine"])
            if body is None:
                pic = read_ld_svg(svg)
                results.append({"routine": c["routine"], "side": side, "ok": None, "diffs": [],
                                "geometry": pic["geometry"], "elements": len(pic["elements"]), "pic": pic})
                continue
            r = compare_ld(svg, body)
            results.append({"routine": c["routine"], "side": side, "ok": r["ok"], "diffs": r["diffs"],
                            "geometry": r["geometry"], "elements": len(r["picture"]["elements"]),
                            "wires": len(r["picture"]["wires"]), "pic": r["picture"]})
    return results


# --------------------------------------------------------------------------
# Known edits on real rungs, and what the page must mark
# --------------------------------------------------------------------------

EDIT_KINDS = ("remove", "add", "operand", "type", "add_branch", "remove_leg", "move", "reorder_legs", "comment", "none")
SWAP = {"XIC": "XIO", "XIO": "XIC", "OTE": "OTL", "OTL": "OTU", "OTU": "OTL"}


def serialize(t):
    """Rung text from a tree made by rung_text_tree (with or without edits)."""
    def item(x):
        if x[0] == "E":
            return "%s(%s)" % (x[1], ",".join(x[2]))
        return "[" + ",".join(seq(l[1]) for l in x[1]) + "]"

    def seq(items):
        return " ".join(item(x) for x in items)
    return seq(t[1]) + ";"


def _copy(t):
    if t[0] == "E":
        return ["E", t[1], list(t[2])]
    if t[0] == "S":
        return ["S", [_copy(x) for x in t[1]]]
    return ["P", [_copy(x) for x in t[1]]]


def _flat(t, out=None):
    """Element objects in text order."""
    out = [] if out is None else out
    if t[0] == "E":
        out.append(t)
    else:
        for x in t[1]:
            _flat(x, out)
    return out


def _seqs(t, out=None):
    """Every series list (the rung and each branch leg)."""
    out = [] if out is None else out
    if t[0] == "S":
        out.append(t)
    if t[0] in ("S", "P"):
        for x in t[1]:
            _seqs(x, out)
    return out


def _pars(t, out=None):
    out = [] if out is None else out
    if t[0] == "P":
        out.append(t)
    if t[0] in ("S", "P"):
        for x in t[1]:
            _pars(x, out)
    return out


def _parent(t, target):
    for s in _seqs(t):
        for i, x in enumerate(s[1]):
            if x is target:
                return s, i
    return None, None


def make_edit(tree, kind, rng):
    """(edited tree or None when the edit does not apply, expectation). The expectation names, by element index
    in text order, which elements must carry a mark on each side and of which kinds."""
    t = _copy(tree)
    els = _flat(t)
    exp = {"before": {}, "after": {}, "visible": kind not in ("none",), "marks": kind not in (
        "reorder_legs", "comment", "none")}
    NEW = ["E", "XIC", ["RS_Added_Tag"]]
    if kind == "none":
        return t, exp
    if kind == "comment":
        return t, exp
    if kind == "remove":
        if len(els) < 2:
            return None, exp
        k = rng.randrange(len(els))
        s, i = _parent(t, els[k])
        del s[1][i]
        exp["before"][k] = {"removed"}
        return t, exp
    if kind == "add":
        seqs = _seqs(t)
        s = rng.choice(seqs)
        s[1].insert(rng.randrange(len(s[1]) + 1), NEW)
        exp["after"][[id(x) for x in _flat(t)].index(id(NEW))] = {"added"}
        return t, exp
    if kind == "operand":
        cand = [k for k, e in enumerate(els) if e[2] and e[2][0].strip() and not e[2][0].strip().startswith("?")]
        if not cand:
            return None, exp
        k = rng.choice(cand)
        els[k][2][0] = "RS_Changed_" + re.sub(r"[^A-Za-z0-9_]", "_", els[k][2][0].strip())[:20]
        exp["before"][k] = {"changed", "removed"}
        exp["after"][k] = {"changed", "added"}
        return t, exp
    if kind == "type":
        cand = [k for k, e in enumerate(els) if e[1].upper() in SWAP]
        if not cand:
            return None, exp
        k = rng.choice(cand)
        els[k][1] = SWAP[els[k][1].upper()]
        exp["before"][k] = {"changed", "removed"}
        exp["after"][k] = {"changed", "added"}
        return t, exp
    if kind == "add_branch":
        k = rng.randrange(len(els)) if els else None
        if k is None:
            return None, exp
        s, i = _parent(t, els[k])
        s[1][i] = ["P", [["S", [els[k]]], ["S", [NEW]]]]
        exp["after"][[id(x) for x in _flat(t)].index(id(NEW))] = {"added"}
        return t, exp
    if kind == "remove_leg":
        cand = [(p, j) for p in _pars(t) if len(p[1]) >= 2 for j, l in enumerate(p[1]) if _flat(l)]
        if not cand:
            return None, exp
        p, j = rng.choice(cand)
        ids = [id(x) for x in _flat(t)]
        for e in _flat(p[1][j]):
            exp["before"][ids.index(id(e))] = {"removed"}
        if len(_flat(t)) == len(_flat(p[1][j])):
            return None, exp
        del p[1][j]
        return t, exp
    if kind == "move":
        if len(els) < 3:
            return None, exp
        k = rng.randrange(len(els))
        e = els[k]
        s, i = _parent(t, e)
        del s[1][i]
        seqs = [q for q in _seqs(t)]
        for _ in range(20):
            s2 = rng.choice(seqs)
            j = rng.randrange(len(s2[1]) + 1)
            s2[1].insert(j, e)
            if [id(x) for x in _flat(t)].index(id(e)) != k:
                break
            del s2[1][j]
        else:
            return None, exp
        exp["before"][k] = {"any"}
        exp["after"][[id(x) for x in _flat(t)].index(id(e))] = {"any"}
        return t, exp
    if kind == "reorder_legs":
        cand = [p for p in _pars(t) if len(p[1]) >= 2 and serialize(p[1][0]) != serialize(p[1][-1])]
        if not cand:
            return None, exp
        p = rng.choice(cand)
        p[1].reverse()
        return t, exp
    raise ValueError(kind)


def tuple_tree(t):
    if t[0] == "E":
        return ("E", t[1], list(t[2]))
    return (t[0], [tuple_tree(x) for x in t[1]])


def l5x_doc(rungs):
    """A minimal L5X with one program P and one RLL routine R holding [(text, comment), ...]."""
    import html as H
    out = []
    for n, (text, comment) in enumerate(rungs):
        c = "<Comment><![CDATA[%s]]></Comment>" % comment.replace("]]>", "]]]]><![CDATA[>") if comment else ""
        out.append('<Rung Number="%d" Type="N">%s<Text><![CDATA[%s]]></Text></Rung>' % (
            n, c, text.replace("]]>", "]]]]><![CDATA[>")))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<RSLogix5000Content SchemaRevision="1.0" '
            'SoftwareRevision="33.00" TargetName="T" TargetType="Controller" ContainsContext="false">'
            '<Controller Name="T"><Programs><Program Name="P"><Routines><Routine Name="R" Type="RLL"><RLLContent>'
            '%s</RLLContent></Routine></Routines></Program></Programs></Controller></RSLogix5000Content>\n'
            % "".join(out))


def page_hunks(page):
    """{routine: set of (row class, rung number, comment?)} from the text tables of the page."""
    out = {}
    heads = [(m.start(), unescape(m.group(1))) for m in _H3.finditer(page)]
    for m in re.finditer(r'<tr class="(del|add)"><td class="n">([^<]*)</td><td class="n">([^<]*)</td>', page):
        routine = None
        for pos, r in heads:
            if pos < m.start():
                routine = r
        out.setdefault(routine, set()).add((m.group(1), unescape(m.group(2)), "comment" in m.group(3)))
    return out


def judge_marks(page, routine, number, exp):
    """What the page shows for one edited rung, judged from the HTML: a dict with the marks found, whether they
    are exactly the expected ones, and whether the change is visible at all."""
    cards = [c for c in page_cards(page) if c["routine"] == routine and number in (c["number"], c["was"])]
    hunks = page_hunks(page).get(routine, set())
    text_rows = set(h for h in hunks if h[1] == number)
    got = {"before": {}, "after": {}}
    problems = []
    for c in cards:
        for side in ("before", "after"):
            if not c[side]:
                continue
            r = read_rll_svg(c[side])
            for pos, idx in enumerate(r["order"]):
                e = r["elements"][idx]
                cls = [x for x in e["class"] if x != "el"]
                if e["mark"] is not None or cls or e["highlight"]:
                    kind = e["mark"]
                    if cls and (len(cls) != 1 or cls[0] != kind):
                        problems.append("%s element %d: colour says %s, class says %s" % (side, pos, kind, cls))
                    if not e["highlight"]:
                        problems.append("%s element %d: marked %s but not drawn heavier" % (side, pos, kind))
                    got[side][pos] = kind
    visible = bool(cards) or bool(text_rows)
    extra, missing, wrong = [], [], []
    for side in ("before", "after"):
        for k, kinds in exp[side].items():
            if k not in got[side]:
                missing.append((side, k))
            elif "any" not in kinds and got[side][k] not in kinds:
                wrong.append((side, k, got[side][k]))
        for k in got[side]:
            if k not in exp[side]:
                extra.append((side, k, got[side][k]))
    return {"cards": len(cards), "text_rows": sorted(text_rows), "visible": visible, "got": got,
            "extra": extra, "missing": missing, "wrong": wrong, "problems": problems,
            "exact": not (extra or missing or wrong)}


def lcs_pairs(a, b):
    """Index pairs of a longest common subsequence of two lists."""
    n, m = len(a), len(b)
    if n * m > 4000000:
        return []
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if a[i] == b[j] else max(L[i + 1][j], L[i][j + 1])
    out, i, j = [], 0, 0
    while i < n and j < m:
        if a[i] == b[j]:
            out.append((i, j))
            i += 1
            j += 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def judge_real_card(card, before_text, after_text):
    """For a drawn rung pair with unknown edits: every element that differs by an element sequence diff of the
    two rung texts (independent of the page) must carry a mark; an element the diff keeps must not be marked as
    removed, added or changed (a "connection changed" mark on it is counted apart)."""
    res = {"under": [], "over": [], "rewired_kept": 0, "marked": 0}
    seqs = {}
    for side, text in (("before", before_text), ("after", after_text)):
        if card[side] is None or text is None:
            seqs[side] = []
            continue
        seqs[side] = [(e[1].upper(), tuple(e[2])) for e in elements(canon(rung_text_tree(text)))]
    keep = lcs_pairs(seqs["before"], seqs["after"])
    kept = {"before": set(i for i, _ in keep), "after": set(j for _, j in keep)}
    for side in ("before", "after"):
        if card[side] is None:
            continue
        r = read_rll_svg(card[side])
        for pos, idx in enumerate(r["order"]):
            mk = r["elements"][idx]["mark"]
            if mk:
                res["marked"] += 1
            if pos in kept[side]:
                if mk == "rewired":
                    res["rewired_kept"] += 1
                elif mk:
                    res["over"].append((side, pos, mk))
            elif not mk:
                res["under"].append((side, pos, seqs[side][pos] if pos < len(seqs[side]) else None))
    return res


# --------------------------------------------------------------------------
# Words and drawing: numbered sentences, badges on elements, ghosts
# --------------------------------------------------------------------------
# Read from the page markup only: the sentences (<li class="item">), the layer SVG over each drawing (badges and
# ghosts), and the drawing itself through the glyph readers above. Which element a badge sits on is found from
# coordinates (the nearest element glyph), and only then compared with the badge's data-for; what the element is
# comes from its glyph, never from data-mnemonic.

_ITEM = re.compile(r'<li class="item (\w+)"[^>]*?data-item="(\d+)"[^>]*?data-old="([^"]*)" data-new="([^"]*)">'
                   r'<span class="num[^"]*">(\d+)</span><span class="say">(.*?)</span></li>', re.S)
_SENT = re.compile(r"^(removed|added|reconnected|changed) (\S.*)$", re.S)
GHOST_MAX_OPACITY = 0.6


def card_items(html):
    """The numbered sentences of a card: [{num, kind, old, new, text, codes}]."""
    out = []
    for m in _ITEM.finditer(html):
        say = m.group(6)
        out.append({"num": int(m.group(2)), "shown": int(m.group(5)), "kind": m.group(1),
                    "old": [x for x in m.group(3).split() if x], "new": [x for x in m.group(4).split() if x],
                    "text": unescape(_TAG.sub("", say)).strip(),
                    "codes": [unescape(c) for c in re.findall(r"<code>(.*?)</code>", say, re.S)]})
    return out


def side_layers(html):
    """{"Before": layer svg or None, "After": ...}: the second SVG of each side's drawing panel."""
    out = {}
    for side in ("Before", "After"):
        k = html.find('<div class="lab">%s:' % side)
        if k < 0:
            out[side] = None
            continue
        nxt = html.find('<div class="lab">', k + 10)
        chunk = html[k:nxt if nxt > 0 else len(html)]
        svgs = _SVG.findall(chunk)
        out[side] = next((x for x in svgs if 'class="layer"' in x.split(">", 1)[0]), None)
    return out


def _rect_box(r):
    x, y, w, h = (float(r.get(k)) for k in ("x", "y", "width", "height"))
    return (x, y, x + w, y + h)


def read_layer(svg):
    """Badges and ghosts of one layer SVG, plus anything else it holds (which it should not)."""
    root = svg_root(svg)
    badges, ghosts, other = [], [], []
    for ch in root:
        tag = strip_ns(ch.tag)
        cls = (ch.get("class") or "").split()
        if tag == "g" and "badge" in cls:
            r = ch.find(SVG_NS + "rect")
            t = ch.find(SVG_NS + "text")
            badges.append({"item": int(ch.get("data-item")), "for": ch.get("data-for"), "ghost": "ghost-badge" in cls,
                           "kind": [c for c in cls if c in ("change", "attention")], "box": _rect_box(r),
                           "label": (t.text or "") if t is not None else None})
        elif tag == "g" and "ghost" in cls:
            texts = [(t.text or "", text_box(t)) for t in ch.iter(SVG_NS + "text")]
            rects = list(ch.iter(SVG_NS + "rect"))
            boxes = [_rect_box(r) for r in rects] + [tb for _, tb in texts]
            el = ch.find(SVG_NS + "g")
            ghosts.append({"which": [c for c in cls if c in ("removed", "added")], "for": ch.get("data-for"),
                           "text_boxes": texts,
                           "opacity": float(ch.get("opacity") or 1), "texts": [t for t, _ in texts],
                           "dashed": any(r.get("stroke-dasharray") for r in rects),
                           "element": read_element(el) if el is not None and el.get("class") == "ghost-el" else None,
                           "bbox": (min(b[0] for b in boxes), min(b[1] for b in boxes),
                                    max(b[2] for b in boxes), max(b[3] for b in boxes)) if boxes else None})
        else:
            other.append(tag)
    return {"badges": badges, "ghosts": ghosts, "other": other}


def _dist(box, q):
    dx = max(box[0] - q[0], 0, q[0] - box[2])
    dy = max(box[1] - q[1], 0, q[1] - box[3])
    return (dx * dx + dy * dy) ** 0.5


def sentence_elements(text):
    """The elements a change sentence names, as [(side, mnemonic, args)], or None when it names none this way."""
    m = _SENT.match(text)
    if not m:
        return None
    verb, rest = m.group(1), m.group(2)
    rest = re.sub(r"\s*\((?:connection|connections) .*$", "", rest, flags=re.S)

    def one(t):
        t = t.strip()
        try:
            tr = rung_text_tree(t + ";")
        except ValueError:
            return None
        if len(tr[1]) == 1 and tr[1][0][0] == "E":
            return tr[1][0][1], [norm_arg(a) for a in tr[1][0][2]]
        return None
    if verb == "changed":
        parts = rest.split(" -> ")
        if len(parts) != 2:
            return None
        a, b = one(parts[0]), one(parts[1])
        return [("before",) + a, ("after",) + b] if a and b else None
    e = one(rest)
    if e is None:
        return None
    return [({"removed": "before", "added": "after"}.get(verb, "both"),) + e]


def element_names(el):
    """What a person reads off an element glyph: (mnemonic, [operands])."""
    return el.get("mnemonic") or el.get("kind"), [norm_arg(o) for o in el.get("operands") or []]


def element_is(el, mn, args):
    gm, gops = element_names(el)
    if gm != mn:
        return False
    if el.get("kind") == "box":
        named = [o for o in gops if not re.match(r"^\(\d+\)$", o)]
        return all(o in args for o in named) and len(gops) <= len(args)
    return gops == args[:1]


def check_words(card):
    """Words and drawing of one drawn RLL card. Returns {"problems": [...], "items": n, "badges": n, ...}."""
    html = card["html"].split('<a class="anchor"')[0]      # what follows the next anchor is not this card's
    items = card_items(html)
    by_num = dict((it["num"], it) for it in items)
    layers = side_layers(html)
    out = {"problems": [], "items": len(items), "badges": 0, "ghosts": 0, "named_ok": 0, "named_checked": 0,
           "disagree": 'class="disagree"' in html, "ghost_placed": 0, "ghost_place_checked": 0}
    P = out["problems"]
    if len(set(by_num)) != len(items):
        P.append("two sentences share a number")
    for it in items:
        if it["num"] != it["shown"]:
            P.append("sentence %d shows the number %d" % (it["num"], it["shown"]))
    if sorted(by_num) != list(range(1, len(items) + 1)):
        P.append("sentence numbers are not 1..%d: %s" % (len(items), sorted(by_num)))
    badged = set()
    read = {}
    for side in ("Before", "After"):
        svg = card[side.lower()]
        if not svg:
            continue
        r = read_rll_svg(svg)
        read[side] = r
        lay = layers.get(side)
        if lay is None:
            P.append("%s drawing has no layer" % side)
            continue
        L = read_layer(lay)
        if L["other"]:
            P.append("%s layer holds %s besides badges and ghosts" % (side, L["other"]))
        els = r["elements"]
        root = svg_root(svg)
        ids = [g.get("data-id") for g in root if strip_ns(g.tag) == "g"]
        texts = [(t, tb) for e in els for t, tb in e.get("texts") or []]
        for g in L["ghosts"]:
            texts += [(t, tb) for t, tb in g["text_boxes"]]
        out["ghosts"] += len(L["ghosts"])
        for b in L["badges"]:
            out["badges"] += 1
            badged.add(b["item"])
            it = by_num.get(b["item"])
            if it is None:
                P.append("%s badge %d has no sentence" % (side, b["item"]))
                continue
            if b["label"] != str(b["item"]):
                P.append("%s badge for sentence %d reads %r" % (side, b["item"], b["label"]))
            kinds = b["kind"]
            if kinds != [it["kind"]]:
                P.append("%s badge %d is %s, its sentence is %s" % (side, b["item"], kinds, it["kind"]))
            c = ((b["box"][0] + b["box"][2]) / 2, (b["box"][1] + b["box"][3]) / 2)
            for t, tb in texts:
                if overlap(b["box"], tb, slack=0.5):
                    P.append("%s badge %d covers the label %r" % (side, b["item"], t))
            if b["ghost"]:
                gh = [g for g in L["ghosts"] if g["for"] == b["for"]]
                if not gh:
                    P.append("%s ghost badge %d names %s, which has no ghost here" % (side, b["item"], b["for"]))
                elif gh[0]["bbox"]:
                    group = [x for x in L["badges"] if x["for"] == b["for"] and x["ghost"]]
                    d = min(_dist(gh[0]["bbox"], ((x["box"][0] + x["box"][2]) / 2, (x["box"][1] + x["box"][3]) / 2))
                            for x in group)
                    if d > 14:
                        P.append("%s ghost badge %d is %.0f px from its ghost" % (side, b["item"], d))
                continue
            # badges for one element are laid side by side; the group sits on the element nearest any of them
            group = [x for x in L["badges"] if x["for"] == b["for"] and not x["ghost"]]
            near = sorted((_dist(e.get("mark_box") or e.get("glyph_box"), ((x["box"][0] + x["box"][2]) / 2,
                                                                         (x["box"][1] + x["box"][3]) / 2)), i)
                          for x in group for i, e in enumerate(els) if e.get("glyph_box"))
            if not near or near[0][0] > 14:
                P.append("%s badge %d sits on no element (nearest %.0f px)" % (side, b["item"], near[0][0] if near else -1))
                continue
            e = els[near[0][1]]
            eid = ids[near[0][1]] if near[0][1] < len(ids) else None
            for j, o in enumerate(els):
                if j != near[0][1] and o.get("glyph_box") and overlap(b["box"], o["glyph_box"], slack=-0.5):
                    out.setdefault("spill", []).append("%s badge %d (for %s) runs onto %s" % (
                        side, b["item"], element_names(e), element_names(o)))
            if eid != b["for"]:
                P.append("%s badge %d sits on %s %s but names %s" % (side, b["item"], eid, element_names(e), b["for"]))
            want_ids = it["old"] if side == "Before" else it["new"]
            if b["for"] not in want_ids:
                P.append("%s badge %d is on %s, which its sentence does not list (%s)" % (side, b["item"], b["for"], want_ids))
            if e.get("mark") is None and not e.get("highlight"):
                P.append("%s badge %d (%s) is on an unmarked element %s" % (side, b["item"], it["kind"], element_names(e)))
            # the badge sits on the element the sentence names
            named = sentence_elements(it["text"]) if it["kind"] == "change" else None
            if named:
                want = [(mn, args) for sd, mn, args in named if sd in (side.lower(), "both")]
                if want:
                    out["named_checked"] += 1
                    if any(element_is(e, mn, args) for mn, args in want):
                        out["named_ok"] += 1
                    else:
                        P.append("%s badge %d is on %s; sentence: %s" % (side, b["item"], element_names(e), it["text"]))
            elif it["kind"] == "attention":
                out["named_checked"] += 1
                t = it["text"]

                def mentioned(x):
                    mn, ops = element_names(x)
                    if any(re.search(r"\b(?:contact|coil|Timer|Counter) %s\b" % re.escape(o), t) for o in ops):
                        return True
                    if any(o in [norm_arg(c) for c in it["codes"]] for o in ops):
                        return True
                    if any(len(o) > 1 and re.search(r"(?<![\w.])%s(?![\w])" % re.escape(o), t, re.I) for o in ops):
                        return True
                    return bool(mn) and bool(re.search(r"\b(?:block |coil |contact )?%s(?:#\d+|\b)" % re.escape(mn), t, re.I))
                if mentioned(e):
                    out["named_ok"] += 1
                else:
                    others = [element_names(o) for o in els if o is not e and mentioned(o)]
                    P.append("%s badge %d is on %s, which its sentence does not mention%s: %s" % (
                        side, b["item"], element_names(e), " (it mentions %s)" % others[:2] if others else "", t[:120]))
        for g in L["ghosts"]:
            which = g["which"][0] if g["which"] else None
            if g["opacity"] > GHOST_MAX_OPACITY:
                P.append("%s ghost for %s is drawn at opacity %.2f" % (side, g["for"], g["opacity"]))
            label = "was here" if which == "removed" else "added here"
            if label not in g["texts"]:
                P.append("%s ghost for %s is not labelled %r (%s)" % (side, g["for"], label, g["texts"]))
            if not g["dashed"]:
                P.append("%s ghost for %s has no dashed outline" % (side, g["for"]))
            if (which == "removed") != (side == "After"):
                P.append("%s side holds a %s ghost" % (side, which))
            if g["bbox"]:
                for e in els:
                    if e.get("glyph_box") and overlap(g["bbox"], e["glyph_box"], slack=-1.0):
                        P.append("%s ghost for %s overlaps live element %s" % (side, g["for"], element_names(e)))
        # where a ghost sits: between the two elements that were its neighbours on the other side
        other = "Before" if side == "After" else "After"
        if L["ghosts"] and card[other.lower()]:
            oroot = svg_root(card[other.lower()])
            oread = read_rll_svg(card[other.lower()])
            oids = [g.get("data-id") for g in oroot if strip_ns(g.tag) == "g"]
            for g in L["ghosts"]:
                if g["for"] not in oids or not g["bbox"]:
                    P.append("%s ghost names %s, which is not an element of the %s drawing" % (side, g["for"], other))
                    continue
                oe = oread["elements"][oids.index(g["for"])]
                if not oe.get("pins"):
                    continue
                y = oe["pins"][0][1]
                row = sorted((e for e in oread["elements"] if e.get("pins") and abs(e["pins"][0][1] - y) < TOL),
                             key=lambda e: e["pins"][0][0])
                k = row.index(oe)
                nb = [row[k - 1] if k > 0 else None, row[k + 1] if k + 1 < len(row) else None]
                here = []
                for n in nb:
                    if n is None:
                        here.append(None)
                        continue
                    same = [e for e in els if e.get("pins") and element_names(e) == element_names(n)]
                    here.append(same[0] if len(same) == 1 else "?")
                if "?" in here:
                    continue
                out["ghost_place_checked"] += 1
                lo = here[0]["pins"][1][0] if here[0] else -1e9
                hi = here[1]["pins"][0][0] if here[1] else 1e9
                rows_y = set(round(h["pins"][0][1], 1) for h in here if h)
                cx = (g["bbox"][0] + g["bbox"][2]) / 2
                if lo - TOL <= cx <= hi + TOL and (not rows_y or len(rows_y) == 1):
                    out["ghost_placed"] += 1
                else:
                    P.append("%s ghost for %s at x %.0f is not between its old neighbours (%.0f..%.0f)" % (
                        side, g["for"], cx, lo, hi))
    for it in items:
        m = re.match(r"^(\S+)(?: \[[^\]]*\])? was (removed|added)", it["text"])
        if m and len(read) == 2:
            name = norm_arg(m.group(1))
            hold = {}
            for side, r in read.items():
                hold[side] = [e for e in r["elements"] if name in element_names(e)[1]]
            if hold["Before"] and hold["After"] and all(e.get("mark") is None for v in hold.values() for e in v) \
                    and len(hold["Before"]) == len(hold["After"]):
                P.append("sentence %d says %s was %s, but the drawings show %d unmarked %s on both sides" % (
                    it["num"], m.group(1), m.group(2), len(hold["Before"]), name))
    for it in items:
        if it["num"] not in badged:
            P.append("sentence %d (%s) has no badge: %s" % (it["num"], it["kind"], it["text"][:80]))
    return out


def check_text_card_numbers(card):
    """A card shown as text: every number beside a row has a sentence, and every sentence a numbered row."""
    html = card["html"].split('<a class="anchor"')[0]
    items = dict((it["num"], it) for it in card_items(html))
    rows = [int(x) for row in re.findall(r'<div class="trow">(.*?)<span class="mono">', html, re.S)
            for x in re.findall(r'<span class="num[^"]*">(\d+)</span>', row)]
    rows += [int(x) for cell in re.findall(r'<td class="n nums">(.*?)</td>', html, re.S)
             for x in re.findall(r'(\d+)', _TAG.sub(" ", cell))]
    P = []
    for n in rows:
        if n not in items:
            P.append("text row numbered %d has no sentence" % n)
    for n in items:
        if n not in rows:
            P.append("sentence %d has no numbered text row" % n)
    return {"problems": P, "items": len(items), "rows": len(rows)}


def check_page_words(page):
    """check_words for every drawn RLL card, check_text_card_numbers for every card without drawings."""
    res = []
    for c in page_cards(page):
        if c["before"] or c["after"]:
            if c["language"] and c["language"] != "RLL":
                continue
            r = check_words(c)
        else:
            r = check_text_card_numbers(c)
            r["text_card"] = True
        r.update(routine=c["routine"], number=c["number"], title=c["title"])
        res.append(r)
    return res


def judge_words(page, routine, number, exp, before_text, after_text):
    """For one known edit: does a numbered change sentence name each edited element with the right verb?
    exp is judge_marks' expectation ({side: {flat position: kinds}}). Returns {"missing": [...], "wrong": [...],
    "says": [sentences]}."""
    cards = [c for c in page_cards(page) if c["routine"] == routine and number in (c["number"], c["was"])]
    said = []
    for c in cards:
        for it in card_items(c["html"]):
            if it["kind"] == "change":
                said.append((it["text"], sentence_elements(it["text"]) or []))
    flat = {}
    for side, text in (("before", before_text), ("after", after_text)):
        try:
            flat[side] = [(e[1], [norm_arg(a) for a in e[2]]) for e in _flat(rung_text_tree(text))]
        except ValueError:
            flat[side] = []
    verbs = {"removed": {"before"}, "added": {"after"}, "changed": {"before", "after"}, "any": {"before", "after"}}
    missing, wrong = [], []
    for side in ("before", "after"):
        for k, kinds in exp[side].items():
            k = int(k)
            if k >= len(flat[side]):
                continue
            mn, args = flat[side][k]
            hits = [(t, sd) for t, named in said for sd, m2, a2 in named if (m2.upper(), a2) == (mn.upper(), args)]
            # an element only one side has, told with the other side's verb ("added" for a removed one)
            only_here = not any((m3.upper(), a3) == (mn.upper(), args) for m3, a3 in flat["after" if side == "before" else "before"])
            byname = [t for t, _ in said if (("%s(" % mn.upper()) in t.upper() and all(a in t for a in args[:1]))
                      or (not args and re.search(r"\bblock %s\b" % re.escape(mn), t, re.I))]
            if not hits and not byname:
                missing.append((side, k, "%s(%s)" % (mn, ",".join(args))))
                continue
            for t, sd in hits:
                verb = t.split(" ", 1)[0]
                if only_here and (verb == "removed" and side == "after" or verb == "added" and side == "before"):
                    wrong.append((side, k, t))
                if "any" not in kinds and verb == "removed" and not ({"removed", "changed"} & set(kinds)):
                    wrong.append((side, k, t))
                if "any" not in kinds and verb == "added" and not ({"added", "changed"} & set(kinds)):
                    wrong.append((side, k, t))
    return {"missing": missing, "wrong": wrong, "says": [t for t, _ in said], "cards": len(cards)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("page")
    ap.add_argument("--source", nargs="*", default=[])
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    page = open(a.page, encoding="utf-8").read()
    res = check_page_rll(page, a.source)
    bad = [r for r in res if not r["ok"] or r["geometry"]]
    for r in bad:
        print("%s rung %s (%s): %s %s %s" % (r["routine"], r["rung"], r["side"], r["kind"], r.get("detail", ""),
                                            "; ".join(r["geometry"])))
    print("%d drawn rungs read, %d logic mismatches, %d with geometry findings" % (
        len(res), len([r for r in res if not r["ok"]]), len([r for r in res if r["geometry"]])))
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1, default=str)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
