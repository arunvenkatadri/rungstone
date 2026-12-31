"""
graph_svg.py - draw a graph_model network as a standalone SVG: a redrawing, not the vendor editor view.

Positions come from the export when it stores them (L5X FBD/SFC, PLCopen XML); otherwise a simple
deterministic layout is computed (ladder and FBD left to right by signal flow, SFC/GRAPH top to bottom).
Every drawing carries a banner saying it is a redrawing and which layout it uses, and lists what the
export held that was not read. side_by_side() draws two versions next to each other with added, removed
and changed elements highlighted.

The output is plain SVG text (no scripts, no external references), the same bytes for the same input.
"""

import re

import page_text as pt

COLORS = {"added": ("#1a7f37", "#dafbe1"), "removed": ("#cf222e", "#ffebe9"), "changed": ("#9a6700", "#fff8c5"),
          None: ("#24292f", "#ffffff")}
FONT = "font-family=\"monospace\" font-size=\"11\""
CHAR = 6.7
BANNER_H = 46
PAD = 20


def esc(s):
    return (pt.codes(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def clip(s, n=40):
    s = pt.words(s)
    return s if len(s) <= n else s[:n - 1] + "~"


def vertical(net):
    return net.get("kind") == "chart"


def label_of(n):
    k = n["kind"]
    if k in ("contact", "coil"):
        return n.get("operand") or ""
    if k in ("in_var", "out_var", "inout_var"):
        return n.get("expr") or ""
    if k in ("connector", "continuation", "label", "step", "macro_step", "stop"):
        return n.get("name") or ""
    if k in ("jump", "jump_step"):
        return n.get("target") or ""
    if k == "transition":
        return n.get("name") or n.get("condition") or ""
    if k == "action":
        return "%s %s" % (n.get("qualifier") or "N", n.get("name") or n.get("body") or "")
    if k == "block":
        return n.get("type") or ""
    return ""


def pins_side(n, vert):
    """(left/top pins, right/bottom pins) in drawing order."""
    ins = [p for p in n.get("pins", []) if p.get("dir") in ("in", "inout", "?")]
    outs = [p for p in n.get("pins", []) if p.get("dir") in ("out", "inout")]
    return ins, outs


def size(n, vert):
    k = n["kind"]
    if k in ("left_rail", "right_rail"):
        return 6, 60
    if k in ("contact", "coil"):
        return max(70, int(CHAR * len(pt.codes(clip(label_of(n), 24)))) + 10), 46
    if k == "block":
        ins, outs = pins_side(n, vert)
        w = max(90, int(CHAR * max([len(n.get("type") or ""), len(n.get("instance") or "")] +
                                   [len(a) + len(b) + 3 for a, b in zip([p["name"] or "" for p in ins] + [""] * 20,
                                                                         [p["name"] or "" for p in outs] + [""] * 20)][:max(len(ins), len(outs), 1)])) + 24)
        return min(w, 320), 34 + 18 * max(len([p for p in ins if p["dir"] != "inout"]) + len([p for p in outs if p["dir"] == "inout"]),
                                         len(outs), 1)
    if k in ("in_var", "out_var", "inout_var", "connector", "continuation", "label", "jump", "return", "result"):
        return max(60, int(CHAR * len(pt.codes(clip(label_of(n) or k, 36)))) + 24), 24
    if k in ("step", "macro_step", "stop"):
        return max(110, int(CHAR * len(pt.codes(clip(label_of(n), 30)))) + 24), 34
    if k == "transition":
        return 110, 26
    if k == "branch":
        legs = len([p for p in n.get("pins", []) if p["name"].startswith("leg") or p["dir"] == ("out" if n.get("flow") == "diverge" else "in")])
        return max(140, 120 * max(legs, 1)), 10
    if k == "jump_step":
        return max(70, int(CHAR * len(n.get("target") or "")) + 30), 26
    if k == "action":
        return max(160, int(CHAR * len(pt.codes(clip(label_of(n), 48)))) + 16), 24
    if k == "action_block":
        rows = n.get("actions", []) or [{}]
        return max(160, max(int(CHAR * len(pt.codes(clip(action_text(a), 48)))) + 16 for a in rows)), 22 * len(rows) + 4
    if k == "comment":
        lines = wrap(n.get("text") or "", 36)
        return 250, 14 * len(lines) + 12
    return 80, 24


def action_text(a):
    return "%s %s" % (a.get("qualifier") or "N", a.get("name") or a.get("body") or "")


def wrap(text, width):
    words, lines, cur = pt.words(text).split(" "), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return lines[:8] or [""]


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------

def layout(net):
    """{node id: [x, y, w, h]} and the mode ("export" or "computed")."""
    vert = vertical(net)
    nodes = net.get("nodes", [])
    sizes = dict((n["id"], size(n, vert)) for n in nodes)
    placed = [n for n in nodes if n["kind"] not in ("left_rail", "right_rail")]
    if net.get("coords") is True and placed and all(n.get("pos") for n in placed):
        return export_layout(net, sizes), "export"
    return computed_layout(net, sizes, vert), "computed"


def export_layout(net, sizes):
    nodes = net.get("nodes", [])
    xs = sorted(set(n["pos"][0] for n in nodes if n.get("pos")))
    ys = sorted(set(n["pos"][1] for n in nodes if n.get("pos")))
    gaps = sorted([b - a for a, b in zip(xs, xs[1:]) if b - a > 0] + [b - a for a, b in zip(ys, ys[1:]) if b - a > 0])
    med = gaps[len(gaps) // 2] if gaps else 100
    s = 1.0 if med >= 60 else min(40.0, 60.0 / med)
    minx = min(xs) if xs else 0
    miny = min(ys) if ys else 0
    out = {}
    for n in nodes:
        w, h = sizes[n["id"]]
        if n.get("size") and n["size"][0] and n["size"][1] and s == 1.0:
            w, h = max(w, n["size"][0]), max(h, n["size"][1])
        if n.get("pos"):
            out[n["id"]] = [PAD + (n["pos"][0] - minx) * s, PAD + (n["pos"][1] - miny) * s, w, h]
    rails = [n for n in nodes if n["id"] not in out]
    if rails:
        top = min((v[1] for v in out.values()), default=PAD)
        bottom = max((v[1] + v[3] for v in out.values()), default=PAD + 60)
        left = min((v[0] for v in out.values()), default=PAD)
        right = max((v[0] + v[2] for v in out.values()), default=PAD + 200)
        for n in rails:
            out[n["id"]] = [left - 30 if n["kind"] != "right_rail" else right + 30, top, 6, bottom - top]
    return out


def computed_layout(net, sizes, vert):
    nodes = [n for n in net.get("nodes", []) if n["kind"] != "comment"]
    comments = [n for n in net.get("nodes", []) if n["kind"] == "comment"]
    order = dict((n["id"], i) for i, n in enumerate(net.get("nodes", [])))
    succ = dict((n["id"], []) for n in nodes)
    for w in net.get("wires", []):
        if w["from"][0] in succ and w["to"][0] in succ and not w.get("feedback"):
            succ[w["from"][0]].append(w["to"][0])
    # back edges (cycles: SFC loops, ladder seal-ins never form one) found by DFS from sources in document order
    indeg = dict((x, 0) for x in succ)
    for a in succ:
        for b in succ[a]:
            indeg[b] += 1
    starts = [n["id"] for n in nodes if indeg[n["id"]] == 0 or n.get("initial")] + [n["id"] for n in nodes]
    state, back = {}, set()

    def dfs(u):
        stack = [(u, iter(succ[u]))]
        state[u] = 1
        while stack:
            v, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[v] = 2
                stack.pop()
                continue
            if state.get(nxt) == 1:
                back.add((v, nxt))
            elif nxt not in state:
                state[nxt] = 1
                stack.append((nxt, iter(succ[nxt])))
    for s_ in starts:
        if s_ not in state:
            dfs(s_)
    layer = dict((x, 0) for x in succ)
    for _ in range(len(succ) + 1):
        changed = False
        for a in succ:
            for b in succ[a]:
                if (a, b) not in back and layer[b] < layer[a] + 1:
                    layer[b] = layer[a] + 1
                    changed = True
        if not changed:
            break
    for n in nodes:  # actions sit next to their step, not below it
        if n["kind"] in ("action", "action_block"):
            preds = [w["from"][0] for w in net.get("wires", []) if w["to"][0] == n["id"]]
            if preds and preds[0] in layer:
                layer[n["id"]] = layer[preds[0]]
    if any(n["kind"] == "right_rail" for n in nodes):
        last = max(layer.values()) if layer else 0
        for n in nodes:
            if n["kind"] == "right_rail":
                layer[n["id"]] = last + 1
    layers = {}
    for n in nodes:
        layers.setdefault(layer[n["id"]], []).append(n["id"])
    pos = {}
    for L in sorted(layers):
        if L > 0:
            def bary(x):
                ps = [pos[w["from"][0]] for w in net.get("wires", []) if w["to"][0] == x and w["from"][0] in pos]
                return (sum(ps) / len(ps) if ps else 1e9, order[x])
            layers[L].sort(key=bary)
        else:
            layers[L].sort(key=lambda x: order[x])
        for i, x in enumerate(layers[L]):
            pos[x] = i
    out = {}
    if not vert:
        x = PAD + 10
        maxy = PAD
        for L in sorted(layers):
            ids = layers[L]
            colw = max(sizes[i][0] for i in ids)
            y = PAD
            for i in ids:
                w, h = sizes[i]
                out[i] = [x, y, w, h]
                y += h + 34
            maxy = max(maxy, y)
            x += colw + 70
        for n in nodes:
            if n["kind"] in ("left_rail", "right_rail"):
                out[n["id"]][3] = max(60, maxy - PAD - 34)
        y = maxy
    else:
        y = PAD
        for L in sorted(layers):
            ids = layers[L]
            rowh = max(sizes[i][1] for i in ids)
            x = PAD + 10
            for i in ids:
                w, h = sizes[i]
                out[i] = [x, y, w, h]
                x += w + 50
            y += rowh + 40
    x = PAD
    for c in comments:
        w, h = sizes[c["id"]]
        out[c["id"]] = [x, y + 10, w, h]
        x += w + 20
    return out


def pin_xy(n, box, pin, vert):
    x, y, w, h = box
    k = n["kind"]
    if k == "left_rail":
        outs = [p["name"] for p in n.get("pins", []) if p["dir"] == "out"]
        i = outs.index(pin) if pin in outs else 0
        return x + w, y + min(h - 5, 23 + 40 * i)
    if k == "right_rail":
        return x, y + 23
    if vert or k in ("step", "macro_step", "transition", "branch", "jump_step", "stop"):
        if k == "branch":
            legs = [p["name"] for p in n.get("pins", []) if p["name"] not in ("in", "out")]
            if pin in legs:
                i = legs.index(pin)
                lx = x + (i + 0.5) * w / max(len(legs), 1)
                return lx, (y + h if n.get("flow") == "diverge" else y)
            return x + w / 2, (y if pin == "in" else y + h)
        if pin == "action":
            return x + w, y + h / 2
        if pin == "condition":
            return x, y + h / 2
        if k in ("action", "action_block"):
            return x, y + h / 2
        if pin in ("out",) or (n.get("pins") and any(p["name"] == pin and p["dir"] == "out" for p in n["pins"])):
            return x + w / 2, y + h
        return x + w / 2, y
    if k in ("contact", "coil"):
        return (x, y + 30) if pin == "in" else (x + w, y + 30)
    if k == "block":
        ins, outs = pins_side(n, vert)
        lefts = [p["name"] for p in ins if p["dir"] != "inout"] + [p["name"] for p in outs if p["dir"] == "inout"]
        rights = [p["name"] for p in outs]
        d = next((p["dir"] for p in n.get("pins", []) if p["name"] == pin), "in")
        if d == "out":
            i = rights.index(pin) if pin in rights else 0
            return x + w, y + 34 + 18 * i + 4
        i = lefts.index(pin) if pin in lefts else 0
        return x, y + 34 + 18 * i + 4
    if k in ("action", "action_block"):
        return x, y + h / 2
    d = next((p["dir"] for p in n.get("pins", []) if p["name"] == pin), "in")
    return (x + w, y + h / 2) if d == "out" else (x, y + h / 2)


# --------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------

def draw_node(n, box, status, vert):
    x, y, w, h = box
    stroke, fill = COLORS.get(status, COLORS[None])
    k = n["kind"]
    sw = "2.5" if status else "1.2"
    a = 'stroke="%s" stroke-width="%s"' % (stroke, sw)
    o = ['<g class="node %s%s" data-id="%s">' % (k, (" " + status) if status else "", esc(n["id"]))]
    T = lambda tx, ty, s, anchor="start", extra="": o.append(  # noqa: E731
        '<text x="%.1f" y="%.1f" %s text-anchor="%s" fill="%s"%s>%s</text>' % (tx, ty, FONT, anchor, stroke, extra, esc(s)))
    if k in ("left_rail", "right_rail"):
        o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" %s/>' % (x, y, w, h, stroke, a))
    elif k == "contact":
        cy = y + 30
        o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" stroke="none" opacity="0.9"/>' % (x, y, w, h, fill))
        mid = x + w / 2
        o.append('<path d="M%.1f %.1fH%.1fM%.1f %.1fV%.1fM%.1f %.1fV%.1fM%.1f %.1fH%.1f" fill="none" %s/>' % (
            x, cy, mid - 6, mid - 6, cy - 9, cy + 9, mid + 6, cy - 9, cy + 9, mid + 6, cy, x + w, a))
        if n.get("negated"):
            o.append('<path d="M%.1f %.1fL%.1f %.1f" %s/>' % (mid - 9, cy + 9, mid + 9, cy - 9, a))
        if n.get("edge"):
            T(mid, cy + 4, "P" if n["edge"] == "rising" else "N", "middle")
        T(mid, y + 12, clip(n.get("operand"), 26), "middle")
    elif k == "coil":
        cy = y + 30
        mid = x + w / 2
        o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" stroke="none" opacity="0.9"/>' % (x, y, w, h, fill))
        o.append('<path d="M%.1f %.1fH%.1fM%.1f %.1fH%.1f" %s/>' % (x, cy, mid - 9, mid + 9, cy, x + w, a))
        o.append('<path d="M%.1f %.1fQ%.1f %.1f %.1f %.1fM%.1f %.1fQ%.1f %.1f %.1f %.1f" fill="none" %s/>' % (
            mid - 6, cy - 9, mid - 12, cy, mid - 6, cy + 9, mid + 6, cy - 9, mid + 12, cy, mid + 6, cy + 9, a))
        tag = {"set": "S", "reset": "R"}.get(n.get("storage")) or ("/" if n.get("negated") else "") or \
            ({"rising": "P", "falling": "N"}.get(n.get("edge")) or "")
        if tag:
            T(mid, cy + 4, tag, "middle")
        T(mid, y + 12, clip(n.get("operand"), 26), "middle")
    elif k == "block":
        o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="2" fill="%s" %s/>' % (x, y, w, h, fill, a))
        if n.get("instance"):
            T(x + w / 2, y - 4, clip(n["instance"], 40), "middle")
        T(x + w / 2, y + 14, clip(n.get("type"), 34), "middle", ' font-weight="bold"')
        if n.get("order") is not None:
            T(x + w - 3, y + 26, "#%s" % n["order"], "end")
        ins, outs = pins_side(n, vert)
        lefts = [p for p in ins if p["dir"] != "inout"] + [p for p in outs if p["dir"] == "inout"]
        for i, p in enumerate(lefts):
            py = y + 34 + 18 * i + 4
            T(x + 4, py + 4, (p["name"] or "") + (" ?" if p["dir"] == "?" else ""))
            if p.get("negated"):
                o.append('<circle cx="%.1f" cy="%.1f" r="3.5" fill="#ffffff" %s/>' % (x - 4, py, a))
        for i, p in enumerate(outs):
            py = y + 34 + 18 * i + 4
            T(x + w - 4, py + 4, p["name"] or "", "end")
            if p.get("open"):
                T(x + w + 4, py + 4, "(open)")
    elif k in ("in_var", "out_var", "inout_var", "connector", "continuation", "label", "jump", "return", "result"):
        shape = {"connector": "M%.1f %.1fH%.1fL%.1f %.1fL%.1f %.1fH%.1fZ", "continuation": "M%.1f %.1fH%.1fL%.1f %.1fL%.1f %.1fH%.1fZ"}
        if k in shape:
            o.append('<path d="%s" fill="%s" %s/>' % (shape[k] % (x, y, x + w - 10, x + w, y + h / 2, x + w - 10, y + h, x),
                                                       fill, a))
        else:
            rx = 10 if k in ("in_var", "out_var", "inout_var") else 2
            o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%d" fill="%s" %s/>' % (x, y, w, h, rx, fill, a))
        prefix = {"jump": "JMP ", "return": "RETURN", "label": "", "result": "RESULT"}.get(k, "")
        txt = prefix + (clip(label_of(n), 36) if k not in ("return", "result") else "")
        if n.get("negated"):
            txt = "NOT " + txt
        T(x + w / 2, y + 16, txt, "middle", ' font-style="italic"' if n.get("literal") else "")
        if n.get("order") is not None:
            T(x + w + 3, y - 2, "#%s" % n["order"])
    elif k in ("step", "macro_step", "stop"):
        o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" %s/>' % (x, y, w, h, fill, a))
        if n.get("initial"):
            o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="none" %s/>' % (x + 4, y + 4, w - 8, h - 8, a))
        T(x + w / 2, y + h / 2 + 4, ("STOP " if k == "stop" else "") + clip(n.get("name"), 30), "middle", ' font-weight="bold"')
    elif k == "transition":
        cx = x + w / 2
        o.append('<path d="M%.1f %.1fV%.1fM%.1f %.1fH%.1f" %s/>' % (cx, y, y + h, cx - 18, y + h / 2, cx + 18,
                                                                     'stroke="%s" stroke-width="%s"' % (stroke, "3" if status else "2")))
        T(cx + 24, y + h / 2 - 2, clip(n.get("name") or "", 30))
        cond = n.get("condition") or (("<%s>" % n["condition_ref"]) if n.get("condition_ref") else "")
        if cond:
            T(cx + 24, y + h / 2 + 11, clip(cond, 44))
    elif k == "branch":
        if n.get("branch") == "simultaneous":
            o.append('<path d="M%.1f %.1fH%.1fM%.1f %.1fH%.1f" %s/>' % (x, y + 2, x + w, x, y + 7, x + w, a))
        else:
            o.append('<path d="M%.1f %.1fH%.1f" %s/>' % (x, y + 5, x + w, a))
    elif k == "jump_step":
        o.append('<path d="M%.1f %.1fL%.1f %.1fL%.1f %.1fZ" fill="%s" %s/>' % (x + 4, y, x + 16, y, x + 10, y + 10, stroke, a))
        T(x + 22, y + 10, "-> " + clip(n.get("target"), 24))
    elif k in ("action", "action_block"):
        rows = [n] if k == "action" else (n.get("actions") or [{}])
        o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" %s/>' % (x, y, w, h, fill, a))
        for i, r in enumerate(rows):
            ry = y + 2 + 22 * i
            o.append('<path d="M%.1f %.1fV%.1f" %s/>' % (x + 26, ry, ry + 20, a))
            T(x + 13, ry + 15, r.get("qualifier") or "N", "middle")
            T(x + 32, ry + 15, clip(r.get("name") or r.get("body") or "", 44))
    elif k == "comment":
        o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#f6f8fa" stroke="%s" stroke-dasharray="4 3"/>' % (
            x, y, w, h, stroke))
        for i, line in enumerate(wrap(n.get("text") or "", 36)):
            T(x + 6, y + 15 + 14 * i, line)
    else:
        o.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" %s/>' % (x, y, w, h, fill, a))
        T(x + 4, y + 15, k)
    o.append("</g>")
    return "\n".join(o)


def wire_path(sx, sy, tx, ty, vert, ymax, xmin):
    if vert:
        if ty > sy:
            my = (sy + ty) / 2
            return "M%.1f %.1fV%.1fH%.1fV%.1f" % (sx, sy, my, tx, ty)
        return "M%.1f %.1fV%.1fH%.1fV%.1fH%.1fV%.1f" % (sx, sy, sy + 12, xmin - 12, ty - 12, tx, ty)
    if tx > sx:
        mx = max(sx + 8, tx - 16) if tx - sx > 160 else (sx + tx) / 2
        return "M%.1f %.1fH%.1fV%.1fH%.1f" % (sx, sy, mx, ty, tx)
    return "M%.1f %.1fH%.1fV%.1fH%.1fV%.1fH%.1f" % (sx, sy, sx + 12, ymax + 14, tx - 12, ty, tx)


def network_body(net, highlight=None, wire_status=None, dx=0, dy=0):
    """(svg fragment, width, height) of a network, offset by dx, dy."""
    highlight = highlight or {}
    wire_status = wire_status or {}
    vert = vertical(net)
    boxes, mode = layout(net)
    by_id = dict((n["id"], n) for n in net.get("nodes", []))
    if not boxes:
        return "", 200, 40, mode
    xmin = min(b[0] for b in boxes.values())
    ymax = max(b[1] + b[3] for b in boxes.values())
    parts = []
    for i, w in enumerate(net.get("wires", [])):
        s, t = by_id.get(w["from"][0]), by_id.get(w["to"][0])
        if s is None or t is None or s["id"] not in boxes or t["id"] not in boxes:
            continue
        st = wire_status.get(i)
        stroke = COLORS.get(st, COLORS[None])[0]
        sx, sy = pin_xy(s, boxes[s["id"]], w["from"][1], vert)
        tx, ty = pin_xy(t, boxes[t["id"]], w["to"][1], vert)
        d = wire_path(sx, sy, tx, ty, vert, ymax, xmin)
        dash = ' stroke-dasharray="5 3"' if w.get("feedback") or w.get("jump") else ""
        parts.append('<path class="wire%s" d="%s" fill="none" stroke="%s" stroke-width="%s"%s/>' % (
            (" " + st) if st else "", d, stroke, "2.5" if st else "1", dash))
    for n in net.get("nodes", []):
        if n["id"] in boxes:
            parts.append(draw_node(n, boxes[n["id"]], highlight.get(n["id"]), vert))
    width = max(b[0] + b[2] for b in boxes.values()) + PAD + 60
    height = ymax + PAD
    body = '<g transform="translate(%.1f %.1f)">\n%s\n</g>' % (dx, dy, "\n".join(parts))
    return body, width, height, mode


LAYOUT_TEXT = {"export": "element positions from the export",
               "computed": "layout computed by Rungstone (the export stores no element positions)"}


def banner(lines, width):
    out = ['<rect x="0" y="0" width="%.1f" height="%d" fill="#fff8c5" stroke="#9a6700"/>' % (width, 14 + 14 * len(lines))]
    for i, l in enumerate(lines):
        out.append('<text x="8" y="%d" %s fill="#24292f"%s>%s</text>' % (16 + 14 * i, FONT, ' font-weight="bold"' if i == 0 else "",
                                                                          esc(l)))
    return "\n".join(out), 14 + 14 * len(lines)


def footer(gaps, y, width):
    if not gaps:
        return "", 0
    out = ['<text x="8" y="%.1f" %s fill="#cf222e" font-weight="bold">Not read from the export (nothing is guessed in its place):</text>' % (y + 14, FONT)]
    for i, g in enumerate(gaps[:12]):
        out.append('<text x="16" y="%.1f" %s fill="#cf222e">- %s</text>' % (y + 28 + 14 * i, FONT, esc(clip(g, 150))))
    return "\n".join(out), 34 + 14 * min(len(gaps), 12)


def title_of(net):
    kind = {"rung": "rung", "sheet": "sheet", "network": "network", "body": "body", "chart": "chart",
            "condition": "network", "operation": "network"}.get(net.get("kind"), net.get("kind"))
    t = "%s %s (%s)" % (kind, net.get("number"), net.get("language"))
    if net.get("title"):
        t += ": " + net["title"]
    return t


def render(net, routine, source, highlight=None, wire_status=None):
    """A standalone SVG of one network."""
    body, w, h, mode = network_body(net, highlight, wire_status)
    width = max(w, 760)
    head, bh = banner(["Redrawing by Rungstone - not the vendor editor view. Check anything important in the vendor software.",
                       "%s | %s %s" % (source or "", routine or "", title_of(net)),
                       "Layout: %s." % LAYOUT_TEXT[mode]], width)
    body = body.replace('<g transform="translate(0.0 0.0)">', '<g transform="translate(0 %d)">' % (bh + 6), 1)
    foot, fh = footer(net.get("gaps", []), bh + 6 + h, width)
    height = bh + 6 + h + fh + 10
    return svg_doc(width, height, "\n".join([head, body, foot]))


def svg_doc(width, height, inner):
    return pt.finish('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">\n'
            '<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>\n%s\n</svg>\n'
            % (width, height, width, height, width, height, inner))


def side_by_side(old_net, new_net, routine, old_label, new_label, old_hl=None, new_hl=None, old_ws=None, new_ws=None,
                 summary=None):
    """Two versions of a network next to each other; removed and changed elements are marked on the old side,
    added and changed ones on the new side."""
    ob, ow, oh, om = network_body(old_net, old_hl, old_ws) if old_net else ("", 300, 60, "computed")
    nb, nw, nh, nm = network_body(new_net, new_hl, new_ws) if new_net else ("", 300, 60, "computed")
    width = max(ow + nw + 40, 900)
    net = new_net or old_net
    lines = ["Redrawing by Rungstone - not the vendor editor view. Check anything important in the vendor software.",
             "%s %s: old %s | new %s" % (routine or "", title_of(net), old_label or "", new_label or ""),
             "Layout: old %s; new %s." % (LAYOUT_TEXT[om], LAYOUT_TEXT[nm]),
             "Legend: red = removed, green = added, amber = changed." + (" " + summary if summary else "")]
    head, bh = banner(lines, width)
    top = bh + 26
    parts = [head,
             '<text x="8" y="%d" %s font-weight="bold">OLD%s</text>' % (bh + 18, FONT, "" if old_net else " (not present)"),
             '<text x="%d" y="%d" %s font-weight="bold">NEW%s</text>' % (ow + 40, bh + 18, FONT, "" if new_net else " (not present)"),
             '<path d="M%d %dV%d" stroke="#8c959f" stroke-dasharray="4 4"/>' % (ow + 20, bh + 4, top + max(oh, nh))]
    parts.append(ob.replace('<g transform="translate(0.0 0.0)">', '<g transform="translate(0 %d)">' % top, 1))
    parts.append(nb.replace('<g transform="translate(0.0 0.0)">', '<g transform="translate(%d %d)">' % (ow + 40, top), 1))
    gaps = ["old: " + g for g in (old_net or {}).get("gaps", [])] + ["new: " + g for g in (new_net or {}).get("gaps", [])]
    foot, fh = footer(gaps, top + max(oh, nh), width)
    parts.append(foot)
    return svg_doc(width, top + max(oh, nh) + fh + 10, "\n".join(parts))


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s)).strip("_")[:80] or "network"
