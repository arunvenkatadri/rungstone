"""
pid_forms.py - PID block forms and units per vendor, and exact conversions between them.

The same three numbers mean different things in different PID blocks. This module maps a block's own
parameters to one canonical description and back:

  canonical  ISA standard (ideal, dependent) form   u = Kc * (e + 1/Ti * integral(e) + Td * de/dt)
             kc_raw  gain in the data's own units (output units per PV unit, e.g. % per kPa)
             ti_s    integral (reset) time in seconds; None = no integral action
             td_s    derivative (rate) time in seconds; 0 = no derivative action
             action  "reverse" (e = SP - PV: output rises when PV is below SP) or "direct" (e = PV - SP)

Forms: "isa" (standard / ideal / dependent), "parallel" (independent: Kp, Ki, Kd) and "series" (interacting:
Kc' * (1 + 1/(Ti' s)) * (1 + Td' s)). Gain bases: "raw" (output units per PV unit), "percent_of_span" (% of
output span per % of PV span, dimensionless) and "percent_per_eu" (% of output span per PV engineering unit).

The vendor entries below record how each block is documented by its vendor; every entry carries its own
assumptions, and every conversion that needs a span says so instead of guessing. Pure functions only: nothing
here reads a file or a controller.
"""

import math
import re

# ---------------------------------------------------------------- units

INTEGRAL_UNITS = {
    # name: (kind, factor) - kind "time": value = Ti_s / factor; kind "rate": value = factor / Ti_s
    "s": ("time", 1.0), "min": ("time", 60.0), "ms": ("time", 0.001),
    "min_per_repeat": ("time", 60.0), "s_per_repeat": ("time", 1.0),
    "repeats_per_min": ("rate", 60.0), "repeats_per_s": ("rate", 1.0),
}
DERIVATIVE_UNITS = {"s": 1.0, "min": 60.0, "ms": 0.001}
KI_UNITS = {"1/s": 1.0, "1/min": 60.0}       # parallel-form integral gain: Ki per second or per minute
KD_UNITS = {"s": 1.0, "min": 1.0 / 60.0}     # parallel-form derivative gain: Kd in seconds or minutes


def ti_from_unit(value, unit):
    """Integral setting in `unit` -> Ti in seconds (None when integral action is off)."""
    kind, f = INTEGRAL_UNITS[unit]
    if value is None or value == 0:
        return None
    return value * f if kind == "time" else f / value


def ti_to_unit(ti_s, unit):
    kind, f = INTEGRAL_UNITS[unit]
    if ti_s is None:
        return 0.0
    return ti_s / f if kind == "time" else f / ti_s


# ---------------------------------------------------------------- forms

def to_isa(form, a, b, c):
    """(form parameters with times in seconds, Ki in 1/s, Kd in s) -> (Kc, Ti_s, Td_s).

    isa:      a=Kc, b=Ti, c=Td            parallel: a=Kp, b=Ki, c=Kd           series: a=Kc', b=Ti', c=Td'
    """
    if form == "isa":
        return a, b, c or 0.0
    if form == "parallel":
        kp, ki, kd = a, b, c or 0.0
        if kp == 0:
            raise ValueError("parallel form with Kp = 0 has no ISA equivalent")
        return kp, (kp / ki if ki else None), kd / kp
    if form == "series":
        kc, ti, td = a, b, c or 0.0
        if ti is None:
            return kc, None, td
        return kc * (ti + td) / ti, ti + td, ti * td / (ti + td)
    raise ValueError("unknown form %r" % form)


def from_isa(form, kc, ti_s, td_s):
    """(Kc, Ti_s, Td_s) -> form parameters (times in seconds, Ki in 1/s, Kd in s)."""
    td_s = td_s or 0.0
    if form == "isa":
        return kc, ti_s, td_s
    if form == "parallel":
        return kc, (kc / ti_s if ti_s else 0.0), kc * td_s
    if form == "series":
        if ti_s is None or td_s == 0:
            return kc, ti_s, td_s
        if ti_s < 4.0 * td_s:
            raise ValueError("Ti < 4 Td: no series (interacting) equivalent exists")
        root = math.sqrt(1.0 - 4.0 * td_s / ti_s)
        ti_ser = ti_s / 2.0 * (1.0 + root)
        td_ser = ti_s / 2.0 * (1.0 - root)
        return kc * ti_ser / ti_s, ti_ser, td_ser
    raise ValueError("unknown form %r" % form)


# ---------------------------------------------------------------- gain basis

def gain_to_raw(k, basis, pv_span=None, op_span=None):
    """Block gain in `basis` -> gain in data units (output units per PV unit)."""
    if basis == "raw":
        return k
    if basis == "percent_of_span":
        _need(pv_span, op_span, basis)
        return k * op_span / pv_span
    if basis == "percent_per_eu":
        _need(None, op_span, basis)
        return k * op_span / 100.0
    raise ValueError("unknown gain basis %r" % basis)


def gain_from_raw(k_raw, basis, pv_span=None, op_span=None):
    if basis == "raw":
        return k_raw
    if basis == "percent_of_span":
        _need(pv_span, op_span, basis)
        return k_raw * pv_span / op_span
    if basis == "percent_per_eu":
        _need(None, op_span, basis)
        return k_raw * 100.0 / op_span
    raise ValueError("unknown gain basis %r" % basis)


class SpanNeeded(ValueError):
    pass


def _need(pv_span, op_span, basis):
    missing = []
    if basis == "percent_of_span" and not pv_span:
        missing.append("PV span (--pv-range, or the block's PV scaling)")
    if not op_span:
        missing.append("output span (--op-range, or the block's output scaling)")
    if missing:
        raise SpanNeeded("gain basis %s needs the %s" % (basis, " and the ".join(missing)))


# ---------------------------------------------------------------- vendor catalog
#
# Each entry: label, form (or a parameter that selects it), parameter names and units, gain basis, how the
# action is set, which parameters hold the output limits, the PV and output scaling, the sample time, and the
# assumptions a reader must check against the vendor's manual for the firmware in use.

CATALOG = {
    "rockwell_pide": {
        "label": "Rockwell Logix PIDE (enhanced PID)",
        "form_param": "DependIndepend", "form_values": {"1": "isa", "0": "parallel"},
        "gain": "PGain", "integral": "IGain", "derivative": "DGain",
        "units": {"isa": {"integral": "min_per_repeat", "derivative": "min"},
                  "parallel": {"ki": "1/min", "kd": "min"}},
        "basis": "percent_of_span",
        "action_param": "ControlAction", "action_values": {"1": "direct", "0": "reverse"},
        "op_limits": ("CVLLimit", "CVHLimit"), "op_scale": ("CVEUMin", "CVEUMax"), "limits_percent": True,
        "pv_scale": ("PVEUMin", "PVEUMax"), "sample_time": ("DeltaT", 1.0),
        "derivative_on": ("PVEDerivative", {"1": "PV", "0": "error"}),
        "assumptions": [
            "DependIndepend = 1 (set) selects the dependent form (PGain, IGain in minutes per repeat, DGain in "
            "minutes); 0 (cleared, the default) selects the independent form (PGain, IGain in 1/min, DGain in min) "
            "- Rockwell 1756-RM006, PIDE DependIndepend",
            "PIDE works on error and CV in percent of the PVEUMax-PVEUMin and CVEUMax-CVEUMin spans, so PGain is "
            "dimensionless (% per %)",
            "ControlAction = 1 computes E = PV - SP (direct acting); 0 computes E = SP - PV (reverse acting)",
            "CVHLimit and CVLLimit are output limits in percent, not the output span (CVEUMin to CVEUMax)",
        ],
    },
    "rockwell_pid": {
        "label": "Rockwell Logix PID instruction",
        "form_param": "PE", "form_values": {"1": "isa", "0": "parallel"},
        "gain": "KP", "integral": "KI", "derivative": "KD",
        "units": {"isa": {"integral": "min_per_repeat", "derivative": "min"},
                  "parallel": {"ki": "1/s", "kd": "s"}},
        "basis": "percent_of_span",
        "action_param": "CA", "action_values": {"0": "reverse", "1": "direct"},
        "op_limits": ("MINO", "MAXO"), "op_scale": None, "limits_percent": True, "pv_scale": ("MINS", "MAXS"),
        "sample_time": ("UPD", 1.0), "derivative_on": ("DOE", {"1": "error", "0": "PV"}),
        "assumptions": [
            "PE = 1 selects dependent gains (KI = reset time in minutes per repeat, KD = rate time in minutes); "
            "PE = 0 selects independent gains (KI in 1/s, KD in s)",
            "PV scaling (MAXS/MINS) is set, so the error is in percent of span and KP is dimensionless; without "
            "scaling KP is in % output per PV unit - check the instruction's scaling before using the conversion",
            "CA = 0 computes E = SP - PV (reverse acting); CA = 1 computes E = PV - SP (direct acting) - Rockwell "
            "PID instruction and PID structure pages",
            "the output is computed in percent (0-100 %); MAXO and MINO are output limits in percent, not the "
            "output span",
        ],
    },
    "siemens_pid_compact": {
        "label": "Siemens PID_Compact (S7-1200/1500)",
        "form": "isa",
        "gain": "Retain.CtrlParams.Gain", "integral": "Retain.CtrlParams.Ti", "derivative": "Retain.CtrlParams.Td",
        "units": {"isa": {"integral": "s", "derivative": "s"}},
        "basis": "percent_per_eu",
        "action_param": "Config.InvertControl", "action_values": {"true": "direct", "1": "direct",
                                                                   "false": "reverse", "0": "reverse"},
        "action_default": "reverse",
        "op_limits": ("Config.OutputLowerLimit", "Config.OutputUpperLimit"), "op_scale": None, "limits_percent": True,
        "pv_scale": ("Config.InputScaling.LowerPointOut", "Config.InputScaling.UpperPointOut"),
        "sample_time": ("Retain.CtrlParams.Cycle", 1.0),
        "assumptions": [
            "ISA form with set-point weighting (PWeighting, DWeighting) and a derivative filter (TdFiltRatio); "
            "the weightings change set-point response only and are not converted here",
            "Gain acts on the error in the PV's engineering units and Output is in percent, so Gain is % per "
            "PV unit; Ti and Td are in seconds; Ti = 0 switches integral action off",
            "Config.InvertControl = TRUE inverts the control sense (direct acting); FALSE is reverse acting",
            "Output is in percent; Config.OutputLowerLimit and OutputUpperLimit limit it and are not its span",
            "the derivative acts on the PV (with DWeighting = 0) or on the weighted error; DWeighting is not read",
        ],
    },
    "siemens_cont_c": {
        "label": "Siemens CONT_C (FB 41, S7-300/400)",
        "form": "isa",
        "gain": "GAIN", "integral": "TI", "derivative": "TD",
        "units": {"isa": {"integral": "s", "derivative": "s"}},
        "basis": "raw",
        "action_param": None, "action_sign": True,
        "op_limits": ("LMN_LLM", "LMN_HLM"), "op_scale": None, "pv_scale": None, "sample_time": ("CYCLE", 1.0),
        "time_number_unit": "ms", "derivative_on_fixed": "error",
        "assumptions": [
            "ISA form; TI and TD are TIME values (converted to seconds; a plain number is read as milliseconds, as "
            "S7 stores TIME); P_SEL, I_SEL and D_SEL switch the actions on and off",
            "the derivative acts on the error (with a lag TM_LAG)",
            "GAIN is in output units per PV unit as the block receives them (percent per percent when PV_IN and "
            "LMN are both in percent)",
            "The error is SP_INT - PV; direct action is set with a negative GAIN",
        ],
    },
    "codesys_pid": {
        "label": "CODESYS Util PID / PID_FIXCYCLE",
        "form": "isa",
        "gain": "KP", "integral": "TN", "derivative": "TV",
        "units": {"isa": {"integral": "s", "derivative": "s"}},
        "basis": "raw",
        "action_param": None, "action_sign": True,
        "op_limits": ("Y_MIN", "Y_MAX"), "op_scale": None, "pv_scale": None, "sample_time": ("CYCLE", 1.0),
        "assumptions": [
            "ISA form Y = KP * (e + 1/TN * integral(e) + TV * de/dt) + Y_OFFSET with e = SET_POINT - ACTUAL",
            "TN and TV are in seconds; KP is in output units per PV unit (no internal scaling)",
            "the derivative acts on the error",
            "Direct action is set with a negative KP",
        ],
    },
    "twincat_fb_ctrl_pid": {
        "label": "Beckhoff TwinCAT FB_CTRL_PID (Tc2_ControllerToolbox)",
        "form": "isa",
        "gain": "fKp", "integral": "tTn", "derivative": "tTv",
        "units": {"isa": {"integral": "s", "derivative": "s"}},
        "basis": "raw",
        "action_param": None, "action_sign": True,
        "op_limits": ("fOutMinLimit", "fOutMaxLimit"), "op_scale": None, "pv_scale": None,
        "sample_time": ("tCtrlCycleTime", 1.0), "time_number_unit": "ms",
        "assumptions": [
            "TIME values given as plain numbers are read as milliseconds (IEC TIME as an integer)",
            "ISA form G(s) = fKp * (1 + 1/(tTn s) + tTv s / (1 + tTd s)) with e = SP - PV",
            "tTn, tTv and tTd are TIME values (converted to seconds); fKp is in output units per PV unit",
            "Direct action is set with a negative fKp; the derivative damping tTd is not converted here",
        ],
    },
    "isa": {
        "label": "Generic ISA standard (ideal, dependent) form", "form": "isa",
        "gain": "Kc", "integral": "Ti", "derivative": "Td",
        "units": {"isa": {"integral": "s", "derivative": "s"}}, "basis": "raw",
        "action_param": "action", "action_values": {"direct": "direct", "reverse": "reverse"},
        "op_limits": ("op_low", "op_high"), "op_scale": None, "pv_scale": None, "sample_time": ("sample_time", 1.0),
        "assumptions": ["Generic form: units and gain basis as given in the block description"],
    },
    "parallel": {
        "label": "Generic parallel (independent) form", "form": "parallel",
        "gain": "Kp", "integral": "Ki", "derivative": "Kd",
        "units": {"parallel": {"ki": "1/s", "kd": "s"}}, "basis": "raw",
        "action_param": "action", "action_values": {"direct": "direct", "reverse": "reverse"},
        "op_limits": ("op_low", "op_high"), "op_scale": None, "pv_scale": None, "sample_time": ("sample_time", 1.0),
        "assumptions": ["Generic form: units and gain basis as given in the block description"],
    },
    "series": {
        "label": "Generic series (interacting) form", "form": "series",
        "gain": "Kc", "integral": "Ti", "derivative": "Td",
        "units": {"series": {"integral": "s", "derivative": "s"}}, "basis": "raw",
        "action_param": "action", "action_values": {"direct": "direct", "reverse": "reverse"},
        "op_limits": ("op_low", "op_high"), "op_scale": None, "pv_scale": None, "sample_time": ("sample_time", 1.0),
        "assumptions": ["Generic form: units and gain basis as given in the block description"],
    },
}

# Names a block description may use for its type, mapped to catalog ids.
TYPE_ALIASES = {
    "pide": "rockwell_pide", "pid_compact": "siemens_pid_compact", "cont_c": "siemens_cont_c",
    "fb41": "siemens_cont_c", "pid_fixcycle": "codesys_pid", "fb_ctrl_pid": "twincat_fb_ctrl_pid",
    "standard": "isa", "ideal": "isa", "dependent": "isa", "independent": "parallel", "interacting": "series",
    "noninteracting": "isa",
}


def catalog_id(name):
    n = (name or "").strip().lower()
    if n in CATALOG:
        return n
    if n in TYPE_ALIASES:
        return TYPE_ALIASES[n]
    raise ValueError("unknown PID block type %r (known: %s)" % (name, ", ".join(sorted(CATALOG))))


# ---------------------------------------------------------------- values

_TIME = re.compile(r"(?i)^\s*(?:t|time)#\s*(.+)$")
_TIME_PART = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*(ms|us|ns|d|h|m|s)")


def number(v):
    """A block value -> float. Accepts numbers, IEC TIME literals (T#1m30s, TIME#500ms) and booleans."""
    if v is None:
        return None
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    m = _TIME.match(s)
    if m:
        body = m.group(1).replace("_", "")
        total, used = 0.0, 0
        for pm in _TIME_PART.finditer(body):
            q, u = float(pm.group(1)), pm.group(2).lower()
            total += q * {"d": 86400.0, "h": 3600.0, "m": 60.0, "s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9}[u]
            used += len(pm.group(0))
        if used == 0:
            raise ValueError("cannot read TIME value %r" % v)
        return total
    if s.lower() in ("true", "false"):
        return 1.0 if s.lower() == "true" else 0.0
    return float(s.replace("_", ""))


def flag(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("true", "1", "1.0", "on", "yes"):
        return "1"
    if s in ("false", "0", "0.0", "off", "no"):
        return "0"
    return s


def interpret(block):
    """A block description {"type", "name", "params": {...}, optional "pv_range", "op_range", "units",
    "gain_basis", "safety_related"} -> canonical description with the form-specific settings.

    Returns a dict with: type, label, name, form, basis, kc_block (gain as the block holds it), ti_s, td_s,
    action, op_limits, pv_range, op_range, sample_time_s, assumptions, problems (what could not be read)."""
    vid = catalog_id(block.get("type"))
    c = CATALOG[vid]
    p = {str(k): v for k, v in (block.get("params") or {}).items()}
    lp = {k.lower(): v for k, v in p.items()}

    def get(name):
        if name is None:
            return None
        return p.get(name, lp.get(name.lower()))

    problems = []
    form = c.get("form")
    if form is None:
        raw = flag(get(c["form_param"]))
        form = c["form_values"].get(raw) if raw is not None else None
        if form is None:
            problems.append("%s not given: the gain form (dependent or independent) is unknown" % c["form_param"])
    units = dict((c["units"].get(form) or {}))
    units.update(block.get("units") or {})
    basis = block.get("gain_basis") or c["basis"]
    out = {"type": vid, "label": c["label"], "name": block.get("name"), "form": form, "basis": basis,
           "assumptions": list(c["assumptions"]), "problems": problems, "units": units,
           "source": block.get("source")}
    g, i, d = number(get(c["gain"])), get(c["integral"]), get(c["derivative"])
    i, d = _time_value(i, c), _time_value(d, c)
    d = d or 0.0
    if vid == "siemens_cont_c":
        if flag(get("I_SEL")) == "0":
            i = None
        if flag(get("D_SEL")) != "1":
            d = 0.0
        if flag(get("P_SEL")) == "0":
            problems.append("P_SEL is FALSE (no proportional action); the ISA conversion does not apply")
    if block.get("gain_unit") == "pb" and g:
        g = 100.0 / g
        out["assumptions"].append("gain given as proportional band (PB % = 100 / Kc, Kc in % of output span per % "
                                  "of PV span)")
        if basis == "raw":
            basis = out["basis"] = "percent_of_span"
    don = c.get("derivative_on")
    if don:
        raw_d = flag(get(don[0]))
        out["derivative_on"] = don[1].get(raw_d) if raw_d is not None else None
        out["assumptions"].append("derivative on %s (%s = %s)" % (out["derivative_on"], don[0], raw_d)
                                  if out["derivative_on"] else "%s not given: derivative on PV or on error unknown"
                                  % don[0])
    elif c.get("derivative_on_fixed"):
        out["derivative_on"] = c["derivative_on_fixed"]
    out["kc_block"] = g
    out["ti_s"] = out["td_s"] = None
    if g is None:
        problems.append("%s (gain) not given" % c["gain"])
    elif form is not None:
        try:
            if form == "parallel":
                ki = i / KI_UNITS[units.get("ki", "1/s")] if i else None
                kd = d / KD_UNITS[units.get("kd", "s")]
                kc, ti, td = to_isa("parallel", g, ki, kd)
            else:
                ti = ti_from_unit(i, units.get("integral", "s"))
                td = d * DERIVATIVE_UNITS[units.get("derivative", "s")]
                kc, ti, td = to_isa(form, g, ti, td)
            out.update(kc_block_isa=kc, ti_s=ti, td_s=td)
        except (ValueError, ZeroDivisionError) as e:
            problems.append(str(e))
    action = None
    if c.get("action_param"):
        raw = flag(get(c["action_param"]))
        if raw is None and c.get("action_default"):
            action = c["action_default"]
            out["assumptions"].append("%s not given; vendor default (%s acting) assumed" % (c["action_param"], action))
        elif raw is not None:
            action = c["action_values"].get(raw)
    elif c.get("action_sign") and g is not None:
        action = "direct" if g < 0 else "reverse"
    if action is None:
        problems.append("control action (direct or reverse) not given")
    out["action"] = action
    lo, hi = (number(get(x)) for x in c["op_limits"])
    out["op_limits"] = [lo, hi] if lo is not None and hi is not None else None
    out["limits_percent"] = bool(c.get("limits_percent"))
    own_pv, own_op = _scale(get, c.get("pv_scale")), _scale(get, c.get("op_scale"))
    out["pv_scale_read"], out["op_scale_read"] = bool(own_pv), bool(own_op)  # from the block's own parameters
    out["pv_range"] = _range(block.get("pv_range")) or own_pv
    out["op_range"] = _range(block.get("op_range")) or own_op
    st_name, st_f = c["sample_time"]
    st = number(get(st_name))
    out["sample_time_s"] = st * st_f if st else None
    out["safety_related"] = bool(block.get("safety_related"))
    return out


def _time_value(v, c):
    """Integral or derivative value -> number. IEC TIME literals are seconds; for blocks whose times are TIME
    values, a plain number is the stored integer, which is milliseconds."""
    if v is None:
        return None
    if c.get("time_number_unit") == "ms" and not (isinstance(v, str) and _TIME.match(v)):
        return number(v) * 0.001
    return number(v)


def _range(r):
    if r is None:
        return None
    lo, hi = (float(x) for x in r)
    return [lo, hi]


def _scale(get, names):
    if not names:
        return None
    lo, hi = (number(get(x)) for x in names)
    if lo is None or hi is None or hi == lo:
        return None
    return [lo, hi]


def block_values(vid, form, kc_block_isa, ti_s, td_s, units=None):
    """Canonical ISA settings (gain already in the block's basis) -> the block's own parameter values.

    Returns [(parameter name, value, unit text)]. Raises ValueError when the form cannot hold the values."""
    c = CATALOG[vid]
    u = dict(c["units"].get(form) or {})
    u.update(units or {})
    if form == "parallel":
        kp, ki, kd = from_isa("parallel", kc_block_isa, ti_s, td_s)
        ku, du = u.get("ki", "1/s"), u.get("kd", "s")
        return [(c["gain"], kp, "gain"), (c["integral"], ki * KI_UNITS[ku], ku), (c["derivative"], kd * KD_UNITS[du], du)]
    kc, ti, td = from_isa(form, kc_block_isa, ti_s, td_s)
    iu, du = u.get("integral", "s"), u.get("derivative", "s")
    return [(c["gain"], kc, "gain"), (c["integral"], ti_to_unit(ti, iu), iu.replace("_", " ")),
            (c["derivative"], (td or 0.0) / DERIVATIVE_UNITS[du], du)]


# ---------------------------------------------------------------- safety names

# A loop named like a safety function is excluded, as everywhere else in Rungstone. Process words that only
# sound alarming (trip, interlock, high-high) are not on the list: they are ordinary control loops' names.
SAFETY_LOOP_RE = re.compile(
    r"(?i)(?:^|[^a-z])(?:sis|sif|esd|hipps|bms|f[-_ ]?block|failsafe|fail[-_ ]safe)(?:[^a-z]|$)"
    r"|safety|e[-_ ]?stop|emergency|burner[-_ ]?management|guardlogix|light[-_ ]?curtain")


def safety_named(*names):
    return [n for n in names if n and SAFETY_LOOP_RE.search(str(n))]
