"""
pid_metrics.py - data quality and loop behaviour metrics for one PID loop, from exported historian data.

Reads set point (SP), process value (PV), controller output (OP/CV) and optionally the auto/manual mode from
historian CSV exports (through ops_csv, the same readers as historian.py), puts them on one time grid, and
computes:

  data quality   sample interval, gaps, missing values, quantisation, signs of historian compression, and for
                 every metric whether the data can support it (a metric the data cannot support is refused,
                 with the reason)
  behaviour      set-point step responses (rise time, overshoot, settling time, steady-state error, IAE, decay
                 ratio), load disturbance responses, oscillation (period, amplitude, regularity), output
                 saturation and time at limits, windup episodes, time in manual, IAE, noise
  indicators     possible causes stated as possibilities with their evidence: valve stiction or hysteresis
                 pattern, aggressive or sluggish tuning, external or shared oscillation, noise, saturation or
                 windup, data artefacts

Everything describes the exported data only. Standard library only; nothing here writes anywhere.
"""

import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ops_csv as oc  # noqa: E402

# Mode values understood without being told. Numbers and booleans are not on either list: what 0, 1 or 3 mean
# differs per system, so the user names them (--auto-values, --manual-values). Any other value is unknown and
# counts as neither automatic nor manual.
AUTO_WORDS = ("auto", "automatic", "aut", "cas", "casc", "cascade", "remote")
MANUAL_WORDS = ("man", "manual", "hand")


# ---------------------------------------------------------------- small statistics

def median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    return xs[n // 2] if n % 2 else 0.5 * (xs[n // 2 - 1] + xs[n // 2])


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = min(len(xs) - 1, max(0, int(round(q / 100.0 * (len(xs) - 1)))))
    return xs[i]


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def stdev(xs):
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def noise_sd(xs):
    """White-noise standard deviation from second differences (robust: median absolute value).
    For white noise var(x[k+1] - 2 x[k] + x[k-1]) = 6 sigma^2; slow trends cancel."""
    d2 = [abs(xs[i + 1] - 2 * xs[i] + xs[i - 1]) for i in range(1, len(xs) - 1)]
    if len(d2) < 5:
        return None
    return 1.4826 * median(d2) / math.sqrt(6.0)


def smooth(xs, w):
    """Centred moving average of odd width w (shorter at the ends); no lag."""
    if w <= 1:
        return list(xs)
    n, h = len(xs), w // 2
    pre = [0.0]
    for x in xs:
        pre.append(pre[-1] + x)
    return [(pre[min(n, i + h + 1)] - pre[max(0, i - h)]) / (min(n, i + h + 1) - max(0, i - h)) for i in range(n)]


def odd(w):
    w = max(1, int(w))
    return w if w % 2 else w + 1


# ---------------------------------------------------------------- loading

BAD_QUALITY = re.compile(r"(?i)^(bad|uncertain|questionable|invalid|comm|no ?data|substituted)")


def load(paths, roles, start=None, end=None):
    """roles {"sp": tag, "pv": tag, "op": tag, "mode": tag, "rel:<tag>": tag} -> raw series per role.

    Returns (raw {role: [(t, value)]}, counts {role: {"samples", "missing"}}, time parser, files info)."""
    tp = oc.TimeParser()
    want = {}
    for role, tag in roles.items():
        if tag:
            want.setdefault(tag.lower(), []).append(role)
    raw = {r: [] for r in roles if roles[r]}
    counts = {r: {"samples": 0, "missing": 0, "backward": 0, "duplicate": 0, "ambiguous": []} for r in raw}
    files = []
    for path in paths:
        info = oc.sniff(path)
        files.append({"file": os.path.basename(path), "layout": info["layout"]})
        last, ups, downs, top, jumps = {}, {}, {}, {}, {}
        for t, name, kind, v, q in oc.iter_samples(path, info, list(want), start, end, tp):
            for role in want.get(name.lower(), ()):
                # time order in the file: a clock that steps back (a daylight-saving fall-back in naive local
                # time, or merged exports) repeats timestamps and interleaves two stretches of process data
                if role in last:
                    if t > last[role]:
                        ups[role] = ups.get(role, 0) + 1
                    elif t < last[role]:
                        downs[role] = downs.get(role, 0) + 1
                        jumps.setdefault(role, []).append((t, top[role]))
                last[role] = t
                top[role] = max(top.get(role, t), t)
                if kind == "none" or (q and BAD_QUALITY.match(q)):
                    counts[role]["missing"] += 1
                    continue
                if role != "mode" and kind == "str":
                    counts[role]["missing"] += 1
                    continue
                raw[role].append((t, v))
                counts[role]["samples"] += 1
        for role, js in jumps.items():
            if ups.get(role, 0) and downs.get(role, 0) and not (downs[role] > 0.9 * (ups[role] + downs[role])):
                counts[role]["backward"] += len(js)
                counts[role]["ambiguous"] += [[a, b] for a, b in js]
    for r in raw:
        raw[r].sort(key=lambda x: x[0])
        s = raw[r]
        dups = [s[i][0] for i in range(1, len(s)) if s[i][0] == s[i - 1][0]]
        counts[r]["duplicate"] = len(dups)
        if dups:
            counts[r]["ambiguous"].append([min(dups), max(dups)])
    return raw, counts, tp, files


def time_order_problems(counts):
    """Text describing timestamps that step back or repeat, and the merged ambiguous time spans."""
    texts, spans = [], []
    back = [r.upper() for r in ("sp", "pv", "op", "mode") if counts.get(r, {}).get("backward")]
    dup = [r.upper() for r in ("sp", "pv", "op", "mode") if counts.get(r, {}).get("duplicate")]
    if back:
        n = max(counts[r.lower()]["backward"] for r in back)
        texts.append("the time steps back %d time(s) in the file for %s (for example a daylight-saving fall-back in "
                     "local time without an offset)" % (n, ", ".join(back)))
    if dup:
        texts.append("repeated timestamps for %s (%s)" % (", ".join(dup), ", ".join(
            "%s %d" % (r, counts[r.lower()]["duplicate"]) for r in dup)))
    for c in counts.values():
        spans += c.get("ambiguous", [])
    spans.sort()
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return texts, merged


def mode_text(v):
    return (("%g" % v) if isinstance(v, float) else str(v)).strip().lower()


def mode_is_auto(v, auto_values=AUTO_WORDS, manual_values=MANUAL_WORDS):
    """True (automatic), False (manual) or None (a value on neither list: unknown)."""
    s = mode_text(v)
    if s in auto_values:
        return True
    if s in manual_values:
        return False
    return None


# ---------------------------------------------------------------- data quality per tag

def tag_quality(series, numeric=True):
    ts = [t for t, _ in series]
    dts = [b - a for a, b in zip(ts, ts[1:]) if b > a]
    out = {"samples": len(series)}
    if not dts:
        return out
    med = median(dts)
    irregular = sum(1 for d in dts if abs(d - med) > 0.25 * med) / float(len(dts))
    # regular samples: a gap is 5 intervals; irregular (compressed) samples: long intervals are normal, so only
    # 20 median intervals or more count
    gap_at = (5.0 if irregular < 0.2 else 20.0) * med
    gaps = [(ts[i], b - a) for i, (a, b) in enumerate(zip(ts, ts[1:])) if b - a > gap_at]
    out.update(median_interval_s=med, p90_interval_s=pct(dts, 90), max_interval_s=max(dts),
               irregular_fraction=round(irregular, 4), gaps=len(gaps), gap_threshold_s=gap_at,
               longest_gap_s=max((g for _, g in gaps), default=0.0),
               gap_list=[{"t": oc.fmt_time(t), "s": g} for t, g in gaps[:10]])
    if numeric:
        vs = [v for _, v in series]
        out["min"], out["max"] = min(vs), max(vs)
        diffs = [abs(b - a) for a, b in zip(vs, vs[1:])]
        nz = [d for d in diffs if d > 1e-12]
        # repeated values count only while the signal is clearly moving (more than 10 resolution steps across
        # the 11 samples around; the smallest steps are the resolution): a steady or slowly settling noise-free
        # signal holds still by itself and is not a sign of compression
        res = pct(nz, 2) if nz else 0.0
        moving = [i for i in range(5, len(diffs) - 5) if abs(vs[i + 6] - vs[i - 5]) > 10.0 * res > 0]
        out["repeated_fraction"] = (round(sum(1 for i in moving if diffs[i] <= 1e-12) / float(len(moving)), 4)
                                    if len(moving) > 20 else 0.0)
        if nz:
            q = pct(nz, 2)
            on = sum(1 for d in nz if abs(d / q - round(d / q)) < 0.05) / float(len(nz)) if q > 0 else 0.0
            out["resolution"] = q if on >= 0.95 else None
        sd = noise_sd(vs)
        out["noise_sd"] = sd
        if len(vs) > 10 and irregular < 0.2:
            # on a straight line over 10 samples each side while clearly moving: the slope over the next 10
            # samples equals the slope over the last 10 to within rounding. A smooth curve rounded to the export's
            # resolution is locally straight sample to sample, but not over 20 samples; an interpolated
            # compressed record is.
            lin = [i for i in range(10, len(vs) - 10) if abs(vs[i + 10] - vs[i - 10]) > 100.0 * res > 0]
            out["linear_fraction"] = (round(sum(1 for i in lin if abs((vs[i + 10] - vs[i]) - (vs[i] - vs[i - 10]))
                                                <= 2.0 * res) / float(len(lin)), 4) if len(lin) > 20 else 0.0)
    return out


def compression_signs(q):
    """Signs that a historian compressed the tag (exception or swinging-door) before export."""
    signs = []
    if q.get("irregular_fraction", 0) > 0.2:
        signs.append("irregular sample times (%.0f%% of intervals differ from the median by more than 25%%)"
                     % (100 * q["irregular_fraction"]))
    if q.get("repeated_fraction", 0) > 0.3 and q.get("max", 0) != q.get("min", 0):
        signs.append("repeated values (%.0f%% of samples identical to the previous one while the signal moves)"
                     % (100 * q["repeated_fraction"]))
    if q.get("linear_fraction", 0) > 0.3:
        signs.append("straight-line segments (%.0f%% of moving samples exactly on a line through their neighbours)"
                     % (100 * q["linear_fraction"]))
    return signs


# ---------------------------------------------------------------- alignment

def _hold(series, grid):
    out, j, n = [], -1, len(series)
    for t in grid:
        while j + 1 < n and series[j + 1][0] <= t + 1e-9:
            j += 1
        out.append(series[j][1] if j >= 0 else None)
    return out


def _interp(series, grid):
    out, j, n = [], 0, len(series)
    for t in grid:
        while j + 1 < n and series[j + 1][0] <= t:
            j += 1
        if not n or t < series[0][0] or t > series[-1][0]:
            out.append(None)
            continue
        if j + 1 >= n or series[j][0] >= t:
            out.append(series[j][1])
            continue
        (t0, v0), (t1, v1) = series[j], series[j + 1]
        out.append(v0 + (v1 - v0) * (t - t0) / (t1 - t0))
    return out


class Loop(object):
    """SP, PV, OP (and mode) on one uniform time grid."""

    def __init__(self, raw, quality, auto_values=AUTO_WORDS, max_points=200000, ambiguous=(), manual_values=MANUAL_WORDS):
        pv = raw["pv"]
        q = quality["pv"]
        self.compressed = bool(compression_signs(q))
        regular = q.get("irregular_fraction", 1.0) < 0.2
        self.decimated = 1
        if regular:
            grid = []
            for t, _ in pv:
                if not grid or t > grid[-1]:
                    grid.append(t)
            self.h = q["median_interval_s"]
            if len(grid) > max_points:  # very long records: every m-th sample (stated in the report)
                self.decimated = m = -(-len(grid) // max_points)
                grid = grid[::m]
                self.h *= m
            self.resampled = False
        else:
            ts = [t for t, _ in pv]
            dts = [b - a for a, b in zip(ts, ts[1:]) if b > a]
            span = ts[-1] - ts[0]
            self.h = max(pct(dts, 10), span / float(max_points))
            n = int(span / self.h) + 1
            grid = [ts[0] + i * self.h for i in range(n)]
            self.resampled = True
        self.t = grid
        fill = _interp if not regular else _hold
        self.pv = fill(pv, grid)
        self.op = fill(raw["op"], grid) if raw.get("op") else [None] * len(grid)
        self.sp = _hold(raw["sp"], grid) if raw.get("sp") else [None] * len(grid)
        self.has_mode = bool(raw.get("mode"))
        if self.has_mode:
            m = _hold(raw["mode"], grid)
            self.auto = [None if v is None else mode_is_auto(v, auto_values, manual_values) for v in m]
            show = lambda v: ("%g" % v) if isinstance(v, float) else str(v)
            self.mode_values = sorted(set(show(v) for _, v in raw["mode"]))[:10]
            self.unknown_modes = sorted(set(show(v) for _, v in raw["mode"]
                                            if mode_is_auto(v, auto_values, manual_values) is None))[:10]
        else:
            self.auto = [True] * len(grid)
            self.mode_values = []
            self.unknown_modes = []
        # invalid where a value is missing or a gap in PV or OP covers the sample
        self.valid = [all(x is not None for x in (a, b, c)) for a, b, c in zip(self.sp, self.pv, self.op)]
        # On the regular grid (the PV's own timestamps) a gap leaves no grid points inside it, so the first sample
        # after any interval longer than 1.5 median intervals is marked invalid too: runs of valid samples never
        # span a gap and stay evenly spaced. Resampled grids invalidate the points inside long gaps.
        for role in ("pv", "op"):
            s = raw.get(role) or []
            if role not in quality:
                continue
            thr = quality[role].get("gap_threshold_s")
            if regular and quality[role].get("median_interval_s"):
                thr = min(thr or 1e300, 1.5 * max(quality[role]["median_interval_s"], self.h))
            if not thr:
                continue
            k = 0
            for (ta, _), (tb, _) in zip(s, s[1:]):
                if tb - ta > thr:
                    while k < len(grid) and grid[k] <= ta:
                        k += 1
                    while k < len(grid) and (grid[k] < tb or (regular and grid[k] <= tb)):
                        self.valid[k] = False
                        k += 1
        # stretches whose timestamps repeat or step back: the order of the samples there is unknown
        self.ambiguous = [list(x) for x in ambiguous]
        for a, b in self.ambiguous:
            for k, t in enumerate(grid):
                if a - self.h <= t <= b + self.h:
                    self.valid[k] = False
        self.related = {r[4:]: fill(v, grid) for r, v in raw.items() if r.startswith("rel:")}

    def segments(self, auto=True, min_len=2):
        """[(i0, i1)] half-open runs of valid samples in the given mode."""
        out, i0 = [], None
        for i, (v, a) in enumerate(zip(self.valid, self.auto)):
            ok = v and (a == auto)
            if ok and i0 is None:
                i0 = i
            elif not ok and i0 is not None:
                if i - i0 >= min_len:
                    out.append((i0, i))
                i0 = None
        if i0 is not None and len(self.t) - i0 >= min_len:
            out.append((i0, len(self.t)))
        return out


# ---------------------------------------------------------------- behaviour metrics

def sp_events(loop, i0, i1, thr):
    """Set-point changes in [i0, i1): [(index of first change, value before, value after, end index of ramp)]."""
    ev = []
    i = i0 + 1
    while i < i1:
        if abs(loop.sp[i] - loop.sp[i - 1]) > thr:
            j = i
            while j + 1 < i1 and j + 1 - i < 5 and any(abs(loop.sp[k] - loop.sp[k - 1]) > thr for k in range(j + 1, min(i1, j + 4))):
                j += 1
            ev.append((i, loop.sp[i - 1], loop.sp[j], j))
            i = j + 1
        else:
            i += 1
    return ev


def step_response(loop, i, end, before, after, sigma, h):
    """One set-point step in automatic, measured on PV over [i, end). The response ends once PV has stayed in the
    settling band for a quarter of the time it took to get there (so a later disturbance is not counted)."""
    s = after - before
    n_pre = min(10, i)
    pv0 = mean(loop.pv[i - n_pre:i]) if n_pre else loop.pv[i]
    seg = loop.pv[i:end]
    n = len(seg)
    sig = sigma or 0.0
    w = odd(min((60.0 * sig / abs(s)) ** 2, max(1, n // 25)))
    r = [(y - pv0) / s for y in smooth(seg, w)]
    resid = 3.0 * sig / math.sqrt(w) / abs(s)
    out = {"t": oc.fmt_time(loop.t[i]), "index": i, "from": before, "to": after, "size": s,
           "window_s": n * h, "smoothing_samples": w}
    if resid > 0.1:
        out["refused"] = "noise is too large compared with this step (3 sigma = %.0f%% of the step after smoothing)" % (100 * resid)
        out["end_index"] = end
        return out
    band = max(0.05, resid)
    out["settling_band_pct"] = 100 * band
    # crossing times on a copy smoothed over a tenth of a rough rise time (a slow approach is otherwise read early)
    rough = smooth(seg, odd(max(1, n // 25)))
    k10 = next((k for k, y in enumerate(rough) if (y - pv0) / s >= 0.1), None)
    k90 = next((k for k, y in enumerate(rough) if (y - pv0) / s >= 0.9), None)
    wr = odd(max(w, (k90 - k10) // 10)) if k10 is not None and k90 is not None else w
    rc = [(y - pv0) / s for y in smooth(seg, wr)] if wr != w else r
    t10 = next((k for k, v in enumerate(rc) if v >= 0.1), None)
    t90 = next((k for k, v in enumerate(rc) if v >= 0.9), None)
    out["rise_time_s"] = (t90 - t10) * h if t10 is not None and t90 is not None else None
    if out["rise_time_s"] is None:
        out["rise_note"] = "PV did not reach 90% of the step within the window"
    inside = [abs(v - 1.0) <= band for v in rc]
    # earliest k that stays inside long enough: scan forward with the run lengths
    settle = None
    k = 0
    while k < n:
        if inside[k]:
            j = k
            while j < n and inside[j]:
                j += 1
            if j - k >= max(10, k // 4):
                settle = k
                break
            k = j
        else:
            k += 1
    resp_end = n if settle is None else min(n, settle + max(10, settle // 4))
    out["end_index"] = i + resp_end
    if settle is not None:
        out["settling_time_s"] = settle * h
        j = settle
        while j < n and inside[j]:
            j += 1
        ess = mean([loop.sp[k] - loop.pv[k] for k in range(i + (settle + j) // 2, i + j)])
    else:
        out["settling_time_s"] = None
        out["settling_note"] = "PV had not settled within +/-%.0f%% of the step before the window ended" % (100 * band)
        tail = max(1, n // 5)
        ess = mean([loop.sp[k] - loop.pv[k] for k in range(end - tail, end)])
    out["steady_state_error"] = ess
    out["steady_state_error_pct_of_step"] = 100.0 * ess / abs(s)
    # peak on a smoother copy (noise would otherwise read as overshoot), never wider than half the rise time
    cap = max(1, n // 25) if out["rise_time_s"] is None else max(1, int(out["rise_time_s"] / h / 2))
    wp = odd(min((300.0 * sig / abs(s)) ** 2, cap))
    rp = [(y - pv0) / s for y in smooth(seg, wp)]
    out["overshoot_pct"] = max(0.0, (max(rp[:resp_end]) - 1.0) * 100.0)
    out["overshoot_resolution_pct"] = 300.0 * sig / math.sqrt(wp) / abs(s)
    out["iae"] = sum(abs(loop.sp[k] - loop.pv[k]) for k in range(i, i + resp_end)) * h
    peaks, cur, above = [], 0.0, False
    for v in rp[:resp_end]:
        x = v - 1.0
        if x > band:
            above, cur = True, max(cur, x)
        elif above and x < 0:
            peaks.append(cur)
            above, cur = False, 0.0
    if above:
        peaks.append(cur)
    out["decay_ratio"] = (peaks[1] / peaks[0]) if len(peaks) >= 2 and peaks[0] > 0 else None
    return out


def idle_index(u, y, i0, i1, sign, su, sy):
    """Hagglund's (1999) idle index on smoothed, lagged increments of OP and PV: near +1 means OP and PV creep in
    the same direction (sluggish), near -1 that they move against each other. sign = +1 for a positive process
    gain. Increments inside the noise are skipped."""
    n = i1 - i0
    w = odd(max(5, n // 50))
    us, ys = smooth(u[i0:i1], w), smooth(y[i0:i1], w)
    cu = max(3.0 * (su or 0.0) * math.sqrt(2.0 / w), 1e-9)
    cy = max(3.0 * (sy or 0.0) * math.sqrt(2.0 / w), 1e-9)
    pos = neg = 0
    for k in range(w, n, w):
        du, dy = us[k] - us[k - w], ys[k] - ys[k - w]
        if abs(du) > cu and abs(dy) > cy:
            if du * dy * sign > 0:
                pos += 1
            else:
                neg += 1
    if pos + neg < 5:
        return None, pos + neg
    return (pos - neg) / float(pos + neg), pos + neg


def oscillation(x, h, sigma, min_amp, t0_index=0):
    """Oscillation in x (one SP-constant stretch): period from up-crossings of the mean with hysteresis,
    regularity r = mean(T) / (3 * sd(T)) (Thornhill, Huang and Zhang 2003: r > 1 is a regular oscillation)."""
    if len(x) < 20:
        return None
    m = mean(x)
    hyst = max(2.0 * (sigma or 0.0), 0.25 * min_amp)
    state, ups, peaks, cur, last_cross = 0, [], [], 0.0, None
    for k, v in enumerate(x):
        d = v - m
        if state <= 0 and d > hyst:
            if state < 0:
                peaks.append(cur)
            k0 = k
            while k0 > 0 and x[k0 - 1] - m > 0:
                k0 -= 1
            ups.append(k0)
            state, cur = 1, 0.0
        elif state >= 0 and d < -hyst:
            if state > 0:
                peaks.append(cur)
            state, cur = -1, 0.0
        cur = max(cur, abs(d))
        last_cross = k
    periods = [(b - a) * h for a, b in zip(ups, ups[1:])]
    if len(periods) < 4:
        return {"detected": False, "cycles": len(periods), "reason": "fewer than 4 full cycles"}
    sdp = stdev(periods)
    T = mean(periods)
    reg = T / (3.0 * sdp) if sdp > 0 else float("inf")
    amp = median(peaks) if peaks else 0.0
    out = {"cycles": len(periods), "period_s": T, "period_sd_s": sdp, "regularity": reg, "amplitude": amp,
           "samples_per_period": T / h, "first_index": t0_index + ups[0], "last_index": t0_index + ups[-1]}
    if T / h < 8:
        out.update(detected=False, reason="fewer than 8 samples per period: the sampling is too slow to measure it")
    elif reg <= 1.0:
        out.update(detected=False, reason="crossings are irregular (regularity %.2f <= 1)" % reg)
    elif amp < min_amp:
        out.update(detected=False, reason="amplitude %.3g below the significance threshold %.3g" % (amp, min_amp))
    else:
        out["detected"] = True
    return out


def ccf(a, b, maxlag):
    """Normalised cross-correlation r(lag) = corr(a[k], b[k + lag]) for lag in [-maxlag, maxlag]."""
    n = len(a)
    ma, mb = mean(a), mean(b)
    da, db = [x - ma for x in a], [x - mb for x in b]
    sa = math.sqrt(sum(x * x for x in da)) or 1.0
    sb = math.sqrt(sum(x * x for x in db)) or 1.0
    out = {}
    for lag in range(-maxlag, maxlag + 1):
        if lag >= 0:
            s = sum(da[k] * db[k + lag] for k in range(n - lag))
        else:
            s = sum(da[k - lag] * db[k] for k in range(n + lag))
        out[lag] = s / (sa * sb)
    return out


def shape(loop, i0, i1, period_s, h, sign):
    """Stiction evidence for one oscillating stretch: OP-PV cross-correlation symmetry (Horch 1999),
    PV squareness, and how straight OP is between reversals."""
    P = max(2, int(round(period_s / h)))
    if i1 - i0 > max(20000, 40 * P):  # long records: the middle 20000 samples (at least 40 periods) are enough
        mid = (i0 + i1) // 2
        half = max(10000, 20 * P)
        i0, i1 = max(i0, mid - half), min(i1, mid + half)
    pv, op = loop.pv[i0:i1], loop.op[i0:i1]
    r = ccf(op, pv, P // 2)
    rmax_lag = max(r, key=lambda k: abs(r[k]))
    sym = abs(r[0]) / (abs(r[rmax_lag]) or 1.0)
    m = mean(pv)
    peaks = sorted(abs(x - m) for x in pv)
    amp = pct(peaks, 95) or 1.0
    square = sum(1 for x in pv if abs(x - m) > 0.7 * amp) / float(len(pv))
    # OP straightness: R^2 of a line through OP over each half period
    half = max(3, P // 2)
    r2s = []
    for k in range(0, len(op) - half, half):
        seg = op[k:k + half]
        xs = list(range(len(seg)))
        mx, my = mean(xs), mean(seg)
        sxx = sum((x - mx) ** 2 for x in xs)
        sxy = sum((x - mx) * (y - my) for x, y in zip(xs, seg))
        syy = sum((y - my) ** 2 for y in seg)
        if syy > 0:
            r2s.append((sxy * sxy) / (sxx * syy))
    return {"ccf_at_zero": r[0], "ccf_peak": r[rmax_lag], "ccf_peak_lag_s": rmax_lag * h,
            "ccf_symmetry": sym, "pv_squareness": square,
            "op_straightness": median(r2s) if r2s else None, "phase_deg": 360.0 * rmax_lag * h / period_s,
            "reverse_sign_expected": sign}


def disturbances(loop, i0, i1, thr, h, sigma):
    """Load disturbance responses in one SP-constant auto stretch: excursions of |SP - PV| beyond thr."""
    e = [loop.sp[k] - loop.pv[k] for k in range(i0, i1)]
    w = odd(min(max(1, (3.0 * (sigma or 0.0) / (0.3 * thr)) ** 2), 61))
    es = smooth(e, w)
    out, k, n = [], 0, len(es)
    while k < n:
        if abs(es[k]) > thr:
            a = k
            while a > 0 and abs(es[a - 1]) > thr / 2.0:
                a -= 1
            peak_k = k
            j = k
            while j < n and not (abs(es[j]) < thr / 2.0 and all(abs(x) < thr / 2.0 for x in es[j:j + 10])):
                if abs(es[j]) > abs(es[peak_k]):
                    peak_k = j
                j += 1
            rec = (j - a) * h if j < n else None
            out.append({"t": oc.fmt_time(loop.t[i0 + a]), "index": i0 + a, "end_index": i0 + min(j, n - 1),
                        "peak_deviation": es[peak_k], "time_to_peak_s": (peak_k - a) * h, "recovery_time_s": rec,
                        "iae": sum(abs(x) for x in e[a:min(j, n)]) * h})
            k = j + 1
        else:
            k += 1
    return out


def saturation(loop, limits, h, sigma_e, sign):
    lo, hi = limits
    tol = 0.005 * (hi - lo)
    eps = []
    cur = None
    for k in range(len(loop.t)):
        if not loop.valid[k] or loop.auto[k] is not True:
            side = None
        elif loop.op[k] >= hi - tol:
            side = "high"
        elif loop.op[k] <= lo + tol:
            side = "low"
        else:
            side = None
        if side and cur and cur["side"] == side and cur["end"] == k:
            cur["end"] = k + 1
        elif side:
            cur = {"side": side, "start": k, "end": k + 1}
            eps.append(cur)
    auto_n = sum(1 for v, a in zip(loop.valid, loop.auto) if v and a is True)
    hi_n = sum(e["end"] - e["start"] for e in eps if e["side"] == "high")
    lo_n = sum(e["end"] - e["start"] for e in eps if e["side"] == "low")
    windup = []
    thr = max(3.0 * (sigma_e or 0.0), 1e-9)
    for e in eps:
        # at the high limit a reverse-acting loop wants less output once PV is above SP (error < 0)
        want_less = -1 if e["side"] == "high" else 1
        for k in range(e["start"], e["end"]):
            err = (loop.sp[k] - loop.pv[k]) * sign
            if err * want_less > thr:
                stay = (e["end"] - k) * h
                if e["end"] - k >= max(10, 0.1 * (e["end"] - e["start"])):
                    windup.append({"side": e["side"], "t": oc.fmt_time(loop.t[k]), "stayed_at_limit_s": stay,
                                   "index": k, "end_index": e["end"]})
                break
    return {"limits": [lo, hi], "tolerance": tol, "time_at_high_s": hi_n * h, "time_at_low_s": lo_n * h,
            "fraction_at_limits": (hi_n + lo_n) / float(auto_n) if auto_n else None, "episodes": len(eps),
            "longest_s": max(((e["end"] - e["start"]) * h for e in eps), default=0.0),
            "episode_list": [{"side": e["side"], "t": oc.fmt_time(loop.t[e["start"]]), "s": (e["end"] - e["start"]) * h,
                              "index": e["start"], "end_index": e["end"]} for e in eps[:20]],
            "windup": windup}


def analyse(loop, quality, pv_span=None, op_limits=None, sign=1, op_span=None):
    """All behaviour metrics and the support table. sign = +1 when the process gain is positive."""
    h = loop.h
    valid_pv = [p for p, v in zip(loop.pv, loop.valid) if v]
    sigma = quality["pv"].get("noise_sd") or 0.0
    if pv_span:
        scale = pv_span
    else:
        scale = ((pct(valid_pv, 99) - pct(valid_pv, 1)) if valid_pv else 0.0) or 1.0
    coarse = quality["pv"].get("resolution") is not None and quality["pv"]["resolution"] >= 0.5 * max(sigma, 1e-12)
    compressed = loop.compressed
    support = {}
    res = {"scale": scale, "op_span": op_span or (op_limits[1] - op_limits[0] if op_limits else None), "scale_source": "PV span" if pv_span else "PV range in the data (1st to 99th percentile)",
           "noise_sd": None if (compressed or coarse) else sigma}

    def refuse(name, why):
        support[name] = {"status": "refused", "reason": why}

    def ok(name, note=None):
        support[name] = {"status": "assessed"} if not note else {"status": "assessed", "note": note}

    # time in manual
    total = sum(1 for v in loop.valid if v) * h
    if loop.has_mode:
        man = sum(1 for v, a in zip(loop.valid, loop.auto) if v and a is False) * h
        res["time_in_manual_s"], res["time_total_s"] = man, total
        res["fraction_manual"] = man / total if total else None
        res["mode_values"] = loop.mode_values
        res["unknown_mode_values"] = loop.unknown_modes
        if loop.unknown_modes:
            unk = sum(1 for v, a in zip(loop.valid, loop.auto) if v and a is None) * h
            res["time_mode_unknown_s"] = unk
            ok("time in manual", "mode values %s are neither automatic nor manual words and count as neither (%.0f s); "
               "name them with --auto-values or --manual-values" % (", ".join(loop.unknown_modes), unk))
        else:
            ok("time in manual")
    else:
        support["time in manual"] = {"status": "not assessed", "reason": "no mode tag given"}
    # IAE and mean error in auto
    auto_k = [k for k in range(len(loop.t)) if loop.valid[k] and loop.auto[k] is True]
    if auto_k:
        iae = sum(abs(loop.sp[k] - loop.pv[k]) for k in auto_k) * h
        res["iae"] = iae
        res["iae_per_hour"] = iae / (len(auto_k) * h / 3600.0)
        res["mean_abs_error_pct_of_scale"] = 100.0 * iae / (len(auto_k) * h) / scale
        ok("IAE", "includes set-point changes and disturbances")
    else:
        refuse("IAE", "no samples in automatic mode")
    # noise
    if compressed:
        refuse("noise level", "the PV looks compressed by the historian, which removes noise")
    elif coarse:
        refuse("noise level", "PV resolution (%.3g) is coarse compared with its noise" % quality["pv"]["resolution"])
    else:
        op_sd = quality["op"].get("noise_sd") if "op" in quality else None
        res["noise"] = {"pv_noise_sd": sigma, "pv_noise_pct_of_scale": 100 * sigma / scale, "op_noise_sd": op_sd}
        ok("noise level", "white-noise estimate from second differences")
    # set-point steps, oscillation and disturbances per auto stretch
    steps, osc_runs, dist, ii_steps, ii_dist = [], [], [], [], []
    sp_thr = max(1e-9, 0.002 * scale)
    su = quality.get("op", {}).get("noise_sd") or 0.0
    moving_sp = False
    quiet = []  # (a, b): SP constant, no step response in progress
    for i0, i1 in loop.segments(True, min_len=10):
        ev = sp_events(loop, i0, i1, sp_thr)
        if len(ev) > 0.05 * (i1 - i0):
            moving_sp = True
            continue
        nxt = [e[0] for e in ev[1:]] + [i1]
        quiet_start = i0
        for (i, before, after, jend), end in zip(ev, nxt):
            if quiet_start is not None and i - quiet_start >= 20:
                quiet.append((quiet_start, i))
            quiet_start = None
            if abs(after - before) >= max(5.0 * sigma, 0.005 * scale) and end - i >= 10:
                st = step_response(loop, i, end, before, after, sigma, h)
                if op_limits:
                    tol = 0.005 * (op_limits[1] - op_limits[0])
                    sat = sum(1 for k in range(i, end) if loop.op[k] >= op_limits[1] - tol or loop.op[k] <= op_limits[0] + tol)
                    if sat:
                        st["output_at_limit_s"] = sat * h
                ii, nn = idle_index(loop.op, loop.pv, i, st["end_index"], sign, su, sigma)
                st["idle_index"] = ii
                steps.append(st)
                if st.get("settling_time_s") is not None:
                    quiet_start = st["end_index"]
            else:
                quiet_start = jend + 1
            if quiet_start is not None and end - quiet_start < 20:
                quiet_start = None
            if quiet_start is None:
                continue
        if quiet_start is not None and i1 - quiet_start >= 20:
            quiet.append((quiet_start, i1))
        # oscillation: every SP-constant stretch (including step responses that never settled)
        for a, b in zip([i0] + [e[3] + 1 for e in ev], [e[0] for e in ev] + [i1]):
            if b - a < 20:
                continue
            e_sig = [loop.sp[k] - loop.pv[k] for k in range(a, b)]
            o = oscillation(e_sig, h, sigma, max(3.0 * sigma, 0.0025 * scale), a)
            if o:
                o["t_start"], o["t_end"] = oc.fmt_time(loop.t[a]), oc.fmt_time(loop.t[b - 1])
                o["start_index"], o["end_index"] = a, b
                osc_runs.append(o)
    osc_det = [o for o in osc_runs if o.get("detected")]
    for st in steps:
        if any(o["start_index"] < st["end_index"] and o["end_index"] > st["index"] for o in osc_det):
            st["oscillating"] = True
            st["note"] = "a sustained oscillation runs through this response: overshoot and settling reflect it"
        elif st.get("idle_index") is not None and not st.get("output_at_limit_s"):
            ii_steps.append(st["idle_index"])
    # load disturbances: SP constant, outside step responses and oscillations
    for a, b in quiet:
        if moving_sp or any(o["start_index"] < b and o["end_index"] > a for o in osc_det):
            continue
        for d in disturbances(loop, a, b, max(4.0 * sigma, 0.01 * scale), h, sigma):
            ii, nn = idle_index(loop.op, loop.pv, d["index"], d["end_index"] + 1, sign, su, sigma)
            d["idle_index"] = ii
            if ii is not None:
                ii_dist.append(ii)
            dist.append(d)
    if moving_sp:
        refuse("set-point step response", "the set point moves almost continuously (ramp or cascade); no steps to measure")
    elif steps:
        ok("set-point step response")
    else:
        support["set-point step response"] = {"status": "not assessed", "reason": "no set-point steps in automatic mode"}
    res["sp_steps"] = steps
    res["disturbances"] = dist
    if dist:
        ok("load disturbance response", "excursions of the set-point error beyond the threshold while SP was constant")
    else:
        support["load disturbance response"] = {"status": "not assessed" if not moving_sp else "refused",
                                                "reason": "no load disturbance found while SP was constant and the loop settled"
                                                if not moving_sp else "the set point moves almost continuously"}
    res["oscillation"] = osc_runs
    if osc_runs:
        ok("oscillation", "set-point error, stretches with constant SP in automatic mode")
    else:
        support["oscillation"] = {"status": "not assessed", "reason": "no stretch with constant SP long enough (20 samples)"}
    res["idle_index"] = {"steps": median(ii_steps) if ii_steps else None,
                         "disturbances": median(ii_dist) if ii_dist else None}
    # oscillation in manual: PV moves on its own while OP is fixed
    man_osc = []
    if loop.has_mode:
        for a, b in loop.segments(False, min_len=20):
            o = oscillation(loop.pv[a:b], h, sigma, max(3.0 * sigma, 0.0025 * scale), a)
            if o and o.get("detected"):
                man_osc.append(o)
    res["manual_oscillation"] = man_osc
    # stiction pattern
    if osc_det and not (compressed or coarse):
        o = max(osc_det, key=lambda x: x["cycles"])
        res["shape"] = shape(loop, o["first_index"], o["last_index"], o["period_s"], h, sign)
        ok("valve stiction pattern", "shape tests on the oscillation; no valve position given")
    elif osc_det:
        refuse("valve stiction pattern", "compressed or coarsely quantised data distorts the oscillation's shape")
    else:
        support["valve stiction pattern"] = {"status": "not assessed", "reason": "needs a regular oscillation"}
    # saturation
    if op_limits:
        res["saturation"] = saturation(loop, op_limits, h, sigma, sign)
        ok("output saturation")
    else:
        support["output saturation"] = {"status": "not assessed",
                                        "reason": "output limits unknown (give the block or --op-limits)"}
    # interaction / shared oscillation with related tags
    if loop.related:
        res["related"] = {}
        for name, xs in loop.related.items():
            seg = [x for x, v in zip(xs, loop.valid) if x is not None and v]
            sd = noise_sd(seg) if seg else None
            span = (pct(seg, 99) - pct(seg, 1)) if seg else 0
            o = oscillation(seg, h, sd, max(3.0 * (sd or 0), 0.0025 * (span or 1))) if seg else None
            res["related"][name] = o
        ok("interaction with other loops", "oscillation period compared with the related tags given")
    else:
        support["interaction with other loops"] = {"status": "not assessed", "reason": "no related tags given (--related)"}
    res["support"] = support
    res["coarse_quantisation"] = coarse
    return res


# ---------------------------------------------------------------- possible causes

def indicators(res):
    """Possible causes, each with its evidence. Never a diagnosis: status is "possible", "not indicated" or
    "not assessed", and every possible cause is labelled inferred (a pattern in the data, not a confirmed cause)."""
    out = []
    sup = res["support"]
    osc = [o for o in res.get("oscillation", []) if o.get("detected")]
    o = max(osc, key=lambda x: x["cycles"]) if osc else None
    shp = res.get("shape")

    def add(name, status, evidence, basis, alternatives=None):
        d = {"cause": name, "status": status, "label": "inferred" if status == "possible" else None,
             "evidence": evidence, "basis": basis}
        if alternatives:
            d["also_consistent_with"] = alternatives
        out.append(d)

    # stiction or hysteresis
    if shp:
        ev = ["oscillation period %.1f s, amplitude %.3g, %d cycles" % (o["period_s"], o["amplitude"], o["cycles"]),
              "OP-PV cross-correlation at lag 0 is %.2f of its peak (odd, near 0, suggests stiction; even, near 1, "
              "suggests tuning or an external disturbance)" % shp["ccf_symmetry"],
              "PV squareness %.2f (square wave near 1, sine near 0.5)" % shp["pv_squareness"]]
        if shp.get("op_straightness") is not None:
            ev.append("OP straightness between reversals %.2f (R^2 of a line; a sawtooth OP is near 1)" % shp["op_straightness"])
        stick = shp["ccf_symmetry"] < 0.4 and (shp["pv_squareness"] > 0.6 or (shp.get("op_straightness") or 0) > 0.8)
        add("valve stiction or hysteresis", "possible" if stick else "not indicated", ev,
            "Horch (1999) cross-correlation test and shape of PV and OP; works best on flow and other fast "
            "self-regulating loops, and cannot tell stiction from a dead band in a positioner or a deadband in the logic",
            ["valve dead band or backlash", "a quantised or deadbanded PV"] if stick else None)
    elif sup.get("valve stiction pattern", {}).get("status") == "refused":
        add("valve stiction or hysteresis", "not assessed", [], sup["valve stiction pattern"]["reason"])
    # aggressive tuning
    ev = []
    if shp and shp["ccf_symmetry"] >= 0.6 and shp["pv_squareness"] <= 0.65:
        ev.append("regular oscillation (period %.1f s) with a sine-like PV and OP roughly in antiphase with PV"
                  % o["period_s"])
    big = [s for s in res.get("sp_steps", []) if (s.get("overshoot_pct") or 0) > 20 and not s.get("oscillating")
           and s.get("settling_time_s") is not None]
    for s in big:
        ev.append("set-point step at %s: overshoot %.0f%%%s" % (s["t"], s["overshoot_pct"],
                  ", decay ratio %.2f" % s["decay_ratio"] if s.get("decay_ratio") else ""))
    if res.get("idle_index", {}).get("disturbances") is not None and res["idle_index"]["disturbances"] < -0.6 and osc:
        ev.append("idle index on disturbances %.2f" % res["idle_index"]["disturbances"])
    alt = ["an external periodic disturbance (another loop or equipment cycling)"] if (shp and ev) else None
    if res.get("manual_oscillation"):
        alt = (alt or []) + ["PV also oscillated in manual (period %.1f s), which points to a disturbance from "
                             "outside this loop" % res["manual_oscillation"][0]["period_s"]]
    add("aggressive tuning (gain too high or integral time too short)", "possible" if ev else "not indicated", ev,
        "oscillation shape and set-point overshoot", alt)
    # sluggish tuning
    usable = [s for s in res.get("sp_steps", []) if "refused" not in s and not s.get("oscillating")]
    steps = [s for s in usable if s.get("settling_time_s") is not None]
    # steps PV never finished in automatic, with the output off its limits: a slow loop is one explanation
    slow = [s for s in usable if (s.get("settling_time_s") is None or s.get("rise_time_s") is None)
            and not s.get("output_at_limit_s")]
    ii_s, ii_d = res.get("idle_index", {}).get("steps"), res.get("idle_index", {}).get("disturbances")
    ev = []
    if steps and all((s.get("overshoot_pct") or 0) < 5 for s in steps) and ii_s is not None and ii_s > 0.3:
        ev.append("no overshoot on %d set-point step(s) and an idle index of %.2f (OP and PV creep in the same "
                  "direction for most of the response)" % (len(steps), ii_s))
        for s in steps:
            if s.get("rise_time_s"):
                ev.append("step at %s: rise time %.0f s, settling %.0f s" % (s["t"], s["rise_time_s"],
                                                                           s["settling_time_s"]))
    for s in slow:
        ev.append("set-point step at %s: PV %s within the %.0f s of data after it, with the output off its limits%s" % (
            s["t"], "did not reach 90% of the step" if s.get("rise_time_s") is None else "did not settle",
            s.get("window_s") or 0, (", idle index %.2f" % s["idle_index"]) if s.get("idle_index") is not None else ""))
    if ii_d is not None and ii_d > 0.4 and not osc:
        ev.append("idle index on load disturbances %.2f (slow recovery)" % ii_d)
    basis = "Hagglund (1999) idle index and set-point responses; compare with the process model when there is one"
    if ev:
        alt = ["output rate limits or a slow final element"]
        if slow:
            alt.append("a process slower than the time recorded after the step (a longer record would show whether "
                       "PV gets there)")
        add("sluggish tuning (gain too low or integral time too long)", "possible", ev, basis, alt)
    elif steps or ii_d is not None:
        add("sluggish tuning (gain too low or integral time too long)", "not indicated", ev, basis)
    else:
        why = ("no set-point step or load disturbance in automatic that could be measured" if not usable else
               "the set-point steps ran into the output limits or oscillated, so they do not show the loop's own speed")
        add("sluggish tuning (gain too low or integral time too long)", "not assessed", [], basis + ": " + why)
    # saturation and windup
    sat = res.get("saturation")
    if sat:
        ev = []
        if (sat.get("fraction_at_limits") or 0) > 0.05:
            ev.append("output at a limit %.0f%% of the time in automatic (high %.0f s, low %.0f s, longest %.0f s)" % (
                100 * sat["fraction_at_limits"], sat["time_at_high_s"], sat["time_at_low_s"], sat["longest_s"]))
        for w in sat["windup"]:
            ev.append("output stayed at the %s limit for %.0f s after the error reversed (from %s)" % (
                w["side"], w["stayed_at_limit_s"], w["t"]))
        add("output saturation or integral windup", "possible" if ev else "not indicated", ev,
            "time at the output limits and how long OP stayed there after the error changed sign",
            ["undersized final element or a set point beyond reach"] if ev else None)
    else:
        add("output saturation or integral windup", "not assessed", [], sup["output saturation"]["reason"])
    # noise
    nz = res.get("noise")
    if nz:
        ev = []
        if nz["pv_noise_pct_of_scale"] > 0.5 and res.get("scale_source") == "PV span":
            ev.append("PV noise sd %.3g (%.2f%% of scale)" % (nz["pv_noise_sd"], nz["pv_noise_pct_of_scale"]))
        ops = res.get("op_span")
        if nz.get("op_noise_sd") and nz["pv_noise_sd"] and ops:
            ratio = (nz["op_noise_sd"] / ops) / (nz["pv_noise_sd"] / res["scale"])
            if ratio > 3 and nz["op_noise_sd"] > 0.005 * ops:
                ev.append("OP noise sd %.3g (%.2f%% of the output span) is %.1f times the PV noise in %% of span: the "
                          "controller passes measurement noise to the output (high gain or derivative action on a "
                          "noisy PV)" % (nz["op_noise_sd"], 100 * nz["op_noise_sd"] / ops, ratio))
        add("measurement noise", "possible" if ev else "not indicated", ev,
            "white-noise estimate from second differences of PV and OP")
    else:
        add("measurement noise", "not assessed", [], sup["noise level"].get("reason", ""))
    # interaction
    rel = res.get("related")
    if rel is not None and o:
        ev = ["%s oscillates with period %.1f s" % (n, r["period_s"]) for n, r in rel.items()
              if r and r.get("detected") and abs(r["period_s"] - o["period_s"]) < 0.1 * o["period_s"]]
        add("interaction with another loop or a shared disturbance", "possible" if ev else "not indicated", ev,
            "same oscillation period in a related tag; the direction of cause is not known from the data")
    elif rel is not None:
        add("interaction with another loop or a shared disturbance", "not indicated", [], "no oscillation in this loop")
    else:
        add("interaction with another loop or a shared disturbance", "not assessed", [],
            sup["interaction with other loops"]["reason"])
    return out
