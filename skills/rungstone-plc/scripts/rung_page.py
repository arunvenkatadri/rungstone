"""
rung_page.py - the what-changed report as one HTML page: changed ladder rungs drawn before and after, side by side.

change_report.py calls page() when --html is given. The page holds, in this order: what needs the engineer's
attention, everything that could not be read or compared (as prominent as the changes, never left out), the
changed ladder rungs drawn before and after with the changed elements marked, rung comments, added and removed
rungs, changed graphical networks that are not drawn (as text, with a note saying why), changed Structured Text
and other textual logic as a line diff, and the full Markdown report for everything else (tags, data types,
tasks, I/O, what else the change reaches, review questions, inputs).

What is drawn, and how (only where Rungstone reads the rung structure exactly):
- Rockwell L5X ladder (RLL): from the rung text, in the editor's order: series instructions left to right,
  branches as stacked legs between two vertical lines, contacts, coils, and instruction boxes with their
  operands. Spacing is Rungstone's own, not the editor's.
- PLCopen XML ladder (CODESYS, OpenPLC, Beremiz LD bodies): at the export's own element positions and sizes,
  wires along the routes the export stores. Where the export stores no route for a wire (or no pin position
  on a block), the drawing says so on the page and draws that connection as right-angle lines.
Everything else (FBD, SFC, CFC, Siemens LAD and GRAPH, ladder text from other formats, any network with
something Rungstone did not read) is shown as the text description with a visible note, never as an
approximate drawing.

The page is one self-contained file: no scripts, no network references, no external fonts or images, inline SVG
only, and a Content-Security-Policy that blocks scripts and every network load. Every piece of text taken from a
PLC file is escaped, so a hostile export cannot add markup or script to the page.
"""

import difflib
import html
import itertools
import json
import re
import unicodedata

import graph_diff as gd
import graph_model as gm

CHAR = 6.8          # width of one character of the 11px monospace font (a little over, so text fits)
FONT = 'font-family="monospace" font-size="11"'
COLORS = {"added": ("#1a7f37", "#dafbe1"), "removed": ("#cf222e", "#ffebe9"), "changed": ("#9a6700", "#fff8c5"),
          "rewired": ("#8250df", "#fbefff"), None: ("#24292f", "#ffffff")}
STATUS_TEXT = {"added": "added", "removed": "removed", "changed": "changed", "rewired": "connection changed"}

# Logix instructions drawn as contacts and coils; every other instruction is a box with its operands
RLL_CONTACT = {"XIC": "", "XIO": "/"}
RLL_COIL = {"OTE": "", "OTL": "L", "OTU": "U"}
# operand names as the Logix editor labels them in the instruction box, by position in the rung text
RLL_OPERANDS = {
    "TON": ("Timer", "Preset", "Accum"), "TOF": ("Timer", "Preset", "Accum"), "RTO": ("Timer", "Preset", "Accum"),
    "CTU": ("Counter", "Preset", "Accum"), "CTD": ("Counter", "Preset", "Accum"),
    "MOV": ("Source", "Dest"), "ADD": ("Source A", "Source B", "Dest"), "SUB": ("Source A", "Source B", "Dest"),
    "MUL": ("Source A", "Source B", "Dest"), "DIV": ("Source A", "Source B", "Dest"),
    "MOD": ("Source A", "Source B", "Dest"),
    "EQU": ("Source A", "Source B"), "NEQ": ("Source A", "Source B"), "GRT": ("Source A", "Source B"),
    "GEQ": ("Source A", "Source B"), "LES": ("Source A", "Source B"), "LEQ": ("Source A", "Source B"),
    "LIM": ("Low Limit", "Test", "High Limit"), "MEQ": ("Source", "Mask", "Compare"),
    "COP": ("Source", "Dest", "Length"), "CPS": ("Source", "Dest", "Length"), "FLL": ("Source", "Dest", "Length"),
    "CPT": ("Dest", "Expression"), "CMP": ("Expression",), "JSR": ("Routine Name",),
    "OSR": ("Storage Bit", "Output Bit"), "OSF": ("Storage Bit", "Output Bit"),
}
PAD = 14
LINE = 34           # height of the rung line above the top of a series element
GAP = 14            # wire between two series elements
BR = 12             # branch line inset
VGAP = 10           # between two branch legs


def e(s):
    """Escaped text for HTML and SVG content and attribute values (& < > " ' all escaped)."""
    return html.escape(str(s if s is not None else ""), quote=True)


WIDE = 12.0         # a full-width character (CJK, full-width forms) in the same font, rounded up


def text_w(s):
    return int(sum(WIDE if unicodedata.east_asian_width(c) in ("W", "F") else CHAR for c in str(s or "")) + 0.5)


def chunks(s, n=48):
    """A long operand or expression split into lines of at most n characters (nothing is cut off)."""
    s = " ".join(str(s or "").split())
    return [s[i:i + n] for i in range(0, len(s), n)] or [""]


# --------------------------------------------------------------------------
# What can be drawn
# --------------------------------------------------------------------------

def drawable(net, fmt):
    """(True, None) when the network is drawn on the page, else (False, why it is shown as text)."""
    if net is None:
        return True, None
    lang, kind = net.get("language"), net.get("kind")
    if net.get("gaps"):
        return False, "the export holds parts of this network that Rungstone did not read (listed below), so a " \
                      "drawing would be incomplete"
    if fmt == "rockwell-l5x" and lang == "RLL" and kind == "rung":
        try:
            rll_tree(net.get("text") or "")
        except ValueError as ex:
            return False, "the rung text could not be read as a rung structure (%s)" % ex
        return True, None
    if fmt == "plcopen-xml" and lang == "LD":
        if net.get("coords") is not True:
            return False, "the export does not store a position for every element of this ladder body"
        why = po_not_drawn(net) or po_overlap(net)
        if why:
            return False, why
        return True, None
    what = {"RLL": "ladder text from a format whose rung layout the page does not draw yet"}.get(lang)
    return False, "the page draws Rockwell L5X rungs and PLCopen ladder bodies only; this is %s" % (
        what or "%s %s (%s)" % ((fmt or "an unknown format"), lang or "?", kind or "network"))


# --------------------------------------------------------------------------
# Rockwell L5X rungs, from the rung text
# --------------------------------------------------------------------------

def rll_tree(text):
    """The rung as nested series and branches: [("ins", node id, mnemonic, args) | ("par", [legs])]. Node ids
    follow graph_model.rll_graph (i1, i2, ... in text order), so graph_diff's marks apply to them."""
    toks = gm.rll_tokens(text or "", keep_case=True)   # names as the export spells them
    pos, count = [0], [0]

    def seq(stop, depth=0):
        items = []
        while pos[0] < len(toks) and toks[pos[0]][0] not in stop:
            t = toks[pos[0]]
            if t[0] == "[":
                if depth >= gm.RLL_MAX_NESTING:
                    raise ValueError("branches nested too deep")
                pos[0] += 1
                legs = []
                while True:
                    legs.append(seq((",", "]"), depth + 1))
                    if pos[0] >= len(toks):
                        raise ValueError("branch not closed")
                    sep = toks[pos[0]][0]
                    pos[0] += 1
                    if sep == "]":
                        break
                items.append(("par", legs))
            elif t[0] in (",", "]"):
                raise ValueError("unexpected %s" % t[0])
            else:
                pos[0] += 1
                count[0] += 1
                items.append(("ins", "i%d" % count[0], t[1], t[2]))
        return items
    out = seq(())
    if pos[0] < len(toks):
        raise ValueError("unexpected %s" % toks[pos[0]][0])
    return out


def box_rows(mn, args):
    names = RLL_OPERANDS.get(mn, ())
    rows = []
    for i, a in enumerate(args):
        # an operand the editor does not name is numbered, so a wrapped long operand (its continuation rows carry
        # no label) cannot be read as two operands, or two operands as one
        label = names[i] if i < len(names) else "(%d)" % (i + 1)
        for j, part in enumerate(chunks(a, 40)):
            rows.append((label if j == 0 else "", part))
    return rows


def measure(item):
    """(width, height, line y) of one element, branch or series."""
    if item[0] == "ins":
        _, _, name, args = item
        mn = name.upper()   # the instruction, for lookups; `name` is drawn as the export spells it
        if mn in RLL_CONTACT or mn in RLL_COIL:
            label = args[0] if args else ""
            return max(70, text_w(label) + 16), LINE + 22, LINE
        rows = box_rows(mn, args)
        lw = max([text_w(l) for l, _ in rows] + [0])
        vw = max([text_w(v) for _, v in rows] + [0])
        # box drawn from x+8 to x+w-8; text starts at x+13 (+ label width + 8), and keeps 8 clear of the edge
        w = max(110, text_w(name) + 30, 13 + (lw + 8 if lw else 0) + vw + 16)
        return w, LINE - 14 + 22 + 16 * len(rows) + 8, LINE
    if item[0] == "par":
        legs = [measure_seq(l) for l in item[1]]
        w = max(l[0] for l in legs) + 2 * BR
        h = sum(l[1] for l in legs) + VGAP * (len(legs) - 1)
        return w, h, legs[0][2]
    return measure_seq(item)


def measure_seq(items):
    if not items:
        return 40, LINE + 8, LINE
    ms = [measure(i) for i in items]
    line = max(m[2] for m in ms)
    below = max(m[1] - m[2] for m in ms)
    return sum(m[0] for m in ms) + GAP * (len(ms) + 1), line + below, line


def status_attrs(status):
    stroke, fill = COLORS.get(status, COLORS[None])
    return stroke, fill, ("2.5" if status else "1.3")


def hline(x1, x2, y, out, stroke="#24292f"):
    if x2 > x1:
        out.append('<path d="M%.1f %.1fH%.1f" stroke="%s" stroke-width="1.3" fill="none"/>' % (x1, y, x2, stroke))


def draw_ins(item, x, y, w, hl, out):
    _, nid, name, args = item
    mn = name.upper()
    status = hl.get(nid)
    stroke, fill, sw = status_attrs(status)
    ly = y + LINE
    a = 'stroke="%s" stroke-width="%s" fill="none"' % (stroke, sw)
    out.append('<g class="el%s" data-mnemonic="%s">' % ((" " + status) if status else "", e(name)))
    if status:
        out.append("<title>%s</title>" % e("%s %s: %s" % (name, " ".join(args), STATUS_TEXT[status])))
    if mn in RLL_CONTACT or mn in RLL_COIL:
        label = args[0] if args else ""
        h = LINE + 22
        if status:
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" stroke="%s" stroke-dasharray="3 2"/>'
                       % (x + 1, y + 2, w - 2, h - 4, fill, stroke))
        mid = x + w / 2
        out.append('<text x="%.1f" y="%.1f" %s text-anchor="middle" fill="%s">%s</text>' % (mid, ly - 14, FONT, stroke, e(label)))
        if mn in RLL_CONTACT:
            out.append('<path d="M%.1f %.1fH%.1fM%.1f %.1fV%.1fM%.1f %.1fV%.1fM%.1f %.1fH%.1f" %s/>' % (
                x, ly, mid - 7, mid - 7, ly - 10, ly + 10, mid + 7, ly - 10, ly + 10, mid + 7, ly, x + w, a))
            if RLL_CONTACT[mn]:
                out.append('<path d="M%.1f %.1fL%.1f %.1f" %s/>' % (mid - 10, ly + 10, mid + 10, ly - 10, a))
        else:
            out.append('<path d="M%.1f %.1fH%.1fM%.1f %.1fH%.1f" %s/>' % (x, ly, mid - 10, mid + 10, ly, x + w, a))
            out.append('<path d="M%.1f %.1fQ%.1f %.1f %.1f %.1fM%.1f %.1fQ%.1f %.1f %.1f %.1f" %s/>' % (
                mid - 6, ly - 10, mid - 13, ly, mid - 6, ly + 10, mid + 6, ly - 10, mid + 13, ly, mid + 6, ly + 10, a))
            if RLL_COIL[mn]:
                out.append('<text x="%.1f" y="%.1f" %s text-anchor="middle" fill="%s">%s</text>'
                           % (mid, ly + 4, FONT, stroke, RLL_COIL[mn]))
        out.append("</g>")
        return
    rows = box_rows(mn, args)
    top = ly - 14
    h = 22 + 16 * len(rows) + 8
    hline(x, x + 8, ly, out, stroke)
    hline(x + w - 8, x + w, ly, out, stroke)
    out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="2" fill="%s" stroke="%s" stroke-width="%s"/>'
               % (x + 8, top, w - 16, h, fill, stroke, sw))
    out.append('<text x="%.1f" y="%.1f" %s text-anchor="middle" font-weight="bold" fill="%s">%s</text>'
               % (x + w / 2, top + 15, FONT, stroke, e(name)))
    lw = max([text_w(l) for l, _ in rows] + [0])
    for i, (label, value) in enumerate(rows):
        ry = top + 22 + 16 * i + 11
        if label:
            out.append('<text x="%.1f" y="%.1f" %s fill="%s">%s</text>' % (x + 13, ry, FONT, stroke, e(label)))
        out.append('<text x="%.1f" y="%.1f" %s fill="%s">%s</text>' % (x + 13 + (lw + 8 if lw else 0), ry, FONT, stroke, e(value)))
    out.append("</g>")


def draw(item, x, y, hl, out, line=None):
    """Draw item with its top-left corner at x, y; returns its width."""
    if item[0] == "ins":
        w, h, L = measure(item)
        draw_ins(item, x, y, w, hl, out)
        return w
    if item[0] == "par":
        w, h, L = measure(item)
        legs = item[1]
        ys, cy = [], y
        for leg in legs:
            lw, lh, ll = measure_seq(leg)
            ys.append(cy + ll)
            draw_seq(leg, x + BR, cy, hl, out, width=w - 2 * BR)
            cy += lh + VGAP
        hline(x, x + BR, ys[0], out)
        hline(x + w - BR, x + w, ys[0], out)
        out.append('<path d="M%.1f %.1fV%.1fM%.1f %.1fV%.1f" stroke="#24292f" stroke-width="1.3" fill="none"/>'
                   % (x + BR, ys[0], ys[-1], x + w - BR, ys[0], ys[-1]))
        return w
    return draw_seq(item, x, y, hl, out)


def draw_seq(items, x, y, hl, out, width=None):
    w, h, L = measure_seq(items)
    width = width or w
    ly = y + L
    cx = x
    for it in items:
        iw, ih, il = measure(it)
        hline(cx, cx + GAP, ly, out)
        cx += GAP
        draw(it, cx, ly - il, hl, out)
        cx += iw
    hline(cx, x + width, ly, out)
    return width


def rll_svg(net, hl=None, ws=None):
    """(svg, notes) of one Logix rung."""
    tree = rll_tree(net.get("text") or "")
    marks = dict(hl or {})   # a rung's wires are drawn from its structure; the elements carry the marks
    w, h, L = measure_seq(tree)
    left, right = PAD + 4, PAD + 4 + w + 20   # the rung wire starts and ends on the rails
    out = []
    out.append('<rect x="%d" y="%d" width="4" height="%.1f" fill="#24292f"/>' % (PAD, PAD - 6, h + 12))
    draw_seq(tree, left, PAD, marks, out, width=w + 20)
    out.append('<rect x="%.1f" y="%d" width="4" height="%.1f" fill="#24292f"/>' % (right, PAD - 6, h + 12))
    width, height = right + PAD + 4, h + 2 * PAD
    return svg_doc(width, height, out), ["Drawn from the rung text in the editor's order (series left to right, "
                                         "branches as stacked legs); spacing is Rungstone's own."]


# --------------------------------------------------------------------------
# PLCopen XML ladder bodies, at the export's positions
# --------------------------------------------------------------------------

# What po_node draws, per element kind: the element attributes it shows (beyond id, kind, position, size,
# execution order and pins). Anything else on an element, an element kind not listed, or a pin attribute other
# than these means the body is shown as text with a note, never drawn as a plain element.
PO_COMMON = ("id", "kind", "pos", "size", "order", "pins")
PO_DRAWN = {"left_rail": (), "right_rail": (), "contact": ("operand", "negated", "edge"),
            "coil": ("operand", "negated", "edge", "storage"), "block": ("type", "instance"),
            "in_var": ("expr", "literal", "negated"), "out_var": ("expr", "negated"), "inout_var": ("expr",),
            "connector": ("name",), "continuation": ("name",), "label": ("name",), "jump": ("target",),
            "return": (), "comment": ("text",)}
PO_PIN_DRAWN = ("name", "dir", "rel", "negated", "edge")
PO_KIND_TEXT = {"left_rail": "left rail", "right_rail": "right rail", "in_var": "input variable",
                "out_var": "output variable", "inout_var": "in/out variable"}


def po_label(n):
    return ("%s %s" % (PO_KIND_TEXT.get(n["kind"], n["kind"].replace("_", " ")),
                       n.get("operand") or n.get("expr") or n.get("instance") or n.get("type") or n.get("name")
                       or n.get("target") or "")).strip()


def po_not_drawn(net):
    """Why this PLCopen LD body cannot be drawn faithfully, or None."""
    for n in net.get("nodes", []):
        k = n["kind"]
        if k not in PO_DRAWN:
            return "it holds a %s element, which the page does not draw" % k.replace("_", " ")
        extra = sorted(a for a in n if a not in PO_COMMON and a not in PO_DRAWN[k])
        if extra:
            return "%s carries %s, which the page does not draw" % (po_label(n), ", ".join(extra))
        if k == "coil" and len([a for a in ("negated", "edge", "storage") if n.get(a)]) > 1:
            return "%s combines %s, which the page does not draw as one coil symbol" % (
                po_label(n), " and ".join(a for a in ("negation", "edge", "storage") if n.get(
                    {"negation": "negated"}.get(a, a))))
        for p in n.get("pins", []):
            extra = sorted(a for a in p if a not in PO_PIN_DRAWN)
            if extra:
                return "pin %s of %s carries %s, which the page does not draw" % (p.get("name"), po_label(n),
                                                                                 ", ".join(extra))
    return None


def po_overlap(net):
    """Why this body cannot be drawn at the export's positions (two elements placed on top of each other), or
    None. A drawing there would hide one element under another."""
    boxes = []
    for n in net.get("nodes", []):
        if n["kind"] == "comment" or not n.get("pos"):
            continue
        dw, dh = PO_DEFAULT.get(n["kind"], (60, 20))   # the size the page draws it at when the export gives none
        w, h = (n.get("size") or [dw, dh])[:2]
        boxes.append((n, n["pos"][0], n["pos"][1], w or dw, h or dh))
    for i, (n, x, y, w, h) in enumerate(boxes):
        for m, x2, y2, w2, h2 in boxes[i + 1:]:
            if n["kind"] in RAILS and m["kind"] in RAILS:
                continue   # rails drawn over each other still read as one rail
            if min(x + w, x2 + w2) - max(x, x2) > 2 and min(y + h, y2 + h2) - max(y, y2) > 2:
                return "the export places %s and %s on top of each other (at the sizes it gives, or the page's " \
                       "default size where it gives none), so a drawing at its positions would hide one under the " \
                       "other" % (po_label(n), po_label(m))
    return None


PO_DEFAULT = {"contact": (30, 20), "coil": (30, 20), "left_rail": (10, 60), "right_rail": (10, 60), "block": (80, 60),
              "comment": (200, 40)}


def po_ld_svg(net, hl=None, ws=None):
    """(svg, notes) of one PLCopen LD body."""
    hl, ws = hl or {}, ws or {}
    nodes = [n for n in net.get("nodes", []) if n.get("pos")]
    by_id = dict((n["id"], n) for n in nodes)
    cw = sorted((n.get("size") or PO_DEFAULT[n["kind"]])[0] or PO_DEFAULT[n["kind"]][0]
                for n in nodes if n["kind"] in ("contact", "coil"))
    s = 1.0
    if cw and cw[len(cw) // 2] < 40:
        s = min(4.0, 40.0 / cw[len(cw) // 2])
    xs = [n["pos"][0] for n in nodes] + [p[0] for w in net.get("wires", []) for p in w.get("points") or []]
    ys = [n["pos"][1] for n in nodes] + [p[1] for w in net.get("wires", []) for p in w.get("points") or []]
    minx, miny = (min(xs) if xs else 0), (min(ys) if ys else 0)
    ox, oy = PAD + 10, PAD + 22

    def X(v):
        return ox + (v - minx) * s

    def Y(v):
        return oy + (v - miny) * s
    boxes = {}
    for n in nodes:
        dw, dh = PO_DEFAULT.get(n["kind"], (60, 20))
        w, h = (n.get("size") or [dw, dh])[:2]
        boxes[n["id"]] = (X(n["pos"][0]), Y(n["pos"][1]), (w or dw) * s, (h or dh) * s)
        if n["kind"] == "comment":   # the box grows to hold every line of the comment; nothing is cut
            bx, by, bw, bh = boxes[n["id"]]
            boxes[n["id"]] = (bx, by, bw, max(bh, 14 + 13 * len(chunks(n.get("text"), max(8, int(bw / CHAR) - 1)))))
    notes, approx_pins, approx_wires = [], [], 0

    def pin(n, name, other=None, source=False):
        """Where a wire meets pin `name`; an in/out pin is met on the right edge when the wire leaves from it."""
        x, y, w, h = boxes[n["id"]]
        p = next((p for p in n.get("pins", []) if p["name"] == name), {})
        right = p.get("dir") == "out" or (p.get("dir") == "inout" and source)
        if p.get("rel"):
            if p.get("dir") == "inout" and source:
                return x + w, y + p["rel"][1] * s
            return x + p["rel"][0] * s, y + p["rel"][1] * s
        if n["kind"] == "left_rail":
            return x + w, (other if other is not None else y + h / 2)
        if n["kind"] == "right_rail":
            return x, (other if other is not None else y + h / 2)
        if n["kind"] == "block":
            approx_pins.append(n["id"])
            side = block_side(n, right)
            i = [q["name"] for q in side].index(name) if name in [q["name"] for q in side] else 0
            return (x + w if right else x), y + 24 + 16 * i
        return (x + w if right or name == "out" else x), y + h / 2
    def exact_pin(n, name, source):
        """Where the export itself puts pin `name` (None for a block pin it gives no position for)."""
        p = next((p for p in n.get("pins", []) if p["name"] == name), {})
        if n["kind"] == "block" and not p.get("rel"):
            return None
        if n["kind"] in RAILS and not p.get("rel"):
            x, y, w, h = boxes[n["id"]]
            return (x + w if n["kind"] == "left_rail" else x), None
        return pin(n, name, source=source)

    def meets(pt, at):
        if at is None:
            return True
        tol = 4 * s
        return abs(pt[0] - at[0]) <= tol and (at[1] is None or abs(pt[1] - at[1]) <= tol)

    routes, bad_routes = [], 0
    for i, w in enumerate(net.get("wires", [])):
        a, b = by_id.get(w["from"][0]), by_id.get(w["to"][0])
        if a is None or b is None:
            continue
        pts = [(X(p[0]), Y(p[1])) for p in (w.get("points") or [])]
        if len(pts) >= 2:
            sp, tp = exact_pin(a, w["from"][1], True), exact_pin(b, w["to"][1], False)
            if (meets(pts[0], sp) and meets(pts[-1], tp)) or (meets(pts[0], tp) and meets(pts[-1], sp)):
                routes.append((i, w, a, b, pts))
                continue
            bad_routes += 1   # the stored route does not end on the pins it connects: not drawn along it
        routes.append((i, w, a, b, None))
    # a rail is drawn long enough to reach every connection made to it (some exports size it shorter)
    reach = {}
    for i, w, a, b, pts in routes:
        for end, other in ((a, b), (b, a)):
            if end["kind"] not in RAILS:
                continue
            if pts:
                ys = [p[1] for p in (pts[0], pts[-1]) if abs(p[0] - exact_pin(end, (w["from"] if end is a else w["to"])[1],
                                                                                end is a)[0]) <= 4 * s]
            else:
                ys = [pin(other, (w["to"] if end is a else w["from"])[1], source=end is not a)[1]]
            reach.setdefault(end["id"], []).extend(ys)
    longer = []
    for rid, ys in reach.items():
        x, y, w, h = boxes[rid]
        top, bottom = min([y] + [v - 6 for v in ys]), max([y + h] + [v + 6 for v in ys])
        if (top, bottom) != (y, y + h):
            boxes[rid] = (x, top, w, bottom - top)
            longer.append(rid)
    back, out = [], []   # change marks under everything else
    for i, w, a, b, pts in routes:
        stroke, _, sw = status_attrs(ws.get(i))
        if pts:
            d = "M" + "L".join("%.1f %.1f" % p for p in pts)
        else:
            approx_wires += len(w.get("points") or []) < 2
            if a["kind"] == "left_rail":
                tx, ty = pin(b, w["to"][1])
                sx, sy = pin(a, w["from"][1], ty, source=True)
            else:
                sx, sy = pin(a, w["from"][1], source=True)
                tx, ty = pin(b, w["to"][1], sy)
            mx = max(sx + 8, tx - 12) if tx > sx else sx + 8
            d = "M%.1f %.1fH%.1fV%.1fH%.1f" % (sx, sy, mx, ty, tx)
        cls = ' class="wire %s"' % ws[i] if ws.get(i) else ' class="wire"'
        title = "<title>%s</title>" % e("wire %s" % STATUS_TEXT[ws[i]]) if ws.get(i) else ""
        out.append('<path%s d="%s" stroke="%s" stroke-width="%s" fill="none">%s</path>' % (cls, d, stroke, sw, title))
    if bad_routes:
        notes.append("The route this export stores for %d connection(s) does not end on the pins it connects, so "
                     "Rungstone drew those connections as right-angle lines between the pins instead." % bad_routes)
    if longer:
        notes.append("The export sizes %d power rail(s) shorter than the connections made to them; the rail is "
                     "drawn long enough to reach them." % len(longer))
    for n in nodes:
        po_node(n, boxes[n["id"]], hl.get(n["id"]), out, s, back)
    if approx_wires:
        notes.append("This export stores no route for %d connection(s); Rungstone drew them as right-angle lines "
                     "between the pins. Which element connects to which is exact; the line routes are not the "
                     "editor's." % approx_wires)
    if approx_pins:
        notes.append("This export stores no pin positions for block(s) %s; their pins are placed by Rungstone in "
                     "the order the export lists them." % ", ".join(sorted(set(approx_pins))))
    notes.insert(0, "Drawn at the element positions and sizes stored in the export%s." % (
        " (scaled by %.2g)" % s if s != 1.0 else ""))
    width = max([b[0] + b[2] for b in boxes.values()] + [200]) + 140
    height = max([b[1] + b[3] for b in boxes.values()] + [60]) + PAD + 10
    for w in net.get("wires", []):
        for p in w.get("points") or []:
            width, height = max(width, X(p[0]) + 40), max(height, Y(p[1]) + 20)
    return svg_doc(width, height, back + out), notes


def block_side(n, right):
    """A block's pins on its left (inputs and in/outs) or right (outputs and in/outs) edge, in export order."""
    return [p for p in n.get("pins", []) if (p.get("dir") in ("out", "inout") if right else p.get("dir") != "out")]


def po_node(n, box, status, out, s, back=None):
    """Draw one element into `out`; a contact's or coil's change mark (which also takes in its name above it)
    goes into `back`, drawn under every element and wire, so it never covers a neighbour."""
    x, y, w, h = box
    back = out if back is None else back
    k = n["kind"]
    stroke, fill, sw = status_attrs(status)
    a = 'stroke="%s" stroke-width="%s"' % (stroke, sw)
    out.append('<g class="el %s%s">' % (k, (" " + status) if status else ""))
    if status:
        out.append("<title>%s</title>" % e("%s %s: %s" % (k, n.get("operand") or n.get("expr") or n.get("type") or "",
                                                         STATUS_TEXT[status])))

    def T(tx, ty, t, anchor="start", extra=""):
        out.append('<text x="%.1f" y="%.1f" %s text-anchor="%s" fill="%s"%s>%s</text>' % (tx, ty, FONT, anchor, stroke,
                                                                                        extra, e(t)))
    if k in ("left_rail", "right_rail"):
        # the bar sits on the side its connection points are on (the export's pins are on that edge)
        out.append('<rect x="%.1f" y="%.1f" width="4" height="%.1f" fill="%s"/>' % (x + w - 4 if k == "left_rail" else x, y, h, stroke))
    elif k in ("contact", "coil"):
        cy, mid = y + h / 2, x + w / 2
        if status:
            back.append('<rect class="mark-back" x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" '
                        'stroke="%s" stroke-dasharray="3 2"/>' % (x - 3, y - 18, w + 6, h + 22, fill, stroke))
        r = min(10, h / 2)
        if k == "contact":
            out.append('<path d="M%.1f %.1fH%.1fM%.1f %.1fV%.1fM%.1f %.1fV%.1fM%.1f %.1fH%.1f" fill="none" %s/>' % (
                x, cy, mid - 6, mid - 6, cy - r, cy + r, mid + 6, cy - r, cy + r, mid + 6, cy, x + w, a))
            if n.get("negated"):
                out.append('<path d="M%.1f %.1fL%.1f %.1f" %s/>' % (mid - 9, cy + r, mid + 9, cy - r, a))
            mark = {"rising": "P", "falling": "N"}.get(n.get("edge"), "")
        else:
            out.append('<path d="M%.1f %.1fH%.1fM%.1f %.1fH%.1f" %s/>' % (x, cy, mid - 9, mid + 9, cy, x + w, a))
            out.append('<path d="M%.1f %.1fQ%.1f %.1f %.1f %.1fM%.1f %.1fQ%.1f %.1f %.1f %.1f" fill="none" %s/>' % (
                mid - 5, cy - r, mid - 12, cy, mid - 5, cy + r, mid + 5, cy - r, mid + 12, cy, mid + 5, cy + r, a))
            mark = {"set": "S", "reset": "R"}.get(n.get("storage")) or ("/" if n.get("negated") else "") or \
                {"rising": "P", "falling": "N"}.get(n.get("edge"), "")
        if mark:
            T(mid, cy + 4, mark, "middle")
        T(mid, y - 5, n.get("operand") or "", "middle")
    elif k == "block":
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="2" fill="%s" %s/>' % (x, y, w, h, fill, a))
        if n.get("instance"):
            T(x + w / 2, y - 5, n["instance"], "middle")
        T(x + w / 2, y + 13, n.get("type") or "", "middle", ' font-weight="bold"')
        for side, pins in (("in", block_side(n, False)), ("out", block_side(n, True))):
            for i, p in enumerate(pins):
                py = y + p["rel"][1] * s if p.get("rel") else y + 24 + 16 * i
                label = ("NOT " if p.get("negated") else "") + (p.get("name") or "")
                if p.get("edge"):
                    label += " (%s)" % p["edge"]
                if side == "in":
                    T(x + 4, py + 4, label)
                else:
                    T(x + w - 4, py + 4, label, "end")
    elif k == "comment":
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#f6f8fa" stroke="%s" stroke-dasharray="4 3"/>'
                   % (x, y, w, h, stroke))
        for i, line in enumerate(chunks(n.get("text"), max(8, int(w / CHAR) - 1))):
            T(x + 4, y + 14 + 13 * i, line)
    else:
        label = {"jump": "JMP %s" % (n.get("target") or ""), "return": "RETURN",
                 "label": "%s:" % (n.get("name") or "")}.get(k) or n.get("expr") or n.get("name") or k
        if n.get("negated"):
            label = "NOT " + label
        rx = 8 if k in ("in_var", "out_var", "inout_var") else 2
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%d" fill="%s" %s/>' % (x, y, w, h, rx, fill, a))
        T(x + w / 2, y + h / 2 + 4, label, "middle")
    out.append("</g>")


def svg_doc(width, height, parts):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img">'
            '<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>%s</svg>'
            % (width, height, width, height, width, height, "".join(parts)))


def draw_net(net, fmt, hl=None, ws=None):
    """(svg, notes) for a drawable network."""
    if net.get("language") == "RLL":
        return rll_svg(net, hl, ws)
    return po_ld_svg(net, hl, ws)



# --------------------------------------------------------------------------
# Change marks: elements matched by what they are, so every changed element is marked and no unchanged one
# --------------------------------------------------------------------------

RAILS = ("left_rail", "right_rail")
LAYOUT = ("id", "pos", "size")


def element_label(n):
    """How an element is named on the page: Logix rung elements as their rung text, PLCopen ones by kind."""
    if n.get("type") and "pos" not in n and ("params" in n or n["kind"] in ("contact", "coil")):
        args = [n.get("operand") or ""] if n["kind"] in ("contact", "coil") else \
            [v for _, v in sorted((n.get("params") or {}).items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]) or 0))]
        return "%s(%s)" % (n["type"], ",".join(args))
    label = po_label(n)
    if n.get("negated"):
        label = "NOT " + label
    for a in ("edge", "storage", "literal"):
        if n.get(a):
            label += " (%s)" % (n[a] if a != "literal" else "literal")
    return label


def element_key(n):
    """Everything that makes an element what it is: all its fields but its id and drawing place."""
    k = dict((a, v) for a, v in n.items() if a not in LAYOUT and a != "pins")
    k["pins"] = [dict((a, v) for a, v in p.items() if a != "rel") for p in n.get("pins", [])]
    return json.dumps(k, sort_keys=True, default=str)


def element_identity(n):
    """Two leftover elements with the same identity are one element changed, not one removed and one added."""
    if n["kind"] in ("contact", "coil"):
        return (n["kind"], n.get("operand"))
    if n["kind"] == "block":
        return ("block", n.get("type"), n.get("instance") or (n.get("params") or {}).get("arg1"))
    return (n["kind"], n.get("expr") or n.get("name") or n.get("target"))


def in_order(net):
    nodes = list(net.get("nodes", []))
    if net.get("language") == "RLL":
        return nodes   # rung text order
    return sorted(nodes, key=lambda n: (tuple((n.get("pos") or [0, 0])[::-1]), n["id"]))


def pair_elements(o, n, ambiguous=None):
    """{old id: new id} for the elements that are the same element on both sides, and the changed pairs.
    ambiguous, when given, receives the groups of identical elements that can be paired more than one way."""
    A, B = in_order(o), in_order(n)
    ka, kb = [element_key(x) for x in A], [element_key(x) for x in B]
    pairs = {}
    for blk in difflib.SequenceMatcher(None, ka, kb, autojunk=False).get_matching_blocks():
        for j in range(blk.size):
            pairs[A[blk.a + j]["id"]] = B[blk.b + j]["id"]

    def place(x):
        return x.get("pos") or [0, 0]

    def pair_left(match):
        used = set(pairs.values())
        got = []
        for x in A:
            if x["id"] in pairs:
                continue
            cands = [y for y in B if y["id"] not in used and match(x, y)]
            if not cands:
                continue
            if o.get("language") != "RLL":   # the nearest one; in a rung, the next one in rung order
                cands.sort(key=lambda y: abs(place(y)[0] - place(x)[0]) + abs(place(y)[1] - place(x)[1]))
            pairs[x["id"]] = cands[0]["id"]
            used.add(cands[0]["id"])
            got.append(x["id"])
        return got
    pair_left(lambda x, y: element_key(x) == element_key(y))
    twins(o, n, pairs, ambiguous=ambiguous)
    changed = pair_left(lambda x, y: element_identity(x) == element_identity(y))
    return pairs, set(changed)


def link_changes(o, n, pairs):
    back = dict((v, k) for k, v in pairs.items())
    lo = links(o, set(pairs))
    ln = set((back[a], p, back[b], q) for a, p, b, q in links(n, set(back)))
    return len(lo ^ ln)


def twins(o, n, pairs, rounds=5, limit=720, ambiguous=None):
    """Identical elements (same kind, operands and modifiers) can be paired in more than one way, and the order or
    position alone cannot say which is which. Within each group of identical elements, keep the pairing under
    which the fewest connections change; among equal ones, the one that moves elements least (PLCopen), then the
    one in rung order. Every pairing of a group is tried when there are at most `limit` of them; a larger group
    is improved by exchanging partners two at a time until no exchange helps."""
    rll = o.get("language") == "RLL"
    groups = {}
    for side, net in ((0, o), (1, n)):
        for x in net.get("nodes", []):
            groups.setdefault(element_key(x), ([], []))[side].append(x["id"])
    if rll:   # a rung element's place is where it sits in the branch structure
        po, pn = rll_places(o), rll_places(n)
    else:
        po = dict((x["id"], x.get("pos") or [0, 0]) for x in o.get("nodes", []))
        pn = dict((x["id"], x.get("pos") or [0, 0]) for x in n.get("nodes", []))
    first = dict(pairs)
    group = set()   # the old ids of the group being paired (their places are compared)
    seen = {}   # the connections between kept elements depend only on which elements are kept

    def kept_links(side, net, keep):
        k = (side, frozenset(keep))
        if k not in seen:
            seen[k] = links(net, keep)
        return seen[k]

    def cost(p):
        back = dict((b, a) for a, b in p.items())
        lo = kept_links(0, o, set(p))
        ln = set((back[a], q, back[b], r) for a, q, b, r in kept_links(1, n, set(back)))
        if rll:
            far = sum(address_gap(po.get(a), pn.get(b)) for a, b in p.items() if a in group)
        else:
            far = sum(abs(po[a][0] - pn[b][0]) + abs(po[a][1] - pn[b][1]) for a, b in p.items() if a in group)
        return (len(lo ^ ln), far, len([a for a, b in p.items() if first.get(a) != b]))

    def tries(A, B, rest):
        if len(A) <= len(B):
            if count(len(B), len(A)) <= limit:
                for perm in itertools.permutations(B, len(A)):
                    yield dict(rest, **dict(zip(A, perm)))
                return
        elif count(len(A), len(B)) <= limit:
            for perm in itertools.permutations(A, len(B)):
                yield dict(rest, **dict(zip(perm, B)))
            return
        cur = dict((a, b) for a, b in pairs.items() if a in A)
        yield dict(rest, **anchored(A, B, rest))
        for a1, a2 in itertools.combinations(A, 2):   # exchange the partners of two, or give one's to the other
            t = dict(cur)
            b1, b2 = t.pop(a1, None), t.pop(a2, None)
            if b2 is not None:
                t[a1] = b2
            if b1 is not None:
                t[a2] = b1
            yield dict(rest, **t)
        for a in A:                                   # an unpaired new twin takes one's place
            for b in B:
                if b not in cur.values():
                    yield dict(rest, **dict(cur, **{a: b}))
    nbr_o, nbr_n = {}, {}
    for net, nbr in ((o, nbr_o), (n, nbr_n)):
        for w in net.get("wires", []):
            nbr.setdefault(w["from"][0], set()).add(("out", w["to"][0]))
            nbr.setdefault(w["to"][0], set()).add(("in", w["from"][0]))

    def anchored(A, B, rest):
        """Each twin paired with the one whose neighbours are the same elements (through the pairing so far):
        in a rung, the coil of its own branch leg, say."""
        sig_o = dict((a, set((d, rest.get(x)) for d, x in nbr_o.get(a, ()) if x in rest)) for a in A)
        sig_n = dict((b, set(nbr_n.get(b, ()))) for b in B)
        cand = sorted(((-len(sig_o[a] & sig_n[b]), i, j, a, b) for i, a in enumerate(A) for j, b in enumerate(B)))
        got, used = {}, set()
        for _, _, _, a, b in cand:
            if a not in got and b not in used:
                got[a] = b
                used.add(b)
        return got
    for _ in range(rounds):
        better = False
        for A, B in groups.values():
            if not A or not B or len(A) + len(B) < 3:
                continue
            rest = dict((a, b) for a, b in pairs.items() if a not in A)
            group.clear()
            group.update(A)
            best, low = None, cost(pairs)
            if low[0] == 0 and low[1] == 0:
                continue   # no connection changes and every twin keeps its place: nothing to improve
            for t in tries(A, B, rest):
                c = cost(t)
                if c < low:
                    best, low = t, c
            if best is not None:
                pairs.clear()
                pairs.update(best)
                better = True
        if not better:
            break
    if ambiguous is None:
        return
    # a group whose best pairing is not the only best one: which of its members changed cannot be told apart
    # (identical coils in parallel legs, say). In a rung, a twin's place in rung order is not an identity.
    for A, B in groups.values():
        if not A or not B or len(A) + len(B) < 3:
            continue
        rest = dict((a, b) for a, b in pairs.items() if a not in A)
        group.clear()
        group.update(A)
        want = cost(pairs)[:1 if rll else 2]
        ties = 0
        for t in tries(A, B, rest):
            if cost(t)[:1 if rll else 2] == want and t != pairs:
                ties += 1
                break
        if ties:
            ambiguous.append((set(A), set(B)))


def rll_places(net):
    """{element id: its address in the rung (series position, branch leg, position in the leg, ...)}."""
    out = {}
    try:
        tree = rll_tree(net.get("text") or "")
    except ValueError:
        return out

    def walk(items, at):
        for i, it in enumerate(items):
            if it[0] == "ins":
                out[it[1]] = at + (i,)
            else:
                for j, leg in enumerate(it[1]):
                    walk(leg, at + (i, j))
    walk(tree, ())
    return out


def address_gap(a, b):
    """How many parts of two rung addresses differ (series position, branch leg, ...): a twin is paired with the
    one in the same leg before one in another leg."""
    if a is None or b is None:
        return 99
    return sum(x != y for x, y in zip(a, b)) + abs(len(a) - len(b))


def count(m, k):
    """The number of ways to pair k of m elements in order (m! / (m - k)!)."""
    out = 1
    for i in range(m - k + 1, m + 1):
        out *= i
    return out


def links(net, keep, via=None):
    """The connections between kept elements, looking through the others (only those in `via`, when given):
    (from, pin, to, pin)."""
    outs = {}
    for w in net.get("wires", []):
        outs.setdefault(w["from"][0], []).append(w)
    found = set()
    for w0 in net.get("wires", []):
        if w0["from"][0] not in keep:
            continue
        todo, seen = [w0], set()
        while todo:
            w = todo.pop()
            t = w["to"][0]
            if t in keep:
                found.add((w0["from"][0], w0["from"][1], t, w["to"][1]))
            elif t not in seen and (via is None or t in via):
                seen.add(t)
                todo += outs.get(t, [])
    return found


def link_diff(o, n, pairs, still):
    """The connections that differ between the sides when the matched elements in `still` (old ids) are looked
    through like added and removed ones: (gone from old, new in new), in old ids. A changed connection that
    exists only through an added or removed element is that element's change (it is marked itself), so it is
    left out; one made by a wire, or through looked-through matched elements only, counts."""
    back = dict((v, k) for k, v in pairs.items())
    keep_o = set(a for a in pairs if a not in still)
    keep_n = set(pairs[a] for a in keep_o)
    still_n = set(pairs[a] for a in still)
    lo = links(o, keep_o)
    ln = set((back[a], p, back[b], q) for a, p, b, q in links(n, keep_n))
    ok_o = links(o, keep_o, via=set(still))
    ok_n = set((back[a], p, back[b], q) for a, p, b, q in links(n, keep_n, via=still_n))
    return (lo - ln) & ok_o, (ln - lo) & ok_n


def between(net, u, v, matched):
    """The matched elements on some path from u to v (u and v excluded), passing matched elements only."""
    outs, ins = {}, {}
    for w in net.get("wires", []):
        outs.setdefault(w["from"][0], set()).add(w["to"][0])
        ins.setdefault(w["to"][0], set()).add(w["from"][0])

    def reach(start, nxt):
        seen, todo = set(), [start]
        while todo:
            x = todo.pop()
            for y in nxt.get(x, ()):
                if y not in seen and y in matched:
                    seen.add(y)
                    todo.append(y)
        return seen
    return (reach(u, outs) & reach(v, ins)) - {u, v}


def explain(o, n, pairs, gone, new, limit=12):
    """The smallest set (one or two) of matched elements whose own placement explains every connection change:
    looking through them, the two sides connect the same way. Every equally small explanation is kept, so
    nothing that may have moved goes unmarked. None when no such set is found."""
    cand = sorted(set(x for a, p, b, q in gone | new for x in (a, b)
                      if x in pairs and next((m["kind"] for m in o["nodes"] if m["id"] == x), "") not in RAILS))
    if not cand or len(cand) > limit:
        return None
    for k in (1, 2):
        found = [set(c) for c in itertools.combinations(cand, k) if link_diff(o, n, pairs, set(c)) == (set(), set())]
        if found:
            return set().union(*found)
    return None


def exact_marks(o, n):
    """Marks for both drawings and the change list, from matching the elements of the two sides. "items" holds
    each sentence with the elements it is about ({"text", "old": [ids], "new": [ids]}); "lines" the sentences."""
    res = {"old": {}, "new": {}, "old_wires": {}, "new_wires": {}, "lines": [], "items": [], "counts": {}, "moved": []}

    def say(text, old=(), new=()):
        res["items"].append({"text": text, "old": list(old), "new": list(new)})
        res["lines"].append(text)
    if (o or {}).get("gaps") or (n or {}).get("gaps"):
        res["unread"] = True   # not read on one side at least: nothing of it is compared (its gaps say why)
        return res
    if o is None or n is None:
        side, net = ("new", n) if o is None else ("old", o)
        st = "added" if o is None else "removed"
        for x in net.get("nodes", []):
            if x["kind"] not in RAILS:
                res[side][x["id"]] = st
        res[side + "_wires"] = dict((i, st) for i in range(len(net.get("wires", []))))
        res["counts"] = {st: len(res[side])} if res[side] else {}
        for x in in_order(net):
            if x["kind"] not in RAILS:
                say("%s %s" % (st, element_label(x)), *(((), [x["id"]]) if o is None else ([x["id"]], ())))
        return res
    ambiguous = []
    pairs, changed = pair_elements(o, n, ambiguous)
    back = dict((v, k) for k, v in pairs.items())
    ob, nb = dict((x["id"], x) for x in o["nodes"]), dict((x["id"], x) for x in n["nodes"])
    removed = [x for x in in_order(o) if x["id"] not in pairs and x["kind"] not in RAILS]
    added = [x for x in in_order(n) if x["id"] not in back and x["kind"] not in RAILS]
    for x in removed:
        res["old"][x["id"]] = "removed"
        say("removed %s" % element_label(x), [x["id"]])
    for x in added:
        res["new"][x["id"]] = "added"
        say("added %s" % element_label(x), (), [x["id"]])
    for x in in_order(o):
        if x["id"] in changed:
            y = nb[pairs[x["id"]]]
            res["old"][x["id"]] = res["new"][y["id"]] = "changed"
            la, lb = element_label(x), element_label(y)
            fields = [(a, x.get(a), y.get(a)) for a in sorted(set(x).union(y))
                      if a not in LAYOUT and a != "pins" and x.get(a) != y.get(a)]
            if la != lb:
                say("changed %s -> %s" % (la, lb), [x["id"]], [y["id"]])
            else:
                say("changed %s: %s" % (la, "; ".join("%s %s -> %s" % (a, fmt_v(u), fmt_v(v)) for a, u, v in fields)
                                        or "its pins"), [x["id"]], [y["id"]])
    # connections, compared through the matching
    gone, new = link_diff(o, n, pairs, set())
    moved = explain(o, n, pairs, gone, new) if gone or new else set()
    if moved is None:   # no small explanation: every element at either end of a changed connection is marked
        moved = set(x for a, p, b, q in gone | new for x in (a, b) if ob[x]["kind"] not in RAILS)
    name = lambda i, p: "%s.%s" % (element_label(ob[i]), p)  # noqa: E731
    # a connection added beside a path that is still there bypasses the elements on that path (an empty branch
    # leg around a contact); one removed un-bypasses them. Those elements are marked, whatever else explains it.
    bypass = {}
    for what, links_, net, ids in (("now bypassed", new, n, pairs), ("no longer bypassed", gone, o, None)):
        for a, p, b, q in links_:
            u, v = (pairs[a], pairs[b]) if ids else (a, b)
            for x in between(net, u, v, set(back) if ids else set(pairs)):
                xo = back[x] if ids else x
                if ob[xo]["kind"] not in RAILS:
                    bypass.setdefault(xo, (what, a, b))
    for x in [m["id"] for m in in_order(o) if m["id"] in bypass]:
        what, a, b = bypass[x]
        for side, nid in (("old", x), ("new", pairs[x])):
            if res[side].get(nid) is None:
                res[side][nid] = "rewired"
        say("%s %s: a connection from %s to %s %s beside it" % (
            element_label(ob[x]), what, element_label(ob[a]), element_label(ob[b]),
            "now runs" if what == "now bypassed" else "no longer runs"), [x], [pairs[x]])
    moved = set(x for x in moved if x not in bypass)
    for x in [m["id"] for m in in_order(o) if m["id"] in moved]:
        for side, nid in (("old", x), ("new", pairs[x])):
            if res[side].get(nid) is None:
                res[side][nid] = "rewired"
        mine = [("removed", l) for l in sorted(gone) if x in (l[0], l[2])] + \
               [("added", l) for l in sorted(new) if x in (l[0], l[2])]
        detail = "; ".join("%s %s -> %s" % (what, name(a, p), name(b, q)) for what, (a, p, b, q) in mine)
        say("reconnected %s%s" % (element_label(ob[x]), (" (connection %s)" % detail) if detail else
                                  " (it sits in another place among the same elements)"), [x], [pairs[x]])
    # identical elements that can be paired more than one way: when one of them is marked, each is, so the
    # change is never shown on the wrong twin only
    for A, B in ambiguous:
        if not any(res["old"].get(a) for a in A) and not any(res["new"].get(b) for b in B):
            continue
        for side, ids in (("old", A), ("new", B)):
            for x in ids:
                res[side][x] = res[side].get(x) or "rewired"
        x = next(iter(sorted(A)))
        say("%s appears %d time(s) before and %d after; which of them changed cannot be told apart, so each is "
            "marked" % (element_label(ob[x]), len(A), len(B)), sorted(A), sorted(B))
    for x in in_order(o):
        y = nb.get(pairs.get(x["id"]))
        if y is not None and (x.get("pos"), x.get("size")) != (y.get("pos"), y.get("size")) and x["kind"] != "comment":
            res["moved"].append(element_label(x))
    # wires to draw marked: those of added or removed elements, and those with no counterpart on the other side
    direct_o = set((w["from"][0], w["from"][1], w["to"][0], w["to"][1]) for w in o.get("wires", []))
    direct_n = set((back.get(w["from"][0]), w["from"][1], back.get(w["to"][0]), w["to"][1]) for w in n.get("wires", []))
    for i, w in enumerate(o.get("wires", [])):
        k = (w["from"][0], w["from"][1], w["to"][0], w["to"][1])
        if w["from"][0] not in pairs or w["to"][0] not in pairs or k not in direct_n:
            res["old_wires"][i] = "removed"
    for i, w in enumerate(n.get("wires", [])):
        k = (back.get(w["from"][0]), w["from"][1], back.get(w["to"][0]), w["to"][1])
        if k[0] is None or k[2] is None or k not in direct_o:
            res["new_wires"][i] = "added"
    c = {"added": len(added), "removed": len(removed), "changed": len(changed),
         "reconnected": len([v for v in res["new"].values() if v == "rewired"])}
    res["counts"] = dict((k, v) for k, v in c.items() if v)
    if not res["lines"]:
        say("no element or connection changed: the same elements connect the same way")
    return res


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------

CSS = """
body{font:14px/1.45 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;color:#1f2328;margin:0;background:#f6f8fa}
main{max-width:1500px;margin:0 auto;padding:16px 24px 48px}
h1{font-size:22px;margin:8px 0}h2{font-size:18px;margin:28px 0 8px;padding-bottom:4px;border-bottom:1px solid #d0d7de}
h3{font-size:15px;margin:18px 0 6px}code,pre,.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px}
.note{background:#fff8c5;border:1px solid #d4a72c;border-radius:6px;padding:8px 12px;margin:8px 0}
.tiles{display:flex;flex-wrap:wrap;gap:10px;margin:12px 0}
.tile{flex:1 1 180px;background:#fff;border:1px solid #d0d7de;border-radius:6px;padding:10px 12px}
.tile b{display:block;font-size:24px}.tile.gap{border:2px solid #cf222e}.tile.att{border:2px solid #9a6700}
.panel{background:#fff;border:1px solid #d0d7de;border-radius:6px;margin:10px 0;overflow:hidden}
.panel.gaps{border:2px solid #cf222e}.panel.att{border:2px solid #9a6700}
.phead{padding:8px 12px;background:#f6f8fa;border-bottom:1px solid #d0d7de;font-weight:600}
.pbody{padding:8px 12px}
table{border-collapse:collapse;width:100%}td,th{border:1px solid #d0d7de;padding:4px 8px;vertical-align:top;text-align:left}
th{background:#f6f8fa}
.sides{display:grid;grid-template-columns:1fr 1fr;gap:0}.sides.stack{grid-template-columns:1fr}
.sides.stack .side{border-right:0;border-bottom:1px solid #d0d7de}
.side{border-right:1px solid #d0d7de;min-width:0}.side:last-child{border-right:0}
.side .lab{padding:4px 12px;font-weight:600;background:#f6f8fa;border-bottom:1px solid #d0d7de}
.side .draw{overflow-x:auto;padding:6px}.side .none{padding:18px 12px;color:#57606a;font-style:italic}
.comment{white-space:pre-wrap;background:#f6f8fa;border-left:3px solid #8c959f;padding:4px 8px;margin:6px 12px;font-size:13px}
.comment.diff{border-left-color:#9a6700;background:#fff8c5}
.badge{display:inline-block;border-radius:10px;padding:0 8px;font-size:12px;font-weight:600;margin-left:6px}
.b-added{background:#dafbe1;color:#1a7f37}.b-removed{background:#ffebe9;color:#cf222e}
.b-changed{background:#fff8c5;color:#9a6700}.b-text{background:#ddf4ff;color:#0969da}
.legend span{display:inline-block;margin-right:14px}.sw{display:inline-block;width:12px;height:12px;border:2px solid;vertical-align:-2px;margin-right:4px}
ul.changes{margin:6px 0;padding-left:20px}
pre{white-space:pre-wrap;word-break:break-all;margin:0}
.diff td{border:0;padding:0 8px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;white-space:pre-wrap;word-break:break-all}
.diff td.n{color:#57606a;text-align:right;width:1%;white-space:nowrap;user-select:none}
.diff tr.del td{background:#ffebe9}.diff tr.add td{background:#dafbe1}.diff tr.ctx td{color:#57606a}
.fallback{background:#ddf4ff;border:1px solid #54aeff;border-radius:6px;padding:6px 10px;margin:8px 12px}
.writes{margin:2px 0 8px}
.full{background:#fff;border:1px solid #d0d7de;border-radius:6px;padding:12px}
"""

CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'none'; script-src 'none'; form-action 'none'; base-uri 'none'"


class Page(object):
    def __init__(self, report, keep, labels):
        self.r = report
        self.keep = keep or {}
        self.labels = labels
        self.stats = {"drawn": 0, "text": 0, "drawn_rungs": [], "text_rungs": []}
        self.fmt = {}
        for side in ("old", "new"):
            for k, (_, fmt) in (self.keep.get("routines") or {}).get(side, {}).items():
                self.fmt.setdefault(k, {})[side] = fmt

    # ---- pieces
    def tile(self, n, what, cls=""):
        return '<div class="tile%s"><b>%d</b>%s</div>' % (" " + cls if cls else "", n, e(what))

    def gaps_section(self):
        gaps = self.r.get("gaps") or []
        titles = {"not_read": "Not read", "partly_read": "Read in part", "safety_excluded": "Safety-related (excluded on purpose)",
                  "never_compared": "Never compared by Rungstone"}
        out = ['<h2 id="not-read">Could not read or compare (%d)</h2>' % len(gaps),
               '<div class="panel gaps"><div class="phead">Nothing in these was compared. A change in them does not '
               'appear anywhere else on this page: review each one in its own tool.</div><div class="pbody">']
        if gaps:
            out.append("<table><tr><th>Kind</th><th>Side</th><th>What</th><th>Why</th><th>Bytes before/after</th></tr>")
            for g in gaps:
                out.append("<tr><td>%s</td><td>%s</td><td class=\"mono\">%s</td><td>%s</td><td>%s</td></tr>" % (
                    e(titles.get(g.get("kind"), g.get("kind"))), e(g.get("side")), e(g.get("what") or "(all projects)"),
                    e(g.get("why")), e(g.get("bytes") or "")))
            out.append("</table>")
        else:
            out.append("<p>Every file in both inputs was read.</p>")
        out.append("</div></div>")
        return out

    def attention_section(self):
        att = self.r.get("attention") or []
        out = ['<h2 id="attention">Needs the engineer\'s attention (%d)</h2>' % len(att),
               '<div class="panel att"><div class="pbody">']
        if att:
            out.append("<p>Found by names and rules, so this list can miss a change: read every change below.</p><ol>")
            for a in att:
                out.append("<li><b>%s</b>: %s%s</li>" % (e(a.get("where")), e(a.get("why")),
                                                         " (%s)" % e(a["ref"]) if a.get("ref") else ""))
            out.append("</ol>")
        else:
            out.append("<p>The rules found nothing to list here. That does not mean nothing important changed: read "
                       "every change below.</p>")
        out.append("</div></div>")
        return out

    def legend(self):
        return ('<p class="legend">%s</p>' % "".join(
            '<span><i class="sw" style="border-color:%s;background:%s"></i>%s</span>' % (COLORS[k][0], COLORS[k][1], e(t))
            for k, t in (("removed", "removed (before)"), ("added", "added (after)"), ("changed", "changed"),
                         ("rewired", "same element, connections changed"))))

    def comment_html(self, net, other):
        c = (net or {}).get("comment")
        if not c:
            return ""
        differs = other is not None and " ".join((other.get("comment") or "").split()) != " ".join(c.split())
        return '<div class="comment%s">%s%s</div>' % (" diff" if differs else "", "Comment changed: " if differs else "",
                                                     e(c))

    def network_card(self, routine, d, fmt_old, fmt_new):
        o, n = d["_nets"]
        m = exact_marks(o, n)
        num = d["new"] if d["new"] is not None else d["old"]
        kind = d.get("kind") or "network"
        word = "Rung" if kind == "rung" else kind.capitalize()
        ok_o, why_o = drawable(o, fmt_old)
        ok_n, why_n = drawable(n, fmt_new)
        status = d["status"]
        head = "%s %s" % (word, e(num))
        if status == "changed" and d.get("old") != d.get("new"):
            head = "%s %s (was %s)" % (word, e(d["new"]), e(d["old"]))
        out = ['<div class="panel net"><div class="phead">%s<span class="badge b-%s">%s</span> <span class="mono">%s</span></div>'
               % (head, e(status), e(status), e(summary(d, m)))]
        where = "%s %s %s" % (routine, word.lower(), num)
        if ok_o and ok_n:
            self.stats["drawn"] += 1
            self.stats["drawn_rungs"].append(where)
            cells, notes, widest = [], [], 0
            for side, net, fmt, hl, ws, other in (("Before", o, fmt_old, m["old"], m["old_wires"], n),
                                                  ("After", n, fmt_new, m["new"], m["new_wires"], o)):
                lab = "%s: %s" % (side, self.labels[0 if side == "Before" else 1])
                cell = ['<div class="side"><div class="lab">%s</div>' % e(lab)]
                if net is None:
                    cell.append('<div class="none">Not in this version (%s).</div>' % ("added" if side == "Before" else "removed"))
                    notes.append(None)
                else:
                    cell.append(self.comment_html(net, other))
                    svg, ns = draw_net(net, fmt, hl, ws)
                    widest = max(widest, int(re.match(r'<svg[^>]* width="(\d+)"', svg).group(1)))
                    notes.append(" ".join(ns))
                    cell.append('<div class="draw">%s</div>' % svg)
                cell.append("</div>")
                cells += cell
            # wide drawings go one above the other, like a unified diff, so neither needs scrolling sideways
            out.append('<div class="sides%s">' % (" stack" if widest > 680 else ""))
            out += cells
            out.append("</div>")
            given = [x for x in notes if x]
            if len(set(given)) == 1:
                layout = given[0]
            else:
                layout = " ".join("%s: %s" % (sd, x) for sd, x in zip(("Before", "After"), notes) if x)
            out.append('<div class="pbody"><div class="mono">Layout: %s</div>' % e(layout))
        else:
            self.stats["text"] += 1
            self.stats["text_rungs"].append(where)
            why = why_n if not ok_n else why_o
            out.append('<div class="fallback"><b>Not drawn, shown as text:</b> %s.</div>' % e(why))
            out.append('<div class="sides">')
            for side, net in (("Before", o), ("After", n)):
                out.append('<div class="side"><div class="lab">%s: %s</div>' % (side, e(self.labels[0 if side == "Before" else 1])))
                if net is None:
                    out.append('<div class="none">Not in this version.</div>')
                else:
                    out.append(self.comment_html(net, None))
                    out.append('<div class="draw"><pre>%s</pre></div>' % e(net_text(net)))
                out.append("</div>")
            out.append("</div><div class=\"pbody\">")
        lines = change_lines(d, m)
        if lines:
            out.append('<ul class="changes">%s</ul>' % "".join("<li>%s</li>" % e(x) for x in lines))
        texts = [(lbl, net.get("text")) for lbl, net in (("before", o), ("after", n)) if net and net.get("text") is not None]
        if texts:
            out.append('<div class="mono">%s</div>' % "".join("<div>Rung text %s: <code>%s</code></div>" % (lbl, e(t))
                                                              for lbl, t in texts))
        out.append("</div></div>")
        return out

    def graphical_section(self):
        out = ['<h2 id="ladder">Ladder and graphical logic (%d routine(s) changed)</h2>' % len(self.r["logic"]["graphical"]),
               self.legend(),
               '<p>Drawings are Rungstone\'s redrawing of what the exports hold, not a screenshot of the vendor editor. '
               'Check anything important in the vendor software.</p>']
        drawings = dict((k, diffs) for k, diffs in self.keep.get("drawings") or [])
        if not self.r["logic"]["graphical"]:
            out.append("<p>No graphical logic changed in what was compared.</p>")
        for c in self.r["logic"]["graphical"]:
            k = c["routine"]
            fm = self.fmt.get(k, {})
            out.append("<h3>%s <span class=\"mono\">(%s, %s)</span></h3>" % (
                e(k), e(c.get("language")), e(" / ".join(sorted(set(x for x in fm.values() if x))) or "?")))
            for g in c.get("graph_gaps") or []:
                out.append('<div class="fallback"><b>Not read from the export:</b> %s</div>' % e(g))
            if "content_digest" in (c.get("meta") or {}):
                dg = c["meta"]["content_digest"]
                out.append('<div class="fallback"><b>Compared by fingerprint only:</b> the graphical content changed '
                           '(%s -> %s) but is not read; see <a href="#not-read">Could not read or compare</a>.</div>'
                           % (e(dg.get("old")), e(dg.get("new"))))
            diffs = drawings.get(k) or []
            covered = set()
            for d in diffs:
                out += self.network_card(k, d, fm.get("old"), fm.get("new"))
                covered.add(("old", str(d.get("old"))))
                covered.add(("new", str(d.get("new"))))
            rest = []
            for h in c.get("hunks") or []:
                # a network's text lines are numbered <network>.<statement>
                key = (lambda x: str(x.get("number")).split(".")[0]) if h.get("kind") == "network" else \
                    (lambda x: str(x.get("number")))
                if h.get("op") == "comment" or not diffs or any(
                        (side, key(x)) not in covered for side in ("old", "new") for x in h.get(side) or []):
                    rest.append(h)
            if rest:
                if diffs:
                    out.append('<div class="fallback">Also changed in this routine, shown as text: rung comments, and '
                               'any rung text change without an element or wire change.</div>')
                elif all(h.get("op") == "comment" for h in rest):
                    out.append('<div class="fallback">Only rung comments changed in this routine; they are shown as '
                               'text below.</div>')
                elif self.read_as_graphs(k):
                    out.append('<div class="fallback">The rung text changed, but every rung holds the same elements '
                               'connected the same way (for example branch legs listed in another order), so there is '
                               'no element to mark in a drawing; the text change is below.</div>')
                elif not c.get("graph_gaps") and "content_digest" not in (c.get("meta") or {}):
                    out.append('<div class="fallback"><b>Not drawn, shown as text:</b> the rungs of this routine could '
                               'not all be read as rung structures, so the change is shown as rung text.</div>')
                    self.stats["text"] += len([h for h in rest if h.get("op") != "comment"])
                    self.stats["text_rungs"] += ["%s text hunk" % k for h in rest if h.get("op") != "comment"]
                out += hunks_table(rest)
            out += iface_list(c)
        return out

    def read_as_graphs(self, k):
        """True when both versions of routine k were read as rung structures without a gap."""
        for side in ("old", "new"):
            got = (self.keep.get("routines") or {}).get(side, {}).get(k)
            nets = gd.routine_graphs(got[0]) if got else []
            if not nets or any(x.get("gaps") for x in nets):
                return False
        return True

    def routines_section(self):
        lg = self.r["logic"]
        out = ['<h2 id="routines">Routines added and removed (%d added, %d removed)</h2>' % (len(lg["added"]), len(lg["removed"]))]
        if not (lg["added"] or lg["removed"]):
            out.append("<p>None.</p>")
            return out
        out.append("<p>Whole routines and POUs that exist on one side only. Their content is not drawn here; the "
                   "full report below lists what each one writes.</p><ul>")
        for st, items in (("added", lg["added"]), ("removed", lg["removed"])):
            for x in items:
                out.append('<li><span class="badge b-%s">%s</span> <b>%s</b> (%s, %s item(s)), writes: %s</li>' % (
                    st, st, e(x.get("routine")), e(x.get("kind")), e(x.get("items")), e(", ".join(x.get("writes") or []) or "nothing found")))
        out.append("</ul>")
        return out

    def textual_section(self):
        tx = self.r["logic"]["textual"]
        out = ['<h2 id="text">Structured Text and other textual logic (%d routine(s) changed)</h2>' % len(tx)]
        if not tx:
            out.append("<p>No textual logic changed in what was compared.</p>")
        for c in tx:
            out.append('<div class="panel"><div class="phead">%s <span class="mono">(%s)</span></div><div class="pbody">'
                       % (e(c["routine"]), e(c.get("language"))))
            out += hunks_table(c.get("hunks") or [])
            out += iface_list(c)
            out.append("</div></div>")
        return out

    def render(self, markdown):
        r = self.r
        sm = r["summary"]
        body = []
        body.append("<h1>What changed: %s &rarr; %s</h1>" % (e(r.get("before")), e(r.get("after"))))
        body.append('<div class="note">%s</div>' % e(r.get("note")))
        graph = self.graphical_section()
        textual = self.textual_section()
        g = sm.get("gaps") or {}
        tiles = [self.tile(sm.get("attention", 0), "need the engineer's attention", "att"),
                 self.tile(len(r.get("gaps") or []), "could not be read or compared: %d not read, %d read in part, %d "
                           "safety-related excluded, %d never compared" % (
                               g.get("not_read", 0), g.get("partly_read", 0), g.get("safety_excluded", 0),
                               g.get("never_compared", 0)), "gap"),
                 self.tile(self.stats["drawn"], "rungs and ladder networks drawn before and after"),
                 self.tile(self.stats["text"], "changed networks shown as text (not drawn)"),
                 self.tile(len(r["logic"]["textual"]), "textual routines changed")]
        body.append('<div class="tiles">%s</div>' % "".join(tiles))
        body.append('<p>Sections: <a href="#attention">attention</a> | <a href="#not-read">could not read or compare</a>'
                    ' | <a href="#ladder">ladder and graphical</a> | <a href="#routines">routines added and removed</a>'
                    ' | <a href="#text">textual logic</a> | <a href="#full">full report</a></p>')
        body += self.attention_section()
        body += self.gaps_section()
        body += graph
        body += self.routines_section()
        body += textual
        body.append('<h2 id="full">Full report</h2><p>The same text as the Markdown report: tags, data types, '
                    'declarations, tasks, I/O mapping, what else the change can reach, review questions and inputs.</p>')
        body.append('<div class="full"><pre>%s</pre></div>' % e(markdown))
        return ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
                "<meta http-equiv=\"Content-Security-Policy\" content=\"%s\">"
                "<meta name=\"referrer\" content=\"no-referrer\">"
                "<title>%s</title><style>%s</style></head><body><main>%s</main></body></html>\n"
                % (CSP, e("What changed: %s -> %s" % (r.get("before"), r.get("after"))), CSS, "\n".join(body)))


def net_text(net):
    try:
        return gm.describe([net], net)[0]
    except Exception as ex:  # the text description is a convenience; the change list above it is the record
        return "(no text description: %s)" % ex


def summary(d, m):
    c = m["counts"]
    if m.get("unread"):
        return "not compared: not read from the export"
    if not c and any(x.startswith("connection ") for x in m["lines"]):
        return "connections changed"
    if not c and m["moved"]:
        return "layout only (elements moved, nothing else changed)"
    if not c and d.get("status") in ("added", "removed"):
        return "an empty rung %s" % d["status"] if d.get("language") == "RLL" else "an empty network %s" % d["status"]
    return ", ".join("%d element%s %s" % (v, "" if v == 1 else "s", k) for k, v in sorted(c.items())) or \
        "no element or connection changes"


def fmt_v(v):
    if v is None:
        return "(none)"
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v)


def change_lines(d, m):
    """The change list of a card: what the element matching found (one source, the same as the marks), then what
    was not read. graph_diff's own lists key twins by their position, so they are not used here."""
    out = list(m["lines"])
    if m["moved"]:
        out.append("moved: %s" % ", ".join(m["moved"]))
    for g in d.get("gaps") or []:
        out.append("not read from the export (not compared): %s" % g)
    return out


def hunks_table(hunks):
    out = []
    for h in hunks:
        out.append('<table class="diff">')
        if h.get("op") == "comment":
            for side, cls, sign in (("old", "del", "-"), ("new", "add", "+")):
                for x in h.get(side) or []:
                    out.append('<tr class="%s"><td class="n">%s</td><td class="n">%s comment</td><td>%s</td></tr>'
                               % (cls, e(x.get("number")), sign, e(x.get("comment") or "(no comment)")))
            out.append("</table>")
            continue
        for x in h.get("context_before") or []:
            out.append('<tr class="ctx"><td class="n">%s</td><td class="n"> </td><td>%s</td></tr>' % (e(x.get("number")), e(x.get("text"))))
        for side, cls, sign in (("old", "del", "-"), ("new", "add", "+")):
            for x in h.get(side) or []:
                out.append('<tr class="%s"><td class="n">%s</td><td class="n">%s</td><td>%s</td></tr>'
                           % (cls, e(x.get("number")), sign, e(x.get("text"))))
        out.append("</table>")
        extra = []
        if h.get("writes"):
            extra.append("writes: %s" % ", ".join(h["writes"]))
        if h.get("writes_removed"):
            extra.append("no longer writes: %s" % ", ".join(h["writes_removed"]))
        if extra:
            out.append('<div class="mono writes">%s</div>' % e("; ".join(extra)))
    return out


def iface_list(c):
    items = ["%s: %s -> %s" % (x.get("name"), fmt_v(x.get("old")), fmt_v(x.get("new"))) for x in c.get("interface") or []]
    items += ["%s: %s -> %s" % (k, fmt_v(v.get("old")), fmt_v(v.get("new"))) for k, v in (c.get("meta") or {}).items()
              if k != "content_digest"]
    if not items:
        return []
    return ['<div>Interface and properties changed:</div><ul class="changes">%s</ul>' % "".join("<li class=\"mono\">%s</li>" % e(x) for x in items)]


def page(report, keep, markdown, labels=None):
    """(html text, stats) of the visual page for a change_report report."""
    labels = labels or (str(report.get("before")), str(report.get("after")))
    p = Page(report, keep, labels)
    return p.render(markdown), p.stats
