"""
pid_loop.py - PID loop analysis from exported historian data (read-only).

Reads SP, PV and OP (and optionally the auto/manual mode) for one loop from historian or trend CSV exports,
optionally the PID block from the PLC export, and writes a Markdown report, a JSON report and an SVG trend:

  data quality      sample interval, gaps, missing values, resolution, historian compression; what the data can
                    and cannot support (a metric it cannot support is refused, with the reason)
  loop behaviour    set-point steps, load disturbances, oscillation, saturation and windup, time in manual, IAE
  possible causes   stiction or hysteresis pattern, aggressive or sluggish tuning, noise, saturation or windup,
                    interaction - stated as possibilities with their evidence, never as a diagnosis
  process model     only when the data hold a usable bump test (output stepped and held with the loop open): an
                    apparent first-order-plus-dead-time model of that test, as an observation, with its fit quality
                    and the conditions it was fitted under
  PID block         form, units, action, limits and saved settings as read from the PLC export

This review describes the loop. It gives no tuning values: no gains, no integral or derivative times to try.

Never connects to anything and never writes to a controller. Standard library only.

Usage:
  python3 pid_loop.py FILE [FILE ...] --sp TAG --pv TAG --op TAG [--mode TAG] [--auto-values auto,cas]
          [--loop NAME] [--block EXPORT [--block-name NAME]] [--pv-range LO,HI] [--op-range LO,HI]
          [--op-limits LO,HI] [--open-loop] [--manual-values man,hand] [--start T --end T]
          [--related TAG,TAG] [--safety-related] --out DIR
"""

import argparse
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ops_csv as oc  # noqa: E402
import pid_block as pb  # noqa: E402
import pid_chart as pc  # noqa: E402
import pid_forms as pf  # noqa: E402
import pid_metrics as pm  # noqa: E402
import pid_model as md  # noqa: E402

MAX_FILE_BYTES = 512 * 1048576  # per input file

RESPONSIBILITY = [
    "These are findings from exported data that describe the loop. This review gives no tuning values.",
    "The engineer decides whether to change anything, tests any change under the site's procedures (change "
    "approval, operator awareness, a way back to the current values) and owns the result.",
    "This analysis was made from exported historian data only and was not checked on the process. Rungstone "
    "never connects to or writes to a controller.",
]
ALWAYS_NOT_ASSESSED = [
    "Valve, positioner, actuator and transmitter condition (no field checks, no valve position signal)",
    "Behaviour outside the exported time range and at other operating points (a nonlinear process responds "
    "differently elsewhere)",
    "Tuning: no gains, integral or derivative times are suggested; choosing and testing settings is the "
    "engineer's work",
    "Cascade, feedforward, ratio, split-range and override structures around this loop",
    "Safety functions, trips and interlocks (excluded from Rungstone analysis)",
]


def parse_pair(s, what):
    if s is None:
        return None
    m = re.match(r"^\s*([-+]?[\d.eE+-]+)\s*[,:]\s*([-+]?[\d.eE+-]+)\s*$", s)
    if not m:
        raise SystemExit("cannot read %s %r (use LO,HI)" % (what, s))
    lo, hi = float(m.group(1)), float(m.group(2))
    if hi <= lo:
        raise SystemExit("%s: high must be above low" % what)
    return [lo, hi]


def slug(s):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s or "loop").strip("_") or "loop"


def fmt(v, nd=4):
    if v is None:
        return "-"
    if isinstance(v, float):
        if math.isinf(v):
            return "inf"
        return ("%." + str(nd) + "g") % v
    return str(v)


# ---------------------------------------------------------------- report

def build(a):
    roles = {"sp": a.sp, "pv": a.pv, "op": a.op, "mode": a.mode}
    for t in (a.related or "").split(","):
        if t.strip():
            roles["rel:" + t.strip()] = t.strip()
    loop_name = a.loop or re.sub(r"(?i)[._]?(pv|sp|op|cv|out|mv)$", "", a.pv) or a.pv
    report = {"loop": loop_name, "responsibility": RESPONSIBILITY, "files": [os.path.basename(f) for f in a.files],
              "tags": {k: v for k, v in roles.items() if v}}
    # block (read before any analysis: a safety-related block stops everything)
    block, raw_block = None, None
    if a.block:
        blocks = pb.read_blocks(a.block)
        raw_block = pb.pick(blocks, a.block_name) if (a.block_name or len(blocks) == 1) else _match_block(blocks, loop_name)
    safety = []
    if a.safety_related:
        safety.append("marked safety-related by the user")
    safety += ["name %r reads as a safety function" % n for n in pf.safety_named(loop_name, a.sp, a.pv, a.op)]
    if raw_block and raw_block.get("safety_related"):
        safety += raw_block.get("safety_reasons") or ["block is safety-related"]
    if safety:
        report.update(excluded=True, excluded_reasons=sorted(set(safety)),
                      not_assessed=["Everything: safety-related loops are excluded from Rungstone analysis. Refer "
                                    "to the safety system's owner and its functional-safety procedures."])
        return report, None, None
    if raw_block:
        try:
            block = pf.interpret(raw_block)
        except ValueError as e:
            block = {"type": raw_block.get("type"), "name": raw_block.get("name"), "problems": [str(e)], "form": None}
        block["non_literal"] = raw_block.get("non_literal") or []
        block["values_note"] = ("values saved in the project export; the running controller may hold others "
                                "(online edits, faceplates, autotune results)")
        report["block"] = block
    # data
    for f in a.files:
        if os.path.getsize(f) > MAX_FILE_BYTES:
            raise SystemExit("%s is %.0f MiB, above the %d MiB this script reads; export a shorter time range or only "
                             "this loop's tags" % (f, os.path.getsize(f) / 1048576.0, MAX_FILE_BYTES // 1048576))
    tp = oc.TimeParser()
    start, end = oc.parse_time_arg(a.start, tp), oc.parse_time_arg(a.end, tp)
    raw, counts, tp, files = pm.load(a.files, roles, start, end)
    for r, need in (("sp", 1), ("pv", 10), ("op", 10)):
        if len(raw.get(r) or []) < need:
            raise SystemExit("tag %r has %d usable samples in the files given; check the tag name (historian.py "
                             "summary lists them)" % (roles[r], len(raw.get(r) or [])))
    quality = {r: pm.tag_quality(raw[r], r != "mode") for r in raw}
    for r in quality:
        quality[r]["missing_or_bad"] = counts[r]["missing"]
        quality[r]["tag"] = roles[r]
        if r == "pv":
            quality[r]["compression_signs"] = pm.compression_signs(quality[r])
        elif r != "mode":  # SP and OP hold still by design (constant set point, manual output): timing only
            quality[r]["compression_signs"] = pm.compression_signs({"irregular_fraction": quality[r].get("irregular_fraction", 0)})
    time_problems, ambiguous = pm.time_order_problems(counts)
    loop = pm.Loop(raw, quality, tuple(x.strip().lower() for x in a.auto_values.split(",")), ambiguous=ambiguous,
                   manual_values=tuple(x.strip().lower() for x in a.manual_values.split(",")))
    usable = sum(1 for p, v in zip(loop.pv, loop.valid) if v and p is not None)
    if usable < 10:
        why = ("timestamps step back or repeat (%s), and " % "; ".join(time_problems)) if time_problems else ""
        raise SystemExit("%sthe data leave %d usable PV samples in order, too few to review. Export the trend in UTC or "
                         "with the UTC offset on each timestamp, or choose a time range that does not cross the "
                         "clock change" % (why, usable))
    # spans and limits: they set thresholds and percentages in the description of the loop
    pv_stated = parse_pair(a.pv_range, "--pv-range")
    op_stated = parse_pair(a.op_range, "--op-range")
    pv_range = pv_stated or (block or {}).get("pv_range")
    op_range = op_stated or (block or {}).get("op_range")
    assumptions = []
    ops = [v for v in loop.op if v is not None]
    op_limits = parse_pair(a.op_limits, "--op-limits")
    blk_lim = (block or {}).get("op_limits")
    if not op_limits and blk_lim:
        if (block or {}).get("limits_percent"):
            if op_stated:
                sp_ = op_stated[1] - op_stated[0]
                op_limits = [op_stated[0] + blk_lim[0] / 100.0 * sp_, op_stated[0] + blk_lim[1] / 100.0 * sp_]
                assumptions.append("output limits from the block (%s to %s %%), in export units through --op-range" % (
                    fmt(blk_lim[0]), fmt(blk_lim[1])))
            elif ops and min(ops) >= -0.5 and max(ops) <= 100.5:
                op_limits = list(blk_lim)
                assumptions.append("output limits from the block (in percent); the exported OP is read as percent "
                                   "for the saturation figures only")
        else:
            op_limits = list(blk_lim)
    if not op_limits and ops and min(ops) >= -0.5 and max(ops) <= 100.5:
        op_limits = [0.0, 100.0]
        assumptions.append("output limits assumed 0-100 % for the saturation figures only (OP stayed within 0-100; "
                           "give --op-limits otherwise)")
    if op_limits and ops and (min(ops) < op_limits[0] - 0.05 * (op_limits[1] - op_limits[0]) or
                              max(ops) > op_limits[1] + 0.05 * (op_limits[1] - op_limits[0])):
        assumptions.append("the exported OP (%s to %s) runs well outside the output limits %s to %s: different units, "
                           "so the limits are not used" % (fmt(min(ops)), fmt(max(ops)), fmt(op_limits[0]), fmt(op_limits[1])))
        op_limits = None
    if time_problems:
        assumptions.append("timestamps repeat or step back (%s): the samples in those stretches are left out" %
                           "; ".join(time_problems))
    if loop.decimated > 1:
        assumptions.append("long record: every %d-th sample analysed" % loop.decimated)
    pv_span = (pv_range[1] - pv_range[0]) if pv_range else None
    op_span = (op_range[1] - op_range[0]) if op_range else None
    sign, sign_src = 1, "assumed positive process gain (reverse-acting controller), the usual case"
    action = (block or {}).get("action")
    if action:
        sign = 1 if action == "reverse" else -1
        sign_src = "from the %s action read from the block" % action
    # bump tests and models (they can set the sign)
    models = []
    sig_pv = quality["pv"].get("noise_sd")
    det_span = op_span or ((max(ops) - min(ops)) if ops and max(ops) > 100.5 else 100.0)
    if loop.compressed:
        model_status = {"status": "refused", "reason": "the PV looks compressed by the historian; dead time and "
                        "response shape are distorted. Ask for an uncompressed export (raw archive values, or a "
                        "trend logged in the controller or HMI at a fixed interval)."}
    elif time_problems:
        model_status = {"status": "refused", "reason": "timestamps repeat or step back (%s), so the order and spacing "
                        "of samples are not certain; export in UTC or with the offset" % "; ".join(time_problems)}
    elif not loop.has_mode and not a.open_loop:
        model_status = {"status": "not assessed", "reason": "no mode tag, so the data cannot show that the loop was "
                        "open: in automatic a set-point step makes the output jump and hold too, and fitting that "
                        "gives a wrong model. Give the mode tag (--mode), or state with --open-loop that the bump "
                        "test was run with the loop in manual"}
    else:
        tests = md.bump_tests(loop, det_span, quality["op"].get("noise_sd"), a.open_loop)
        if not tests:
            model_status = {"status": "not assessed", "reason": "no bump test in the data: no stretch where the output "
                            "was held, stepped and held again%s" % (" in manual mode" if loop.has_mode else "")}
        else:
            for i0, i1, steps in tests[:5]:
                models.append(md.model_from_bump(loop, i0, i1, steps, sig_pv))
            model_status = {"status": "assessed"}
    good = [m for m in models if m["quality"] == "good"]
    if good:
        best = max(good, key=lambda m: m["r2"])
        sign, sign_src = (1 if best["K"] > 0 else -1), "from the fitted process gain"
    res = pm.analyse(loop, quality, pv_span, op_limits, sign, op_span)
    res["support"]["process model (FOPDT)"] = model_status
    if time_problems:
        res["support"]["time order"] = {"status": "refused", "reason": "timestamps repeat or step back; the "
                                        "stretches concerned are left out of every metric"}
    causes = pm.indicators(res)
    chosen = max(good, key=lambda m: m["r2"]) if good else None
    # assemble
    behaviour = {k: res.get(k) for k in ("time_in_manual_s", "time_total_s", "fraction_manual", "mode_values",
                                          "unknown_mode_values", "time_mode_unknown_s", "iae",
                                          "iae_per_hour", "mean_abs_error_pct_of_scale", "noise", "sp_steps",
                                          "disturbances", "oscillation", "manual_oscillation", "shape", "saturation",
                                          "related", "idle_index", "scale", "scale_source")}
    report.update(
        scope={"start": oc.fmt_time(loop.t[0]), "end": oc.fmt_time(loop.t[-1]), "duration_s": loop.t[-1] - loop.t[0],
               "grid_interval_s": loop.h, "resampled": loop.resampled, "time_note": oc.zone_note(tp),
               "files": files, "pv_range": pv_range, "op_range": op_range, "op_limits": op_limits,
               "process_gain_sign": sign_src, "assumptions": assumptions,
               "open_loop_basis": ("the mode tag `%s` reading manual" % a.mode) if loop.has_mode else
               ("the user's statement (--open-loop)" if a.open_loop else "nothing (no mode tag)")},
        data_quality={"tags": quality, "compressed": loop.compressed, "coarse_quantisation": res["coarse_quantisation"]},
        support=res["support"], behaviour=behaviour, possible_causes=causes,
        models=[{k: v for k, v in m.items() if not k.startswith("_")} for m in models],
        tuning_values="none: this review describes the loop and gives no tuning values")
    na = list(ALWAYS_NOT_ASSESSED)
    if block:
        na.append("The values in the running controller (only the values saved in the export were read)")
    else:
        na.append("The PID block's own settings, form and units (no PLC export or block description given)")
    for k, v in res["support"].items():
        if v["status"] != "assessed":
            na.append("%s: %s (%s)" % (k, v["status"], v.get("reason", "")))
    report["not_assessed"] = na
    return report, loop, (models, chosen, res, op_limits)


def _match_block(blocks, loop_name):
    hit = [b for b in blocks if (b.get("name") or "").lower() == loop_name.lower()]
    if len(hit) == 1:
        return hit[0]
    raise SystemExit("%d PID blocks in the export (%s); name the one for this loop with --block-name" % (
        len(blocks), ", ".join(b.get("name") or "?" for b in blocks)))


def features(report, loop, extra):
    models, chosen, res, op_limits = extra
    f = []
    t = loop.t
    for s in res["sp_steps"]:
        f.append({"kind": "S", "t": t[s["index"]], "label": "set point %s -> %s%s" % (
            fmt(s["from"]), fmt(s["to"]), "" if "refused" in s else ", oscillating from here" if s.get("oscillating")
            else ", overshoot %.0f%%, settling %s" % (
                s.get("overshoot_pct") or 0, ("%.0f s" % s["settling_time_s"]) if s.get("settling_time_s") is not None
                else "not reached"))})
    for d in res["disturbances"]:
        f.append({"kind": "D", "t": t[d["index"]], "label": "load disturbance, peak deviation %s, recovery %s" % (
            fmt(d["peak_deviation"], 3), ("%.0f s" % d["recovery_time_s"]) if d["recovery_time_s"] is not None else "not reached")})
    for o in res["oscillation"]:
        if o.get("detected"):
            f.append({"kind": "osc", "t0": t[o["first_index"]], "t1": t[min(o["last_index"], len(t) - 1)],
                      "label": "oscillation, period %.1f s, amplitude %s" % (o["period_s"], fmt(o["amplitude"], 3))})
    sat = res.get("saturation")
    if sat:
        for e in sat["episode_list"]:
            f.append({"kind": "sat", "t0": t[e["index"]], "t1": t[min(e["end_index"], len(t) - 1)]})
        for w in sat["windup"]:
            f.append({"kind": "W", "t": t[w["index"]], "label": "output held at the %s limit %.0f s after the error "
                      "reversed" % (w["side"], w["stayed_at_limit_s"])})
    model = None
    for m in models:
        for k, st in zip(m["step_indices"], m["steps"]):
            f.append({"kind": "B", "t": t[k], "label": "bump test: output %s -> %s" % (fmt(st["from"]), fmt(st["to"]))})
        if m is chosen:  # only a good fit is drawn
            model = (t[m["start_index"]:m["end_index"]], m["_model"])
    return f, model


def md_report(r, chart_name):
    """The loop report as Markdown. Names, files, mode values and block text from the exports go in through
    _shared/mdtext.py as code spans; numbers and times are Rungstone's own formatting."""
    from _shared import mdtext as mt
    C, T = mt.code, mt.cell
    L = ["# PID loop analysis: %s (from exported data)" % C(r["loop"]), ""]
    L.append("> **Read this first.** " + " ".join(r["responsibility"]))
    L.append("")
    if r.get("excluded"):
        L += ["## Excluded: safety-related", "",
              "This loop is not analysed and no values are given: " + mt.codes(r["excluded_reasons"], "; ") + ".", "",
              "Safety-related loops and safety-rated logic are excluded from Rungstone analysis. Refer to the "
              "safety system's owner and its functional-safety procedures.", "", "## Not assessed", ""]
        L += ["- " + x for x in r["not_assessed"]]
        return "\n".join(L) + "\n"
    sc = r["scope"]
    L += ["## Scope", "", "| Item | Value |", "|---|---|",
          "| Files | %s |" % mt.cells(r["files"]),
          "| Tags | %s |" % ", ".join("%s = %s" % (mt.key(k, table=True), T(v)) for k, v in r["tags"].items()),
          "| Time range | %s to %s (%.0f s) |" % (sc["start"], sc["end"], sc["duration_s"]),
          "| Analysis interval | %s s%s |" % (fmt(sc["grid_interval_s"]), " (resampled from irregular samples)" if sc["resampled"] else ""),
          "| Time note | %s |" % sc["time_note"],
          "| PV range | %s |" % (fmt(sc["pv_range"]) if sc["pv_range"] else "not given (thresholds use the PV range in the data)"),
          "| Output span / limits | %s / %s |" % (fmt(sc["op_range"]), fmt(sc["op_limits"])),
          "| Process gain sign | %s |" % sc["process_gain_sign"]]
    b = r.get("block")
    if b:
        L.append("| PID block | %s %s (%s), from %s |" % (T(b.get("label") or b.get("type")), T(b.get("name")),
                                                         T(b.get("form")) if b.get("form") else "form unknown",
                                                         T(b.get("source"))))
    L.append("")
    for x in sc["assumptions"]:
        L.append("- Assumption: " + x)
    if sc["assumptions"]:
        L.append("")
    # data quality
    dq = r["data_quality"]
    L += ["## Data quality", "", "| Role | Tag | Samples | Median interval (s) | Gaps | Missing or bad | Resolution | "
          "Noise sd | Compression signs |", "|---|---|---|---|---|---|---|---|---|"]
    for role in ("sp", "pv", "op", "mode"):
        q = dq["tags"].get(role)
        if not q:
            continue
        L.append("| %s | %s | %d | %s | %s | %d | %s | %s | %s |" % (
            role.upper(), T(q["tag"]), q["samples"], fmt(q.get("median_interval_s")), q.get("gaps", 0),
            q.get("missing_or_bad", 0), fmt(q.get("resolution")) if role == "pv" else "-",
            fmt(q.get("noise_sd"), 3) if role in ("pv", "op") else "-",
            "; ".join(q.get("compression_signs") or []) or "none seen"))
    L += ["", "### What the data can support", "", "| Metric | Status | Why |", "|---|---|---|"]
    for k, v in r["support"].items():
        L.append("| %s | %s | %s |" % (k, v["status"], v.get("reason") or v.get("note") or ""))
    L.append("")
    # behaviour
    be = r["behaviour"]
    L += ["## Loop behaviour", ""]
    if be.get("fraction_manual") is not None:
        L.append("- Time in manual: %.0f s of %.0f s (%.1f%%); mode values seen: %s" % (
            be["time_in_manual_s"], be["time_total_s"], 100 * be["fraction_manual"], mt.codes(be["mode_values"])))
    if be.get("unknown_mode_values"):
        L.append("- Mode values counted as neither automatic nor manual (unknown): %s, %.0f s. Name them with "
                 "--auto-values or --manual-values." % (mt.codes(be["unknown_mode_values"]), be["time_mode_unknown_s"]))
    if be.get("iae") is not None:
        L.append("- IAE in automatic: %s (PV units x s), %s per hour; mean |SP - PV| = %.2f%% of %s" % (
            fmt(be["iae"]), fmt(be["iae_per_hour"]), be["mean_abs_error_pct_of_scale"], be["scale_source"]))
    if be.get("noise"):
        n = be["noise"]
        L.append("- Noise: PV sd %s (%.2f%% of scale), OP sd %s" % (fmt(n["pv_noise_sd"], 3), n["pv_noise_pct_of_scale"],
                                                               fmt(n.get("op_noise_sd"), 3)))
    sat = be.get("saturation")
    if sat and sat.get("fraction_at_limits") is not None:
        L.append("- Output at a limit: high %.0f s, low %.0f s (%.1f%% of automatic time), %d episode(s), longest %.0f s" % (
            sat["time_at_high_s"], sat["time_at_low_s"], 100 * (sat["fraction_at_limits"] or 0), sat["episodes"], sat["longest_s"]))
        for w in sat["windup"]:
            L.append("- Output stayed at the %s limit for %.0f s after the error reversed (from %s)" % (
                w["side"], w["stayed_at_limit_s"], w["t"]))
    L.append("")
    if be.get("sp_steps"):
        L += ["### Set-point steps (automatic)", "", "| # | Time | From -> to | Rise 10-90%% (s) | Overshoot (%%) | Settling (s) "
              "| Steady-state error | IAE | Notes |".replace("%%", "%"), "|---|---|---|---|---|---|---|---|---|"]
        for n, s in enumerate(be["sp_steps"], 1):
            if "refused" in s:
                L.append("| S | %s | %s -> %s | - | - | - | - | - | refused: %s |" % (s["t"], fmt(s["from"]), fmt(s["to"]), s["refused"]))
                continue
            notes = [x for x in (s.get("note"), s.get("rise_note"), s.get("settling_note")) if x]
            if s.get("output_at_limit_s"):
                notes.append("output at a limit for %.0f s" % s["output_at_limit_s"])
            L.append("| S | %s | %s -> %s | %s | %.1f (+/- %.1f) | %s | %s | %s | %s |" % (
                s["t"], fmt(s["from"]), fmt(s["to"]), fmt(s.get("rise_time_s")), s["overshoot_pct"],
                s["overshoot_resolution_pct"], fmt(s.get("settling_time_s")), fmt(s["steady_state_error"], 3),
                fmt(s["iae"]), "; ".join(notes)))
        L.append("")
    if be.get("disturbances"):
        L += ["### Load disturbances (SP constant, automatic)", "", "| Time | Peak deviation | Time to peak (s) | "
              "Recovery (s) | IAE |", "|---|---|---|---|---|"]
        for d in be["disturbances"]:
            L.append("| %s | %s | %s | %s | %s |" % (d["t"], fmt(d["peak_deviation"], 3), fmt(d["time_to_peak_s"]),
                                                     fmt(d["recovery_time_s"]), fmt(d["iae"])))
        L.append("")
    osc = [o for o in be.get("oscillation") or [] if o.get("detected")]
    L += ["### Oscillation", ""]
    if osc:
        for o in osc:
            L.append("- %s to %s: period %.1f s (sd %.1f s), amplitude %s, %d cycles, regularity %.1f (> 1 is regular)" % (
                o["t_start"], o["t_end"], o["period_s"], o["period_sd_s"], fmt(o["amplitude"], 3), o["cycles"], o["regularity"]))
    else:
        L.append("- No regular oscillation found in the stretches with constant SP in automatic.")
    for o in be.get("manual_oscillation") or []:
        L.append("- PV also oscillated in manual: period %.1f s, amplitude %s" % (o["period_s"], fmt(o["amplitude"], 3)))
    L.append("")
    # causes
    L += ["## Possible causes", "", "Patterns in the data, labelled *inferred*: each is a possibility to check, "
          "not a confirmed cause.", ""]
    poss = [c for c in r["possible_causes"] if c["status"] == "possible"]
    for c in poss:
        L.append("- **%s** (inferred). Basis: %s." % (c["cause"], c["basis"]))
        for e in c["evidence"]:
            L.append("  - " + e)
        if c.get("also_consistent_with"):
            L.append("  - Also consistent with: " + "; ".join(c["also_consistent_with"]))
    if not poss:
        L.append("- None of the patterns below showed in the data.")
    ni = [c["cause"] for c in r["possible_causes"] if c["status"] == "not indicated"]
    na = ["%s (%s)" % (c["cause"], c["basis"]) for c in r["possible_causes"] if c["status"] == "not assessed"]
    if ni:
        L.append("- Not indicated by the data: " + "; ".join(ni) + ".")
    if na:
        L.append("- Not assessed: " + "; ".join(na) + ".")
    L.append("")
    # model (an observation of the bump test, not a basis for numbers here)
    L += ["## Process model (bump test, observation)", ""]
    if not r["models"]:
        L.append("No model: %s." % r["support"]["process model (FOPDT)"]["reason"].rstrip("."))
    else:
        L += ["Apparent first-order-plus-dead-time values of each bump test, describing how PV answered the output "
              "in that test under the conditions listed. They are not used for tuning values, and a process that "
              "is nonlinear, not first order or disturbed during the test answers differently elsewhere.", ""]
    for m in r["models"]:
        L.append("- Window %s to %s, output steps: %s" % (m["window"][0], m["window"][1], ", ".join(
            "%s at %s" % ("%s -> %s" % (fmt(s["from"]), fmt(s["to"])), s["t"]) for s in m["steps"])))
        L.append("- Conditions: loop open as shown by %s; sample interval %s s; PV noise sd %s" % (
            r["scope"]["open_loop_basis"], fmt(r["scope"]["grid_interval_s"]),
            fmt(r["data_quality"]["tags"]["pv"].get("noise_sd"), 3)))
        if m["quality"] == "good":
            L.append("- Apparent values: gain K = %s PV units per output unit, time constant tau = %s s, dead time "
                     "theta = %s s, theta/tau = %.2f; R^2 = %.4f, RMSE = %s" % (
                         fmt(m["K"]), fmt(m["tau_s"]), fmt(m["theta_s"]), m["theta_over_tau"], m["r2"],
                         fmt(m["rmse"], 3)))
            L.append("- Parameter band (%s): K %s to %s, tau %s to %s s, theta %s to %s s" % (
                m["band"]["rule"], fmt(m["band"]["K"][0]), fmt(m["band"]["K"][1]), fmt(m["band"]["tau_s"][0]),
                fmt(m["band"]["tau_s"][1]), fmt(m["band"]["theta_s"][0]), fmt(m["band"]["theta_s"][1])))
            L.append("- Fit quality: **good** (every check passed)")
            if m["dead_time_dominant"]:
                L.append("- Dead time dominates (theta/tau = %.2f > 1)." % m["theta_over_tau"])
        else:
            L.append("- Fit quality: **%s**. Values withheld: %s." % (m["quality"], "; ".join(m["problems"])))
        if m.get("per_step"):
            L.append("- Each step on its own (values only where that step's own fit is good):")
            for st in m["per_step"]:
                if st["quality"] == "good":
                    L.append("  - %s step %s -> %s at %s: K = %s, tau = %s s, theta = %s s" % (
                        st["direction"], fmt(st["from"]), fmt(st["to"]), st["t"], fmt(st["K"]), fmt(st["tau_s"]),
                        fmt(st["theta_s"])))
                else:
                    L.append("  - %s step %s -> %s at %s: %s fit, values withheld (%s)" % (
                        st["direction"], fmt(st["from"]), fmt(st["to"]), st["t"], st["quality"],
                        "; ".join(st["problems"])))
            ks = [st for st in m["per_step"] if st["quality"] == "good"]
            if len({st["direction"] for st in ks}) > 1 and m["quality"] == "good":
                L.append("  - Note: the up and down steps give gains within %.0f%% of each other in this test; other "
                         "output levels can still differ." % (100 * md.STEP_GAIN_SPREAD))
            elif len({st["direction"] for st in ks}) > 1:
                L.append("  - Note: up and down steps give separate gains here; a gain that differs with direction or "
                         "output level points to a nonlinear valve or process (or a disturbance during the test), and "
                         "one gain does not describe the loop across its range.")
        for n in m["notes"]:
            L.append("- Note: " + n)
        if m["quality"] != "good":
            L.append("- Data needed for values: " + m["needed"] + ".")
    L.append("")
    L += ["## Tuning values", "", "None. This review describes the loop's behaviour and gives no tuning values (no "
          "gains, integral or derivative times to try). Choosing settings, and testing them under the site's "
          "procedures, is the engineer's work.", ""]
    if b:
        L += ["## PID block as read", "", "- %s %s from %s: form %s, gain basis %s, action %s, output limits %s, "
              "sample time %s s" % (C(b.get("label")), C(b.get("name")), C(b.get("source")), C(b.get("form")),
                                    C(b.get("basis")), C(b.get("action")), fmt(b.get("op_limits")),
                                    fmt(b.get("sample_time_s")))]
        if b.get("kc_block_isa") is not None:
            L.append("- As ISA standard form: Kc = %s (block's gain basis), Ti = %s s, Td = %s s" % (
                fmt(b["kc_block_isa"]), fmt(b.get("ti_s")), fmt(b.get("td_s"))))
        for x in b.get("problems") or []:
            L.append("- Could not read: " + C(x))
        if b.get("non_literal"):
            L.append("- Set from variables, not read: " + mt.codes(b["non_literal"]))
        L.append("- " + b["values_note"])
        for x in b.get("assumptions") or []:
            L.append("- Vendor form assumption: " + x)
        L.append("")
    L += ["## Chart", "", "![PID loop trend](%s)" % mt.link(chart_name), "",
          "SP and PV on top (dashed: the fitted model over the bump test), OP with its limits below, then the mode "
          "(green: manual). Numbered markers: S set-point step, D load disturbance, W output held at a limit after "
          "the error reversed, B bump-test output step.", ""]
    L += ["## Not assessed", ""] + ["- " + x for x in r["not_assessed"]] + [""]
    L += ["---", "", "The engineer decides, tests any change under the site's procedures and owns the result. "
          "Analysis of exported data only; not checked on the process."]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="PID loop analysis from exported historian data (read-only).")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--sp", required=True)
    ap.add_argument("--pv", required=True)
    ap.add_argument("--op", required=True, help="controller output (CV/OP) tag")
    ap.add_argument("--mode", help="auto/manual mode tag")
    ap.add_argument("--auto-values", default=",".join(pm.AUTO_WORDS),
                    help="mode values that mean automatic (comma separated)")
    ap.add_argument("--manual-values", default=",".join(pm.MANUAL_WORDS),
                    help="mode values that mean manual (comma separated); a value on neither list is unknown and "
                         "counts as neither")
    ap.add_argument("--loop", help="loop name for the report (default: from the PV tag)")
    ap.add_argument("--block", help="PLC export or JSON block description holding the PID block")
    ap.add_argument("--block-name", help="which PID block in the export")
    ap.add_argument("--pv-range", help="PV span LO,HI (transmitter range, in the export's units) for percentages")
    ap.add_argument("--op-range", help="output span LO,HI in the export's units")
    ap.add_argument("--op-limits", help="output limits LO,HI in export units if the block does not give them")
    ap.add_argument("--open-loop", action="store_true",
                    help="the bump test was run with the loop in manual (needed when there is no mode tag)")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--related", help="other tags (comma separated) to compare oscillation periods with")
    ap.add_argument("--safety-related", action="store_true", help="the loop is safety-related: nothing is analysed")
    ap.add_argument("--out", required=True, help="folder for the .md, .json and .svg reports")
    a = ap.parse_args(argv)
    report, loop, extra = build(a)
    os.makedirs(a.out, exist_ok=True)
    base = os.path.join(a.out, "pid-" + slug(report["loop"]))
    chart = None
    if loop is not None:
        feats, model = features(report, loop, extra)
        svg = pc.render(loop, "PID loop %s - exported data" % report["loop"], feats, model, extra[3],
                        "Loop behaviour only; this review gives no tuning values.")
        chart = base + ".svg"
        with open(chart, "w", encoding="utf-8") as f:
            f.write(svg)
        report["chart"] = os.path.basename(chart)
    with open(base + ".json", "w", encoding="utf-8") as f:
        json.dump(_clean(report), f, indent=1, default=str, allow_nan=False)
        f.write("\n")
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write(md_report(report, os.path.basename(chart or "")))
    summary = {"report": base + ".md", "json": base + ".json", "chart": chart, "loop": report["loop"],
               "excluded": bool(report.get("excluded"))}
    if not report.get("excluded"):
        summary.update(possible_causes=[c["cause"] for c in report["possible_causes"] if c["status"] == "possible"],
                       refused=[k for k, v in report["support"].items() if v["status"] == "refused"])
    sys.stdout.write(json.dumps(summary) + "\n")


def _clean(o):
    """JSON without NaN or Infinity (not valid JSON): those become null."""
    if isinstance(o, float):
        return None if (math.isinf(o) or math.isnan(o)) else o
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


if __name__ == "__main__":
    main()
