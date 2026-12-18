"""
pid_model.py - first-order-plus-dead-time (FOPDT) model from a bump test in exported data, and starting
ranges to test from named published tuning methods.

A bump test here is a stretch where the output is held, stepped, and held again (manual mode when a mode tag is
given), so PV shows the process's open-loop response. The fit is least squares on the sampled data with an exact
zero-order-hold discretisation and fractional dead time:

    y[k+1] = a y[k] + K [ (1 - a^(1-f)) u[k-d] + (a^(1-f) - a) u[k-d-1] ],   a = exp(-h/tau), theta = (d + f) h

K and the offset are solved in closed form for each (tau, theta); tau and theta by a coarse grid and two local
refinements. The parameter band is every evaluated (K, tau, theta) whose residual is within 10% of the best
(a convention of this script, stated in every report). Ranges come from the best fit over each method's own
parameter; the band only decides whether a method can be trusted (trust()), and the dead time must be
identifiable from the data.

Methods (each with its source and assumptions; gains are magnitudes, the action follows the process gain sign):

  lambda   Lambda / IMC-PI (Dahlin 1968; Chien and Fruehauf 1990)   Kc = tau / (K (lambda + theta)), Ti = tau
  simc     SIMC PI (Skogestad 2003)                                  Kc = tau / (K (tc + theta)), Ti = min(tau, 4 (tc + theta))

Ziegler-Nichols, Cohen-Coon (quarter-amplitude-decay rules, oscillatory even on an exact model) and IMC PID
(borderline robustness in review) are not offered.

Standard library only.
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ops_csv as oc  # noqa: E402
import pid_metrics as pm  # noqa: E402

BAND = 1.10  # parameter sets within 10% of the best residual


# ---------------------------------------------------------------- bump tests

def bump_tests(loop, op_span, sigma_op=None, open_loop_stated=False):
    """[(i0, i1, [step indices])]: stretches where OP is held and stepped with the loop open.

    The loop is open only where the mode tag shows manual, or everywhere when the user states the test was run
    open loop (open_loop_stated). Without either nothing is a bump test: in automatic, a set-point step's
    proportional kick also looks like an output held, stepped and held, and fitting it gives a wrong model."""
    if loop.has_mode:
        runs = loop.segments(False, min_len=10)
    elif open_loop_stated:
        runs = [(a, b) for a, b in _valid_runs(loop)]
    else:
        return []
    step_thr = max(0.01 * op_span, 10.0 * (sigma_op or 0.0))
    hold_tol = max(0.0005 * op_span, 3.0 * (sigma_op or 0.0))
    out = []
    for a, b in runs:
        k = a + 1
        start = a
        steps = []

        def close(end):
            if steps and steps[0] - start >= 5 and end - steps[-1] >= 20:
                out.append((start, end, list(steps)))

        while k < b:
            d = abs(loop.op[k] - loop.op[k - 1])
            if d >= step_thr:
                if steps and k - steps[-1] < 5:
                    close(steps[-1])
                    start, steps[:] = k, []
                else:
                    steps.append(k)
            elif d > hold_tol:
                close(k)
                start, steps[:] = k, []
            k += 1
        close(b)
    return out


def _valid_runs(loop):
    out, i0 = [], None
    for i, v in enumerate(loop.valid):
        if v and i0 is None:
            i0 = i
        elif not v and i0 is not None:
            out.append((i0, i))
            i0 = None
    if i0 is not None:
        out.append((i0, len(loop.valid)))
    return out


# ---------------------------------------------------------------- fitting

def _unit_response(du, a):
    g = [0.0] * len(du)
    b = 1.0 - a
    for k in range(len(du) - 1):
        g[k + 1] = a * g[k] + b * du[k]
    return g


def _shifted(g0, a, theta, h):
    d = int(math.floor(theta / h + 1e-9))
    f = theta / h - d
    af = a ** (1.0 - f)
    c1 = (1.0 - af) / (1.0 - a)
    c2 = (af - a) / (1.0 - a)
    n = len(g0)
    return [(c1 * g0[k - d] if k - d >= 0 else 0.0) + (c2 * g0[k - d - 1] if k - d - 1 >= 0 else 0.0) for k in range(n)]


def _lsq(g, y):
    n = float(len(y))
    sg, sy = sum(g), sum(y)
    sgg = sum(x * x for x in g)
    sgy = sum(x * v for x, v in zip(g, y))
    det = n * sgg - sg * sg
    if abs(det) < 1e-18:
        return None
    K = (n * sgy - sg * sy) / det
    c = (sy - K * sg) / n
    sse = sum((v - c - K * x) ** 2 for x, v in zip(g, y))
    return K, c, sse


def _evaluate(du, y, h, tau, theta, cache):
    a = math.exp(-h / tau)
    g0 = cache.get(tau)
    if g0 is None:
        g0 = cache[tau] = _unit_response(du, a)
    g = _shifted(g0, a, theta, h)
    r = _lsq(g, y)
    if r is None:
        return None
    K, c, sse = r
    return {"K": K, "tau": tau, "theta": theta, "offset": c, "sse": sse}


def fit_fopdt(t, u, y, h):
    """Least-squares FOPDT fit. Returns the best fit, the parameter band and the evaluated points."""
    n = len(y)
    du = [x - u[0] for x in u]
    if not any(du):
        raise ValueError("the output does not move in the fitted window")
    span = (n - 1) * h
    first = next((k for k in range(1, n) if abs(du[k]) > 0), 0)
    theta_max = 0.6 * (span - first * h)
    tau_lo, tau_hi = h / 4.0, 10.0 * span
    pts = []
    # coarse grid on decimated data (at most ~400 points)
    m = max(1, n // 400)
    duc, yc, hc = du[::m], y[::m], h * m
    cache = {}
    taus = [tau_lo * (tau_hi / tau_lo) ** (i / 39.0) for i in range(40)]
    thetas = [theta_max * i / 60.0 for i in range(61)]
    best = None
    for tau in taus:
        for th in thetas:
            r = _evaluate(duc, yc, hc, tau, th, cache)
            if r and (best is None or r["sse"] < best["sse"]):
                best = r
    # two local refinements on the full data
    cache = {}
    tstep, rstep = theta_max / 60.0, (tau_hi / tau_lo) ** (1 / 39.0)
    for _ in range(2):
        cand = []
        for i in range(-6, 7):
            for j in range(-6, 7):
                tau = min(tau_hi, max(tau_lo, best["tau"] * rstep ** (j / 3.0)))
                th = min(theta_max, max(0.0, best["theta"] + tstep * i / 3.0))
                r = _evaluate(du, y, h, tau, th, cache)
                if r:
                    cand.append(r)
                    pts.append(r)
        best = min(cand, key=lambda r: r["sse"])
        tstep, rstep = tstep / 3.0, rstep ** (1 / 3.0)
    # band scan: wider local grid around the best on the full data
    th_step = max(0.5 * h, 0.08 * max(best["theta"], 2.0 * h))  # reaches about 0.8 theta either side
    for i in range(-10, 11):
        for j in range(-10, 11):
            tau = min(tau_hi, max(tau_lo, best["tau"] * 1.06 ** j))
            th = min(theta_max, max(0.0, best["theta"] + th_step * i))
            r = _evaluate(du, y, h, tau, th, cache)
            if r:
                pts.append(r)
    best = min(pts + [best], key=lambda r: r["sse"])
    band = [p for p in pts if p["sse"] <= BAND * best["sse"] + 1e-15]
    model = _simulate(du, h, best)
    sst = sum((v - pm.mean(y)) ** 2 for v in y)
    r2 = 1.0 - best["sse"] / sst if sst > 0 else 0.0
    best = dict(best)
    best.update(r2=r2, rmse=math.sqrt(best["sse"] / n), tau_bounds=[tau_lo, tau_hi], theta_max=theta_max,
                at_bound=best["tau"] >= tau_hi * 0.999 or best["tau"] <= tau_lo * 1.001 or best["theta"] >= theta_max * 0.999)
    rng = lambda key: [min(p[key] for p in band), max(p[key] for p in band)]
    return best, {"K": rng("K"), "tau": rng("tau"), "theta": rng("theta"), "points": len(band)}, band, model


def _simulate(du, h, p):
    a = math.exp(-h / p["tau"])
    g = _shifted(_unit_response(du, a), a, p["theta"], h)
    return [p["offset"] + p["K"] * x for x in g]


def sp_moved(loop, i0, i1):
    """True when the set point changed inside the window (the loop may not have been open)."""
    sps = [v for v in loop.sp[i0:i1] if v is not None]
    return bool(sps) and max(sps) - min(sps) > 1e-9 * max(1.0, max(abs(x) for x in sps))


# Checks on a fit (conventions of this script, stated in the reference)
STEADY_FRACTION = 0.05     # PV drift before a step, over one response time, at most 5% of the response
RESIDUAL_FRACTION = 0.08   # smoothed residual at most 8% of the response
STEP_GAIN_SPREAD = 0.15    # gains from separate steps agree within 15%
STEP_TAU_SPREAD = 0.30     # time constants from separate steps agree within 30%

DISTURBANCE_NOTE = ("an unmeasured disturbance during the test cannot be ruled out from the data: the checks here "
                    "catch drift before a step, structure left in the residual and steps that answer differently, "
                    "not every disturbance")
CLEARER_TEST = ("a clearer test: PV steady before each step, a larger output step against the noise, each step held "
                "until PV levels off, the loop in manual with the mode logged, no set-point or load changes during "
                "the test, steps both ways and at the output levels used in operation, and faster sampling if the dead time is only a few samples")


def _fit_window(u, y, h, m):
    t = [k * h for k in range(len(y))]
    best, band, pts, model = fit_fopdt(t[::m], u[::m], y[::m], h * m)
    if m > 1:
        model = [x for x in model for _ in range(m)][:len(y)]
    return best, band, pts, model


def _slope(ys, h):
    n = len(ys)
    if n < 3:
        return 0.0
    xm, ym = (n - 1) / 2.0, sum(ys) / float(n)
    sxx = sum((k - xm) ** 2 for k in range(n))
    return sum((k - xm) * (v - ym) for k, v in enumerate(ys)) / sxx / h


def _assess(best, band, u, y, model, rel_steps, h, m, sigma):
    """Problems (make the fit poor) and doubts (make it unreliable) for one fit over one window. Messages carry no
    model values: a poor fit's numbers are not shown anywhere."""
    problems, doubts = [], []
    integrating = bool(best["at_bound"] and best["tau"] >= best["tau_bounds"][1] * 0.999)
    du_max = max(abs(x - u[0]) for x in u)
    resp = abs(best["K"]) * du_max
    if integrating:
        problems.append("PV kept ramping and did not level off after the step: the process looks integrating (or "
                        "far slower than the test), and a self-regulating first-order model does not apply")
    elif best["at_bound"]:
        problems.append("the fit ended at a search bound: the data do not pin the time constant or dead time down")
    if best["r2"] < 0.9:
        problems.append("the model explains too little of the PV movement (R^2 below 0.90)")
    settle = best["theta"] + 3.0 * best["tau"]
    if not integrating and (len(y) - rel_steps[-1]) * h < settle:
        problems.append("PV had not settled after the last output step before the test window ended")
    if sigma and resp < 10.0 * sigma:
        problems.append("the response is small compared with the noise (under 10 noise standard deviations)")
    if h * m > best["tau"] / 4.0 and not integrating:
        problems.append("the sample interval is long compared with the response time")
    # steady state before each step: drift over one response time small against the response
    resp_time = best["theta"] + best["tau"] if not integrating else len(y) * h
    prev = 0
    for k in rel_steps:
        pre = y[prev:k]
        pre = pre[len(pre) // 2:] if len(pre) >= 20 else pre
        if len(pre) < 10:
            problems.append("too few samples before the output step at sample %d to show PV was steady" % k)
        else:
            drift = abs(_slope(pre, h)) * resp_time
            if drift > max(3.0 * (sigma or 0.0), STEADY_FRACTION * resp):
                problems.append("PV was still moving before an output step (it was not at steady state), so the "
                                "response is not the answer to that step alone")
        prev = k
    # structure left in the residual (a disturbance, or a process that is not first order)
    w = pm.odd(max(5, int(best["tau"] / h / 2)) if not integrating else 5)
    res = pm.smooth([a - b for a, b in zip(y, model)], w)
    worst = max(abs(x) for x in res) if res else 0.0
    if worst > max(4.0 * (sigma or 0.0) / math.sqrt(w), RESIDUAL_FRACTION * resp) and not integrating:
        problems.append("the fit leaves a slow, structured error (over 8% of the response): a disturbance during "
                        "the test or a process that is not first order")
    th_lo, th_hi = band["theta"]
    if not (best["theta"] >= 2.0 * h * m and th_lo >= 0.5 * best["theta"] and th_hi <= 1.5 * best["theta"] + h * m):
        doubts.append("the dead time is not identifiable from these data (it is under two samples, or the fit only "
                      "bounds it loosely)")
    return problems, doubts, integrating, resp


def model_from_bump(loop, i0, i1, steps, sigma):
    """An apparent FOPDT model of one bump test. quality: "good" (every check passed), "unreliable" (a value is
    not pinned down) or "poor"; values are reported only for "good"."""
    h = loop.h
    t = loop.t[i0:i1]
    u = loop.op[i0:i1]
    y = loop.pv[i0:i1]
    m = max(1, len(y) // 3000)  # very long windows: fit every m-th sample (the output is held, so steps stay exact)
    rel = [k - i0 for k in steps]
    best, band, pts, model = _fit_window(u, y, h, m)
    problems, doubts, integrating, resp = _assess(best, band, u, y, model, rel, h, m, sigma)
    if sp_moved(loop, i0, i1):
        problems.append("the set point changed during the test window, so the loop may not have been open (whatever "
                        "the mode tag says): this is not an open-loop response")
    # inverse response: PV first moved against the direction of its final change after the first step
    k0 = rel[0]
    final = best["K"] * (u[k0] - u[k0 - 1])
    base = pm.mean(y[max(0, k0 - 30):k0])
    ys = pm.smooth(y, 9)  # 9-sample average: noise shrinks by 3
    look = ys[k0:k0 + max(3, int((best["theta"] + best["tau"]) / h))] if not integrating else []
    if look and final:
        wrong = max((-(v - base) * (1 if final > 0 else -1) for v in look), default=0.0)
        if wrong > max(3.0 * (sigma or 0.0), 0.05 * abs(final)):
            problems.append("PV first moved the wrong way after the output step: an inverse response. The process "
                            "is not first order, so a first-order model does not describe it")
    # each step on its own: does every step answer alike?
    per_step = []
    if len(rel) > 1:
        for j, k in enumerate(rel):
            # from halfway through the previous hold (or the window start) to the next step (or the window end)
            a = 0 if j == 0 else rel[j - 1] + (k - rel[j - 1]) // 2
            b = rel[j + 1] if j + 1 < len(rel) else len(y)
            su, sy = u[a:b], y[a:b]
            mm = max(1, len(sy) // 3000)
            sb, sband, _, smodel = _fit_window(su, sy, h, mm)
            sp_, sd_, _, _ = _assess(sb, sband, su, sy, smodel, [k - a], h, mm, sigma)
            st = {"t": oc.fmt_time(loop.t[i0 + k]), "from": u[k - 1], "to": u[k],
                  "direction": "up" if u[k] > u[k - 1] else "down",
                  "quality": "poor" if sp_ else "unreliable" if sd_ else "good", "problems": sp_ + sd_}
            if st["quality"] == "good":
                st.update(K=sb["K"], tau_s=sb["tau"], theta_s=sb["theta"], r2=sb["r2"])
            per_step.append(st)
        good_steps = [s_ for s_ in per_step if s_["quality"] == "good"]
        if len(good_steps) > 1:
            ks = [s_["K"] for s_ in good_steps]
            taus = [s_["tau_s"] for s_ in good_steps]
            if (max(ks) - min(ks)) > STEP_GAIN_SPREAD * max(abs(x) for x in ks) or \
                    (max(taus) - min(taus)) > STEP_TAU_SPREAD * max(taus):
                problems.append("the steps do not answer alike (the gain or time constant differs between them): a "
                                "nonlinear valve or process, or a disturbance during the test. The per-step values "
                                "are shown instead of one model")
        if len(good_steps) < len(per_step):
            problems.append("not every step could be fitted on its own, so it cannot be shown that the steps answer "
                            "alike")
    quality = "poor" if problems else "unreliable" if doubts else "good"
    ratio = best["theta"] / best["tau"] if best["tau"] > 0 else float("inf")
    out = {"window": [oc.fmt_time(t[0]), oc.fmt_time(t[-1])], "start_index": i0, "end_index": i1,
           "steps": [{"t": oc.fmt_time(loop.t[k]), "from": loop.op[k - 1], "to": loop.op[k]} for k in steps],
           "step_indices": steps, "quality": quality, "problems": problems + doubts,
           "notes": [DISTURBANCE_NOTE], "integrating": integrating, "per_step": per_step,
           "theta_identifiable": not doubts, "_band": pts, "_model": model}
    if quality == "good":
        out.update({"K": best["K"], "tau_s": best["tau"], "theta_s": best["theta"], "offset": best["offset"],
                    "r2": best["r2"], "rmse": best["rmse"], "theta_over_tau": ratio, "dead_time_dominant": ratio > 1.0,
                    "band": {"K": band["K"], "tau_s": band["tau"], "theta_s": band["theta"], "sets": band["points"],
                             "rule": "parameter sets whose residual is within 10% of the best fit"}})
    else:
        out["withheld"] = ("no values are shown: a %s fit's numbers would describe the fitting, not the process"
                           % quality)
        out["needed"] = CLEARER_TEST
    return out


# ---------------------------------------------------------------- tuning methods

METHODS = {
    "lambda": {"name": "Lambda (IMC-PI)", "source": "Dahlin (1968); Chien and Fruehauf (1990)", "kind": "PI",
               "param": "lambda (closed-loop time constant)",
               "assumptions": ["FOPDT model; Ti = tau cancels the process lag",
                               "lambda from max(tau, theta) to 3 max(tau, theta): from about the open-loop speed "
                               "to three times slower"]},
    "simc": {"name": "SIMC PI", "source": "Skogestad (2003)", "kind": "PI", "param": "tc (closed-loop time constant)",
             "assumptions": ["FOPDT model", "tc from theta to 3 theta (tc = theta is Skogestad's tight setting); "
                             "at least two sample intervals"]},
}
ORDER = ("lambda", "simc")


def method_values(mid, K, tau, theta, p):
    """(Kc magnitude in data units, Ti_s, Td_s) for one method and its parameter p."""
    K = abs(K)
    if mid == "lambda":
        return tau / (K * (p + theta)), tau, 0.0
    if mid == "simc":
        return tau / (K * (p + theta)), min(tau, 4.0 * (p + theta)), 0.0
    raise ValueError(mid)


def method_params(mid, tau, theta, h):
    if mid == "lambda":
        lo = max(tau, theta)
        return [lo * f for f in (1.0, 1.5, 2.0, 2.5, 3.0)]
    if mid == "simc":
        lo = max(theta, 2.0 * h)
        return [lo * f for f in (1.0, 1.5, 2.0, 2.5, 3.0)]
    raise ValueError(mid)


# Trust limits for a printed range (conventions of this script, stated in every report).
MAX_BAND_FACTOR = 2.0     # the method's gain may change by at most this factor across the parameter band
MAX_RANGE_FACTOR = 4.5    # high / low gain within one printed range
MAX_LOOP_GAIN = 15.0      # |K| * Kc (dimensionless loop gain) at the top of a range
MIN_TI_SAMPLES = 2.0      # Ti at least this many sample intervals


def candidates(fit, mid, h):
    """(Kc, Ti, Td) for the method from the best fit only, over the method's own parameter range."""
    K, tau, theta = fit["K"], fit["tau_s"], fit["theta_s"]
    return [method_values(mid, K, tau, theta, q) for q in method_params(mid, tau, theta, h)]


def trust(fit, mid, h):
    """Why this method's range must not be printed, or None. Checks the band (does the fit pin the method's
    gain down?), the spread of the range and its magnitude."""
    cands = candidates(fit, mid, h)
    if not cands:
        return "no values"
    ps = method_params(mid, fit["tau_s"], fit["theta_s"], h)
    kcs = []
    for p in fit["_band"]:
        q = method_params(mid, p["tau"], p["theta"], h)[len(ps) // 2]
        kcs.append(method_values(mid, p["K"], p["tau"], p["theta"], q)[0])
    if kcs and max(kcs) > MAX_BAND_FACTOR * min(kcs):
        return ("across the fit's parameter band the method's gain changes by a factor of %.1f (more than %.1f): the "
                "data do not pin the model down well enough for this method" % (max(kcs) / min(kcs), MAX_BAND_FACTOR))
    lo, hi = min(c[0] for c in cands), max(c[0] for c in cands)
    if hi > MAX_RANGE_FACTOR * lo:
        return "the range would span a factor of %.1f in gain, too wide to start from" % (hi / lo)
    if abs(fit["K"]) * hi > MAX_LOOP_GAIN:
        return ("the method's gain is very high for this model (loop gain |K| x Kc = %.1f, above %.0f); such values "
                "hang on a dead time the data barely resolve" % (abs(fit["K"]) * hi, MAX_LOOP_GAIN))
    ti_lo = min(c[1] for c in cands if c[1])
    if ti_lo < MIN_TI_SAMPLES * h:
        return "the integral time would be under %.0f sample intervals" % MIN_TI_SAMPLES
    return None
