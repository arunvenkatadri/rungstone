"""
pid_model.py - an apparent first-order-plus-dead-time (FOPDT) model of a bump test in exported data, as an
observation of how PV answered the output in that test.

A bump test here is a stretch where the output is held, stepped, and held again with the loop open (manual mode
shown by the mode tag, or stated by the user), so PV shows the process's open-loop response. The fit is least
squares on the sampled data with an exact zero-order-hold discretisation and fractional dead time:

    y[k+1] = a y[k] + K [ (1 - a^(1-f)) u[k-d] + (a^(1-f) - a) u[k-d-1] ],   a = exp(-h/tau), theta = (d + f) h

K and the offset are solved in closed form for each (tau, theta); tau and theta by a coarse grid and two local
refinements. The parameter band is every evaluated (K, tau, theta) whose residual is within 10% of the best
(a convention of this script, stated in every report). Nothing here produces tuning values.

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


def model_from_bump(loop, i0, i1, steps, sigma):
    h = loop.h
    t = loop.t[i0:i1]
    u = loop.op[i0:i1]
    y = loop.pv[i0:i1]
    m = max(1, len(y) // 3000)  # very long windows: fit every m-th sample (the output is held, so steps stay exact)
    best, band, pts, model = fit_fopdt(t[::m], u[::m], y[::m], h * m)
    if m > 1:
        model = [x for x in model for _ in range(m)][:len(y)]
    du_max = max(abs(x - u[0]) for x in u)
    resp = abs(best["K"]) * du_max
    after_last = (i1 - steps[-1]) * h
    need = best["theta"] + 3.0 * best["tau"]
    problems = []
    if best["at_bound"]:
        problems.append("the fit ended at a search bound (time constant or dead time): the data do not pin the model down")
        if best["tau"] >= best["tau_bounds"][1] * 0.999:
            problems.append("the response looks integrating or had not levelled off; a self-regulating FOPDT model does not apply")
    if best["r2"] < 0.9:
        problems.append("fit quality is poor (R^2 %.3f < 0.90)" % best["r2"])
    if after_last < need:
        problems.append("PV had not settled after the last output step (needs about theta + 3 tau = %.0f s, had %.0f s): "
                        "the gain is uncertain" % (need, after_last))
    if sigma and resp < 10.0 * sigma:
        problems.append("the response (%.3g) is small compared with the noise (sd %.3g)" % (resp, sigma))
    if h > best["tau"] / 4.0:
        problems.append("sample interval %.3g s is long compared with the time constant %.3g s" % (h, best["tau"]))
    if sp_moved(loop, i0, i1):
        problems.append("the set point changed during the test window, so the loop may not have been open (whatever "
                        "the mode tag says): this is not an open-loop response")
    notes = []
    # dead time: identifiable only when it is at least two sample intervals and the parameter band holds it
    # within a factor of about 1.5 either way; otherwise it is only bounded
    th_lo, th_hi = band["theta"]
    identifiable = best["theta"] >= 2.0 * h * m and th_lo >= 0.5 * best["theta"] and th_hi <= 1.5 * best["theta"] + h * m
    if not identifiable:
        notes.append("dead time is not identifiable from these data: the fit only bounds it to %.3g to %.3g s "
                     "(best %.3g s, sample interval %.3g s)" % (th_lo, th_hi, best["theta"], h * m))
    # inverse response: PV first moved against the direction of its final change after the first step
    k0 = steps[0] - i0
    final = best["K"] * (u[k0] - u[k0 - 1])
    base = pm.mean(y[max(0, k0 - 30):k0])
    ys = pm.smooth(y, 9)  # 9-sample average: noise shrinks by 3
    look = ys[k0:k0 + max(3, int((best["theta"] + best["tau"]) / h))]
    if look and final:
        wrong = max((-(v - base) * (1 if final > 0 else -1) for v in look), default=0.0)
        if wrong > max(3.0 * (sigma or 0.0), 0.05 * abs(final)):
            problems.append("PV first moved the wrong way (by %.3g) after the output step: an inverse response. "
                            "The process is not first order; the FOPDT fit takes the wrong-way move into the dead "
                            "time (as Skogestad's half rule does), so its values only describe this test" % wrong)
    ratio = best["theta"] / best["tau"] if best["tau"] > 0 else float("inf")
    return {"window": [oc.fmt_time(t[0]), oc.fmt_time(t[-1])], "start_index": i0, "end_index": i1,
            "steps": [{"t": oc.fmt_time(loop.t[k]), "from": loop.op[k - 1], "to": loop.op[k]} for k in steps],
            "step_indices": steps,
            "K": best["K"], "tau_s": best["tau"], "theta_s": best["theta"], "offset": best["offset"],
            "r2": best["r2"], "rmse": best["rmse"], "theta_over_tau": ratio,
            "band": {"K": band["K"], "tau_s": band["tau"], "theta_s": band["theta"], "sets": band["points"],
                     "rule": "parameter sets whose residual is within 10% of the best fit"},
            "quality": "poor" if problems else "good", "problems": problems, "notes": notes,
            "dead_time_dominant": ratio > 1.0, "theta_identifiable": identifiable,
            "_band": pts, "_model": model}
