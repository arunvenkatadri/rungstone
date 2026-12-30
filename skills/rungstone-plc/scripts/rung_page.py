"""
rung_page.py - the what-changed report as one HTML page: changed ladder rungs drawn before and after, side by side.

change_report.py calls page() when --html is given. The page holds, in this order: what needs the engineer's
attention, everything that could not be read or compared (as prominent as the changes, never left out), the
changed ladder rungs drawn before and after with the changed elements marked, rung comments, added and removed
rungs, changed graphical networks that are not drawn (as text, with a note saying why), changed Structured Text
and other textual logic as a line diff, and the full Markdown report for everything else (tags, data types,
tasks, I/O, what else the change reaches, review questions, inputs).

Words and drawing together: under each pair of drawings, the sentences about that rung (what changed, element by
element, then the attention questions about it) are numbered, and each number sits on the element it is about, in
a second SVG laid over each drawing (class "layer": numbered badges and ghosts; the drawing itself holds the logic
only). A removed element leaves a ghost at its old place in the after drawing and an added one a ghost gap in the
before drawing, only where the same neighbours are next to each other on both sides. While the page is built,
cross_check() compares the sentences with the marks; where they disagree the rung says so and shows both.

Under each Logix rung its text is printed once, laid out by its branches (rung_text_html): before and after side
by side, the drawing's own marks and sentence numbers on the instructions, and the exact one-line text collapsed
under it. Each laid-out rung is checked against the exported text while the page is built; a rung that does not
read back exactly is shown as its one line with a note.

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
PLC file is escaped, so a hostile export cannot add markup or script to the page, and no name reads as another
(page_text.py: characters that show nothing, change direction or look like others).
"""

import difflib
import html
import itertools
import json
import re
import unicodedata

import change_invariants as ci
import graph_diff as gd
import graph_model as gm
import page_text as pt
import tag_data as td

CHAR = 6.8          # width of one character of the 11px monospace font (a little over, so text fits)
FONT = 'font-family="monospace" font-size="11"'
COLORS = {"added": ("#1a7f37", "#dafbe1"), "removed": ("#cf222e", "#ffebe9"), "changed": ("#9a6700", "#fff8c5"),
          "rewired": ("#8250df", "#fbefff"), None: ("#24292f", "#ffffff")}
# control-flow instructions (AFI, JMP, JSR, MCR, ...): light blue with an inner rounded frame; not a change mark
FLOW_FILL, FLOW_STROKE = "#ddf4ff", "#0969da"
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


tkey = gm.tkey    # a total order over ids and wires that may hold None


e = pt.esc          # a name, or a sentence with names in it
ec = pt.esc_text    # a comment, or other free text


WIDE = 12.0         # a full-width character (CJK, full-width forms) in the same font, rounded up


def text_w(s, raw=True):
    """The width of a text as the drawing shows it (raw: not yet put through e())."""
    s = pt.shown(s) if raw else s
    return int(sum(WIDE if unicodedata.east_asian_width(c) in ("W", "F") else CHAR for c in str(s or "")) + 0.5)


def chunks(s, n=48):
    """A long operand or expression split into lines of at most n characters (nothing is cut off)."""
    s = pt.words(s)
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
    """The rung as nested series and branches: [("ins", node id, mnemonic, args) | ("par", [legs], [indexes of ghost legs])]. Node ids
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
                items.append(("par", legs, []))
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
    if item[0] == "ghost":   # the room of the element it stands for
        return measure(("ins",) + tuple(item[1:4]))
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


class Geo(object):
    """What a drawing records for the layer drawn over it: where each element is, and where ghosts go."""
    def __init__(self):
        self.at = {}       # element id -> (x, y, w, h, line y or None, "cc" | "box" | "po")
        self.ghosts = []   # (status, element, x, y, w, h): the rung item or PLCopen node a ghost stands for
        self.wires = {}    # ghost id -> path of the dashed wires joining its ghost leg to the branch it was a leg of
        self.size = (0, 0)
        self.scale = 1.0


def draw_ins(item, x, y, w, hl, out, geo=None):
    _, nid, name, args = item
    mn = name.upper()
    status = hl.get(nid)
    stroke, fill, sw = status_attrs(status)
    ly = y + LINE
    a = 'stroke="%s" stroke-width="%s" fill="none"' % (stroke, sw)
    out.append('<g class="el%s" data-mnemonic="%s" data-id="%s">' % ((" " + status) if status else "", e(name), e(nid)))
    if geo is not None:
        if mn in RLL_CONTACT or mn in RLL_COIL:
            geo.at[nid] = (x, y, w, LINE + 22, ly, "cc")
        else:
            geo.at[nid] = (x + 8, ly - 14, w - 16, 22 + 16 * len(box_rows(mn, args)) + 8, ly, "box")
    flow = None if mn in RLL_CONTACT or mn in RLL_COIL else (
        (getattr(geo, "flow", None) or {}).get(nid) or gm.control_note(mn, args))
    if status or flow:
        out.append("<title>%s</title>" % e("; ".join(x for x in (
            "%s %s: %s" % (name, " ".join(args), STATUS_TEXT[status]) if status else "",
            "control-flow instruction: %s" % flow if flow else "") if x)))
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
               % (x + 8, top, w - 16, h, FLOW_FILL if flow and not status else fill, stroke, sw))
    if flow:   # a control-flow instruction: an inner rounded frame, so it does not read as a function block
        out.append('<rect class="flow" x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="6" fill="none" stroke="%s" '
                   'stroke-width="1"/>' % (x + 11, top + 3, w - 22, h - 6, FLOW_STROKE))
    out.append('<text x="%.1f" y="%.1f" %s text-anchor="middle" font-weight="bold" fill="%s">%s</text>'
               % (x + w / 2, top + 15, FONT, stroke, e(name)))
    lw = max([text_w(l) for l, _ in rows] + [0])
    for i, (label, value) in enumerate(rows):
        ry = top + 22 + 16 * i + 11
        if label:
            out.append('<text x="%.1f" y="%.1f" %s fill="%s">%s</text>' % (x + 13, ry, FONT, stroke, e(label)))
        out.append('<text x="%.1f" y="%.1f" %s fill="%s">%s</text>' % (x + 13 + (lw + 8 if lw else 0), ry, FONT, stroke, e(value)))
    out.append("</g>")


def draw(item, x, y, hl, out, geo=None):
    """Draw item with its top-left corner at x, y; returns its width."""
    if item[0] == "ghost":   # the rung wire runs straight through; the layer over the drawing shows the ghost
        w, h, L = measure(item)
        hline(x, x + w, y + L, out)
        if geo is not None:
            geo.ghosts.append((item[4], item, x, y, w, h))
        return w
    if item[0] == "ins":
        w, h, L = measure(item)
        draw_ins(item, x, y, w, hl, out, geo)
        return w
    if item[0] == "par":
        w, h, L = measure(item)
        legs = item[1]
        ghost_legs = item[2] if len(item) > 2 else ()
        ys, cy = [], y
        for i, leg in enumerate(legs):
            lw, lh, ll = measure_seq(leg)
            if i in ghost_legs:     # a leg that is not in this rung: its wires and ghosts go to the layer only
                if geo is not None:
                    first = len(geo.ghosts)
                    draw_seq(leg, x + BR, cy, hl, [], width=w - 2 * BR, geo=geo)
                    gl, yl = geo.ghosts[first:], cy + ll
                    # each ghost carries the piece of the leg's wire that leads into it; the first also the drop
                    # from the branch, the last also the wire on to the branch's far side
                    at = x + BR
                    for j, g in enumerate(gl):
                        d = ('M%.1f %.1fV%.1f' % (at, ys[-1], yl) if j == 0 else 'M%.1f %.1f' % (at, yl)) + \
                            'H%.1f' % g[2]
                        at = g[2] + g[4]
                        if j == len(gl) - 1:
                            d += 'M%.1f %.1fH%.1fV%.1f' % (at, yl, x + w - BR, ys[-1])
                        geo.wires[g[1][1]] = d
            else:
                ys.append(cy + ll)
                draw_seq(leg, x + BR, cy, hl, out, width=w - 2 * BR, geo=geo)
            cy += lh + VGAP
        hline(x, x + BR, ys[0], out)
        hline(x + w - BR, x + w, ys[0], out)
        if len(ys) > 1:    # one real leg (its other leg a ghost) is a plain series, with no branch lines
            out.append('<path d="M%.1f %.1fV%.1fM%.1f %.1fV%.1f" stroke="#24292f" stroke-width="1.3" fill="none"/>'
                       % (x + BR, ys[0], ys[-1], x + w - BR, ys[0], ys[-1]))
        return w
    return draw_seq(item, x, y, hl, out, geo=geo)


def draw_seq(items, x, y, hl, out, width=None, geo=None):
    w, h, L = measure_seq(items)
    width = width or w
    ly = y + L
    cx = x
    for it in items:
        iw, ih, il = measure(it)
        hline(cx, cx + GAP, ly, out)
        cx += GAP
        draw(it, cx, ly - il, hl, out, geo)
        cx += iw
    hline(cx, x + width, ly, out)
    return width


def rll_svg(net, hl=None, ws=None, geo=None, ghosts=None):
    """(svg, notes) of one Logix rung. ghosts: [("after" | "before", element id, [ghost items])], each put next
    to that element (see rll_ghosts); geo, when given, records where everything was drawn."""
    tree = rll_tree(net.get("text") or "")
    if ghosts:
        place_ghosts(tree, ghosts)
    marks = dict(hl or {})   # a rung's wires are drawn from its structure; the elements carry the marks
    w, h, L = measure_seq(tree)
    left, right = PAD + 4, PAD + 4 + w + 20   # the rung wire starts and ends on the rails
    out = []
    out.append('<rect x="%d" y="%d" width="4" height="%.1f" fill="#24292f"/>' % (PAD, PAD - 6, h + 12))
    draw_seq(tree, left, PAD, marks, out, width=w + 20, geo=geo)
    out.append('<rect x="%.1f" y="%d" width="4" height="%.1f" fill="#24292f"/>' % (right, PAD - 6, h + 12))
    width, height = right + PAD + 4, h + 2 * PAD
    if geo is not None:
        geo.size = (width, height)
    return svg_doc(width, height, out), ["Drawn from the rung text in the editor's order (series left to right, "
                                         "branches as stacked legs); spacing is Rungstone's own."]


def tree_seqs(tree, branches=None):
    """{element id: (the series it is in, its index there, whether that series is the rung's own)}.
    branches, when given, gets {id(series): the branch item it is a leg of}."""
    out = {}

    def walk(seq, top):
        for i, it in enumerate(seq):
            if it[0] == "ins":
                out[it[1]] = (seq, i, top)
            elif it[0] == "par":
                for leg in it[1]:
                    if branches is not None:
                        branches[id(leg)] = it
                    walk(leg, False)
    walk(tree, True)
    return out


def place_ghosts(tree, plan):
    """Put ghost items into a rung tree, each next to the element named in the plan."""
    for mode, anchor, items in plan:
        branches = {}
        got = tree_seqs(tree, branches).get(anchor)
        if got is None:
            continue
        seq, k, _ = got
        if mode == "leg":            # one more leg of the branch the anchor is in
            par = branches.get(id(seq))
            if par is not None:
                par[2].append(len(par[1]))
                par[1].append(items)
            continue
        if mode == "wrap":           # the anchor's run, as the one real leg of a branch whose other leg is a ghost
            run = len(items[0])
            seq[k:k + run] = [("par", [seq[k:k + run], items[1]], [1])]
            continue
        k = k + 1 if mode == "after" else k
        seq[k:k] = items


def ghost_plan(src, dst, gone, mapping, status):
    """Where each run of elements that exist on one side only can stand as a ghost on the other side: between
    the counterparts of the same two neighbours when those are next to each other there too, or at the same end of
    the rung. A whole branch leg of such elements stands as a ghost leg: under the same branch when the branch is
    still there, or under the run its one remaining leg became when that run is all there is of it. Anywhere else
    (a neighbour that changed or moved) there is no honest place, and no ghost is drawn."""
    branches = {}
    pos = tree_seqs(dst, branches)
    plan = []

    def whole_leg(leg):
        return leg and all(x[0] == "ins" and x[1] in gone for x in leg)

    def ghost_leg(it):
        """The plan entry for the legs of branch it that are gone as a whole, or None."""
        legs = it[1]
        dead = [leg for leg in legs if whole_leg(leg)]
        live = [leg for leg in legs if not whole_leg(leg)]
        if not dead or not live or any(x[0] != "ins" for leg in live for x in leg):
            return None
        if any(x[1] in gone or x[1] not in mapping for leg in live for x in leg):
            return None
        kept = [x[1] for leg in live for x in leg]
        there = [pos.get(mapping[x]) for x in kept]
        if not there or any(t is None for t in there):   # nothing but empty legs is left to place a ghost by
            return None
        ghosts = [[("ghost", x[1], x[2], x[3], status) for x in leg] for leg in dead]
        pars = set(id(branches.get(id(t[0]))) for t in there)
        if len(pars) == 1 and branches.get(id(there[0][0])) is not None:
            par = branches[id(there[0][0])]
            if len(par[1]) == len(live) and all(len(leg) == len(pl) for leg, pl in zip(live, par[1])):
                return [("leg", mapping[kept[0]], g) for g in ghosts]
            return None
        if len(live) == 1 and len(dead) == 1:
            seq, k = there[0][0], there[0][1]
            if all(t[0] is seq and t[1] == k + i for i, t in enumerate(there)):
                return [("wrap", mapping[kept[0]], ([None] * len(there), ghosts[0]))]
        return None

    def counterpart(it):
        if it is None or it[0] != "ins":
            return None
        return pos.get(mapping.get(it[1]))

    def visit(seq, top):
        i = 0
        while i < len(seq):
            it = seq[i]
            if it[0] == "par":
                plan.extend(ghost_leg(it) or [])
                for leg in it[1]:
                    if not whole_leg(leg):
                        visit(leg, False)
            if it[0] != "ins" or it[1] not in gone:
                i += 1
                continue
            j = i
            while j < len(seq) and seq[j][0] == "ins" and seq[j][1] in gone:
                j += 1
            prev, nxt = (seq[i - 1] if i else None), (seq[j] if j < len(seq) else None)
            p, q = counterpart(prev), counterpart(nxt)
            ghosts = [("ghost", x[1], x[2], x[3], status) for x in seq[i:j]]
            if prev is not None and nxt is not None:
                if p and q and p[0] is q[0] and q[1] == p[1] + 1:
                    plan.append(("after", mapping[prev[1]], ghosts))
            elif prev is not None:     # the end of the rung, after the same element on both sides
                if p and top and p[2] and p[1] == len(p[0]) - 1:
                    plan.append(("after", mapping[prev[1]], ghosts))
            elif nxt is not None:      # the start of the rung, before the same element on both sides
                if q and top and q[2] and q[1] == 0:
                    plan.append(("before", mapping[nxt[1]], ghosts))
            i = j
    visit(src, True)
    return plan


def rll_ghosts(o, n, pairs, m):
    """{"new": plan for the after drawing (ghosts of removed elements), "old": for the before drawing (ghost gaps
    where elements were added)}."""
    try:
        to, tn = rll_tree(o.get("text") or ""), rll_tree(n.get("text") or "")
    except ValueError:
        return {"old": [], "new": []}
    back = dict((v, k) for k, v in pairs.items())
    gone = set(x for x, st in m["old"].items() if st == "removed")
    new = set(x for x, st in m["new"].items() if st == "added")
    return {"new": ghost_plan(to, tn, gone, pairs, "removed"), "old": ghost_plan(tn, to, new, back, "added")}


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
# "derived" is the reader's own note that it made the pin, or its direction, from a wire (graph_model.Net.pin): the
# pin is drawn like any other, and its wire with it
PO_PIN_DRAWN = ("name", "dir", "rel", "negated", "edge", "derived")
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


def po_ld_svg(net, hl=None, ws=None, geo=None, ghosts=None):
    """(svg, notes) of one PLCopen LD body. ghosts: [(status, node)] of the other side, drawn as ghosts at their
    own positions where that place is free in this body; geo, when given, records where everything was drawn."""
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
    out = []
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
        cls = ' class="wire %s"' % e(ws[i]) if ws.get(i) else ' class="wire"'
        title = "<title>%s</title>" % e("wire %s" % STATUS_TEXT[ws[i]]) if ws.get(i) else ""
        out.append('<path%s d="%s" stroke="%s" stroke-width="%s" fill="none">%s</path>' % (cls, d, stroke, sw, title))
    if bad_routes:
        notes.append("The route this export stores for %d connection(s) does not end on the pins it connects, so "
                     "Rungstone drew those connections as right-angle lines between the pins instead." % bad_routes)
    if longer:
        notes.append("The export sizes %d power rail(s) shorter than the connections made to them; the rail is "
                     "drawn long enough to reach them." % len(longer))
    if geo is not None and boxes:
        geo.scale = s
        for n in nodes:
            x, y, w, h = boxes[n["id"]]
            geo.at[n["id"]] = (x, y, w, h, None, "po")
        lo_x, lo_y = min(b[0] for b in boxes.values()), min(b[1] for b in boxes.values())
        hi_x, hi_y = max(b[0] + b[2] for b in boxes.values()), max(b[1] + b[3] for b in boxes.values())
        taken = list(boxes.values())
        for status, g in ghosts or []:
            if not g.get("pos") or g["kind"] in RAILS:
                continue
            dw, dh = PO_DEFAULT.get(g["kind"], (60, 20))
            w, h = (g.get("size") or [dw, dh])[:2]
            gb = (X(g["pos"][0]), Y(g["pos"][1]), (w or dw) * s, (h or dh) * s)
            inside = lo_x <= gb[0] and gb[0] + gb[2] <= hi_x and lo_y <= gb[1] and gb[1] + gb[3] <= hi_y
            free = not any(min(gb[0] + gb[2], b[0] + b[2]) - max(gb[0], b[0]) > -4 and
                           min(gb[1] + gb[3], b[1] + b[3]) - max(gb[1], b[1]) > -4 for b in taken)
            if inside and free:   # its old (or new) place is empty here: the ghost cannot be read as an element
                geo.ghosts.append((status, g) + gb)
                taken.append(gb)
    # marked elements first, the lowest first: a mark's box (which takes in the name above a contact or coil)
    # then lies under every neighbour instead of covering it
    for n in sorted(nodes, key=lambda n: (not hl.get(n["id"]), -boxes[n["id"]][1])):
        po_node(n, boxes[n["id"]], hl.get(n["id"]), out, s)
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
    if geo is not None:
        geo.size = (width, height)
    return svg_doc(width, height, out), notes


def block_side(n, right):
    """A block's pins on its left (inputs and in/outs) or right (outputs and in/outs) edge, in export order."""
    return [p for p in n.get("pins", []) if (p.get("dir") in ("out", "inout") if right else p.get("dir") != "out")]


def po_node(n, box, status, out, s):
    x, y, w, h = box
    k = n["kind"]
    stroke, fill, sw = status_attrs(status)
    a = 'stroke="%s" stroke-width="%s"' % (stroke, sw)
    out.append('<g class="el %s%s" data-id="%s">' % (e(k), e(" " + status) if status else "", e(n["id"])))
    if status:
        out.append("<title>%s</title>" % e("%s %s: %s" % (k, n.get("operand") or n.get("expr") or n.get("type") or "",
                                                         STATUS_TEXT[status])))

    def T(tx, ty, t, anchor="start", extra="", e=e):
        out.append('<text x="%.1f" y="%.1f" %s text-anchor="%s" fill="%s"%s>%s</text>' % (tx, ty, FONT, anchor, stroke,
                                                                                        extra, e(t)))
    if k in ("left_rail", "right_rail"):
        # the bar sits on the side its connection points are on (the export's pins are on that edge)
        out.append('<rect x="%.1f" y="%.1f" width="4" height="%.1f" fill="%s"/>' % (x + w - 4 if k == "left_rail" else x, y, h, stroke))
    elif k in ("contact", "coil"):
        cy, mid = y + h / 2, x + w / 2
        if status:
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" stroke="%s" stroke-dasharray="3 2"/>'
                       % (x - 3, y - 18, w + 6, h + 22, fill, stroke))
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
            T(x + 4, y + 14 + 13 * i, line, e=ec)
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


def draw_net(net, fmt, hl=None, ws=None, geo=None, ghosts=None):
    """(svg, notes) for a drawable network."""
    if net.get("language") == "RLL":
        return rll_svg(net, hl, ws, geo, ghosts)
    return po_ld_svg(net, hl, ws, geo, ghosts)



# --------------------------------------------------------------------------
# Rockwell rung text, laid out by its branches (on the page, under each rung's sentences)
# --------------------------------------------------------------------------
# The rung text is cut only where rll_scan (the tokenizer the drawing and the comparison read the rung with)
# puts a token: each branch leg on its own line, indented by depth, the brackets (or BST, NXB, BND) on their own
# lines. Every character of the text is printed as it stands, in order: nothing is dropped, reordered, shortened
# or normalised. Leg numbers, "(empty leg)" and the sentence numbers are CSS-generated content, not page text,
# so copying the laid-out text gives the rung text plus line breaks. Before a rung is laid out, the page checks
# that its text with the layout's whitespace removed equals the rung text with whitespace removed, character by
# character; where it does not, or the rung is not read, the rung is shown as its one line with a note.

# what an instruction does, from the sets the drawing and the comparison already use: control-flow (drawn with
# an inner rounded frame), condition tests (contacts, and boxes that only read and compare), instructions that
# write (coils, and boxes whose operands say what they write), everything else
RT_KIND_TEXT = (("test", "condition test (XIC, XIO, compare boxes)"),
                ("write", "writes (coils, MOV, timers, math...; ONS, OSR and OSF, which test the rung and also write "
                          "their storage bit, are shown as writes so the write is not hidden)"),
                ("flow", "control flow (JMP, JSR, AFI, MCR...)"), ("other", "any other instruction (what it does "
                                                                              "is not read from its name)"))
# a name may hold any character outside ASCII (page_text.NAME), so its number on the page is that of the whole name
RT_LEX = re.compile(r"""(?P<s>'[^']*'?|"[^"]*"?)|(?P<n>(?<![\w.#])(?:[0-9]+(?:\.[0-9]+)?[eE][+-]?[0-9]+(?![%s])|[0-9][%s#.]*))|"""
                    r"""(?P<i>(?![0-9])[%s]+(?:[.:][%s]+)*)|(?P<o>.)""" % ((pt.NAME,) * 4), re.S)
RT_REPEAT = 3       # a member prefix (Tag.) found this often in a rung is dimmed there, on both sides
RT_MAX_DEPTH = 12   # branches nested deeper are shown as the one line: the indent would leave no room for the text
# Layout whitespace: only these characters may stand between two tokens and be shown as the layout's own space or
# line break. Any other character there (a no-break space, U+2028...) makes the rung fall back to its one line.
LAYOUT_WS = " \t\r\n"
NO_WS = re.compile(r"[ \t\r\n]+")
# Page-only: instructions the Logix instruction reference documents as writing an operand (a destination, an
# array, a control or a status structure) that graph_model.RLL_WRITES does not list. Used for the colour of the
# name only; the comparison and the Markdown report do not use it. SQRT is SQR's other spelling.
RT_WRITES_ALSO = ("SQRT", "GSV", "SSV", "MSG", "PID", "PIDE", "FAL", "FFL", "FFU", "LFL", "LFU", "BSL", "BSR", "SQO",
                  "SQL", "CTUD", "TONR", "TOFR", "RTOR", "SIZE", "SRT", "AVE", "STD", "DTOS", "STOD", "RTOS", "STOR",
                  "CONCAT", "MID", "DELETE", "INSERT", "UPPER", "LOWER", "ACS", "ASN", "ATN", "DEG", "RAD", "MVMT",
                  "BTDT", "DFF", "JKFF")


class NotLaidOut(ValueError):
    """A rung that was read but is shown as its one line (its message says why, as a sentence part)."""


def ins_kind(mn):
    mn = (mn or "").upper()
    if mn not in RLL_CONTACT and mn not in RLL_COIL and gm.control_note(mn) is not None:
        return "flow"
    if mn in RLL_CONTACT or mn in gm.RLL_READ_ONLY:
        return "test"
    if mn in RLL_COIL or mn in gm.RLL_WRITES or mn in RT_WRITES_ALSO:
        return "write"
    return "other"


def rung_lines(text):
    """The rung text as lines: [{"depth", "leg" (its number in its branch, on the leg's first line, else None),
    "kind" ("seq" | "open" | "close"), "segs": [(kind, start, end, (id, mnemonic) or None)]}], ids i1, i2... in
    text order as in rll_tree and graph_model.rll_graph. Raises ValueError where the drawing does."""
    text = text or ""
    rll_tree(text)                       # the same structure checks as the drawing (nesting, unclosed branch...)
    if gm.rll_depth(text) > RT_MAX_DEPTH:
        raise NotLaidOut("its branches are nested more than %d deep, too deep to indent readably" % RT_MAX_DEPTH)
    toks = gm.rll_scan(text, keep_case=True)
    # what lies between tokens is replaced by the layout's own space or line break: it must be layout whitespace
    # (after the last token, also the closing ";"), or the rung is shown as its one line
    gaps = [text[x[2]:y[1]] for x, y in zip([(None, 0, 0)] + toks, toks)]
    odd = set(c for g in gaps for c in g if c not in LAYOUT_WS)
    odd |= set(c for c in text[toks[-1][2] if toks else 0:] if c not in LAYOUT_WS + ";")
    if odd:
        raise NotLaidOut("the text holds %s between instructions, which the layout would show as a plain space"
                         % ", ".join("U+%04X" % ord(c) for c in sorted(odd)))
    lines, legs, depth, cur, n = [], [], 0, None, 0

    def line(leg=None, kind="seq"):
        lines.append({"depth": depth, "leg": leg, "kind": kind, "segs": []})
        return lines[-1]
    for tok, a, b in toks:
        k = tok[0]
        if k == "[":
            line(kind="open")["segs"].append(("open", a, b, None))
            depth += 1
            legs.append(1)
            cur = line(1)
        elif k == ",":
            legs[-1] += 1
            cur = line(legs[-1])
            cur["segs"].append(("next", a, b, None))
        elif k == "]":
            depth -= 1
            legs.pop()
            line(kind="close")["segs"].append(("close", a, b, None))
            cur = None
        else:
            n += 1
            if cur is None:
                cur = line()
            cur["segs"].append(("ins", a, b, ("i%d" % n, tok[1])))
    end = toks[-1][2] if toks else 0
    tail = text[end:]
    if tail.strip():                     # the closing ";" (only whitespace and ";" follow the last token)
        a = end + len(tail) - len(tail.lstrip())
        b = end + len(tail.rstrip())
        (lines[-1] if lines else line())["segs"].append(("tail", a, b, None))
    if not toks and not tail.strip() and text.strip():
        raise ValueError("no rung structure found")
    return lines


def rung_prefixes(*texts):
    """Member prefixes (Tag.) that repeat through a rung: found at least RT_REPEAT times in its operands."""
    count = {}
    for t in texts:
        for m in RT_LEX.finditer(t or ""):
            x = m.group("i")
            if x and "." in x and x.index(".") + 1 < len(x):
                p = x[:x.index(".") + 1]
                count[p] = count.get(p, 0) + 1
    return set(p for p, c in count.items() if c >= RT_REPEAT)


def operand_html(s, dim):
    out = []
    for m in RT_LEX.finditer(s):
        if m.group("s") is not None or m.group("n") is not None:
            out.append('<span class="k">%s</span>' % e(m.group(0)))
        elif m.group("i") is not None:
            x = m.group("i")
            p = x[:x.index(".") + 1] if "." in x else ""
            if p and p in dim and len(p) < len(x):
                out.append('<span class="dim">%s</span>%s' % (e(p), e(x[len(p):])))
            else:
                out.append(e(x))
        else:
            out.append(e(m.group(0)))
    return "".join(out)


def ins_html(t, mn, nid, status, nums, diff, dim):
    """One instruction exactly as written (t), its name coloured by what it does, its constants muted, a
    repeated member prefix dimmed, and, from the drawing's own marks, its change status and sentence numbers;
    diff: the operand indexes (and "name") the comparison's sentence names as changed."""
    m = re.match(r"([A-Za-z_][\w.:]*)(\s*\()", t)
    name_end = m.end(1) if m else len(t)
    kind = ins_kind(mn)
    name = '<span class="nm%s">%s</span>' % (" od" if "name" in diff else "", e(t[:name_end]))
    body = ""
    if m:
        inner_at, inner = m.end(), t[m.end():len(t) - 1]
        body = e(t[name_end:inner_at])
        at = 0
        for k, (a, b) in enumerate(gm.arg_spans(inner)):
            body += e(inner[at:a])
            piece = operand_html(inner[a:b], dim)
            body += '<span class="od">%s</span>' % piece if k in diff else piece
            at = b
        body += e(inner[at:]) + e(t[len(t) - 1:])
    marks = "".join('<span class="tn %s" data-n="%d"></span>' % (e(kd), k) for k, kd in nums)
    return '<span class="ins k-%s%s" data-id="%s">%s%s</span>%s' % (
        e(kind), e(" st-" + status) if status else "", e(nid), name, body, marks)


def rung_text_html(text, hl=None, nums=None, diffs=None, dim=()):
    """(html, None) of a rung's text laid out by its branches, or (None, why) when it is shown as one line.
    hl: {id: status} as the drawing marks it; nums: {id: [(number, kind)]} as the drawing's badges; diffs:
    {id: operand indexes the change names}."""
    text = text if text is not None else ""
    hl, nums, diffs = hl or {}, nums or {}, diffs or {}
    try:
        lines = rung_lines(text)
    except NotLaidOut as ex:
        return None, str(ex)
    except ValueError as ex:
        return None, "the rung text was not read as a rung structure (%s)" % ex
    out, open_d = [], 0
    for at, ln in enumerate(lines):
        while open_d < ln["depth"]:
            out.append('<div class="br">')
            open_d += 1
        while open_d > ln["depth"]:
            out.append("</div>")
            open_d -= 1
        parts = []
        for kind, a, b, ins in ln["segs"]:
            t = text[a:b]
            if kind == "ins":
                parts.append(ins_html(t, ins[1], ins[0], hl.get(ins[0]), nums.get(ins[0], ()), diffs.get(ins[0], ()),
                                      dim))
            elif kind == "tail":
                parts.append('<span class="end">%s</span>' % e(t))
            else:
                parts.append('<span class="brk">%s</span>' % e(t))
        cls = ["ln"]
        if ln["kind"] != "seq":
            cls.append("bk")
        if ln["leg"] is not None:
            cls.append("leg")
            after = lines[at + 1] if at + 1 < len(lines) else {"kind": None}
            if not any(s[0] == "ins" for s in ln["segs"]) and not (after["kind"] == "open" and after["depth"] == ln["depth"]):
                cls.append("empty")
        out.append('<div class="%s"%s>%s</div>' % (" ".join(cls), ' data-leg="%d"' % ln["leg"] if ln["leg"] else "",
                                                   " ".join(parts)))
    out.append("</div>" * open_d)
    markup = '<div class="rt">%s</div>' % "".join(out)
    # the rule: the laid-out text, its layout whitespace removed, is the rung text with its whitespace removed
    shown = html.unescape(re.sub(r"<[^>]*>", "", markup))
    if NO_WS.sub("", shown) != NO_WS.sub("", pt.shown(text)):
        return None, "laid out, the rung text did not read back exactly as exported, so it is shown as exported"
    return markup, None


def layout_bug(ex):
    return "the page could not lay this rung out (%s: %s), so it is shown as exported" % (type(ex).__name__, ex)


def operand_diffs(o, n, m):
    """{"old": {id: indexes}, "new": {id: indexes}} of each element the comparison marks changed: the operands
    (by position, and "name" for the instruction) whose values differ between the two paired elements, the
    same fields its "changed" sentence names."""
    out = {"old": {}, "new": {}}
    if not o or not n:
        return out
    ob, nb = dict((x["id"], x) for x in o["nodes"]), dict((x["id"], x) for x in n["nodes"])
    for x, y in (m.get("pairs") or {}).items():
        if m["old"].get(x) != "changed" or m["new"].get(y) != "changed" or x not in ob or y not in nb:
            continue
        a, b, got = ob[x], nb[y], set()
        if (a.get("type") or "").upper() != (b.get("type") or "").upper():
            got.add("name")
        if "operand" in a or "operand" in b:
            if a.get("operand") != b.get("operand"):
                got.add(0)
        pa, pb = a.get("params") or {}, b.get("params") or {}
        for k in set(pa) | set(pb):
            if pa.get(k) != pb.get(k) and re.match(r"arg\d+$", k):
                got.add(int(k[3:]) - 1)
        out["old"][x] = out["new"][y] = got
    return out


def ids_line_up(net, text):
    """True when the element ids of a rung's graph name the same instructions as the laid-out text (so a mark or
    number goes on the instruction the drawing puts it on)."""
    try:
        toks = [t for t, _, _ in gm.rll_scan(text or "", keep_case=True) if t[0] == "ins"]
    except ValueError:
        return False
    nodes = dict((x["id"], x) for x in (net or {}).get("nodes", []))
    return all(("i%d" % k) in nodes and (nodes["i%d" % k].get("type") or "").upper() == t[1].upper()
               for k, t in enumerate(toks, 1))


# --------------------------------------------------------------------------
# Change marks: elements matched by what they are, so every changed element is marked and no unchanged one
# --------------------------------------------------------------------------

RAILS = ("left_rail", "right_rail")
LAYOUT = ("id", "pos", "size", "spelled")   # not what an element is: where it is drawn, how its name is written


def element_label(n):
    """How an element is named on the page: Logix rung elements as their rung text, PLCopen ones by kind."""
    if n.get("type") and "pos" not in n and ("params" in n or n["kind"] in ("contact", "coil", "block")):
        args = [n.get("operand") or ""] if n["kind"] in ("contact", "coil") else \
            [v for _, v in sorted((n.get("params") or {}).items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]) or 0))]
        return "%s(%s)" % (n.get("spelled") or n["type"], ",".join(args))
    label = po_label(n)
    if n.get("negated"):
        label = "NOT " + label
    for a in ("edge", "storage", "literal"):
        if n.get(a):
            label += " (%s)" % (n[a] if a != "literal" else "literal")
    return label


def element_key(n):
    """Everything that makes an element what it is: all its fields but its id and drawing place, its pins as the
    export stores them (a pin the reader made from a wire is that wire's), and a comment's anchor apart (an
    element id: compared through the pairing, anchor_changes)."""
    k = dict((a, v) for a, v in n.items() if a not in LAYOUT and a not in ("pins", "attached_to"))
    k["pins"] = gm.stored_pins(n)
    return json.dumps(k, sort_keys=True, default=str)


def short_text(x):
    """A comment's text in a few words, for a sentence about it."""
    t = pt.words(x.get("text"))
    return '"%s"' % (t if len(t) <= 40 else t[:37] + "...")


def anchor_changes(o, n, pairs):
    """Paired comments now attached to another element: [(old id, new id)]. Anchors are element ids, so they are
    compared through the pairing (the old anchor's partner against the new anchor)."""
    ob, nb = dict((x["id"], x) for x in o["nodes"]), dict((x["id"], x) for x in n["nodes"])
    out = []
    for a, b in sorted(pairs.items(), key=lambda kv: tkey(kv[0])):
        x, y = ob.get(a), nb.get(b)
        if x is None or y is None or not (x.get("attached_to") or y.get("attached_to")):
            continue
        was, now = x.get("attached_to"), y.get("attached_to")
        if (pairs.get(was) if was is not None else None) != now or (was is None) != (now is None):
            out.append((a, b))
    return out


def context_label(net, i):
    """An element named as on the page; when another element on that side has the same name, with its connections
    ("input variable A [-> block T1.TimerEnable]"). (name, True) when even that does not tell it apart from another
    element."""
    by = dict((m["id"], m) for m in net["nodes"])

    def ctx(j):
        out = []
        for w in net.get("wires", []):
            if w["from"][0] == j and w["to"][0] in by:
                out.append("-> %s.%s" % (element_label(by[w["to"][0]]), gm.pin_label(w["to"][1])))
            if w["to"][0] == j and w["from"][0] in by:
                out.append("<- %s.%s" % (element_label(by[w["from"][0]]), gm.pin_label(w["from"][1])))
        return ", ".join(sorted(out))
    label = element_label(by[i])
    same = [m["id"] for m in net["nodes"] if m["kind"] != "comment" and element_label(m) == label]
    if len(same) < 2 or by[i]["kind"] in RAILS:   # a power rail is one rail, however many pieces it is drawn in
        return label, False
    mine = ctx(i)
    twin = sum(1 for j in same if ctx(j) == mine) > 1
    return ("%s [%s]" % (label, mine) if mine else "%s [not connected]" % label), twin


def anchor_label(net, anchor):
    """The element a comment is attached to, named as on the page (context_label)."""
    if anchor is None:
        return None, False
    if anchor not in set(m["id"] for m in net["nodes"]):
        return "an element not in the network (id %s)" % anchor, False
    return context_label(net, anchor)


def connection_detail(o, mine):
    """The connections removed and added at an element, in words. An end that shares its name with another element
    is named by its connections before the change ("block ADD [-> output variable X.in, <- input variable A.out]");
    when even that reads the same, the sentence says that this page cannot tell which of the copies it is."""
    twins = []

    def named(i, p):
        label, twin = context_label(o, i)
        if twin:
            twins.append(element_label(dict((m["id"], m) for m in o["nodes"])[i]))
        return "%s.%s" % (label, gm.pin_label(p))
    text = "; ".join("%s %s -> %s" % (what, named(a, p), named(b, q)) for what, (a, p, b, q) in mine)
    if twins:
        text += ("; %s: identical copies, their own connections included, so this page cannot tell which copy it "
                 "is" % ", ".join(sorted(set(twins))))
    return text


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
    return sorted(nodes, key=lambda n: tkey((tuple((n.get("pos") or [0, 0])[::-1]), n["id"])))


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


# the most work the pairing of identical elements may do for one rung or network: elements and connections visited
# while comparing pairings (a few seconds of work); past it, pairing stops where it is and every group of
# identical elements is marked as not told apart, with a sentence saying so (no input runs the pairing unbounded)
PAIRING_WORK_LIMIT = 10000000


class PairingOverLimit(Exception):
    pass


OVER_LIMIT = "over the pairing work limit"   # put in `ambiguous` when the limit was reached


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
    work = [0]
    size = len(o.get("wires", [])) + len(n.get("wires", [])) + len(o.get("nodes", [])) + len(n.get("nodes", []))

    def spend(units):
        work[0] += units
        if work[0] > PAIRING_WORK_LIMIT:
            raise PairingOverLimit()

    def kept_links(side, net, keep):
        k = (side, frozenset(keep))
        if k not in seen:
            spend(size)
            seen[k] = links(net, keep, spend=spend)
        return seen[k]

    def cost(p):
        spend(2 * len(p))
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
    try:
        improve(groups, pairs, rounds, tries, cost, group)
        if ambiguous is not None:
            ties(groups, pairs, tries, cost, group, ambiguous)
    except PairingOverLimit:
        if ambiguous is not None:   # stopped where it was: every group of identical elements is marked as not told apart
            ambiguous.append(OVER_LIMIT)
            for A, B in groups.values():
                if A and B and len(A) + len(B) >= 3:
                    ambiguous.append((set(A), set(B)))


def improve(groups, pairs, rounds, tries, cost, group):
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


def ties(groups, pairs, tries, cost, group, ambiguous):
    # a group whose best pairing is not the only best one: which of its members changed cannot be told apart
    # (identical coils in parallel legs, say). Ties count the connections and the place (in a rung, the branch
    # address: series position, leg, position in the leg), so twins in series are told apart by where they are.
    for A, B in groups.values():
        if not A or not B or len(A) + len(B) < 3:
            continue
        rest = dict((a, b) for a, b in pairs.items() if a not in A)
        group.clear()
        group.update(A)
        want = cost(pairs)[:2]
        ties = 0
        for t in tries(A, B, rest):
            if cost(t)[:2] == want and t != pairs:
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


def links(net, keep, via=None, spend=None):
    """The connections between kept elements, looking through the others (only those in `via`, when given):
    (from, pin, to, pin). spend, when given, is told the work done (in steps of 1000 wires followed)."""
    outs = {}
    steps = 0
    for w in net.get("wires", []):
        outs.setdefault(w["from"][0], []).append(w)
    found = set()
    for w0 in net.get("wires", []):
        if w0["from"][0] not in keep:
            continue
        todo, seen = [w0], set()
        while todo:
            w = todo.pop()
            steps += 1
            if spend is not None and steps >= 1000:
                spend(steps)
                steps = 0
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
                      if x in pairs and next((m["kind"] for m in o["nodes"] if m["id"] == x), "") not in RAILS),
                  key=tkey)
    if not cand or len(cand) > limit:
        return None
    for k in (1, 2):
        found = [set(c) for c in itertools.combinations(cand, k) if link_diff(o, n, pairs, set(c)) == (set(), set())]
        if found:
            return set().union(*found)
    return None


def order_as_compared(net):
    """The network with each element's stored execution order as the page compares it (graph_diff.stored_positions:
    order 0 on more than one element is the same as none)."""
    pos = gd.stored_positions(dict((x["id"], x.get("order")) for x in net.get("nodes", [])))
    nodes = []
    for x in net.get("nodes", []):
        y = dict((k, v) for k, v in x.items() if k != "order")
        if pos[x["id"]] is not None:
            y["order"] = pos[x["id"]]
        nodes.append(y)
    return dict(net, nodes=nodes)


def exact_marks(o, n, aliases=None):
    """Marks for both drawings and the change list, from matching the elements of the two sides. "items" holds
    each sentence with the elements it is about ({"text", "old": [ids], "new": [ids]}); "lines" the sentences."""
    res = {"old": {}, "new": {}, "old_wires": {}, "new_wires": {}, "lines": [], "items": [], "counts": {}, "moved": [],
           "pairs": {}}

    def say(text, old=(), new=()):
        res["items"].append({"text": text, "old": list(old), "new": list(new)})
        res["lines"].append(text)
    if ((o or {}).get("gaps") or (n or {}).get("gaps")) and "text" in (o or n or {}):
        res["unread"] = True   # a rung whose text was not read: nothing of it is compared (its gaps say why)
        return res
    src_o, src_n = o, n   # as read, for the safety net
    if o is not None and n is not None and "text" not in o and "text" not in n:
        o, n = order_as_compared(o), order_as_compared(n)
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
    res["pairs"] = pairs
    back = dict((v, k) for k, v in pairs.items())
    ob, nb = dict((x["id"], x) for x in o["nodes"]), dict((x["id"], x) for x in n["nodes"])
    # a power rail added or removed is said too, as exactly that (in a changed network the rail is part of it)
    removed = [x for x in in_order(o) if x["id"] not in pairs]
    added = [x for x in in_order(n) if x["id"] not in back]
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
                      if a not in LAYOUT and a not in ("pins", "attached_to") and x.get(a) != y.get(a)]
            words = ["%s %s -> %s" % (a, fmt_v(u), fmt_v(v)) if fmt_v(u) != fmt_v(v) else
                     "%s %r -> %r (the same when written out, stored differently)" % (a, u, v) for a, u, v in fields]
            if gm.stored_pins(x) != gm.stored_pins(y):
                if gm.pins_text(x) != gm.pins_text(y):
                    words.append("pins %s -> %s" % (gm.pins_text(x), gm.pins_text(y)))
                else:   # the same pin names and directions: say what differs on them (negation, edge, left open)
                    words += gm.pin_differences(x, y)
            if la != lb:
                say("changed %s -> %s" % (la, lb), [x["id"]], [y["id"]])
            else:
                say("changed %s: %s" % (la, "; ".join(words) or "its stored form (%s)" % "; ".join(
                    "%s %r -> %r" % (k, x.get(k), y.get(k)) for k in sorted(set(x).union(y))
                    if k not in LAYOUT and x.get(k) != y.get(k))), [x["id"]], [y["id"]])
    anchored = anchor_changes(o, n, pairs)
    for a, b in anchored:   # a comment attached to another element: said as exactly that
        res["old"][a] = res["new"][b] = "changed"
        (was, tw_a), (now, tw_b) = anchor_label(o, ob[a].get("attached_to")), anchor_label(n, nb[b].get("attached_to"))
        twin = was if (tw_a or tw_b) and was == now else None
        say(gd.anchor_words("comment %s" % short_text(ob[a]), was, now, twin), [a], [b])
        res["items"][-1]["own"] = True
    # connections, compared through the matching
    gone, new = link_diff(o, n, pairs, set())
    moved = explain(o, n, pairs, gone, new) if gone or new else set()
    if moved is None:   # no small explanation: every element at either end of a changed connection is marked
        moved = set(x for a, p, b, q in gone | new for x in (a, b) if ob[x]["kind"] not in RAILS)
    name = lambda i, p: "%s.%s" % (element_label(ob[i]), gm.pin_label(p))  # noqa: E731
    # a connection added beside a path that is still there bypasses the elements on that path (an empty branch
    # leg around a contact); one removed un-bypasses them. Those elements are marked, whatever else explains it.
    bypass = {}
    for what, links_, net, ids in (("now bypassed", new, n, pairs), ("no longer bypassed", gone, o, None)):
        for a, p, b, q in sorted(links_, key=tkey):   # the first one found is the one the sentence names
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
        mine = [("removed", l) for l in sorted(gone, key=tkey) if x in (l[0], l[2])] + \
               [("added", l) for l in sorted(new, key=tkey) if x in (l[0], l[2])]
        detail = connection_detail(o, mine)
        say("reconnected %s%s" % (element_label(ob[x]), (" (connection %s)" % detail) if detail else
                                  " (it sits in another place among the same elements)"), [x], [pairs[x]])
    # an added or removed Logix element with an identical twin beside it: any of them may be the one
    if (o.get("language"), n.get("language")) == ("RLL", "RLL"):
        for x in added:   # only a kept twin can be mistaken for it
            cands = [c for c in gm.twin_candidates(n, x["id"]) if c in back]
            if cands:
                ambiguous.append((set(back[c] for c in cands if c in back), set([x["id"]] + cands)))
        for x in removed:
            cands = [c for c in gm.twin_candidates(o, x["id"]) if c in pairs]
            if cands:
                ambiguous.append((set([x["id"]] + cands), set(pairs[c] for c in cands if c in pairs)))
    # identical elements that can be paired more than one way: when one of them is marked, each is, so the
    # change is never shown on the wrong twin only
    if OVER_LIMIT in ambiguous:
        ambiguous = [x for x in ambiguous if x != OVER_LIMIT]
        res["over_limit"] = True
        say("this %s holds so many identical elements that Rungstone stopped pairing them at its work limit (%d steps): "
            "each identical element that may have changed is marked, and the connections listed may be more than "
            "changed" % (o.get("kind") or "network", PAIRING_WORK_LIMIT))
    for A, B in ambiguous:
        if not any(res["old"].get(a) for a in A) and not any(res["new"].get(b) for b in B):
            continue
        for side, ids in (("old", A), ("new", B)):
            for x in sorted(ids, key=tkey):
                res[side][x] = res[side].get(x) or "rewired"
        if not A or not B:   # a twin with no kept counterpart is plainly added or removed already
            continue
        x = min(A, key=tkey)
        say("%s appears %d time(s) before and %d after; which of them changed cannot be told apart, so each is "
            "marked" % (element_label(ob[x]), len(A), len(B)), sorted(A, key=tkey), sorted(B, key=tkey))
    for x in in_order(o):
        y = nb.get(pairs.get(x["id"]))
        if y is not None and (x.get("pos"), x.get("size")) != (y.get("pos"), y.get("size")) and x["kind"] != "comment":
            res["moved"].append(element_label(x))
    # a connection that is still there but is now another kind of wire (a feedback wire, a jump): said as that
    kinds_o, kinds_n, rekind = {}, {}, []
    for w in o.get("wires", []):
        kinds_o.setdefault((w["from"][0], w["from"][1], w["to"][0], w["to"][1]), []).append(gd.wire_kind(w))
    for w in n.get("wires", []):
        kinds_n.setdefault((back.get(w["from"][0]), w["from"][1], back.get(w["to"][0]), w["to"][1]), []).append(
            gd.wire_kind(w))
    for k in sorted(set(kinds_o) & set(kinds_n), key=tkey):
        if sorted(kinds_o[k]) != sorted(kinds_n[k]):
            rekind.append(k)
            res["old"][k[0]] = res["old"].get(k[0]) or "rewired"
            res["new"][pairs[k[0]]] = res["new"].get(pairs[k[0]]) or "rewired"
            say("connection %s -> %s: %s -> %s" % (name(k[0], k[1]), name(k[2], k[3]), ", ".join(
                x or "a plain wire" for x in sorted(kinds_o[k])), ", ".join(x or "a plain wire" for x in sorted(
                    kinds_n[k]))), [k[0], k[2]], [pairs[k[0]], pairs[k[2]]])
    # wires to draw marked: those of added or removed elements, and those with no counterpart on the other side
    # (another kind of wire included)
    direct_o = set((w["from"][0], w["from"][1], w["to"][0], w["to"][1], gd.wire_kind(w)) for w in o.get("wires", []))
    direct_n = set((back.get(w["from"][0]), w["from"][1], back.get(w["to"][0]), w["to"][1], gd.wire_kind(w))
                   for w in n.get("wires", []))
    for i, w in enumerate(o.get("wires", [])):
        k = (w["from"][0], w["from"][1], w["to"][0], w["to"][1], gd.wire_kind(w))
        if w["from"][0] not in pairs or w["to"][0] not in pairs or k not in direct_n:
            res["old_wires"][i] = "removed"
    for i, w in enumerate(n.get("wires", [])):
        k = (back.get(w["from"][0]), w["from"][1], back.get(w["to"][0]), w["to"][1], gd.wire_kind(w))
        if k[0] is None or k[2] is None or k not in direct_o:
            res["new_wires"][i] = "added"
    # Logix runs a rung left to right and a branch's legs top to bottom: legs listed in another order, and
    # instructions that now run in another order, run in another order (no conclusion about the result)
    nlegs, skip, ro = 0, [], None
    rll = (o.get("language"), n.get("language")) == ("RLL", "RLL")
    if rll and o.get("branches") and n.get("branches"):
        for x in gm.leg_order_changes(o, n, pairs, aliases):
            nlegs += 1
            skip += x["moved_ids"]
            text = gd.legs_sentence({"old": [[element_label(ob[i]) for i in leg] for leg in x["old_legs"]],
                                     "new": [[element_label(nb[i]) for i in leg] for leg in x["new_legs"]]})
            if not x["dependent"]:
                # legs that touch no tag in common: said about the rung, with no element marked
                res["items"].append({"text": text, "old": [], "new": [], "rung": True})
                res["lines"].append(text)
                continue
            for side, legs in (("old", x["old"]), ("new", x["new"])):
                for leg in legs:
                    for i in leg:
                        res[side].setdefault(i, "changed")
            say(text, [i for leg in x["old"] for i in leg], [i for leg in x["new"] for i in leg])
    ro = gm.run_order_change(o, n, pairs, skip, aliases) if rll else None
    if ro:
        lab = lambda nodes, i: element_label(nodes[i]) if i is not None else None  # noqa: E731
        text = gd.run_order_sentence({"moved": [{"text": lab(ob, i), "after_old": lab(ob, pa),
                                                 "after_new": lab(nb, pb)} for i, j, pa, pb in ro["moved"]]})
        if not ro["dependent"]:
            res["items"].append({"text": text, "old": [], "new": [], "rung": True})
            res["lines"].append(text)
        else:
            for i, j, _, _ in ro["moved"]:
                res["old"].setdefault(i, "changed")
                res["new"].setdefault(j, "changed")
            say(text, [i for i, _, _, _ in ro["moved"]], [j for _, j, _, _ in ro["moved"]])
    c = {"added": len(added), "removed": len(removed), "changed": len(changed),
         "reconnected": len([v for v in res["new"].values() if v == "rewired"]), "leg orders": nlegs,
         "run orders": len(ro["moved"]) if ro else 0}
    res["counts"] = dict((k, v) for k, v in c.items() if v)
    # the safety net, on the page's own matching: facts read from the two texts or bodies by change_invariants
    said = {"elements": {"added": added, "removed": removed,
                         "changed": [{"changes": dict((f, 1) for f in ("order",) if ob[x].get(f) != nb[pairs[x]].get(f))}
                                     for x in changed] + [{"changes": {"attached to": 1}} for _ in anchored]},
            "wires": {"changed": sorted(gone | new, key=tkey) + rekind}, "legs": nlegs, "run_order": ro,
            "moved": sorted(moved, key=tkey) + sorted(bypass, key=tkey)}
    # the element each added, removed or changed sentence is about, once per sentence: every instruction one side
    # holds more often needs a sentence of its own
    own = [it for it in res["items"] if it["text"].startswith(("added ", "removed ", "changed ")) or it.get("own")]
    fails = ci.check_pair(src_o, src_n, said, [i for it in own for i in it["old"]], [i for it in own for i in it["new"]])
    if fails:
        res["unexplained"] = fails
        res["counts"]["unexplained"] = 1
        unexplained_item(res, o.get("kind") or n.get("kind"))
    if not res["lines"]:
        say("no element or connection changed: the same elements connect the same way")
    return res


def unexplained_item(res, kind):
    """The safety net's sentence, once, first, about the rung as a whole."""
    text = ci.unexplained_sentence(kind)
    if text not in res["lines"]:
        res["items"].insert(0, {"text": text, "old": [], "new": [], "rung": True})
        res["lines"].insert(0, text)


# --------------------------------------------------------------------------
# Words and drawing together: numbered sentences, their badges on the elements, ghosts, and the cross-check
# --------------------------------------------------------------------------

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.:#\[\]]*")


def names_of(text):
    """The names in a text, lower case; an IEC literal (T#2s) whole, and a block named by its type (EQU#1.out)
    also by the type."""
    out = set()
    for x in NAME.findall(str(text or "")):
        x = x.lower().rstrip(".")
        out.add(x)
        if "#" in x:
            out.add(x.split("#", 1)[0])
    return out


def sentence_names(text):
    """The names a sentence of the report is about: what it quotes (`...`), an element it names by kind ("block
    TON0", "contact P101"), and instruction names listed in parentheses ("(TOF, TON -> TOF)")."""
    got = set()
    text = text or ""
    for q in re.findall(r"`([^`]*)`", text):
        got |= names_of(q)
    for b in re.findall(r"\b(?:block|contact|coil|variable|connector|jump|label)s? ([A-Za-z_][\w.]*)", text):
        got.add(b.lower().rstrip("."))
    for q in re.findall(r"\(([^()]*)\)", text):
        got |= set(x.lower() for x in re.findall(r"\b[A-Z][A-Z0-9_]+\b", q) if not re.match(r"Q\d+$", x))
        got |= set(x for x in names_of(q) if "#" in x)
    # an element named by its connections, as the graph comparison names it: "St1 [->coil St5.in, ...]"
    for b in re.findall(r"(?:^|\s)([A-Za-z_][\w.]*) \[(?:->|<-)", text):
        got.add(b.lower())
    return got - set(("and", "or", "not", "xor"))   # the words of a quoted condition, not names


def element_names(x):
    vals = [x.get(k) for k in ("operand", "expr", "instance", "name", "target")]
    vals += list((x.get("params") or {}).values())
    if x.get("kind") == "block":
        vals.append(x.get("type"))
    out = set()
    for v in vals:
        out |= names_of(v)
    return out


def base_names(names):
    """A tag's base names: the array of an element (ARR of ARR[0]), the structure of a member (Motor of
    Motor.Run)."""
    out = set()
    for x in names:     # every prefix that ends before a "[" or a ".": Tank, Tank.Valve of Tank.Valve.Open
        for k, ch in enumerate(x):
            if ch in "[." and k:
                out.add(x[:k])
    return out


def attention_ids(a, o, n, m):
    """The marked elements an attention sentence is about: those whose names it quotes, or, when it quotes none
    of theirs, those whose tag it names by its array or structure (ARR for XIC(ARR[0]))."""
    want = sentence_names(a.get("why"))
    for widen in (False, True):
        got = {"old": [], "new": []}
        for side, net in (("old", o), ("new", n)):
            nodes = dict((x["id"], x) for x in (net or {}).get("nodes", []))
            for x in in_order(net or {}):
                names = element_names(nodes[x["id"]])
                if widen:
                    names = base_names(names)
                if m[side].get(x["id"]) and want & names:
                    got[side].append(x["id"])
        if got["old"] or got["new"]:
            return got
    return got


def cross_check(items, m, drawn):
    """Where the numbered sentences and the drawing disagree: a sentence that points at no marked element drawn,
    or a marked element no sentence is about. drawn: {"old": ids drawn, "new": ids drawn}. [] when they agree."""
    problems = []
    marked = m["old"] or m["new"]
    for k, it in enumerate(items, 1):
        hits = [x for side in ("old", "new") for x in it[side] if m[side].get(x) and x in drawn[side]]
        if not hits and (marked or it["kind"] == "attention"):
            problems.append("sentence %d points at no marked element in either drawing" % k)
    for side, word in (("old", "before"), ("new", "after")):
        said = set(x for it in items for x in it[side])
        for x, st in sorted(m[side].items(), key=tkey):
            if x not in drawn[side]:
                problems.append("an element marked %s is not in the %s drawing" % (STATUS_TEXT[st], word))
            elif x not in said:
                problems.append("an element marked %s in the %s drawing has no sentence about it" % (STATUS_TEXT[st], word))
    return problems


BADGE = {"change": "#24292f", "attention": "#9a6700"}


def badge_svg(x, y, num, kind, for_id):
    return ('<g class="badge %s" data-item="%d" data-for="%s"><rect x="%.1f" y="%.1f" width="16" height="16" rx="8" '
            'fill="%s"/><text x="%.1f" y="%.1f" font-family="sans-serif" font-size="10" font-weight="bold" '
            'text-anchor="middle" fill="#ffffff">%d</text></g>' % (e(kind), num, e(for_id), x - 8, y - 8, BADGE[kind], x,
                                                                   y + 3.5, num))


def badge_spot(box, k):
    """Where the k-th badge of an element goes first: beside a contact or coil below its wire, on the top right
    corner of a box, above and right of a PLCopen element. Placer moves it when that spot covers a text."""
    x, y, w, h, ly, kind = box
    if kind == "cc":
        return x + w / 2 + 21 + 18 * k, ly + 13
    if kind == "box":
        return x + w - 2 - 18 * k, y
    return x + w + 9 + 18 * k, y - 6


_TEXT = re.compile(r'<text ([^>]*)>([^<]*)</text>')
_ATTR = re.compile(r'([a-z-]+)="([^"]*)"')


def text_boxes(markup):
    """(x1, y1, x2, y2) of every text in a piece of SVG markup, from its anchor and the width of its characters."""
    out = []
    for m in _TEXT.finditer(markup):
        a = dict(_ATTR.findall(m.group(1)))
        try:
            x, y = float(a["x"]), float(a["y"])
        except (KeyError, ValueError):
            continue
        w = text_w(html.unescape(m.group(2)), raw=False)
        anchor = a.get("text-anchor", "start")
        x1 = x - w / 2 if anchor == "middle" else (x - w if anchor == "end" else x)
        out.append((x1 - 1, y - 10, x1 + w + 1, y + 4))
    return out


def hits(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class Placer(object):
    """Puts the numbered badges of one drawing where they cover no text (the drawing's names and values, the
    ghosts' labels) and no other badge. Each badge tries spots around its element, nearest first; several badges
    of one element end up side by side along its edge. When every spot near the element covers a text the badge
    takes its first spot, as before."""
    R = 8

    def __init__(self, texts, boxes, size):
        self.texts = list(texts)
        self.boxes = dict(boxes)       # element id -> (x1, y1, x2, y2) of the element, avoided by others' badges
        self.badges = []
        self.size = size

    def spots(self, box, first):
        x, y, w, h, ly, kind = box
        x1, y1, x2, y2 = (x, y + 2, x + w, y + h - 2) if kind == "cc" else (x, y, x + w, y + h)
        # the element's own labels (a PLCopen operand above its contact, a ghost's "was here") are part of it:
        # the badge goes around them, not onto them
        for _ in range(2):
            for t in self.texts:
                if hits((x1 - 4, y1 - 4, x2 + 4, y2 + 4), t):
                    x1, y1, x2, y2 = min(x1, t[0]), min(y1, t[1]), max(x2, t[2]), max(y2, t[3])
        out = [first]
        d = 9                           # just outside the element's edges, so the badge still touches it
        for i in range(0, max(1, int((x2 - x1 - 8) / 18) + 1)):    # along the top and bottom, right to left
            out += [(x2 - 4 - 18 * i, y1 - d), (x2 - 4 - 18 * i, y2 + d)]
        for j in range(0, max(1, int((y2 - y1 - 8) / 18) + 1)):    # down the right side, then the left
            out += [(x2 + d, y1 + 4 + 18 * j), (x1 - d, y1 + 4 + 18 * j)]
        # never further than 12 px from the element, so the number is read as its own
        near = lambda c: (max(x1 - c[0], 0, c[0] - x2) ** 2 + max(y1 - c[1], 0, c[1] - y2) ** 2) ** 0.5 <= 12
        return [c for c in out if near(c)] or [first]

    def free(self, c, own, strict):
        r = self.R
        b = (c[0] - r - 1, c[1] - r - 1, c[0] + r + 1, c[1] + r + 1)
        if b[0] < 0 or b[1] < 0 or b[2] > self.size[0] + 40 or b[3] > self.size[1]:
            return False
        if any(hits(b, t) for t in self.texts) or any(hits(b, o) for o in self.badges):
            return False
        return not strict or not any(hits(b, o) for k, o in self.boxes.items() if k != own)

    def place(self, box, first, own):
        cands = self.spots(box, first)
        got = next((c for c in cands if self.free(c, own, True)), None) or \
            next((c for c in cands if self.free(c, own, False)), None) or first
        self.badges.append((got[0] - self.R, got[1] - self.R, got[0] + self.R, got[1] + self.R))
        return got


_STROKED = re.compile(r'<(rect|path)((?:(?!stroke-dasharray)[^>])*?)(/?)>')


def dashed(markup):
    """Every rect and path of a ghost drawn dashed, so a ghost never reads as a real element."""
    return _STROKED.sub(lambda m: '<%s%s stroke-dasharray="4 3"%s>' % m.groups(), markup)


def ghost_svg(fmt, status, item, x, y, w, h, scale, wire=None):
    """A removed element at its old place (faint and dashed, "was here"), or the gap an added element fills
    (an empty dashed slot, "added here"). Drawn in the layer over the drawing, never in the drawing itself.
    wire: the path joining a ghost leg to the branch it was a leg of, drawn dashed with the ghost."""
    stroke = COLORS[status][0]
    out = ['<g class="ghost %s" data-for="%s" opacity="0.55">' % (e(status), e(item[1] if fmt == "rll" else item["id"]))]
    if wire:
        out.append('<path class="ghost-wire" d="%s" stroke="%s" stroke-width="1.3" stroke-dasharray="4 3" '
                   'fill="none"/>' % (wire, stroke))
    if fmt == "rll":
        _, nid, name, args, _ = item
        mn = name.upper()
        cc = mn in RLL_CONTACT or mn in RLL_COIL
        ly = y + LINE
        if status == "removed":
            tmp = []
            draw_ins(("ins", nid, name, args), x, y, w, {nid: "removed"}, tmp)
            out.append(dashed("".join(tmp)).replace('<g class="el removed"', '<g class="ghost-el"'))
            tx, ty = (x + w / 2, ly + 20) if cc else (x + w / 2, ly - 17)
        else:
            bx, by, bw, bh = (x + 2, y + 2, w - 4, LINE + 18) if cc else (x + 8, ly - 14, w - 16, h - (LINE - 14))
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="3" fill="none" stroke="%s" '
                       'stroke-dasharray="4 3"/>' % (bx, by, bw, bh, stroke))
            label = (args[0] if args else "") if cc else name
            out.append('<text x="%.1f" y="%.1f" %s text-anchor="middle" fill="%s">%s</text>'
                       % (x + w / 2, (ly - 14) if cc else (ly + 1), FONT, stroke, e(label)))
            tx, ty = (x + w / 2, ly + 16) if cc else (x + w / 2, ly + 17)
    else:
        if status == "removed":
            tmp = []
            po_node(item, (x, y, w, h), "removed", tmp, scale)
            out.append(dashed("".join(tmp)).replace('<g class="el ', '<g class="ghost-el '))
        else:
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="3" fill="none" stroke="%s" '
                       'stroke-dasharray="4 3"/>' % (x, y, w, h, stroke))
        tx, ty = x + w / 2, y + h + 12
    out.append('<text class="ghost-label" x="%.1f" y="%.1f" %s text-anchor="middle" fill="%s">%s</text>'
               % (tx, ty, FONT, stroke, "was here" if status == "removed" else "added here"))
    out.append("</g>")
    return "".join(out)


def layer_svg(fmt, geo, badges, ghost_badges, drawing=""):
    """The layer drawn over a drawing, the same size: its ghosts, then the numbered badges, placed clear of the
    drawing's texts (drawing: the drawing's own SVG) and of the ghosts' labels.
    badges: {element id of this drawing: [(number, kind)]}; ghost_badges: the same, by the other side's ids."""
    out, todo = [], []
    for g in geo.ghosts:
        status, item, x, y, w, h = g
        nid = item[1] if fmt == "rll" else item["id"]
        out.append(ghost_svg(fmt, status, item, x, y, w, h, geo.scale, geo.wires.get(nid)))
        if fmt == "rll":
            mn = item[2].upper()
            cc = mn in RLL_CONTACT or mn in RLL_COIL
            box = (x, y, w, LINE + 22, y + LINE, "cc") if cc else \
                (x + 8, y + LINE - 14, w - 16, h - (LINE - 14), y + LINE, "box")
        else:
            box = (x, y, w, h, None, "po")
        todo.append((nid, box, ghost_badges.get(nid) or [], True))   # the ghost carries its element's badges
    for nid, nums in badges.items():
        if geo.at.get(nid) is not None:
            todo.append((nid, geo.at[nid], nums, False))
    places = Placer(text_boxes(drawing) + text_boxes("".join(out)),
                    [(nid, (b[0], b[1], b[0] + b[2], b[1] + b[3])) for nid, b in geo.at.items()], geo.size)
    for nid, box, nums, ghost in todo:
        for k, (num, kind) in enumerate(nums):
            bx, by = places.place(box, badge_spot(box, k), nid)
            b = badge_svg(bx, by, num, kind, nid)
            out.append(b.replace('<g class="badge ', '<g class="badge ghost-badge ', 1) if ghost else b)
    w, h = geo.size
    return ('<svg xmlns="http://www.w3.org/2000/svg" class="layer" width="%d" height="%d" viewBox="0 0 %d %d" '
            'overflow="visible">%s</svg>' % (w, h, w, h, "".join(out)))


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------

EXPERIMENTAL = ("This page is experimental: the drawings are built from the export and have not been compared with the "
                "vendor editor's view. Read the rung text and the Markdown report alongside it; the Markdown report is "
                "the same with or without this page.")
CSS = """
body{font:14px/1.45 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;color:#1f2328;margin:0;background:#f6f8fa}
main{max-width:1500px;margin:0 auto;padding:16px 24px 48px}
h1{font-size:22px;margin:8px 0}h2{font-size:18px;margin:28px 0 8px;padding-bottom:4px;border-bottom:1px solid #d0d7de}
h3{font-size:15px;margin:18px 0 6px}code,pre,.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px}
.note{background:#fff8c5;border:1px solid #d4a72c;border-radius:6px;padding:8px 12px;margin:8px 0}
.experimental{color:#57606a;font-size:13px;margin:4px 0 8px}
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
.b-changed{background:#fff8c5;color:#9a6700}.b-moved{background:#fff8c5;color:#9a6700}.b-text{background:#ddf4ff;color:#0969da}
.legend span{display:inline-block;margin-right:14px}.sw{display:inline-block;width:12px;height:12px;border:2px solid;vertical-align:-2px;margin-right:4px}
ul.changes{margin:6px 0;padding-left:20px}
pre{white-space:pre-wrap;word-break:break-all;margin:0}
.diff td{border:0;padding:0 8px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;white-space:pre-wrap;word-break:break-all}
.diff td.n{color:#57606a;text-align:right;width:1%;white-space:nowrap;user-select:none}
.diff tr.del td{background:#ffebe9}.diff tr.add td{background:#dafbe1}.diff tr.ctx td{color:#57606a}
.fallback{background:#ddf4ff;border:1px solid #54aeff;border-radius:6px;padding:6px 10px;margin:8px 12px}
.writes{margin:2px 0 8px}
.full{background:#fff;border:1px solid #d0d7de;border-radius:6px;padding:12px}
.draw{position:relative}.layer{position:absolute;left:6px;top:6px;pointer-events:none}
ol.items{list-style:none;padding:0;margin:6px 0 8px}
ol.items li{display:grid;grid-template-columns:32px minmax(0,1fr);gap:8px;align-items:start;padding:5px 0;border-top:1px solid #d8dee4}
ol.items li.subs{display:block;padding:0;border-top:0}
ol.questions{list-style:none;padding:0 0 0 40px;margin:0 0 4px}ol.questions li{border-top:1px dashed #d8dee4}
.say{min-width:0;overflow-wrap:anywhere}.say code,.panel li code{overflow-wrap:anywhere;word-break:break-word}
.panel li{overflow-wrap:anywhere}h1,h2,h3,.lab,.phead,td{overflow-wrap:anywhere}.num.rung{padding:0 4px}
.num{display:inline-block;min-width:18px;height:18px;line-height:18px;border-radius:9px;background:#24292f;color:#fff;
font-size:11px;font-weight:700;text-align:center;margin-right:4px;justify-self:start}.num.attention{background:#9a6700}
.disagree{background:#ffebe9;border:2px solid #cf222e;border-radius:6px;padding:6px 10px;margin:6px 0}
.rows{padding:2px 6px}.trow{white-space:pre-wrap;word-break:break-all}
ul.toc{margin:6px 0;padding-left:20px}
.rtext{margin:10px 0 4px;border:1px solid #d0d7de;border-radius:6px;overflow:hidden}
.rhead{padding:4px 12px;font-weight:600;background:#f6f8fa;border-bottom:1px solid #d0d7de}
.rsides{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
.rside{border-right:1px solid #d0d7de;min-width:0}.rside:last-child{border-right:0}
.rside .lab{padding:2px 12px;font-weight:600;font-size:12px;color:#57606a;border-bottom:1px solid #d8dee4}
@media (max-width:900px){.rsides{grid-template-columns:minmax(0,1fr)}.rside{border-right:0;border-bottom:1px solid #d0d7de}}
.rt{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12.5px;line-height:1.75;padding:6px 12px;color:#1f2328}
.rt .ln{white-space:pre-wrap;overflow-wrap:anywhere;padding-left:3ch;text-indent:-3ch}
.rt .ln.leg{padding-left:9ch;text-indent:-9ch}
.rt .br{margin-left:.8ch;padding-left:1.2ch;border-left:2px solid #d0d7de}
.rt .ln.leg::before{content:"leg " attr(data-leg);display:inline-block;min-width:7ch;text-indent:0;color:#656d76;font-size:11px;
font-style:normal;font-weight:400;user-select:none}
.rt .ln.empty::after{content:"(empty leg)";color:#656d76;font-style:italic;user-select:none}
.rt .brk{color:#57606a;font-weight:700}.rt .end{color:#57606a}
.rt .ins{border-radius:3px;padding:0 1px}
.rt .k-test .nm{color:#0550ae;font-style:italic}.rt .k-write .nm{color:#953800;font-weight:700}
.rt .k-flow .nm{color:#0969da;background:#ddf4ff;border:1px solid #0969da;border-radius:6px;padding:0 3px}
.rt .k-other .nm{color:#1f2328}
.rt .k{color:#1b6a7a}.rt .dim{color:#5f6670}
.rt .st-removed{background:#ffebe9;outline:1.5px dashed #cf222e}.rt .st-added{background:#dafbe1;outline:2px solid #1a7f37}
.rt .st-changed{background:#fff8c5;outline:3px double #9a6700}.rt .st-rewired{background:#fbefff;outline:1.5px dotted #8250df}
.rt .od{background:#fce9a8;text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:2px;border-radius:2px}
.rt .tn::after{content:attr(data-n);display:inline-block;min-width:16px;height:16px;line-height:16px;border-radius:8px;
background:#24292f;color:#fff;font:700 10px -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;text-align:center;
margin-left:2px;vertical-align:1px;text-indent:0;user-select:none}.rt .tn.attention::after{background:#9a6700}
.rt.plain code{white-space:pre-wrap;word-break:break-all}
details.raw{padding:4px 12px;border-top:1px solid #d8dee4;font-size:12px}details.raw summary{color:#57606a;cursor:pointer}
details.raw code{white-space:pre-wrap;word-break:break-all}
.rt.rtlegend{font:13px/2 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;padding:0 0 6px}
.rtlegend>div>span{display:inline-block;margin-right:16px}
.rtlegend .ins,.rtlegend .k,.rtlegend .dim{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12.5px}
"""

CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'none'; script-src 'none'; form-action 'none'; base-uri 'none'"


class Page(object):
    def __init__(self, report, keep, labels):
        self.r = report
        self.keep = keep or {}
        self.labels = labels
        self.stats = {"drawn": 0, "text": 0, "drawn_rungs": [], "text_rungs": [], "disagree": [],
                      "rung_text_laid_out": 0, "rung_text_plain": []}
        self.rt_used = False  # a rung text was laid out: the page gets its legend
        self.seq = 0          # cards and text hunks, numbered for their anchors
        self.toc = []         # one entry per card, for the summary at the top
        self.placed = {}      # id(attention item) -> anchor of its numbered sentence
        self.att_where = {}   # where -> the attention items about it
        for a in report.get("attention") or []:
            self.att_where.setdefault(a.get("where"), []).append(a)
        # A removed network is named by its old number, a kept or added one by its new number, so "rung 1" can
        # name two cards. A question from the graph comparison says which in its evidence ("- rung 1 removed
        # (...)"); each question goes to one card only.
        ev = dict((q.get("id"), q.get("evidence") or []) for q in report.get("questions") or [])
        self.att_removed = set()
        for a in report.get("attention") or []:
            first = (ev.get(a.get("ref")) or [""])[0] if a.get("ref") else ""
            if a.get("removed") or re.match(r"- \S+ \S+ removed \(", str(first)):
                self.att_removed.add(id(a))
        self.att_card = {}        # id(attention item) -> id of the one card diff it goes to, where two share a name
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
                  "changed_not_read": "Changed, not read by Rungstone", "never_compared": "Never compared by Rungstone"}
        out = ['<h2 id="not-read">Could not read or compare (%d)</h2>' % len(gaps),
               '<div class="panel gaps"><div class="phead">Nothing in these was compared. A change in them does not '
               'appear anywhere else on this page: review each one in its own tool.</div><div class="pbody">']
        if gaps:
            out.append("<table><tr><th>Kind</th><th>Side</th><th>What</th><th>Why</th><th>Bytes before/after</th></tr>")
            for g in gaps:
                out.append("<tr><td>%s</td><td>%s</td><td class=\"mono\">%s</td><td>%s</td><td>%s</td></tr>" % (
                    e(titles.get(g.get("kind"), g.get("kind"))), e(g.get("side")),
                    e(td.plain(g.get("what") or "(all projects)")), e(td.plain(g.get("why"))), e(g.get("bytes") or "")))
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
                go = self.placed.get(id(a))
                # placed beside its rung: the first sentence here, the whole question there
                why = first_sentence(a.get("why")) if go else a.get("why")
                out.append("<li><b>%s</b>: %s%s%s</li>" % (
                    e(a.get("where")), say_html(why), " (%s)" % e(a["ref"]) if a.get("ref") else "",
                    (' <a href="#%s">%s, beside its rung</a>' % (go[0], "the note" if go[1] == "about the rung" else
                                                               "sentence " + go[1])) if go else ""))
            out.append("</ol>")
        else:
            out.append("<p>The rules found nothing to list here. That does not mean nothing important changed: read "
                       "every change below.</p>")
        out.append("</div></div>")
        return out

    def toc_section(self):
        """One line per changed rung or network, linking down to it: where, what, how many numbered sentences."""
        out = ['<h2 id="rungs">Changed rungs and networks (%d)</h2>' % len(self.toc)]
        if not self.toc:
            out.append("<p>No rung or network was drawn or shown as text.</p>")
            return out
        out.append('<ul class="toc">')
        for t in self.toc:
            extra = []
            if t["items"]:
                extra.append("%d numbered sentence(s)%s" % (t["items"], ", %d from the attention rules" % t["attention"]
                                                            if t["attention"] else ""))
            if t["text"]:
                extra.append("shown as text")
            if t["disagree"]:
                extra.append("the report and the drawing disagree")
            out.append('<li><a href="#%s">%s</a>: %s%s</li>' % (t["id"], e(t["where"]), e(t["summary"]),
                                                                (" (%s)" % e("; ".join(extra))) if extra else ""))
        out.append("</ul>")
        return out

    def legend(self):
        return ('<p class="legend">%s</p>' % "".join(
            '<span><i class="sw" style="border-color:%s;background:%s"></i>%s</span>' % (COLORS[k][0], COLORS[k][1], e(t))
            for k, t in (("removed", "removed (before)"), ("added", "added (after)"), ("changed", "changed"),
                         ("rewired", "same element, connections changed"))) +
            '<span><i class="sw" style="border-color:%s;background:%s;border-radius:4px"></i>control-flow instruction '
            '(acts on the rung, the scan or what runs, not on data)</span>' % (FLOW_STROKE, FLOW_FILL))

    def rt_legend(self):
        """How the laid-out rung text is marked, once per page."""
        kinds = "".join('<span><span class="ins k-%s"><span class="nm">%s</span></span> %s</span>' % (k, n, e(t))
                        for (k, t), n in zip(RT_KIND_TEXT, ("XIC", "OTE", "JSR", "FSC")))
        marks = "".join('<span><span class="ins st-%s">%s</span> %s</span>' % (k, x, e(t)) for k, x, t in (
            ("removed", "XIC(a)", "removed: dashed outline"), ("added", "XIC(a)", "added: solid outline"),
            ("changed", 'MOV(<span class="od">5</span>,b)', "changed: double outline; the operands the sentence "
                                                             "names as changed are underlined"),
            ("rewired", "XIC(a)", "same instruction, connections changed: dotted outline")))
        return ('<div class="rt rtlegend"><p><b>Rung text under each rung</b> is the exported text laid out by its '
                'branches: each branch leg on its own line, indented by depth and numbered within its branch, the '
                'brackets on their own lines. Every character is the export\'s, in order; leg numbers, "(empty leg)" '
                'and the sentence numbers are labels, not part of the text, and the exact one-line text is under '
                'each rung. Rungstone checks every laid-out rung against the exported text while it builds this '
                'page; a rung that does not read back exactly is shown as its one line, with a note.</p>'
                '<div>Instruction names, by what they do: %s</div>'
                '<div><span><span class="k">5</span> constants (numbers and quoted text)</span> '
                '<span><span class="dim">Tag.</span>Member: a member prefix that repeats through the rung, dimmed '
                '(never removed or shortened)</span></div>'
                '<div>Change marks, the same as the drawing\'s, with the same sentence numbers '
                '<span class="tn change" data-n="1"></span> <span class="tn attention" data-n="2"></span>: %s</div>'
                '</div>' % (kinds, marks))

    def comment_html(self, net, other):
        c = (net or {}).get("comment")
        if not c:
            return ""
        differs = other is not None and pt.words(other.get("comment")) != pt.words(c)
        return '<div class="comment%s">%s%s</div>' % (" diff" if differs else "", "Comment changed: " if differs else "",
                                                     ec(c))

    def card_where(self, routine, d):
        word = "rung" if (d.get("kind") or "network") == "rung" else (d.get("kind") or "network")
        return "%s %s %s" % (routine, word, d["new"] if d["new"] is not None else d["old"])

    def assign_cards(self, routine, diffs):
        """Where two cards of a routine share a name (a removed rung 1 and the rung now numbered 1), give each
        attention item about that name to one of them: the removed one when its evidence is about the removed
        network, else the one whose marked elements it names, else the kept one."""
        by = {}
        for d in diffs:
            by.setdefault(self.card_where(routine, d), []).append(d)
        for where, ds in by.items():
            if len(ds) < 2:
                continue
            for d in ds:
                if "_marks" not in d:
                    d["_marks"] = exact_marks(*d["_nets"], aliases=d.get("_aliases"))
            gone = [d for d in ds if d["status"] == "removed"]
            kept = [d for d in ds if d["status"] != "removed"]
            for a in self.att_where.get(where, []):
                if id(a) in self.att_removed and gone:
                    self.att_card[id(a)] = id(gone[0])
                    continue
                named = [d for d in kept + gone
                         if any(attention_ids(a, d["_nets"][0], d["_nets"][1], d["_marks"]).values())]
                self.att_card[id(a)] = id((named or kept or gone)[0])

    def network_card(self, routine, d, fmt_old, fmt_new):
        o, n = d["_nets"]
        m = d.get("_marks") or exact_marks(o, n, d.get("_aliases"))
        num = d["new"] if d["new"] is not None else d["old"]
        kind = d.get("kind") or "network"
        word = "Rung" if kind == "rung" else kind.capitalize()
        ok_o, why_o = drawable(o, fmt_old)
        ok_n, why_n = drawable(n, fmt_new)
        status = d["status"]
        head = "%s %s" % (e(word), e(num))
        if status in ("changed", "moved") and d.get("old") != d.get("new"):
            head = "%s %s (was %s)" % (e(word), e(d["new"]), e(d["old"]))
        self.seq += 1
        cid = "n%d" % self.seq
        where = "%s %s %s" % (routine, word.lower(), num)
        att = [a for a in self.att_where.get(where, []) if self.att_card.get(id(a), id(d)) == id(d)]
        if d.get("moved_rung"):   # the same text in another place: said as a move, not as "no change"
            text = gd.moved_sentence(d)
            m["items"] = [{"text": text, "old": [], "new": [], "rung": True}] + [
                it for it in m["items"] if not it["text"].startswith("no element or connection changed")
                and it["text"] != text]
            m["lines"] = [it["text"] for it in m["items"]]
        if d.get("unexplained") and not m.get("unread"):
            unexplained_item(m, kind)   # the report's own safety net found it: said on the card too
            m["counts"]["unexplained"] = 1
        if d.get("partly_read"):        # a part of it not read, and the export's XML of it changed
            text = ci.partly_read_sentence(kind)
            if text not in m["lines"]:
                m["items"].insert(0, {"text": text, "old": [], "new": [], "rung": True})
                m["lines"].insert(0, text)
        items, notes = self.card_items(cid, m, o, n, att)
        out = ['<a class="anchor" id="%s"></a>' % cid,
               '<div class="panel net"><div class="phead">%s<span class="badge b-%s">%s</span> <span class="mono">%s</span></div>'
               % (head, e(status), e(status), e(summary(d, m)))]
        entry = {"id": cid, "where": where, "summary": summary(d, m), "items": len(items),
                 "attention": len([it for it in items + notes if it["kind"] == "attention"]) +
                 sum(len(it["subs"]) for it in items), "text": False, "disagree": False}
        self.toc.append(entry)
        if ok_o and ok_n:
            self.stats["drawn"] += 1
            self.stats["drawn_rungs"].append(where)
            badges = {"old": {}, "new": {}}
            for k, it in enumerate(items, 1):
                for side in ("old", "new"):
                    for x in it[side]:
                        badges[side].setdefault(x, []).append((k, it["kind"]))
            ghosts = {"old": [], "new": []}
            if o is not None and n is not None:
                if (o.get("language"), n.get("language")) == ("RLL", "RLL"):
                    ghosts = rll_ghosts(o, n, m["pairs"], m)
                else:
                    ob, nb = dict((x["id"], x) for x in o["nodes"]), dict((x["id"], x) for x in n["nodes"])
                    ghosts = {"new": [("removed", ob[x]) for x, st in sorted(m["old"].items(), key=tkey)
                                      if st == "removed"],
                              "old": [("added", nb[x]) for x, st in sorted(m["new"].items(), key=tkey)
                                      if st == "added"]}
            cells, lnotes, widest, drawn = [], [], 0, {"old": set(), "new": set()}
            for side, key, net, fmt, hl, ws, other in (("Before", "old", o, fmt_old, m["old"], m["old_wires"], n),
                                                       ("After", "new", n, fmt_new, m["new"], m["new_wires"], o)):
                lab = "%s: %s" % (side, self.labels[0 if side == "Before" else 1])
                cell = ['<div class="side"><div class="lab">%s</div>' % e(lab)]
                if net is None:
                    cell.append('<div class="none">Not in this version (%s).</div>' % ("added" if side == "Before" else "removed"))
                    lnotes.append(None)
                else:
                    cell.append(self.comment_html(net, other))
                    geo = Geo()
                    geo.flow = (d.get("_control_ids") or {}).get(key) or {}   # what each control-flow one does there
                    svg, ns = draw_net(net, fmt, hl, ws, geo, ghosts[key])
                    drawn[key] = set(geo.at)
                    widest = max(widest, int(re.match(r'<svg[^>]* width="(\d+)"', svg).group(1)))
                    lnotes.append(" ".join(ns))
                    other_key = "new" if key == "old" else "old"
                    layer = layer_svg("rll" if net.get("language") == "RLL" else "po", geo, badges[key], badges[other_key],
                                      svg)
                    cell.append('<div class="draw">%s%s</div>' % (svg, layer))
                cell.append("</div>")
                cells += cell
            # wide drawings go one above the other, like a unified diff, so neither needs scrolling sideways
            out.append('<div class="sides%s">' % (" stack" if widest > 680 else ""))
            out += cells
            out.append("</div>")
            out.append('<div class="pbody">')
            problems = cross_check(items, m, drawn)
            if problems:
                entry["disagree"] = True
                self.stats["disagree"].append({"where": where, "problems": problems})
                out.append('<div class="disagree"><b>The report and the drawing disagree here; read the rung text.</b> '
                           '%s.</div>' % e("; ".join(problems)))
            out += self.items_html(cid, items, notes)
            given = [x for x in lnotes if x]
            if len(set(given)) == 1:
                layout = given[0]
            else:
                layout = " ".join("%s: %s" % (sd, x) for sd, x in zip(("Before", "After"), lnotes) if x)
            out.append('<div class="mono">Layout: %s</div>' % e(layout))
            if m["moved"]:
                out.append('<div class="mono">Moved (layout only): %s</div>' % e(", ".join(m["moved"])))
        else:
            entry["text"] = True
            self.stats["text"] += 1
            self.stats["text_rungs"].append(where)
            why = why_n if not ok_n else why_o
            out.append('<div class="fallback"><b>Not drawn, shown as text:</b> %s.</div>' % e(why))
            out.append('<div class="sides">')
            for side, key, net in (("Before", "old", o), ("After", "new", n)):
                out.append('<div class="side"><div class="lab">%s: %s</div>' % (side, e(self.labels[0 if side == "Before" else 1])))
                if net is None:
                    out.append('<div class="none">Not in this version.</div>')
                else:
                    out.append(self.comment_html(net, None))
                    out.append('<div class="draw">%s</div>' % text_rows_html(net_text(net), items, key, net,
                                                                             n if key == "old" else o))
                out.append("</div>")
            out.append('</div><div class="pbody">')
            out += self.items_html(cid, items, notes)
            for g in d.get("gaps") or []:
                out.append('<div class="mono">Not read from the export (not compared): %s</div>' % e(g))
        out += self.rung_text_block(o, n, m, items, where)
        out.append("</div></div>")
        return out

    def rung_text_block(self, o, n, m, items, where=""):
        """The rung text of a card, once: before and after laid out by their branches side by side, with the
        drawing's marks and sentence numbers on the instructions, then the exact one-line text, collapsed."""
        texts = [(lbl, key, net) for lbl, key, net in (("before", "old", o), ("after", "new", n))
                 if net and net.get("text") is not None]
        if not texts:
            return []
        raw = '<div class="mono">%s</div>' % "".join("<div>Rung text %s: <code>%s</code></div>" % (lbl, e(net["text"]))
                                                     for lbl, _, net in texts)
        if any(net.get("language") != "RLL" for _, _, net in texts):
            return [raw]
        self.rt_used = True
        nums = {"old": {}, "new": {}}
        for k, it in enumerate(items, 1):
            for side in ("old", "new"):
                for x in it[side]:
                    nums[side].setdefault(x, []).append((k, it["kind"]))
        # a failure in the layout costs only that rung's layout, never the page: the rung is shown as its one line
        broke = None
        try:
            diffs = operand_diffs(o, n, m)
            dim = rung_prefixes(*[net["text"] for _, _, net in texts])
        except Exception as ex:  # a bug in the layout, not in the export
            broke = layout_bug(ex)
        cells, notes = [], []
        for lbl, key, net in (("Before", "old", o), ("After", "new", n)):
            cell = ['<div class="rside"><div class="lab">%s</div>' % lbl]
            if net is None:
                cell.append('<div class="none">Not in this version.</div>')
            elif not (net.get("text") or "").strip():
                cell.append('<div class="none">This rung has no text in this export.</div>')
            else:
                markup, why, marked = None, broke, False
                if broke is None:
                    try:
                        marked = ids_line_up(net, net["text"])
                        markup, why = rung_text_html(net["text"], m[key] if marked else None,
                                                     nums[key] if marked else None, diffs[key] if marked else None, dim)
                    except Exception as ex:  # a bug in the layout, not in the export
                        markup, why = None, layout_bug(ex)
                if markup is None:
                    self.stats["rung_text_plain"].append("%s, %s: %s" % (where, lbl.lower(), why))
                    cell.append('<div class="fallback">Shown as one line: %s.</div><div class="rt plain"><code>%s'
                                '</code></div>' % (e(why), e(net["text"])))
                else:
                    self.stats["rung_text_laid_out"] += 1
                    if not marked and (m[key] or nums[key]):
                        notes.append(lbl.lower())
                    cell.append(markup)
            cell.append("</div>")
            cells += cell
        out = ['<div class="rtext"><div class="rhead">Rung text, one branch leg per line</div>',
               '<div class="rsides">%s</div>' % "".join(cells)]
        if notes:
            out.append('<div class="fallback">The change marks and numbers are not shown in the %s rung text: its '
                       'instructions could not be lined up with the drawing\'s elements.</div>' % " and ".join(notes))
        out.append('<details class="raw"><summary>The rung text as exported, one line, for copying (the whitespace around it is not kept)</summary>'
                   '%s</details></div>' % raw)
        return out

    def card_items(self, cid, m, o, n, att):
        """(numbered items, rung-level notes) of one card. One item per change, element by element; each attention
        question about an element a change is about is nested under that change (1a, 1b...) instead of repeating
        it; a question about no changed element gets its own number (and, with no element to point at, the
        cross-check says so); a note the name rules make about the rung as a whole is a rung-level line with no
        number on the drawing."""
        # a sentence about no element at all ("no element or connection changed") is about the rung: no number
        about_rung = lambda it: it.get("rung") or (not it["old"] and not it["new"] and not (m["old"] or m["new"]))
        items = [dict(it, kind="change", subs=[]) for it in m["items"] if not about_rung(it)]
        notes = [dict(it, kind="change", subs=[]) for it in m["items"] if about_rung(it)]
        for a in att:
            ids = attention_ids(a, o, n, m)
            host = next((it for it in items if it["kind"] == "change" and (set(it["old"]) & set(ids["old"]) or
                                                                           set(it["new"]) & set(ids["new"]))), None)
            sub = dict(ids, text=a["why"], ref=a.get("ref"), kind="attention", att=a, subs=[])
            if host is not None:
                host["subs"].append(sub)
            elif a.get("scope") == "names" or not (ids["old"] or ids["new"]):
                # about the rung as a whole, or about an element the drawing does not mark (what drives an output
                # whose neighbour changed): a line about the rung, with no number on the drawing
                notes.append(sub)
            else:
                items.append(sub)
        for k, it in enumerate(items, 1):
            if it.get("att") is not None:
                self.placed[id(it["att"])] = ("%s-%d" % (cid, k), "%d" % k)
            for j, sub in enumerate(it["subs"]):
                self.placed[id(sub["att"])] = ("%s-%d%s" % (cid, k, LETTERS[j % 26]), "%d%s" % (k, LETTERS[j % 26]))
        for j, sub in enumerate(notes, 1):
            if sub.get("att") is not None:   # an attention question; a change note has nothing to link from
                self.placed[id(sub["att"])] = ("%s-r%d" % (cid, j), "about the rung")
        return items, notes

    def items_html(self, cid, items, notes=()):
        """The numbered sentences of one rung, each with the badge its elements carry in the drawings, the
        attention questions about the same element nested under it, then the notes about the rung as a whole."""
        if not items and not notes:
            return []
        out = ['<ol class="changes items">']
        for k, it in enumerate(items, 1):
            out.append('<li class="item %s" id="%s-%d" data-item="%d" data-old="%s" data-new="%s"><span class="num %s">%d'
                       '</span><span class="say">%s%s</span></li>' % (
                           e(it["kind"]), e(cid), k, k, e(" ".join(it.get("old") or [])), e(" ".join(it.get("new") or [])),
                           e(it["kind"]), k, say_html(it["text"]), (" (%s)" % e(it["ref"])) if it.get("ref") else ""))
            if it.get("subs"):
                out.append('<li class="subs" data-of="%d"><ol class="questions">' % k)
                for j, sub in enumerate(it["subs"]):
                    tag = "%d%s" % (k, LETTERS[j % 26])
                    out.append('<li class="question attention" id="%s-%s" data-of="%d"><span class="num attention">%s'
                               '</span><span class="say">%s%s</span></li>' % (
                                   e(cid), e(tag), k, e(tag), say_html(sub["text"]),
                                   (" (%s)" % e(sub["ref"])) if sub.get("ref") else ""))
                out.append("</ol></li>")
        for j, sub in enumerate(notes, 1):
            out.append('<li class="rung-note %s" id="%s-r%d"><span class="num %s rung">rung</span>'
                       '<span class="say">%s%s</span></li>' % (e(sub["kind"]), e(cid), j, e(sub["kind"]), say_html(sub["text"]),
                                                               (" (%s)" % e(sub["ref"])) if sub.get("ref") else ""))
        out.append("</ol>")
        return out

    def hunks_html(self, routine, hunks, cards=None):
        """A routine's text changes, each followed by the numbered attention sentences about its rows, with the
        same number beside the rows they refer to. cards: {(side, rung number): (anchor, number)} of the rungs
        whose text a card above already shows; their rows link there instead of repeating it."""
        from review_change import where as hunk_where
        out = []
        for h in hunks:
            items = []
            if h.get("op") != "comment":
                for a in self.att_where.get(hunk_where(routine, h), []):
                    items.append({"text": a["why"], "ref": a.get("ref"), "kind": "attention", "old": [], "new": [],
                                  "att": a})
            if not items:
                out += hunks_table([h], shown=cards)
                continue
            self.seq += 1
            hid = "n%d" % self.seq
            single = len(set(str(x.get("number")) for side in ("old", "new") for x in h.get(side) or [])) == 1
            rows = {}
            for k, it in enumerate(items, 1):
                self.placed[id(it["att"])] = ("%s-%d" % (hid, k), "%d" % k)
                want = sentence_names(it["text"])
                hit = [(side, i) for side in ("old", "new") for i, x in enumerate(h.get(side) or [])
                       if single or want & names_of(x.get("text"))]
                if not hit:   # the sentence names nothing in the rows: it is about the whole change
                    hit = [(side, 0) for side in ("old", "new") if h.get(side)][:1]
                for r in hit:
                    rows.setdefault(r, []).append((k, "attention"))
            out.append('<a class="anchor" id="%s"></a>' % e(hid))
            out += hunks_table([h], rows, shown=cards)
            out += self.items_html(hid, items)
        return out

    def routine_items(self, routine):
        """Attention sentences about this routine that belong to no one card or text change (a range of rungs,
        say), numbered under the routine's heading."""
        items = [a for w, got in sorted(self.att_where.items()) if w and w.startswith(routine + " ")
                 for a in got if id(a) not in self.placed]
        if not items:
            return []
        self.seq += 1
        rid = "n%d" % self.seq
        out = ['<a class="anchor" id="%s"></a><div class="fallback">About more than one rung or network of this '
               'routine; not tied to one drawing:</div>' % e(rid)]
        rows = []
        for k, a in enumerate(items, 1):
            self.placed[id(a)] = ("%s-%d" % (rid, k), "%d" % k)
            rows.append({"text": "%s: %s" % (a["where"], a["why"]), "ref": a.get("ref"), "kind": "attention",
                         "old": [], "new": []})
        return out + self.items_html(rid, rows)

    def graphical_section(self):
        out = ['<h2 id="ladder">Ladder and graphical logic (%d routine(s) changed)</h2>' % len(self.r["logic"]["graphical"]),
               self.legend(),
               '<p>Drawings are Rungstone\'s redrawing of what the exports hold, not a screenshot of the vendor editor. '
               'Check anything important in the vendor software.</p>',
               '<p>How to read a rung: each sentence under the two drawings has a number, and the same number sits on '
               'the element it is about, in the before drawing, the after drawing or both. Dark numbers are what '
               'changed, element by element; the amber questions the attention rules ask about an element are '
               'numbered under its sentence (1a, 1b), and those about the rung as a whole are marked "rung". A '
               'removed element leaves a faint dashed ghost marked "was here" in the after drawing, and an added one '
               'a dashed empty slot marked "added here" in the before drawing, where the neighbours on both sides are '
               'the same; a removed branch leg leaves a dashed ghost leg under what is left of its branch. Elsewhere '
               'there is no ghost, only the number on the side where the element is. Ghosts and numbers '
               'are not part of the logic. Rungstone checks, while it builds this page, that every numbered sentence '
               'points at a marked element in the drawings and that every marked element has a sentence; where they '
               'do not agree, the rung says so: read its rung text, which is always shown under the drawings.</p>']
        legend_at = len(out)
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
            self.assign_cards(k, diffs)
            covered, cards = set(), {}
            for d in diffs:
                out += self.network_card(k, d, fm.get("old"), fm.get("new"))
                covered.add(("old", str(d.get("old"))))
                covered.add(("new", str(d.get("new"))))
                for side in ("old", "new"):   # where each rung's text is shown, so a text change does not repeat it
                    if d["_nets"][0 if side == "old" else 1] is not None:
                        cards[(side, str(d.get(side)))] = ("n%d" % self.seq, d.get(side))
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
                    out.append('<div class="fallback">Also changed in this routine, shown as text: rung comments, '
                               'rung text changes without an element or wire change, and rungs that were not read '
                               'as graphs (too deep, or written in a form Rungstone does not read).</div>')
                elif all(h.get("op") == "comment" for h in rest):
                    out.append('<div class="fallback">Only rung comments changed in this routine; they are shown as '
                               'text below.</div>')
                elif self.read_as_graphs(k):
                    out.append('<div class="fallback">The rung text changed, but the comparison found no element, '
                               'connection or order change to mark in a drawing (spacing, say); the text change is '
                               'below.</div>')
                elif not c.get("graph_gaps") and "content_digest" not in (c.get("meta") or {}):
                    out.append('<div class="fallback"><b>Not drawn, shown as text:</b> the rungs of this routine could '
                               'not all be read as rung structures, so the change is shown as rung text.</div>')
                    self.stats["text"] += len([h for h in rest if h.get("op") != "comment"])
                    self.stats["text_rungs"] += ["%s text hunk" % k for h in rest if h.get("op") != "comment"]
                out += self.hunks_html(k, rest, cards)
            out += iface_list(c)
            out += self.routine_items(k)
        if self.rt_used:
            out.insert(legend_at, self.rt_legend())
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
                    e(st), e(st), e(x.get("routine")), e(x.get("kind")), e(x.get("items")), e(", ".join(x.get("writes") or []) or "nothing found")))
        out.append("</ul>")
        return out

    def tag_data_section(self):
        """Values changed in Rockwell tag data (tag_data.py): edits first, then data changed but not compared in
        detail, then values that also change while the controller runs. Nothing when no tag data changed."""
        sec = (self.r.get("data") or {}).get("tag_data") or {}
        groups = (("changed", "Values changed", "edits"), ("not_detailed", "Data changed, values not compared in detail", None),
                  ("running_only", "Values that also change while the controller runs (no preset or setting of these "
                   "tags changed)", "running"))
        if not any(sec.get(k) for k, _, _ in groups) and not sec.get("only_in_one"):
            return []
        out = ['<h2 id="tag-data">Tag data (values held in the export)</h2>',
               "<p>Values written in the export's tag data, compared tag by tag. Values that also change while the "
               "controller runs are listed apart so the edits stand out.</p>"]
        for key, title, members in groups:
            if not sec.get(key):
                continue
            out.append("<h3>%s</h3><table><tr><th>Tag</th><th>Scope</th><th>Change</th><th>Used by</th></tr>" % e(title))
            for x in sec[key]:
                if x.get(members or "") or x.get("running"):
                    rows = [(m["member"], m.get("what"), m["old"], m["new"], m.get("why_running"))
                            for m in (x.get(members) or x.get("running") or [])]
                    change = "<br>".join("<span class=\"mono\">%s</span>%s: %s &rarr; %s%s" % (
                        e(m), " (%s)" % e(w) if w else "", e("(none)" if o is None else o), e("(none)" if n is None else n),
                        " <i>%s</i>" % e(td.plain(why)) if why and key != "changed" else "") for m, w, o, n, why in rows)
                    shown = len(rows)
                    total = (x.get("counts") or {}).get(members or "running", shown)
                    if total > shown:
                        change += "<br>and %d more" % (total - shown)
                    if key == "changed" and x.get("running"):
                        change += "<br>also changed while running: %s" % e(", ".join(m["member"] for m in x["running"]))
                else:
                    change = e(td.plain(x.get("why") or ""))
                out.append("<tr><td><b>%s</b>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                    e(x["name"]), " (%s)" % e(x["data_type"]) if x.get("data_type") else "", e(x["scope"]), change,
                    e(td.plain(td.usage_text(x)))))
            out.append("</table>")
        if sec.get("only_in_one"):
            out.append("<h3>Data in one version only</h3><ul>%s</ul>" % "".join(
                "<li>%s %s (%s): only in the %s version</li>" % (e(x["where"]), e(x["name"]), e(x["scope"]),
                                                                 "before" if x["side"] == "old" else "after")
                for x in sec["only_in_one"]))
        return out

    def textual_section(self):
        tx = self.r["logic"]["textual"]
        out = ['<h2 id="text">Structured Text and other textual logic (%d routine(s) changed)</h2>' % len(tx)]
        if not tx:
            out.append("<p>No textual logic changed in what was compared.</p>")
        for c in tx:
            out.append('<div class="panel"><div class="phead">%s <span class="mono">(%s)</span></div><div class="pbody">'
                       % (e(c["routine"]), e(c.get("language"))))
            out += self.hunks_html(c["routine"], c.get("hunks") or [])
            out += iface_list(c)
            out += self.routine_items(c["routine"])
            out.append("</div></div>")
        return out

    def render(self, markdown, top=()):
        r = self.r
        if (r.get("coverage") or {}).get("status") == "none":
            return nothing_page("What changed: %s -> %s" % (r.get("before"), r.get("after")), top, self.gaps_section(),
                                [(a.get("where"), a.get("why"), a.get("ref")) for a in r.get("attention") or []], CSS)
        sm = r["summary"]
        body = []
        body.append("<h1>What changed: %s &rarr; %s</h1>" % (e(r.get("before")), e(r.get("after"))))
        body.append('<div class="note">%s</div>' % e(r.get("note")))
        body.append('<p class="experimental">%s</p>' % e(EXPERIMENTAL))
        graph = self.graphical_section()
        textual = self.textual_section()
        g = sm.get("gaps") or {}
        tiles = [self.tile(sm.get("attention", 0), "need the engineer's attention", "att"),
                 self.tile(len(r.get("gaps") or []), "could not be read or compared: %d not read, %d read in part, %d "
                           "safety-related excluded, %d changed but not read, %d never compared" % (
                               g.get("not_read", 0), g.get("partly_read", 0), g.get("safety_excluded", 0),
                               g.get("changed_not_read", 0), g.get("never_compared", 0)), "gap"),
                 self.tile(self.stats["drawn"], "rungs and ladder networks drawn before and after"),
                 self.tile(self.stats["text"], "changed networks shown as text (not drawn)"),
                 self.tile(len(self.stats["disagree"]), "drawn rungs where the report and the drawing disagree",
                           "gap" if self.stats["disagree"] else ""),
                 self.tile(len(r["logic"]["textual"]), "textual routines changed")]
        body.append('<div class="tiles">%s</div>' % "".join(tiles))
        body.append('<p>Sections: <a href="#attention">attention</a> | <a href="#not-read">could not read or compare</a>'
                    ' | <a href="#ladder">ladder and graphical</a> | <a href="#routines">routines added and removed</a>'
                    ' | <a href="#text">textual logic</a> | <a href="#full">full report</a> | <a href="#rungs">changed '
                    'rungs</a></p>')
        body += self.toc_section()
        body += self.attention_section()
        body += self.gaps_section()
        body += graph
        body += self.routines_section()
        body += textual
        body += self.tag_data_section()
        body.append('<h2 id="full">Full report</h2><p>The same text as the Markdown report: tags, data types, '
                    'declarations, tasks, I/O mapping, what else the change can reach, review questions and inputs.</p>')
        body.append('<div class="full"><pre>%s</pre></div>' % ec(markdown))
        title = e("What changed: %s -> %s" % (r.get("before"), r.get("after")))
        body[3:3] = pt.names_section()
        body[:0] = coverage_panel(top)
        return pt.finish("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
                "<meta http-equiv=\"Content-Security-Policy\" content=\"%s\">"
                "<meta name=\"referrer\" content=\"no-referrer\">"
                "<title>%s</title><style>%s</style></head><body><main>%s</main></body></html>\n"
                % (CSP, title, CSS, "\n".join(body)))


def coverage_panel(lines):
    """What the comparison did not cover, in the sentences its text output says it with (Markdown, with no text from
    an export in it): the first thing on the page. [] when everything was read."""
    said = [re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", e(x)) for x in lines if x]
    return ['<div id="coverage" class="panel gaps"><div class="pbody">%s</div></div>' % "".join(
        "<p>%s</p>" % x for x in said)] if said else []


def nothing_page(title, top, not_read, questions, css):
    """The page of a comparison in which nothing was analysed: that, what was not read and the questions there are.
    No drawing, no count and no word on what changed, so that it cannot be read as "no change"."""
    title = e(title)
    out = ["<h1>%s</h1>" % title.replace(" -&gt; ", " &rarr; "),
           "<p>Nothing could be read to compare, so nothing is drawn here. This page does not say whether anything "
           "changed.</p>"] + not_read
    if questions:
        out.append('<h2 id="questions">Questions (%d)</h2><ul>%s</ul>' % (len(questions), "".join(
            "<li><b>%s</b>: %s%s</li>" % (e(w), say_html(q), " (%s)" % e(ref) if ref else "") for w, q, ref in questions)))
    out[1:1] = pt.names_section()
    return pt.finish("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
                     "<meta http-equiv=\"Content-Security-Policy\" content=\"%s\">"
                     "<meta name=\"referrer\" content=\"no-referrer\">"
                     "<title>Nothing was analysed: %s</title><style>%s</style></head><body><main>%s</main></body></html>\n"
                     % (CSP, title, css, "\n".join(coverage_panel(top) + out)))


def net_text(net):
    try:
        return gm.describe([net], net)[0]
    except Exception as ex:  # the text description is a convenience; the change list above it is the record
        return "(no text description: %s)" % ex


def summary(d, m):
    c = m["counts"]
    if d.get("moved_rung") and not c:
        return gd.moved_sentence(d)
    if m.get("unread"):
        return "not compared: not read from the export"
    if d.get("partly_read"):
        rest = summary(dict(d, partly_read=False), m)
        return ci.partly_read_sentence(d.get("kind")) + ("" if rest.startswith("no element") else "; " + rest)
    if not c and any(x.startswith("connection ") for x in m["lines"]):
        return "connections changed"
    if not c and m["moved"]:
        return "layout only (elements moved, nothing else changed)"
    if not c and d.get("status") in ("added", "removed"):
        return "an empty rung %s" % d["status"] if d.get("language") == "RLL" else "an empty network %s" % d["status"]
    if c.get("unexplained") or d.get("unexplained"):
        return ci.unexplained_sentence(d.get("kind"))
    return ", ".join(("%d %s" % (v, k if v != 1 else k[:-1])) if k.endswith("orders") else
                     "%d element%s %s" % (v, "" if v == 1 else "s", k) for k, v in sorted(c.items())) or \
        "no element or connection changes"


def fmt_v(v):
    if v is None:
        return "(none)"
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v)


LETTERS = "abcdefghijklmnopqrstuvwxyz"


def first_sentence(text):
    """The first sentence of a report sentence (up to its first full stop or question mark followed by a space)."""
    m = re.match(r"(.+?[.?])\s", text or "")
    return m.group(1) if m else (text or "")


def say_html(text):
    """A sentence of the report, escaped, with the names it quotes (`...`) set as code."""
    return re.sub(r"`([^`]*)`", r"<code>\1</code>", e(text))


def words_of(text):
    """Every word and number of a text, lower case (names, literals, comment words), without the short ones."""
    return set(x.lower() for x in re.findall(r"[\w#.:\[\]]+", str(text or "")) if len(x) > 1 or x.isdigit())


def text_rows_html(text, items, side, net, other=None):
    """A network shown as text, one row per line, with the number of each sentence beside the rows that name what
    it is about (on this side). Every sentence about this side gets at least one row: the rows naming its
    elements (names, literals, comment words), else the rows sharing the most words with the sentence itself,
    else the first row. other: the other side's net (a sentence about neither side is shown on the after side)."""
    nodes = dict((x["id"], x) for x in (net or {}).get("nodes", []))
    lines = (text or "").split("\n")
    got = [words_of(line) for line in lines]
    marks = [[] for _ in lines]
    for k, it in enumerate(items, 1):
        want = set()
        for x in it.get(side) or []:
            if x in nodes:
                want |= words_of(" ".join(str(v) for a, v in nodes[x].items() if a not in LAYOUT and a != "pins"))
        for sub in [it] + list(it.get("subs") or []):
            if sub["kind"] == "attention":
                want |= sentence_names(sub["text"])
        hit = [i for i, g in enumerate(got) if want & g]
        about_here = bool(it.get(side)) or (not it.get("old") and not it.get("new") and (side == "new" or other is None))
        if not hit and about_here:
            words = words_of(it["text"]) - set(("removed", "added", "changed", "reconnected", "the", "of", "to"))
            best = max([len(words & g) for g in got] + [0])
            hit = [i for i, g in enumerate(got) if best and len(words & g) == best] or [0]
        for i in hit:
            marks[i].append((k, it["kind"]))
    rows = []
    for line, nums in zip(lines, marks):
        rows.append('<div class="trow">%s<span class="mono">%s</span></div>' % (
            "".join('<span class="num %s">%d</span>' % (e(kind), k) for k, kind in nums), e(line)))
    return '<div class="rows">%s</div>' % "".join(rows)


def hunks_table(hunks, badges=None, shown=None):
    """Text changes as rows; badges: {(side, row index): [(number, kind)]} shown at the end of those rows;
    shown: {(side, rung number): (anchor, number)} of rungs whose text a card on the page shows (each rung's
    text is printed once: such a row links to its card)."""
    badges, shown = badges or {}, shown or {}
    out = []
    for h in hunks:
        out.append('<table class="diff">')
        if h.get("op") == "comment":
            for side, cls, sign in (("old", "del", "-"), ("new", "add", "+")):
                for x in h.get(side) or []:
                    out.append('<tr class="%s"><td class="n">%s</td><td class="n">%s comment</td><td>%s</td></tr>'
                               % (e(cls), e(x.get("number")), e(sign), ec(x.get("comment") or "(no comment)")))
            out.append("</table>")
            continue
        for x in h.get("context_before") or []:
            out.append('<tr class="ctx"><td class="n">%s</td><td class="n"> </td><td>%s</td></tr>' % (e(x.get("number")), pt.esc_code(x.get("text"))))
        for side, cls, sign in (("old", "del", "-"), ("new", "add", "+")):
            for i, x in enumerate(h.get(side) or []):
                nums = "".join('<span class="num %s">%d</span>' % (e(kind), k) for k, kind in badges.get((side, i), []))
                at = shown.get((side, str(x.get("number")))) if h.get("kind") in (None, "rung") else None
                cell = pt.esc_code(x.get("text")) if at is None else \
                    '<a class="shown" href="#%s">rung %s %s: its text is shown with its drawing above</a>' % (
                        e(at[0]), e(at[1]), "before" if side == "old" else "after")
                out.append('<tr class="%s"><td class="n">%s</td><td class="n">%s</td><td>%s</td>%s</tr>'
                           % (e(cls), e(x.get("number")), e(sign), cell,
                              '<td class="n nums">%s</td>' % nums if nums else ""))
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


def page(report, keep, markdown, labels=None, top=()):
    """(html text, stats) of the visual page for a change_report report. top: the lines that say what was not
    analysed (change_report.coverage_lines)."""
    pt.reset()
    labels = labels or (str(report.get("before")), str(report.get("after")))
    p = Page(report, keep, labels)
    return p.render(markdown, top), p.stats
