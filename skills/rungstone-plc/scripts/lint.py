"""
lint.py - static analysis of PLC code: likely bugs and risky patterns, each with where and why.

Reads anything parse_project.py reads (or its parsed.json). Findings are things to check, not
verdicts: static analysis sees only the files supplied and can't know what the HMI, comms or
other controllers write.

Structured Text (CODESYS, TwinCAT, IEC, SCL):
  fb_call_conditional  timer/edge/counter instance called inside IF/CASE: it freezes instead of resetting
  fb_called_twice      the same timer/edge/counter instance called more than once per scan
  fb_never_called      a timer/edge/counter instance whose outputs are read but which is never called
  real_equality        = or <> on REAL/LREAL values
  division_unguarded   division or MOD by a variable never checked against zero in the POU
  loop_scan_risk       WHILE/REPEAT loops (scan time and watchdog)
  constant_condition   IF/WHILE on TRUE/FALSE
  case_without_else    CASE with no ELSE branch
  self_assignment      x := x;
  empty_branch         IF/ELSIF/ELSE with an empty body
  unused_variable      local variable declared and never used
Ladder (Logix, SLC/PLC-5 text):
  latch_never_unlatched  OTL with no OTU, no other writer: only a restart or download clears it
  oneshot_storage_shared the same ONS/OSR/OSF storage bit used by two instructions
  timer_shared           the same TIMER in two timer instructions
  rto_without_reset      RTO with no RES: the accumulator never clears
  rung_disabled          AFI on a rung: the rung never executes
From the dependency map (all languages):
  competing_writers    an output written in more than one place (last write wins)
  read_never_written   read but never written by the code supplied (HMI? comms? missing?)
  declared_unused      tag declared and never referenced

Usage:
  python3 lint.py FILES|parsed.json [--md report.md] [-o out.json]
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dependency_map as dm  # noqa: E402
import parse_project as pp  # noqa: E402
from _shared import mdtext as mt  # noqa: E402
from _shared import textsniff  # noqa: E402
from portability import strip_code  # noqa: E402

SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
STATEFUL_FB = {"TON", "TOF", "TP", "R_TRIG", "F_TRIG", "CTU", "CTD", "CTUD", "TONR", "RTO", "SR", "RS",
               "TON_TIME", "TOF_TIME", "TP_TIME", "IEC_TIMER", "TON_LTIME", "TOF_LTIME"}
REAL_TYPES = {"REAL", "LREAL"}
KEYWORDS = {"IF", "THEN", "ELSE", "ELSIF", "END_IF", "CASE", "OF", "END_CASE", "FOR", "TO", "BY", "DO", "END_FOR",
            "WHILE", "END_WHILE", "REPEAT", "UNTIL", "END_REPEAT", "AND", "OR", "XOR", "NOT", "MOD", "TRUE", "FALSE",
            "RETURN", "EXIT", "CONTINUE"}

TITLES = {
    "fb_call_conditional": "Timer/edge/counter called only inside a condition",
    "fb_called_twice": "Timer/edge/counter instance called more than once per scan",
    "fb_never_called": "Timer/edge/counter outputs read, but the instance is never called",
    "real_equality": "Exact comparison of REAL values",
    "division_unguarded": "Division by a value never checked for zero",
    "loop_scan_risk": "WHILE/REPEAT loop in cyclic code",
    "constant_condition": "Condition is always TRUE or always FALSE",
    "case_without_else": "CASE without ELSE",
    "self_assignment": "Variable assigned to itself",
    "empty_branch": "Empty IF/ELSE branch",
    "unused_variable": "Local variable never used",
    "overwritten_assignment": "Assignment overwritten later in the same scan",
    "set_never_cleared": "Set to TRUE and never cleared",
    "user_fb_call_conditional": "Block with internal timers/edges called only inside a condition",
    "latch_never_unlatched": "Latched (OTL) and never unlatched",
    "oneshot_storage_shared": "One-shot storage bit shared between instructions",
    "timer_shared": "Same TIMER used by more than one timer instruction",
    "rto_without_reset": "Retentive timer (RTO) never reset",
    "rung_disabled": "Rung disabled with AFI",
    "ladder_division_unguarded": "DIV by a register never checked for zero",
    "written_never_read": "Written but never read",
    "competing_writers": "Output written in more than one place",
    "read_never_written": "Read but never written by the code supplied",
    "declared_unused": "Tag declared but never used",
    "sfc_initial_step": "Sequence without exactly one initial step",
    "sfc_unreachable_step": "Step that no transition leads to",
    "sfc_dead_end_step": "Step with no transition out",
    "sfc_transition_no_condition": "Transition with no condition in the export",
    "graph_read_before_write": "Value read before it is written in the same scan",
}
WHY = {
    "fb_call_conditional": ("When the condition goes false the instance is no longer called, so it keeps its last "
                            "state (a TON keeps Q and ET) instead of resetting.",
                            "Call it every scan and move the condition onto IN / CLK / CU."),
    "fb_called_twice": ("Each call advances the instance; two calls per scan give two different views of the same "
                        "timer or edge.", "Call it once per scan and read its outputs elsewhere."),
    "fb_never_called": ("An instance that is never called never changes: Q and ET stay at their initial values.",
                        "Call the instance every scan, or remove the reads."),
    "real_equality": ("Floating-point values rarely compare exactly equal after arithmetic.",
                      "Compare with a tolerance: ABS(a - b) < 0.001, or use >= / <=."),
    "division_unguarded": ("A zero divisor faults the controller or yields an undefined value, depending on the runtime.",
                           "Check the divisor first: IF d <> 0 THEN ... END_IF."),
    "loop_scan_risk": ("A loop whose exit depends on runtime data can run long or forever and trip the watchdog.",
                       "Bound it (FOR, or a counter limit), or spread the work over several scans."),
    "constant_condition": ("Usually debug code left in place: one branch never runs.", "Remove the dead branch or restore the real condition."),
    "case_without_else": ("An unexpected value (after a download, or a bad HMI write) does nothing, silently.",
                          "Add ELSE that moves to a safe state or raises an alarm."),
    "self_assignment": ("Does nothing; often a typo for another variable.", "Check which variable was meant."),
    "empty_branch": ("Does nothing; often unfinished code.", "Remove it or finish it."),
    "unused_variable": ("Clutter that hides intent.", "Remove it, or use it where intended."),
    "overwritten_assignment": ("Both assignments run every scan and nothing reads the variable in between, so the first "
                               "one has no effect.", "Combine them into one assignment, or make one conditional."),
    "set_never_cleared": ("Every assignment sets it TRUE, so once set it stays set until a restart or download "
                          "(a fault that can never be reset).", "Add the reset condition, e.g. on a reset button with the cause gone."),
    "user_fb_call_conditional": ("The block has timers or edge detectors inside; when it isn't called they freeze, "
                                 "and an edge input held TRUE across calls fires only once.",
                                 "Call it every scan and give it the condition as an input."),
    "latch_never_unlatched": ("Once set it stays set until a restart or download; no logic clears it.",
                              "Add the OTU (reset) condition, or confirm it is cleared from outside (HMI, comms)."),
    "oneshot_storage_shared": ("Two one-shots sharing a storage bit interfere: one can swallow the other's edge.",
                               "Give each ONS/OSR/OSF its own storage bit."),
    "timer_shared": ("Two instructions driving the same timer fight over its accumulator and done bit.",
                     "Use one timer per instruction."),
    "rto_without_reset": ("A retentive timer only clears with RES; without it, it stays done after the first time.",
                          "Add RES(timer) on the reset condition."),
    "rung_disabled": ("AFI (always false) disables the rung; often left from commissioning.",
                      "Remove AFI if the rung should run, or delete the rung."),
    "ladder_division_unguarded": ("Dividing by zero sets the math overflow bit and faults some controllers; the "
                                  "result is undefined.", "Guard the rung with NEQ <divisor> 0."),
    "written_never_read": ("Computed but never used: dead logic, or the code that should use it is missing.",
                           "Find the intended reader, or remove the calculation."),
    "competing_writers": ("Only the last write in the scan wins, so the earlier logic has no effect on the output.",
                          "Combine the conditions into one assignment, or use latch/unlatch on purpose."),
    "read_never_written": ("Normally set from the HMI, SCADA or comms; if not, it never changes.",
                           "Confirm who writes it."),
    "declared_unused": ("Clutter, or logic that was removed.", "Remove it if nothing outside the PLC uses it."),
    "sfc_initial_step": ("A sequence starts in its initial step; with none it never starts, and with several it "
                         "starts in more than one step at once.", "Mark exactly one step as initial, or confirm the "
                         "parallel start is intended."),
    "sfc_unreachable_step": ("Nothing leads into the step, so it never becomes active (unless forced from outside).",
                             "Connect it from a transition, or remove it."),
    "sfc_dead_end_step": ("Once the step is active the sequence cannot leave it.",
                          "Add the transition out of it, or confirm the sequence is meant to stop there."),
    "sfc_transition_no_condition": ("The export holds no condition for this transition, so it is unclear when the "
                                    "sequence advances (some editors treat it as always true).",
                                    "Check the transition condition in the vendor software."),
    "graph_read_before_write": ("The export's execution order runs the reader before the writer, so the reader "
                                "sees the value from the previous scan (one scan late). A seal-in or a deliberate "
                                "one-scan delay is often built this way.",
                                "Confirm the one-scan delay is intended, or change the execution order."),
}


# rules that judge a whole POU (a call, a use or a reset missing anywhere in it)
WHOLE_POU_RULES = {"fb_never_called", "set_never_cleared", "unused_variable"}


def finding(rule, sev, where, detail):
    why, fix = WHY[rule]
    return {"rule": rule, "severity": sev, "title": TITLES[rule], "where": where, "detail": detail, "why": why, "fix": fix}


# --------------------------------------------------------------------------
# Structured Text
# --------------------------------------------------------------------------

def var_types(r):
    out = {}
    for sec in r.get("interface") or []:
        for m in sec.get("members") or []:
            if m.get("name"):
                out[m["name"].lower()] = ((m.get("data_type") or "").upper(), sec.get("section", ""))
    return out


def display_names(r):
    return {m["name"].lower(): m["name"] for sec in r.get("interface") or [] for m in sec.get("members") or [] if m.get("name")}


def base_type(t):
    t = t.split(".")[-1].strip()
    return re.sub(r"\s*\(.*$", "", t)


# the target keeps a bit/byte/word slice (#Word.%X5, SCL), so two slices of different words stay apart
# and a Rockwell module tag keeps its slot and type (Local:7:O.Data), so two modules stay apart. A direct address
# (%QX0.0, %Q0.1, %MW10) is a target of its own. A CASE label or jump label written without a space (1:Stop := a)
# does not hide the assignment after it.
ASSIGN_RE = re.compile(r"(?<![\w.#\]%])(%[IQM][XBWDL]?\d+(?:\.\d+)*|#?[A-Za-z_]\w*(?::(?:\d+|[IOCS])(?=[:.\[]))*[\w.]*"
                       r"(?:\.%[XBWDL]\d+)?)\s*:=\s*([^;]*)", re.I)
# a statement after which the rest of the block does not run on that scan: RETURN (Logix ST: RET(), and TND() ends
# the scan), or a jump (JMP / GOTO label). Matched only as a statement, never as a name (door.Exit, a variable Return).
# EXIT and CONTINUE are not here: both writes are outside any loop, so a loop between them ends before the second
# write whatever its EXIT or CONTINUE does.
LEAVE_RE = re.compile(r"(?:^[^\S\n]*|(?:[;:]|\b(?:THEN|ELSE|DO)\b)\s*)(?:RETURN\s*;|(?:RET|TND)\s*\(|(?:JMP|GOTO)\s+[A-Za-z_]\w*\s*;)",
                      re.I | re.M)
# paths that exclude each other (a TRY and its CATCH, the arms of #if/#else): the two writes may never both run.
# An IF, CASE or loop between them counts only through what is inside it: a read, a call or a RETURN.
BRANCH_RE = re.compile(r"\b(__TRY|__CATCH|__FINALLY|__ENDTRY)\b|^[^\S\n]*#\s*(if|ifdef|ifndef|else|elif|endif)\b", re.I | re.M)
CALL_RE = re.compile(r"((?:THIS\^\.|SUPER\^\.)?[A-Za-z_][\w.]*)\s*\(", re.I)
# standard operators, functions and keywords that may stand before a parenthesis (IF (a OR b) THEN, FOR i := 0 TO (n)):
# none can read a variable that is not passed to it
PURE_CALLS = {"NOT", "AND", "AND_THEN", "OR", "OR_ELSE", "XOR", "MOD", "ABS", "SQRT", "LN", "LOG", "EXP", "EXPT", "SIN",
              "COS", "TAN", "ASIN", "ACOS", "ATAN", "ATAN2", "MIN", "MAX", "LIMIT", "SEL", "MUX", "MOVE", "TRUNC", "ROUND",
              "CEIL", "FLOOR", "SHL", "SHR", "ROL", "ROR", "LEN", "LEFT", "RIGHT", "MID", "CONCAT", "INSERT", "DELETE",
              "REPLACE", "FIND", "SIZEOF", "ADR", "REF", "NORM_X", "SCALE_X", "ADD", "SUB", "MUL", "DIV", "GT", "GE",
              "EQ", "NE", "LT", "LE", "TIME", "LTIME", "TOD", "DATE", "DT", "UPPER_BOUND", "LOWER_BOUND", "INDEXOF",
              "IF", "ELSIF", "WHILE", "UNTIL", "THEN", "OF", "TO", "BY", "DO", "CASE", "FOR", "RETURN", "ELSE"}
QUOTED_CALL_RE = re.compile(r'"([A-Za-z_][\w ]*)"(?=\s*\()')


def code_of(lines):
    """Comments and strings blanked (strip_code), but a call to an SCL block by its quoted name ("FC_Log"(...))
    kept, as QC__FC_Log(...): strip_code blanks text in double quotes, and the call must still be seen."""
    return strip_code([QUOTED_CALL_RE.sub(lambda m: "QC__" + m.group(1).replace(" ", "_"), ln) for ln in lines])


def outside_calls(text):
    """Names of calls in the text other than standard operators, conversions, functions and keywords."""
    out = []
    for m in CALL_RE.finditer(text):
        name = m.group(1).upper()
        if "." not in name and (name in PURE_CALLS or "_TO_" in name or name.startswith("TO_")):
            continue
        out.append(m.group(1))
    return out


def single_call(rhs):
    """True if the whole expression is one call: name(...) with nothing before or after it (rhs holds one line)."""
    m = re.match(r"\s*[A-Za-z_][\w.]*\s*\(", rhs)
    if not m:
        return False
    depth = 0
    for i, c in enumerate(rhs[m.end() - 1:], start=m.end() - 1):
        depth += {"(": 1, ")": -1}.get(c, 0)
        if depth == 0:
            return not rhs[i + 1:].strip().rstrip(";").strip()
    return True   # the call goes on past the end of the line: the statement is that call


def line_assignments(ln, depth=0):
    """(position, target, right-hand side) for each statement assignment on one line of stripped ST code.

    Assignments inside parentheses are FB-call parameters (tmr(IN := x)) and are skipped, and so are those inside
    braces (attributes and template values: {ptr_type := 'Variant'}). depth is the number
    of parentheses still open from earlier lines, so the parameters of a call written over several lines are
    skipped too."""
    out = []
    for m in ASSIGN_RE.finditer(ln):
        before = ln[:m.start()]
        if depth + before.count("(") - before.count(")") > 0 or before.count("{") > before.count("}"):
            continue
        out.append((m.start(), m.group(1), m.group(2)))
    return out


def open_parens(code):
    """Parentheses still open at the start of each line of stripped code (never below zero)."""
    out, d = [], 0
    for ln in code:
        out.append(d)
        d = max(0, d + ln.count("(") - ln.count(")"))
    return out


def fixed_nonzero(r):
    """Lower-case names declared with a non-zero literal initial value in a local or constant section."""
    out = set()
    for sec in r.get("interface") or []:
        if (sec.get("section") or "").upper() in ("VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "INPUTVARS", "OUTPUTVARS"):
            continue
        for m in sec.get("members") or []:
            if m.get("name") and m.get("nonzero_init"):
                out.add(m["name"].lower())
    return out


def used_path(n, body):
    """True if the variable, or the structure member n (a.b.c), appears in the code: written with an index on any
    level (a[i].b[j].c), or through a whole structure or element that holds it (a, a[i]) being used."""
    idx = r"(?:\s*\[[^\]]*\])*"
    parts = [re.escape(x) for x in n.split(".")]
    if re.search(r"(?<![\w])#?%s(?![\w])" % (idx + r"\s*\.\s*").join(parts), body, re.I):
        return True
    return any(re.search(r"(?<![\w.])#?%s%s(?!\s*[\w.\[])" % ((idx + r"\s*\.\s*").join(parts[:k]), idx), body, re.I)
               for k in range(1, len(parts)))


INOUT_SECTIONS = ("VAR_IN_OUT", "INOUT", "INOUTVARS")
GLOBAL_SECTIONS = ("VAR_GLOBAL", "VAR_EXTERNAL", "EXTERNALVARS", "GLOBAL")
REACH_DEPTH = 4


# a reference by path: a name with its member accesses (cfg.gStop, THIS^.Lamp, p^.x, #x); an index ends the path
REF_RE = re.compile(r"(?<![\w.#\"'%:])(THIS\^|SUPER\^|#?[A-Za-z_]\w*(?::(?:\d+|[IOCS])(?=[:.\[]))*)"
                    r"((?:\s*\^?\s*\.\s*(?:[A-Za-z_]\w*|%[XBWDL]?\d+|\d+))*)(?=(\s*\()?)", re.I)
CTRL_RE = re.compile(r"\b(IF|ELSIF|ELSE|CASE|FOR|WHILE|REPEAT|END_IF|END_CASE|END_FOR|END_WHILE|END_REPEAT|RETURN|EXIT|"
                     r"JMP|GOTO)\b", re.I)
SET_RESET_RE = re.compile(r"(?:(?:\A|(?<=;)|(?<=\bTHEN)|(?<=\bELSE)|(?<=\bDO))\s*|(?<=\n)[^\S\n]*)"
                          r"(#?[A-Za-z_][\w.]*)\s*(S=|R=|REF=)", re.I)
# Operand roles of the Logix instructions modelled here, one letter per operand: s a source (read), d a destination
# (written), m read and written (counts as a read), p a destination written in part (neither a read nor a whole
# write), n not a data operand (a routine, label, class or attribute name, a preset shown in the rung). An operand
# past the end of the roles, or of an instruction not listed, has a role that is not known.
LOGIX_ROLES = {
    "XIC": "s", "XIO": "s", "ONS": "m", "OSR": "md", "OSF": "md", "OTE": "d", "OTL": "d", "OTU": "d",
    "MOV": "sd", "MVM": "ssd", "COP": "sds", "CPS": "sds", "FLL": "sds", "CLR": "d", "SWPB": "snd",
    "ADD": "ssd", "SUB": "ssd", "MUL": "ssd", "DIV": "ssd", "MOD": "ssd", "XPY": "ssd",
    "AND": "ssd", "OR": "ssd", "XOR": "ssd", "NOT": "sd", "NEG": "sd", "ABS": "sd", "SQR": "sd", "SQRT": "sd",
    "TRN": "sd", "TOD": "sd", "FRD": "sd", "CPT": "ds",
    "EQU": "ss", "NEQ": "ss", "LES": "ss", "LEQ": "ss", "GRT": "ss", "GEQ": "ss", "LIM": "sss", "MEQ": "sss", "CMP": "s",
    "BTD": "sspss", "TON": "mnn", "TOF": "mnn", "RTO": "mnn", "CTU": "mnn", "CTD": "mnn", "RES": "d", "MSG": "m",
    "TONR": "m", "TOFR": "m", "RTOR": "m", "CTUD": "m",
    "GSV": "nnnd", "SSV": "nnns", "SIZE": "ssd", "JMP": "n", "LBL": "n", "SFR": "nn", "SFP": "nn",
    "AFI": "", "NOP": "", "TND": "", "MCR": "", "UID": "", "UIE": "", "EOT": "s",
}


def balanced_args(text, start):
    """(end offset of the matching ')', [(offset, operand text)]) for the call whose '(' is at text[start]."""
    depth, args, last = 0, [], start + 1
    for i in range(start, len(text)):
        c = text[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
            if depth == 0:
                args.append((last, text[last:i]))
                return i, args
        elif c == "," and depth == 1:
            args.append((last, text[last:i]))
            last = i + 1
    return len(text), args + [(last, text[last:])]


def statement_level(code, pos):
    """True if the call at pos starts a statement (an instruction call), not a function in an expression."""
    before = code[:pos].rstrip()
    return not before or before[-1] in ";:" or re.search(r"\b(THEN|ELSE|DO|REPEAT)$", before, re.I) is not None


def occurrences(code, rockwell=False, rll=False, aois=None):
    """The events of one body in order, each (position, order, kind, value): kw (control keyword), call
    (name, operand text), read / write / cwrite (a path), unknown ((path, why)). An occurrence is a read only where it
    is known to be a source: a right-hand side, a condition, an input operand by the instruction's signature, an
    input or in-out binding. A destination operand, an output binding (=>) or an S= / R= target is a write
    (cwrite: one that need not run); an operand whose role is not known is unknown."""
    aois, events, role_at, skip = aois or {}, [], {}, []

    def operand(off, text, role, why):
        """Mark one operand: a source stays a read; a destination's own path is written (names in its index stay
        reads); a non-data operand is skipped; an operand whose role is not known is unknown."""
        if role in "sm":
            return
        if role == "n":
            skip.append((off, off + len(text)))
            return
        chain = REF_RE.match(text, len(text) - len(text.lstrip()))
        if role == "?" or not chain or not re.fullmatch(r"\s*(\[[^\]]*\]\s*(\.\s*\w+\s*)*)*", text[chain.end():]):
            for x in REF_RE.finditer(text):
                role_at[off + x.start()] = ("unknown", why if role == "?" else
                                            "a destination of %s is an expression that was not read" % why.split()[0])
            return
        role_at[off + chain.start()] = ("write" if role == "d" and not rll else "cwrite", None)

    def instruction(name, start, popen, operands):
        up = name.upper()
        roles = LOGIX_ROLES.get(up)
        if up in aois:      # the instance tag, then the required parameters in order
            roles = "m" + "".join({"Input": "s", "Output": "d", "InOut": "m"}.get(u, "?") for u in aois[up])
        if up == "JSR" and len(operands) >= 2 and operands[1][1].strip().isdigit():
            k = int(operands[1][1].strip())
            roles = "nn" + "s" * k + "d" * max(0, len(operands) - 2 - k)
        if up == "RET":
            roles = "s" * len(operands)
        why = "%s is an instruction whose operand roles are not modelled" % name if roles is None else \
            "%s has more operands than its modelled roles" % name
        for k, (off, text) in enumerate(operands):
            role = (roles or "")[k] if roles is not None and k < len(roles) else "?"
            if up == "OTE" and rll:
                m = REF_RE.match(text, len(text) - len(text.lstrip()))
                if m:
                    role_at[off + m.start()] = ("write", None)
                continue
            operand(off, text, role, why)

    if rll:
        pos = 0
        while True:
            m = re.compile(r"([A-Za-z_]\w*)\s*\(").search(code, pos)
            if not m:
                break
            end, operands = balanced_args(code, m.end() - 1)
            if m.group(1).upper() in ("JSR", "SFR", "SFP"):
                events.append((m.start(), 1, "call", (m.group(1), code[m.end():end])))
            instruction(m.group(1), m.start(), m.end() - 1, operands)
            pos = end + 1       # an expression operand (CPT) is a source, functions in it included
        for x in REF_RE.finditer(code):
            if x.group(3) or any(a <= x.start() < b for a, b in skip):
                continue
            kind, why = role_at.get(x.start(), ("read", None))
            path = path_of(x.group(1) + x.group(2))
            events.append((x.start(), 1, kind, (path, why) if kind == "unknown" else path))
        return events

    lines = code.split("\n")
    parens, off, lhs = open_parens(lines), 0, []
    for k, ln in enumerate(lines):
        for pos, t, _ in line_assignments(ln, parens[k]):
            start = off + pos
            eq = code.find(":=", start)
            end = code.find(";", eq)
            lhs.append((start, eq))
            events.append((end if end >= 0 else len(code), 2, "write", path_of(t)))
        off += len(ln) + 1
    for m in SET_RESET_RE.finditer(code):
        lhs.append((m.start(1), m.end(2)))
        if m.group(2).upper() != "REF=":
            events.append((m.start(1), 2, "cwrite", path_of(m.group(1))))
    for m in CTRL_RE.finditer(code):
        events.append((m.start(), 0, "kw", m.group(1).upper()))
    for m in CALL_RE.finditer(code):
        name, popen = m.group(1), m.end() - 1
        end, operands = balanced_args(code, popen)
        if name in outside_calls(m.group(0)):
            events.append((m.start(), 1, "call", (name, code[m.end():m.end() + 80])))
        if rockwell and name.upper() not in KEYWORDS and (statement_level(code, m.start()) or name.upper() in aois):
            instruction(name, m.start(), popen, operands)
            continue
        for aoff, text in operands:     # named bindings: x := source, y => written when the call runs
            ob = re.match(r"\s*(?:NOT\s+)?[A-Za-z_]\w*\s*=>\s*", text, re.I)
            if ob:
                chain = REF_RE.match(text, ob.end())
                if chain:
                    events.append((end, 2, "write", path_of(chain.group(1) + chain.group(2))))
                    skip.append((aoff + chain.start(), aoff + chain.end()))
    for x in REF_RE.finditer(code):
        if x.group(3) or x.group(1).upper() in KEYWORDS or any(a <= x.start() < b for a, b in lhs + skip) \
                or re.match(r"\s*(:=|=>|[SR]=|REF=)", code[x.end():]):
            continue
        kind, why = role_at.get(x.start(), ("read", None))
        path = path_of(x.group(1) + x.group(2))
        events.append((x.start(), 1, kind, (path, why) if kind == "unknown" else path))
    return events


def first_value_seen(events, tpath, mapped, on_call=None):
    """Follow the events in order: ("yes", None) when the target's first value is read (a read of its path, or of a
    part or a parent of it, not after an unconditional write in the same block), ("kill", None) when it is written
    unconditionally first, ("open", why) when an occurrence's role is not known or a callee's reach is open, else
    ("no", None). A write in a WHILE or FOR body, or in one branch, covers reads later in that body or branch only;
    a REPEAT body runs at least once, so its write covers what follows it."""
    def overlap(p):
        return bool(p) and (tpath[:len(p)] == p or p[:len(tpath)] == tpath)

    def covers(p):
        return bool(p) and tpath[:len(p)] == p

    verdict, frames, left = ("no", None), [], False

    def killed():
        return any(f[1] for f in frames)

    def write():
        if left:
            return None
        if not frames:
            return ("kill", None) if verdict[0] == "no" else verdict
        if frames[-1][0] != "CASE":
            frames[-1][1] = True
        return None

    for pos, _, kind, val in sorted(events, key=lambda e: (e[0], e[1])):
        if kind == "kw":
            if val in ("RETURN", "EXIT", "JMP", "GOTO"):
                if not frames and val == "RETURN":
                    return verdict
                left = True
            elif val in ("ELSIF", "ELSE"):
                if frames and frames[-1][0] in ("IF", "CASE"):
                    frames[-1][1] = False
            elif val.startswith("END_"):
                if frames:
                    f = frames.pop()
                    if f[0] == "REPEAT" and f[1]:
                        r = write()
                        if r:
                            return r
            else:
                frames.append([val, False])
        elif kind == "read":
            if overlap(mapped(val)) and not killed():
                return "yes", None
        elif kind == "unknown":
            if overlap(mapped(val[0])) and not killed() and verdict[0] == "no":
                verdict = ("open", val[1])
        elif kind == "write":
            if covers(mapped(val)):
                r = write()
                if r:
                    return r
        elif kind == "call" and on_call is not None and not killed():
            v = on_call(val)
            if v[0] == "yes":
                return v
            if v[0] == "open":
                verdict = v
            if v[0] == "kill":
                r = write()
                if r:
                    return r
    return verdict


def path_of(text):
    """['this^', 'lamp'] for 'THIS^.Lamp', ['cfg', 'gstop'] for 'cfg . gStop', ['x'] for '#x' or 'x[i]'."""
    text = re.sub(r"\s+", "", re.sub(r"\[[^\]]*\]", "", text)).lower()
    this = re.match(r"(this|super)\^\.?", text)
    rest = [p for p in text[this.end() if this else 0:].replace("^.", ".").rstrip("^").split(".") if p]
    return ([this.group(1) + "^"] if this else []) + rest


class Reach:
    """What a called block can reach, from the bodies in the project. A callee whose body is not in the project (a
    library, system or vendor function or block, known by name or not) reads only what it is passed. A callee whose
    body is in the project makes the first value observable only if that body, or a block it calls (to
    REACH_DEPTH levels), reads the variable by its full path, where it can see it, before any unconditional write
    of it; a callee that only writes it is one more overwrite. A body that is in the project but cannot be read
    as text (graphical, or a member of this block that the export does not hold) leaves the answer open."""

    def __init__(self, projects):
        self.pous, self.members, self.globals, self.located, self.excluded = {}, {}, set(), set(), {}
        self.gqual, self.aois, self.types, self.setters = set(), {}, set(), {}
        self.rockwell = False
        for pr in projects:
            self.rockwell = self.rockwell or (pr.get("format") or "").startswith("rockwell")
            for t in pr.get("tags") or []:
                if t.get("name"):
                    parts = t["name"].split(".")
                    self.globals.add(parts[-1].lower())
                    if len(parts) > 1:
                        self.gqual.add(parts[-2].strip('"').lower())    # GVL_Main.gStop: the list's name
                    if t.get("address"):
                        self.located.add(parts[-1].lower())
            for a in pr.get("aois") or []:
                if a.get("name"):   # the usage of each parameter an ST call passes: the required ones, in order
                    self.aois[a["name"].upper()] = [x.get("usage") for x in a.get("parameters") or []
                                                    if x.get("required") and x.get("name") not in ("EnableIn", "EnableOut")]
            for d in pr.get("data_types") or []:
                if d.get("name"):
                    self.types.add(d["name"].strip('"').lower())
            for x in pr.get("excluded_safety") or []:
                if x.get("name"):
                    self.excluded[x["name"].strip('"').upper()] = x.get("reason") or "suspected safety logic"
            for r in pr.get("routines") or []:
                if (r.get("kind") or "").lower() == "interface" or not r.get("name"):
                    continue
                name = r["name"].strip('"').upper()
                pid = (r.get("id") or "").split(".")
                if (r.get("kind") or "").lower() == "property" and len(pid) == 3 and pid[2].upper() == "SET":
                    self.setters[(pid[0].strip('"').upper(), pid[1].upper())] = r    # FB_Heater.fValue.Set
                if r.get("program"):
                    self.members[(r["program"].strip('"').upper(), name.split(".")[0])] = r
                else:
                    self.pous.setdefault(name, r)
                    if "." in name:     # ACTION FB_T.Show in ST source: a member of FB_T
                        self.members.setdefault(tuple(name.split(".", 1)), r)

    @staticmethod
    def body(r):
        if r.get("lines"):
            return "\n".join(l.get("text") or "" for l in r["lines"])
        if r.get("rungs"):
            return "\n".join(x.get("text") or "" for x in r["rungs"])
        return None

    def resolve(self, call, args, types, owner, rockwell):
        """(routine or None, is a member of owner, why open or None) for one call."""
        this = re.match(r"(THIS|SUPER)\^\.", call, re.I)
        nm = re.sub(r"^(THIS|SUPER)\^\.", "", call, flags=re.I).strip('"').lstrip("#")
        if nm.startswith("QC__"):       # "FC_Log"(...) in SCL, kept by code_of
            nm = call = nm[4:]
        parts = nm.split(".")
        if rockwell and nm.upper() in ("SFR", "SFP"):     # resets or pauses a chart: runs none of its logic here
            return None, False, None
        if rockwell and nm.upper() == "JSR":
            target = re.match(r"\s*([A-Za-z_]\w*)", args or "")
            r = target and self.members.get((owner, target.group(1).upper()))
            return (r, True, None) if r else (None, False, "%s(%s) runs a routine that is not in the files given" % (
                nm, target.group(1) if target else "?"))
        if this:
            r = self.members.get((owner, parts[0].upper()))
            return (r, True, None) if r else (None, True, "%s is a member of this block whose body is not in the "
                                                          "files given" % call)
        base = parts[0].lower()
        if len(parts) >= 2 and base in types:
            t = base_type(types[base][0]).strip('"').upper()
            r = self.members.get((t, parts[1].upper()))
            if r:
                return r, False, None
            if t in self.pous:
                return None, False, "%s is not in %s as given (it may be inherited)" % (call, t)
            return None, False, None
        if len(parts) == 1 and base in types:
            return self.pous.get(base_type(types[base][0]).strip('"').upper()), False, None
        r = self.members.get((owner, parts[0].upper()))
        if r:
            return r, True, None
        if nm.upper() in self.excluded:
            return None, False, "%s is excluded as suspected safety logic: %s; its body was not read" % (
                nm, self.excluded[nm.upper()])
        return self.pous.get(nm.upper()), False, None

    def reads_globals(self, r, text, cvars):
        """True if the body reads a variable it does not declare that may be a global (an in-out may stand for it)."""
        if re.search(r'"[^"\n]+"(?!\s*\()', dm.strip_st(self.body(r) or "", True)):
            return True     # an SCL "PLC tag" or "DB".member
        code = "\n".join(code_of(text.splitlines()))
        for m in REF_RE.finditer(code):
            f = m.group(1).lower()
            if m.group(3) or f.startswith("#") or f.upper() in KEYWORDS or f in cvars or f.endswith("^"):
                continue
            if code[m.end():m.end() + 1] == "#" or re.match(r"\s*:=", code[m.end():]):
                continue
            if f in self.globals or (not self.rockwell and f.upper() not in self.pous and f not in self.types
                                     and not (m.group(2) and f in self.gqual) and f.upper() not in PURE_CALLS):
                return True
        return False

    def reads(self, r, n, cls, owner, member, rockwell, depth=0, seen=None, own_body=False):
        """"yes", "no", "kill" (it writes n unconditionally before any read) or "open" (with why): does the body of
        r, or what it calls, read n (a path: cfg.gStop) before writing it?"""
        seen = seen if seen is not None else set()
        if (id(r), member) in seen:     # the same body reached as a member of this block and from elsewhere
            return "no", None
        seen.add((id(r), member))
        text = self.body(r)
        if text is None:
            return "open", "the body of %s is not text (graphical) and was not read" % r.get("name")
        cvars = var_types(r)
        if cls == "inout" and not member and self.reads_globals(r, text, cvars):
            return "open", "%s reads global variables, and {target} may stand for one of them" % r.get("name")
        tpath = path_of(n)
        # the block whose members it sees: its program, or FB_T for an action FB_T.Show written in ST source
        cowner = (r.get("program") or (r.get("name") or "").split(".")[0]).strip('"').upper()

        def mapped(path):
            """The path in the caller's names, or None if it is not one of the caller's variables."""
            f = path[0]
            if f in ("this^", "super^"):
                return path[1:] if member else None
            if f.startswith("#"):
                return [f[1:]] + path[1:] if member else None
            # a name the callee declares is its own (VAR_EXTERNAL names the global); in the body of the target's own
            # block (fbHeater() for fbHeater.fSpeed) its variables are the target's members
            if f in cvars and not own_body and cvars[f][1].upper() not in GLOBAL_SECTIONS:
                return None
            if len(path) > 1 and f.upper() == owner and (member or cls == "own"):
                return path[1:]
            if len(path) > 1 and f in self.gqual and cls == "global":
                return path[1:]
            return path if (member or cls == "global") else None

        def on_call(val):
            if depth >= REACH_DEPTH:
                return "open", "the calls go more than %d levels deep" % REACH_DEPTH
            c, cm, why = self.resolve(val[0], val[1], dict(cvars), cowner, rockwell)
            if c is None:
                return ("open", why) if (why and cm and member) else ("no", None)
            return self.reads(c, n, cls, owner, member and cm and cowner == owner, rockwell, depth + 1, seen)

        rll = not r.get("lines")
        code = text if rll else "\n".join(code_of(text.splitlines()))
        return first_value_seen(occurrences(code, rockwell, rll, self.aois), tpath, mapped, on_call)


def lint_st(r, extra_types, stateful_fbs=(), extra_fixed=(), fmt="", reach=None, parent_vars=None, family=""):
    """family: the code of the whole POU (body, methods, actions, transitions, property accessors), so that a
    POU variable called, used or cleared in another part of the same POU is not reported."""
    out = []
    rid = r.get("id") or r.get("name")
    lines = r.get("lines") or []
    code = strip_code([l.get("text") or "" for l in lines])
    qcode = code_of([l.get("text") or "" for l in lines])   # the same, with quoted SCL calls kept (calls only)
    nums = [l.get("number") for l in lines]
    types = dict(extra_types)
    own_vars = var_types(r)
    types.update(own_vars)
    body = "\n".join(code)
    siemens = (r.get("language") == "SCL")
    # A method's, action's or accessor's own variables are local to it: the rest of the POU cannot use, call or
    # clear them, so the family code only counts for names the POU itself declares (a real run over TwinCAT
    # projects found method locals hidden by a same-named local in a sibling method).
    own = set(own_vars) if r.get("program") else set()

    def fam(n):
        return "" if n in own else family

    def loc(i):
        return "%s line %s" % (rid, nums[i])

    def clean(name):
        return name.lstrip("#").strip('"').lower()

    in_function = (r.get("kind") or "").lower() in ("function", "method", "property")
    own_name = clean((r.get("name") or "").split(".")[-1])

    def private(n):
        """Only this block can read it, so no call can: a temp, a function's own local or its return value."""
        sec = (own_vars.get(n.split(".")[0]) or ("", ""))[1].upper()
        return sec in ("VAR_TEMP", "TEMP", "TEMPVARS") or n == own_name or \
            (in_function and sec not in ("", "VAR_IN_OUT", "INOUT", "INOUTVARS", "VAR_EXTERNAL", "EXTERNALVARS"))

    stateful = {n for n, (t, _) in types.items() if base_type(t) in STATEFUL_FB}
    user_stateful = {n for n, (t, _) in types.items() if base_type(t) in stateful_fbs}
    reals = {n for n, (t, _) in types.items() if base_type(t) in REAL_TYPES}

    # nesting of IF / CASE for conditional FB calls. Each call records its path: (block id, branch) per level.
    stack, blocks, nblock = [], {}, [0]
    calls, user_calls = {}, {}
    for i, ln in enumerate(code):
        for m in re.finditer(r"\b(IF|CASE|END_IF|END_CASE|ELSIF|ELSE)\b|(#?[A-Za-z_]\w*)\s*\(", ln, re.I):
            kw = (m.group(1) or "").upper()
            if kw in ("IF", "CASE"):
                nblock[0] += 1
                blocks[nblock[0]] = {"kind": kw, "branches": 1, "else": False, "parent": tuple(stack)}
                stack.append((nblock[0], 0))
            elif kw in ("END_IF", "END_CASE"):
                if stack:
                    stack.pop()
            elif kw in ("ELSIF", "ELSE"):
                if stack and blocks[stack[-1][0]]["kind"] == "IF":
                    b = blocks[stack[-1][0]]
                    b["branches"] += 1
                    b["else"] = b["else"] or kw == "ELSE"
                    stack[-1] = (stack[-1][0], b["branches"] - 1)
                elif stack and kw == "ELSE":
                    blocks[stack[-1][0]]["else"] = True
            elif m.group(2):
                n = clean(m.group(2))
                if n in user_stateful:
                    user_calls.setdefault(n, []).append((i, tuple(stack), m.group(2)))
                if n in stateful:
                    calls.setdefault(n, []).append((i, tuple(stack), m.group(2)))

    def every_scan(paths, prefix=()):
        """True if some call runs on every scan: unconditional, or in every branch of an IF with ELSE."""
        if prefix in paths:
            return True
        for bid, b in blocks.items():
            if b["parent"] == prefix and b["kind"] == "IF" and b["else"]:
                if all(every_scan(paths, prefix + ((bid, k),)) for k in range(b["branches"])):
                    return True
        return False

    def exclusive(p, q):
        for a, b in zip(p, q):
            if a != b:
                return a[0] == b[0]
        return False

    for n, cs in user_calls.items():
        if every_scan({p for _, p, _ in cs}):
            continue
        for i, p, disp in cs:
            if p:
                out.append(finding("user_fb_call_conditional", "medium", loc(i),
                                   "%s (%s) is called inside %s." % (disp, types[n][0], blocks[p[-1][0]]["kind"])))
    for n, cs in calls.items():
        if not every_scan({p for _, p, _ in cs}):
            for i, p, disp in cs:
                if p:
                    out.append(finding("fb_call_conditional", "high", loc(i), "%s (%s) is called inside %s." % (
                        disp, base_type(types[n][0]), blocks[p[-1][0]]["kind"])))
        if any(not exclusive(cs[a][1], cs[b][1]) for a in range(len(cs)) for b in range(a + 1, len(cs))):
            out.append(finding("fb_called_twice", "medium", loc(cs[1][0]),
                               "%s is called on lines %s." % (n, ", ".join(str(nums[i]) for i, _, _ in cs))))
    for n in [x for x in types if x in stateful]:   # in the order declared
        if n not in calls and re.search(r"(?<![\w.])#?%s\s*\.\s*(Q|ET|CV|QU|QD)\b" % re.escape(n), body, re.I) and \
                not re.search(r"(?<![\w.])#?%s\s*\(" % re.escape(n), fam(n), re.I):
            i = next(j for j, ln in enumerate(code) if re.search(r"(?<![\w.])#?%s\s*\." % re.escape(n), ln, re.I))
            out.append(finding("fb_never_called", "high", loc(i), "%s outputs are read but %s is never called." % (n, n)))

    parens = open_parens(code)
    written = {clean(t) for k, ln in enumerate(code) for _, t, _ in line_assignments(ln, parens[k])}
    fixed = fixed_nonzero(r).union(extra_fixed).difference(written)
    for i, ln in enumerate(code):
        for m in re.finditer(r"(#?[\w.]+|\d+\.\d+)\s*(=|<>)\s*(#?[\w.]+|\d+\.\d+)", ln):
            if ln[max(0, m.start() - 1):m.start() + 1].endswith(":") or ln[m.end(1):m.end(1) + 3].lstrip().startswith(":="):
                continue
            a, b = clean(m.group(1)), clean(m.group(3))
            if a in reals or b in reals or re.fullmatch(r"\d+\.\d+", a) or re.fullmatch(r"\d+\.\d+", b):
                out.append(finding("real_equality", "medium", loc(i), "%s %s %s" % (m.group(1), m.group(2), m.group(3))))
        for m in re.finditer(r"(?:/|\bMOD\b)\s*(#?[A-Za-z_][\w.]*)", ln, re.I):
            d = clean(m.group(1))
            if d.upper() in KEYWORDS or d in fixed:
                continue
            guard = re.compile(r"(?<![\w.])#?%s\s*(<>|>|<|=)\s*0(?![.\d])|\b0\s*(<>|<|>)\s*#?%s(?![\w.])" % (
                re.escape(d), re.escape(d)), re.I)
            if not guard.search(body):
                out.append(finding("division_unguarded", "medium", loc(i), "Divides by %s." % m.group(1)))
        if re.search(r"^\s*(WHILE|REPEAT)\b", ln, re.I):
            out.append(finding("loop_scan_risk", "medium", loc(i), ln.strip()))
        if re.search(r"\b(IF|ELSIF|WHILE)\s+(TRUE|FALSE)\s+(THEN|DO)\b", ln, re.I):
            out.append(finding("constant_condition", "medium", loc(i), ln.strip()))
        sm = re.match(r"^\s*(#?[\w.\[\]]+)\s*:=\s*(#?[\w.\[\]]+)\s*;\s*$", ln)
        if sm and clean(sm.group(1)) == clean(sm.group(2)):
            out.append(finding("self_assignment", "low", loc(i), ln.strip()))

    # top-level assignments overwritten later with no read in between; BOOLs only ever set TRUE
    def name_re(n):
        return re.compile(r"(?<![\w.])#?%s(?![\w])" % re.escape(n), re.I)

    rockwell = fmt.startswith("rockwell")
    reach = reach or Reach([])
    owner = (r.get("program") or r.get("name") or "").strip('"').upper()
    parent_vars = parent_vars or {}

    def target_class(n):
        root = n.split(".")[0]
        sec = (own_vars.get(root) or ("", ""))[1].upper() if root in own_vars else None
        if sec is None:
            return "own" if root in parent_vars else "global"
        if sec in INOUT_SECTIONS:
            return "inout"
        if sec in GLOBAL_SECTIONS:
            return "global"
        return "own"

    def call_may_read(n, text):
        """("yes" / "open" / "no", why): may a call in the text read n although n is not passed to it (a call that
        is passed n, or a pointer or reference to it, reads it anyway; that is checked by name). Decided by what
        each callee can reach (Reach), never by its name."""
        root, rest = n.split(".")[0], n.split(".")[1:]
        verdict, absent = ("no", None), []
        if rest and root in types:      # a call of the instance whose member it is: fbHeater.fSpeed ... fbHeater()
            for m in CALL_RE.finditer(text):
                parts = clean(m.group(1)).split(".")
                if parts[0] != root or m.group(1) not in outside_calls(m.group(0)):
                    continue
                c, _, why = reach.resolve(m.group(1), text[m.end():m.end() + 80], types, owner, rockwell)
                if c is None:   # a block whose body is not in the files reads its inputs when called
                    return "yes", None, []
                tname = base_type(types[root][0]).strip('"').upper()
                # fbHeater.fValue := 30 with fValue a property: the setter stores it in the block's own variables
                setter = reach.setters.get((tname, rest[0].upper()))
                stored = [rest]
                if setter is not None:
                    svars = var_types(setter)
                    stored = [e[3] for e in occurrences("\n".join(code_of(Reach.body(setter).splitlines())))
                              if e[2] in ("write", "cwrite") and e[3] and e[3][0] not in svars and e[3][0] != rest[0]]
                    if not stored:
                        verdict = ("open", "%s.%s is a property whose setter stores no variable of %s that was "
                                           "read" % (root, rest[0], tname))
                for path in stored:
                    v = reach.reads(c, ".".join(path), "own", tname, True, rockwell, own_body=len(parts) == 1)
                    if v[0] == "yes":
                        return v[0], v[1], []
                    if v[0] == "open":
                        verdict = v
        if private(n):
            return verdict[0], verdict[1], []
        cls = target_class(n)
        for m in CALL_RE.finditer(text):
            name = m.group(1)
            if name not in outside_calls(m.group(0)):
                continue
            if rockwell and name.upper() in ("SFR", "SFP"):     # resets or pauses a chart; runs none of its logic
                continue
            c, member, why = reach.resolve(name, text[m.end():m.end() + 80], types, owner, rockwell)
            if c is None:
                shown_name = name[4:] if name.startswith("QC__") else name
                if why:
                    verdict = ("open", why)
                elif rockwell and shown_name.upper() in reach.aois:
                    if (shown_name, "aoi") not in absent:
                        absent.append((shown_name, "aoi"))
                elif shown_name not in absent:
                    absent.append(shown_name)
                continue
            v = reach.reads(c, n, cls, owner, member, rockwell)
            if v[0] == "yes":
                return v[0], v[1], absent
            if v[0] == "open":
                verdict = v
            if v[0] == "kill":      # the callee overwrites it: no later call can see the first value
                break
        return verdict[0], verdict[1], absent

    # pointers and references to a variable (p := ADR(x), p := REF(x), r REF= x): passing p passes x
    aliases = {}
    for m in re.finditer(r"(#?[A-Za-z_][\w.]*)\s*(?::=\s*(?:ADR|REF|__QWORD_ADR)\s*\(\s*|REF=\s*)#?([A-Za-z_]\w*)", body, re.I):
        aliases.setdefault(clean(m.group(2)), set()).add(clean(m.group(1)))
    located = {m["name"].lower() for sec in r.get("interface") or [] for m in sec.get("members") or []
               if m.get("name") and m.get("address")} | reach.located

    depth_n, top_assign, assigns, shown, first_line = 0, {}, {}, {}, {}
    for i, ln in enumerate(qcode):
        events = [(m.start(), "kw", m.group(1)) for m in re.finditer(
            r"\b(IF|CASE|FOR|WHILE|REPEAT|END_IF|END_CASE|END_FOR|END_WHILE|END_REPEAT)\b", ln, re.I)]
        events += [(pos, "as", (t, rhs)) for pos, t, rhs in line_assignments(ln, parens[i])]
        for pos, kind, val in sorted(events, key=lambda e: e[0]):
            if kind == "kw":
                depth_n += -1 if val.upper().startswith("END_") else 1
                depth_n = max(depth_n, 0)
                continue
            target, rhs = val
            n = clean(target)
            semi = ln.find(";", pos)
            stmt_end = semi + 1 if semi >= 0 else len(ln)
            shown.setdefault(n, target.lstrip("#"))
            first_line.setdefault(n, i)
            assigns.setdefault(n, []).append(rhs.strip().rstrip(";").strip().upper())
            if depth_n == 0 and n in top_assign:
                prev, prev_end, first_rhs = top_assign[n]
                # exactly what runs between the end of the first write and the start of the second
                if prev == i:
                    between = ln[prev_end:pos]
                else:
                    between = "\n".join([qcode[prev][prev_end:]] + qcode[prev + 1:i] + [ln[:pos]])
                # a RETURN or a jump between (in any branch): on that path the first value is what the caller sees
                leaves = LEAVE_RE.search(between)
                # a read of it, of a part or of the whole word or structure (#Status between two writes of
                # #Status.%X3), by position: a destination operand or an output binding between is not a read
                seen_between = first_value_seen(occurrences(between + "\n" + rhs, rockwell, False, reach.aois),
                                                path_of(n), lambda p: [p[0].lstrip("#")] + p[1:] if p[0] not in (
                                                    "this^", "super^") else p[1:])
                # exclusive paths between, or a call that may read it, keep the first value in use
                block = BRANCH_RE.search(between)
                called, open_why, absent = call_may_read(n, between + "\n" + rhs)
                via_alias = any(name_re(p).search(between + "\n" + rhs) for p in aliases.get(n.split(".")[0], ()))
                # the first write keeps a call's result: often the call runs for its effect and the result (an error
                # code) is thrown away on purpose, but it may be a guard's answer. Reported at medium, saying so.
                # (only for a declared value that is not a BOOL, an output or an in-out, and only when the whole
                # first value is that one call: a stop or an output overwritten is high whatever its first value)
                ttype, tsec = types.get(n.split(".")[0], ("", ""))
                kept_result = bool(single_call(first_rhs) and outside_calls(first_rhs[:first_rhs.find("(") + 1])
                                   and ttype and "." not in n and base_type(ttype) != "BOOL"
                                   and n.split(".")[0] not in located
                                   and tsec.upper() not in ("VAR_OUTPUT", "OUTPUT", "OUTPUTVARS", "VAR_IN_OUT",
                                                            "INOUT", "INOUTVARS"))
                if called != "yes" and seen_between[0] == "open":
                    called, open_why = "open", seen_between[1]
                if called == "open":
                    kept_result = False
                if not leaves and seen_between[0] != "yes" and not block and called != "yes" and not via_alias and \
                        not name_re(n).search(first_rhs):
                    detail = "%s is assigned on line %s and again on line %s." % (target, nums[prev], nums[i])
                    if kept_result:
                        detail += " The first value is the result of a call: if the call runs only for its effect, " \
                                  "this is harmless; if the result matters, it is lost."
                    aois = [x[0] for x in absent if isinstance(x, tuple)]
                    absent = [x for x in absent if not isinstance(x, tuple)]
                    if absent:
                        detail += " %s between them %s no body in the files given, so %s taken to read only what " \
                                  "%s passed." % (", ".join(absent[:3]) + (" …" if len(absent) > 3 else ""),
                                                  "has" if len(absent) == 1 else "have",
                                                  "it was" if len(absent) == 1 else "they were",
                                                  "it is" if len(absent) == 1 else "they are")
                    if aois:
                        detail += " %s between them %s, which %s only %s operands." % (
                            ", ".join(aois[:3]), "is an Add-On Instruction" if len(aois) == 1 else
                            "are Add-On Instructions", "sees" if len(aois) == 1 else "see",
                            "its" if len(aois) == 1 else "their")
                    if called == "open":
                        detail += " A call between them might read the first value; whether it does could not be " \
                                  "determined (%s)." % open_why.replace("{target}", target.lstrip("#"))
                    if not private(n):
                        detail += " The rule assumes that nothing outside the code given reads %s between the two " \
                                  "assignments (another task, possibly on another core, or an HMI)." % target.lstrip("#")
                    out.append(finding("overwritten_assignment", "medium" if kept_result else "high", loc(i), detail))
            if depth_n == 0:
                top_assign[n] = (i, stmt_end, rhs)
    for n, rhss in assigns.items():
        t = types.get(n, ("", ""))[0]
        if base_type(t) == "BOOL" and rhss and all(x == "TRUE" for x in rhss) and n not in reals:
            # first-scan flag: IF NOT init THEN init := TRUE; ... It is meant to stay set.
            if re.search(r"\bIF\s+(NOT\s+#?%s|#?%s\s*=\s*FALSE)\s+THEN\b" % (re.escape(n), re.escape(n)), body, re.I):
                continue
            if any(x.strip().upper() != "TRUE" for x in re.findall(
                    r"(?<![\w.])#?%s\s*:=\s*([^;]*)" % re.escape(n), fam(n), re.I)):
                continue   # cleared in another part of the same POU
            out.append(finding("set_never_cleared", "medium", loc(first_line[n]), "%s is only ever assigned TRUE." % shown[n]))

    # CASE without ELSE, empty branches
    for i, ln in enumerate(code):
        if re.search(r"^\s*CASE\b", ln, re.I):
            depth_c, has_else = 0, False
            for j in range(i, len(code)):
                for m in re.finditer(r"\b(CASE|END_CASE|ELSE|IF|END_IF)\b", code[j], re.I):
                    k = m.group(1).upper()
                    if k in ("CASE", "IF"):
                        depth_c += 1
                    elif k in ("END_CASE", "END_IF"):
                        depth_c -= 1
                    elif k == "ELSE" and depth_c == 1:
                        has_else = True
                if depth_c == 0:
                    break
            if not has_else:
                out.append(finding("case_without_else", "low", loc(i), ln.strip()))
    stmt = [(i, l.strip()) for i, l in enumerate(code) if l.strip()]
    for k in range(len(stmt) - 1):
        i, a = stmt[k]
        b = stmt[k + 1][1]
        if re.search(r"\b(THEN|ELSE)\s*$", a, re.I) and re.match(r"^(END_IF|ELSE|ELSIF)\b", b, re.I):
            out.append(finding("empty_branch", "low", loc(i), "%s / %s" % (a, b)))

    # unused locals
    for n, (t, sec) in types.items():
        if n in extra_types:
            continue
        if not (sec.upper().startswith("VAR") and sec.upper() in ("VAR", "VAR_TEMP", "VAR_STAT", "LOCALVARS", "TEMPVARS")
                or sec in ("localVars", "tempVars")):
            continue
        if not used_path(n, body + "\n" + fam(n)):
            out.append(finding("unused_variable", "low", rid, "%s : %s" % (display_names(r).get(n, n), t or "?")))
    return out


# --------------------------------------------------------------------------
# Ladder
# --------------------------------------------------------------------------

LAD_RE = re.compile(r"\b(OTL|OTU|ONS|OSR|OSF|TON|TOF|RTO|RES|AFI)\b(?:\s*\(\s*([^,)\s]*)|\s+(?!EOR\b)([^\s(]+))?", re.I)
DIV_RE = re.compile(r"\bDIV\s*(?:\(\s*([^,]+?)\s*,\s*([^,]+?)\s*,|\s+(\S+)\s+(\S+)\s)", re.I)


def lint_ladder(projects):
    out = []
    uses = {}      # (instr, tag) -> [where]
    divs = []
    all_text = "\n".join(rung.get("text") or "" for pr in projects for r in pr.get("routines", []) for rung in r.get("rungs") or [])
    for pr in projects:
        # names local to a program or an AOI: the same name in two of them is two different tags
        local = {}
        for t in pr.get("tags", []):
            if (t.get("scope") or "").startswith("program:") and t.get("name"):
                local.setdefault(t["scope"][len("program:"):], set()).add(t["name"].lower())
        for a in pr.get("aois", []):
            local.setdefault("AOI:%s" % a.get("name"), set()).update(
                (x.get("name") or "").lower() for x in (a.get("local_tags") or []) + (a.get("parameters") or []))
        for r in pr.get("routines", []):
            rid = "%s/%s" % (r["program"], r["name"]) if r.get("program") else r.get("name")
            for rung in r.get("rungs") or []:
                where = "%s rung %s" % (rid, rung.get("number"))
                for m in DIV_RE.finditer(rung.get("text") or ""):
                    divisor = (m.group(2) or m.group(4) or "").strip()
                    if divisor and not re.fullmatch(r"-?[\d.]+", divisor):
                        divs.append((where, divisor))
                for m in LAD_RE.finditer(rung.get("text") or ""):
                    ins = m.group(1).upper()
                    tag = (m.group(2) if m.group(2) is not None else m.group(3)) or ""
                    if ins == "AFI":
                        out.append(finding("rung_disabled", "medium", where, rung.get("text")[:120]))
                        continue
                    if tag:
                        base = re.split(r"[.\[]", tag, 1)[0].lower()
                        key = tag.lower() if base not in local.get(r.get("program"), ()) else \
                            "%s::%s" % (r.get("program"), tag.lower())
                        uses.setdefault((ins, key), []).append((where, tag))
    def has(ins, tag):
        return (ins, tag) in uses
    for where, d in divs:
        e = re.escape(d)
        guard = re.compile(r"\b(NEQ|GRT|LES|EQU|GEQ|LEQ)\s*(\(\s*%s\s*,\s*0\s*\)|\s+%s\s+0\b|\(\s*0\s*,\s*%s\s*\)|\s+0\s+%s\b)" % (e, e, e, e), re.I)
        if not guard.search(all_text):
            out.append(finding("ladder_division_unguarded", "medium", where, "DIV by %s." % d))
    for (ins, tag), ws in sorted(uses.items()):
        disp = ws[0][1]
        if ins == "OTL" and not has("OTU", tag):
            out.append(finding("latch_never_unlatched", "medium", ws[0][0], "%s is latched in %s and never unlatched." % (
                disp, ", ".join(w for w, _ in ws))))
        if ins in ("ONS", "OSR", "OSF"):
            all_ws = [w for k in ("ONS", "OSR", "OSF") for w, _ in uses.get((k, tag), [])]
            if len(all_ws) > 1 and ins == min(k for k in ("ONS", "OSR", "OSF") if (k, tag) in uses):
                out.append(finding("oneshot_storage_shared", "high", all_ws[1], "%s is the storage bit in %s." % (disp, ", ".join(all_ws))))
        if ins in ("TON", "TOF", "RTO"):
            all_ws = [w for k in ("TON", "TOF", "RTO") for w, _ in uses.get((k, tag), [])]
            if len(all_ws) > 1 and ins == min(k for k in ("TON", "TOF", "RTO") if (k, tag) in uses):
                out.append(finding("timer_shared", "high", all_ws[1], "%s is used in %s." % (disp, ", ".join(all_ws))))
        if ins == "RTO" and not has("RES", tag):
            out.append(finding("rto_without_reset", "medium", ws[0][0], "%s has no RES." % disp))
    return out


# --------------------------------------------------------------------------
# Graphical networks (exact graph read from LD/FBD/CFC/SFC/GRAPH exports)
# --------------------------------------------------------------------------

STEP_KINDS = ("step", "macro_step")


def lint_chart(where, net):
    out = []
    nodes = {n["id"]: n for n in net.get("nodes") or []}
    steps = [n for n in nodes.values() if n["kind"] in STEP_KINDS]
    if not steps:
        return out
    succ = {}
    for w in net.get("wires") or []:
        if w["from"][1] == "action":
            continue
        succ.setdefault(w["from"][0], []).append(w["to"][0])
    by_name = {}
    for n in steps:
        by_name.setdefault(n.get("name"), n["id"])
    for n in nodes.values():
        if n["kind"] == "jump_step" and n.get("target") in by_name:
            succ.setdefault(n["id"], []).append(by_name[n["target"]])
    initial = [n for n in steps if n.get("initial")]
    if len(initial) != 1:
        out.append(finding("sfc_initial_step", "medium", where, "%d initial steps%s." % (
            len(initial), (": " + ", ".join(n.get("name") or n["id"] for n in initial)) if initial else "")))
    if net.get("gaps"):
        return out   # wires were left out: reachability and missing conditions can't be judged
    seen, todo = set(), [n["id"] for n in initial]
    while todo:
        i = todo.pop()
        if i in seen:
            continue
        seen.add(i)
        todo += succ.get(i, [])
    if initial:
        for n in steps:
            if n["id"] not in seen:
                out.append(finding("sfc_unreachable_step", "medium", where, "step %s" % (n.get("name") or n["id"])))
    for n in steps:
        if not succ.get(n["id"]):
            out.append(finding("sfc_dead_end_step", "low", where, "step %s" % (n.get("name") or n["id"])))
    targets = {w["to"][0] for w in net.get("wires") or [] if w["to"][1] == "condition"}
    for n in nodes.values():
        if n["kind"] == "transition" and not n.get("condition") and not n.get("condition_ref") and n["id"] not in targets \
                and not n.get("condition_tag") and not n.get("condition_unread"):
            out.append(finding("sfc_transition_no_condition", "medium", where, "transition %s" % (n.get("name") or n["id"])))
    return out


def lint_order(where, net):
    """Reads that run before the write of the same variable, by the execution order the export defines."""
    out = []
    if net.get("order") != "export":
        return out
    nodes = {n["id"]: n for n in net.get("nodes") or []}
    consumers = {}
    for w in net.get("wires") or []:
        consumers.setdefault(w["from"][0], []).append(nodes.get(w["to"][0]) or {})
    writes = {}
    for n in nodes.values():
        if n["kind"] in ("out_var", "inout_var", "coil") and n.get("order") is not None and (n.get("expr") or n.get("operand")):
            v = (n.get("expr") or n.get("operand")).lower()
            writes[v] = min(writes.get(v, n["order"]), n["order"])
    for n in nodes.values():
        if n["kind"] not in ("in_var", "inout_var", "contact"):
            continue
        v = (n.get("expr") or n.get("operand") or "").lower()
        if v not in writes:
            continue
        orders = [c.get("order") for c in consumers.get(n["id"], []) if c.get("order") is not None]
        if n.get("order") is not None:
            orders.append(n["order"])
        if orders and min(orders) < writes[v]:
            out.append(finding("graph_read_before_write", "low", where, "%s is read at order %s and written at order %s." % (
                n.get("expr") or n.get("operand"), min(orders), writes[v])))
    return out


def other_gaps(projects):
    """Parts of a TwinCAT project the parser saw but did not read, other than graphical bodies (those come from
    lint_graphs): files a .plcproj lists or leaves out, objects and POU parts of a kind not read."""
    out = []
    for pr in projects:
        if pr.get("format") not in ("beckhoff-twincat", "beckhoff-twincat-plcproj"):
            continue
        gapped = {r["id"] for r in pr.get("routines", []) if r.get("graph_gaps")}
        for w in pr.get("warnings") or []:
            head, _, rest = w.partition(": ")
            if pr["format"] == "beckhoff-twincat-plcproj" or not rest:
                out.append({"name": os.path.basename(pr.get("file") or ""), "reason": w})
            elif head not in gapped:
                out.append({"name": head, "reason": rest})
    return out


def lint_graphs(projects):
    out, gaps = [], []
    for pr in projects:
        for r in pr.get("routines", []):
            rid = "%s/%s" % (r["program"], r["name"]) if r.get("program") else r.get("name")
            for g in r.get("graph_gaps") or []:
                gaps.append({"name": rid, "reason": g})
            for net in r.get("networks") or []:
                g = net.get("graph")
                if not g:
                    continue
                where = "%s %s %s" % (rid, g.get("kind") or "network", net.get("number"))
                for gap in g.get("gaps") or []:
                    gaps.append({"name": where, "reason": "not read from the export: " + gap})
                if g.get("gaps"):
                    # part of the network was not read (a wire left out, an element not understood): reachability,
                    # dead ends and execution order would be judged on an incomplete graph, so they are not assessed
                    gaps.append({"name": where, "reason": "sequence and execution-order rules not run: part of this "
                                                          "network was not read from the export"})
                    continue
                if g.get("kind") == "chart":
                    out += lint_chart(where, g)
                else:
                    out += lint_order(where, g)
    return out, gaps


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------

def analyse(projects):
    findings = []
    globals_ = {}
    global_fixed = set()
    for pr in projects:
        for t in pr.get("tags", []):
            if t.get("name") and t.get("data_type"):
                short = t["name"].split(".")[-1].lower()
                globals_[short] = (t["data_type"].upper(), "global")
            if t.get("name") and t.get("constant") and t.get("nonzero_init"):
                short = t["name"].split(".")[-1].lower()
                global_fixed.add(short)
                global_fixed.add(t["name"].lower())
                scope = t.get("scope") or ""
                if scope.startswith("global:"):
                    gvl = scope.split(":", 1)[1].strip()
                    if gvl:
                        global_fixed.add("%s.%s" % (gvl.lower(), short))
    stateful_fbs = set()
    for pr in projects:
        for r in pr.get("routines", []):
            if (r.get("kind") or "").lower() in ("functionblock", "function_block") and \
                    any(base_type(t) in STATEFUL_FB for t, _ in var_types(r).values()):
                stateful_fbs.add(r["name"].upper())
    reach = Reach(projects)
    for pr in projects:
        by_parent, unread = {}, {}
        for r in pr.get("routines", []):
            owner = r.get("program") or r.get("name")
            if r.get("lines"):
                by_parent.setdefault(owner, []).append(r)
            if r.get("graph_gaps"):
                unread.setdefault(owner, []).append(r.get("id") or r.get("name"))
        for r in pr.get("routines", []):
            if not r.get("lines"):
                continue
            parent = r.get("program")
            extra, extra_fixed, pvars = dict(globals_), set(global_fixed), {}
            if parent:  # methods/actions see the parent POU's variables
                for p in pr["routines"]:
                    if p.get("name") == parent and not p.get("program"):
                        pvars = var_types(p)
                        extra.update(pvars)
                        extra_fixed.update(fixed_nonzero(p))
            owner = parent or r.get("name")
            family = "\n".join("\n".join(strip_code([l.get("text") or "" for l in x.get("lines") or []]))
                               for x in by_parent.get(owner, []) if x is not r)
            got = lint_st(r, extra, stateful_fbs, extra_fixed, pr.get("format") or "", reach, pvars, family)
            if unread.get(owner):
                # part of this POU was not read: what a rule found missing may be in that part
                for f in got:
                    if f["rule"] in WHOLE_POU_RULES:
                        f["detail"] += " Part of %s was not read (%s): it may be there." % (
                            owner, ", ".join(unread[owner]))
            findings += got
    findings += lint_ladder(projects)
    graph_findings, graph_gaps = lint_graphs(projects)
    findings += graph_findings

    # Cross-reference findings only for controller/global tags and SLC data files: inside ST POUs, several
    # writers are normal (state machines) and inputs are written by the caller.
    dep = dm.analyse(projects, [])
    declared, outputs = set(), set()
    for pr in projects:
        for t in pr.get("tags", []):
            n = (t.get("name") or "").lower()
            declared.add(n)
            if re.search(r"(:O\b|:O\.|^%Q|\bO:)", t.get("alias_for") or t.get("address") or "", re.I):
                outputs.add(n)
    slc_data = re.compile(r"^[NFBL]\d+:\d+", re.I)

    def global_tag(name):
        n = (name or "").lower()
        return n in declared or bool(slc_data.match(n))
    for c in dep["conflicts"]:
        if c["type"] == "competing_writers" and "coils" in c["detail"]:
            findings.append(finding("competing_writers", "high", ", ".join(c["evidence"][:4]), "%s: %s" % (c["tag"], c["detail"])))
        elif c["type"] == "read_never_written" and global_tag(c["tag"]):
            findings.append(finding("read_never_written", "low", ", ".join(c["evidence"][:4]), c["tag"]))
    for t in dep["tags"]:
        if not global_tag(t.get("tag")) or "plc" not in (t.get("systems") or ["plc"]):
            continue
        if t.get("writers") and not t.get("readers") and t["tag"].lower() not in outputs \
                and not all(re.search(r"\[(ONS|OSR|OSF)\]", w) for w in t["writers"]) \
                and not re.match(r"^(O:|%Q|Local:\d+:O)", t["tag"], re.I):
            findings.append(finding("written_never_read", "low", t["writers"][0], t["tag"]))
        if not t.get("readers") and not t.get("writers") \
                and not (t.get("data_type") or "").upper().startswith(("AXIS", "MODULE")):
            findings.append(finding("declared_unused", "low", t.get("tag"), "%s : %s" % (t.get("tag"), t.get("data_type") or "?")))

    seen, uniq = set(), []
    for f in findings:
        k = (f["rule"], f["where"], f["detail"])
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    uniq.sort(key=lambda f: (SEV_ORDER[f["severity"]], f["rule"], f["where"]))
    excluded = [e for pr in projects for e in pr.get("excluded_safety", [])]
    counts = {s: sum(1 for f in uniq if f["severity"] == s) for s in ("high", "medium", "low")}
    # what the readers left out, plus the TwinCAT parts only other_gaps names (a visualization, a file the
    # .plcproj does not list), counted once each as deps does
    not_read = dm.pp.not_read_items(projects)
    marked = {(x["file"], x["item"]) for x in not_read}
    gaps = other_gaps(projects)
    added = set()
    for pr in projects:
        f = os.path.basename(pr.get("file") or "")
        for g in other_gaps([pr]):
            if (f, g["name"]) not in marked and (f, g["name"], g["reason"]) not in added:
                added.add((f, g["name"], g["reason"]))
                not_read.append({"file": f, "item": g["name"], "reason": g["reason"]})
    def counted(c):
        # raise the not-read count to the full list (other_gaps included); complete becomes partial
        if len(not_read) > c["items_not_read"]:
            return dict(c, items_not_read=len(not_read), status="partial" if c["status"] == "complete" else c["status"])
        return c
    read_cov = counted(dm.pp.coverage(projects))
    cov = counted(lint_coverage(projects))
    return {"tool": "rungstone/lint", "summary": counts, "findings": uniq,
            "not_read": not_read,
            "coverage": cov,
            "read_coverage": read_cov,
            "not_assessed": [{"name": e.get("name"), "reason": e.get("reason"), "why": "safety"} for e in excluded] +
                            [dict(g, why="not read") for g in graph_gaps + gaps],
            "limits": [mt.Own("Static analysis of the files supplied: values written by the HMI, SCADA, comms or other "
                              "controllers are invisible, and indirect addressing or pointers can hide readers and "
                              "writers."),
                       mt.Own("Findings are things to check, not proof of a bug. Nothing was run.")] + stl_limit(projects)}


def stl_blocks(projects):
    return sorted(r["id"] for pr in projects for r in pr.get("routines", []) if r.get("language") == "STL")


def lint_coverage(projects):
    """parse_project.coverage(), with STL blocks counted as not checked: check does not run on STL, so a file
    of STL only had nothing checked ("none") and a mix had part of it checked ("partial")."""
    cov = dm.pp.coverage(projects)
    stl = stl_blocks(projects)
    if not stl:
        return cov
    marked = set(x["item"] for x in dm.pp.not_read_items(projects))
    checked = any(r.get("language") != "STL" and r.get("id") not in marked
                  for pr in projects if pr.get("format") not in dm.pp.NOT_READ_FORMATS for r in pr.get("routines", []))
    return dict(cov, status="partial" if checked else "none", not_checked=stl)


def stl_limit(projects):
    """STL code is read (networks, statements, references) but none of these rules check it: say so."""
    stl = sorted(r["id"] for pr in projects for r in pr.get("routines", []) if r.get("language") == "STL")
    if not stl:
        return []
    return ["STEP 7 STL blocks are not checked by these rules (no finding about them means nothing was checked): "
            + ", ".join(stl) + ". Their references are in the dependency map."]


def to_markdown(res, title):
    """The findings as Markdown: every name, place and sentence from the export through _shared/mdtext.py."""
    C, T = mt.code, mt.cell
    s = res["summary"]
    out = ["# Static analysis: %s" % C(title), "",
           "> Static analysis of the files supplied. Findings are things to check, not proof of a bug; nothing was run.", ""]
    cov = res.get("coverage") or {}
    if cov.get("not_checked"):
        out += ["**check does not run on STEP 7 STL.** %d STL block(s) were read but no rule checked them: %s. %s"
                % (len(cov["not_checked"]), mt.codes(cov["not_checked"]),
                   "Nothing else was checked, so this report covers nothing: no finding here does not mean there "
                   "is nothing to find." if cov["status"] == "none" else
                   "No finding about them means nothing was checked."), ""]
        out += dm.pp.coverage_md(res.get("read_coverage"))
    else:
        out += dm.pp.coverage_md(cov)
    safety = [x for x in res["not_assessed"] if x.get("why", "safety") == "safety"]
    # parts not read that the "Not read" list below does not already name (each is listed once)
    listed = {(x.get("item") or "").replace("/", ".") for x in res.get("not_read") or []}
    unread = [x for x in res["not_assessed"] if x.get("why") == "not read" and
              (x.get("name") or "").replace("/", ".") not in listed]
    if safety:
        out += ["**Not assessed (safety logic, excluded):** " + mt.codes(x["name"] for x in safety), ""]
    if unread:
        out += ["**Not assessed (not read, so no rule ran on it):**", ""] + \
               ["- %s: %s" % (C(x["name"]), C(x["reason"])) for x in unread] + [""]
    out += dm.pp.not_read_md(res.get("not_read"))
    out += ["No rule ran on any of this input." if cov.get("status") == "none" else
            "%d high, %d medium, %d low." % (s["high"], s["medium"], s["low"]), "",
            "| # | Severity | Finding | Where | Detail | Fix |", "|---|---|---|---|---|---|"]
    titles = set(TITLES.values())
    for i, f in enumerate(res["findings"], 1):
        out.append("| %d | %s | %s | %s | %s | %s |" % (i, mt.word(f["severity"], ("high", "medium", "low"), True),
                                                       f["title"] if f["title"] in titles else T(f["title"]),
                                                       T(f["where"]), T(f["detail"]), T(f["fix"])))
    out += ["", "## Why these matter", ""]
    for rule in sorted({f["rule"] for f in res["findings"]}, key=lambda r: list(TITLES).index(r)):
        out.append("- **%s.** %s" % (TITLES[rule], WHY[rule][0]))
    out += ["", "## Limits", ""] + ["- " + mt.text(l) for l in res["limits"]]
    return "\n".join(out) + "\n"


def load_projects(files, allow):
    return dm.load_projects(files, allow)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--md")
    ap.add_argument("--title")
    ap.add_argument("-o", "--out")
    ap.add_argument("--allow-suspected", action="append", default=[])
    a = ap.parse_args(argv)
    res = analyse(load_projects(a.files, a.allow_suspected))
    if a.md:
        os.makedirs(os.path.dirname(os.path.abspath(a.md)), exist_ok=True)
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(to_markdown(res, a.title or ", ".join(os.path.basename(x) for x in a.files)))
    text = json.dumps(res, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(json.dumps({"written": a.out, "md": a.md, "summary": res["summary"]}))
    else:
        print(text)


if __name__ == "__main__":
    main()
