"""
pid_chart.py - self-contained SVG trend of one PID loop with the analysis features marked.

Panels: SP and PV (with the fitted model over a bump test, dashed), OP with its limits and the time at a limit
shaded, and a mode strip when the mode is known. Numbered markers: set-point steps (S), load disturbances (D),
windup (W), bump-test output steps (B); oscillating stretches are shaded and labelled with their period.
Long series are reduced to the minimum and maximum per pixel column, so peaks survive. No scripts, no external
references: the file is plain SVG.
"""

from xml.sax.saxutils import escape

import ops_csv as oc

BG, PANEL, GRID, TEXT, MUTED = "#15171c", "#1d2027", "#2b2f38", "#d7dae0", "#8b919c"
C_PV, C_SP, C_OP, C_MODEL, C_MARK, C_OSC, C_SAT, C_MAN = ("#4cc9f0", "#f4a261", "#90be6d", "#b8a1ff", "#ffb000",
                                                          "#e76f51", "#f28482", "#43aa8b")


def reduce(ts, vs, x0, x1, cols):
    """[(t, v)] with min and max per pixel column, in time order."""
    buckets = {}
    span = (x1 - x0) or 1.0
    for t, v in zip(ts, vs):
        if v is None:
            continue
        b = int((t - x0) / span * (cols - 1))
        lo_hi = buckets.get(b)
        if lo_hi is None:
            buckets[b] = [(t, v), (t, v)]
        else:
            if v < lo_hi[0][1]:
                lo_hi[0] = (t, v)
            if v > lo_hi[1][1]:
                lo_hi[1] = (t, v)
    out = []
    for b in sorted(buckets):
        a, c = buckets[b]
        out += sorted({a, c})
    return out


def _runs(ts, vs):
    """Split at missing values so gaps stay visible."""
    runs, cur = [], []
    for t, v in zip(ts, vs):
        if v is None:
            if cur:
                runs.append(cur)
            cur = []
        else:
            cur.append((t, v))
    if cur:
        runs.append(cur)
    return runs


def render(loop, title, features, model=None, op_limits=None, note=None):
    """features: [{"kind": "S"|"D"|"W"|"B", "t": seconds, "label": text}] and [{"kind": "osc", "t0", "t1", "label"}],
    [{"kind": "sat", "t0", "t1"}]. model: (t list, y list). Returns the SVG text."""
    W, L, R, TOP = 1100, 70, 20, 96
    PH1, PH2, PM, GAP = 230, 150, 18, 16
    pw = W - L - R
    ts = loop.t
    x0, x1 = ts[0], ts[-1]
    X = lambda t: L + (t - x0) / ((x1 - x0) or 1.0) * pw
    marks = sorted([f for f in features if f["kind"] in ("S", "D", "W", "B")], key=lambda f: f["t"])
    H = TOP + PH1 + GAP + PH2 + (GAP + PM if loop.has_mode else 0) + 50 + 15 * (len(marks) + 3)
    o = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
         'font-family="ui-monospace,Menlo,Consolas,monospace" font-size="11">' % (W, H, W, H),
         '<rect width="100%%" height="100%%" fill="%s"/>' % BG,
         '<text x="12" y="22" fill="%s" font-size="15">%s</text>' % (TEXT, escape(title)),
         '<text x="12" y="38" fill="%s" font-size="10">%s .. %s  (exported data; features found by the analysis '
         'are numbered)</text>' % (MUTED, oc.fmt_time(x0), oc.fmt_time(x1))]
    if note:
        o.append('<text x="12" y="52" fill="%s" font-size="10">%s</text>' % (MUTED, escape(note)))

    def panel(y, ph, series, label, limits=None):
        vals = [v for _, _, vs, _, _ in series for v in vs if v is not None]
        if limits:
            vals += list(limits)
        lo, hi = (min(vals), max(vals)) if vals else (0.0, 1.0)
        pad = (hi - lo) * 0.08 or 1.0
        lo, hi = lo - pad, hi + pad
        Y = lambda v: y + ph - (v - lo) / (hi - lo) * ph
        o.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s" stroke="%s"/>' % (L, y, pw, ph, PANEL, GRID))
        for k in range(5):
            v = lo + (hi - lo) * k / 4.0
            o.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/>' % (L, L + pw, Y(v), Y(v), GRID))
            o.append('<text x="%d" y="%.1f" fill="%s" text-anchor="end">%s</text>' % (L - 4, Y(v) + 4, MUTED, "%.4g" % v))
        o.append('<text x="%d" y="%d" fill="%s" transform="rotate(-90 %d %d)" text-anchor="middle">%s</text>' % (
            14, y + ph / 2, TEXT, 14, y + ph / 2, escape(label)))
        lx = L + 8
        for name, tt, vs, col, dash in series:
            for run in _runs(tt, vs):
                pts = reduce([t for t, _ in run], [v for _, v in run], x0, x1, pw)
                o.append('<polyline fill="none" stroke="%s" stroke-width="%s"%s points="%s"/>' % (
                    col, "2.4" if dash else "1.2", ' stroke-dasharray="7,4"' if dash else ' stroke-opacity="0.85"',
                    " ".join("%.1f,%.1f" % (X(t), Y(v)) for t, v in pts)))
            o.append('<rect x="%d" y="%d" width="12" height="3" fill="%s"/><text x="%d" y="%d" fill="%s">%s</text>' % (
                lx, y + 9, col, lx + 16, y + 14, TEXT, escape(name)))
            lx += 30 + 7 * len(name)
        if limits:
            for v in limits:
                o.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-dasharray="2,3"/>' % (
                    L, L + pw, Y(v), Y(v), MUTED))
        return Y

    y1 = TOP
    s1 = [("PV", ts, loop.pv, C_PV, False), ("SP", ts, loop.sp, C_SP, False)]
    if model:
        s1.append(("model (bump test fit)", model[0], model[1], C_MODEL, True))
    panel(y1, PH1, s1, "SP / PV")
    for f in features:
        if f["kind"] == "osc":
            o.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="%s" fill-opacity="0.12"/>' % (
                X(f["t0"]), y1, max(1.0, X(f["t1"]) - X(f["t0"])), PH1, C_OSC))
            o.append('<text x="%.1f" y="%d" fill="%s" font-size="10">%s</text>' % (X(f["t0"]) + 4, y1 + PH1 - 6, C_OSC,
                                                                                escape(f["label"])))
    y2 = y1 + PH1 + GAP
    panel(y2, PH2, [("OP", ts, loop.op, C_OP, False)], "OP", op_limits)
    for f in features:
        if f["kind"] == "sat":
            o.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="%s" fill-opacity="0.18"/>' % (
                X(f["t0"]), y2, max(1.0, X(f["t1"]) - X(f["t0"])), PH2, C_SAT))
    yb = y2 + PH2
    if loop.has_mode:
        ym = yb + GAP
        o.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s" stroke="%s"/>' % (L, ym, pw, PM, PANEL, GRID))
        start = None
        for k, a in enumerate(loop.auto + [None]):
            if a is False and start is None:
                start = k
            elif a is not False and start is not None:
                o.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="%s"/>' % (
                    X(ts[start]), ym, max(1.0, X(ts[min(k, len(ts) - 1)]) - X(ts[start])), PM, C_MAN))
                start = None
        o.append('<text x="%d" y="%d" fill="%s" text-anchor="end">manual</text>' % (L - 4, ym + 12, C_MAN))
        yb = ym + PM
    for k in range(7):
        t = x0 + (x1 - x0) * k / 6.0
        o.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="%s" stroke-dasharray="2,4"/>' % (X(t), X(t), TOP, yb, GRID))
        o.append('<text x="%.1f" y="%d" fill="%s" text-anchor="middle">%s</text>' % (X(t), yb + 14, MUTED, oc.fmt_time(t)[11:19]))
    for n, f in enumerate(marks, 1):
        x = X(f["t"])
        o.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="%s" stroke-dasharray="4,3"/>' % (x, x, TOP, yb, C_MARK))
        o.append('<rect x="%.1f" y="%d" width="26" height="13" rx="3" fill="%s"/><text x="%.1f" y="%d" fill="%s" '
                 'font-size="9" text-anchor="middle">%s%d</text>' % (x - 13, TOP - 15 - 14 * (n % 2), C_MARK, x,
                                                                      TOP - 5 - 14 * (n % 2), BG, f["kind"], n))
    yl = yb + 34
    for n, f in enumerate(marks, 1):
        o.append('<text x="12" y="%d" fill="%s" font-size="10">%s%d  %s  %s</text>' % (
            yl, C_MARK, f["kind"], n, oc.fmt_time(f["t"])[11:19], escape(f["label"][:140])))
        yl += 15
    o.append('<text x="12" y="%d" fill="%s" font-size="10">S set-point step, D load disturbance, W output held at a '
             'limit after the error reversed, B bump-test output step.</text>' % (yl + 4, MUTED))
    o.append('<text x="12" y="%d" fill="%s" font-size="10">Red shading: output at a limit. Orange shading: '
             'oscillation. Dashed purple: model fitted to the bump test.</text>' % (yl + 19, MUTED))
    o.append("</svg>")
    return "\n".join(o) + "\n"
