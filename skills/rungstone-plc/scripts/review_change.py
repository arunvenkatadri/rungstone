"""
review_change.py - questions an engineer would ask about a PLC change, for a code review.

Reads the result of diff_exports.py (or runs it on the same inputs: two files, two project folders,
or two git revisions) and lists the edits that usually deserve a second look, each written as a
question for the engineer who owns the change:

- safety-related items added, removed or present (never compared), and changed lines that touch
  signals whose names read like safety or interlock signals;
- conditions that no longer gate an output or a state (a permissive or interlock that may have been
  removed), and logic that wrote something and is gone;
- conditions that changed in structured text: a term, an operator, a number, the branch, a jump before a write;
- changes to what drives a physical output or a function block output;
- timer presets, timers added or removed, TIME initial values;
- task cycle time, priority and call-list changes, and TwinCAT task settings that disagree;
- I/O mapping links added, removed or moved, and changed I/O addresses;
- type changes (narrowing, size changes seen by HMI and comms), RETAIN/PERSISTENT changes, and
  removed POUs, tags and types something else may still use.

These are questions, not findings: the script does not judge whether a change is right, and nothing
it prints says a change is acceptable. The engineer answers them and decides.

Usage:
  python3 review_change.py --diff diff.json [--md review.md] [-o review.json]
  python3 review_change.py OLD NEW [--md ...] [-o ...]
  python3 review_change.py --git REV_OLD [REV_NEW] [--repo DIR] [--path P ...] [--md ...] [-o ...]
"""

import argparse
from collections import Counter
import json
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import diff_exports as de  # noqa: E402
import graph_diff as gd  # noqa: E402
import parse_project as pp  # noqa: E402
import st_guards  # noqa: E402
import acd_source  # noqa: E402
import l5x_parts  # noqa: E402
import tag_data as td  # noqa: E402
from _shared import linear_re  # noqa: E402
from _shared import mdtext as mt  # noqa: E402

CATEGORIES = [
    ("unexplained", "Changed in a way Rungstone could not say exactly, or could not read all of"),
    ("parts", "Parts of the export Rungstone does not read"),
    ("safety", "Safety-related items and signals"),
    ("graphical", "Graphical logic not shown as text"),
    ("interlock", "Conditions that no longer gate something"),
    ("output", "What drives outputs"),
    ("flow", "Execution order and control flow (branch legs, jumps, subroutines, AFI)"),
    ("sequence", "Sequences (steps, transitions) and execution order"),
    ("parameter", "Block parameters"),
    ("io", "I/O mapping and addresses"),
    ("timer", "Timers and time values"),
    ("data", "Values held in tag data"),
    ("task", "Tasks and cycle times"),
    ("type", "Types, sizes and retained data"),
    ("removed", "Removed items something may still use"),
    ("library", "Library and OEM code"),
]
INTERLOCK_WORD_RE = re.compile(r"(?i)(interlock|permissive|perm_|_perm\b|guard|estop|e_stop|emerg|light_?curtain|"
                               r"safe|fault|trip|limit|lockout|enable|ready|ok\b|_ok|full|overload|door)")
COND_RE = re.compile(r"^\s*(IF|ELSIF|WHILE)\b.*\b(THEN|DO)\b", re.I)
# a name, in SCL after its # too (#Guard), but not what a # with something before it types (16#FF, INT#5)
IDENT_RE = re.compile(r"(?<![\w.])(?<![\w\"]#)([A-Za-z_][\w]*(?:#\d+)?(?:\.[A-Za-z_][\w]*)*)")
# a duration literal (T#5S, TIME#1h30m, LT#-2.5s), not a name such as LT#1.OUT (the first LT function block)
TIME_RE = re.compile(r"\b(L?T|L?TIME)#-?\d+(?:\.\d+)?(?:ms|us|ns|d|h|m|s)(?:_?\d+(?:\.\d+)?(?:ms|us|ns|d|h|m|s))*\b", re.I)
TIMER_FB_RE = re.compile(r"\b(TON|TOF|TP|RTO|TONR|TOFR|LTON|LTOF|LTP)\b")
LADDER_PRESET_RE = re.compile(r"\b(TON|TOF|RTO)\(\s*([^,\s]+)\s*,\s*([^,\s]+)\s*,", re.I)
ST_KEYWORDS = {
    "IF", "THEN", "ELSE", "ELSIF", "END_IF", "AND", "OR", "XOR", "NOT", "MOD", "CASE", "OF", "END_CASE", "FOR", "TO",
    "BY", "DO", "END_FOR", "WHILE", "END_WHILE", "REPEAT", "UNTIL", "END_REPEAT", "RETURN", "EXIT", "TRUE", "FALSE",
    "AND_THEN", "OR_ELSE", "IN", "PT", "Q", "ET", "THIS", "SUPER",
    "XIC", "XIO", "OTE", "OTL", "OTU", "ONS", "OSR", "OSF", "EQU", "NEQ", "GRT", "GEQ", "LES", "LEQ", "LIM", "MOV",
    "TON", "TOF", "RTO", "CTU", "CTD", "RES", "ADD", "SUB", "MUL", "DIV", "JSR", "AFI", "NOP", "BST", "BND", "NXB",
    "SOR", "EOR", "CPT", "COP", "CLR",
}
SIZES = {"BOOL": 1, "SINT": 8, "USINT": 8, "BYTE": 8, "INT": 16, "UINT": 16, "WORD": 16, "DINT": 32, "UDINT": 32,
         "DWORD": 32, "REAL": 32, "TIME": 32, "LINT": 64, "ULINT": 64, "LWORD": 64, "LREAL": 64, "LTIME": 64}


# a comment of one line: // to the end, or (* ... *) or /* ... */ closed on the same line
LINE_COMMENT_RE = linear_re.SpanRegex(r"//.*$|<<paren>>|<<slash>>",
                                      paren=linear_re.Span(r"\(\*", r"[^\n]*?\*\)", body=r"[^\n]*"),
                                      slash=linear_re.Span(r"/\*", r"[^\n]*?\*/", body=r"[^\n]*"))


def code_hunk(h, scl=False):
    """A hunk of structured text as the code it changes: each line without its comments, and no line that is only
    comment. A line that a comment over several lines covers has its code in "code" (diff_exports.code_in_comments).
    So code commented out, in any form, is code removed, and a hunk that changes only comments is a comment change."""
    if h.get("kind") != "line":
        return h
    out = dict(h)
    for side in ("old", "new"):
        lines = [(x, x["code"] if "code" in x else de.plc_text.st_code_lines([x.get("text") or ""], scl)[0])
                 for x in h.get(side) or []]
        out[side] = [dict(x, text=code) for x, code in lines if code.strip()]
    old, new = bool(out["old"]), bool(out["new"])
    out["op"] = h["op"] if old and new else "removed" if old else "added" if new else "comment"
    return out


def idents(lines):
    out = set()
    for l in lines:
        text = LINE_COMMENT_RE.sub("", l.get("text") or "")
        text = TIME_RE.sub(" ", text)
        for m in IDENT_RE.finditer(text):
            w = m.group(1)
            if w.upper() not in ST_KEYWORDS and not re.match(r"^\d", w) and not re.match(r"^[A-Za-z_]+#\d+$", w):
                out.add(w)
    return out


# operands of control-flow instructions that are not data: labels, and the routine or task an instruction runs
# (its other operands, such as a JSR's input and return parameters or a FOR's index and limits, are tags)
NOT_DATA_OPERANDS = {"JMP": None, "LBL": None, "JSR": 1, "FOR": 1, "SFP": 1, "SFR": 1, "EVENT": 1, "JXR": 1}


def rll_idents(lines):
    """Tags a Logix rung text uses: not the instruction names, and not the labels or routine and task names that
    control-flow instructions take (JMP, LBL, JSR's routine...), which the flow questions ask about."""
    names = sorted(NOT_DATA_OPERANDS, key=len, reverse=True)
    call = re.compile(r"(?<![\w.])(%s)\s*\(((?:[^()]|\([^()]*\))*)\)" % "|".join(names), re.I)

    def keep_data(m):
        k = NOT_DATA_OPERANDS[m.group(1).upper()]
        if k is None:
            return " "
        return "(%s)" % ",".join(split_operands(m.group(2))[k:])
    out = []
    for l in lines:
        text = call.sub(keep_data, l.get("text") or "")
        out.append(dict(l, text=re.sub(r"(?<![\w.])[A-Za-z_]\w*\s*\(", "(", text)))
    return idents(out)


def split_operands(text):
    """A Logix instruction's operands, split at the commas outside brackets and parentheses."""
    out, cur, level = [], [], 0
    for ch in text:
        if ch in "([":
            level += 1
        elif ch in ")]":
            level -= 1
        if ch == "," and level == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def stl_idents(lines):
    """Operands an STL network's statements use (mnemonics and labels are not conditions)."""
    import stl_source
    out = set()
    for l in lines:
        for stmt in (l.get("text") or "").split("\n"):
            stmt = stl_source.LABEL_RE.sub("", stmt.strip().rstrip(";").strip())
            refs, _ = stl_source.statement_refs(stmt, {}, set(), [], "")
            out.update(r["tag"].lstrip("#") for r in refs)
            # a DB-relative access has no DB here (one statement alone): compare it as written
            parts = stmt.split(None, 1)
            if len(parts) == 2 and stl_source.DB_REL_RE.match(parts[1].strip()):
                out.add(re.sub(r"\s+", "", parts[1].strip().upper()))
    return out


def where(routine, h):
    nums = [x["number"] for x in (h.get("new") or h.get("old") or []) if x.get("number") is not None]
    if not nums:
        return routine
    return "%s %s %s" % (routine, h.get("kind") or "line", nums[0] if len(nums) == 1 else "%s-%s" % (nums[0], nums[-1]))


def snippet(h):
    ev = ["- %s" % x["text"].strip() for x in h.get("old") or []]
    ev += ["+ %s" % x["text"].strip() for x in h.get("new") or []]
    return ev[:8]


class Review(object):
    def __init__(self):
        self.items = []
        self.seen = set()
        self.rll_presets = set()   # (old, new) Logix timer presets already asked about from the rung's graph

    def ask(self, category, where_, question, evidence=None):
        key = (category, where_, question)
        if key in self.seen:
            return
        self.seen.add(key)
        self.items.append({"category": category, "where": where_, "question": question, "evidence": evidence or []})


TIMER_TYPES = {"TON", "TOF", "TP", "TONR", "TOFR", "RTO", "LTON", "LTOF", "LTP", "TON_TIME", "TOF_TIME", "TP_TIME"}


def graph_where(r, d):
    return "%s %s %s" % (r, d.get("kind") or "network", d["new"] if d.get("new") is not None else d.get("old"))


def graph_evidence(d):
    return gd.markdown("", [d])[:12]


LADDER = ("LD", "LAD", "RLL")


RLL_CONDITIONS = ("XIC", "XIO", "ONS", "OSR", "OSF", "EQU", "NEQ", "GRT", "GEQ", "LES", "LEQ", "LIM", "MEQ", "CMP")
RLL_INS_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\(([^()]*)\)")


def rll_inputs_only(c, h, names):
    """True when every name, in the old Logix rung text of hunk h, is read only by box instructions (a MOV source,
    an ADD operand) and never by a contact or a compare, so it was an input of the rung, not a condition."""
    if (c.get("language") or "").upper() != "RLL":
        return False
    text = " ".join(x.get("text") or "" for x in h.get("old") or [])
    uses = {}
    for m in RLL_INS_RE.finditer(text):
        for a in m.group(2).split(","):
            base = re.split(r"[.\[]", a.strip(), 1)[0]
            uses.setdefault(base, set()).add(m.group(1).upper())
    return all(uses.get(re.split(r"[.\[]", n, 1)[0]) and not uses[re.split(r"[.\[]", n, 1)[0]] & set(RLL_CONDITIONS)
               for n in names)


FLOW_QUESTION = {
    "added": "Which rungs, outputs or routines does it now stop, skip or start, and is that intended in every mode "
             "(auto, manual, fault, restart)?",
    "removed": "What did it stop, skip or start, and is it intended that this now runs differently in every mode "
               "(auto, manual, fault, restart)?",
    "changed": "What did it stop, skip or start before, what does it now, and is that intended in every mode "
               "(auto, manual, fault, restart)?",
    "moved": "Which instructions are now before or after it, and does what it stops, skips or starts still match "
             "what the rung should do in every mode?",
}


def control_of(d, key, args=None):
    return gd.control_of(d, key, args)

def rll_operand(d, e, f):
    """(instruction, operand name as the editor labels it) for an operand of a Logix rung's box instruction, which
    the graph numbers arg1, arg2, ...; None for anything else."""
    m = re.match(r"parameter arg(\d+)$", f)
    if not m or (d.get("language") or "").upper() != "RLL" or e.get("kind") != "block":
        return None
    from rung_page import RLL_OPERANDS
    mn = e["element"].split(" ")[-1].upper()
    names = RLL_OPERANDS.get(mn, ())
    k = int(m.group(1)) - 1
    return mn, (names[k] if k < len(names) else "operand %d" % (k + 1))


def review_graph(rv, r, c, outputs):
    """Questions from the element-by-element graph diff of a graphical routine. Returns True when every change
    in it was turned into at least one question (the caller then still asks the catch-all question when not)."""
    for d in c.get("graph") or []:
        w = graph_where(r, d)
        ev = graph_evidence(d)
        if d.get("svg"):
            ev = ev + ["side-by-side drawing: %s" % d["svg"]]
        if d.get("unexplained"):
            rv.ask("unexplained", w, "This %s changed and Rungstone could not say exactly what (%s). Read the %s "
                   "before and after: what changed, and is it intended?" % (
                       d.get("kind") or "network", "; ".join(d["unexplained"]),
                       "rung text" if (d.get("kind") or "rung") == "rung" else "network in the vendor software"), ev)
        if d.get("partly_read"):
            rv.ask("unexplained", w, "This %s changed and Rungstone could not read all of it (%s): review it in its "
                   "own tool. What changed in the part not read, and is it intended?" % (
                       d.get("kind") or "network", "; ".join(d.get("gaps") or [])), ev)
        if d.get("gaps"):
            rv.ask("graphical", w, "Part of this network was not read from the export (%s), so it was not compared. Has "
                   "someone compared that part in the vendor software?" % "; ".join(d["gaps"]), ev)
        if d["status"] in ("added", "removed"):
            rv.ask("output" if d["status"] == "added" else "removed", w, "This %s was %s. What did it drive, and is that "
                   "now done elsewhere or no longer needed?" % (d.get("kind") or "network", d["status"]), ev)
            for e in d["elements"].get(d["status"]) or []:
                note = control_of(d, e["element"])
                if note:
                    rv.ask("flow", w, "This %s, with `%s`, was %s. It is a control-flow instruction, not a function "
                           "block: %s. %s" % (d.get("kind") or "network", note[0], d["status"], note[1],
                                              FLOW_QUESTION[d["status"]]), ev)
            continue
        mv = d.get("moved_rung")
        if mv and mv["passed"] and mv["dependent"]:
            word = d.get("kind") or "network"
            others = "%s %s" % (word + ("s" if len(mv["passed"]) > 1 else ""), ", ".join(str(x) for x in mv["passed"]))
            if mv["shared"]:
                one = len(mv["shared"]) == 1
                why = ("%s %s written by one of them and read or written by another, so which runs first now decides "
                       "what %s in the scan" % (", ".join("`%s`" % t for t in mv["shared"]), "is" if one else "are",
                                               "it reads or ends up as" if one else "they read or end up as"))
            else:
                why = ("one of them holds an instruction whose effect its operands do not tell (a subroutine call or "
                       "an add-on instruction, say), so it may read or write what another writes")
            rv.ask("flow", w, "%s %s moved from %s %s to %s %s, its text unchanged, so it and %s now run in the other "
                   "order; %s. Is the new order intended in every mode (auto, manual, fault, restart)?" % (
                       word.capitalize(), mv["to"], word, mv["from"], word, mv["to"], others, why), ev)
        flow_done = set()
        for e in d["elements"]["changed"]:
            ops = dict((f, v) for f, v in e["changes"].items() if f.startswith("parameter arg"))
            note = control_of(d, e["element"], [ops["parameter arg1"]["new"]] if "parameter arg1" in ops else None)
            if note and ops:
                flow_done.add(e["element"])
                said = "; ".join("%s %s -> %s" % ((rll_operand(d, e, f) or (None, f))[1],
                                                   "(none)" if v["old"] is None else v["old"],
                                                   "(none)" if v["new"] is None else v["new"])
                                 for f, v in sorted(ops.items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]) or 0)))
                rv.ask("flow", w, "`%s` changed (%s). It is a control-flow instruction, not a function block: %s. %s"
                       % (note[0], said, note[1], FLOW_QUESTION["changed"]), ev)
        for grp, verb in (("added", "added"), ("removed", "removed")):
            for e in d["elements"][grp]:
                note = control_of(d, e["element"])
                if note:
                    flow_done.add(e["element"])
                    rv.ask("flow", w, "`%s` was %s. It is a control-flow instruction, not a function block: %s. %s" % (
                        note[0], verb, note[1], FLOW_QUESTION[verb]), ev)
        # moved: it lost a connection to an element still there and gained one to an element that was already
        # there. A neighbour added, removed or replaced (its tag renamed) next to it is not a move of its own.
        gone = set(e["element"] for e in d["elements"]["removed"])
        new_ = set(e["element"] for e in d["elements"]["added"])
        ends = {}
        for side, other_ok in (("removed", lambda k: k not in gone), ("added", lambda k: k not in new_)):
            for x in d.get("wires", {}).get(side, []):
                m = re.match(r"(.+?)\.\w+ -> (.+?)\.\w+$", x)
                if not m:
                    continue
                a, b = m.group(1), m.group(2)
                for end, other in ((a, b), (b, a)):
                    if other_ok(other):
                        ends.setdefault(end, set()).add(side)
        for end in sorted(ends):
            if len(ends[end]) == 2:
                note = control_of(d, end)
                if note and end not in flow_done and not any(end == e["element"] for g in d["elements"].values()
                                                               for e in g):
                    flow_done.add(end)
                    rv.ask("flow", w, "`%s` moved in the rung (its connections changed). It is a control-flow "
                           "instruction, not a function block: %s. %s" % (note[0], note[1], FLOW_QUESTION["moved"]), ev)
        for e in d["elements"]["removed"]:
            name = e["element"].split(" ", 1)[1] if " " in e["element"] else e["element"]
            if e["element"] in flow_done:
                continue
            if e["kind"] in ("contact", "in_var"):
                rv.ask("interlock", w, "`%s` was removed from this %s. Was dropping it as a condition intended, and what now "
                       "stops the outputs it gated when it is not met?" % (name, d.get("kind") or "network"), ev)
            elif e["kind"] in ("coil", "out_var"):
                rv.ask("interlock", w, "`%s` is no longer written here. Does something else write it now, or does it keep its "
                       "last value?" % name, ev)
            elif e["kind"] == "block":
                rv.ask("output", w, "Block `%s` was removed. What did its outputs drive, and is that done elsewhere now?"
                       % name, ev)
            elif e["kind"] in ("step", "macro_step", "transition", "jump_step", "stop", "branch", "action", "action_block"):
                rv.ask("sequence", w, "%s was removed from the sequence. Can the machine still reach every state it needs "
                       "(including after a stop, a fault and a restart in the middle of the sequence)?" % e["element"], ev)
            elif e["kind"] in ("jump", "label", "return"):
                rv.ask("sequence", w, "%s was removed. Which networks run now that did not before (or the other way "
                       "round), and is that intended in every mode?" % e["element"], ev)
            elif e["kind"] in ("connector", "continuation"):
                rv.ask("output", w, "%s was removed. Whatever read the value through it now reads something else or "
                       "nothing: is that intended?" % e["element"], ev)
        for e in d["elements"]["added"]:
            name = e["element"].split(" ", 1)[1] if " " in e["element"] else e["element"]
            if e["element"] in flow_done:
                continue
            if e["kind"] in ("coil", "out_var"):
                kind = outputs.get(name.split(" (")[0].lstrip("#"))
                rv.ask("output", w, "`%s`%s is now written here. What should it do in every mode (auto, manual, fault, "
                       "restart), and does anything else write it too?" % (name, " (%s)" % kind if kind else ""), ev)
            elif e["kind"] == "contact" or (e["kind"] == "in_var" and (d.get("language") or "").upper() in LADDER):
                rv.ask("interlock", w, "`%s` was added. Where does it sit: a contact in series adds a condition, but one in a "
                       "parallel leg can switch the output on even when the conditions in series with that leg are not "
                       "met. Can it bypass an interlock or a stop?" % name, ev)
            elif e["kind"] == "in_var":
                rv.ask("interlock", w, "`%s` was added as an input. Which block input is it wired to? Wired into an AND it "
                       "adds a condition; wired into an OR (or in place of a signal) it can turn the output on when the "
                       "other inputs would keep it off. Can it bypass an interlock or a stop?" % name, ev)
            elif e["kind"] == "block":
                rv.ask("output", w, "Block `%s` was added. Which outputs does it drive, and in what order does it run "
                       "relative to the blocks it reads from?" % name, ev)
            elif e["kind"] in ("step", "macro_step", "transition", "jump_step", "stop", "branch"):
                rv.ask("sequence", w, "%s was added to the sequence. What happens if the machine is stopped or faults "
                       "while in it, and how does it leave it?" % e["element"], ev)
            elif e["kind"] in ("jump", "label", "return"):
                rv.ask("sequence", w, "%s was added. Which networks does it skip, and under which condition? Is skipping "
                       "them intended in every mode?" % e["element"], ev)
            elif e["kind"] in ("connector", "continuation"):
                rv.ask("output", w, "%s was added. Which value does it carry, and to where?" % e["element"], ev)
        if d.get("order_unknown"):
            rv.ask("flow", w, "Elements of this %s moved into another order on the page (%s), and the export "
                   "stores no execution order. If the tool runs the body by position, the elements now run in "
                   "another order. Does any of them write what another reads or writes in the same scan, and is "
                   "the new order intended?" % (d.get("kind") or "network", ", ".join(d["moved"])), ev)
        for x in d.get("legs") or []:
            if not x.get("dependent"):
                continue    # said in the change list; asked about when the legs touch the same tag
            before, after = gd.legs_orders(x)
            if x["shared"]:
                one = len(x["shared"]) == 1
                why = ("%s %s written by one leg and written or read by another, so which leg runs last now decides "
                       "what %s up as in the scan" % (", ".join("`%s`" % t for t in x["shared"]), "is" if one else "are",
                                                      "it ends" if one else "they end"))
            else:
                why = ("one leg holds an instruction whose effect its operands do not tell (a subroutine call or an "
                       "add-on instruction, say), so it may read or write what another leg writes")
            rv.ask("flow", w, "The legs of this branch now run in a different order: %s before, %s now. Logix runs "
                   "a branch's legs top to bottom, and %s. Is the new result intended in every mode (auto, manual, "
                   "fault, restart)?" % (before, after, why), ev)
        ro = d.get("run_order")
        if ro and ro.get("dependent"):
            said = "; ".join("%s ran %s and now runs %s" % (
                m["text"], "after %s" % m["after_old"] if m["after_old"] else "first",
                "after %s" % m["after_new"] if m["after_new"] else "first") for m in ro["moved"])
            if ro["shared"]:
                one = len(ro["shared"]) == 1
                why = ("%s %s written by one of them and written or read by another, so which runs first now "
                       "decides what %s" % (", ".join("`%s`" % t for t in ro["shared"]), "is" if one else "are",
                                           "it reads or ends up as" if one else "they read or end up as"))
            else:
                why = ("one of them holds an instruction whose effect its operands do not tell (a subroutine call or "
                       "an add-on instruction, say), so it may read or write what another writes")
            rv.ask("flow", w, "Instructions of this rung now run in a different order: %s. Logix runs a rung left to "
                   "right, and %s. Is the new order intended in every mode (auto, manual, fault, restart)?"
                   % (said, why), ev)
        for e in d["elements"]["changed"]:
            name = e["element"]
            if name in flow_done:
                continue
            for f, v in e["changes"].items():
                if f == "attached to":
                    if gd.anchor_twins(v):
                        rv.ask("unexplained", w, "%s is now attached to another of the identical copies of %s, their "
                               "own connections included, numbered here only by their order in the export (%s -> %s). "
                               "Check in the vendor software which "
                               "element it is attached to, and that it still explains the right one." % (
                                   name, gd.anchor_twins(v), v["old"], v["new"]), ev)
                    else:
                        rv.ask("output", w, "%s moved: it was attached to %s and is now attached to %s. Does it still "
                               "explain the element it sits on?" % (name, v["old"] or "nothing", v["new"] or "nothing"),
                               ev)
                    continue
                if f == "negated":
                    rv.ask("interlock", w, "%s changed from %s to %s. Is the inverted condition intended?" % (
                        name, "normally closed" if v["old"] else "normally open", "normally closed" if v["new"] else "normally open"), ev)
                elif f in ("negated_pins", "edge_pins", "negated_in", "negated_out"):
                    rv.ask("interlock", w, "The inversion or edge detection on %s changed (%s: %s -> %s). Is the new "
                           "behaviour intended?" % (name, f.replace("_", " "), v["old"] or "none", v["new"] or "none"), ev)
                elif f in ("storage", "edge"):
                    rv.ask("output", w, "%s changed its %s (%s -> %s). Does the output still behave as intended on a "
                           "restart and when the condition drops?" % (name, f, v["old"] or "none", v["new"] or "none"), ev)
                elif f.startswith("parameter ") and rll_operand(d, e, f):
                    mn, label = rll_operand(d, e, f)
                    shown = tuple("wired, not a constant" if x is None else x for x in (v["old"], v["new"]))
                    if mn in ("TON", "TOF", "RTO") and label == "Preset":
                        # the rung text's own timer question (review_timers) would ask this again: it is asked once
                        rv.rll_presets.add((v["old"], v["new"]))
                        rv.ask("timer", w, "The Preset of %s changed (%s -> %s). Is the new delay what the process "
                               "needs, and does anything downstream (alarm delays, HMI text, other logic) assume the "
                               "old one?" % ((name,) + shown), ev)
                    else:
                        rv.ask("parameter", w, "The %s operand of %s changed (%s -> %s). What sets the new value, and "
                               "does anything downstream (alarm delays, HMI text, other logic) assume the old one?"
                               % ((label, name) + shown), ev)
                elif f.startswith("parameter "):
                    pin = f.split(" ", 1)[1]
                    is_time = TIME_RE.search("%s %s" % (v["old"], v["new"])) or (e.get("kind") == "block" and
                                                                                   name.split(" ")[-1].upper() in TIMER_TYPES)
                    rv.ask("timer" if is_time else "parameter", w, "Parameter `%s` of %s changed (%s -> %s). What sets the "
                           "new value, and does anything downstream (alarm delays, HMI text, other logic) assume the old one?"
                           % (pin, name, "wired, not a constant" if v["old"] is None else v["old"],
                              "wired, not a constant" if v["new"] is None else v["new"]), ev)
                elif f == "execution order":
                    rv.ask("flow", w, "The execution order the export stores for %s changed (%s -> %s), so it may now "
                           "run before or after other elements than it did. Does every block still read the values it "
                           "needs from this scan, not the previous one?" % (
                               name, "none" if v["old"] is None else v["old"], "none" if v["new"] is None else v["new"]),
                           ev)
                elif f == "order":
                    rv.ask("sequence", w, "The execution order of %s changed (position %s -> %s among the elements both "
                           "versions have). Does every block still read the values it needs from this scan, not the "
                           "previous one?" % (name, v["old"], v["new"]), ev)
                elif f in ("condition", "condition_ref", "condition_tag", "condition_negated", "condition_unread"):
                    rv.ask("sequence", w, "The condition of %s changed (%s -> %s). Is the new condition reachable in "
                           "every mode, and can the sequence still not advance when it should not?" % (name, v["old"], v["new"]), ev)
                elif f == "initial":
                    rv.ask("sequence", w, "%s is %s the initial step. What state does the sequence start in after a "
                           "download, a restart and a reset?" % (name, "now" if v["new"] else "no longer"), ev)
                elif f == "target":
                    rv.ask("sequence", w, "%s now goes to %s instead of %s. Which networks or steps does that skip or "
                           "repeat, and is that intended in every mode?" % (name, v["new"], v["old"]), ev)
                else:
                    rv.ask("output", w, "%s changed (%s: %s -> %s). Is the new behaviour intended in every mode?" % (
                        name, f.replace("_", " "), gd_fmt(v["old"]), gd_fmt(v["new"])), ev)
        # a change at one of several identical copies that nothing in the export's logic tells apart: the comparison
        # names it by its number (its order in the export), which does not say which copy it is
        copies = gd.numbered_copies(d)
        if copies:
            rv.ask("unexplained", w, "A change here is at one of several identical copies, their own connections "
                   "included (%s); the number is only their order in the export, so it does not say which copy "
                   "changed. Check in the vendor software which one it is." % ", ".join(copies), ev)
        # what each output, coil and block now reads: catches rewired pins and bypassed conditions
        for x in d.get("drives") or []:
            gone = sorted(drive_idents(x["old"]) - drive_idents(x["new"]))
            added = sorted(drive_idents(x["new"]) - drive_idents(x["old"]))
            extra = ""
            if gone:
                extra += " It no longer reads %s." % ", ".join("`%s`" % g for g in gone)
            if added:
                extra += " It now also reads %s." % ", ".join("`%s`" % g for g in added)
            rv.ask("interlock" if gone or " OR " in (x["new"] or "") else "output", w,
                   "What drives %s (input %s) changed: `%s` before, `%s` now.%s Does every condition that should stop it "
                   "still stop it, in every mode (auto, manual, fault, restart)?"
                   % (x["element"], x["pin"], short(x["old"]), short(x["new"]), extra), ev)


NO_PIN_NAME = "(pin with no name)"   # as graph_model.pin_label prints it
DRIVE_ID_RE = re.compile(r'"[^"]+"(?:\.[A-Za-z_]\w*)*|#?[A-Za-z_]\w*(?:#\d+)?(?:\.[A-Za-z_]\w*)*(?:\[[^\]]*\])?')
DRIVE_WORDS = {"AND", "OR", "XOR", "NOT", "TRUE", "FALSE", "R_EDGE", "F_EDGE"}


def drive_idents(e):
    """Signals an input expression reads (names as written in graph text, e.g. LT#1.OUT, "Tank_Low", #Start)."""
    e = re.sub(r"<[^>]*>|\(previous scan\)", " ", e or "")
    e = TIME_RE.sub(" ", e)
    # a block's pin the export gives no name (graph_model.NO_PIN_NAME): the block's pin, kept whole
    unnamed = re.compile(r"(%s)\.%s" % (DRIVE_ID_RE.pattern, re.escape(NO_PIN_NAME)))
    got = set(m.group(0) for m in unnamed.finditer(e))
    e = unnamed.sub(" ", e)
    return got | set(m.group(0) for m in DRIVE_ID_RE.finditer(e) if m.group(0).upper() not in DRIVE_WORDS)


def short(e, n=160):
    e = e or "not connected"
    # keep both ends: a cut expression ends with its digest, which is what tells two versions apart
    return e if len(e) <= n else e[:n // 2 - 3] + " ... " + e[-(n - n // 2 - 2):]


def gd_fmt(v):
    return gd.fmt(v)


def graph_logic_changed(c):
    return any(d["status"] != "changed" or not d.get("layout_only") for d in c.get("graph") or [])


def review_logic(rv, res, outputs):
    for c in res["routines"]["changed"]:
        r = c["routine"]
        review_graph(rv, r, c, outputs)
        if graph_logic_changed(c) and any(d.get("language") != "RLL" for d in c.get("graph") or []):
            # never ask less than the content-digest path did: the targeted questions above come from rules, and a
            # change they don't cover must still reach a person
            rv.ask("graphical", r, "The graphical (%s) logic of `%s` changed (%s). The questions above come from rules "
                   "over the exported graph and can miss a change. Has someone compared both versions network by "
                   "network in the vendor software?" % (
                       de.graphical_label(c.get("language")), r,
                       "; ".join("%s %s: %s" % (d.get("kind") or "network", d["new"] if d.get("new") is not None else d.get("old"),
                                                gd.summary_line(d)) for d in c["graph"] if not d.get("layout_only"))))
        elif "content_digest" in (c.get("meta") or {}) and (c.get("language") or "").upper() == "IL":
            rv.ask("graphical", r, "The Instruction List (IL) body of `%s` changed. Rungstone does not read IL, so it "
                   "cannot show the change or say which conditions or outputs moved. Has someone compared both versions "
                   "line by line in the vendor tool?" % r)
        elif "content_digest" in (c.get("meta") or {}):
            rv.ask("graphical", r, "The graphical (%s) logic of `%s` changed, and Rungstone cannot show it as text or say "
                   "which conditions or outputs moved. Has someone compared both versions network by network in the "
                   "vendor tool?" % (de.graphical_label(c.get("language")), r))
        asked_before, conditions_gone = len(rv.items), []
        # rungs that only moved (the same text removed in one place and added in another, and the graph comparison
        # says a rung moved): asked about as a move above, not as logic removed or added
        moved = set()
        if any(d.get("moved_rung") for d in c.get("graph") or []):
            norm = lambda x: " ".join((x.get("text") or "").split())  # noqa: E731
            gone = Counter(norm(x) for h in c["hunks"] if h["op"] in ("removed", "changed") for x in h.get("old") or [])
            came = Counter(norm(x) for h in c["hunks"] if h["op"] in ("added", "changed") for x in h.get("new") or [])
            for h in c["hunks"]:
                for side, other, mine in (("old", came, gone), ("new", gone, came)):
                    for x in h.get(side) or []:
                        # a rung's text found on the other side; a network's (a sheet's statement as text: the
                        # sheets after a moved one are renumbered) only when every copy of it removed is added back
                        if norm(x) in other and (h.get("kind") != "network" or other[norm(x)] == mine[norm(x)]):
                            moved.add((side, str(x.get("number"))))
        gone_at = dict((x["line"], x["target"]) for x in c.get("writes_gone") or [])
        stl_change = (c.get("language") or "").upper() == "STL" and any(h["op"] != "comment" for h in c["hunks"])
        for h in c["hunks"]:
            if h["op"] == "comment":
                continue
            if moved and h["op"] in ("removed", "added") and all(
                    (side, str(x.get("number"))) in moved for side in ("old", "new") for x in h.get(side) or []):
                continue
            w = where(r, h)
            ev = snippet(h)
            h = code_hunk(h, (c.get("language") or "").upper() == "SCL")
            if h["op"] == "comment":
                continue
            lang = (c.get("language") or "").upper()
            ids = stl_idents if lang == "STL" else rll_idents if lang == "RLL" else idents
            old_ids, new_ids = ids(h.get("old") or []), ids(h.get("new") or [])
            writes = set(h.get("writes") or [])
            gone = sorted(i for i in old_ids - new_ids if i not in writes and i.split(".")[0] not in writes)
            touched = sorted(i for i in old_ids.union(new_ids) if pp.SAFETY_NAME_RE.search(i))
            if touched:
                rv.ask("safety", w, "This change touches %s, whose name reads like a safety signal. Is it a "
                       "safety-rated signal? If so, the safety team reviews the change and the logic stays with "
                       "them." % ", ".join("`%s`" % t for t in touched), ev)
            if h["op"] in ("changed", "removed") and writes and gone:
                per = per_target(h, gone_at)
                pairs = [(t, sorted(g)) for t, g in per.items() if g] if per is not None else [(", ".join(sorted(writes)), gone)]
                for target, gl in pairs:
                    gl = [g for g in gl if INTERLOCK_WORD_RE.search(g)] or gl
                    if rll_inputs_only(c, h, gl):
                        # in a Logix rung a tag read by a box (a MOV source, an ADD operand) is an input, not a
                        # condition of the rung
                        rv.ask("interlock", w, "%s no longer appear%s in the logic that writes %s. Was removing %s as "
                               "an input intended, and where does %s get its value from now?"
                               % (", ".join("`%s`" % g for g in gl), "s" if len(gl) == 1 else "", "`%s`" % target,
                                  "it" if len(gl) == 1 else "them", "`%s`" % target), ev)
                        continue
                    rv.ask("interlock", w, "%s no longer appear%s in the logic that writes %s. Was removing %s as a "
                           "condition intended, and what now stops %s when %s is not met?"
                           % (", ".join("`%s`" % g for g in gl), "s" if len(gl) == 1 else "", "`%s`" % target,
                              "it" if len(gl) == 1 else "them", "`%s`" % target,
                              "that condition" if len(gl) == 1 else "those conditions"), ev)
            elif h["op"] == "changed" and not writes and gone and any(
                    COND_RE.search(x.get("text") or "") for x in h.get("old") or []):
                # an IF / ELSIF / WHILE condition lost a term: the statements under it now run without it
                gl = [g for g in gone if INTERLOCK_WORD_RE.search(g)] or gone
                rv.ask("interlock", w, CONDITION_GONE
                       % (", ".join("`%s`" % g for g in gl), "s" if len(gl) == 1 else "",
                          "; ".join((x.get("text") or "").strip() for x in h.get("new") or []) or "removed",
                          "it" if len(gl) == 1 else "them", "that condition" if len(gl) == 1 else "those conditions"), ev)
            elif h["op"] == "removed" and not writes and gone and any(COND_RE.search(x.get("text") or "") for x in h["old"]):
                conditions_gone.append((w, gone, ev))
            if h["op"] == "removed" and h.get("writes_removed"):
                rv.ask("interlock", w, "Logic that wrote %s was removed. Does something else write it now, or does it "
                       "keep its last value?" % ", ".join("`%s`" % x for x in h["writes_removed"]), ev)
            # a write replaced by a write of something else is a write removed
            replaced = sorted(set(gone_at[x["number"]] for x in h.get("old") or [] if x.get("number") in gone_at)
                              - set(h.get("writes_added") or []) - written(h.get("new") or []))
            if h["op"] == "changed" and replaced:
                rv.ask("interlock", w, "Logic that wrote %s was removed. Does something else write it now, or does it "
                       "keep its last value?" % ", ".join("`%s`" % x for x in replaced), ev)
            hit = sorted(writes.intersection(outputs))
            for t in hit:
                if t in (h.get("writes_added") or []):
                    q = "%s `%s` is now written here. What should it do in every mode (auto, manual, fault, restart), " \
                        "and does anything else write it too?" % (outputs[t][0].upper() + outputs[t][1:], t)
                else:
                    q = "This change alters what drives %s `%s`. Is the new condition what the machine should do in " \
                        "every mode (auto, manual, fault, restart)?" % (outputs[t], t)
                rv.ask("output", w, q, ev)
            review_timers(rv, w, h, ev)
            if h.get("kind") == "line":
                review_st_conditions(rv, w, h, ev, (c.get("language") or "").upper() == "SCL")
        review_unguarded(rv, r, c, rv.items[asked_before:])
        for w, names, ev in conditions_gone:
            # a condition line removed: whatever st_guards.py made of it, its names are asked about
            text = " ".join(q["question"].split(" no longer appear")[0] for q in rv.items[asked_before:]
                            if " no longer appear" in q["question"])
            names = [x for x in names if "`%s`" % x not in text]
            gl = [x for x in names if INTERLOCK_WORD_RE.search(x)] or names
            if gl:
                rv.ask("interlock", w, CONDITION_GONE % (", ".join("`%s`" % x for x in gl), "s" if len(gl) == 1 else "", "removed",
                       "it" if len(gl) == 1 else "them", "that condition" if len(gl) == 1 else "those conditions"), ev)
        review_conditions(rv, r, c, rv.items[asked_before:])
        if stl_change and len(rv.items) == asked_before:
            # the rules above can miss an STL change (an inverted contact A -> AN, a changed jump): it must still
            # reach a person
            nets = sorted(set(str(x["number"]).split(".")[0] for h in c["hunks"] if h["op"] != "comment"
                              for x in (h.get("new") or h.get("old") or []) if x.get("number") is not None))
            rv.ask("interlock", r, "The STL logic of `%s` changed (network %s), and none of Rungstone's rules raised "
                   "a question about it. They do not cover every STL change, such as a contact inverted (A to AN) "
                   "or a jump changed. Has someone checked the change statement by statement?"
                   % (r, ", ".join(nets) or "?"),
                   snippet(next(h for h in c["hunks"] if h["op"] != "comment")))


CONDITION_GONE = ("%s no longer appear%s in a condition (%s). Was removing %s intended, and what now stops the statements "
                  "under that condition when %s is not met?")


def review_unguarded(rv, r, c, asked):
    """Ask about each write that lost a condition (st_guards.py) which no question of this routine names yet: its
    IF and END_IF are gone or commented out, it was moved out of the block, or an early RETURN went."""
    def lost(q):
        return q["question"].split(" no longer appear")[0]

    def named(x, target):
        """Whether a question asked already says that name x is gone from the logic of target, or from a condition."""
        return any(" no longer appear" in q["question"] and
                   ("`%s`" % x in lost(q) or "`%s`" % x.split(".")[0] in lost(q)) and
                   (re.search(r"[`\s]%s[`,]" % re.escape(target), q["question"]) or "in a condition (" in q["question"])
                   for q in asked)
    groups = {}
    for u in c.get("unguarded") or []:
        names = [x for x in u["names"] if not named(x, u["target"])]
        names = [x for x in names if INTERLOCK_WORD_RE.search(x)] or names
        # a write that lost several conditions of which one was asked about is asked about for the others only when
        # they read like an interlock
        if len(names) < len(u["names"]) and not any(INTERLOCK_WORD_RE.search(x) for x in names):
            continue
        g = groups.setdefault((tuple(names), u["call"]), [])
        g.append(u)
    for (names, call), us in groups.items():
        targets = []
        for u in us:
            if u["target"] not in targets:
                targets.append(u["target"])
        shown = ", ".join("`%s`" % t for t in targets[:8]) + (" and %d more" % (len(targets) - 8) if len(targets) > 8 else "")
        one = len(names) == 1
        words = [re.compile(r'(?<![\w.])%s(?!\w)' % re.escape(x.split(".")[-1]), re.I) for x in names]
        hunks = [h for h in c["hunks"] if h["op"] != "comment"]
        about = [h for h in hunks if any(p.search(x.get("text") or "") for p in words for x in h.get("old") or [])]
        rv.ask("interlock", "%s line %s" % (r, us[0]["new_line"]),
               "%s no longer appear%s in the logic that %s %s, or in a condition around it. Was removing %s as a condition "
               "intended, and what now stops %s when %s is not met?" % (
                   ", ".join("`%s`" % x for x in names), "s" if one else "", "calls" if call else "writes", shown,
                   "it" if one else "them", shown, "that condition" if one else "those conditions"),
               snippet((about or hunks)[0]) if hunks else [])


# what the questions about a write that overrides another say of it
SECOND_WRITE = ("` is now assigned on more than one", "` is now written again inside", "` is now set to the constant")


def cut(old, new, width=160):
    """Two texts as a question shows them: long ones only around the first place where they differ."""
    if max(len(old), len(new)) <= width:
        return old, new
    at = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new)))
    start = max(0, at - width // 2)
    return tuple(("..." if start else "") + t[start:start + width] + ("..." if len(t) > start + width else "") for t in (old, new))


def steps_text(steps):
    """The steps of the way to a write (st_conditions.py) in a question: `IF Guard`, `RETURN` when `Fault`."""
    out = []
    for s in steps[:4]:
        m = re.match(r"((?:RETURN|EXIT|CONTINUE|(?:JMP|GOTO) \S+))(?: when (.*))?\Z", s, re.S)
        out.append("`%s` when `%s`" % m.groups() if m and m.group(2) else "`%s`" % s)
    return " and ".join(out) + (" and %d more" % (len(steps) - 4) if len(steps) > 4 else "") if out else "no condition"


def target_list(names):
    names = list(dict.fromkeys(names))
    return ", ".join("`%s`" % t for t in names[:8]) + (" and %d more" % (len(names) - 8) if len(names) > 8 else "")


def review_conditions(rv, r, c, asked):
    """Ask about each write whose condition changed (st_conditions.py): a term added, another operator, another
    branch, a jump before it, a second write. Not when a question of this routine already names a condition the write lost, or
    when all that changed is a NOT or an AND/OR that a question about that line names (unless the write now runs in
    fewer cases where that question says OR)."""
    lost_in, turned, second, times = {}, {}, {}, set()
    for q in asked:
        text = q["question"]
        if " no longer appear" in text:
            for x in re.findall(r"`([^`]+)`", text.split(" no longer appear")[0]):
                lost_in.setdefault(x, []).append(text)
        if " is now read " in text or " now joined with " in text:
            turned.setdefault(q["where"], []).append(text)
        if any(x in text for x in SECOND_WRITE):
            second.setdefault(q["where"], []).append(st_guards.plain(text.split("`")[1]))
        if q["category"] == "timer":
            times.add(q["where"])
    hunks = [h for h in c["hunks"] if h["op"] != "comment"]
    at = [{}, {}]
    for i, h in enumerate(hunks):
        for side, name in zip(at, ("old", "new")):
            for x in h.get(name) or []:
                side.setdefault(x.get("number"), i)
    for g in c.get("conditions") or []:
        ws = [w for w in g["writes"] if not any(
            re.search(r"[`\s]%s[`,]" % re.escape(w["target"]), q) or "in a condition (" in q
            for x in w["lost"] for q in lost_in.get(x, ()))]
        about = [hunks[i] for i in sorted(set(side[n] for side, ns in zip(at, g["lines"]) for n in ns if n in side))]
        places = [where(r, h) for h in about]
        if g.get("added"):
            ws = [w for w in ws if not any(w["target"] in second.get(p, ()) for p in places)]
            if ws:
                one = len(set(w["target"] for w in ws)) == 1
                rv.ask("interlock", "%s line %s" % (r, ws[0]["line"]),
                       "%s %s now also written %s, besides the writes the old version had. On a scan where both run, the later one "
                       "counts. Can that bypass an interlock or a stop? Is the change intended in every mode (auto, manual, "
                       "fault, restart)?" % (
                           target_list(w["target"] for w in ws), "is" if one else "are",
                           "under " + steps_text([cut(t, "")[0] for t in g["new"][-4:]]) if g["new"] else "with no condition around it"),
                       snippet((about or hunks)[0]) if hunks else [])
            continue
        words = [set(re.findall(r"[\w.\[\]]+", " ".join(g[k] + g.get(k + "_value", [])).upper())).difference(
            BOOL_OPS, ("NOT", "TRUE", "FALSE")) for k in ("old", "new")]
        known = [q for p in places for q in turned.get(p, ())]
        if not ws or known and words[0] == words[1] and not (
                any(w["cases"] == "fewer" for w in ws) and any("joined with OR" in q for q in known)):
            continue
        # a time of a timer call that a question about the timer names
        if not g["old"] and not g["new"] and times.intersection(places) and [
                TIME_RE.sub("T", t) for t in g["old_value"]] == [TIME_RE.sub("T", t) for t in g["new_value"]]:
            continue
        call = ws[0]["call"]
        ran = " or ".join(w for w, c_ in (("written", False), ("called", True)) if any(x["call"] == c_ for x in ws))
        shown = target_list(w["target"] for w in ws)
        one = len(set(w["target"] for w in ws)) == 1
        said = []
        if g["old"] or g["new"]:
            old, new = [(list(g[k]) or [""]) for k in ("old", "new")]
            if len(old) == len(new) == 1:
                old, new = [[t] if t else [] for t in cut(old[0], new[0])]
            else:
                old, new = [[t if len(t) <= 160 else t[:157] + "..." for t in ts if t] for ts in (old, new)]
            said.append("The condition of a block with no write or call that Rungstone reads changed: %s before, %s now." % (
                steps_text(old), steps_text(new)) if call is None else
                "The condition under which %s %s %s changed: %s before, %s now." % (
                shown, "is" if one else "are", ran, steps_text(old), steps_text(new)))
        if "old_value" in g:
            pairs = [cut(a, b) for a, b in zip(g["old_value"], g["new_value"])] if len(g["old_value"]) == len(g["new_value"]) else None
            old, new = [", ".join("`%s`" % t for t in ts) or "none" for ts in (zip(*pairs) if pairs else (g["old_value"], g["new_value"]))]
            said.append("The %s %s changed: %s before, %s now." % (
                "inputs of the call of" if call else "expression written to", shown, old, new))
        value = "old_value" in g
        for cases in ("more", "fewer") if call is not None else ():
            of = [w["target"] for w in ws if w["cases"] == cases]
            if of:
                both = len(set(w["cases"] for w in ws)) > 1
                said.append("%s %s in %s cases than before.%s" % (
                    target_list(of) if both else "It" if one else "They",
                    "can now be TRUE" if value else "%s now %s" % ("is" if len(set(of)) == 1 else "are", ran), cases,
                    " Can that bypass an interlock or a stop?" if cases == "more" else
                    " If a stop or a reset depends on it, what does that in the cases left out?"))
        said.append("Is the change intended in every mode (auto, manual, fault, restart)?")
        rv.ask("interlock", "%s line %s" % (r, ws[0]["line"]), " ".join(said), snippet((about or hunks)[0]) if hunks else [])


ST_TOKEN_RE = re.compile(r"(?i)\b(AND_THEN|OR_ELSE|AND|OR|XOR|NOT)\b|(\"[^\"]*\"(?:\.(?:\"[^\"]*\"|[A-Za-z_]\w*))*)|"
                         r"'[^']*'|(:=|[()&;,]|<>|<=|>=|[<>=+\-*/])|"
                         r"(#?[A-Za-z_][\w]*(?:\.[A-Za-z_#\"][\w\"]*)*(?:\[[^\]]*\])?)")
BOOL_OPS = {"AND", "AND_THEN", "&", "OR", "OR_ELSE", "XOR"}
CONST_WRITE_RE = re.compile(r"(?i)^\s*(%s)\s*:=\s*(TRUE|FALSE)\s*;" % de.plc_text.ST_NAME)


def operand_forms(lines, scl=False):
    """{identifier: set of (negated, joining operator)} for each identifier a run of structured-text lines reads.
    The joining operator is the AND/OR/XOR on its left, else the one on its right, else '' (an operand on its own)."""
    out = {}
    for x in lines:
        text = LINE_COMMENT_RE.sub("", x.get("text") or "")
        text = TIME_RE.sub(" ", text)
        m = re.match(r"^\s*%s\s*:=" % de.plc_text.ST_NAME, text)
        if m:
            text = text[m.end():]
        toks = []
        for t in ST_TOKEN_RE.finditer(text):
            # in SCL a double-quoted token is a global or DB name; in IEC structured text it is a string
            word, op, ident = t.group(1), t.group(3), t.group(4) or (t.group(2) if scl else None)
            toks.append(("op", word.upper()) if word else ("op", op) if op else ("id", ident) if ident else ("lit", t.group(0)))
        for i, (k, v) in enumerate(toks):
            if k != "id" or v.upper() in ST_KEYWORDS or (i + 1 < len(toks) and toks[i + 1] == ("op", "(")):
                continue
            j = i - 1
            negated = False
            while j >= 0 and toks[j] == ("op", "NOT"):
                negated = not negated
                j -= 1
            if j >= 0 and toks[j] == ("op", "(") and j > 0 and toks[j - 1] == ("op", "NOT"):
                negated, j = not negated, j - 2
            k = i + 1
            # x = FALSE and x <> TRUE read x inverted, as NOT x does
            if k + 1 < len(toks) and toks[k] in (("op", "="), ("op", "<>")) and toks[k + 1][0] == "id" and \
                    toks[k + 1][1].upper() in ("TRUE", "FALSE"):
                if (toks[k][1] == "=") != (toks[k + 1][1].upper() == "TRUE"):
                    negated = not negated
                k += 2
            join = toks[j][1] if j >= 0 and toks[j][0] == "op" and toks[j][1] in BOOL_OPS else ""
            if not join and k < len(toks) and toks[k][0] == "op" and toks[k][1] in BOOL_OPS:
                join = toks[k][1]
            out.setdefault(v, set()).add((negated, {"AND_THEN": "AND", "&": "AND", "OR_ELSE": "OR"}.get(join, join)))
    return out


def review_st_conditions(rv, w, h, ev, scl=False):
    """Structured text: the same attention the graph rules give ladder. A condition whose polarity flipped (NOT,
    or a compare with FALSE), an AND that became an OR, a target the new version assigns again at top level
    (overriding an earlier write), and a top-level write of a constant TRUE/FALSE. Statements inside IF, CASE
    and loops are left to the other questions (there a second write or a constant is ordinary branch code),
    except a new write in a branch to a target a top-level line already writes: on the scans where the branch
    runs it overrides that write, as a maintenance or test bypass does.
    Rule based: a change written another way can still pass without a question."""
    writes = sorted(set(h.get("writes") or []))
    tname = ", ".join("`%s`" % t for t in writes)
    in_what = "in the logic that writes %s" % tname if writes else "in this logic"
    if h["op"] == "changed":
        a, b = operand_forms(h.get("old") or [], scl), operand_forms(h.get("new") or [], scl)
        joins = {}
        for n in sorted(set(a).intersection(b)):
            if a[n] == b[n]:
                continue
            na, nb = set(x[0] for x in a[n]), set(x[0] for x in b[n])
            if len(na) == 1 and len(nb) == 1 and na != nb:
                rv.ask("interlock", w, "`%s` is now read %s %s (it was read %s). Is the inverted condition intended, "
                       "and what happens now when `%s` is in its normal state?"
                       % (n, "inverted (NOT, or compared with FALSE)" if True in nb else "without NOT", in_what,
                          "inverted" if True in na else "without NOT", n), ev)
            ja, jb = set(x[1] for x in a[n]), set(x[1] for x in b[n])
            if len(ja) == 1 and len(jb) == 1 and ja != jb and "" not in ja and "" not in jb:
                joins.setdefault((list(ja)[0], list(jb)[0]), []).append(n)
        for (oa, ob), ns in sorted(joins.items()):
            names = ", ".join("`%s`" % n for n in ns)
            extra = (" With OR, %s can now be TRUE without every one of them." % tname) if ob == "OR" and writes else \
                (" With OR, the expression can now be TRUE without every one of them." if ob == "OR" else "")
            rv.ask("interlock", w, "%s %s now joined with %s instead of %s %s.%s Was that intended?"
                   % (names, "is" if len(ns) == 1 else "are", ob, oa, in_what, extra), ev)
    for t in h.get("assigned_again") or []:
        rv.ask("interlock", w, "`%s` is now assigned on more than one top-level line of this POU (outside IF, CASE "
               "and loops). The later assignment overrides the earlier one on every scan, so from that line on "
               "`%s` no longer depends on the earlier one's conditions. Which assignment is meant to win?" % (t, t), ev)
    for t in h.get("written_in_branch") or []:
        rv.ask("interlock", w, "`%s` is now written again inside an IF, CASE or loop, after a top-level line that "
               "already writes it. On the scans where that branch runs, the new write overrides the top-level one "
               "and its conditions. Is this a bypass (maintenance, test, manual), and what limits when it can run?"
               % t, ev)
    if h["op"] in ("added", "changed"):
        top = h.get("top_level")
        old_const = set(m.group(1) for m in (CONST_WRITE_RE.match(x.get("text") or "") for x in h.get("old") or []) if m)
        for x in h.get("new") or []:
            m = CONST_WRITE_RE.match(x.get("text") or "")
            if m and m.group(1) not in old_const and (top is None or x.get("number") in top):
                v = m.group(2).upper()
                rv.ask("interlock", w, "`%s` is now set to the constant %s here, outside any IF, CASE or loop, so on "
                       "every scan it is %s from this line until something later writes it. Was that intended?"
                       % (m.group(1), v, v), ev)


ASSIGN_RE = re.compile(r"^\s*([A-Za-z_#][\w.\[\]#%]*)\s*:=\s*(.*)$")


def written(lines):
    """The targets a run of structured-text lines assigns."""
    return set(st_guards.plain(m.group(1)) for m in (ASSIGN_RE.match(x.get("text") or "") for x in lines) if m)


def per_target(h, gone_at=None):
    """For ST assignments: {target: identifiers its old expression read and its new one no longer reads}. A target
    whose write is gone (gone_at: {old line: target}) is one of them, with what the new lines do not read.
    None when the hunk is not plain assignments (ladder rungs, IF blocks), so the caller asks per hunk."""
    def collect(lines):
        out = {}
        for x in lines:
            m = ASSIGN_RE.match(x.get("text") or "")
            if not m:
                return None
            out.setdefault(m.group(1).lstrip("#"), set()).update(idents([{"text": m.group(2)}]))
        return out
    a, b = collect(h.get("old") or []), collect(h.get("new") or [])
    if a is None or b is None:
        return None
    gone = set((gone_at or {}).get(x.get("number")) for x in h.get("old") or [])
    new = set().union(*b.values()) if b else set()
    # what a latch reads of itself (Motor := Start OR Motor) is no condition of it
    return dict((t, a[t] - (b[t] if t in b else set() if h["op"] == "removed" else new) - {t})
                for t in a if t in b or h["op"] == "removed" or t in gone)


def review_timers(rv, w, h, ev):
    old_text = " ".join(x["text"] for x in h.get("old") or [])
    new_text = " ".join(x["text"] for x in h.get("new") or [])
    ot = [m.group(0) for m in TIME_RE.finditer(old_text)]
    nt = [m.group(0) for m in TIME_RE.finditer(new_text)]
    if ot and nt and sorted(ot) != sorted(nt):
        rv.ask("timer", w, "A time value changed (%s -> %s). What sets the new value, and does anything downstream "
               "(alarm delays, HMI text, other timers) assume the old one?" % (", ".join(ot), ", ".join(nt)), ev)
    elif ot and not nt and h["op"] != "added":
        rv.ask("timer", w, "A time value (%s) is gone from this logic. Was the delay meant to be removed?" % ", ".join(ot), ev)
    op = dict((m.group(2), m.group(3)) for m in LADDER_PRESET_RE.finditer(old_text))
    np_ = dict((m.group(2), m.group(3)) for m in LADDER_PRESET_RE.finditer(new_text))
    for t in sorted(set(op).intersection(np_)):
        if op[t] != np_[t] and (op[t], np_[t]) not in rv.rll_presets:
            rv.ask("timer", w, "Timer `%s` preset changed from %s to %s. Is the new delay what the process needs?" % (t, op[t], np_[t]), ev)
    of, nf = set(TIMER_FB_RE.findall(old_text)), set(TIMER_FB_RE.findall(new_text))
    if of != nf and (of or nf):
        rv.ask("timer", w, "Timer instructions changed here (%s -> %s). Does the timing behaviour on restart, power loss "
               "and reset stay as intended?" % (", ".join(sorted(of)) or "none", ", ".join(sorted(nf)) or "none"), ev)


ADDRESS_MOVED = "`%s` moved from %s to %s. Does the wiring or the device mapping match the new address?"


def declared_address(text):
    m = re.match(r'\s*(?:"[^"]*"|\w+)\s*AT\s+(%[^\s:]+)', text, re.I)
    return m.group(1) if m else None


def review_declarations(rv, res):
    # a global whose address changed is asked about as a tag (review_declared)
    moved = set((t["name"], t["changes"]["address"]["old"], t["changes"]["address"]["new"])
                for t in res["tags"]["changed"] if "address" in t["changes"])
    for d in res.get("declarations") or []:
        w = "%s %s" % (d["kind"], d["object"])
        for h, olds, news in changed_declarations(d["hunks"]):
            ev = snippet(h)
            for n in sorted(set(olds).intersection(news)):
                a, b = olds[n][0], news[n][0]
                if a != b and (a is not None or b is not None):
                    cat = "timer" if TIME_RE.search((a or "") + (b or "")) or re.search(r":\s*L?TIME\b", news[n][1], re.I) else "type"
                    rv.ask(cat, w, "Initial value of `%s` changed (%s -> %s). When does the new value take effect on the "
                           "running machine (a download, a cold start, never for a PERSISTENT/RETAIN value), and does "
                           "anything rely on the old one?" % (n, a or "none", b or "none"), ev)
            for n in sorted(set(olds).intersection(news)):
                a, b = (declared_address(x[n][1]) for x in (olds, news))
                if a != b and (n, a, b) not in moved:
                    rv.ask("io", w, ADDRESS_MOVED % (n, a or "no address", b or "no address"), ev)
            text_old = " ".join(x["text"] for x in h["old"]).upper()
            text_new = " ".join(x["text"] for x in h["new"]).upper()
            for q in ("RETAIN", "PERSISTENT", "CONSTANT"):
                if (q in text_old) != (q in text_new):
                    rv.ask("type", w, "%s was %s here. What happens to the stored values on the next download and power "
                           "cycle?" % (q, "added" if q in text_new else "removed"), ev)


def changed_declarations(hunks):
    """(hunk, old, new) for each hunk of a declaration part: {name: (start value, declaration)} of the declarations
    the hunk's lines belong to, read whole: in a list over several lines the change is on one line only."""
    pp = de.dm.pp
    whole = [pp.DeclText(x) if x is not None else None for x in (getattr(hunks, "old", None), getattr(hunks, "new", None))]
    at = 0   # new lines minus old lines, up to this hunk: where an added or removed line stands on the other side
    for h in hunks:
        out = []
        n_old, n_new = len(h["old"]), len(h["new"])
        i = h["old"][0]["number"] - 1 if n_old else h["new"][0]["number"] - 1 - at
        for text, first, n, side in ((whole[0], i, n_old, "old"), (whole[1], i + at, n_new, "new")):
            out.append(pp.start_values(text.around(first, first + n) if text else "\n".join(x["text"] for x in h[side])))
        at += n_new - n_old
        yield h, out[0], out[1]


def decl_name(text):
    m = re.match(r"^\s*([A-Za-z_]\w*)\s*(?:AT\s+\S+\s*)?:", text or "")
    return m.group(1) if m else None


def type_question(name, old, new):
    so, sn = SIZES.get((old or "").upper()), SIZES.get((new or "").upper())
    q = "`%s` changed type from %s to %s." % (name, old, new)
    if so and sn and sn < so:
        q += " The new type is smaller: can the value overflow or lose precision?"
    elif so and sn:
        q += " The size changes: do the HMI, comms (Modbus, OPC UA, ADS, EtherNet/IP), other controllers and any retained data expect the new size?"
    else:
        q += " Does everything that reads or writes it (HMI, comms, other POUs) use the new type?"
    return q


def review_declared(rv, res):
    for t in res["tags"]["changed"]:
        ch = t["changes"]
        w = "%s%s" % (t["scope"] + " " if t.get("scope") else "", t["name"])
        if "data_type" in ch:
            rv.ask("type", w, type_question(t["name"], ch["data_type"]["old"], ch["data_type"]["new"]))
        if "address" in ch:
            rv.ask("io", w, ADDRESS_MOVED % (t["name"], ch["address"]["old"] or "no address", ch["address"]["new"] or "no address"))
        if "value" in ch:
            rv.ask("parameter", w, mt.Said("The value of constant %s changed (%s -> %s). Everything that uses it "
                                           "changes with it, start values written with it included: is the new value "
                                           "right for each of them?", t["name"], ch["value"]["old"], ch["value"]["new"]))
        for q in ("retain", "persistent", "constant"):
            if q in ch:
                rv.ask("type", w, "`%s` is %s %s. What happens to its value on the next download and power cycle?"
                       % (t["name"], "now" if ch[q]["new"] else "no longer", q.upper()))
    for t in res["tags"]["added"]:
        if de.OUTPUT_ADDR_RE.search(t.get("address") or ""):
            rv.ask("io", "%s %s" % (t.get("scope") or "", t["name"]), "New output `%s` (%s). Which physical point does it "
                   "drive, and is that point free and wired as the drawings say?" % (t["name"], t["address"]))
    for d in res["data_types"]["changed"]:
        for m in d["members"]:
            if m["old"] and m["new"]:
                rv.ask("type", "type %s" % d["name"], type_question("%s.%s" % (d["name"], m["name"]), m["old"], m["new"]))
        if d.get("member_order"):
            rv.ask("type", "type %s" % d["name"], "Members of `%s` are in a new order. Does anything copy it byte for byte, "
                   "send it over comms, map it to I/O or keep it retained, where the layout change matters?" % d["name"])
        if any(not m["old"] or not m["new"] for m in d["members"]):
            rv.ask("type", "type %s" % d["name"], "Members of `%s` were added or removed. Does anything copy it byte for "
                   "byte, send it over comms or keep it retained, where the layout change matters?" % d["name"])
        values = d.get("values") or []
        renumbered = [v for v in values if v["old"] and v["new"]]
        if renumbered:
            rv.ask("type", "type %s" % d["name"], "Enum `%s`: %s. Is the number stored, sent over comms, shown on the HMI or "
                   "kept in recipes or retained data, where the old number now means something else?"
                   % (d["name"], "; ".join("`%s` %s -> %s" % (v["name"], v["old"], v["new"]) for v in renumbered)))
        if any(not v["old"] or not v["new"] for v in values):
            rv.ask("type", "type %s" % d["name"], "Values of enum `%s` were added or removed. Does every CASE on it handle the "
                   "new values, and does nothing still use a removed one?" % d["name"])
    for c in res["routines"]["changed"]:
        members = [i["name"] for i in c["interface"] if (i["name"] or "").split(" ")[0] in ("METHOD", "PROPERTY")]
        if members:
            rv.ask("parameter", c["routine"], "The methods or properties of interface `%s` changed (%s). Every function "
                   "block that implements it, and every caller, must change the same way: were they all updated?"
                   % (c["routine"], ", ".join(members)))
    for a in (res.get("aois") or {}).get("changed") or []:
        access = [c["item"].rsplit(" ", 1)[0] for c in a["changes"] if c["item"].endswith(" external_access")]
        if access:
            rv.ask("parameter", "AOI %s" % a["name"], "ExternalAccess changed on %s of AOI `%s`. Which HMIs, other "
                   "controllers or comms can now write, or can no longer read, them, and is that intended?"
                   % (", ".join(access), a["name"]))
        modes = [c for c in a["changes"] if c["item"] == "scan modes executed"]
        if modes:
            rv.ask("parameter", "AOI %s" % a["name"], "AOI `%s` now runs its routines in these scan modes: %s (was %s). "
                   "What do its outputs do on first scan, after a mode change, and while EnableIn is false?"
                   % (a["name"], modes[0]["new"] or "none", modes[0]["old"] or "none"))
        order = [c for c in a["changes"] if c["item"] == "local tag order"]
        if order:
            rv.ask("parameter", "AOI %s" % a["name"], "The local tags of AOI `%s` are in a different order in its "
                   "definition (%s -> %s). Was the new order intended?" % (a["name"], order[0]["old"], order[0]["new"]))
        shape = [c["item"] for c in a["changes"] if c["item"] not in ("revision", "description", "scan modes executed")
                 and not c["item"].endswith((" external_access", " visible", " description", " radix"))
                 and not c["item"].startswith("local tag")]
        if shape:
            rv.ask("parameter", "AOI %s" % a["name"], "The parameters of AOI `%s` changed (%s). Do all its calls and their "
                   "tags match the new definition?" % (a["name"], ", ".join(shape)))


def merge_tasks(tasks):
    """One entry per task when the PLC task object and the real-time task changed the same way."""
    out, seen = [], {}
    for t in tasks:
        base = t["name"].split(" (")[0]
        key = (base, json.dumps([{k: v for k, v in (x or {}).items() if k in ("interval", "priority")} for x in (t["old"], t["new"])]))
        if key in seen and t["old"] and t["new"]:
            seen[key]["name"] = base
            continue
        seen[key] = dict(t)
        out.append(seen[key])
    return out


def review_tasks(rv, res):
    by_name = {}
    for t in merge_tasks(res["tasks"]):
        a, b = t["old"], t["new"]
        if not a or not b:
            rv.ask("task", t["name"], "Task `%s` was %s. Which POUs now run (or stop running), and at what rate?"
                   % (t["name"], "added" if b else "removed"))
            continue
        if a.get("interval") != b.get("interval"):
            rv.ask("task", t["name"], "Cycle time of `%s` changed (%s -> %s). Does any logic count scans or assume the old "
                   "rate (PID sample time, filters, scan-count delays, watchdogs), and does the CPU have the headroom?"
                   % (t["name"], a.get("interval"), b.get("interval")))
        if a.get("priority") != b.get("priority"):
            rv.ask("task", t["name"], "Priority of `%s` changed (%s -> %s). Which tasks can now interrupt it, or be "
                   "interrupted by it, and is shared data still consistent?" % (t["name"], a.get("priority"), b.get("priority")))
        if (a.get("programs") or []) != (b.get("programs") or []):
            rv.ask("task", t["name"], "`%s` calls a different list of POUs (%s -> %s). Is the call order intended?"
                   % (t["name"], ", ".join(a.get("programs") or []) or "none", ", ".join(b.get("programs") or []) or "none"))
        by_name.setdefault(t["name"].split(" (")[0], []).append(b.get("interval"))
    for n, vals in by_name.items():
        if len(set(v for v in vals if v)) > 1:
            rv.ask("task", n, "The PLC task object and the real-time task disagree on the cycle time of `%s` (%s). "
                   "Which one is meant?" % (n, ", ".join(sorted(set(v for v in vals if v)))))


def review_io(rv, res):
    io = res.get("io_links") or {}
    for x in io.get("changed", []):
        rv.ask("io", x["plc"], "`%s` is now linked to %s (was %s). Has the field wiring, and the drawings, changed to "
               "match?" % (x["plc"], "; ".join(x["new"]), "; ".join(x["old"])))
    for x in io.get("added", []):
        rv.ask("io", x["plc"], "`%s` is newly linked to %s. Is that channel free and wired to the device the name "
               "says?" % (x["plc"], "; ".join(x["device"])))
    for x in io.get("removed", []):
        rv.ask("io", x["plc"], "`%s` is no longer linked to %s. What value does the logic see now (an input stays at its "
               "last or default value), and does the device on that channel still need driving?" % (x["plc"], "; ".join(x["device"])))


def review_listing(rv, res):
    """Questions about the TwinCAT project file: what is compiled, and which library versions."""
    pl = res.get("project_listing") or {}
    for x in pl.get("libraries_changed", []):
        ch = de.library_changes(x["changes"])
        rv.ask("library", x["name"], "Library `%s` changed (%s). Which of its blocks does this project call, what do the "
               "library's release notes say changed in them, and has the machine run with the new version under the "
               "site's procedure?" % (x["name"], ch))
    for x in pl.get("libraries_added", []):
        rv.ask("library", x["name"], "Library `%s` was added (%s). Which blocks from it are used, and is it the version "
               "the target runtime has?" % (x["name"], x.get("resolution_set") or x.get("resolution") or "version not set"))
    for x in pl.get("libraries_removed", []):
        rv.ask("library", x["name"], "Library `%s` was removed. Does any POU still call a block or use a type from it?"
               % x["name"])
    cd = pl.get("compiler_defines") or {}
    if cd.get("added") or cd.get("removed"):
        what = "; ".join(x for x in ("added %s" % ", ".join(cd["added"]) if cd.get("added") else "",
                                     "removed %s" % ", ".join(cd["removed"]) if cd.get("removed") else "") if x)
        rv.ask("library", "compiler defines", "Compiler defines changed (%s). Code inside {IF defined(...)} is "
               "compiled in or out by these: which parts of the program does that switch, and was the build with "
               "the new set run on the machine under the site's procedure?" % what)
    if pl.get("project_settings_changed"):
        rv.ask("library", "project settings", "Other project settings changed in the .plcproj (%s). Rungstone names "
               "them but does not compare their content: what changed, and does it affect the compiled program?"
               % ", ".join(pl["project_settings_changed"]))
    for x in pl.get("files_removed", []):
        rv.ask("removed", x["path"], "`%s` is no longer listed in the project, so TwinCAT no longer compiles it. Was it "
               "meant to leave the build, and does anything still call what it held?" % x["path"])
    for x in pl.get("not_listed_added", []):
        rv.ask("removed", x, "`%s` is in the project folder but the project does not list it, so it is not compiled "
               "(and Rungstone did not read it). Should it be part of the project?" % x)


def review_removed_and_safety(rv, res):
    for s in res.get("safety") or []:
        if s["change"] in ("added", "removed"):
            rv.ask("safety", s["name"], "Safety-related item `%s` was %s (%s). Rungstone does not read it. Has the safety "
                   "team reviewed this change in the vendor tool?" % (s["name"], s["change"], s.get("reason") or ""))
        elif s["change"].startswith("changed or not"):   # saved results of two runs: not comparable
            rv.ask("safety", s["name"], "Whether safety-related `%s` changed in this commit is not known: %s. Did it "
                   "change? If so, the safety team reviews it in the vendor tool." % (s["name"], s["change"]))
        elif s["change"].startswith("changed"):
            files = [f for f in s.get("files") or [] if f["change"] != "same bytes"]
            which = (" Files: %s." % ", ".join("`%s` (%s)" % (f["path"], f["change"]) for f in files)) if files else ""
            which += (" In it, %s." % s["detail"]) if s.get("detail") else ""   # a withheld data type, by place
            rv.ask("safety", s["name"], "Safety-related `%s` changed in this commit (its fingerprint differs; Rungstone does "
                   "not read its content).%s Has the safety team reviewed the change in the vendor tool?"
                   % (s["name"], which))
        elif not s["change"].startswith("unchanged"):
            rv.ask("safety", s["name"], "`%s` is safety-related and was not compared (%s). Did it change in this commit? "
                   "If so, the safety team reviews it." % (s["name"], s.get("reason") or ""))
    for r in res["routines"]["removed"]:
        rv.ask("removed", r["routine"], "`%s` was removed%s. Does any task, POU, HMI screen or other project still call "
               "it?" % (r["routine"], " (it wrote %s)" % ", ".join(r["writes"]) if r.get("writes") else ""))
    for r in res["routines"]["added"]:
        if r.get("writes"):
            rv.ask("output", r["routine"], "New `%s` writes %s. Does anything else already write those, and which task "
                   "calls it?" % (r["routine"], ", ".join("`%s`" % w for w in r["writes"])))
    for t in res["tags"]["removed"]:
        rv.ask("removed", "%s %s" % (t.get("scope") or "", t["name"]), "`%s` was removed. Do the HMI, alarms, comms or "
               "recipes still reference it?" % t["name"])
    for d in res["data_types"]["removed"]:
        rv.ask("removed", "type %s" % d, "Type `%s` was removed. Is it still used by a library, a comms buffer or a "
               "retained variable?" % d)
    for x in res.get("third_party") or []:
        rv.ask("library", x["name"], "Library or OEM block `%s` was %s. Does the licence and the vendor's version cover "
               "this use?" % (x["name"], x["change"]))


def review_tag_data(rv, res):
    """Questions about values held in Rockwell tag data (tag_data.py): each edited tag, each tag whose data changed
    but was not compared in detail, and one question for values that also change while the controller runs. Every
    name and value from the export is a code span (td.code)."""
    sec = res.get("tag_data") or {}
    Said, Own = mt.Said, mt.Own
    for e in sec.get("changed", []):
        more = e["counts"]["edits"] - min(4, len(e["edits"]))
        if e["where"].startswith("AOI"):
            used = Said("It is a default of the AOI: an instance created from it starts with this value. %s",
                        td.usage_text(e))
        elif e["where"] == "module configuration tag":
            used = Own("It is the module's configuration (how it reads or drives its signals).")
        elif e.get("usage") == "not determined" or e.get("used_by"):
            used = td.usage_text(e)
        else:
            used = Said("%s Is it read by an HMI, a recipe, comms or another controller?", td.usage_text(e))
        rv.ask("data", Said("%s", "%s %s" % (e["scope"], e["name"])), Said(
            "%s: %s%s. %s Was the new value set on purpose, and is it the value the machine should start "
            "with after a download?", Own(td.changed_label(e)), td.edits(e["edits"][:4]),
            Own(" and %d more" % more if more > 0 else ""), used))
    for e in sec.get("not_detailed", []):
        rv.ask("data", Said("%s", "%s %s" % (e["scope"], e["name"])), "The data of %s changed, and its values "
               "were not compared in detail (%s). What changed in it? Compare its values in the vendor tool." % (
                   td.code(e["name"]), e["why"]))
    for x in sec.get("only_in_one", []):
        where = Own(x["where"].capitalize()) if x["where"] in td.ONLY_WHERE else td.code(x["where"].capitalize())
        rv.ask("data", Said("%s", "%s %s" % (x["scope"], x["name"])), Said(
            "%s %s holds data only in the %s version. Was it added or removed on purpose?", where, x["name"],
            Own("before" if x["side"] == "old" else "after")))
    ro = sec.get("running_only") or []
    if ro:
        rv.ask("data", Own("tag data"), Said(
            "%d tag(s) differ only in values that also change while the controller runs (%%s). Was one of the exports "
            "taken from a running controller? If one of these values was set on purpose, which?" % len(ro),
            mt.joined([e["name"] for e in ro[:8]], ", ", " and more" if len(ro) > 8 else "")))


def review_parts(rv, res):
    """One question per named thing (a module, a tag, a routine, the controller) with parts that Rungstone does not
    read and that changed (l5x_parts.py). Safety-related ones are asked about as safety items."""
    by = {}
    for e in (res.get("parts") or {}).get("changed") or []:
        if not e.get("safety"):
            by.setdefault((e.get("file") or "", l5x_parts.group_of(e["path"])), []).append(e)
    for (f, grp), es in sorted(by.items()):
        rv.ask("parts", mt.Said("%s", ("%s: %s" % (f, grp)) if f else grp), mt.Said(
            "%d part(s) of %%s that Rungstone does not read changed: %%s%%s. What changed in them, and was it on "
            "purpose? Compare them in the vendor tool." % len(es), grp,
            mt.joined([mt.Said("%s (%s)", e["path"], mt.Raw(e["change"])) for e in es[:6]]),
            mt.Own(" and %d more" % (len(es) - 6) if len(es) > 6 else "")))


def review(res):
    rv = Review()
    outputs = {o["tag"]: o["kind"] for o in res.get("outputs_written") or []}
    review_removed_and_safety(rv, res)
    review_logic(rv, res, outputs)
    review_declarations(rv, res)
    review_declared(rv, res)
    review_tasks(rv, res)
    review_io(rv, res)
    review_listing(rv, res)
    review_tag_data(rv, res)
    review_parts(rv, res)
    order = [c for c, _ in CATEGORIES]
    items = sorted(rv.items, key=lambda q: order.index(q["category"]))
    for i, q in enumerate(items, 1):
        q["id"] = "Q%d" % i
    counts = dict((c, sum(1 for q in items if q["category"] == c)) for c in order)
    acd = {"acd": res["acd"]} if res.get("acd") else {}     # experimental .ACD input: the versions read
    return dict(acd, **{"tool": "rungstone/review", "old": res.get("old"), "new": res.get("new"), "files": res.get("files"),
            "diff_summary": res.get("summary"), "questions": items,
            "summary": {"questions": len(items), "by_category": dict((k, v) for k, v in counts.items() if v)},
            "not_read": res.get("not_read"),
            "coverage": res.get("coverage"),
            "note": "Questions for the engineer, not findings. Rungstone does not decide whether a change is right; "
                    "the engineer who owns the change answers each question and decides.",
            "not_looked_at": (res.get("not_compared") or []) + stl_not_looked(res) + [mt.Own(
                "How the machine behaves with the change: that needs a simulation (simulated, not hardware-tested) "
                "or a test on the machine under the site's procedure.")]})


def stl_not_looked(res):
    stl = sorted(c["routine"] for c in res["routines"]["changed"] if (c.get("language") or "").upper() == "STL")
    if not stl:
        return []
    return ["STEP 7 STL blocks (%s): questions come from the operands each network reads and writes. The rules that "
            "read ST or ladder text (a condition removed from one assignment, timer presets in an instruction) do not "
            "read STL, so read the diff." % ", ".join(stl)]


def change_lines(res):
    """The change in a few lines, for Markdown: every name and sentence from the export as code
    (_shared/mdtext.py)."""
    C = mt.code
    out = []
    r = res["routines"]
    for c in r["changed"]:
        n = len([h for h in c["hunks"] if h["op"] != "comment"])
        g = ""
        if c.get("graph"):
            g = "; graph: " + "; ".join("%s: %s" % (gd.where_md(d), C(gd.summary_line(d))) for d in c["graph"])
        out.append("- %s: %d change(s)%s%s" % (C(c["routine"]), n, " and its declarations" if c.get("interface") else "", g))
    out += ["- %s added" % C(x["routine"]) for x in r["added"]] + ["- %s removed" % C(x["routine"]) for x in r["removed"]]
    s = res.get("summary") or {}
    extra = [("%d tag(s) changed", s.get("tags_added", 0) + s.get("tags_removed", 0) + s.get("tags_changed", 0)),
             ("%d data type change(s)", s.get("data_types_changed", 0)),
             ("%d declaration(s) changed", s.get("declarations_changed", 0)),
             ("%d task change(s)", s.get("tasks_changed", 0)), ("%d I/O mapping change(s)", s.get("io_links_changed", 0)),
             ("%d AOI definition change(s)", s.get("aoi_changes", 0)),
             ("%d tag(s) with changed data", s.get("tag_data_changed", 0)),
             ("%d tag(s) whose data differs only in values that also change while the controller runs",
              s.get("tag_data_running_only", 0))]
    out += ["- " + f % n for f, n in extra if isinstance(n, int) and n]
    if isinstance(s.get("project_listing_changed"), int) and s["project_listing_changed"]:
        out.append("- %d change(s) to the TwinCAT project file" % s["project_listing_changed"])
    for x in res.get("safety") or []:
        if x["change"] in ("added", "removed") or x["change"].startswith("changed"):
            files = [f["path"] for f in x.get("files") or [] if f["change"] != "same bytes"]
            out.append("- safety-related content changed: %s %s%s (not read; its bytes differ)" % (
                C(x["name"]), mt.word(x["change"], de.SAFETY_CHANGES), " (%s)" % mt.codes(files) if files else ""))
    return out or ["- no differences in what Rungstone compares"]


def qid_md(qid):
    """A question's number (Q1, Q2, ...: Rungstone's own) as it is; anything else as code."""
    return qid if isinstance(qid, str) and re.match(r"^Q[0-9]+$", qid) else mt.code(qid)


def evidence_md(lines):
    """A question's evidence lines (a sign, then text from the export) as a fenced block and its notes."""
    rows = []
    for ln in lines:
        ln = ln if isinstance(ln, str) else str(ln)
        sign = ln[:2] if ln[:2] in ("- ", "+ ", "  ") else ""
        rows.append((sign, ln[len(sign):]))
    return mt.block(rows, "diff")


def to_markdown(rv, res):
    """The review as Markdown. Every name, place, question and line from the exports is inserted through
    _shared/mdtext.py: a question is Rungstone's sentence with names from the export in it, so it is shown whole as
    code."""
    C = mt.code
    cov = rv.get("coverage") or {}
    out = ["# Review questions: %s -> %s" % (C(rv.get("old")), C(rv.get("new"))), ""] + pp.coverage_md(cov) + (
        acd_source.banner(res, C)) + [
           (("Rungstone could not read the logic in this change; the questions below come only from what it "
             "could compare (file fingerprints and project file entries)." if rv.get("questions") else
             "Rungstone could not read this change, so it asks nothing about it.") if cov.get("status") == "none" else
            "Rungstone read this change and lists what an engineer would usually ask about it.") +
           " These are questions, not findings: nothing here says the change is right or wrong. The engineer who "
           "owns the change answers them and decides.", "", "## The change", ""]
    out += change_lines(res) + [""]
    nr = rv.get("not_read") or {}
    if nr.get("old") or nr.get("new"):
        items = [dict(x, side=side, item=None if x["item"] == x["file"] else x["item"])
                 for side in ("old", "new") for x in nr.get(side) or []]
        out += pp.not_read_md(items, "## Not read: changes in these are not shown")
    if not rv["questions"] and cov.get("status") == "none":
        out += ["No questions were asked because nothing was analysed: this is not a clean review.", ""]
    elif not rv["questions"]:
        out += ["No questions came up from the rules Rungstone applies. That says nothing about whether the change "
                "does what it should; read the diff.", ""]
    for cat, title in CATEGORIES:
        qs = [q for q in rv["questions"] if q["category"] == cat]
        if not qs:
            continue
        out += ["## %s" % title, ""]
        for q in qs:
            out.append("**%s** (%s): %s" % (qid_md(q["id"]),
                                            mt.text(q["where"]), mt.text(q["question"])))
            if q["evidence"]:
                out += evidence_md(q["evidence"])
            out.append("")
    out += ["## Not looked at", ""] + ["- " + mt.text(x) for x in rv["not_looked_at"]]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("old", nargs="?")
    ap.add_argument("new", nargs="?")
    ap.add_argument("--diff", help="a diff_exports.py JSON result to review")
    ap.add_argument("--git", nargs="+", metavar="REV")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--path", action="append", default=[])
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB", help=de.EXCLUDE_HELP)
    ap.add_argument("--allow-suspected", action="append", default=[])
    ap.add_argument("--md")
    ap.add_argument("-o", "--out")
    ap.add_argument("--acd-untested", action="store_true", help=de.ACD_HELP)
    a = ap.parse_args(argv)
    with acd_source.reading((a.old, a.new), a.acd_untested):
        return review_and_write(ap, a)


def review_and_write(ap, a):
    if a.diff and (a.git or a.old or a.new):
        ap.error("--diff takes no other inputs")
    if a.diff:
        with open(a.diff, encoding="utf-8") as f:
            res = json.load(f)
    elif a.git:
        if len(a.git) > 2 or a.old or a.new:
            ap.error("--git takes one or two revisions and no OLD/NEW files")
        tmp = tempfile.mkdtemp(prefix="rungstone-review-")
        try:
            consult = {}
            of, nf, cf, listing = de.git_sides(a.repo, a.git[0], a.git[1] if len(a.git) > 1 else None, a.path, tmp,
                                               consult=consult, exclude=a.exclude)
            res = de.run(of, nf, a.allow_suspected, 1, cf, listing_only=True, consult=consult)
            de.add_git_safety(res, listing)
            res = de.scrub_roots(res, [os.path.join(r, side) for r in set((tmp, os.path.realpath(tmp)))
                                       for side in ("old", "new")])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        res["old"], res["new"], res["files"] = a.git[0], a.git[1] if len(a.git) > 1 else "working tree", listing
    elif a.old and a.new:
        res = de.run_inputs(a.old, a.new, a.allow_suspected, 1, exclude=a.exclude)
        res["old"], res["new"] = a.old, a.new
    else:
        ap.error("give --diff FILE, OLD NEW, or --git REV [REV]")
    rv = review(res)
    if a.md:
        os.makedirs(os.path.dirname(os.path.abspath(a.md)), exist_ok=True)
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(to_markdown(rv, res))
    text = json.dumps(rv, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(json.dumps({"written": a.out, "md": a.md, "summary": rv["summary"]}))
    else:
        print(text)


if __name__ == "__main__":
    main()
