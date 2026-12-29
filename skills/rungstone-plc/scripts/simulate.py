"""
simulate.py - pure-Python scan-cycle simulator for Rungstone Verify.

Every scan: apply scenario inputs -> execute the program top to bottom ->
record observed outputs.  Fixed scan time (default 10 ms).  Results are
always labelled "simulated, not hardware-tested".

Programs are loaded with parse_project.parse_file (L5X, RSLogix 500 ASCII /
neutral text, SCL source, IEC ST, PLCopen ST, TwinCAT ST).  Safety logic that
parse_project excluded is never simulated; calling it makes the scenario
"not run".

Supported ladder (Logix neutral text and SLC ASCII):
  XIC XIO OTE OTL OTU ONS OSR OSF TON TOF RTO RES CTU CTD MOV MOVE CLR ADD SUB
  MUL DIV MOD NEG ABS CPT EQU NEQ GRT GEQ LES LEQ LIM SCL(SLC) AND OR XOR
  NOT AFI NOP END TND JSR, scale with parameters, series/parallel branches.
Supported ST/SCL: := assignment, IF/ELSIF/ELSE, CASE (values, lists, ranges),
  FOR, WHILE, REPEAT, RETURN/EXIT, expressions (OR XOR AND & NOT = <> < > <= >=
  + - * / MOD **), TRUE/FALSE, numbers, 16#.., T#.. (ms), #local, "global".m,
  IEC FBs TON TOF TP R_TRIG F_TRIG CTU CTD CTUD (inst(IN:=..) and
  "DB".TON(..) / #t.TON(..) forms), instances of user FUNCTION_BLOCKs in the
  same file (each instance keeps its own variables, nested instances too;
  VAR_IN_OUT is copied in and back), ABS MIN MAX LIMIT SEL NORM_X SCALE_X SQRT
  TRUNC ROUND and *_TO_* conversions. User FUNCTIONs and arrays of FB
  instances are not simulated.
Anything else on an executed path -> verdict "not run" with the reason.

Integer division (documented vendor behaviour):
  Logix DIV / ST:   INT/INT -> truncate; a REAL operand with integer dest -> round
  SLC 500 DIV:      result rounded (half away from zero)
  IEC / S7 SCL:     INT/INT -> truncate toward zero
REAL -> integer stores round to nearest, ties to even (assumption; see
approximations).

Usage:
  simulate.py run --program FILE [--entry NAME] --scenarios S.json [-o out.json]
  simulate.py compare --source FILE --target FILE --mapping mapping.csv \
      --scenarios S.json [--tolerance 1] [--source-entry N] [--target-entry N] \
      [-o verify_results.json] [--state-dir DIR]
"""

import argparse
import csv
import datetime as _dt
from fractions import Fraction
import hashlib
import io
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import parse_project as pp  # noqa: E402
import dependency_map as dm  # noqa: E402
from st_reader import (REAL_TYPES, NotRun, Tok, KEYWORDS, tokenize, Parser, parse_st, parse_expr,  # noqa: E402,F401
                       parse_number, parse_time_literal)
from _shared import linear_re, safe_xml  # noqa: E402

SCL_BLOCK_RE = linear_re.block_regex(("FUNCTION_BLOCK", "PROGRAM", "FUNCTION", "ORGANIZATION_BLOCK"), r'\s+"?\w+')
SCL_BLOCK_NAME_RE = re.compile(r'\s*\w+\s+"?(\w+)')

LABEL = "simulated, not hardware-tested"
APPROXIMATIONS = [
    "Fixed scan time; every task/program runs once per scan in listed order (periodic task rates and priorities not modelled).",
    "Asynchronous Logix I/O updates are not modelled: inputs change only between scans (image-table behaviour).",
    "Text ladder bits are separate signals (writing N7:0 does not change N7:0/3). Typed Logix bits share the word.",
    "REAL to integer stores round to nearest with ties to even; SLC DIV rounds half away from zero.",
    "Timers advance by elapsed simulated time since the instruction last executed; first true scan keeps ACC/ET at 0.",
    "Analog values are whatever the scenario writes; module filtering, update times and over/under-range flags are not modelled.",
    "Power cycle is instantaneous: Rockwell keeps tag values (OTE cleared, TON reset, ONS/OSR storage set, CTU/CTD .CU/.CD set by prescan); "
    "Siemens/IEC reset non-retain variables to their declared initial values. Scenario-driven inputs keep their values.",
    "Faults (division by zero, array bounds, watchdog) are not modelled; they stop the scenario as 'not run'.",
]

IEC_FBS = {"TON", "TOF", "TP", "R_TRIG", "F_TRIG", "CTU", "CTD", "CTUD", "TON_TIME", "TOF_TIME", "TP_TIME",
           "CTU_INT", "CTU_DINT", "CTD_INT", "CTD_DINT", "CTUD_INT", "CTUD_DINT"}
FB_POSITIONAL = {"TON": ["in", "pt"], "TOF": ["in", "pt"], "TP": ["in", "pt"], "R_TRIG": ["clk"], "F_TRIG": ["clk"],
                 "CTU": ["cu", "r", "pv"], "CTD": ["cd", "ld", "pv"], "CTUD": ["cu", "cd", "r", "ld", "pv"]}
FB_OUTPUTS = {"TON": ("q", "et"), "TOF": ("q", "et"), "TP": ("q", "et"),
              "R_TRIG": ("q",), "F_TRIG": ("q",), "CTU": ("q", "cv"), "CTD": ("q", "cv"),
              "CTUD": ("qu", "qd", "cv")}
INT_RANGES = {"SINT": (-128, 127), "INT": (-32768, 32767), "DINT": (-2 ** 31, 2 ** 31 - 1), "LINT": (-2 ** 63, 2 ** 63 - 1),
              "USINT": (0, 255), "BYTE": (0, 255), "UINT": (0, 65535), "WORD": (0, 65535), "UDINT": (0, 2 ** 32 - 1),
              "DWORD": (0, 2 ** 32 - 1), "ULINT": (0, 2 ** 64 - 1), "LWORD": (0, 2 ** 64 - 1),
              "TIME": (-2 ** 31, 2 ** 31 - 1)}
TIMER_MEMBERS = {"pre": "DINT", "acc": "DINT", "en": "BOOL", "tt": "BOOL", "dn": "BOOL"}
COUNTER_MEMBERS = {"pre": "DINT", "acc": "DINT", "cu": "BOOL", "cd": "BOOL", "dn": "BOOL", "ov": "BOOL", "un": "BOOL"}
IEC_FB_MEMBERS = {"in": "BOOL", "q": "BOOL", "pt": "TIME", "et": "TIME", "clk": "BOOL", "cu": "BOOL", "cd": "BOOL",
                  "r": "BOOL", "ld": "BOOL", "qu": "BOOL", "qd": "BOOL", "pv": "INT", "cv": "INT"}


# --------------------------------------------------------------------------
# Names, types, values
# --------------------------------------------------------------------------

def norm(name):
    s = (name or "").strip().lstrip("\\")
    if dm.SLC_RE.fullmatch(s):
        return dm.norm_slc(s).lower()
    s = s.replace('"', "").replace("#", "")
    s = re.sub(r"\s*([.\[\],])\s*", r"\1", s)
    return s.lower()


SLC_KEY_RE = re.compile(r"^(st|mg|pd|[iosbtcrnflad])(\d*):(\d+)(?:\.(\d+))?(?:/(\d+))?(?:\.([a-z]+))?$")


def slc_type(key):
    m = SLC_KEY_RE.match(key)
    if not m:
        return None
    f, _, _, _, bit, member = m.groups()
    if member:
        return "INT" if member in ("acc", "pre", "len", "pos") else "BOOL"
    if bit is not None:
        return "BOOL"
    return {"n": "INT", "i": "INT", "o": "INT", "f": "REAL", "l": "DINT", "s": "INT", "b": "INT"}.get(f)


def is_slc(key):
    return bool(SLC_KEY_RE.match(key))


def round_even(x):
    return int(round(x))


def round_away(x):
    return int(math.floor(abs(x) + 0.5)) * (1 if x >= 0 else -1)


def wrap(v, t):
    lo, hi = INT_RANGES[t]
    span = hi - lo + 1
    return (v - lo) % span + lo


def coerce(v, t):
    if t is None:
        if isinstance(v, bool):
            return v
        return v
    t = t.upper()
    if t == "BOOL":
        return bool(v)
    if t in REAL_TYPES:
        return float(v)
    if t in INT_RANGES:
        if isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                raise NotRun("non-finite REAL stored into %s" % t)
            v = round_even(v)
        return wrap(int(v), t)
    return v


# --------------------------------------------------------------------------
# Ladder compilation
# --------------------------------------------------------------------------

def compile_rung(text):
    toks = []
    if re.search(r"[A-Za-z_]\w*\(", text):
        i, n = 0, len(text)
        while i < n:
            c = text[i]
            if c.isspace() or c == ";":
                i += 1
            elif c in "[,]":
                toks.append(c)
                i += 1
            else:
                m = re.match(r"([A-Za-z_]\w*)\(", text[i:])
                if not m:
                    raise NotRun("cannot parse rung text near %r" % text[i:i + 20])
                j = i + m.end()
                depth = 1
                while j < n and depth:
                    if text[j] == "(":
                        depth += 1
                    elif text[j] == ")":
                        depth -= 1
                    j += 1
                toks.append(("I", m.group(1).upper(), dm.split_args(text[i + m.end():j - 1])))
                i = j
    else:
        words = text.split()
        k = 0
        while k < len(words):
            w = words[k].upper()
            k += 1
            if w in ("SOR", "EOR"):
                continue
            if w == "BST":
                toks.append("[")
                continue
            if w == "NXB":
                toks.append(",")
                continue
            if w == "BND":
                toks.append("]")
                continue
            n_ops = dm.SLC_ARITY.get(w)
            if n_ops is None:
                ops = []
                while k < len(words) and not re.match(r"^[A-Z]{2,5}$", words[k]):
                    ops.append(words[k])
                    k += 1
            else:
                ops = words[k:k + n_ops]
                k += n_ops
            toks.append(("I", w, ops))

    def seq(i):
        out = []
        while i < len(toks):
            t = toks[i]
            if t in (",", "]"):
                return out, i
            if t == "[":
                legs = []
                i += 1
                while True:
                    leg, i = seq(i)
                    legs.append(leg)
                    if i >= len(toks):
                        raise NotRun("unbalanced branch")
                    if toks[i] == ",":
                        i += 1
                        continue
                    i += 1  # ']'
                    break
                out.append(("B", legs))
                continue
            out.append(t)
            i += 1
        return out, i

    tree, i = seq(0)
    if i != len(toks):
        raise NotRun("unbalanced branch")
    return tree


def walk_instr(tree):
    for el in tree:
        if el[0] == "B":
            for leg in el[1]:
                for x in walk_instr(leg):
                    yield x
        else:
            yield el


# --------------------------------------------------------------------------
# Program model
# --------------------------------------------------------------------------

class Program(object):
    def __init__(self, path, entry=None):
        self.path = path
        pr = pp.parse_file(path, pp.Ctx())
        self.pr = pr
        fmt = pr["format"]
        self.fmt = fmt
        if fmt in ("rockwell-l5x", "rockwell-l5k", "ladder-text"):
            self.platform = "rockwell"
        elif fmt.startswith("siemens"):
            self.platform = "siemens"
        else:
            self.platform = "iec"
        self.div_mode = "slc" if fmt == "ladder-text" else ("logix" if fmt in ("rockwell-l5x", "rockwell-l5k") else "iec")
        self.types, self.init, self.retain, self.fb_kind, self.decl_inputs = {}, {}, set(), {}, set()
        self.excluded = set()
        for e in pr.get("excluded_safety", []):
            self.excluded.add(e["name"].split("/")[-1].split(" ")[0].lower())
            self.excluded.add(e["name"].lower())
        self.load_error = None
        self.routines = dict((r["id"].lower(), r) for r in pr.get("routines", []))
        self.compiled = {}
        self.operands = set()
        self.arrays = {}
        self.declared = set()  # includes untyped aliases
        self.ote, self.timers, self.ons, self.counters = set(), {}, {}, {}
        try:
            self.entries = self.pick_entries(entry)
            self.startup = self.pick_startup()
        except NotRun as e:
            self.entries, self.startup = [], []
            self.load_error = e
        programs = {(self.routines[rid].get("program") or "").lower() for rid in self.entries}
        self.tag_scopes = {}
        self.local_names = set()
        self.startup_scopes = {}
        self.private_names = set()
        self.global_keys = {}
        scoped = fmt in ("iec-st", "plcopen-xml") or self.startup
        if scoped:
            for rid in self.entries:
                for sec in self.routines[rid].get("interface", []):
                    if self.is_external(sec["section"]):
                        continue
                    for member in sec["members"]:
                        key = norm(member["name"])
                        if key in self.local_names:
                            self.load_error = NotRun("ambiguous local: %s" % key)
                        self.local_names.add(key)
        selected = {}
        for t in pr.get("tags", []):
            scope = (t.get("scope") or "").lower()
            if scope.startswith("program:") and scope[8:] not in programs:
                continue
            key = norm(t["name"])
            if scope.startswith("global:"):
                self.global_keys[key] = "@global:" + key if key in self.local_names else key
            if key in self.local_names and key not in self.global_keys:
                continue
            previous = self.tag_scopes.get(key)
            if previous is not None and (scoped or fmt in ("rockwell-l5x", "rockwell-l5k")):
                if {previous, scope} & {"controller"} and previous != scope and len(programs) == 1:
                    if scope == "controller":
                        continue
                else:
                    self.load_error = NotRun("ambiguous tag: %s" % key)
            self.tag_scopes[key] = scope
            selected[key] = t
        for t in selected.values():
            dtype = t.get("data_type")
            dims = str(t.get("dimensions") or "")
            if dims and dims != "0" and re.fullmatch(r"[0-9, ]+", dims):
                bounds = ",".join("0..%d" % (int(n) - 1) for n in re.findall(r"\d+", dims))
                dtype = "ARRAY[%s] OF %s" % (bounds, dtype or "UNKNOWN")
            self.declare(self.global_keys.get(norm(t["name"]), t.get("name")), dtype, t.get("retain"))
            if t.get("usage") == "Input":
                self.decl_inputs.add(norm(t["name"]))
        # user function blocks that are instantiated somewhere: their variables live per instance (inst.member)
        self.user_fbs = dict((r["name"].lower(), r) for r in pr.get("routines", [])
                             if (r.get("kind") or "").lower() in ("functionblock", "function_block") and r.get("lines"))
        used = set((m.get("data_type") or "").strip('"').lower() for r in pr.get("routines", [])
                   for sec in r.get("interface", []) for m in sec["members"])
        used.update((t.get("data_type") or "").strip('"').lower() for t in pr.get("tags", []))
        self.user_fbs = dict((n, r) for n, r in self.user_fbs.items() if n in used)
        if fmt == "iec-st":
            for fb in self.user_fbs:
                if sum(r["name"].lower() == fb for r in pr["routines"]) != 1:
                    self.load_error = NotRun("ambiguous function block type: %s" % fb)
        self.fb_init, self.instances, self.instance_scopes = {}, {}, {}
        # Instance locals are declared below under their instance paths only.
        for rid in self.entries:
            r = self.routines[rid]
            if self.fmt == "iec61499-fbt" and r.get("kind") == "algorithm":
                r = self.routines[r["program"].lower()]  # interface belongs to the enclosing BasicFB
            seen = set()
            for sec in r.get("interface", []):
                s = sec["section"].upper()
                for m in sec["members"]:
                    key = norm(m["name"])
                    if scoped and key in seen:
                        self.load_error = NotRun("ambiguous entry declaration: %s" % key)
                    seen.add(key)
                    if scoped and self.is_external(s):
                        self.global_keys.setdefault(key, key)
                        if key in self.local_names or (key in self.types and self.types[key] != (m.get("data_type") or "").upper()):
                            self.load_error = NotRun("conflicting external: %s" % key)
                    self.declare(m["name"], m.get("data_type"), m.get("retain"))
                    if r["name"].lower() in self.user_fbs:
                        continue
                    if "INPUT" in s or (m.get("address") or "").upper().startswith("%I"):
                        self.decl_inputs.add(norm(m["name"]))
        # Each startup POU sees its own private storage and explicit shared
        # declarations. A local in Main is never an implicit startup variable.
        for n, rid in enumerate(self.startup):
            if rid in self.startup_scopes:
                self.load_error = NotRun("ambiguous startup routine: %s" % rid)
            bindings = self.startup_scopes[rid] = {
                key: dest for key, dest in self.global_keys.items() if key in self.tag_scopes}
            seen = set()
            for sec in self.routines[rid].get("interface", []):
                for m in sec["members"]:
                    key = norm(m["name"])
                    dtype = (m.get("data_type") or "").upper()
                    if key in seen:
                        self.load_error = NotRun("ambiguous startup declaration: %s" % key)
                    seen.add(key)
                    if self.is_external(sec["section"]):
                        if self.types.get(self.global_keys.get(key)) != dtype:
                            self.load_error = NotRun("unresolved startup external: %s" % key)
                        else:
                            bindings[key] = self.global_keys[key]
                        continue
                    dest = bindings[key] = "@startup%d:%s" % (n, key)
                    self.private_names.add(key)
                    self.declare(dest, dtype, m.get("retain"))
                    if dtype not in INT_RANGES and dtype not in REAL_TYPES and dtype != "BOOL" and dest not in self.arrays:
                        self.load_error = NotRun("unsupported startup type: %s" % dtype)
        not_read = pp.not_read_items([pr])
        stl = [r["id"] for r in pr.get("routines", []) if r.get("language") == "STL"
               or any(n.get("language") == "STL" for n in r.get("networks") or [])]
        if stl and not not_read:
            # before any entry-point error, which would hide the reason
            self.entries, self.startup = [], []
            self.load_error = NotRun("not simulated: the simulator does not run STEP 7 STL (statement list) "
                                     "logic (%s)" % ", ".join(stl))
        if not_read:
            # a scan that skipped logic which was never read would look like a result; refuse instead. This
            # comes before any entry-point error, which would hide the reason.
            self.entries, self.startup = [], []
            self.load_error = NotRun("not simulated: %s was not read (%s)" % (
                "this file" if fmt in pp.NOT_READ_FORMATS else "part of this program", "; ".join(
                    "%s: %s" % (x["item"], x["reason"]) for x in not_read)))
        self.read_initial_values()
        for k, t in list(self.types.items()):
            if "." not in k and t.lower() in self.user_fbs:
                self.add_instance(k, t.lower(), 0)
        if self.platform == "rockwell" and self.load_error is None:
            for rid in list(self.routines):
                r = self.routines[rid]
                if r.get("program") and r["program"].lower() not in programs:
                    continue
                if r.get("rungs"):
                    try:
                        self.compile_routine(rid)
                    except NotRun:
                        pass

    def declare(self, name, dtype, retain=None):
        if not name:
            return
        k = norm(name)
        self.declared.add(k)
        dt = (dtype or "").upper().strip('"')
        array = re.fullmatch(r"ARRAY\s*\[([^]]+)\]\s*OF\s+(.+)", dt)
        if array:
            ranges = [re.fullmatch(r"\s*(-?\d+)\s*\.\.\s*(-?\d+)\s*", dim)
                      for dim in array.group(1).split(",")]
            if all(ranges):
                self.arrays[k] = (tuple((int(m[1]), int(m[2])) for m in ranges), array.group(2))
            self.types[k] = "ARRAY"
        elif dt in ("TIMER", "FBD_TIMER"):
            for m, t in TIMER_MEMBERS.items():
                self.types["%s.%s" % (k, m)] = t
            self.types[k] = "TIMER"
        elif dt in ("COUNTER", "FBD_COUNTER"):
            for m, t in COUNTER_MEMBERS.items():
                self.types["%s.%s" % (k, m)] = t
            self.types[k] = "COUNTER"
        elif dt in IEC_FBS or dt in ("IEC_TIMER", "IEC_COUNTER", "IEC_LTIMER"):
            base = dt.split("_")[0] if dt not in ("R_TRIG", "F_TRIG") else dt
            self.fb_kind[k] = base if base in FB_POSITIONAL else None
            for m, t in IEC_FB_MEMBERS.items():
                self.types["%s.%s" % (k, m)] = ("DINT" if dt.endswith("DINT") and m in ("pv", "cv") else t)
            self.types[k] = dt
        elif dt:
            base = re.sub(r"\[.*$", "", dt).strip()
            self.types[k] = base
        if retain:
            self.retain.add(k)

    @staticmethod
    def is_external(section):
        return section.upper().startswith("VAR_EXTERNAL") or section.lower() in ("externalvars", "globalvars")

    def fb_members(self, fb):
        """(name, type, section, retain) of an FB's own variables; VAR_EXTERNAL stays global."""
        return [(norm(m["name"]), m.get("data_type"), sec["section"].upper(), m.get("retain"))
                for sec in self.user_fbs[fb].get("interface", []) for m in sec["members"]
                if not self.is_external(sec["section"])]

    def add_instance(self, k, fb, depth):
        """Declare the variables of user FB instance k as k.member, with the FB's initial values."""
        if depth > 16:
            raise NotRun("user FB instances nested deeper than 16 (recursive FB types?)")
        self.instances[k] = fb
        self.types[k] = fb.upper()
        # Resolve references once from the FB declaration, never from its caller.
        bindings = self.instance_scopes[k] = {
            key: dest for key, dest in self.global_keys.items() if key in self.tag_scopes}
        seen = set()
        for section in self.user_fbs[fb].get("interface", []):
            for member in section["members"]:
                name = norm(member["name"])
                if name in seen:
                    self.load_error = NotRun("ambiguous declaration in %s: %s" % (fb, name))
                seen.add(name)
                if self.is_external(section["section"]):
                    dest = self.global_keys.get(name)
                    dtype = (member.get("data_type") or "").upper()
                    if not dest or not dtype or self.types.get(dest) != dtype:
                        self.load_error = NotRun("unresolved or conflicting external in %s: %s" % (fb, name))
                    else:
                        bindings[name] = dest
        for name, dtype, sec, retain in self.fb_members(fb):
            mk = bindings[name] = "%s.%s" % (k, name)
            self.private_names.add(name)
            self.declare(mk, dtype, retain)
            if name in self.fb_init.get(fb, {}):
                self.init[mk] = coerce(self.fb_init[fb][name], self.types.get(mk))
            sub = (dtype or "").strip('"').lower()
            if sub in self.user_fbs:
                self.add_instance(mk, sub, depth + 1)

    # ---- entry selection ----
    def pick_entries(self, entry):
        rs = self.pr.get("routines", [])
        if entry:
            matches = [r for r in rs if r["id"].lower() == entry.lower()]
            if not matches:
                matches = [r for r in rs if r["name"].lower() == entry.lower()]
            if len(matches) > 1:
                raise NotRun("ambiguous entry %s" % entry)
            if matches:
                return [matches[0]["id"].lower()]
            raise NotRun("entry %s not found" % entry)
        if self.fmt in ("rockwell-l5x", "rockwell-l5k"):
            progs = []
            for t in self.pr.get("tasks", []):
                for p in t.get("programs", []):
                    if p not in progs:
                        progs.append(p)
            if not progs:
                progs = sorted(set(r["program"] for r in rs if r.get("main")))
            out = []
            for p in progs:
                main = [r for r in rs if r.get("program") == p and r.get("main")]
                if main:
                    out.append(main[0]["id"].lower())
                elif p.lower() in self.excluded:
                    continue
            if not out:
                raise NotRun("no main routine found to execute")
            return out
        if self.fmt == "ladder-text":
            return [rs[0]["id"].lower()] if rs else []
        cands = [r for r in rs if (r.get("lines") or r.get("networks")) and not self.is_startup(r)]
        for t in self.pr.get("tasks", []):
            names = [p.lower() for p in t.get("programs", [])]
            hit = [r["id"].lower() for r in cands if r["name"].lower() in names]
            if hit:
                return hit
        ob = [r for r in cands if r.get("kind", "").lower() in ("organization_block", "ob")
              and re.search(r"(?i)main|ob1$|program.?cycle", r["name"])]
        if ob:
            return [ob[0]["id"].lower()]
        progs = [r for r in cands if r.get("kind", "").lower() == "program"]
        if progs:
            return [r["id"].lower() for r in progs]
        if len(cands) == 1:
            return [cands[0]["id"].lower()]
        raise NotRun("ambiguous entry point (%s); choose one with --entry" % ", ".join(r["name"] for r in cands))

    @staticmethod
    def is_startup(r):
        return bool(re.search(r"(?i)startup|^ob_?100$|cold.?start", r.get("name", "")))

    def pick_startup(self):
        return [r["id"].lower() for r in self.pr.get("routines", []) if self.is_startup(r)
                and (r.get("lines") or r.get("networks")) and r["id"].lower() not in self.entries]

    # ---- initial values (read for simulation only; never placed in context) ----
    def read_initial_values(self):
        try:
            if self.fmt in ("rockwell-l5x", "rockwell-l5k"):
                text = pp.read_text(self.path)
                if self.fmt == "rockwell-l5k":
                    root, _ = pp.l5k_source.to_l5x_tree(text, pp.SAFETY_MODULE_RE)
                else:
                    root = safe_xml.fromstring(text)
                self._l5x_values(root)
            elif self.fmt == "plcopen-xml":
                root = safe_xml.fromstring(pp.read_text(self.path))
                for owner in root.iter():
                    section = pp.lname(owner)
                    if section == "pou":
                        fb = owner.attrib["name"].lower()
                        interface = pp.kid(owner, "interface")
                        groups = [] if interface is None else list(interface)
                    elif section == "globalVars":
                        fb, groups = None, [owner]
                    else:
                        continue
                    for group in groups:
                        if fb and pp.lname(group) in ("externalVars", "globalVars"):
                            continue
                        for v in pp.kids(group, "variable"):
                            key = norm(v.attrib["name"])
                            initial = pp.kid(v, "initialValue")
                            if fb in self.startup_scopes and initial is not None and len(initial) != 1:
                                self.load_error = NotRun("ambiguous startup initializer: %s" % key)
                                continue
                            sv = pp.kid(initial, "simpleValue") if initial is not None else None
                            if sv is None or "value" not in sv.attrib:
                                if initial is not None and (fb in self.startup_scopes or (self.startup and not fb)):
                                    self.load_error = NotRun("unsupported startup initializer: %s" % key)
                                continue
                            raw = sv.attrib["value"]
                            if fb in self.startup_scopes:
                                self._startup_init(fb, key, raw)
                                continue
                            if fb:
                                try:
                                    self.fb_init.setdefault(fb, {})[key] = eval_const(raw)
                                except NotRun:
                                    continue
                                if fb not in self.entries:
                                    continue
                            elif key not in self.tag_scopes:
                                continue
                            self.set_init(key if fb else self.global_keys.get(key, key), raw)
            elif self.fmt == "iec61499-fbt":
                root = safe_xml.fromstring(pp.read_text(self.path))
                for v in root.iter():
                    if pp.lname(v) == "VarDeclaration" and v.attrib.get("Name") and v.attrib.get("InitialValue"):
                        self.set_init(v.attrib["Name"], v.attrib["InitialValue"])
            elif self.fmt == "iec-st":
                self._st_initial_values(pp.strip_comments(pp.read_text(self.path)))
            elif self.fmt in ("siemens-scl", "beckhoff-twincat"):
                # a, b : INT := 1; as one declaration per name
                text = pp.split_name_lists(pp.strip_comments(pp.read_text(self.path)))
                spans = [(m.start(), m.end(), SCL_BLOCK_NAME_RE.match(m.group(0)).group(1).lower())
                         for m in SCL_BLOCK_RE.finditer(text)]
                entry_names = set(self.routines[e]["name"].lower() for e in self.entries if e in self.routines)
                for m in re.finditer(r'(?im)^[^\S\n]*("[^"]+"|[A-Za-z_]\w*)\s*(?:\{[^}]*\})?\s*(?:AT\s+%\S+\s*)?:\s*[^;:=]+?:=\s*([^;]+);', text):
                    fb = next((n for a, b, n in spans if a <= m.start() < b), None)
                    key = norm(m.group(1))
                    if fb in self.startup_scopes:
                        self._startup_init(fb, key, m.group(2).strip())
                        continue
                    if fb:
                        try:
                            self.fb_init.setdefault(fb, {})[norm(m.group(1))] = eval_const(m.group(2).strip())
                        except NotRun:
                            pass
                        if fb not in entry_names:
                            continue
                    self.set_init(key if fb else self.global_keys.get(key, key), m.group(2).strip())
        except (NotRun, safe_xml.ParseError, safe_xml.UnsafeXMLError, ValueError, OverflowError):
            if self.startup:
                self.load_error = NotRun("could not load startup declarations")

    def _st_initial_values(self, text):
        # Read the same declarations as the parser, including inline VAR blocks.
        headers = [(0, None)] + [(m.start(), norm(m.group(2))) for m in pp.BLOCK_START_RE.finditer(text)]
        for i, (start, owner) in enumerate(headers):
            stop = headers[i + 1][0] if i + 1 < len(headers) else len(text)
            for section, decl in pp.parse_decls(text[start:stop], keep_text=True):
                key = norm(decl["name"])
                _, marker, value = decl.get("_text", "").partition(":=")
                if not marker:
                    if decl.get("gap") and owner in self.startup_scopes:
                        self.load_error = NotRun("incomplete startup declaration: %s" % key)
                    continue
                raw = value.strip().rstrip(";").strip()
                if self.is_external(section) and (owner in self.user_fbs or owner in self.entries):
                    self.load_error = NotRun("invalid external initializer: %s" % key)
                elif section.startswith("VAR_GLOBAL"):
                    self.set_init(self.global_keys.get(key, key), raw)
                elif owner in self.startup_scopes:
                    self._startup_init(owner, key, raw)
                elif owner:
                    if owner in self.user_fbs:
                        try:
                            self.fb_init.setdefault(owner, {})[key] = eval_const(raw)
                        except NotRun:
                            self.load_error = NotRun("unsupported instance initializer: %s" % key)
                    if owner in self.entries:
                        self.set_init(key, raw)

    def _startup_init(self, rid, key, raw):
        dest = self.startup_scopes[rid].get(key)
        if not dest or not dest.startswith("@startup"):
            self.load_error = NotRun("invalid startup initializer: %s" % key)
            return
        self.set_init(dest, raw)

    def set_init(self, name, raw):
        raw = raw.strip()
        k = norm(name)
        if k in self.arrays:
            bounds, dtype = self.arrays[k]
            try:
                if len(bounds) != 1 or not raw.startswith("[") or not raw.endswith("]"):
                    raise ValueError
                lo, hi = bounds[0]
                values = raw[1:-1].split(",")
                if len(values) != hi - lo + 1:
                    raise ValueError
                for i, item in enumerate(values, lo):
                    self.init["%s[%d]" % (k, i)] = coerce(eval_const(item.strip()), dtype)
            except (NotRun, ValueError, OverflowError):
                self.load_error = NotRun("unsupported array initializer: %s" % k)
            return
        try:
            v = eval_const(raw)
            if k.startswith("@startup") and (not isinstance(v, (int, float)) or
                                             (isinstance(v, float) and not math.isfinite(v))):
                raise ValueError
            self.init[k] = coerce(v, self.types.get(k))
        except (NotRun, ValueError, OverflowError):
            if k.startswith("@startup") or k in self.global_keys.values() or k in self.global_keys:
                self.load_error = NotRun("unsupported initializer: %s" % k)

    def _l5x_values(self, root):
        for owner in root.iter():
            if pp.lname(owner) not in ("Controller", "Program"):
                continue
            scope = "controller" if pp.lname(owner) == "Controller" else "program:" + owner.attrib["Name"].lower()
            group = pp.kid(owner, "Tags")
            if group is not None:
                self._tag_values(group, scope)

    def _tag_values(self, group, scope):
        for tags in pp.kids(group, "Tag"):
            if tags.attrib.get("TagType") == "Alias" or self.tag_scopes.get(norm(tags.attrib["Name"])) != scope:
                continue
            name = tags.attrib.get("Name")
            if self.types.get(norm(name)) == "ARRAY":
                try:
                    self._array_values(norm(name), pp.kids(tags, "Data"))
                except (NotRun, ValueError, OverflowError, KeyError):
                    self.load_error = NotRun("unsupported or invalid array initializer: %s" % name)
                continue
            for data in tags:
                if self.fmt == "rockwell-l5k" and pp.lname(data) == "Data" and data.text:
                    self.set_raw(norm(name), data.text.strip())
                if pp.lname(data) != "Data" or data.attrib.get("Format") != "Decorated":
                    continue
                for el in data.iter():
                    ln = pp.lname(el)
                    if ln == "DataValue" and el.attrib.get("Value") is not None:
                        self.set_raw(norm(name), el.attrib["Value"])
                    elif ln == "DataValueMember" and el.attrib.get("Value") is not None:
                        self.set_raw("%s.%s" % (norm(name), el.attrib["Name"].lower()), el.attrib["Value"])

    def _array_values(self, key, data):
        """Read one complete scalar array. Prefer indexed Decorated values over raw data."""
        if not data:
            return
        bounds, dtype = self.arrays[key]
        size = math.prod(hi - lo + 1 for lo, hi in bounds)
        decorated = [d for d in data if d.attrib.get("Format") == "Decorated"]
        if decorated:
            if len(decorated) != 1 or len(decorated[0]) != 1:
                raise ValueError
            array = decorated[0][0]
            if pp.lname(array) != "Array" or array.attrib.get("DataType", dtype).upper() != dtype:
                raise ValueError
            if "Dimensions" in array.attrib:
                dims = [int(x) for x in array.attrib["Dimensions"].replace(",", " ").split()]
                if dims != [hi - lo + 1 for lo, hi in bounds]:
                    raise ValueError
            entries = []
            for element in array:
                if pp.lname(element) != "Element" or len(element):
                    raise ValueError
                entries.append((norm(key + element.attrib["Index"]), element.attrib["Value"]))
        else:
            # Only unambiguous one-dimensional L5K literals are supported.
            if len(data) != 1 or data[0].attrib.get("Format") != "L5K" or len(bounds) != 1:
                raise ValueError
            raw = (data[0].text or "").strip()
            if not raw.startswith("[") or not raw.endswith("]"):
                raise ValueError
            entries = [("%s[%d]" % (key, i), value.strip())
                       for i, value in enumerate(raw[1:-1].split(","), bounds[0][0])]
        if len(entries) != size or size <= 0:
            raise ValueError
        values = {}
        for element, literal in entries:
            if not element.startswith(key + "[") or element in values or self.element_type(element) != dtype:
                raise ValueError
            if dtype == "BOOL" and literal.upper() in ("TRUE", "FALSE"):
                value = literal.upper() == "TRUE"
            else:
                value = parse_number(literal)
            if value is None or (isinstance(value, float) and not math.isfinite(value)):
                raise ValueError
            if dtype in INT_RANGES and isinstance(value, float):
                raise ValueError
            if dtype == "BOOL" and value not in (0, 1):
                raise ValueError
            values[element] = coerce(value, dtype)
        self.init.update(values)

    def set_raw(self, k, val):
        v = parse_number(val.replace("_", "")) if not val.startswith("2#") else int(val[2:].replace("_", ""), 2)
        if v is None:
            return
        self.init[k] = coerce(v, self.types.get(k))

    # ---- compilation ----
    def compile_routine(self, rid):
        if rid in self.compiled:
            c = self.compiled[rid]
            if isinstance(c, NotRun):
                raise c
            return c
        r = self.routines.get(rid)
        try:
            if r is None:
                raise NotRun("routine %s not found" % rid)
            if r.get("protected"):
                raise NotRun("routine %s is source-protected" % r["id"])
            if r.get("rungs"):
                rungs = []
                for x in r["rungs"]:
                    where = "%s rung %s" % (r["id"], x.get("number"))
                    if x.get("withheld"):
                        rungs.append((where, NotRun("rung withheld as safety logic", where)))
                        continue
                    try:
                        tree = compile_rung(x.get("text") or "")
                    except NotRun as e:
                        rungs.append((where, NotRun(e.reason, where)))
                        continue
                    rungs.append((where, tree))
                    self.note_instructions(tree)
                c = ("ladder", rungs)
            elif r.get("lines") or (r.get("networks") and all(n.get("text") is not None and not n.get("summarized") and not n.get("graph") for n in r["networks"])):
                if r.get("lines"):
                    lines = r["lines"]
                else:
                    lines = []
                    for n in r["networks"]:
                        for i, l in enumerate((n.get("text") or "").splitlines()):
                            lines.append({"number": "%s.%d" % (n["number"], i + 1), "text": l})
                text = "\n".join(l["text"] for l in lines)
                try:
                    body = parse_st(text, logix=(self.fmt in ("rockwell-l5x", "rockwell-l5k")))
                except NotRun as e:
                    ln = lines[e.where]["number"] if isinstance(e.where, int) and e.where < len(lines) else "?"
                    raise NotRun("%s (%s line %s)" % (e.reason, r["id"], ln), "%s line %s" % (r["id"], ln))
                c = ("st", body, [l["number"] for l in lines], r["id"])
            elif r.get("networks"):
                raise NotRun("%s: graphical (LAD/FBD/CFC/SFC) networks are read as graphs but not simulated; provide SCL/ST source or ladder text instead" % r["id"])
            else:
                c = ("ladder", [])
        except NotRun as e:
            self.compiled[rid] = e
            raise
        self.compiled[rid] = c
        return c

    def note_instructions(self, tree):
        for _, mn, ops in walk_instr(tree):
            if not ops:
                continue
            k = norm(ops[0]) if ops else None
            self.operands.update(norm(op) for op in ops if parse_number(op) is None)
            if mn == "OTE":
                self.ote.add(k)
            elif mn in ("TON", "TOF", "RTO"):
                self.timers[k] = mn
                if len(ops) == 4:  # SLC ASCII: timer, time base, preset, accum
                    try:
                        base = float(ops[1])
                    except ValueError:
                        base = 1.0
                    self.timers[k + "#base"] = base
                    pre = parse_number(ops[2])
                    if pre is not None:
                        self.init.setdefault(k + ".pre", pre)
                elif len(ops) >= 2:
                    pre = parse_number(ops[1])
                    if pre is not None:
                        self.init.setdefault(k + ".pre", pre)
            elif mn in ("CTU", "CTD"):
                self.counters[k] = mn
                if len(ops) >= 2:
                    pre = parse_number(ops[1])
                    if pre is not None:
                        self.init.setdefault(k + ".pre", pre)
            elif mn in ("ONS", "OSR", "OSF"):
                self.ons[k] = mn
                if mn in ("OSR", "OSF") and len(ops) > 1:
                    self.ote.add(norm(ops[1]))

    def element_type(self, k):
        root, _, indices = k.partition("[")
        if root not in self.arrays or not re.fullmatch(r"-?(?:0|[1-9]\d*)(?:,-?(?:0|[1-9]\d*))*\]", indices):
            return None
        bounds, dtype = self.arrays[root]
        parts = indices[:-1].split(",")
        if len(parts) != len(bounds) or any(i == "-0" or not lo <= int(i) <= hi
                                             for i, (lo, hi) in zip(parts, bounds)):
            return None
        if dtype in INT_RANGES or dtype in REAL_TYPES or dtype == "BOOL":
            return dtype
        return None

    def word_bit(self, k):
        if self.fmt not in ("rockwell-l5x", "rockwell-l5k") or "." not in k:
            return None
        word, _, bit = k.rpartition(".")
        if not re.fullmatch(r"0|[1-9][0-9]?", bit):
            return None
        dtype = self.element_type(word) if "[" in word else self.types.get(word)
        if dtype in INT_RANGES and dtype != "TIME":
            lo, hi = INT_RANGES[dtype]
            if int(bit) < (hi - lo).bit_length():
                return word, 1 << int(bit)
        return None

    def type_of(self, k):
        if self.word_bit(k):
            return "BOOL"
        if "[" in k and k.partition("[")[0] in self.arrays:
            dtype = self.element_type(k)
            if not dtype:
                raise NotRun("invalid array element: %s" % k)
            return dtype
        t = self.types.get(k)
        if t:
            return t
        if is_slc(k):
            t = slc_type(k)
            if t and self.fmt == "ladder-text" and t == "INT":
                return t
            return t
        m = re.match(r"^(.*)\.(pre|acc|en|tt|dn|cu|cd|ov|un|q|et|pt|cv|pv|in|clk)$", k)
        if m and self.types.get(m.group(1)) in ("TIMER", "COUNTER"):
            return (TIMER_MEMBERS if self.types[m.group(1)] == "TIMER" else COUNTER_MEMBERS).get(m.group(2))
        return None


def eval_const(raw):
    e = parse_expr(raw, logix=False)
    return Sim.const(e)


# --------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------

class TND(Exception):
    pass


class Return(Exception):
    pass


class Exit(Exception):
    pass


class Sim(object):
    def __init__(self, prog, scan_ms=10):
        self.p = prog
        self.scan_ms = scan_ms
        self.now = 0
        self.store = dict(prog.init)
        self.external = set()
        self.first_scan = True
        self.where = None
        self.call_depth = 0
        self.startup_scope = None
        self.scope = None  # declaration name -> storage key in the active user FB

    # ---- store ----
    def get(self, k):
        if k in ("s:fs", "s:1/15"):
            return self.first_scan
        bit = self.p.word_bit(k)
        if bit:
            return bool(self.get(bit[0]) & bit[1])
        if k in self.store:
            return self.store[k]
        t = self.p.type_of(k)
        if t == "BOOL":
            return False
        if t in REAL_TYPES:
            return 0.0
        return 0

    def set(self, k, v):
        bit = self.p.word_bit(k)
        if bit:
            word, mask = bit
            old = self.get(word)
            self.set(word, old | mask if v else old & ~mask)
            return
        t = self.p.type_of(k)
        if isinstance(v, bool) and t is None:
            self.store[k] = v
            return
        self.store[k] = coerce(v, t)

    def set_input(self, k, v):
        self.external.add(k)
        self.set(k, v)

    # ---- scan ----
    def scan(self):
        try:
            if self.first_scan:
                for rid in self.p.startup:
                    self.startup_scope = self.p.startup_scopes[rid]
                    try:
                        self.run_routine(rid)
                    finally:
                        self.startup_scope = None
            for rid in self.p.entries:
                self.run_routine(rid)
        except TND:
            pass
        self.first_scan = False

    def run_routine(self, rid):
        if rid.split("/")[-1] in self.p.excluded or rid in self.p.excluded:
            raise NotRun("calls %s, which was excluded as safety logic and is never simulated" % rid, self.where)
        c = self.p.compile_routine(rid)
        self.call_depth += 1
        if self.call_depth > 32:
            raise NotRun("JSR nesting deeper than 32 (recursion?)", self.where)
        try:
            if c[0] == "ladder":
                for where, tree in c[1]:
                    self.where = where
                    if isinstance(tree, NotRun):
                        raise tree
                    self.seq(tree, True)
            else:
                _, body, linenos, rid_disp = c
                self.st_linenos, self.st_rid = linenos, rid_disp
                try:
                    self.exec_stmts(body)
                except Return:
                    pass
        finally:
            self.call_depth -= 1

    # ---- power cycle ----
    def power_cycle(self):
        p = self.p
        if p.platform == "rockwell":
            for k in sorted(p.ote):
                self.set(self.key(k), False)
            for k, kind in p.timers.items():
                if "#" in k:
                    continue
                self.store.pop(k + ".__frac", None)
                if kind == "TON":
                    for m in ("acc",):
                        self.store[k + "." + m] = 0
                    for m in ("en", "tt", "dn"):
                        self.store[k + "." + m] = False
                elif kind == "TOF":
                    self.store[k + ".acc"] = self.get(k + ".pre")
                    for m in ("en", "tt", "dn"):
                        self.store[k + "." + m] = False
                else:
                    self.store[k + ".en"] = False
                    self.store[k + ".tt"] = False
            for k, kind in p.ons.items():
                self.set(self.key(k), kind != "OSF")
            for k, kind in p.counters.items():
                self.store[k + (".cu" if kind == "CTU" else ".cd")] = True
        else:
            keep = {}
            for k, v in self.store.items():
                base = re.split(r"[.\[]", k, 1)[0]
                if (k in self.external or base in self.external or k in p.retain or base in p.retain
                        or k in p.decl_inputs or base in p.decl_inputs):
                    keep[k] = v
            self.store = dict(p.init)
            self.store.update(keep)
        self.first_scan = True

    # ---- operand helpers (ladder) ----
    def key(self, op):
        op = op.strip()

        def idx(m):
            inner = m.group(1)
            vals = [str(int(self.val(x))) for x in inner.split(",")]
            return "[" + ",".join(vals) + "]"
        if "[" in op:
            op = re.sub(r"\[([^\]]+)\]", idx, op)
        return norm(op)

    def val(self, op):
        op = (op or "").strip()
        if op in ("", "?"):
            return None
        v = parse_number(op)
        if v is not None:
            return v
        if re.fullmatch(r"\\?[A-Za-z_][\w:.\[\]/ ,]*", op) or dm.SLC_RE.fullmatch(op.lstrip("#")):
            if not re.search(r"\s(AND|OR|XOR|MOD|NOT)\s", op.upper()) and not re.search(r"[+\-*/()]", op):
                return self.get(self.key(op.lstrip("#")))
        return self.evaluate(parse_expr(op, logix=True))

    def num(self, op, what):
        v = self.val(op)
        if v is None:
            raise NotRun("%s operand is unset ('?'); give its value in the scenario 'initial'" % what, self.where)
        return v

    # ---- ladder execution ----
    def seq(self, tree, cond):
        for el in tree:
            if el[0] == "B":
                outs = [self.seq(leg, cond) for leg in el[1]]
                cond = any(outs)
            else:
                cond = self.instr(el[1], el[2], cond)
        return cond

    def instr(self, mn, ops, c):
        f = getattr(self, "i_" + mn, None)
        if f is None:
            raise NotRun("unsupported instruction %s" % mn, self.where)
        return f(ops, c)

    def i_XIC(self, o, c):
        return c and bool(self.get(self.key(o[0])))

    def i_XIO(self, o, c):
        return c and not bool(self.get(self.key(o[0])))

    def i_OTE(self, o, c):
        self.set(self.key(o[0]), bool(c))
        return c

    def i_OTL(self, o, c):
        if c:
            self.set(self.key(o[0]), True)
        return c

    def i_OTU(self, o, c):
        if c:
            self.set(self.key(o[0]), False)
        return c

    def i_ONS(self, o, c):
        k = self.key(o[0])
        out = c and not bool(self.get(k))
        self.set(k, bool(c))
        return out

    def i_OSR(self, o, c):
        s, q = self.key(o[0]), self.key(o[1])
        self.set(q, bool(c and not self.get(s)))
        self.set(s, bool(c))
        return c

    def i_OSF(self, o, c):
        s, q = self.key(o[0]), self.key(o[1])
        self.set(q, bool((not c) and self.get(s)))
        self.set(s, bool(c))
        return c

    def _base_ms(self, k):
        return milliseconds(self.p.timers.get(k + "#base", 0.001)) * 1000

    def _advance(self, k, base_ms, pre):
        last = self.store.get(k + ".__last", self.now)
        delta = self.now - last + self.store.get(k + ".__frac", 0)
        acc = int(self.get(k + ".acc"))
        units = int(delta // base_ms)
        self.store[k + ".__frac"] = delta - units * base_ms
        acc = min(acc + units, pre) if acc < pre else acc
        self.set(k + ".acc", acc)
        return acc

    def _timer(self, o, c, kind):
        k = self.key(o[0])
        base_ms = self._base_ms(k)
        if (k + ".pre") not in self.store:
            raise NotRun("preset of %s is unknown (tag data not available); give %s.PRE in the scenario 'initial'" % (o[0], o[0]),
                         self.where)
        pre = int(self.get(k + ".pre"))
        en_prev = bool(self.get(k + ".en"))
        if kind == "TON":
            if c:
                if en_prev:
                    acc = self._advance(k, base_ms, pre)
                else:
                    self.store[k + ".__frac"] = 0
                    acc = int(self.get(k + ".acc"))
                self.set(k + ".en", True)
                done = acc >= pre
                if done and acc > pre:
                    self.set(k + ".acc", pre)
                self.set(k + ".dn", done)
                self.set(k + ".tt", not done)
            else:
                for m in ("en", "tt", "dn"):
                    self.set(k + "." + m, False)
                self.set(k + ".acc", 0)
                self.store[k + ".__frac"] = 0
        elif kind == "TOF":
            if c:
                self.set(k + ".en", True)
                self.set(k + ".dn", True)
                self.set(k + ".tt", False)
                self.set(k + ".acc", 0)
                self.store[k + ".__frac"] = 0
            else:
                if self.get(k + ".dn"):
                    if en_prev:
                        acc = int(self.get(k + ".acc"))
                        self.store[k + ".__frac"] = 0
                    else:
                        acc = self._advance(k, base_ms, pre)
                    if acc >= pre:
                        self.set(k + ".dn", False)
                        self.set(k + ".tt", False)
                    else:
                        self.set(k + ".tt", True)
                self.set(k + ".en", False)
        else:  # RTO
            if c:
                if en_prev:
                    acc = self._advance(k, base_ms, pre)
                else:
                    acc = int(self.get(k + ".acc"))
                self.set(k + ".en", True)
                done = acc >= pre
                self.set(k + ".dn", done)
                self.set(k + ".tt", not done)
            else:
                self.set(k + ".en", False)
                self.set(k + ".tt", False)
        self.store[k + ".__last"] = self.now
        return c

    def i_TON(self, o, c):
        return self._timer(o, c, "TON")

    def i_TOF(self, o, c):
        return self._timer(o, c, "TOF")

    def i_RTO(self, o, c):
        return self._timer(o, c, "RTO")

    def _count(self, o, c, up):
        k = self.key(o[0])
        if (k + ".pre") not in self.store:
            raise NotRun("preset of %s is unknown; give %s.PRE in the scenario 'initial'" % (o[0], o[0]), self.where)
        edge = ".cu" if up else ".cd"
        prev = bool(self.get(k + edge))
        if c and not prev:
            t = self.p.type_of(k + ".acc") or "DINT"
            lo, hi = INT_RANGES.get(t, INT_RANGES["DINT"])
            acc = int(self.get(k + ".acc")) + (1 if up else -1)
            if acc > hi:
                acc = lo
                self.set(k + ".ov", True)
            elif acc < lo:
                acc = hi
                self.set(k + ".un", True)
            self.set(k + ".acc", acc)
        self.set(k + edge, bool(c))
        self.set(k + ".dn", int(self.get(k + ".acc")) >= int(self.get(k + ".pre")))
        return c

    def i_CTU(self, o, c):
        return self._count(o, c, True)

    def i_CTD(self, o, c):
        return self._count(o, c, False)

    def i_RES(self, o, c):
        if c:
            k = self.key(o[0])
            self.set(k + ".acc", 0)
            for m in ("en", "tt", "dn", "cu", "cd", "ov", "un"):
                if (k + "." + m) in self.store or m in ("dn",):
                    self.set(k + "." + m, False)
            self.store[k + ".__frac"] = 0
        return c

    def _store(self, dest, v):
        k = self.key(dest)
        self.set(k, v)

    def i_MOV(self, o, c):
        if c:
            self._store(o[1], self.num(o[0], "MOV source"))
        return c

    i_MOVE = i_MOV

    def i_CLR(self, o, c):
        if c:
            self._store(o[0], 0)
        return c

    def _math(self, o, c, fn):
        if c:
            a, b = self.num(o[0], "source A"), self.num(o[1], "source B")
            self._store(o[2], fn(a, b, self.p.type_of(self.key(o[2]))))
        return c

    def i_ADD(self, o, c):
        return self._math(o, c, lambda a, b, t: a + b)

    def i_SUB(self, o, c):
        return self._math(o, c, lambda a, b, t: a - b)

    def i_MUL(self, o, c):
        return self._math(o, c, lambda a, b, t: a * b)

    def i_DIV(self, o, c):
        return self._math(o, c, lambda a, b, t: self.divide(a, b, t))

    def i_MOD(self, o, c):
        def f(a, b, t):
            if b == 0:
                raise NotRun("MOD by zero: platform fault behaviour is not modelled", self.where)
            return a - b * int(a / b) if isinstance(a, int) and isinstance(b, int) else math.fmod(a, b)
        return self._math(o, c, f)

    def i_AND(self, o, c):
        return self._math(o, c, lambda a, b, t: int(a) & int(b))

    def i_OR(self, o, c):
        return self._math(o, c, lambda a, b, t: int(a) | int(b))

    def i_XOR(self, o, c):
        return self._math(o, c, lambda a, b, t: int(a) ^ int(b))

    def i_NOT(self, o, c):
        if c:
            self._store(o[1], ~int(self.num(o[0], "source")))
        return c

    def i_NEG(self, o, c):
        if c:
            self._store(o[1], -self.num(o[0], "source"))
        return c

    def i_ABS(self, o, c):
        if c:
            self._store(o[1], abs(self.num(o[0], "source")))
        return c

    def i_CPT(self, o, c):
        if c:
            dest = o[0]
            expr = ",".join(o[1:])
            v = self.evaluate(parse_expr(expr, logix=True))
            self._store(dest, v)
        return c

    def _cmp(self, o, c, fn):
        return c and fn(self.num(o[0], "source A"), self.num(o[1], "source B"))

    def i_EQU(self, o, c):
        return self._cmp(o, c, lambda a, b: a == b)

    def i_NEQ(self, o, c):
        return self._cmp(o, c, lambda a, b: a != b)

    def i_GRT(self, o, c):
        return self._cmp(o, c, lambda a, b: a > b)

    def i_GEQ(self, o, c):
        return self._cmp(o, c, lambda a, b: a >= b)

    def i_LES(self, o, c):
        return self._cmp(o, c, lambda a, b: a < b)

    def i_LEQ(self, o, c):
        return self._cmp(o, c, lambda a, b: a <= b)

    def i_LIM(self, o, c):
        lo, t, hi = self.num(o[0], "low"), self.num(o[1], "test"), self.num(o[2], "high")
        return c and ((lo <= t <= hi) if lo <= hi else (t >= lo or t <= hi))

    def i_SCP(self, o, c):
        if c:
            x, a, b, sa, sb = [self.num(o[i], "scale operand %d" % i) for i in range(5)]
            if b == a:
                raise NotRun("scale with parameters: input min = input max", self.where)
            v = (float(x) - a) * (sb - sa) / float(b - a) + sa
            k = self.key(o[5])
            if (self.p.type_of(k) or "INT") not in REAL_TYPES:
                v = round_away(v) if self.p.div_mode == "slc" else round_even(v)
            self.set(k, v)
        return c

    def i_SCL(self, o, c):  # SLC SCL source rate offset dest; dest = src*rate/10000 + offset
        if c:
            src, rate, off = self.num(o[0], "source"), self.num(o[1], "rate"), self.num(o[2], "offset")
            self._store(o[3], round_away(src * rate / 10000.0 + off))
        return c

    def i_AFI(self, o, c):
        return False

    def i_NOP(self, o, c):
        return c

    def i_END(self, o, c):
        return c

    def i_TND(self, o, c):
        if c:
            raise TND()
        return c

    def i_JSR(self, o, c):
        if c:
            target = o[0].strip() if o else ""
            prog = "/".join(self.where.split(" rung")[0].split("/")[:-1]) if self.where else ""
            rid = ("%s/%s" % (prog, target)).lower() if prog else target.lower()
            if target.lower() in self.p.excluded or rid in self.p.excluded:
                raise NotRun("JSR to %s, which was excluded as safety logic and is never simulated" % target, self.where)
            if rid not in self.p.routines:
                raise NotRun("JSR target %s not found in the parsed project" % target, self.where)
            if len(o) > 2:
                raise NotRun("JSR with parameters is not simulated", self.where)
            saved = self.where
            self.run_routine(rid)
            self.where = saved
        return c

    def divide(self, a, b, dest_type):
        if b == 0:
            raise NotRun("division by zero: platform fault behaviour is not modelled", self.where)
        mode = self.p.div_mode
        ints = isinstance(a, int) and isinstance(b, int)
        dest_int = ints if dest_type is None else (dest_type.upper() not in REAL_TYPES)
        if mode == "slc":
            q = float(a) / b
            return round_away(q) if dest_int else q
        if ints:
            q = abs(a) // abs(b)
            return q if (a >= 0) == (b >= 0) else -q
        q = float(a) / b
        return round_even(q) if (mode == "logix" and dest_int) else q

    # ---- expressions ----
    @staticmethod
    def const(e):
        if e[0] == "lit":
            return e[1]
        if e[0] == "neg":
            return -Sim.const(e[1])
        if e[0] == "not":
            return not Sim.const(e[1])
        raise NotRun("not a constant")

    def lv_key(self, lv):
        parts = []
        for kind, v in lv[1]:
            if kind == "n":
                parts.append("." + norm(v) if parts else norm(v))
            elif kind == "addr":
                raise NotRun("absolute address %s is not simulated" % v, self.where)
            elif kind == "slice":
                raise NotRun("bit or byte slice .%s is not simulated" % v, self.where)
            elif kind == "deref":
                raise NotRun("pointer dereference (^) is not simulated", self.where)
            elif kind == "result":
                raise NotRun("a member of a function result is not simulated", self.where)
            else:
                parts.append("[" + ",".join(str(int(self.evaluate(x))) for x in v) + "]")
        if self.scope is not None:
            if parts[0] in self.scope:
                parts[0] = self.scope[parts[0]]
            elif self.p.fmt in ("iec-st", "plcopen-xml"):
                raise NotRun("undeclared function block variable: %s" % parts[0], self.where)
        elif self.startup_scope is not None:
            if parts[0] not in self.startup_scope:
                raise NotRun("undeclared startup variable: %s" % parts[0], self.where)
            parts[0] = self.startup_scope[parts[0]]
        elif parts[0] in self.p.private_names and parts[0] not in self.p.declared:
            raise NotRun("private variable: %s" % parts[0], self.where)
        key = "".join(parts)
        if self.p.fmt == "iec-st" and parts[0] in self.p.instances and len(parts) > 1:
            if key not in self.p.declared and self.p.type_of(key) is None:
                raise NotRun("undeclared instance member: %s" % key, self.where)
        return key

    def evaluate(self, e):
        t = e[0]
        if t == "lit":
            return e[1]
        if t == "var":
            return self.get(self.lv_key(e))
        if t == "not":
            v = self.evaluate(e[1])
            if isinstance(v, bool) or v in (0, 1) and not isinstance(v, float):
                return not v
            return ~int(v)
        if t == "neg":
            return -self.evaluate(e[1])
        if t == "bin":
            op = e[1]
            a = self.evaluate(e[2])
            if op == "AND" and isinstance(a, bool) and not a:
                return False
            if op == "OR" and isinstance(a, bool) and a:
                return True
            b = self.evaluate(e[3])
            if op in ("AND", "OR", "XOR"):
                if isinstance(a, bool) or isinstance(b, bool):
                    a, b = bool(a), bool(b)
                    return {"AND": a and b, "OR": a or b, "XOR": a != b}[op]
                return {"AND": int(a) & int(b), "OR": int(a) | int(b), "XOR": int(a) ^ int(b)}[op]
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "*":
                return a * b
            if op == "/":
                return self.divide(a, b, None if isinstance(a, int) and isinstance(b, int) else "REAL")
            if op == "DIV":
                # integer division, truncated towards zero (SCL a DIV b)
                if not (isinstance(a, int) and isinstance(b, int)) or isinstance(a, bool) or isinstance(b, bool):
                    raise NotRun("DIV on operands that are not integers is not modelled", self.where)
                if b == 0:
                    raise NotRun("division by zero: platform fault behaviour is not modelled", self.where)
                q = abs(a) // abs(b)
                return q if (a >= 0) == (b >= 0) else -q
            if op == "MOD":
                if b == 0:
                    raise NotRun("MOD by zero", self.where)
                return a - b * int(float(a) / b) if isinstance(a, int) and isinstance(b, int) else math.fmod(a, b)
            if op == "**":
                return float(a) ** b
            if op == "=":
                return a == b
            if op == "<>":
                return a != b
            if op == "<":
                return a < b
            if op == ">":
                return a > b
            if op == "<=":
                return a <= b
            if op == ">=":
                return a >= b
        if t == "call":
            return self.func(e[1], e[2], e[3])
        raise NotRun("unsupported expression %r" % (t,), self.where)

    def func(self, name, args, line):
        pos = [self.evaluate(a[1]) for a in args if a[0] == "pos"]
        named = dict((a[1], self.evaluate(a[2])) for a in args if a[0] == "named")

        def arg(i, *names):
            for n in names:
                if n in named:
                    return named[n]
            if i < len(pos):
                return pos[i]
            raise NotRun("%s: missing argument %s" % (name, names[0] if names else i), self.st_where(line))

        if name == "ABS":
            return abs(arg(0, "in"))
        if name in ("MIN", "MAX"):
            vals = pos + [v for k, v in sorted(named.items())]
            return min(vals) if name == "MIN" else max(vals)
        if name == "LIMIT":
            mn, x, mx = arg(0, "mn", "min"), arg(1, "in"), arg(2, "mx", "max")
            return max(mn, min(x, mx))
        if name == "SEL":
            return arg(2, "in1") if arg(0, "g") else arg(1, "in0")
        if name == "NORM_X":
            mn, x, mx = arg(0, "min"), arg(1, "value"), arg(2, "max")
            if mx == mn:
                raise NotRun("NORM_X with MIN = MAX", self.st_where(line))
            return (float(x) - mn) / float(mx - mn)
        if name == "SCALE_X":
            mn, x, mx = arg(0, "min"), arg(1, "value"), arg(2, "max")
            return float(x) * (mx - mn) + mn
        if name == "SQRT":
            return math.sqrt(arg(0, "in"))
        if name == "TRUNC":
            return int(arg(0, "in"))
        if name == "ROUND":
            return round_even(arg(0, "in"))
        m = re.match(r"^(?:([A-Z]+)_)?TO_([A-Z]+)$", name)
        if m:
            src, dst = m.group(1), m.group(2)
            v = arg(0, "in")
            if dst == "TIME" or src == "TIME":
                return int(v)
            if dst in REAL_TYPES:
                return float(v)
            if dst == "BOOL":
                return bool(v)
            if dst in INT_RANGES:
                return coerce(v, dst)
        raise NotRun("function %s is not simulated" % name, self.st_where(line))

    # ---- ST statements ----
    def st_where(self, line):
        try:
            return "%s line %s" % (self.st_rid, self.st_linenos[line])
        except (AttributeError, IndexError, TypeError):
            return self.where

    def assign(self, lv, v):
        self.set(self.lv_key(lv), v)

    def exec_stmts(self, body):
        for s in body:
            self.where = self.st_where(s[1])
            k = s[0]
            if k == "assign":
                self.assign(s[2], self.evaluate(s[3]))
            elif k == "assign_chain":
                v = self.evaluate(s[3])
                for lv in s[2]:
                    self.assign(lv, v)
            elif k == "if":
                for cond, blk in s[2]:
                    if self.evaluate(cond):
                        self.exec_stmts(blk)
                        break
                else:
                    self.exec_stmts(s[3])
            elif k == "case":
                v = self.evaluate(s[2])
                for labels, blk in s[3]:
                    hit = False
                    for lo, hi in labels:
                        a = self.evaluate(lo)
                        if (hi is None and v == a) or (hi is not None and a <= v <= self.evaluate(hi)):
                            hit = True
                            break
                    if hit:
                        self.exec_stmts(blk)
                        break
                else:
                    self.exec_stmts(s[4])
            elif k == "for":
                _, _, var, a, b, step, blk = s
                i, end = self.evaluate(a), self.evaluate(b)
                st = self.evaluate(step) if step is not None else 1
                n = 0
                self.assign(var, i)
                while (i <= end) if st > 0 else (i >= end):
                    try:
                        self.exec_stmts(blk)
                    except Exit:
                        break
                    i = self.get(self.lv_key(var)) + st
                    self.assign(var, i)
                    n += 1
                    if n > 100000:
                        raise NotRun("FOR loop exceeded 100000 iterations", self.where)
            elif k in ("while", "repeat"):
                n = 0
                while True:
                    if k == "while" and not self.evaluate(s[2]):
                        break
                    try:
                        self.exec_stmts(s[3] if k == "while" else s[2])
                    except Exit:
                        break
                    if k == "repeat" and self.evaluate(s[3]):
                        break
                    n += 1
                    if n > 100000:
                        raise NotRun("loop exceeded 100000 iterations (would trip the watchdog)", self.where)
            elif k == "call":
                self.call_fb(s[2], s[3], s[1])
            elif k == "return":
                raise Return()
            elif k == "exit":
                raise Exit()
            elif k == "continue":
                raise NotRun("CONTINUE is not simulated", self.where)
            elif k == "latch":
                raise NotRun("%s= assignment is not simulated" % s[2], self.where)
            elif k == "refassign":
                raise NotRun("REF= assignment is not simulated", self.where)
            elif k == "try":
                raise NotRun("__TRY blocks are not simulated", self.where)
            elif k in ("jmp", "label"):
                raise NotRun("jumps and labels are not simulated", self.where)
            else:
                raise NotRun("statement %s is not simulated" % k, self.where)

    def call_user_fb(self, inst, fb, args):
        """Run a user FB body on instance inst: inputs copied in, the body run in the instance's scope, outputs out."""
        members = self.p.fb_members(fb)
        names = set(n for n, _, _, _ in members)
        inputs = [n for n, _, sec, _ in members if sec in ("VAR_INPUT", "VAR_IN_OUT")]
        in_out = dict((n, None) for n, _, sec, _ in members if sec == "VAR_IN_OUT")
        pi = 0
        for a in args:
            if a[0] == "named":
                if a[1] in ("en", "eno"):
                    continue
                if a[1] not in names:
                    raise NotRun("%s has no input %s" % (fb, a[1]), self.where)
                self.set(inst + "." + a[1], self.evaluate(a[2]))
                if a[1] in in_out:
                    if a[2][0] != "var":
                        raise NotRun("VAR_IN_OUT %s of %s needs a variable" % (a[1], fb), self.where)
                    in_out[a[1]] = a[2]
            elif a[0] == "pos":
                if pi >= len(inputs):
                    raise NotRun("too many arguments to %s" % fb, self.where)
                self.set(inst + "." + inputs[pi], self.evaluate(a[1]))
                pi += 1
        c = self.p.compile_routine(self.p.user_fbs[fb]["id"].lower())
        saved = (self.scope, getattr(self, "st_linenos", None), getattr(self, "st_rid", None), self.where)
        self.call_depth += 1
        if self.call_depth > 32:
            raise NotRun("FB call nesting deeper than 32 (recursion?)", self.where)
        try:
            _, body, linenos, rid_disp = c
            self.scope, self.st_linenos, self.st_rid = self.p.instance_scopes[inst], linenos, rid_disp
            try:
                self.exec_stmts(body)
            except Return:
                pass
        finally:
            self.call_depth -= 1
            self.scope, self.st_linenos, self.st_rid, self.where = saved
        for n, lv in in_out.items():
            if lv is not None:
                self.assign(lv, self.get(inst + "." + n))
        outputs = {n for n, _, sec, _ in members if sec.startswith("VAR_OUTPUT") or sec == "OUTPUTVARS"}
        self.copy_outputs(inst, fb, outputs, args)

    def copy_outputs(self, inst, kind, outputs, args):
        """Copy output associations in the caller's scope after executing the block."""
        seen = set()
        for arg in args:
            if arg[0] != "out":
                continue
            _, name, dest = arg
            if name not in outputs:
                raise NotRun("%s has no output %s" % (kind, name), self.where)
            if name in seen:
                raise NotRun("duplicate output %s on %s" % (name, kind), self.where)
            seen.add(name)
            if dest is not None:
                self.assign(dest, self.get(inst + "." + name))

    def call_fb(self, lv, args, line):
        parts = lv[1]
        last = parts[-1][1].lstrip("#").upper() if parts[-1][0] == "n" else None
        if last in IEC_FBS and len(parts) > 1:
            inst = self.lv_key(("var", parts[:-1], lv[2]))
            kind = last
        else:
            inst = self.lv_key(lv)
            kind = self.p.fb_kind.get(inst)
            dt = self.p.types.get(inst, "")
            if kind is None and dt.upper() in IEC_FBS:
                kind = dt.upper()
        if kind is None and inst in self.p.instances:
            return self.call_user_fb(inst, self.p.instances[inst], args)
        if kind is None:
            raise NotRun("call to %s: not a declared function block instance (user functions and FB arrays are "
                         "not simulated)" % self.lv_key(lv), self.where)
        kind = kind.split("_")[0] if kind not in ("R_TRIG", "F_TRIG") else kind
        if kind in ("CTU", "CTD", "CTUD") and (self.p.types.get(inst, "").upper().endswith("DINT")):
            ctype = "DINT"
        else:
            ctype = "INT"
        names = FB_POSITIONAL.get(kind)
        if names is None:
            raise NotRun("FB type %s is not simulated" % kind, self.where)
        pi = 0
        for a in args:
            if a[0] == "named":
                self.set(inst + "." + a[1], self.evaluate(a[2]))
            elif a[0] == "pos":
                if pi >= len(names):
                    raise NotRun("too many arguments to %s" % kind, self.where)
                self.set(inst + "." + names[pi], self.evaluate(a[1]))
                pi += 1
        g = lambda m: self.get(inst + "." + m)
        st = self.store
        now = self.now
        if kind == "TON":
            if g("in"):
                if not st.get(inst + ".__run"):
                    st[inst + ".__run"] = True
                    st[inst + ".__start"] = now
                et = min(now - st[inst + ".__start"], int(g("pt")))
                self.set(inst + ".et", et)
                self.set(inst + ".q", et >= int(g("pt")))
            else:
                st[inst + ".__run"] = False
                self.set(inst + ".et", 0)
                self.set(inst + ".q", False)
        elif kind == "TOF":
            if g("in"):
                st[inst + ".__run"] = False
                self.set(inst + ".q", True)
                self.set(inst + ".et", 0)
            elif g("q"):
                if not st.get(inst + ".__run"):
                    st[inst + ".__run"] = True
                    st[inst + ".__start"] = now
                et = min(now - st[inst + ".__start"], int(g("pt")))
                self.set(inst + ".et", et)
                if et >= int(g("pt")):
                    self.set(inst + ".q", False)
        elif kind == "TP":
            inn = bool(g("in"))
            if not st.get(inst + ".__act") and inn and not st.get(inst + ".__prev"):
                st[inst + ".__act"] = True
                st[inst + ".__start"] = now
            if st.get(inst + ".__act"):
                et = min(now - st[inst + ".__start"], int(g("pt")))
                self.set(inst + ".et", et)
                self.set(inst + ".q", et < int(g("pt")))
                if et >= int(g("pt")) and not inn:
                    st[inst + ".__act"] = False
                    self.set(inst + ".et", 0)
            st[inst + ".__prev"] = inn
        elif kind in ("R_TRIG", "F_TRIG"):
            clk = bool(g("clk"))
            m = bool(st.get(inst + ".__m", False))
            self.set(inst + ".q", (clk and not m) if kind == "R_TRIG" else (m and not clk))
            st[inst + ".__m"] = clk
        else:
            lo, hi = INT_RANGES[ctype]
            cv = int(g("cv"))
            pv = int(g("pv"))
            if kind in ("CTU", "CTUD"):
                cu = bool(g("cu"))
                if g("r"):
                    cv = 0
                elif cu and not st.get(inst + ".__cu") and cv < hi:
                    cv += 1
                st[inst + ".__cu"] = cu
            if kind in ("CTD", "CTUD"):
                cd = bool(g("cd"))
                if g("ld"):
                    cv = pv
                elif cd and not st.get(inst + ".__cd") and cv > lo:
                    if not (kind == "CTUD" and g("r")):
                        cv -= 1
                st[inst + ".__cd"] = cd
            self.store[inst + ".cv"] = cv
            if kind == "CTU":
                self.set(inst + ".q", cv >= pv)
            elif kind == "CTD":
                self.set(inst + ".q", cv <= 0)
            else:
                self.set(inst + ".qu", cv >= pv)
                self.set(inst + ".qd", cv <= 0)
        self.copy_outputs(inst, kind, FB_OUTPUTS[kind], args)


# --------------------------------------------------------------------------
# Scenarios, mapping, comparison
# --------------------------------------------------------------------------

def milliseconds(value):
    # Decimal text gives identical boundaries for event, duration and export.
    return Fraction(str(value))


def scan_count(sc):
    return milliseconds(sc["duration_ms"]) // milliseconds(sc["scan_ms"]) + 1


def event_cycle(at_ms, scan):
    return max(0, -(-milliseconds(at_ms) // milliseconds(scan)))


def load_scenarios(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    sc = d["scenarios"] if isinstance(d, dict) else d
    for s in sc:
        s.setdefault("scan_ms", 10)
        s.setdefault("events", [])
        s.setdefault("initial", {})
        if "duration_ms" not in s:
            s["duration_ms"] = max([milliseconds(e["at_ms"]) for e in s["events"]] + [0]) + 1000
    return sc


def load_mapping(path):
    """old (normalised) -> (new normalised, conversion or None)."""
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        old = r.get("old_address") or r.get("old_symbol") or r.get("old")
        new = r.get("new_symbol") or r.get("new_address") or r.get("new")
        if not old or not new:
            continue
        conv = None
        m = re.search(r"raw:\s*(-?[\d.]+)\.\.(-?[\d.]+)\s*->\s*(-?[\d.]+)\.\.(-?[\d.]+)", r.get("notes") or "")
        if m:
            conv = tuple(float(x) for x in m.groups())
        out[norm(old)] = (norm(new), conv)
        if r.get("old_symbol") and r.get("old_address"):
            out.setdefault(norm(r["old_symbol"]), (norm(new), conv))
    return out


def map_name(name, mapping):
    k = norm(name)
    if k in mapping:
        return mapping[k]
    m = re.match(r"^(.*)\.([a-z0-9_]+)$", k)
    if m and m.group(1) in mapping and mapping[m.group(1)][1] is None:
        return (mapping[m.group(1)][0] + "." + m.group(2), None)
    return None


def to_target(v, conv):
    if conv is None:
        return v
    a, b, c, d = conv
    return (float(v) - a) * (d - c) / (b - a) + c


def to_target_input(sim, k, v, conv):
    """Scenario value -> target input. A converted analog reading is clamped to the target type's
    range, like an input card that cannot report below 0 or above full scale (no wrap-around)."""
    x = to_target(v, conv)
    t = sim.p.type_of(k)
    if conv is not None and t in INT_RANGES:
        lo, hi = INT_RANGES[t]
        x = min(max(x, lo), hi)
    return x


def to_source_scale(v, conv):
    if conv is None:
        return v
    a, b, c, d = conv
    return (float(v) - c) * (b - a) / (d - c) + a


def scalar(v):
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return v
    return v


def known_signal(prog, key):
    if key.startswith("@"):
        return False
    if prog.word_bit(key):
        return True
    if "[" in key:
        return prog.element_type(key) is not None
    if (key in prog.fb_kind or key in prog.instances or key in prog.timers or key in prog.counters
            or prog.types.get(key) in ("TIMER", "COUNTER", "ARRAY")):
        return False
    base, _, member = key.rpartition(".")
    kind = prog.fb_kind.get(base)
    if kind:
        # The store shares a type table across IEC FBs. Only the inputs and
        # outputs belonging to this FB are meaningful observations.
        return member in FB_POSITIONAL[kind] or member in FB_OUTPUTS[kind]
    if key in prog.declared or key in prog.types or (prog.platform == "rockwell" and key in ("s:fs", "s:1/15")):
        return True
    # Text ladder has no declarations. Require an actual operand, even for
    # syntactically valid SLC addresses (type_of infers those from spelling).
    if prog.fmt == "ladder-text":
        if key in prog.operands:
            return True
        return ((base in prog.timers and member in TIMER_MEMBERS) or
                (base in prog.counters and member in COUNTER_MEMBERS))
    return False


def run_scenario(prog, sc, rename=None):
    """Return (trace dict name->list of values per scan, None) or (None, NotRun)."""
    if prog.load_error:
        return None, prog.load_error
    rename = rename or {}
    sim = Sim(prog, sc.get("scan_ms", 10))
    observe = sc.get("observe", [])
    if not isinstance(observe, list) or not observe:
        return None, NotRun("observe must list at least one signal")
    if (not all(isinstance(n, str) and n.strip() for n in observe) or
            len({norm(n) for n in observe}) != len(observe)):
        return None, NotRun("observe must contain distinct signal names")
    if sim.scan_ms <= 0 or sc["duration_ms"] < 0:
        return None, NotRun("invalid scan period or duration")
    names = set(observe).union(sc.get("initial", {}))
    for event in sc.get("events", []):
        names.update(event.get("set") or {})
    for name in sorted(names):
        key = rename[name][0] if name in rename else norm(name)
        if not known_signal(prog, key):
            return None, NotRun("unknown signal: %s" % key)
    keys = []
    for name in observe:
        r = rename.get(name)
        keys.append((name, r[0] if r else norm(name), r[1] if r else None))
    trace = dict((name, []) for name in observe)
    try:
        for name, v in sc.get("initial", {}).items():
            r = rename.get(name)
            k = r[0] if r else norm(name)
            if name.lower().endswith(".pre") or name.lower().endswith(".pt"):
                sim.set(k, to_target(v, r[1] if r else None))
            else:
                sim.set_input(k, to_target_input(sim, k, v, r[1] if r else None))
        events = sorted(sc.get("events", []), key=lambda e: e["at_ms"])
        cycles = [event_cycle(ev["at_ms"], sc["scan_ms"]) for ev in events]
        ei = 0
        steps = scan_count(sc)
        period = milliseconds(sc["scan_ms"])
        for n in range(steps):
            sim.now = n * period.numerator if period.denominator == 1 else n * period
            while ei < len(events) and cycles[ei] <= n:
                ev = events[ei]
                if ev.get("power_cycle"):
                    sim.power_cycle()
                for name, v in (ev.get("set") or {}).items():
                    r = rename.get(name)
                    sim.set_input(r[0] if r else norm(name), to_target_input(sim, r[0] if r else norm(name), v,
                                                                             r[1] if r else None))
                ei += 1
            sim.scan()
            for name, k, conv in keys:
                trace[name].append(scalar(to_source_scale(sim.get(k), conv)) if conv else scalar(sim.get(k)))
        return trace, None
    except NotRun as e:
        if e.where is None:
            e.where = sim.where
        return None, e


def compress(trace, scan_ms):
    out = {}
    for name, vals in trace.items():
        ch = []
        prev = object()
        for i, v in enumerate(vals):
            if v != prev:
                ch.append([i * scan_ms, v])
                prev = v
        if len(ch) > 60:  # ramps: keep the output compact
            ch = ch[:25] + [["...", "%d changes omitted" % (len(ch) - 50)]] + ch[-25:]
        out[name] = ch
    return out


def cmd_run(args):
    prog = Program(args.program, args.entry)
    res = {"tool": "rungstone/simulate", "label": LABEL, "program": os.path.basename(args.program),
           "format": prog.fmt, "approximations": APPROXIMATIONS, "scenarios": [],
           "coverage": pp.coverage([prog.pr]), "not_read": pp.not_read_items([prog.pr])}
    for sc in load_scenarios(args.scenarios):
        trace, err = run_scenario(prog, sc)
        r = {"id": sc.get("id"), "name": sc.get("name"), "category": sc.get("category"), "label": LABEL}
        if err:
            r.update(verdict="not run", reason=err.reason, where=err.where)
        else:
            # Hash every sample before compressing the human-readable preview.
            digests = {name: hashlib.sha256(json.dumps(values, separators=(",", ":"),
                                                       allow_nan=False).encode()).hexdigest()
                       for name, values in trace.items()}
            r.update(verdict="ran", scans=scan_count(sc), trace_sha256=digests, changes=compress(trace, sc["scan_ms"]),
                     final=dict((k, v[-1] if v else None) for k, v in trace.items()))
        res["scenarios"].append(r)
    return res


def compare_traces(sc, ts, tt, tol):
    first = None
    diffs = {}
    n = min(len(v) for v in ts.values()) if ts else 0
    for i in range(n):
        for name in sc.get("observe", []):
            a, b = ts[name][i], tt[name][i]
            if isinstance(a, bool) or isinstance(b, bool):
                same = a == b  # tolerance never applies to discrete signals
            elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
                if not tol or a == b:
                    same = a == b
                elif type(a) is not type(b):
                    x = a if isinstance(a, float) else b
                    same = math.isfinite(x) and abs(Fraction(a) - Fraction(b)) <= tol
                else:
                    same = abs(a - b) <= tol
            else:
                same = a == b
            if not same:
                diffs[name] = diffs.get(name, 0) + 1
                if first is None:
                    first = {"t_ms": i * sc["scan_ms"], "signal": name, "source": a, "target": b}
    return first, diffs


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


ENGINE = "rungstone-sim"
# The engine's version is the hash of this file: it names the exact simulator that produced a run set.
ENGINE_VERSION = "simulate.py sha256 " + file_sha256(os.path.abspath(__file__))[:16]


RUN_INPUTS = ("source_sha256", "target_sha256", "scenarios_sha256", "mapping_sha256")


def run_set_header(args, root=None):
    """What a compare run set is bound to: the exact bytes of every input, the engine, and when it ran."""
    def where(p):
        return os.path.relpath(os.path.realpath(p), os.path.realpath(root)) if root else os.path.abspath(p)
    tsha = file_sha256(args.target)
    return {"source_path": where(args.source), "target_path": where(args.target),
            "targets": [{"path": where(args.target), "sha256": tsha}],
            "source_sha256": file_sha256(args.source), "target_sha256": tsha,
            "scenarios_sha256": file_sha256(args.scenarios), "mapping_sha256": file_sha256(args.mapping),
            "engine": ENGINE, "engine_version": ENGINE_VERSION,
            "run_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds")}


def cmd_compare(args):
    d = None
    if args.state_dir:
        from _shared import state
        d = state.find_dir(args.state_dir, create=True)
    root = os.path.dirname(d) if d else None
    head = run_set_header(args, root)  # hashed from the raw bytes before anything is parsed
    src = Program(args.source, args.source_entry)
    tgt = Program(args.target, args.target_entry)
    mapping = load_mapping(args.mapping)
    res = {"tool": "rungstone/simulate", "schema": "rungstone/verify_results@2", "label": LABEL,
           "source": os.path.basename(args.source), "target": os.path.basename(args.target),
           "mapping": os.path.basename(args.mapping), "tolerance": args.tolerance}
    res.update(head)
    res.update(approximations=APPROXIMATIONS, runs=[],
               coverage=pp.merge_coverage(pp.coverage([src.pr]), pp.coverage([tgt.pr])),
               not_read=pp.not_read_items([src.pr, tgt.pr]))
    for sc in load_scenarios(args.scenarios):
        r = {"id": sc.get("id"), "name": sc.get("name"), "category": sc.get("category"), "label": LABEL}
        names = set(sc.get("observe", [])).union(sc.get("initial", {})).union(
            n for e in sc.get("events", []) for n in (e.get("set") or {}))
        rename = {}
        unmapped = []
        for n in sorted(names):
            m = map_name(n, mapping)
            if m is None:
                unmapped.append(n)
            else:
                rename[n] = m
        if unmapped:
            r.update(verdict="not run", reason="no mapping for: %s" % ", ".join(unmapped))
            res["runs"].append(r)
            continue
        ts, es = run_scenario(src, sc)
        tt, et = run_scenario(tgt, sc, rename)
        if es or et:
            reasons = []
            if es:
                reasons.append("source: %s%s" % (es.reason, " at %s" % es.where if es.where else ""))
            if et:
                reasons.append("target: %s%s" % (et.reason, " at %s" % et.where if et.where else ""))
            r.update(verdict="not run", reason="; ".join(reasons))
        elif not ts or not tt or any(not trace.get(name) or
                                     len(trace[name]) != scan_count(sc)
                                     for trace in (ts, tt) for name in sc["observe"]):
            r.update(verdict="not run", reason="missing or unequal traces")
        else:
            first, diffs = compare_traces(sc, ts, tt, args.tolerance)
            r["scans"] = len(next(iter(ts.values()))) if ts else 0
            if first is None:
                r["verdict"] = "match"
            else:
                r.update(verdict="differs", first_divergence=first, differing_scans=diffs)
            r["final"] = dict((n, {"source": ts[n][-1], "target": tt[n][-1]}) for n in sc.get("observe", []))
        res["runs"].append(r)
    res["summary"] = dict((v, sum(1 for r in res["runs"] if r["verdict"] == v)) for v in ("match", "differs", "not run"))
    after = run_set_header(args, root)
    changed = [k for k in RUN_INPUTS if after[k] != head[k]]
    if changed:
        raise SystemExit("simulate.py: %s changed while the run was in progress; nothing was recorded. Run it again."
                         % ", ".join(changed))
    if d:
        if state.load(d, "project.json") is None:
            state.init(d)
        state.record_verify(d, res)
        state.log(d, "verify", "%s vs %s: %s; source sha256 %s, target sha256 %s" % (
            res["source"], res["target"], json.dumps(res["summary"]), res["source_sha256"], res["target_sha256"]))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="Rungstone scan-cycle simulator (results are simulated, not hardware-tested)")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--program", required=True)
    r.add_argument("--entry")
    r.add_argument("--scenarios", required=True)
    r.add_argument("-o", "--output")
    c = sub.add_parser("compare")
    c.add_argument("--source", required=True)
    c.add_argument("--target", required=True)
    c.add_argument("--mapping", required=True)
    c.add_argument("--scenarios", required=True)
    c.add_argument("--tolerance", type=float, default=0)
    c.add_argument("--source-entry")
    c.add_argument("--target-entry")
    c.add_argument("--state-dir")
    c.add_argument("-o", "--output")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        res = cmd_run(args)
    elif args.cmd == "compare":
        res = cmd_compare(args)
    else:
        ap.print_help()
        return 1
    s = json.dumps(res, indent=1, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(s + "\n")
        summ = res.get("summary") or dict((v, sum(1 for x in res["scenarios"] if x["verdict"] == v)) for v in ("ran", "not run"))
        sys.stderr.write("%s: %s (%s)\n" % (args.output, json.dumps(summ), LABEL))
    else:
        sys.stdout.write(s + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
