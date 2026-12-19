"""
motion_check.py - read-only review of code that commands servo axes through standard motion blocks.

Reads anything parse_project.py reads (or its parsed.json): Structured Text and SCL, the graphical
languages through their exact graph text (LD, FBD, CFC; SFC steps, actions and transitions), and
Logix ladder. It finds the motion commands (PLCopen MC_* blocks and the Beckhoff, CODESYS SoftMotion
and Siemens technology-object variants, and Rockwell MSO, MAH, MAM, MAJ, MAS, MAFR and relatives,
from motion_blocks.json) and the axis each one drives, then looks for:

  move_before_ready       a move on an axis with no reachable power-on, or an absolute move whose
                          enabling logic has no homing or referenced condition
  ignored_errors          a block's Error/ErrorID (Logix .ER/.ERR) is not used anywhere
  no_wait_for_done        a sequence moves on, or the next command starts, without the previous
                          block's Done/InPosition/Busy/CommandAborted (Logix .PC/.IP), or on Logix .DN
  no_stop_path            an axis with moves and no reachable stop or halt command
  competing_commands      more than one place can command the same axis in the same scan with no
                          mutual exclusion visible
  hardcoded_motion_values literal position, velocity or acceleration values in a move
  no_travel_limit_handling an axis with moves and no travel-limit handling visible in the code
  fault_recovery          a reset with no re-home or re-enable consideration where homing is required

Every finding is something to look at, traced by reading: nothing is simulated or run, and the reasoning
is shown. Where vendors differ, or a semantic could not be confirmed, the finding says it is unsure.
Standard control code only: safety-rated logic and safety motion functions (STO, SS1, SLS ...) are excluded
by parse_project.py and are not reviewed here. No findings does not mean the code or the machine is free of
motion problems; the engineer who owns the machine decides every item.

Usage:
  python3 motion_check.py FILES|parsed.json [--md report.md] [-o out.json] [--allow-suspected NAME]
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dependency_map as dm  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE_PATH = os.path.join(HERE, "motion_blocks.json")

SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
MOTION_KINDS = ("move_abs", "move_rel", "move_vel", "move", "jog", "home", "sync")
MOVE_KINDS = ("move_abs", "move_rel", "move_vel", "move", "jog", "sync")
STOP_KINDS = ("stop", "halt")
DISABLE_KINDS = ("disable",)
SEQ_KINDS = ("move_abs", "move_rel", "move_vel", "move", "home", "sync")
KEYWORDS = {"IF", "THEN", "ELSE", "ELSIF", "END_IF", "CASE", "OF", "END_CASE", "FOR", "TO", "BY", "DO", "END_FOR",
            "WHILE", "END_WHILE", "REPEAT", "UNTIL", "END_REPEAT", "AND", "OR", "XOR", "NOT", "MOD", "TRUE", "FALSE",
            "RETURN", "EXIT", "CONTINUE", "AND_THEN", "OR_ELSE", "THIS", "SUPER"}
LADDER_COND = {"XIC", "XIO", "EQU", "NEQ", "GRT", "GEQ", "LES", "LEQ", "LIM", "MEQ", "CMP", "ONS", "OSR", "OSF"}

LABEL = "Traced by reading, not simulated or hardware-tested."
SCOPE_NOTE = ("Standard control code only. Safety-rated logic and safety motion functions (STO, SS1, SS2, SLS, SOS, "
              "SBC and the like in a safety program) are excluded and not reviewed here.")
NO_ALL_CLEAR = ("No findings does not mean the code or the machine is free of motion problems: the checks see only "
                "the files supplied and only the patterns described in references/motion-checks.md. The engineer "
                "who owns the machine decides every item.")

# Checks whose premise could not be checked against vendor or standard documentation. Their findings, and any
# finding that rests on a data-table row with basis "experimental", carry "experimental": true and say why.
EXPERIMENTAL_CHECKS = {
    "no_travel_limit_handling": "Experimental: most of the axis limit and overtravel member names this check looks "
                                "for were not checked against vendor documentation, and no document says limits must "
                                "be handled in the control code (they normally live in the axis configuration).",
    "fault_recovery": "Experimental: whether a fault reset loses the axis reference was not confirmed in vendor "
                      "documentation for any platform, and this check rests on it.",
}
EXPERIMENTAL_NOTE = ("Findings marked experimental rest on a check or a block row that could not be checked against "
                     "vendor or standard documentation; see 'Verification' in references/motion-checks.md.")

TITLES = {
    "move_before_ready": "Move commanded before the axis is ready",
    "ignored_errors": "Motion block error output not used",
    "no_wait_for_done": "Sequence does not wait for the motion block",
    "no_stop_path": "Axis with moves and no stop path",
    "competing_commands": "More than one place commands the same axis",
    "hardcoded_motion_values": "Hard-coded motion values",
    "no_travel_limit_handling": "No travel-limit handling visible",
    "fault_recovery": "Reset without re-home or re-enable consideration",
}
WHY = {
    "move_before_ready": "A move sent to an axis that is not powered, or not referenced for an absolute target, is "
                         "rejected with an error at best; on some setups an absolute move on an unreferenced axis "
                         "goes to the wrong place.",
    "ignored_errors": "A rejected or aborted motion command reports it on Error/ErrorID (Logix: .ER and .ERR). If "
                      "nothing reads them, the sequence can wait forever or carry on as if the move happened.",
    "no_wait_for_done": "Motion takes time. A step that moves on before the block reports completion can start the "
                        "next command while the axis is still moving, or never notice the move was aborted.",
    "no_stop_path": "Without a stop or halt command in the program, a stop request or a fault in the sequence can "
                    "only end motion by removing power or by the drive's own reaction.",
    "competing_commands": "Two commands on one axis in the same scan fight: in PLCopen the later one normally "
                          "aborts the earlier, on other platforms the result is vendor-specific.",
    "hardcoded_motion_values": "Literal positions and dynamics are hard to find and change, and are not limited "
                               "anywhere the operator or a recipe can see.",
    "no_travel_limit_handling": "Travel limits usually live in the axis and drive configuration. Nothing in the "
                                "code read reacts to a limit, so check that the configuration covers it.",
    "fault_recovery": "Depending on drive, encoder and vendor, a fault or a disable can lose the axis reference. "
                      "Code that requires homing should re-home or re-check the reference after a reset.",
}


def load_table(path=TABLE_PATH):
    with open(path, encoding="utf-8") as f:
        t = json.load(f)
    t["named"] = {k: v for k, v in t["named"].items() if not k.startswith("_")}
    t["positional"] = {k: v for k, v in t["positional"].items() if not k.startswith("_")}
    lower = lambda xs: {x.lower() for x in xs}  # noqa: E731
    am = t["axis_members"]
    t["_members"] = {k: lower(am[k]) for k in ("power", "homed", "error", "limits", "status_paths")}
    t["_axis_types"] = {x.upper() for x in t["axis_types"]}
    t["_safety"] = {x.upper() for x in t["safety_functions"]}
    return t


# --------------------------------------------------------------------------
# Expressions, tokens and atoms
# --------------------------------------------------------------------------

TOKEN_RE = re.compile(r'#?"[^"]+"(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_%]\w*))*'
                      r'|(?:THIS\^\.)?#?[A-Za-z_]\w*(?:\s*\[[^\]]*\])?(?:\s*\.\s*(?:[A-Za-z_%]\w*)(?:\s*\[[^\]]*\])?)*',
                      re.I)
NUM_RE = re.compile(r"^[+-]?(?:\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)$")


def prep(expr):
    """Anonymous graphical blocks (LT#1.OUT) keep a name; typed literals (T#5S, LREAL#2.5) become plain values."""
    s = re.sub(r"\b([A-Za-z_]\w*)#(\d+)(?=\s*[.(])", r"\1__\2", expr or "")
    s = re.sub(r"\b(?:[A-Za-z_]+#)?(?:L?T|L?TIME|TOD|D|DT|DATE)#[\w.:-]+", " 0 ", s, flags=re.I)
    s = re.sub(r"\b[A-Za-z_]+#([+-]?[\d.]+(?:[eE][+-]?\d+)?)", r"\1", s)
    s = re.sub(r"\b\d+#[0-9A-Fa-f_]+", " 0 ", s)
    s = re.sub(r"'[^']*'", " '' ", s)
    return s


def norm(tok):
    t = re.sub(r"\s+", "", tok or "")
    t = re.sub(r"(?i)^this\^\.", "", t)
    t = re.sub(r"\[[^\]]*\]", "", t)
    return t.replace("#", "").replace('"', "").lower()


def tokens(expr):
    s = prep(expr)
    out = []
    for m in TOKEN_RE.finditer(s):
        tok = m.group(0)
        head = re.split(r"[.\[\s]", tok.lstrip("#").replace("THIS^.", ""), 1)[0].strip('"')
        if head.upper() in KEYWORDS:
            continue
        if s[m.end():].lstrip().startswith("(") and "." not in tok:
            continue   # function or block call name
        out.append(norm(tok))
    return out


def literal_value(expr):
    """The number a literal expression stands for, or None."""
    s = (expr or "").strip()
    s = re.sub(r"^(?:[A-Za-z_]+#)", "", s)
    s = s.strip("() ")
    if NUM_RE.match(s):
        try:
            return float(s.replace("_", ""))
        except ValueError:
            return None
    return None


def lit_key(expr):
    """A literal as a step label: 10, 10.0 and INT#10 are the same step."""
    v = literal_value(expr)
    if v is None:
        return None
    return str(int(v)) if v == int(v) else str(v)


def is_false(expr):
    return (expr or "").strip().upper() in ("FALSE", "0", "BOOL#FALSE", "BOOL#0")


def is_true(expr):
    return (expr or "").strip().upper() in ("TRUE", "1", "BOOL#TRUE", "BOOL#1")


def split_top(expr, words):
    """Split an expression at top-level occurrences of the given operator words."""
    parts, depth, last = [], 0, 0
    s = expr
    rx = re.compile(r"\(|\)|\b(?:%s)\b|&" % "|".join(words), re.I)
    for m in rx.finditer(s):
        if m.group(0) == "(":
            depth += 1
        elif m.group(0) == ")":
            depth -= 1
        elif depth == 0:
            parts.append(s[last:m.start()])
            last = m.end()
    parts.append(s[last:])
    return [p.strip() for p in parts if p.strip()]


def unwrap(e):
    e = e.strip()
    while e.startswith("(") and e.endswith(")") and dm_balanced(e[1:-1]):
        e = e[1:-1].strip()
    return e


def dm_balanced(s):
    d = 0
    for ch in s:
        d += 1 if ch == "(" else -1 if ch == ")" else 0
        if d < 0:
            return False
    return d == 0


def atoms(expr):
    """Facts an expression requires when true: ('pos', x), ('neg', x), ('eq', x, value), ('ne', x, value)."""
    out = set()
    e = unwrap(prep(expr or ""))
    if not e:
        return out
    if len(split_top(e, ["OR", "XOR", "OR_ELSE"])) > 1:
        return out
    for c in split_top(e, ["AND", "AND_THEN"]):
        c = unwrap(c)
        m = re.match(r"(?i)^NOT\s+(.*)$", c)
        if m:
            inner = unwrap(m.group(1))
            t = tokens(inner)
            if len(t) == 1 and re.fullmatch(TOKEN_RE, inner.strip()):
                out.add(("neg", t[0]))
            continue
        m = re.match(r"^(.+?)\s*(=|<>)\s*(.+)$", c)
        if m and ":" not in m.group(1):
            a, op, b = m.group(1).strip(), m.group(2), m.group(3).strip()
            ta, tb = tokens(a), tokens(b)
            if len(ta) == 1 and (literal_value(b) is not None or len(tb) == 1 and "." in b):
                out.add(("eq" if op == "=" else "ne", ta[0], norm(b) if literal_value(b) is None else lit_key(b)))
            continue
        t = tokens(c)
        if len(t) == 1 and re.fullmatch(TOKEN_RE, prep(c).strip()):
            out.add(("pos", t[0]))
    return out


def negate_atoms(a):
    out = set()
    if len(a) != 1:
        return out
    (x,) = tuple(a)
    flip = {"pos": "neg", "neg": "pos", "eq": "ne", "ne": "eq"}
    out.add((flip[x[0]],) + x[1:])
    return out


def atoms_conflict(a, b):
    for x in a:
        for y in b:
            if x[0] in ("pos", "neg") and y[0] in ("pos", "neg") and x[1] == y[1] and x[0] != y[0]:
                return True
            if x[0] == "eq" and y[0] == "eq" and x[1] == y[1] and x[2] != y[2]:
                return True
            if {x[0], y[0]} == {"eq", "ne"} and x[1] == y[1] and x[2] == y[2]:
                return True
    return False


# --------------------------------------------------------------------------
# Code units: every piece of code becomes statements with their context
# --------------------------------------------------------------------------

class Unit(object):
    def __init__(self, uid, file, routine, scope, kind, language, sfc=None):
        self.uid, self.file, self.routine, self.scope, self.kind, self.language = uid, file, routine, scope, kind, language
        self.sfc = sfc      # (chart id, step name) for SFC action code
        self.stmts = []


def strip_comments(text):
    text = re.sub(r"\(\*.*?\*\)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    text = re.sub(r"//[^\n]*", lambda m: " " * len(m.group(0)), text)
    text = re.sub(r"'(?:[^'$]|\$.)*'", lambda m: "''" + " " * (len(m.group(0)) - 2), text)
    return text


def find_kw(s, pos, words):
    """Position of the first top-level keyword from words at or after pos, and the word."""
    depth = 0
    rx = re.compile(r"\(|\)|\b(%s)\b" % "|".join(words), re.I)
    for m in rx.finditer(s, pos):
        if m.group(0) == "(":
            depth += 1
        elif m.group(0) == ")":
            depth -= 1
        elif depth <= 0:
            return m.start(), m.group(1).upper()
    return -1, None


CASE_LABEL_RE = re.compile(r"\s*((?:[+-]?[\w#.]+(?:\s*\.\.\s*[+-]?[\w#.]+)?)(?:\s*,\s*[+-]?[\w#.]+(?:\s*\.\.\s*[+-]?[\w#.]+)?)*)\s*:(?!=)")
STMT_END_WORDS = ["END_IF", "ELSIF", "ELSE", "END_CASE", "END_FOR", "END_WHILE", "END_REPEAT", "UNTIL"]


def scan_st(text, line_of, unit, base_where):
    """Walk ST text into statements, each with the IF/CASE frames around it."""
    s = strip_comments(text)
    frames, nid = [], [0]
    pos, n = 0, len(s)

    def snapshot():
        return [dict(f) for f in frames]

    while pos < n:
        m = re.compile(r"\s*").match(s, pos)
        pos = m.end()
        if pos >= n:
            break
        if frames and frames[-1]["type"] == "case":
            lm = CASE_LABEL_RE.match(s, pos)
            if lm and lm.group(1).split(",")[0].strip().upper() not in KEYWORDS:
                f = frames[-1]
                f["labels"] = tuple(norm(x) if literal_value(x) is None else lit_key(x)
                                    for x in lm.group(1).split(","))
                f["branch"] += 1
                pos = lm.end()
                continue
        km = re.compile(r"(IF|ELSIF|ELSE|END_IF|CASE|END_CASE|FOR|WHILE|REPEAT|END_FOR|END_WHILE|END_REPEAT|UNTIL)\b",
                        re.I).match(s, pos)
        if km:
            kw = km.group(1).upper()
            after = km.end()
            if kw in ("IF", "ELSIF"):
                t, _ = find_kw(s, after, ["THEN"])
                t = t if t >= 0 else n
                cond = s[after:t].strip()
                if kw == "IF":
                    nid[0] += 1
                    frames.append({"type": "if", "id": nid[0], "branch": 0, "cond": cond, "prev": [], "line": line_of(pos)})
                elif frames and frames[-1]["type"] == "if":
                    f = frames[-1]
                    f["prev"] = f["prev"] + [f["cond"]] if f["cond"] is not None else f["prev"]
                    f["cond"], f["branch"] = cond, f["branch"] + 1
                pos = t + 4
                continue
            if kw == "ELSE":
                if frames and frames[-1]["type"] == "if":
                    f = frames[-1]
                    f["prev"] = f["prev"] + [f["cond"]] if f["cond"] is not None else f["prev"]
                    f["cond"], f["branch"] = None, f["branch"] + 1
                elif frames and frames[-1]["type"] == "case":
                    f = frames[-1]
                    f["labels"], f["branch"] = ("else",), f["branch"] + 1
                pos = after
                continue
            if kw in ("END_IF", "END_CASE", "END_FOR", "END_WHILE", "END_REPEAT"):
                if frames:
                    frames.pop()
                pos = after
                sm = re.compile(r"\s*;").match(s, pos)
                if sm:
                    pos = sm.end()
                continue
            if kw == "CASE":
                t, _ = find_kw(s, after, ["OF"])
                t = t if t >= 0 else n
                nid[0] += 1
                frames.append({"type": "case", "id": nid[0], "var": norm(s[after:t].strip()), "labels": None,
                               "branch": -1, "line": line_of(pos)})
                pos = t + 2
                continue
            if kw in ("FOR", "WHILE"):
                t, _ = find_kw(s, after, ["DO"])
                t = t if t >= 0 else n
                nid[0] += 1
                frames.append({"type": "loop", "id": nid[0]})
                pos = t + 2
                continue
            if kw == "REPEAT":
                nid[0] += 1
                frames.append({"type": "loop", "id": nid[0]})
                pos = after
                continue
            if kw == "UNTIL":
                t = s.find(";", after)
                pos = (t + 1) if t >= 0 else n
                continue
        # a statement: up to ';' at depth 0, or a block keyword
        start = pos
        depth, j = 0, pos
        while j < n:
            ch = s[j]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == ";" and depth <= 0:
                break
            elif depth <= 0 and (ch.isalpha() or ch == "_") and (j == 0 or not (s[j - 1].isalnum() or s[j - 1] in "_#.")):
                w = re.compile(r"(%s)\b" % "|".join(STMT_END_WORDS), re.I).match(s, j)
                if w and j > pos:
                    break
            j += 1
        stmt = s[pos:j].strip()
        if stmt:
            unit.stmts.append(make_stmt(stmt, line_of(pos), snapshot(), unit, base_where))
        pos = j + 1 if j < n and s[j] == ";" else j
        if pos == start:
            pos += 1   # nothing consumed: skip one character rather than loop


CALL_RE = re.compile(r'^(?:([A-Za-z_][\w.]*)\s+(?=["#A-Za-z_]))?(#?"[^"]+"|#?[A-Za-z_][\w.]*(?:\s*\[[^\]]*\])?)\s*\((.*)\)\s*$', re.S)
ASSIGN_RE = re.compile(r'^(#?"[^"]+"(?:\.[\w"]+)*|(?:THIS\^\.)?#?[A-Za-z_][\w.]*(?:\s*\[[^\]]*\])?(?:\.[\w]+)*)\s*:=\s*(.*)$', re.S | re.I)


def make_stmt(stmt, line, frames, unit, base_where):
    where = base_where(line)
    st = {"line": line, "where": where, "frames": frames, "text": re.sub(r"\s+", " ", stmt)}
    if stmt.lower().startswith("connector "):
        stmt = stmt[len("connector "):]
    m = CALL_RE.match(stmt)
    if m and ":=" not in stmt.split("(", 1)[0]:
        args = dm.split_args(m.group(3)) if m.group(3).strip() else []
        named, outs, positional = {}, {}, []
        for a in args:
            am = re.match(r"^\s*(NOT\s+)?([A-Za-z_]\w*)\s*(:=|=>)\s*(.*)$", a, re.S | re.I)
            if am:
                if am.group(3) == ":=":
                    named[am.group(2).lower()] = am.group(4).strip()
                else:
                    outs[am.group(2).lower()] = am.group(4).strip()
            else:
                positional.append(a.strip())
        st.update(kind="call", type=m.group(1), inst=m.group(2).strip(), named=named, outs=outs, positional=positional)
        return st
    m = ASSIGN_RE.match(stmt)
    if m:
        st.update(kind="assign", target=m.group(1).strip(), expr=m.group(2).strip())
        return st
    st["kind"] = "other"
    return st


def offsets_line_of(pieces):
    """line_of(position) for text joined from (number, text) pieces with newlines."""
    starts, pos = [], 0
    for num, txt in pieces:
        starts.append((pos, num))
        pos += len(txt) + 1

    def line_of(p):
        num = starts[0][1] if starts else 0
        for off, n_ in starts:
            if off <= p:
                num = n_
            else:
                break
        return num
    return line_of


# --------------------------------------------------------------------------
# Reading the projects
# --------------------------------------------------------------------------

def rid_of(r):
    return r.get("id") or ("%s/%s" % (r["program"], r["name"]) if r.get("program") else r.get("name"))


def var_types(r):
    out = {}
    for sec in r.get("interface") or []:
        for mbr in sec.get("members") or []:
            if mbr.get("name"):
                out[mbr["name"].lower()] = ((mbr.get("data_type") or "").upper(), (sec.get("section") or "").lower())
    return out


def base_type(t):
    t = (t or "").upper().split(".")[-1].strip().strip('"')
    return re.sub(r"\s*\(.*$", "", t)


class Model(object):
    def __init__(self, table):
        self.t = table
        self.units = []
        self.corpus = []          # (scope, text) for reads
        self.charts = {}          # chart id -> {"steps", "trans": [(from steps, to steps, cond)], "file", "routine"}
        self.types = {}           # scope -> {name lower: (type, section)}
        self.globals = {}         # name lower -> type
        self.gaps = []
        self.excluded = []
        self.safety_seen = []
        self.rockwell_files = set()


def chart_info(g):
    nodes = {n["id"]: n for n in g.get("nodes") or []}
    succ = {}
    for w in g.get("wires") or []:
        succ.setdefault((w["from"][0], w["from"][1]), []).append(w["to"][0])
    out_of = {}
    for (nid, pin), tos in succ.items():
        if pin == "action":
            continue
        out_of.setdefault(nid, []).extend(tos)
    by_name = {n.get("name"): n["id"] for n in nodes.values() if n["kind"] in ("step", "macro_step")}

    def forward(nid, want, seen=None):
        seen = seen or set()
        res = []
        for t in out_of.get(nid, []):
            if t in seen:
                continue
            seen.add(t)
            k = nodes.get(t, {}).get("kind")
            if k in want:
                res.append(t)
            elif k == "jump_step" and nodes[t].get("target") in by_name and "step" in want:
                res.append(by_name[nodes[t]["target"]])
            elif k in ("branch", "connector", "continuation"):
                res += forward(t, want, seen)
        return res
    steps = {n["id"]: n.get("name") or n["id"] for n in nodes.values() if n["kind"] in ("step", "macro_step")}
    trans = []
    for sid in steps:
        for tid in forward(sid, ("transition",)):
            tn = nodes[tid]
            targets = [steps.get(x) for x in forward(tid, ("step", "macro_step")) if x in steps]
            trans.append({"from": steps[sid], "to": targets, "name": tn.get("name") or tid,
                          "cond": tn.get("condition"), "ref": tn.get("condition_ref")})
    actions = {}   # step name -> [(action name, inline body)]
    for n in nodes.values():
        if n["kind"] == "action" and n.get("step"):
            actions.setdefault(n["step"], []).append((n.get("name"), n.get("body")))
    for (nid, pin), tos in succ.items():
        if pin != "action" or nid not in steps:
            continue
        for t in tos:
            ab = nodes.get(t, {})
            for a in ab.get("actions") or []:
                actions.setdefault(steps[nid], []).append((a.get("name"), a.get("body")))
            if ab.get("kind") == "action":
                actions.setdefault(steps[nid], []).append((ab.get("name"), ab.get("body")))
    return {"steps": list(steps.values()), "trans": trans, "actions": actions}


def build_model(projects, table):
    md = Model(table)
    for pr in projects:
        fmt = pr.get("format") or ""
        if fmt.startswith("rockwell"):
            md.rockwell_files.add(pr.get("file"))
        for e in pr.get("excluded_safety") or []:
            md.excluded.append({"name": e.get("name"), "reason": e.get("reason"), "file": pr.get("file")})
        for tg in pr.get("tags") or []:
            if tg.get("name"):
                md.globals[tg["name"].lower()] = (base_type(tg.get("data_type")), (tg.get("scope") or "global"))
        routines = pr.get("routines") or []
        by_name = {}
        for r in routines:
            by_name.setdefault(r.get("name"), r)
        # SFC charts first, so action routines can be tied to their steps
        action_step = {}
        for r in routines:
            for net in r.get("networks") or []:
                g = net.get("graph") or {}
                if g.get("kind") != "chart":
                    continue
                cid = "%s chart %s" % (rid_of(r), net.get("number"))
                info = chart_info(g)
                info.update(file=pr.get("file"), routine=rid_of(r), owner=r.get("name"), program=r.get("program"),
                            gaps=bool(g.get("gaps")))
                md.charts[cid] = info
                for step, acts in info["actions"].items():
                    for name, body in acts:
                        if name:
                            action_step.setdefault((r.get("name"), r.get("program"), name.lower()), []).append((cid, step, body))
                if g.get("gaps"):
                    md.gaps.append({"name": cid, "reason": "part of this chart was not read from the export; its "
                                                            "steps and transitions are used only as far as they were read"})
        for r in routines:
            rid = rid_of(r)
            scope = r.get("program") or r.get("name")
            types = dict(var_types(r))
            if r.get("program"):
                parent = by_name.get(r.get("program"))
                if parent is not None and parent is not r:
                    for k, v in var_types(parent).items():
                        types.setdefault(k, v)
            md.types[rid] = types
            lines = r.get("lines") or []
            if lines:
                sfc, hits_all = None, []
                last = (r.get("name") or "").split(".")[-1].lower()
                for (owner, prog, aname), hits in action_step.items():
                    if aname == last and (r.get("program") in (owner, prog) or (r.get("name") or "").startswith((owner or "") + ".")):
                        sfc = (hits[0][0], hits[0][1])
                        hits_all = hits
                        break
                if (r.get("kind") or "") in ("transition", "sfc_transition"):
                    md.corpus.append((scope, "\n".join(l.get("text") or "" for l in lines)))
                    continue
                pieces = [(l.get("number"), l.get("text") or "") for l in lines]
                units = []
                if sfc and len(hits_all) > 1:
                    for cid, step, _ in hits_all:
                        units.append(Unit(rid, pr.get("file"), rid, scope, "st", r.get("language") or "ST", (cid, step)))
                else:
                    units.append(Unit(rid, pr.get("file"), rid, scope, "st", r.get("language") or "ST", sfc))
                text = "\n".join(t for _, t in pieces)
                for u in units:
                    scan_st(text, offsets_line_of(pieces), u, lambda ln, rid=rid: "%s line %s" % (rid, ln))
                    md.units.append(u)
                md.corpus.append((scope, strip_comments(text)))
            for net in r.get("networks") or []:
                g = net.get("graph") or {}
                if net.get("withheld"):
                    continue
                if g.get("kind") == "chart":
                    cid = "%s chart %s" % (rid, net.get("number"))
                    info = md.charts.get(cid) or {}
                    for t in info.get("trans", []):
                        if t.get("cond"):
                            md.corpus.append((scope, t["cond"]))
                    for step, acts in (info.get("actions") or {}).items():
                        for name, body in acts:
                            covered = any(rr is not r and (rr.get("lines")) and (rr.get("name") or "").split(".")[-1].lower() == (name or "").lower()
                                          for rr in routines)
                            if body and not covered:
                                u = Unit("%s step %s action %s" % (cid, step, name or "?"), pr.get("file"), rid, scope,
                                         "st", "ST", (cid, step))
                                scan_st(body, lambda p: 1, u, lambda ln, w=u.uid: w)
                                md.units.append(u)
                                md.corpus.append((scope, strip_comments(body)))
                    continue
                text = net.get("text") or ""
                if not text:
                    continue
                if (net.get("language") or r.get("language") or "").upper() in ("SCL", "STL", "ST") and not g:
                    u = Unit(rid, pr.get("file"), rid, scope, "st", "SCL", None)
                    scan_st(text, lambda p: net.get("number"), u, lambda ln, rid=rid, k=net.get("number"): "%s network %s" % (rid, k))
                    md.units.append(u)
                    md.corpus.append((scope, strip_comments(text)))
                    continue
                u = Unit(rid, pr.get("file"), rid, scope, "net", net.get("language") or r.get("language") or "", None)
                body_lines = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("(*")]
                for ln in body_lines:
                    st = make_stmt(re.sub(r"<[^>]*>", "", ln.strip().rstrip(";")), net.get("number"), [], u,
                                   lambda x, rid=rid, k=net.get("number"): "%s network %s" % (rid, k))
                    u.stmts.append(st)
                md.units.append(u)
                md.corpus.append((scope, "\n".join(body_lines)))
            if r.get("rungs"):
                u = Unit(rid, pr.get("file"), rid, scope, "rll", r.get("language") or "RLL", None)
                u.rungs = r["rungs"]
                md.units.append(u)
                md.corpus.append((scope, "\n".join(x.get("text") or "" for x in r["rungs"])))
            for g in r.get("graph_gaps") or []:
                md.gaps.append({"name": rid, "reason": "not read from the export: %s" % g})
    return md


# --------------------------------------------------------------------------
# Commands and sites
# --------------------------------------------------------------------------

def frame_conds(frames, start=0):
    """Condition texts and atoms required by frames[start:]."""
    texts, ats, dead = [], set(), False
    for f in frames[start:]:
        if f["type"] == "if":
            if f.get("cond") is not None:
                texts.append(f["cond"])
                ats |= atoms(f["cond"])
                if is_false(f["cond"]):
                    dead = True
            for p in f.get("prev") or []:
                texts.append("NOT (%s)" % p)
                ats |= negate_atoms(atoms(p))
                if is_true(p):
                    dead = True
        elif f["type"] == "case" and f.get("labels") and f["labels"] != ("else",):
            if len(f["labels"]) == 1:
                ats.add(("eq", f["var"], f["labels"][0]))
    return texts, ats, dead


def step_ctx(frames, extra_atoms=()):
    """(sequence variable, labels) of the innermost CASE branch, or an IF x = N frame."""
    for f in reversed(frames):
        if f["type"] == "case" and f.get("labels") and f["labels"] != ("else",):
            return f["var"], f["labels"]
        if f["type"] == "if" and f.get("cond") is not None:
            a = [x for x in atoms(f["cond"]) if x[0] == "eq"]
            if len(a) == 1 and not f.get("prev"):
                return a[0][1], (a[0][2],)
    for a in extra_atoms:
        if a[0] == "eq":
            return a[1], (a[2],)
    return None


def path_of(frames):
    return tuple((f["id"], f["branch"]) for f in frames if f["type"] in ("if", "case"))


class Cmd(object):
    def __init__(self, key, inst, block, spec, family, unit):
        self.key, self.inst, self.block, self.spec, self.family = key, inst, block, spec, family
        self.kind = spec["kind"]
        self.unit = unit
        self.file, self.routine, self.scope = unit.file, unit.routine, unit.scope
        self.axis = None          # normalised axis key
        self.axis_name = None
        self.axis_param = False
        self.calls = []           # call sites
        self.sites = []           # trigger sites (where the command can start)
        self.params = {}          # lower name -> [(expr, where)]
        self.outs = {}            # lower pin -> target
        self.move_type = None
        self.notes = []

    @property
    def where(self):
        return (self.calls or self.sites or [{"where": self.routine}])[0]["where"]

    def members(self, *groups):
        out = set()
        for g in groups:
            out |= {x.lower() for x in self.spec.get(g) or []}
        return out


def lookup_type(md, unit, inst):
    n = norm(inst)
    head = n.split(".")[0]
    t = md.types.get(unit.routine, {}).get(head)
    if t:
        return t[0], t[1]
    g = md.globals.get(head)
    if g:
        return g[0], "global"
    return None, None


def named_spec(table, typ):
    if not typ:
        return None, None
    b = base_type(typ)
    if b in table["named"]:
        return b, table["named"][b]
    return None, None


def collect(md):
    t = md.t
    cmds = {}
    assigns = []          # (unit, stmt) for dataflow and param assignments
    for u in md.units:
        if u.kind == "rll":
            continue
        for st in u.stmts:
            if st["kind"] == "assign":
                assigns.append((u, st))
                continue
            if st["kind"] != "call":
                continue
            name = st["inst"]
            up = norm(name).upper()
            if up in t["positional"] and not st["named"]:
                spec = t["positional"][up]
                ops = st["positional"]
                add_positional(md, cmds, u, st, up, spec, ops, frame_conds(st["frames"]), step_ctx(st["frames"]),
                               path_of(st["frames"]))
                continue
            typ = st.get("type")
            sec = None
            if not typ:
                typ, sec = lookup_type(md, u, name)
            block, spec = named_spec(t, typ)
            if not spec:
                b = base_type(typ)
                if b and b in t["_safety"] or (b or "").startswith("SF_"):
                    md.safety_seen.append({"name": "%s (%s)" % (name, b), "where": st["where"]})
                elif not typ:
                    m = re.match(r"(?i)^(MC_[A-Z]+)(?:_DB|_INSTANCE|_\d+)?$", norm(name).split(".")[-1])
                    if m and m.group(1).upper() in t["named"] and st["named"]:
                        block, spec = m.group(1).upper(), t["named"][m.group(1).upper()]
                        md.gaps.append({"name": "%s (%s)" % (name, st["where"]),
                                        "reason": "block type read from the instance name only (no declaration in "
                                                  "the files supplied); findings on it are marked unsure"})
                if not spec:
                    continue
            key = (u.scope if sec and sec != "global" else "*", norm(name))
            c = cmds.get(key)
            if c is None:
                c = cmds[key] = Cmd(key, name.strip().lstrip("#"), block, spec, "named", u)
                if not st.get("type") and not lookup_type(md, u, name)[0]:
                    c.notes.append("type inferred from the instance name")
            texts, ats, dead = frame_conds(st["frames"])
            call = {"where": st["where"], "unit": u, "conds": texts, "atoms": ats, "dead": dead,
                    "step": step_ctx(st["frames"]), "path": path_of(st["frames"]), "line": st["line"]}
            c.calls.append(call)
            for k, v in st["named"].items():
                c.params.setdefault(k, []).append((v, st["where"]))
            for k, v in st["outs"].items():
                c.outs[k] = v
            axis_names = [a.lower() for a in spec.get("axis", ["Axis"])]
            for a in axis_names:
                if a in st["named"]:
                    set_axis(md, c, u, st["named"][a])
            trig = [st["named"][p.lower()] for p in spec.get("trigger", []) if p.lower() in st["named"]]
            if trig:
                expr = " OR ".join("(%s)" % x for x in trig) if len(trig) > 1 else trig[0]
                c.sites.append(dict(call, trigger=expr, atoms=ats | atoms(expr),
                                    dead=dead or all(is_false(x) for x in trig)))
    # inputs set by assignment: fbMove.Execute := TRUE; fbMove.Position := 100.0;
    by_inst = {}
    for key, c in cmds.items():
        by_inst.setdefault(key[1], []).append(c)
    for u, st in assigns:
        tgt = norm(st["target"])
        if "." not in tgt:
            continue
        inst, member = tgt.rsplit(".", 1)
        for c in by_inst.get(inst, []):
            if c.key[0] not in ("*", u.scope):
                continue
            texts, ats, dead = frame_conds(st["frames"])
            c.params.setdefault(member, []).append((st["expr"], st["where"]))
            if member in [a.lower() for a in c.spec.get("axis", ["Axis"])]:
                set_axis(md, c, u, st["expr"])
            if member in [p.lower() for p in c.spec.get("trigger", [])]:
                c.sites.append({"where": st["where"], "unit": u, "conds": texts, "atoms": ats | atoms(st["expr"]),
                                "dead": dead or is_false(st["expr"]), "step": step_ctx(st["frames"]),
                                "path": path_of(st["frames"]), "trigger": st["expr"], "line": st["line"]})
    # ladder
    for u in md.units:
        if u.kind != "rll":
            continue
        for rung in u.rungs:
            text = rung.get("text") or ""
            where = "%s rung %s" % (u.routine, rung.get("number"))
            instrs = list(dm.ladder_instructions(text))
            for i, (mn, ops) in enumerate(instrs):
                if mn in t["positional"]:
                    before = instrs[:i]
                    texts, ats = ladder_conds(before)
                    sctx = None
                    for a in ats:
                        if a[0] == "eq":
                            sctx = (a[1], (a[2],))
                    add_positional(md, cmds, u, {"where": where, "line": rung.get("number"), "frames": []}, mn,
                                   t["positional"][mn], ops, (texts, ats, any(m_ == "AFI" for m_, _ in before)), sctx,
                                   ())
                elif mn.upper() in t["_safety"]:
                    md.safety_seen.append({"name": mn, "where": where})
    # FBD/CFC pass the axis from block to block: fbMove.Axis := fbPower.Axis
    for _ in range(4):
        for c in cmds.values():
            if c.axis and "." in c.axis.split(":", 1)[-1]:
                head, member = c.axis.split(":", 1)[-1].rsplit(".", 1)
                for o in cmds.values():
                    if o is not c and norm(o.inst) == head and o.axis and \
                            member in [a.lower() for a in o.spec.get("axis", ["Axis"])]:
                        c.axis, c.axis_name, c.axis_param = o.axis, o.axis_name, o.axis_param
                        break
    for c in cmds.values():
        if c.kind in MOTION_KINDS + STOP_KINDS + ("reset", "power", "disable") and not c.sites:
            for call in c.calls:
                if not [p for p in c.spec.get("trigger", []) if p.lower() in c.params]:
                    c.sites.append(dict(call, trigger=None))
    return cmds


def ladder_conds(before):
    texts, ats = [], set()
    for mn, ops in before:
        if mn not in LADDER_COND:
            continue
        texts.append("%s(%s)" % (mn, ",".join(ops)))
        if mn == "XIC" and ops:
            ats.add(("pos", norm(ops[0])))
        elif mn == "XIO" and ops:
            ats.add(("neg", norm(ops[0])))
        elif mn in ("EQU", "NEQ") and len(ops) == 2:
            a, b = ops
            if literal_value(b) is None and literal_value(a) is not None:
                a, b = b, a
            if literal_value(b) is not None:
                ats.add(("eq" if mn == "EQU" else "ne", norm(a), lit_key(b)))
    return texts, ats


def add_positional(md, cmds, u, st, mn, spec, ops, conds, sctx, path):
    names = spec["operands"]
    ctl_name = spec.get("control", "MotionControl")
    ctl_i = names.index(ctl_name) if ctl_name in names else 1
    if len(ops) <= ctl_i:
        md.gaps.append({"name": "%s at %s" % (mn, st["where"]), "reason": "fewer operands than expected; not read"})
        return
    ctl = ops[ctl_i]
    key = ("*", norm(ctl))
    c = cmds.get(key)
    if c is None:
        c = cmds[key] = Cmd(key, ctl.strip(), mn, spec, "positional", u)
    elif c.block != mn:
        c.notes.append("control tag %s is also used by %s at %s" % (ctl, mn, st["where"]))
    texts, ats, dead = conds
    call = {"where": st["where"], "unit": u, "conds": texts, "atoms": ats, "dead": dead, "step": sctx,
            "path": path, "line": st.get("line"), "trigger": " AND ".join(texts) or "TRUE"}
    c.calls.append(call)
    c.sites.append(dict(call))
    for i, v in enumerate(ops):
        if i < len(names):
            c.params.setdefault(names[i].lower(), []).append((v, st["where"]))
    if not spec.get("group"):
        set_axis(md, c, u, ops[0])
    else:
        c.axis = "*group*"
        c.axis_name = ops[0]
    mt = spec.get("move_type")
    if mt and len(ops) > names.index(mt["operand"]):
        v = ops[names.index(mt["operand"])].strip()
        lv = literal_value(v)
        val = str(int(lv)) if lv is not None and lv == int(lv) else None
        if val in mt["absolute"]:
            c.move_type = "absolute"
        elif val in mt["relative"]:
            c.move_type = "relative"
        else:
            c.move_type = "unknown"
            c.notes.append("MoveType %s is not a literal 0 (absolute) or 1 (incremental); treated as unknown" % v)


def set_axis(md, c, u, expr):
    toks = tokens(expr)
    if len(toks) != 1:
        return
    a = toks[0]
    head = a.split(".")[0]
    t = md.types.get(u.routine, {}).get(head)
    if t and t[1] and t[1] not in ("global",) and t[1] not in ("var_global", "var_external", "globalvars", "externalvars"):
        param = t[1] in ("inoutvars", "var_in_out", "inputvars", "var_input", "inout", "input", "in_out")
        key = "%s:%s" % (u.scope, a)
        c.axis, c.axis_name, c.axis_param = key, expr.strip().lstrip("#"), param
    else:
        c.axis, c.axis_name = a, expr.strip().lstrip("#")


# --------------------------------------------------------------------------
# Data flow (which variables are computed from which)
# --------------------------------------------------------------------------

class Flow(object):
    def __init__(self, md, cmds):
        self.src = {}      # target -> set of tokens it is computed from
        self.seq_vars = set()
        self.cleared = set()   # variables assigned FALSE / unlatched somewhere
        for u in md.units:
            if u.kind == "rll":
                for rung in u.rungs:
                    instrs = list(dm.ladder_instructions(rung.get("text") or ""))
                    for i, (mn, ops) in enumerate(instrs):
                        prior = [x for m_, o in instrs[:i] if m_ in LADDER_COND for op in o for x in tokens(op)]
                        if mn in ("OTE", "OTL", "OTU") and ops:
                            self.add(norm(ops[0]), prior)
                            if mn == "OTU":
                                self.cleared.add(norm(ops[0]))
                        elif mn in ("MOV", "MOVE", "COP") and len(ops) >= 2:
                            self.add(norm(ops[1]), prior + tokens(ops[0]))
                        elif mn in ("EQU", "NEQ"):
                            for a in (atoms_rll(mn, ops)):
                                self.seq_vars.add(a)
                continue
            for st in u.stmts:
                for f in st["frames"]:
                    if f["type"] == "case":
                        self.seq_vars.add(f["var"])
                texts, _, _ = frame_conds(st["frames"])
                ctl = [x for tx in texts for x in tokens(tx)]
                if st["kind"] == "assign":
                    tgt = norm(st["target"])
                    self.add(tgt, tokens(st["expr"]) + ctl)
                    if is_false(st["expr"]):
                        self.cleared.add(tgt)
                elif st["kind"] == "call":
                    inst = norm(st["inst"])
                    for k, v in st["outs"].items():
                        self.add(norm(v), ["%s.%s" % (inst, k)])

    def add(self, tgt, toks):
        self.src.setdefault(tgt, set()).update(toks)

    def closure(self, toks, depth=8):
        seen, todo = set(), [(t, 0) for t in toks]
        while todo:
            t, d = todo.pop()
            if t in seen:
                continue
            seen.add(t)
            if d >= depth or t in self.seq_vars:
                continue
            for x in self.src.get(t, ()):
                todo.append((x, d + 1))
        return seen


def atoms_rll(mn, ops):
    if len(ops) == 2:
        for a, b in (ops, ops[::-1]):
            if literal_value(b) is not None and literal_value(a) is None:
                return [norm(a)]
    return []


# --------------------------------------------------------------------------
# Sequences: steps and the assignments that move between them
# --------------------------------------------------------------------------

def sequences(md):
    """{(scope, var): [{"from": labels, "to": value|None, "toks": tokens of the condition, "text", "where"}]}
    plus {(scope, var): {label: [site-like dicts of every statement in that step]}}."""
    adv, members = {}, {}
    for u in md.units:
        if u.kind == "rll":
            for rung in u.rungs:
                instrs = list(dm.ladder_instructions(rung.get("text") or ""))
                where = "%s rung %s" % (u.routine, rung.get("number"))
                _, ats = ladder_conds(instrs)
                eqs = [a for a in ats if a[0] == "eq"]
                for a in eqs:
                    members.setdefault((u.scope, a[1]), {}).setdefault(a[2], []).append(
                        {"where": where, "toks": [x for _, o in instrs for op in o for x in tokens(op)]})
                for i, (mn, ops) in enumerate(instrs):
                    if mn in ("MOV", "MOVE") and len(ops) >= 2:
                        var = norm(ops[1])
                        frm = tuple(a[2] for a in eqs if a[1] == var)
                        if not frm:
                            continue
                        lv = literal_value(ops[0])
                        texts, _ = ladder_conds(instrs[:i])
                        adv.setdefault((u.scope, var), []).append({
                            "from": frm, "to": lit_key(ops[0]), "where": where,
                            "toks": [x for tx in texts for x in tokens(tx) if x != var], "text": " AND ".join(texts)})
            continue
        for st in u.stmts:
            sc = step_ctx(st["frames"])
            if sc:
                toks = tokens(st["text"])
                texts, _, _ = frame_conds(st["frames"])
                members.setdefault((u.scope, sc[0]), {})
                for lab in sc[1]:
                    members[(u.scope, sc[0])].setdefault(lab, []).append(
                        {"where": st["where"], "toks": toks + [x for tx in texts for x in tokens(tx)]})
            if st["kind"] != "assign":
                continue
            tgt = norm(st["target"])
            for k, f in enumerate(st["frames"]):
                own = (f["type"] == "case" and f["var"] == tgt and f.get("labels") and f["labels"] != ("else",))
                if not own and f["type"] == "if" and f.get("cond") is not None and not f.get("prev"):
                    a = [x for x in atoms(f["cond"]) if x[0] == "eq" and x[1] == tgt]
                    own = bool(a)
                if not own:
                    continue
                frm = f["labels"] if f["type"] == "case" else (next(x for x in atoms(f["cond"]) if x[0] == "eq" and x[1] == tgt)[2],)
                texts, _, _ = frame_conds(st["frames"], k + 1)
                lv = literal_value(st["expr"])
                to = lit_key(st["expr"]) if lv is not None else (norm(st["expr"]) if re.fullmatch(r"[\w.#\"]+", st["expr"].strip()) else None)
                adv.setdefault((u.scope, tgt), []).append({
                    "from": frm, "to": to, "where": st["where"],
                    "toks": [x for tx in texts for x in tokens(tx) if x != tgt], "text": " AND ".join(texts)})
    return adv, members


# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

class Ctx(object):
    def __init__(self, md, cmds):
        self.md, self.cmds = md, cmds
        self.flow = Flow(md, cmds)
        self.adv, self.members = sequences(md)
        self.by_axis = {}
        for c in cmds.values():
            if c.axis:
                self.by_axis.setdefault(c.axis, []).append(c)
        self.findings = []
        self.not_assessed = []

    def reads_member(self, c, members):
        """Places where inst.<member> is read (or bound with =>), for the given member names."""
        inst = norm(c.inst)
        hits = set()
        for k, v in c.outs.items():
            if k in members:
                hits.add(k)
        pat = re.compile(r"(?<![\w])(?:THIS\^\.)?#?\"?%s\"?\s*\.\s*(%s)\b(?!\s*:=)" % (
            re.escape(inst).replace(r"\.", r"\"?\s*\.\s*\"?"), "|".join(re.escape(m) for m in members) or "$^"), re.I)
        for _, txt in self.md.corpus:   # every file: a local instance can be read as POU.instance.Error
            for m in pat.finditer(prep(txt).replace('"', "")):
                hits.add(m.group(1).lower())
        return hits

    def status_tokens(self, c, groups=("complete", "busy", "aborted", "error")):
        inst = norm(c.inst)
        return {"%s.%s" % (inst, m) for m in c.members(*groups)}

    def site_tokens(self, site):
        toks = []
        for tx in site.get("conds") or []:
            toks += tokens(tx)
        if site.get("trigger"):
            toks += tokens(site["trigger"])
        return toks

    def axis_member_hit(self, toks, axis, group):
        out = []
        names = self.md.t["_members"][group]
        head = axis.split(":", 1)[-1]
        for tk in toks:
            if tk.startswith(head + ".") and tk.split(".")[-1] in names:
                out.append(tk)
        return out

    def axis_members_unknown(self, toks, axis):
        head = axis.split(":", 1)[-1]
        known = set()
        for g in ("power", "homed", "error", "limits"):
            known |= self.md.t["_members"][g]
        return [tk for tk in toks if tk.startswith(head + ".") and tk.split(".")[-1] not in known
                and tk.split(".")[-1] not in self.md.t["_members"]["status_paths"]]

    def add(self, check, sev, c, detail, reasoning, look_at, unsure=None, where=None, axis=None):
        conf = "unsure" if (unsure or any("inferred from the instance name" in n for n in (c.notes if c else []))) else "look"
        if conf == "unsure" and not unsure:
            unsure = "The block type was read from the instance name, not from a declaration."
        exp = []
        if check in EXPERIMENTAL_CHECKS:
            exp.append(EXPERIMENTAL_CHECKS[check])
        if c is not None and (c.spec.get("basis") or {}).get("experimental"):
            exp.append("Experimental: the %s row of the block table was not checked against vendor or standard "
                       "documentation." % c.block)
        basis = sorted((c.spec.get("basis") or {}).get("checked_against") or []) if c is not None else []
        self.findings.append({
            "check": check, "severity": sev, "confidence": conf, "title": TITLES[check],
            "experimental": bool(exp), "experimental_reason": " ".join(exp) or None,
            "basis": [self.md.t.get("doc_sources", {}).get(k, k) for k in basis],
            "file": c.file if c else None, "where": where or (c.where if c else None),
            "axis": axis or (c.axis_name if c else None), "block": c.block if c else None,
            "instance": c.inst if c else None, "detail": detail, "reasoning": reasoning, "why": WHY[check],
            "look_at": look_at, "unsure": unsure})


def is_absolute(c):
    if c.family == "positional":
        return c.move_type == "absolute"
    return c.kind == "move_abs"


def move_cmds(cs):
    return [c for c in cs if c.kind in MOVE_KINDS and (c.kind != "move" or c.move_type)]


def live_sites(c):
    return [s for s in c.sites if not s.get("dead")]


def check_ready(cx):
    for axis, cs in sorted(cx.by_axis.items()):
        if axis == "*group*":
            continue
        moves = [c for c in move_cmds(cs) if live_sites(c)]
        if not moves:
            continue
        powers = [c for c in cs if c.kind == "power"]
        name = moves[0].axis_name
        if not powers:
            if moves[0].axis_param:
                cx.not_assessed.append({"name": name, "reason": "axis comes in as a parameter of %s; its power-on may be "
                                                                "in the caller, which can't be tied to this axis by "
                                                                "reading" % moves[0].routine})
            else:
                c = moves[0]
                cx.add("move_before_ready", "medium", c,
                       "%s commands %s on %s, and no power-on (MC_Power, MSO) for %s is in the files read." % (
                           c.inst, c.block, name, name),
                       ["Found the moves: %s." % ", ".join("%s (%s) at %s" % (m.inst, m.block, m.where) for m in moves),
                        "Looked for a power-on command with %s as its axis in every POU and routine read: none." % name],
                       "Where %s is enabled: another program, a file not supplied, the drive itself, or nowhere." % name)
        elif all(not live_sites(p) for p in powers):
            c = moves[0]
            cx.add("move_before_ready", "medium", powers[0],
                   "Every power-on for %s has its enable at FALSE or inside a branch that never runs." % name,
                   ["Power-on commands: %s." % ", ".join("%s at %s (enable: %s)" % (
                       p.inst, p.where, "; ".join(s.get("trigger") or "?" for s in p.sites) or "?") for p in powers),
                    "Moves on the axis: %s." % ", ".join("%s at %s" % (m.inst, m.where) for m in moves)],
                   "Whether the axis is meant to be enabled elsewhere, or this is left from commissioning.",
                   axis=name)
        homes = [c for c in cs if c.kind == "home"]
        home_status = set()
        for h in homes:
            home_status |= cx.status_tokens(h, ("complete",))
        for c in moves:
            if not is_absolute(c):
                if c.kind == "move" and c.move_type == "unknown":
                    cx.not_assessed.append({"name": "%s at %s" % (c.inst, c.where),
                                            "reason": "move type is not a literal; homing before an absolute move not checked"})
                continue
            for s in live_sites(c):
                toks = cx.site_tokens(s)
                unknown = cx.axis_members_unknown(toks, axis)
                clo = cx.flow.closure(toks)
                ev = sorted(clo & home_status) + cx.axis_member_hit(clo, axis, "homed")
                if not ev and s.get("step"):
                    ev = seq_evidence(cx, c, s, home_status, axis)
                if not ev and s.get("sfc"):
                    ev = chart_evidence(cx, s, home_status, axis)
                if not ev and s["unit"].sfc:
                    ev = chart_evidence(cx, dict(s, sfc=s["unit"].sfc), home_status, axis)
                if ev:
                    continue
                if unknown:
                    cx.not_assessed.append({"name": "%s at %s" % (c.inst, s["where"]),
                                            "reason": "enabling logic reads %s, which the motion table does not "
                                                      "classify; homing condition not judged" % ", ".join(sorted(set(unknown)))})
                    continue
                trig = s.get("trigger") or "(no trigger read)"
                reasoning = ["Absolute move %s (%s) on %s at %s." % (c.inst, c.block, name, s["where"]),
                             "Enabling logic read: %s%s." % (trig, (" inside " + " AND ".join(s["conds"])) if s.get("conds") and s["unit"].kind != "rll" else ""),
                             "Followed the variables in it back through the assignments read (up to 8 steps): none "
                             "comes from a homing block's completion output or an axis homed status."]
                if homes:
                    reasoning.append("Homing commands for the axis exist (%s), but this move does not depend on them." %
                                     ", ".join("%s at %s" % (h.inst, h.where) for h in homes))
                else:
                    reasoning.append("No homing command (MC_Home, MAH) for %s is in the files read." % name)
                cx.add("move_before_ready", "medium" if homes else "low", c,
                       "Absolute move %s on %s can be started with no homing or referenced condition in its enabling logic." % (c.inst, name),
                       reasoning,
                       "Whether %s needs a reference before absolute moves (absolute encoder, drive-side referencing, "
                       "a reference kept across power cycles), and whether the move should wait for it." % name,
                       unsure="Whether an absolute move needs homing first depends on the encoder and the vendor. Siemens "
                              "documents a homed axis as a requirement for MC_MoveAbsolute on S7-1200; for the other "
                              "platforms it depends on configuration and was not confirmed here.",
                       where=s["where"])
                break


def seq_evidence(cx, c, s, status, axis):
    """Homing evidence on any advance into the move's sequence (coarse: any advance of that variable)."""
    var = s["step"][0]
    key = (c.scope if c.key[0] != "*" else s["unit"].scope, var)
    for a in cx.adv.get(key, []):
        clo = cx.flow.closure(a["toks"])
        ev = sorted(clo & status) + cx.axis_member_hit(clo, axis, "homed")
        if ev:
            return ev
    return []


def chart_evidence(cx, s, status, axis):
    cid = s["sfc"][0]
    info = cx.md.charts.get(cid) or {}
    for t in info.get("trans", []):
        clo = cx.flow.closure(tokens(trans_cond(cx, t) or ""))
        ev = sorted(clo & status) + cx.axis_member_hit(clo, axis, "homed")
        if ev:
            return ev
    return []


def trans_cond(cx, t):
    if t.get("cond"):
        return t["cond"]
    return None


def check_errors(cx):
    all_toks = set(x for _, txt in cx.md.corpus for x in tokens(txt))
    for c in sorted(cx.cmds.values(), key=lambda c: (c.file or "", c.where)):
        if c.kind in ("status", "other") or not c.calls:
            continue
        errs = c.members("error")
        if not errs:
            continue
        used = cx.reads_member(c, errs)
        if used:
            continue
        axis = c.axis or ""
        axis_ev = []
        for o in cx.by_axis.get(axis, []):
            if o is not c and (o.kind in ("power", "status") or "readaxiserror" in (o.block or "").lower()):
                if cx.reads_member(o, o.members("error")) or (o.kind == "status" and cx.reads_member(o, o.members("complete", "error"))):
                    axis_ev.append("%s (%s)" % (o.inst, o.block))
        if axis:
            axis_ev += cx.axis_member_hit(all_toks, axis, "error")
        names = "/".join(c.spec.get("error") or [])
        reasoning = ["%s (%s) on %s at %s." % (c.inst, c.block, c.axis_name or "an axis not read", c.where),
                     "Searched every file read for %s of %s, as a read or an output binding: none." % (names, c.inst)]
        if axis_ev:
            reasoning.append("Axis-level error handling is read: %s." % ", ".join(sorted(set(axis_ev))))
            cx.add("ignored_errors", "low", c, "%s's %s is not used; the axis error is read elsewhere." % (c.inst, names),
                   reasoning, "Whether a rejected command (bad parameter, wrong state) on %s shows up in the axis-level "
                              "error the code reads." % c.inst,
                   unsure="A command error such as an invalid parameter does not always put the axis into an error "
                          "state; whether the axis-level error covers it depends on the vendor and was not confirmed.")
        else:
            reasoning.append("No axis-level error (axis error members, MC_ReadAxisError, power block error) is read for "
                             "this axis either.")
            cx.add("ignored_errors", "medium", c, "%s's %s is never used." % (c.inst, names), reasoning,
                   "What should happen when %s reports an error: alarm, stop the sequence, reset path. The HMI or "
                   "comms may read it; that can't be seen here." % c.inst)


def check_wait(cx):
    reported = set()
    for c in sorted(cx.cmds.values(), key=lambda c: (c.file or "", c.where)):
        if c.kind not in SEQ_KINDS:
            continue
        status = cx.status_tokens(c)
        if c.spec.get("accepted"):
            status_acc = {"%s.%s" % (norm(c.inst), m.lower()) for m in c.spec["accepted"]}
        else:
            status_acc = set()
        for s in live_sites(c):
            if s.get("step"):
                sk = (s["unit"].scope, s["step"][0])
                res = walk_steps(cx, c, sk, s["step"][1], status, status_acc)
                if res and (c.key, res["where"]) not in reported:
                    reported.add((c.key, res["where"]))
                    cx.add("no_wait_for_done", "medium", c, res["detail"], res["reasoning"], res["look"],
                           where=res["where"], unsure=res.get("unsure"))
            sfc = s["unit"].sfc
            if sfc:
                info = cx.md.charts.get(sfc[0]) or {}
                outs = [t for t in info.get("trans", []) if t["from"] == sfc[1]]
                if not outs or info.get("gaps"):
                    continue
                bad = []
                for t in outs:
                    cond = trans_cond(cx, t)
                    if cond is None:
                        bad = []
                        break
                    clo = cx.flow.closure(tokens(cond))
                    if clo & status:
                        bad = []
                        break
                    bad.append((t, cond, bool(clo & status_acc)))
                if bad and (c.key, sfc) not in reported:
                    reported.add((c.key, sfc))
                    step_names = {x.lower() for x in info.get("steps", [])}
                    gated = any(tk for _, cond, _ in bad for tk in tokens(cond)
                                if not (tk.count(".") == 1 and tk.split(".")[0] in step_names))
                    cx.add("no_wait_for_done", "medium" if not gated or any(a for _, _, a in bad) else "low", c,
                           "Step %s starts %s, and no transition out of it uses %s's outputs." % (sfc[1], c.inst, c.inst),
                           ["%s (%s) is called in an action of step %s (%s)." % (c.inst, c.block, sfc[1], s["where"]),
                            "Transitions out of %s: %s." % (sfc[1], "; ".join("%s when %s" % (t["name"], cond) for t, cond, _ in bad)),
                            "None of these conditions, followed back through the assignments read, uses %s." % "/".join(
                                sorted(m for m in c.members("complete", "busy", "aborted", "error")))],
                           "Whether the sequence should leave %s only when %s reports completion (or an error). If a "
                           "condition is a sensor that confirms the motion finished, say so; it may be intended." % (sfc[1], c.inst),
                           where="%s step %s" % (sfc[0], sfc[1]))
        if status_acc and c.spec.get("dn_means_initiated"):
            dn = cx.reads_member(c, {m.lower() for m in c.spec["accepted"]})
            comp = c.members("complete")
            if dn and comp:
                cx.add("no_wait_for_done", "medium", c,
                       "%s.%s is used; for %s it means the instruction was started, not that the motion finished." % (
                           c.inst, "/".join(sorted(x.upper() for x in dn)), c.block),
                       ["%s is a %s control tag (%s)." % (c.inst, c.block, c.where),
                        "%s.%s is read in the code." % (c.inst, "/".join(sorted(x.upper() for x in dn))),
                        "The Logix instruction help documents DN as 'successfully initiated' and %s as the completion "
                        "bit for %s." % ("/".join(sorted(x.upper() for x in comp)), c.block)],
                       "Each place %s.DN is read: should it be %s.%s?" % (c.inst, c.inst, "/".join(sorted(x.upper() for x in comp))))


def walk_steps(cx, c, sk, labels, status, status_acc, depth=4):
    """Follow step advances from the step where c starts. Returns a finding dict or None."""
    advs = cx.adv.get(sk, [])
    steps_mem = cx.members.get(sk, {})
    axis = c.axis
    todo, seen = [(l, 0, []) for l in labels], set()
    while todo:
        lab, d, trail = todo.pop(0)
        if lab in seen or d > depth:
            continue
        seen.add(lab)
        if d > 0:
            here = [x for m in steps_mem.get(lab, []) for x in cx.flow.closure(m["toks"])]
            if set(here) & status:
                continue
            others = [o for o in cx.by_axis.get(axis, []) if o is not c and o.kind in SEQ_KINDS
                      for s in live_sites(o) if s.get("step") and (s["unit"].scope, s["step"][0]) == sk and lab in s["step"][1]]
            if others:
                o = others[0]
                return {"where": trail[-1]["where"],
                        "detail": "The sequence goes from step %s to step %s, which starts %s on %s, without checking "
                                  "that %s finished." % (labels[0], lab, o.inst, c.axis_name, c.inst),
                        "reasoning": ["%s (%s) is started in step %s of %s." % (c.inst, c.block, ", ".join(labels), sk[1])] +
                                     ["Advance at %s to %s on: %s." % (t["where"], t["to"], t["text"] or "no condition")
                                      for t in trail] +
                                     ["Step %s starts %s (%s) on the same axis." % (lab, o.inst, o.block),
                                      "No condition on the way, followed back through the assignments read, uses %s's "
                                      "%s." % (c.inst, "/".join(sorted(c.members("complete", "busy", "aborted", "error"))))],
                        "look": "Whether step %s should wait for %s to report completion (or an error) first." % (lab, c.inst)}
        for a in advs:
            if lab not in a["from"]:
                continue
            clo = cx.flow.closure(a["toks"])
            if clo & status:
                continue
            if a["to"] is None:
                continue
            if clo & status_acc and d == 0:
                continue   # reported by the DN rule
            todo.append((a["to"], d + 1, trail + [a]))
    if not cx.reads_member(c, c.members("complete", "busy", "aborted", "accepted")) \
            and c.members("complete", "busy", "aborted") and c.kind not in ("reset",):
        return {"where": c.where,
                "detail": "%s is started in a sequence (%s), and none of its completion or busy outputs is read anywhere." % (
                    c.inst, sk[1]),
                "reasoning": ["%s (%s) is started in step %s of %s." % (c.inst, c.block, ", ".join(labels), sk[1]),
                              "Searched every file read for %s of %s: none." % (
                                  "/".join(sorted(c.members("complete", "busy", "aborted"))), c.inst)],
                "look": "What tells the sequence that %s finished or was aborted." % c.inst}
    return None


def check_stop(cx):
    groups = {}
    for c in cx.cmds.values():
        if c.axis == "*group*" and c.kind in STOP_KINDS + DISABLE_KINDS:
            groups.setdefault(c.file, []).append(c)
    for axis, cs in sorted(cx.by_axis.items()):
        if axis == "*group*":
            continue
        moves = [c for c in move_cmds(cs) if live_sites(c)]
        if not moves:
            continue
        name = moves[0].axis_name
        stops = [c for c in cs if c.kind in STOP_KINDS + DISABLE_KINDS] + groups.get(moves[0].file, [])
        if not stops:
            if moves[0].axis_param:
                cx.not_assessed.append({"name": name, "reason": "axis comes in as a parameter of %s; its stop may be in "
                                                                "the caller" % moves[0].routine})
                continue
            powers = [p for p in cs if p.kind == "power" and any(s.get("trigger") and not is_true(s["trigger"])
                                                                 for s in live_sites(p))]
            c = moves[0]
            reasoning = ["Moves on %s: %s." % (name, ", ".join("%s (%s) at %s" % (m.inst, m.block, m.where) for m in moves)),
                         "Looked for MC_Stop, MC_Halt, MAS, MGS, MCS, MSF or MASD on %s in every file read: none." % name]
            if powers:
                reasoning.append("The power-on %s has a variable enable (%s); dropping it also ends motion, by the "
                                 "drive's or the vendor's disable reaction." % (powers[0].inst, powers[0].sites[0].get("trigger")))
            cx.add("no_stop_path", "low" if powers else "high", c,
                   "%s has moves and no stop or halt command in the files read." % name, reasoning,
                   "How a stop request or a sequence fault ends motion on %s in standard code. (A safety stop such as "
                   "STO or SS1 is outside this review.)" % name,
                   unsure=("What a power-off does while moving (ramp, coast, brake) is vendor- and drive-specific and "
                           "was not confirmed.") if powers else None, axis=name)
        elif all(not live_sites(s) for s in stops):
            c = stops[0]
            cx.add("no_stop_path", "high", c,
                   "Every stop or halt for %s has its trigger at FALSE or inside a branch that never runs." % name,
                   ["Stops: %s." % ", ".join("%s at %s (trigger: %s)" % (s.inst, s.where, "; ".join(x.get("trigger") or "?" for x in s.sites)) for s in stops)],
                   "Whether a stop request or a fault should reach one of them.", axis=name)


MOTION_PAIR_KINDS = ("move_abs", "move_rel", "move_vel", "move", "jog", "home", "sync")


def exclusive(cx, a, b):
    if a.get("dead") or b.get("dead"):
        return True
    sa, sb = a["unit"].sfc, b["unit"].sfc
    if sa and sb and sa[0] == sb[0] and sa[1] != sb[1]:
        return True
    if a["unit"] is b["unit"] or (a["unit"].uid == b["unit"].uid and a["unit"].kind == b["unit"].kind):
        pa, pb = a.get("path") or (), b.get("path") or ()
        for x, y in zip(pa, pb):
            if x != y:
                if x[0] == y[0]:
                    return True
                break
    if a.get("step") and b.get("step") and a["step"][0] == b["step"][0] and a["unit"].scope == b["unit"].scope \
            and set(a["step"][1]).isdisjoint(b["step"][1]):
        return True
    return atoms_conflict(a.get("atoms") or set(), b.get("atoms") or set())


def check_competing(cx):
    for axis, cs in sorted(cx.by_axis.items()):
        if axis == "*group*":
            continue
        cmds = [c for c in cs if c.kind in MOTION_PAIR_KINDS]
        done = set()
        for i, a in enumerate(cmds):
            for b in cmds[i:]:
                if (a.key, b.key) in done:
                    continue
                pairs = []
                sa_list, sb_list = live_sites(a), live_sites(b)
                for x_i, x in enumerate(sa_list):
                    for y_i, y in enumerate(sb_list):
                        if a is b and y_i <= x_i:
                            continue
                        if a is b and x["where"] == y["where"]:
                            continue
                        if exclusive(cx, x, y):
                            continue
                        tx, ty = cx.flow.closure(cx.site_tokens(x)), cx.flow.closure(cx.site_tokens(y))
                        if a is not b and (tx & cx.status_tokens(b) or ty & cx.status_tokens(a)):
                            continue
                        pairs.append((x, y))
                if not pairs:
                    continue
                done.add((a.key, b.key))
                x, y = pairs[0]
                if a is b:
                    detail = "%s is started from two places that can both be active: %s and %s." % (a.inst, x["where"], y["where"])
                else:
                    detail = "%s (%s) and %s (%s) can both command %s in the same scan." % (a.inst, a.block, b.inst, b.block, a.axis_name)
                cx.add("competing_commands", "high", a, detail,
                       ["%s at %s, enabled by: %s." % (a.inst, x["where"], describe_site(x)),
                        "%s at %s, enabled by: %s." % (b.inst, y["where"], describe_site(y)),
                        "No mutual exclusion found: not in different branches of one IF/CASE, not in different steps of "
                        "one sequence, no condition that is TRUE in one and FALSE in the other, and neither waits for "
                        "the other's outputs."],
                       "Whether these can really be active together (modes, HMI interlocks or other logic not visible "
                       "here) and which should win.",
                       unsure="What happens when two commands meet is vendor-specific: PLCopen blocks normally abort "
                              "the earlier command (buffer mode Aborting); other behaviour was not confirmed here.",
                       where=x["where"])


def describe_site(s):
    parts = []
    if s["unit"].kind != "rll" and s.get("conds"):
        parts.append("inside " + " AND ".join(s["conds"]))
    if s.get("step") and s["unit"].kind != "rll":
        parts.append("step %s = %s" % (s["step"][0], ", ".join(s["step"][1])))
    if s["unit"].sfc:
        parts.append("SFC step %s" % s["unit"].sfc[1])
    parts.append(s.get("trigger") or "no trigger read")
    return "; ".join(parts)


def check_values(cx):
    t = cx.md.t
    zero_ok = {x.lower() for x in t["dynamics_default"]["zero"]}
    neg_ok = {x.lower() for x in t["dynamics_default"]["negative"]}
    for c in sorted(cx.cmds.values(), key=lambda c: (c.file or "", c.where)):
        if c.kind not in MOVE_KINDS or not live_sites(c):
            continue
        lits, skipped = [], []
        for p in c.spec.get("literals") or []:
            for expr, where in c.params.get(p.lower(), []):
                v = literal_value(expr)
                if v is None:
                    continue
                if v == 0 and p.lower() in zero_ok:
                    skipped.append("%s := %s" % (p, expr))
                    continue
                if v < 0 and p.lower() in neg_ok:
                    skipped.append("%s := %s" % (p, expr))
                    continue
                lits.append("%s = %s (%s)" % (p, expr.strip(), where))
        if lits:
            reasoning = ["%s (%s) on %s." % (c.inst, c.block, c.axis_name or "?"), "Literal values: %s." % "; ".join(lits)]
            if skipped:
                reasoning.append("Not counted: %s (0 or a negative value can mean 'use the configured value' on some "
                                 "platforms)." % ", ".join(skipped))
            cx.add("hardcoded_motion_values", "low", c, "%s has literal %s." % (
                c.inst, ", ".join(sorted({l.split(" = ")[0] for l in lits}))), reasoning,
                "Whether these should come from a recipe, a parameter block or a limited HMI entry, and whether the "
                "values fit the axis configuration.")
    # travel limits, per axis with moves
    t_lim = t["_members"]["limits"]
    corpus_toks = set(x for _, txt in cx.md.corpus for x in tokens(txt))
    for axis, cs in sorted(cx.by_axis.items()):
        if axis == "*group*":
            continue
        moves = [c for c in move_cmds(cs) if live_sites(c)]
        if not moves:
            continue
        ev = []
        head = axis.split(":", 1)[-1]
        ev += [tk for tk in corpus_toks if tk.startswith(head + ".") and tk.split(".")[-1] in t_lim]
        for c in cs:
            for p in c.spec.get("limit_inputs") or []:
                for expr, _ in c.params.get(p.lower(), []):
                    if literal_value(expr) is None and not is_true(expr) and not is_false(expr):
                        ev.append("%s.%s := %s" % (c.inst, p, expr))
            if c.spec.get("limit_evidence"):
                ev.append("%s (%s)" % (c.inst, c.block))
        for c in moves:
            for p in c.spec.get("position") or []:
                for expr, _ in c.params.get(p.lower(), []):
                    if re.search(r"(?i)\b(LIMIT|MIN|MAX)\s*\(", expr):
                        ev.append("%s %s := %s" % (c.inst, p, expr))
                        continue
                    for tk in tokens(expr):
                        if limited(cx, tk):
                            ev.append("%s is limited or compared in the code" % tk)
        if ev:
            continue
        c = moves[0]
        cx.add("no_travel_limit_handling", "low", c,
               "No travel-limit handling for %s is visible in the code read." % c.axis_name,
               ["Moves on %s: %s." % (c.axis_name, ", ".join("%s at %s" % (m.inst, m.where) for m in moves)),
                "Looked for: limit-switch enables on the power block (Enable_Positive/Enable_Negative), axis limit "
                "status members, parameter reads or writes, and target positions passed through LIMIT/MIN/MAX or "
                "compared before the move: none found."],
               "That software limits and limit switches are set in the axis and drive configuration (not part of the "
               "code read), and what the sequence does when one trips.", axis=c.axis_name)


def limited(cx, tok):
    t = re.escape(tok.split(".")[-1])
    rx = re.compile(r"(?i)(?:\b(?:LIMIT|MIN|MAX|LIM|GRT|LES|GEQ|LEQ)\s*\([^;)]*\b%s\b|\b%s\b\s*(?:<|>|<=|>=)"
                    r"|(?:<|>|<=|>=)\s*\b%s\b)" % (t, t, t))
    for _, txt in cx.md.corpus:
        if rx.search(txt):
            return True
    return False


def check_recovery(cx):
    for axis, cs in sorted(cx.by_axis.items()):
        if axis == "*group*":
            continue
        resets = [c for c in cs if c.kind == "reset" and live_sites(c)]
        homes = [c for c in cs if c.kind == "home"]
        if not resets or not homes:
            continue
        name = resets[0].axis_name
        reset_toks = set()
        for r in resets:
            reset_toks |= {"%s.%s" % (norm(r.inst), m) for m in r.members("complete", "busy", "error")}
            for s in live_sites(r):
                reset_toks |= set(cx.site_tokens(s))
        err_toks = set()
        for o in cs:
            err_toks |= {"%s.%s" % (norm(o.inst), m) for m in o.members("error")}
        ev = []
        for h in homes:
            for s in live_sites(h):
                clo = cx.flow.closure(cx.site_tokens(s))
                if clo & (reset_toks | err_toks):
                    ev.append("%s's trigger uses %s" % (h.inst, ", ".join(sorted(clo & (reset_toks | err_toks)))))
                if cx.axis_member_hit(clo, axis, "error"):
                    ev.append("%s's trigger uses the axis error" % h.inst)
        for p in [c for c in cs if c.kind == "power"]:
            for s in live_sites(p):
                clo = cx.flow.closure(cx.site_tokens(s))
                if clo & (reset_toks | err_toks):
                    ev.append("%s's enable uses %s" % (p.inst, ", ".join(sorted(clo & (reset_toks | err_toks)))))
        # the homed state the moves rely on: a live axis member, or a flag that is cleared somewhere
        home_status = set()
        for h in homes:
            home_status |= cx.status_tokens(h, ("complete",))
        for m in move_cmds(cs):
            for s in live_sites(m):
                clo = cx.flow.closure(cx.site_tokens(s))
                if cx.axis_member_hit(clo, axis, "homed"):
                    ev.append("%s depends on the axis's own homed status" % m.inst)
        for var, src in cx.flow.src.items():
            if src & home_status and var in cx.flow.cleared:
                ev.append("%s (from homing) is cleared in the code" % var)
        # sequences: from the reset's step, a path to a step with a homing command
        for r in resets:
            for s in live_sites(r):
                if s.get("step") and path_to_home(cx, (s["unit"].scope, s["step"][0]), s["step"][1], homes):
                    ev.append("the sequence goes from %s's step to a homing step" % r.inst)
        if ev:
            continue
        r = resets[0]
        cx.add("fault_recovery", "low", r,
               "%s resets %s, and nothing visible re-homes or re-checks the reference afterwards." % (r.inst, name),
               ["Resets: %s." % ", ".join("%s (%s) at %s" % (x.inst, x.block, x.where) for x in resets),
                "Homing commands: %s, so the code requires homing." % ", ".join("%s at %s" % (h.inst, h.where) for h in homes),
                "Neither the homing trigger nor the power-on enable depends on the reset or on an error output; no "
                "homed flag is cleared; no sequence path leads from the reset to a homing step."],
               "Whether a fault on %s can lose the reference (incremental encoder, drive disabled, power cycle) and "
               "whether the moves after a reset should wait for a new homing run." % name,
               unsure="Whether a fault, a reset or a disable loses the reference depends on the drive, the encoder "
                      "and the vendor (Siemens and Logix document that some of these clear the homed status); it "
                      "was not confirmed for this axis.", axis=name)


def path_to_home(cx, sk, labels, homes, depth=10):
    home_steps = set()
    for h in homes:
        for s in live_sites(h):
            if s.get("step") and (s["unit"].scope, s["step"][0]) == sk:
                home_steps |= set(s["step"][1])
    todo, seen = [(l, 0) for l in labels], set()
    while todo:
        lab, d = todo.pop()
        if lab in home_steps and d > 0:
            return True
        if lab in seen or d > depth:
            continue
        seen.add(lab)
        for a in cx.adv.get(sk, []):
            if lab in a["from"] and a["to"]:
                todo.append((a["to"], d + 1))
    return False


# --------------------------------------------------------------------------
# Driver and report
# --------------------------------------------------------------------------

def analyse(projects, table=None):
    table = table or load_table()
    md = build_model(projects, table)
    cmds = collect(md)
    cx = Ctx(md, cmds)
    for c in cmds.values():
        if not c.axis and c.kind not in ("status", "other"):
            cx.not_assessed.append({"name": "%s (%s) at %s" % (c.inst, c.block, c.where),
                                    "reason": "the axis it drives could not be read"})
    check_ready(cx)
    check_errors(cx)
    check_wait(cx)
    check_stop(cx)
    check_competing(cx)
    check_values(cx)
    check_recovery(cx)
    seen, uniq = set(), []
    for f in cx.findings:
        k = (f["check"], f["where"], f["detail"])
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    order = list(TITLES)
    uniq.sort(key=lambda f: (SEV_ORDER[f["severity"]], order.index(f["check"]), f["file"] or "", f["where"] or ""))
    for i, f in enumerate(uniq, 1):
        f["id"] = "M%d" % i
    axes = {}
    for c in cmds.values():
        if c.axis and c.axis != "*group*":
            axes.setdefault(c.axis_name, set()).add("%s (%s)" % (c.inst, c.block))
    counts = {s: sum(1 for f in uniq if f["severity"] == s) for s in ("high", "medium", "low")}
    counts["experimental"] = sum(1 for f in uniq if f["experimental"])
    na, seen_na = [], set()
    for x in cx.not_assessed + md.gaps:
        k = (x["name"], x["reason"])
        if k not in seen_na:
            seen_na.add(k)
            na.append(x)
    return {"tool": "rungstone/motion_check", "label": LABEL, "scope": SCOPE_NOTE, "summary": counts,
            "axes": {k: sorted(v) for k, v in sorted(axes.items())},
            "commands": len(cmds), "findings": uniq,
            "excluded_safety": md.excluded,
            "safety_functions_seen": md.safety_seen,
            "not_assessed": na,
            "limits": [LABEL, SCOPE_NOTE, NO_ALL_CLEAR,
                       "Only the files supplied are read: HMI, comms, drive parameters, axis configuration and other "
                       "controllers are invisible, and indirect addressing or pointers can hide readers and writers.",
                       "Where vendors differ or a semantic could not be confirmed, the finding is marked unsure.",
                       EXPERIMENTAL_NOTE,
                       "These checks were tested on authored example files only, not on real machines or customer "
                       "projects."]}


def cell(s):
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def to_markdown(res, title):
    s = res["summary"]
    out = ["# Motion review: %s" % title, "",
           "> %s Every item is something to look at, with the reasoning shown; the engineer who owns the machine "
           "decides each one." % LABEL, "", "> %s" % SCOPE_NOTE, ""]
    if res["excluded_safety"]:
        out += ["**Not reviewed (safety-related, excluded):** " + ", ".join(cell(x["name"]) for x in res["excluded_safety"]), ""]
    if res["safety_functions_seen"]:
        out += ["**Safety motion functions seen in standard code, not reviewed:** " +
                ", ".join("%s (%s)" % (cell(x["name"]), cell(x["where"])) for x in res["safety_functions_seen"]), ""]
    if res["axes"]:
        out += ["**Axes and the motion commands read:**", ""] + ["- %s: %s" % (cell(a), ", ".join(v)) for a, v in res["axes"].items()] + [""]
    else:
        out += ["No motion commands were found in the files read.", ""]
    out += ["%d high, %d medium, %d low (%d of them experimental)." % (s["high"], s["medium"], s["low"],
                                                                      s["experimental"]), ""]
    if res["findings"]:
        out += ["| # | Severity | Look at | Axis | Where | Confidence |", "|---|---|---|---|---|---|"]
        for f in res["findings"]:
            out.append("| %s | %s | %s | %s | %s | %s |" % (f["id"], f["severity"], cell(f["detail"]), cell(f["axis"]),
                                                           cell("%s (%s)" % (f["where"], os.path.basename(f["file"] or ""))),
                                                           f["confidence"] + (", experimental" if f["experimental"] else "")))
        out += ["", "## Reasoning", ""]
        for f in res["findings"]:
            out += ["### %s. Look at%s: %s" % (f["id"], " (experimental)" if f["experimental"] else "", f["title"]), "",
                    "- **Where:** %s, %s" % (f["where"], f["file"]),
                    "- **Axis:** %s; **block:** %s %s" % (f["axis"], f["instance"], "(%s)" % f["block"] if f["block"] else ""),
                    "- **What:** %s" % f["detail"],
                    "- **Why it is worth a look:** %s" % f["why"],
                    "- **Traced by reading:**"] + ["  %d. %s" % (i, r) for i, r in enumerate(f["reasoning"], 1)]
            if f.get("unsure"):
                out.append("- **Unsure:** %s" % f["unsure"])
            if f.get("experimental"):
                out.append("- **Experimental:** %s" % f["experimental_reason"])
            elif f.get("basis"):
                out.append("- **Block checked against:** %s" % "; ".join(f["basis"]))
            out += ["- **For the engineer:** %s" % f["look_at"], ""]
    if res["not_assessed"]:
        out += ["## Not assessed", ""] + ["- %s: %s" % (cell(x["name"]), cell(x["reason"])) for x in res["not_assessed"]] + [""]
    out += ["## Limits", ""] + ["- " + l for l in res["limits"]]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--md")
    ap.add_argument("--title")
    ap.add_argument("-o", "--out")
    ap.add_argument("--allow-suspected", action="append", default=[])
    a = ap.parse_args(argv)
    res = analyse(dm.load_projects(a.files, a.allow_suspected))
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
