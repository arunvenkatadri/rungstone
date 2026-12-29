"""
motion_check.py - read-only review of code that commands servo axes through standard motion blocks.

Reads anything parse_project.py reads (or its parsed.json): Structured Text and SCL, the graphical
languages through their exact graph text (LD, FBD, CFC; SFC steps, actions and transitions), and
Logix ladder. It finds the motion commands (PLCopen MC_* blocks and the Beckhoff, CODESYS SoftMotion
and Siemens technology-object variants, and Rockwell MSO, MAH, MAM, MAJ, MAS, MAFR and relatives,
from motion_blocks.json) and the axis each one drives, then looks for:

  ignored_errors          a block's Error/ErrorID (Logix .ER/.ERR) is not used anywhere
  hardcoded_motion_values literal position, velocity or acceleration values in a move

These are the two checks that held up when an independent review ran them on real open-licence
projects (references/motion-checks.md, "Verification"). Rockwell rows and findings are experimental:
the Rockwell documentation could not be opened by an independent reader.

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
from _shared import mdtext as mt, textsniff  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE_PATH = os.path.join(HERE, "motion_blocks.json")

SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
MOVE_KINDS = ("move_abs", "move_rel", "move_vel", "move", "jog", "sync")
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

EXPERIMENTAL_NOTE = ("Findings marked experimental rest on a block row that could not be checked against vendor or "
                     "standard documentation by an independent reader (every Rockwell instruction is in this group); "
                     "see 'Verification' in references/motion-checks.md.")

TITLES = {
    "ignored_errors": "Motion block error output not used",
    "hardcoded_motion_values": "Hard-coded motion values",
}
WHY = {
    "ignored_errors": "A rejected or aborted motion command reports it on Error/ErrorID (Logix: .ER and .ERR). If "
                      "nothing reads them, the sequence can wait forever or carry on as if the move happened.",
    "hardcoded_motion_values": "Literal positions and dynamics are hard to find and change, and are not limited "
                               "anywhere the operator or a recipe can see.",
}


def load_table(path=TABLE_PATH):
    with open(path, encoding="utf-8") as f:
        t = json.load(f)
    t["named"] = {k: v for k, v in t["named"].items() if not k.startswith("_")}
    t["positional"] = {k: v for k, v in t["positional"].items() if not k.startswith("_")}
    lower = lambda xs: {x.lower() for x in xs}  # noqa: E731
    am = t["axis_members"]
    t["_members"] = {"error": lower(am["error"])}
    t["_axis_types"] = {x.upper() for x in t["axis_types"]}
    t["_safety"] = {x.upper() for x in t["safety_functions"]}
    return t


# --------------------------------------------------------------------------
# Expressions and tokens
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


def ident(tok):
    """Like norm, but array indices stay part of the name: ax[1] and ax[2] are different axes."""
    t = re.sub(r"\s+", "", tok or "")
    t = re.sub(r"(?i)^this\^\.", "", t)
    return t.replace("#", "").replace('"', "").lower()


INDEX_RE = re.compile(r"\[([^\]]*)\]")


def same_elem(a, b):
    """True when two names can refer to the same variable: equal, or equal apart from an index that is not a
    literal in one of them (ax[i] may be ax[1]). Used only where a match hides or softens a finding."""
    if a == b:
        return True
    if INDEX_RE.sub("[]", a) != INDEX_RE.sub("[]", b):
        return False
    for x, y in zip(INDEX_RE.findall(a), INDEX_RE.findall(b)):
        if x != y and literal_value(x) is not None and literal_value(y) is not None:
            return False
    return True


def tokens(expr, keep_index=False):
    s = prep(expr)
    out = []
    for m in TOKEN_RE.finditer(s):
        tok = m.group(0)
        head = re.split(r"[.\[\s]", tok.lstrip("#").replace("THIS^.", ""), 1)[0].strip('"')
        if head.upper() in KEYWORDS:
            continue
        if s[m.end():].lstrip().startswith("(") and "." not in tok:
            continue   # function or block call name
        out.append(ident(tok) if keep_index else norm(tok))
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














# --------------------------------------------------------------------------
# Code units: every piece of code becomes statements with their context
# --------------------------------------------------------------------------

class Unit(object):
    def __init__(self, uid, file, routine, scope, kind, language):
        self.uid, self.file, self.routine, self.scope, self.kind, self.language = uid, file, routine, scope, kind, language
        self.stmts = []


def strip_comments(text):
    text = dm.PAREN_COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)),
                                   textsniff.settle_comments(text))
    text = dm.SLASH_COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    text = re.sub(r"//[^\n]*", lambda m: " " * len(m.group(0)), text)
    text = dm.SINGLE_QUOTED_RE.sub(lambda m: "''" + " " * (len(m.group(0)) - 2), text)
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
    """Element type: ARRAY[1..3] OF Tc2_MC2.MC_Power -> MC_POWER; REFERENCE TO / POINTER TO are dropped."""
    t = (t or "").upper().strip()
    t = re.sub(r"^ARRAY\s*\[[^\]]*\]\s*OF\s+", "", t)
    t = re.sub(r"^(?:REFERENCE|POINTER)\s+TO\s+", "", t)
    t = t.split(".")[-1].strip().strip('"')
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
        self.unread = []          # files that produced no routines: not read as PLC code
        self.unread_decls = []    # (file, line, text, names): motion block declarations the parser did not read
        self.pou_files = {}       # POU name lower -> set of files that define it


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
        for e in pr.get("excluded_safety") or []:
            md.excluded.append({"name": e.get("name"), "reason": e.get("reason"), "file": pr.get("file")})
        for tg in pr.get("tags") or []:
            if tg.get("name"):
                md.globals[tg["name"].lower()] = (base_type(tg.get("data_type")), (tg.get("scope") or "global"))
        routines = pr.get("routines") or []
        if not routines:
            md.unread.append(pr.get("file"))
        for r in routines:
            if not r.get("program") and r.get("name"):
                md.pou_files.setdefault(r["name"].lower(), set()).add(pr.get("file"))
        by_name = {}
        for r in routines:
            by_name.setdefault(r.get("name"), r)
        # SFC charts: their transitions and embedded action bodies are read below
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
                if (r.get("kind") or "") in ("transition", "sfc_transition"):
                    md.corpus.append((scope, "\n".join(l.get("text") or "" for l in lines)))
                    continue
                pieces = [(l.get("number"), l.get("text") or "") for l in lines]
                u = Unit(rid, pr.get("file"), rid, scope, "st", r.get("language") or "ST")
                text = "\n".join(t for _, t in pieces)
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
                                         "st", "ST")
                                scan_st(body, lambda p: 1, u, lambda ln, w=u.uid: w)
                                md.units.append(u)
                                md.corpus.append((scope, strip_comments(body)))
                    continue
                text = net.get("text") or ""
                if not text:
                    continue
                if (net.get("language") or r.get("language") or "").upper() in ("SCL", "STL", "ST") and not g:
                    u = Unit(rid, pr.get("file"), rid, scope, "st", "SCL")
                    scan_st(text, lambda p: net.get("number"), u, lambda ln, rid=rid, k=net.get("number"): "%s network %s" % (rid, k))
                    md.units.append(u)
                    md.corpus.append((scope, strip_comments(text)))
                    continue
                u = Unit(rid, pr.get("file"), rid, scope, "net", net.get("language") or r.get("language") or "")
                body_lines = [ln for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("(*")]
                for ln in body_lines:
                    st = make_stmt(re.sub(r"<[^>]*>", "", ln.strip().rstrip(";")), net.get("number"), [], u,
                                   lambda x, rid=rid, k=net.get("number"): "%s network %s" % (rid, k))
                    u.stmts.append(st)
                md.units.append(u)
                md.corpus.append((scope, "\n".join(body_lines)))
            if r.get("rungs"):
                u = Unit(rid, pr.get("file"), rid, scope, "rll", r.get("language") or "RLL")
                u.rungs = r["rungs"]
                md.units.append(u)
                md.corpus.append((scope, "\n".join(x.get("text") or "" for x in r["rungs"])))
            for g in r.get("graph_gaps") or []:
                md.gaps.append({"name": rid, "reason": "not read from the export: %s" % g})
        if routines:
            unread_declarations(md, pr, routines)
    return md


DECL_SCAN_RE = re.compile(r'(?<![\w.#"])([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*(?:AT\s+%\S+\s*)?:(?!=)\s*'
                          r'((?:ARRAY\s*\[[^\]]*\]\s*OF\s+|(?:REFERENCE|POINTER)\s+TO\s+)?"?[A-Za-z_][\w.]*"?)'
                          r'\s*(?::=[^;]*)?;', re.I)
# a TYPE too: the lines of a data type excluded as safety-related are skipped like an excluded block's
POU_HEAD_RE = re.compile(r'^\s*(?:PROGRAM|FUNCTION_BLOCK|FUNCTION|TYPE)\s+"?([A-Za-z_]\w*)', re.I)


def unread_declarations(md, pr, routines):
    """Declarations of motion blocks in the file's text that the parser did not read (a comma list such as
    mvA, mvB : MC_MoveAbsolute). Those blocks have no known type and are not
    reviewed, so they are listed rather than silently skipped. Excluded safety POUs are not looked at."""
    path = pr.get("file")
    if not path or not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = strip_comments(f.read())
    except (OSError, ValueError):
        return
    known = set(md.globals)
    for r in routines:
        known.update(var_types(r))
    for dt in pr.get("data_types") or []:
        known.update((m.get("name") or "").lower() for m in dt.get("members") or [])
    excluded = [(e.get("name") or "").lower() for e in pr.get("excluded_safety") or [] if e.get("name")]
    pou = None
    for n, line in enumerate(text.splitlines(), 1):
        h = POU_HEAD_RE.match(line)
        if h:
            pou = h.group(1).lower()
        if pou and any(pou in x or x in pou for x in excluded):
            continue
        for m in DECL_SCAN_RE.finditer(line):
            if base_type(m.group(2)) not in md.t["named"]:
                continue
            names = [x.strip() for x in m.group(1).split(",")]
            missing = [x for x in names if x.lower() not in known]
            if missing:
                md.unread_decls.append((path, n, re.sub(r"\s+", " ", m.group(0)), missing))


# --------------------------------------------------------------------------
# Commands and sites
# --------------------------------------------------------------------------

def frame_conds(frames):
    """Condition texts around a statement, and whether it sits in dead code (IF FALSE, or after an ELSIF TRUE)."""
    texts, dead = [], False
    for f in frames:
        if f["type"] == "if":
            if f.get("cond") is not None:
                texts.append(f["cond"])
                if is_false(f["cond"]):
                    dead = True
            for p in f.get("prev") or []:
                texts.append("NOT (%s)" % p)
                if is_true(p):
                    dead = True
    return texts, dead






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
                add_positional(md, cmds, u, st, up, spec, ops, frame_conds(st["frames"]))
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
            key = (u.scope if sec and sec != "global" else "*", ident(name))
            c = cmds.get(key)
            if c is None:
                c = cmds[key] = Cmd(key, name.strip().lstrip("#"), block, spec, "named", u)
                if not st.get("type") and not lookup_type(md, u, name)[0]:
                    c.notes.append("type inferred from the instance name")
            texts, dead = frame_conds(st["frames"])
            call = {"where": st["where"], "unit": u, "conds": texts, "dead": dead, "line": st["line"]}
            c.calls.append(call)
            for k, v in st["named"].items():
                c.params.setdefault(k, []).append((v, st["where"]))
            for k, v in st["outs"].items():
                if v:   # Error =>, binds the output to nothing: not a read
                    c.outs[k] = v
            axis_names = [a.lower() for a in spec.get("axis", ["Axis"])]
            for a in axis_names:
                if a in st["named"]:
                    set_axis(md, c, u, st["named"][a])
            trig = [st["named"][p.lower()] for p in spec.get("trigger", []) if p.lower() in st["named"]]
            if trig:
                expr = " OR ".join("(%s)" % x for x in trig) if len(trig) > 1 else trig[0]
                c.sites.append(dict(call, trigger=expr, dead=dead or all(is_false(x) for x in trig)))
    # inputs set by assignment: fbMove.Execute := TRUE; fbMove.Position := 100.0;
    by_inst = {}
    for key, c in cmds.items():
        by_inst.setdefault(key[1], []).append(c)
    for u, st in assigns:
        tgt = ident(st["target"])
        if "." not in tgt:
            continue
        inst, member = tgt.rsplit(".", 1)
        for c in [c for k, cs in by_inst.items() if same_elem(k, inst) for c in cs]:
            if c.key[0] not in ("*", u.scope):
                continue
            texts, dead = frame_conds(st["frames"])
            c.params.setdefault(member, []).append((st["expr"], st["where"]))
            if member in [a.lower() for a in c.spec.get("axis", ["Axis"])]:
                set_axis(md, c, u, st["expr"])
            if member in [p.lower() for p in c.spec.get("trigger", [])]:
                c.sites.append({"where": st["where"], "unit": u, "conds": texts, "dead": dead or is_false(st["expr"]),
                                "trigger": st["expr"], "line": st["line"]})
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
                    texts = ["%s(%s)" % (m_, ",".join(o)) for m_, o in before if m_ in LADDER_COND]
                    add_positional(md, cmds, u, {"where": where, "line": rung.get("number"), "frames": []}, mn,
                                   t["positional"][mn], ops, (texts, any(m_ == "AFI" for m_, _ in before)))
                elif mn.upper() in t["_safety"]:
                    md.safety_seen.append({"name": mn, "where": where})
    # FBD/CFC pass the axis from block to block: fbMove.Axis := fbPower.Axis
    for _ in range(4):
        for c in cmds.values():
            if c.axis and "." in c.axis.split(":", 1)[-1]:
                head, member = c.axis.split(":", 1)[-1].rsplit(".", 1)
                for o in cmds.values():
                    if o is not c and ident(o.inst) == head and o.axis and \
                            member in [a.lower() for a in o.spec.get("axis", ["Axis"])]:
                        c.axis, c.axis_name, c.axis_param = o.axis, o.axis_name, o.axis_param
                        break
    for c in cmds.values():
        if c.kind in MOVE_KINDS and not c.sites:
            for call in c.calls:
                if not [p for p in c.spec.get("trigger", []) if p.lower() in c.params]:
                    c.sites.append(dict(call, trigger=None))
    return cmds




def add_positional(md, cmds, u, st, mn, spec, ops, conds):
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
    texts, dead = conds
    call = {"where": st["where"], "unit": u, "conds": texts, "dead": dead, "line": st.get("line"),
            "trigger": " AND ".join(texts) or "TRUE"}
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


def set_axis(md, c, u, expr):
    toks = tokens(expr, keep_index=True)
    if len(toks) != 1:
        return
    a = toks[0]
    head = re.split(r"[.\[]", a, 1)[0]
    t = md.types.get(u.routine, {}).get(head)
    if t and t[1] and t[1] not in ("global",) and t[1] not in ("var_global", "var_external", "globalvars", "externalvars"):
        # Passed in, or held by reference or pointer: the axis belongs to the caller, which is not traced.
        param = t[1] in ("inoutvars", "var_in_out", "inputvars", "var_input", "inout", "input", "in_out") or \
            bool(re.match(r"(?i)^\s*(?:REFERENCE|POINTER)\s+TO\b", t[0] or ""))
        key = "%s:%s" % (u.scope, a)
        c.axis, c.axis_name, c.axis_param = key, expr.strip().lstrip("#"), param
    else:
        c.axis, c.axis_name = a, expr.strip().lstrip("#")


# --------------------------------------------------------------------------
# Data flow (which variables are computed from which)
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Sequences: steps and the assignments that move between them
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

class Ctx(object):
    def __init__(self, md, cmds):
        self.md, self.cmds = md, cmds
        self.by_axis = {}
        for c in cmds.values():
            if c.axis:
                self.by_axis.setdefault(c.axis, []).append(c)
        self.findings = []
        self.not_assessed = []

    def reads_member(self, c, members):
        """Places where inst.<member> is read (or bound with =>), for the given member names. For an element of
        an array of blocks, a read of an element that may be the same one counts (mv[i].Error may read mv[1].Error),
        which can only hide a finding; mv[1].Error does not count for mv[2]. An output bound to nothing (Error =>,)
        is not a read."""
        inst = norm(c.inst)
        hits = set()
        for k, v in c.outs.items():
            if k in members and v.strip():
                hits.add(k)
        idx = r"(?:\s*\[[^\]]*\])?"
        name = (idx + r"\"?\s*\.\s*\"?").join(re.escape(part) for part in inst.split("."))
        pat = re.compile(r"(?<![\w])(?:THIS\^\.)?#?\"?(%s%s)\"?\s*\.\s*(%s)\b(?!\s*:=)" % (
            name, idx, "|".join(re.escape(m) for m in members) or "$^"), re.I)
        me = ident(c.inst)
        for _, txt in self.md.corpus:   # every file: a local instance can be read as POU.instance.Error
            for m in pat.finditer(prep(txt).replace('"', "")):
                if same_elem(ident(m.group(1)), me):   # pw[1].Error is not a read of pw[2]'s error
                    hits.add(m.group(2).lower())
        return hits

    def axis_member_hit(self, toks, axis, group=None, pred=None):
        """Read tokens that name a member of this axis: a recognised member of the group, or any member for which
        pred(last name) is true."""
        out = []
        names = self.md.t["_members"][group] if group else ()
        head = axis.split(":", 1)[-1]
        for tk in toks:
            parts = tk.split(".")
            hit = parts[-1] in names if group else pred(parts[-1])
            if hit and any(same_elem(".".join(parts[:i]), head) for i in range(1, len(parts))):
                out.append(tk)
        return out

    def on_axis(self, axis):
        """Commands that can drive this axis (ax[i] may be ax[1])."""
        return [o for k, cs in self.by_axis.items() if same_elem(k, axis) for o in cs]

    def add(self, check, sev, c, detail, reasoning, look_at, unsure=None, where=None, axis=None):
        conf = "unsure" if (unsure or any("inferred from the instance name" in n for n in (c.notes if c else []))) else "look"
        if conf == "unsure" and not unsure:
            unsure = "The block type was read from the instance name, not from a declaration."
        exp = []
        if c is not None and (c.spec.get("basis") or {}).get("experimental"):
            exp.append("Experimental: %s" % c.spec["basis"]["experimental"])
        if exp:
            conf = "unsure"
            unsure = ((unsure + " ") if unsure else "") + "Unconfirmed: the block's meaning was not checked against its " \
                "documentation by an independent reader."
        basis = sorted((c.spec.get("basis") or {}).get("checked_against") or []) if c is not None else []
        self.findings.append({
            "check": check, "severity": sev, "confidence": conf, "title": TITLES[check],
            "experimental": bool(exp), "experimental_reason": " ".join(exp) or None,
            "basis": [self.md.t.get("doc_sources", {}).get(k, k) for k in basis],
            "file": c.file if c else None, "where": where or (c.where if c else None),
            "axis": axis or (c.axis_name if c else None), "block": c.block if c else None,
            "instance": c.inst if c else None, "detail": detail, "reasoning": reasoning, "why": WHY[check],
            "look_at": look_at, "unsure": unsure})


def live_sites(c):
    return [s for s in c.sites if not s.get("dead")]


WRITE_TARGET_RE = re.compile(r'[#"\w.\[\]^]+(\s*:=)')
BOUND_TARGET_RE = re.compile(r'(=>\s*)[#"\w.\[\]^]+')


def read_text(txt):
    """The text with assignment targets and output-binding targets removed, so the tokens left are reads.
    (A named input such as Error := x loses its pin name, which is not a read either.)"""
    return BOUND_TARGET_RE.sub(r"\1", WRITE_TARGET_RE.sub(r"\1", txt))


ERRORISH_RE = re.compile(r"err|fault", re.I)


def check_errors(cx):
    toks_by_scope = {}
    for sc, txt in cx.md.corpus:
        toks_by_scope.setdefault(sc, set()).update(tokens(read_text(txt), keep_index=True))
    all_toks = set().union(*toks_by_scope.values()) if toks_by_scope else set()

    def same_axis(tk, axis):
        """The token names this axis by name, in the block that owns it when the axis is local to a block or passed
        in (a VAR_IN_OUT of the same name in another block is not established as the same axis)."""
        scope, sep, head = axis.partition(":")
        if not sep:
            head, scope = axis, None
        return tk.startswith(head + ".") and (scope is None or tk in toks_by_scope.get(scope, ()))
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
        axis_ev, maybe_ev = [], []   # on this axis by name; on an axis that may be this one (index not resolved)
        for o in cx.on_axis(axis) if axis else []:
            if o is not c and o.kind in ("power", "status"):
                if cx.reads_member(o, o.members("axis_error_outputs") if o.kind == "status" else o.members("error")):
                    (axis_ev if o.axis == axis else maybe_ev).append("%s (%s) on %s" % (o.inst, o.block, o.axis_name))
        if axis:
            for tk in cx.axis_member_hit(all_toks, axis, "error"):
                (axis_ev if same_axis(tk, axis) else maybe_ev).append(tk)
        names = "/".join(c.spec.get("error") or [])
        reasoning = ["%s (%s) on %s at %s." % (c.inst, c.block, c.axis_name or "an axis not read", c.where),
                     "Searched every file read for %s of %s, as a read or as an output bound to a variable: none." % (names, c.inst)]
        if axis_ev:
            reasoning.append("Axis-level error used elsewhere (read, or its output bound to a variable): %s." % ", ".join(sorted(set(axis_ev))))
            cx.add("ignored_errors", "low", c, "%s's %s is not used; an axis-level error is used elsewhere." % (c.inst, names),
                   reasoning, "Whether a rejected command (bad parameter, wrong state) on %s shows up in the axis-level "
                              "error the code reads." % c.inst,
                   unsure="A command error such as an invalid parameter does not always put the axis into an error "
                          "state; whether the axis-level error covers it depends on the vendor and was not confirmed.")
        else:
            known = sorted(cx.md.t["axis_members"]["error"])
            reasoning.append("Axis-level error reads this check recognises (the power block's or MC_ReadAxisError's "
                             "Error, or an axis member named %s) were not found for this axis by name. An axis error read "
                             "under another name is not recognised." % ", ".join(known))
            unsure = None
            if maybe_ev:
                reasoning.append("Axis-level error used on an axis that may be this axis (an index that is not resolved, or the "
                                 "same name in another block): "
                                 "%s. Whether it is the same axis was not established." % ", ".join(sorted(set(maybe_ev))))
                unsure = ("An axis-level error is used on an axis that may be this one (%s); the index was not "
                          "resolved." % ", ".join(sorted(set(maybe_ev))))
            other = sorted(set(cx.axis_member_hit(
                all_toks, axis, pred=lambda n: bool(ERRORISH_RE.search(n)) and n not in cx.md.t["_members"]["error"])))\
                if axis else []
            if other:
                unsure = (unsure + " ") if unsure else ""
                exact = all(same_axis(tk, axis) for tk in other)
                reasoning.append("The code reads %s, a member of %s whose name suggests an error; this check "
                                 "does not recognise it, so whether it covers %s was not traced." % (
                                     ", ".join(other), "this axis" if exact else
                                     "this axis or of an axis that may be this one (an index that is not resolved, or the same "
                                     "name in another block)",
                                     c.inst))
                unsure += ("An axis member that may carry the axis error (%s) is read, but this check does not recognise "
                          "it; whether it covers this block's errors was not traced." % ", ".join(other))
            if c.axis_param:
                reasoning.append("%s is passed in or held by reference, so the code that owns the axis (the caller) "
                                 "is not traced; it may handle the axis error." % c.axis_name)
                unsure = ((unsure + " ") if unsure else "") + ("The axis is passed in or held by reference; whether "
                                                               "the caller handles its errors was not traced.")
            cx.add("ignored_errors", "medium", c, "%s's %s is never used." % (c.inst, names), reasoning,
                   "What should happen when %s reports an error: alarm, stop the sequence, reset path. The HMI or "
                   "comms may read it; that can't be seen here." % c.inst, unsure=unsure)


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


def analyse(projects, table=None):
    table = table or load_table()
    md = build_model(projects, table)
    cmds = collect(md)
    cx = Ctx(md, cmds)
    for c in cmds.values():
        if not c.axis and c.kind not in ("status", "other"):
            cx.not_assessed.append({"name": "%s (%s) at %s" % (c.inst, c.block, c.where),
                                    "reason": "the axis it drives could not be read"})
    check_errors(cx)
    check_values(cx)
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
    for f in md.unread:
        cx.not_assessed.append({"name": f, "reason": "no program code was read from it (no POU, program or routine "
                                                     "was found); any motion code in it was not looked at"})
    for path, n, decl, names in md.unread_decls:
        cx.not_assessed.append({"name": "%s line %d: %s" % (os.path.basename(path), n, decl),
                                "reason": "this declaration was not read (a motion block declared in a comma list is "
                                          "skipped), so %s %s not reviewed" % (
                                              ", ".join(names), "is" if len(names) == 1 else "are")})
    dup = sorted((n, fs) for n, fs in md.pou_files.items() if len(fs) > 1)
    for n, fs in dup:
        cx.not_assessed.append({"name": "POU %s" % n, "reason": "defined in %d files (%s). If these are separate "
                                "projects, review each on its own: same-named instances and axes in them are read as one, "
                                "so a read in one project can hide a finding in another." % (
                                    len(fs), ", ".join(sorted(os.path.basename(x or "?") for x in fs)))})
    for x in cx.not_assessed + md.gaps:
        k = (x["name"], x["reason"])
        if k not in seen_na:
            seen_na.add(k)
            na.append(x)
    return {"tool": "rungstone/motion_check", "label": LABEL, "scope": SCOPE_NOTE, "summary": counts,
            "axes": {k: sorted(v) for k, v in sorted(axes.items())},
            "commands": len(cmds), "findings": uniq, "unread_files": md.unread,
            "excluded_safety": md.excluded,
            "safety_functions_seen": md.safety_seen,
            "not_assessed": na,
            "limits": [mt.Own(x) for x in [LABEL, SCOPE_NOTE, NO_ALL_CLEAR,
                       "Only the files supplied are read: HMI, comms, drive parameters, axis configuration and other "
                       "controllers are invisible, and indirect addressing or pointers can hide readers and writers.",
                       "Where vendors differ or a semantic could not be confirmed, the finding is marked unsure.",
                       EXPERIMENTAL_NOTE,
                       "Real files: an independent review ran these two checks on 8 open-licence Beckhoff TwinCAT and "
                       "CODESYS projects (third run: ignored_errors 70 findings, 0 wrong; hardcoded_motion_values 24 "
                       "of 24 right). The later fixes (the same axis name in another block; declarations listed as "
                       "not read) are tested on authored files only. Siemens and Rockwell code was tested on authored "
                       "files only. Nothing was run on a machine."]]}


def to_markdown(res, title):
    """The motion review as Markdown: every name, place and sentence that holds text from the export through
    _shared/mdtext.py; rule titles and reasons are Rungstone's own."""
    C, T = mt.code, mt.cell
    titles, whys = set(TITLES.values()), set(WHY.values())
    s = res["summary"]
    sev = ("high", "medium", "low")
    out = ["# Motion review: %s" % C(title), "",
           "> %s Every item is something to look at, with the reasoning shown; the engineer who owns the machine "
           "decides each one." % LABEL, "", "> %s" % SCOPE_NOTE, ""]
    if res["excluded_safety"]:
        out += ["**Not reviewed (safety-related, excluded):** " + mt.codes(x["name"] for x in res["excluded_safety"]), ""]
    if res["safety_functions_seen"]:
        out += ["**Safety motion functions seen in standard code, not reviewed:** " +
                ", ".join("%s (%s)" % (C(x["name"]), C(x["where"])) for x in res["safety_functions_seen"]), ""]
    if res["axes"]:
        out += ["**Axes and the motion commands read:**", ""] + ["- %s: %s" % (C(a), mt.codes(v)) for a, v in res["axes"].items()] + [""]
    else:
        out += ["No motion commands were found in the code that could be read." + (
            " No program code was read from %d of the files (see Not assessed)." % len(res["unread_files"])
            if res.get("unread_files") else ""), ""]
    out += ["%d high, %d medium, %d low (%d of them experimental)." % (s["high"], s["medium"], s["low"],
                                                                      s["experimental"]), ""]
    if res["findings"]:
        out += ["| # | Severity | Look at | Axis | Where | Confidence |", "|---|---|---|---|---|---|"]
        for f in res["findings"]:
            out.append("| %s | %s | %s | %s | %s (%s) | %s |" % (
                mt.word(f["id"], ["M%d" % (i + 1) for i in range(len(res["findings"]))], True), mt.word(f["severity"], sev, True),
                T(f["detail"]), T(f["axis"]), T(f["where"]), T(os.path.basename(f["file"] or "")),
                mt.word(f["confidence"], ("look", "unsure"), True) + (", experimental" if f["experimental"] else "")))
        out += ["", "## Reasoning", ""]
        for f in res["findings"]:
            out += ["### %s. Look at%s: %s" % (mt.word(f["id"], ["M%d" % (i + 1) for i in range(len(res["findings"]))]),
                                               " (experimental)" if f["experimental"] else "",
                                               f["title"] if f["title"] in titles else C(f["title"])), "",
                    "- **Where:** %s, %s" % (C(f["where"]), C(f["file"])),
                    "- **Axis:** %s; **block:** %s %s" % (C(f["axis"]), C(f["instance"]),
                                                          "(%s)" % C(f["block"]) if f["block"] else ""),
                    "- **What:** %s" % C(f["detail"]),
                    "- **Why it is worth a look:** %s" % (f["why"] if f["why"] in whys else C(f["why"])),
                    "- **Traced by reading:**"] + ["  %d. %s" % (i, C(r)) for i, r in enumerate(f["reasoning"], 1)]
            if f.get("unsure"):
                out.append("- **Unsure:** %s" % C(f["unsure"]))
            if f.get("experimental"):
                out.append("- **Experimental:** %s" % C(f["experimental_reason"]))
            elif f.get("basis"):
                out.append("- **Block checked against:** %s" % mt.codes(f["basis"], "; "))
            out += ["- **For the engineer:** %s" % C(f["look_at"]), ""]
    if res["not_assessed"]:
        out += ["## Not assessed", ""] + ["- %s: %s" % (C(x["name"]), C(x["reason"])) for x in res["not_assessed"]] + [""]
    out += ["## Limits", ""] + ["- " + mt.text(l) for l in res["limits"]]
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
