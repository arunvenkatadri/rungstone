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
  imc_pid  IMC PID (Rivera, Morari and Skogestad 1986)                Kc = (2 tau + theta) / (K (2 lambda + theta)),
                                                                     Ti = tau + theta/2, Td = tau theta / (2 tau + theta)
  simc     SIMC PI (Skogestad 2003)                                  Kc = tau / (K (tc + theta)), Ti = min(tau, 4 (tc + theta))
  zn_pi / zn_pid   Ziegler-Nichols reaction curve (1942)             a = K theta / tau; PI Kc = 0.9/a, Ti = 3.33 theta;
                                                                     PID Kc = 1.2/a, Ti = 2 theta, Td = 0.5 theta
  cc_pi / cc_pid   Cohen-Coon (1953), r = theta / tau                PI Kc = (0.9 + r/12)/(K r), Ti = theta (30 + 3r)/(9 + 20r);
                                                                     PID Kc = (4/3 + r/4)/(K r), Ti = theta (32 + 6r)/(13 + 8r),
                                                                     Td = 4 theta / (11 + 2r)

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


# ---------------------------------------------------------------- tuning methods

METHODS = {
    "lambda": {"name": "Lambda (IMC-PI)", "source": "Dahlin (1968); Chien and Fruehauf (1990)", "kind": "PI",
               "param": "lambda (closed-loop time constant)",
               "assumptions": ["FOPDT model; Ti = tau cancels the process lag",
                               "lambda from max(tau, theta) to 3 max(tau, theta): from about the open-loop speed "
                               "to three times slower"]},
    "imc_pid": {"name": "IMC PID", "source": "Rivera, Morari and Skogestad (1986)", "kind": "PID",
                "param": "lambda (closed-loop time constant)",
                "assumptions": ["FOPDT model with a first-order Pade approximation of the dead time; ISA form",
                                "lambda from max(0.8 theta, 0.25 tau) to max(tau, 0.8 theta): Rivera et al. give "
                                "lambda > 0.8 theta"]},
    "simc": {"name": "SIMC PI", "source": "Skogestad (2003)", "kind": "PI", "param": "tc (closed-loop time constant)",
             "assumptions": ["FOPDT model", "tc from theta to 3 theta (tc = theta is Skogestad's tight setting); "
                             "at least two sample intervals"]},
    "zn_pi": {"name": "Ziegler-Nichols reaction curve, PI", "source": "Ziegler and Nichols (1942)", "kind": "PI",
              "param": "gain factor", "zn_cc": True,
              "assumptions": ["designed for quarter-amplitude decay, which is oscillatory; the range runs from half the "
                              "method's gain up to its gain", "usual for theta/tau between about 0.1 and 1"]},
    "zn_pid": {"name": "Ziegler-Nichols reaction curve, PID", "source": "Ziegler and Nichols (1942)", "kind": "PID",
               "param": "gain factor", "zn_cc": True,
               "assumptions": ["designed for quarter-amplitude decay; range from half the method's gain up to its gain",
                               "applied to the ISA (non-interacting) form as most texts do; Ziegler and Nichols "
                               "worked with interacting controllers, whose series equivalent of these values is "
                               "Kc' = Kc/2, Ti' = Td' = theta, and which reading fits this loop is for the engineer "
                               "to decide",
                               "usual for theta/tau between about 0.1 and 1"]},
    "cc_pi": {"name": "Cohen-Coon, PI", "source": "Cohen and Coon (1953)", "kind": "PI", "param": "gain factor",
              "zn_cc": True,
              "assumptions": ["designed for quarter-amplitude decay; range from half the method's gain up to its gain",
                              "usual for theta/tau between about 0.1 and 1"]},
    "cc_pid": {"name": "Cohen-Coon, PID", "source": "Cohen and Coon (1953)", "kind": "PID", "param": "gain factor",
               "zn_cc": True,
               "assumptions": ["designed for quarter-amplitude decay; range from half the method's gain up to its gain",
                               "usual for theta/tau between about 0.1 and 1"]},
}
ORDER = ("lambda", "imc_pid", "simc", "zn_pi", "zn_pid", "cc_pi", "cc_pid")


def method_values(mid, K, tau, theta, p):
    """(Kc magnitude in data units, Ti_s, Td_s) for one method and its parameter p."""
    K = abs(K)
    if mid == "lambda":
        return tau / (K * (p + theta)), tau, 0.0
    if mid == "imc_pid":
        return (2 * tau + theta) / (K * (2 * p + theta)), tau + theta / 2.0, tau * theta / (2 * tau + theta)
    if mid == "simc":
        return tau / (K * (p + theta)), min(tau, 4.0 * (p + theta)), 0.0
    a = K * theta / tau
    r = theta / tau
    if mid == "zn_pi":
        return p * 0.9 / a, theta / 0.3, 0.0
    if mid == "zn_pid":
        return p * 1.2 / a, 2.0 * theta, 0.5 * theta
    if mid == "cc_pi":
        return p * (0.9 + r / 12.0) / (K * r), theta * (30 + 3 * r) / (9 + 20 * r), 0.0
    if mid == "cc_pid":
        return p * (4.0 / 3.0 + r / 4.0) / (K * r), theta * (32 + 6 * r) / (13 + 8 * r), 4.0 * theta / (11 + 2 * r)
    raise ValueError(mid)


def method_params(mid, tau, theta, h):
    if mid == "lambda":
        lo = max(tau, theta)
        return [lo * f for f in (1.0, 1.5, 2.0, 2.5, 3.0)]
    if mid == "imc_pid":
        lo = max(0.8 * theta, 0.25 * tau)
        hi = max(tau, 0.8 * theta)
        return [lo + (hi - lo) * i / 4.0 for i in range(5)]
    if mid == "simc":
        lo = max(theta, 2.0 * h)
        return [lo * f for f in (1.0, 1.5, 2.0, 2.5, 3.0)]
    return [0.5, 0.625, 0.75, 0.875, 1.0]


# Trust limits for a printed range (conventions of this script, stated in every report).
MAX_BAND_FACTOR = 2.0     # the method's gain may change by at most this factor across the parameter band
MAX_RANGE_FACTOR = 4.5    # high / low gain within one printed range
MAX_LOOP_GAIN = 15.0      # |K| * Kc (dimensionless loop gain) at the top of a range
MIN_TI_SAMPLES = 2.0      # Ti at least this many sample intervals


def candidates(fit, mid, h):
    """(Kc, Ti, Td) for the method from the best fit only, over the method's own parameter range."""
    K, tau, theta = fit["K"], fit["tau_s"], fit["theta_s"]
    if theta <= 0 and METHODS[mid].get("zn_cc"):
        return []
    return [method_values(mid, K, tau, theta, q) for q in method_params(mid, tau, theta, h)]


def trust(fit, mid, h):
    """Why this method's range must not be printed, or None. Checks the band (does the fit pin the method's
    gain down?), the spread of the range and its magnitude."""
    cands = candidates(fit, mid, h)
    if not cands:
        return "dead time is zero in the fit, so the method's gain is unbounded"
    ps = method_params(mid, fit["tau_s"], fit["theta_s"], h)
    mid_p = ps[len(ps) // 2]
    kcs = []
    for p in fit["_band"]:
        if p["theta"] <= 0 and METHODS[mid].get("zn_cc"):
            return "the parameter band reaches zero dead time, so the method's gain is unbounded"
        q = method_params(mid, p["tau"], p["theta"], h)[len(ps) // 2] if mid in ("simc", "imc_pid", "lambda") else mid_p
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
