"""Regenerate the simulated PID loop fixtures (seeded, deterministic).

Each loop is a first-order-plus-dead-time (FOPDT) process with known gain K, time constant tau and dead time
theta, under a discrete ISA PID controller (or in manual for the bump tests). Writes, in fixtures/ops/pid/:

  well_tuned.csv       lambda-tuned PI, set-point steps and a load step, light noise
  oscillating.csv      PI with the gain at the loop's ultimate gain: sustained oscillation
  sluggish.csv         PI with a low gain and a long integral time
  stiction.csv         fast flow loop with a sticky valve (stick band and slip jump)
  saturated.csv        set point beyond reach, no anti-windup: output at its limit, then windup
  noisy.csv            PID with derivative action on a noisy measurement
  compressed.csv       the well-tuned loop after historian compression (long format, irregular timestamps)
  bump_test.csv        manual-mode output steps (open loop) on the same process as well_tuned
  bump_deadtime.csv    manual-mode output step on a dead-time-dominant process
  truth.json           the process parameters and, from a noise-free run of each loop, the reference metrics

All data is synthetic and original to this repository.
"""
import csv
import datetime as dt
import json
import math
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "pid")
T0 = dt.datetime(2026, 3, 2, 8, 0, 0)

# Process A: a pressure loop, PV 0-200 kPa, output 0-100 %.  PV = 20 + 1.5 * OP at steady state.
PA = {"K": 1.5, "tau": 60.0, "theta": 10.0, "dt": 1.0, "y0": 20.0, "pv_range": [0.0, 200.0], "op_range": [0.0, 100.0]}
LAMBDA_KC = PA["tau"] / (PA["K"] * (PA["tau"] + PA["theta"]))  # lambda = tau


class Valve(object):
    """Stick-slip valve: the stem stays put until the controller output is more than the static band S away
    from it, then slips toward the output and stops J short of it (S > J > 0, both in % of travel)."""

    def __init__(self, S, J, x0):
        self.S, self.J = S, J
        self.x = x0

    def __call__(self, u):
        gap = u - self.x
        if abs(gap) > self.S:
            self.x = u - (1.0 if gap > 0 else -1.0) * self.J
        return self.x


def simulate(p, n, sp, kc=0.0, ti=None, td=0.0, mode=None, manual_op=None, load=None, noise=0.0, seed=1,
             aw=True, valve=None, op0=None, quant=None):
    """Discrete closed loop, one controller execution per sample.  Returns rows (t, sp, pv, op, mode)."""
    rnd = random.Random(seed)
    K, tau, theta, h = p["K"], p["tau"], p["theta"], p["dt"]
    a = math.exp(-h / tau)
    d = int(round(theta / h))
    lo, hi = p["op_range"]
    sp0 = sp(0)
    u0 = (sp0 - p["y0"]) / K if op0 is None else op0
    hist = [u0] * (d + 1)
    x = K * u0  # process state, steady at u0
    integ = u0
    pv_prev = None
    rows = []
    for k in range(n):
        t = k * h
        y = p["y0"] + x
        pv = y + (rnd.gauss(0.0, noise) if noise else 0.0)
        if quant:
            pv = round(pv / quant) * quant
        s = sp(t)
        m = mode(t) if mode else "AUTO"
        if m == "AUTO":
            e = s - pv
            dterm = 0.0
            if td and pv_prev is not None:
                dterm = -kc * td * (pv - pv_prev) / h
            u_unsat = kc * e + integ + dterm
            u = min(hi, max(lo, u_unsat))
            if ti:
                step = kc * h / ti * e
                if not aw or lo < u_unsat < hi or (u_unsat >= hi and step < 0) or (u_unsat <= lo and step > 0):
                    integ += step
        else:
            u = manual_op(t)
            integ = u - kc * (s - pv)  # bumpless transfer
        pv_prev = pv
        rows.append((t, s, pv, u, m))
        uv = valve(u) if valve else u
        hist.append(uv)
        ud = hist[-(d + 1)]
        ld = load(t) if load else 0.0
        x = a * x + (1.0 - a) * (K * ud + ld)
        hist = hist[-(d + 2):]
    return rows


def step_fn(*points):
    """step_fn((0, 80), (300, 100)) -> value of the last point at or before t."""
    def f(t):
        v = points[0][1]
        for tt, vv in points:
            if t >= tt:
                v = vv
        return v
    return f


def ts(t):
    d = T0 + dt.timedelta(seconds=t)
    return d.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] if abs(t - round(t)) > 1e-9 else d.strftime("%Y-%m-%dT%H:%M:%S")


def write_wide(name, prefix, rows, digits=3, mode=True):
    path = os.path.join(OUT, name)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        cols = ["Timestamp", prefix + "_SP", prefix + "_PV", prefix + "_OP"] + ([prefix + "_MODE"] if mode else [])
        w.writerow(cols)
        for t, s, pv, u, m in rows:
            r = [ts(t), _f(s, digits), _f(pv, digits), _f(u, digits)]
            w.writerow(r + ([m] if mode else []))
    return path


def _f(v, digits):
    s = ("%." + str(digits) + "f") % v
    return "0" if s.strip("-0.") == "" else s


# ---------------------------------------------------------------- reference metrics (noise-free runs)

def step_metrics(rows, t_step, t_end, band=0.05):
    pre = [r for r in rows if r[0] < t_step][-1]
    seg = [r for r in rows if t_step <= r[0] < t_end]
    s0, s1 = pre[1], seg[0][1]
    size = s1 - s0
    y0 = pre[2]
    r = [((row[2] - y0) / size, row[0] - t_step) for row in seg]
    t10 = next(t for v, t in r if v >= 0.1)
    t90 = next((t for v, t in r if v >= 0.9), None)
    peak = max(v for v, _ in r)
    settle = 0.0
    for v, t in r:
        if abs(v - 1.0) > band:
            settle = t
    return {"t_step_s": t_step, "size": size, "rise_time_s": (t90 - t10) if t90 is not None else None,
            "overshoot_pct": max(0.0, (peak - 1.0) * 100.0), "settling_time_s": settle}


def oscillation_truth(rows, t_from):
    seg = [r for r in rows if r[0] >= t_from]
    e = [r[1] - r[2] for r in seg]
    m = sum(e) / len(e)
    ups = []
    for i in range(1, len(e)):
        if e[i - 1] - m < 0 <= e[i] - m:
            f = (m - e[i - 1]) / (e[i] - e[i - 1])
            ups.append(seg[i - 1][0] + f * (seg[i][0] - seg[i - 1][0]))
    periods = [b - a for a, b in zip(ups, ups[1:])]
    amp = (max(e) - min(e)) / 2.0
    return {"period_s": sum(periods) / len(periods), "amplitude": amp, "cycles": len(periods)}


def growth(p, kc, ti, n=1500):
    p = dict(p, op_range=[-1e9, 1e9])  # no output limits: the linear loop's own growth
    rows = simulate(p, n, step_fn((0, 80.0), (100, 84.0)), kc, ti)
    e = [abs(r[1] - r[2]) for r in rows]
    third = n // 3
    return max(e[third:2 * third]) and max(e[2 * third:]) / max(e[third:2 * third])


def ultimate_gain(p, ti):
    lo, hi = 1.0, 8.0  # bracket: stable at 1, growing at 8 (short runs, so nothing overflows)
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if growth(p, mid, ti) > 1.0:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def main():
    os.makedirs(OUT, exist_ok=True)
    truth = {"process_A": {k: PA[k] for k in ("K", "tau", "theta", "pv_range", "op_range")},
             "time_origin": ts(0), "loops": {}}

    # 1. well tuned: lambda = tau PI
    sp = step_fn((0, 80.0), (300, 100.0), (1500, 90.0))
    load = step_fn((0, 0.0), (2400, -8.0))
    kw = dict(kc=LAMBDA_KC, ti=PA["tau"], load=load)
    rows = simulate(PA, 3600, sp, noise=0.15, seed=11, **kw)
    write_wide("well_tuned.csv", "TIC_101", rows)
    clean = simulate(PA, 3600, sp, **kw)
    truth["loops"]["well_tuned"] = {"file": "well_tuned.csv", "tags": "TIC_101", "kc": LAMBDA_KC, "ti_s": PA["tau"],
                                    "td_s": 0.0, "noise_sd": 0.15,
                                    "steps": [step_metrics(clean, 300, 1500), step_metrics(clean, 1500, 2400)],
                                    "load_step_s": 2400, "oscillating": False}

    # 2. oscillating: gain at the ultimate gain of the PI loop
    ku = ultimate_gain(PA, PA["tau"])
    sp = step_fn((0, 80.0), (200, 84.0))
    rows = simulate(PA, 3600, sp, ku, PA["tau"], noise=0.15, seed=12)
    write_wide("oscillating.csv", "PIC_102", rows)
    clean = simulate(PA, 3600, sp, ku, PA["tau"])
    osc = oscillation_truth(clean, 1200)
    truth["loops"]["oscillating"] = dict(file="oscillating.csv", tags="PIC_102", kc=ku, ti_s=PA["tau"], td_s=0.0,
                                         oscillating=True, cause="tuning", **osc)

    # 3. sluggish
    p2 = dict(PA, dt=2.0)  # 2 s samples: a slow loop over 3 hours
    sp = step_fn((0, 80.0), (300, 100.0), (2400, 90.0))
    load = step_fn((0, 0.0), (4800, -8.0))
    kw = dict(kc=0.25, ti=150.0, load=load)
    rows = simulate(p2, 3600, sp, noise=0.15, seed=13, **kw)
    write_wide("sluggish.csv", "TIC_103", rows)
    clean = simulate(p2, 3600, sp, **kw)
    truth["loops"]["sluggish"] = {"file": "sluggish.csv", "tags": "TIC_103", "kc": 0.25, "ti_s": 150.0, "td_s": 0.0,
                                  "steps": [step_metrics(clean, 300, 2400), step_metrics(clean, 2400, 4800)],
                                  "oscillating": False}

    # 4. stiction: fast flow loop, sticky valve
    pf = {"K": 0.8, "tau": 4.0, "theta": 1.0, "dt": 0.5, "y0": 0.0, "pv_range": [0.0, 100.0], "op_range": [0.0, 100.0]}
    sp = step_fn((0, 40.0), (10, 42.0))
    kw = dict(kc=0.4, ti=1.6)
    rows = simulate(pf, 3600, sp, noise=0.05, seed=14, valve=Valve(3.0, 1.5, 50.0), **kw)
    write_wide("stiction.csv", "FIC_104", rows)
    clean = simulate(pf, 3600, sp, valve=Valve(3.0, 1.5, 50.0), **kw)
    osc = oscillation_truth(clean, 300)
    truth["process_F"] = {k: pf[k] for k in ("K", "tau", "theta", "pv_range", "op_range")}
    truth["loops"]["stiction"] = dict(file="stiction.csv", tags="FIC_104", kc=0.4, ti_s=1.6, td_s=0.0,
                                      oscillating=True, cause="stiction", valve_S=3.0, valve_J=1.5, **osc)

    # 5. saturated with windup
    sp = step_fn((0, 80.0), (300, 175.0), (1500, 160.0))
    kw = dict(kc=LAMBDA_KC, ti=PA["tau"], aw=False)
    rows = simulate(PA, 3000, sp, noise=0.15, seed=15, **kw)
    write_wide("saturated.csv", "PIC_105", rows)
    clean = simulate(PA, 3000, sp, **kw)
    at_hi = sum(1 for r in clean if r[3] >= 99.5) * PA["dt"]
    cross = next(r[0] for r in clean if r[0] >= 1500 and r[2] > r[1])
    leave = next(r[0] for r in clean if r[0] > 1500 and r[3] < 99.5)
    truth["loops"]["saturated"] = {"file": "saturated.csv", "tags": "PIC_105", "kc": LAMBDA_KC, "ti_s": PA["tau"],
                                   "td_s": 0.0, "time_at_high_s": at_hi, "op_limits": [0.0, 100.0],
                                   "pv_above_sp_from_s": cross, "op_left_high_s": leave, "windup": True}

    # 6. noisy measurement, derivative action
    sp = step_fn((0, 80.0), (300, 100.0), (1800, 90.0))
    kw = dict(kc=LAMBDA_KC, ti=PA["tau"], td=8.0)
    rows = simulate(PA, 3600, sp, noise=1.5, seed=16, **kw)
    write_wide("noisy.csv", "TIC_106", rows)
    truth["loops"]["noisy"] = {"file": "noisy.csv", "tags": "TIC_106", "kc": LAMBDA_KC, "ti_s": PA["tau"],
                               "td_s": 8.0, "noise_sd": 1.5}

    # 7. compressed: the well-tuned loop through exception and swinging-door compression, long format
    sp = step_fn((0, 80.0), (300, 100.0), (1500, 90.0))
    load = step_fn((0, 0.0), (2400, -8.0))
    rows = simulate(PA, 3600, sp, LAMBDA_KC, PA["tau"], load=load, noise=0.15, seed=11)
    write_compressed("compressed.csv", "TIC_107", rows, {"SP": 0.0, "PV": 0.4, "OP": 0.3})
    truth["loops"]["compressed"] = {"file": "compressed.csv", "tags": "TIC_107", "compressed": True,
                                    "compression_deviation": {"PV": 0.4, "OP": 0.3}}

    # 8. bump test on process A, manual mode
    man = step_fn((0, 40.0), (120, 50.0), (720, 45.0))
    rows = simulate(PA, 1320, step_fn((0, 80.0)), LAMBDA_KC, PA["tau"], mode=lambda t: "MAN", manual_op=man,
                    noise=0.15, seed=18, op0=40.0)
    write_wide("bump_test.csv", "TIC_101", rows)
    truth["loops"]["bump_test"] = {"file": "bump_test.csv", "tags": "TIC_101", "K": PA["K"], "tau": PA["tau"],
                                   "theta": PA["theta"], "op_steps": [[120, 40.0, 50.0], [720, 50.0, 45.0]]}

    # 9. dead-time-dominant bump test
    pd = {"K": 1.0, "tau": 20.0, "theta": 60.0, "dt": 2.0, "y0": 10.0, "pv_range": [0.0, 100.0], "op_range": [0.0, 100.0]}
    man = step_fn((0, 30.0), (100, 40.0))
    rows = simulate(pd, 500, step_fn((0, 40.0)), 0.3, 60.0, mode=lambda t: "MAN", manual_op=man, noise=0.1, seed=19,
                    op0=30.0)
    write_wide("bump_deadtime.csv", "TIC_109", rows)
    truth["loops"]["bump_deadtime"] = {"file": "bump_deadtime.csv", "tags": "TIC_109", "K": 1.0, "tau": 20.0,
                                       "theta": 60.0, "dead_time_dominant": True}

    with open(os.path.join(OUT, "truth.json"), "w") as f:
        json.dump(truth, f, indent=2, sort_keys=True)
        f.write("\n")


def swinging_door(points, dev):
    """Swinging-door compression of [(t, v)] with deviation dev: the archived points."""
    if dev <= 0:
        out = [points[0]]
        for p in points[1:]:
            if p[1] != out[-1][1]:
                out.append(p)
        return out
    out = [points[0]]
    a = points[0]
    hi, lo = math.inf, -math.inf
    prev = a
    for p in points[1:]:
        dtp = p[0] - a[0]
        hi = min(hi, (p[1] + dev - a[1]) / dtp)
        lo = max(lo, (p[1] - dev - a[1]) / dtp)
        if lo > hi:
            out.append(prev)
            a = prev
            dtp = p[0] - a[0]
            hi = (p[1] + dev - a[1]) / dtp
            lo = (p[1] - dev - a[1]) / dtp
        prev = p
    out.append(points[-1])
    return out


def write_compressed(name, prefix, rows, devs):
    recs = []
    for i, tag in ((1, "SP"), (2, "PV"), (3, "OP")):
        pts = swinging_door([(r[0], r[i]) for r in rows], devs[tag])
        recs += [(t, prefix + "_" + tag, v) for t, v in pts]
    recs.sort(key=lambda r: (r[0], r[1]))
    with open(os.path.join(OUT, name), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Timestamp", "Tag", "Value"])
        for t, tag, v in recs:
            w.writerow([ts(t), tag, _f(v, 3)])


if __name__ == "__main__":
    main()
