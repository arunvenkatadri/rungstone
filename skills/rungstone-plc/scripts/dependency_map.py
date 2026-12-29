"""
dependency_map.py - cross-reference every tag/address across PLC code and
HMI/SCADA files; report readers, writers and conflicts.

PLC inputs (--plc): anything parse_project.py reads (.L5X, SimaticML .xml,
  .scl, .st, PLCopen .xml, .TcPOU/.TcGVL, ladder text, I/O-map .csv) or a JSON
  file previously written by parse_project.py.
HMI/SCADA inputs (--hmi): tag exports (.csv, e.g. FactoryTalk View, WinCC,
  Ignition CSV, AVEVA InTouch DBDump and System Platform Galaxy dump),
  display/screen/project XML, Ignition .json (tags, views),
  scripts (.vbs .vba .bas .js .py .cs .txt ...).

Conflicts reported:
  competing_writers      same tag written from more than one place in a way
                         that can fight (duplicate OTE, PLC vs HMI, same timer
                         in two instructions, multiple MOVs)
  read_never_written     read somewhere, written nowhere, and not a physical
                         input / block input -> open question for the plant
  label_mismatch         descriptions for the same tag disagree between PLC,
                         I/O map and HMI
  broken_link            HMI/SCADA references a tag the PLC does not have
  translation_break      (with --target and/or --mapping) a reference that
                         will break or change meaning after translation, e.g.
                         a Logix TIMER .ACC read by an HMI (IEC ET is a TIME
                         value with different reset semantics)
  translation_watch      same as translation_break, reported when no
                         --target is given

Usage:
  python3 dependency_map.py --plc FILE... [--hmi FILE...]
         [--target siemens-scl|iec-st|rockwell|openplc|iec61499] [--mapping map.csv]
         [-o map.json] [--md map.md]
"""

import argparse
import bisect
import csv
import io
import itertools
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import parse_project as pp  # noqa: E402
import openplc_check  # noqa: E402
from _shared import ignition, linear_re, safe_xml  # noqa: E402
from _shared import aveva, textsniff  # noqa: E402
from _shared import mdtext as mt  # noqa: E402

# --------------------------------------------------------------------------
# Instruction knowledge (Logix 5000 and SLC/PLC-5)
# --------------------------------------------------------------------------

# mnemonic -> (operand indices written, operand indices that are not tags)
WRITES = {
    "OTE": [0], "OTL": [0], "OTU": [0], "ONS": [0], "OSR": [0, 1], "OSF": [0, 1],
    "TON": [0], "TOF": [0], "RTO": [0], "TONR": [0], "TOFR": [0], "RTOR": [0],
    "CTU": [0], "CTD": [0], "CTUD": [0], "RES": [0],
    "MOV": [1], "MOVE": [1], "MVM": [2], "BTD": [2], "COP": [1], "CPS": [1], "FLL": [1], "CLR": [0],
    "CPT": [0], "ADD": [2], "SUB": [2], "MUL": [2], "DIV": [2], "MOD": [2], "DDV": [1],
    "SQR": [1], "SQRT": [1], "NEG": [1], "ABS": [1], "AND": [2], "OR": [2], "XOR": [2], "NOT": [1],
    "BAND": [2], "BOR": [2], "BXOR": [2], "BNOT": [1],
    "TOD": [1], "FRD": [1], "DEG": [1], "RAD": [1], "SIN": [1], "COS": [1], "TAN": [1], "ASN": [1],
    "ACS": [1], "ATN": [1], "LN": [1], "LOG": [1], "XPY": [2], "TRN": [1], "SWPB": [2],
    "SCP": [5], "SCL": [3], "DCD": [2], "ENC": [2],
    "GSV": [3], "MSG": [0], "PID": [0, 3],
    "BSL": [0, 1], "BSR": [0, 1], "FFL": [1, 2], "FFU": [1, 2], "LFL": [1, 2], "LFU": [1, 2],
    "SQO": [2, 3], "SQI": [3], "SQL": [0, 2], "FAL": [0, 4], "FSC": [0], "AVE": [2, 3], "SRT": [0, 2],
    "STD": [2, 3], "SIZE": [2], "CONCAT": [2], "MID": [3], "DTOS": [1], "STOD": [1], "RTOS": [1],
    "STOR": [1], "UPPER": [1], "LOWER": [1], "DELETE": [3], "INSERT": [3], "ALMD": [0], "ALMA": [0],
    "IOT": [], "IIN": [],
}
READS_ONLY = {"XIC", "XIO", "EQU", "NEQ", "GRT", "GEQ", "LES", "LEQ", "LIM", "MEQ", "CMP", "AFI", "NOP",
              "JMP", "LBL", "TND", "MCR", "RET", "SBR", "END", "UID", "UIE", "EVENT", "SSV", "IOT"}
NON_TAG_ARGS = {"JSR": "all", "JMP": [0], "LBL": [0], "GSV": [0, 1, 2], "SSV": [0, 1, 2], "SBR": [], "TND": "all"}
# SLC ASCII operand counts (RSLogix 500 export format)
SLC_ARITY = {
    "XIC": 1, "XIO": 1, "OTE": 1, "OTL": 1, "OTU": 1, "ONS": 1, "OSR": 2, "OSF": 2, "TON": 4, "TOF": 4, "RTO": 4,
    "CTU": 3, "CTD": 3, "RES": 1, "MOV": 2, "MVM": 3, "ADD": 3, "SUB": 3, "MUL": 3, "DIV": 3, "DDV": 2, "CLR": 1,
    "NEG": 2, "SQR": 2, "SCP": 6, "SCL": 4, "LIM": 3, "EQU": 2, "NEQ": 2, "GRT": 2, "GEQ": 2, "LES": 2, "LEQ": 2,
    "MEQ": 3, "AND": 3, "OR": 3, "XOR": 3, "NOT": 2, "COP": 3, "FLL": 3, "JSR": 1, "JMP": 1, "LBL": 1, "RET": 0,
    "END": 0, "TND": 0, "MCR": 0, "BSL": 4, "BSR": 4, "FFL": 5, "FFU": 5, "LFL": 5, "LFU": 5, "SQO": 6, "SQC": 6,
    "SQL": 5, "TOD": 2, "FRD": 2, "DCD": 2, "ENC": 2, "PID": 3, "IIM": 3, "IOM": 3, "SBR": 0, "TOT": 0,
}
SLC_STRUCT = {"SOR", "EOR", "BST", "NXB", "BND"}
MOTION_PREFIX = re.compile(r"^M(SO|SF|AJ|AM|AS|AH|AFR|CD|RP|AG|CLM|CCM|CCD|CS|CT|DO|DF|DS|GS|AW|RAT|AHD|SR|CSR)$")
CPT_FUNCS = {"ABS", "SQR", "SQRT", "SIN", "COS", "TAN", "ASN", "ACS", "ATN", "LN", "LOG", "DEG", "RAD", "FRD", "TOD",
             "TRN", "NOT", "AND", "OR", "XOR", "MOD"}

SLC_RE = re.compile(r"#?(?:[IOSBTCRNFLAD]|ST|MG|PD)\d{0,3}:\d+(?:\.\d+)?(?:/\d+)?(?:[./](?:ACC|PRE|DN|EN|TT|CU|CD|OV|UN|UA|LEN|POS|ER|EU|EM|FD|IN|UL|RN|FN|SP|PV|CV))?|B\d+/\d+", re.I)
LOGIX_TOKEN_RE = re.compile(r"\\?[A-Za-z_]\w*(?::\d+)?(?::[IOCS])?(?:\[[^\]]*\])?(?:\.\w+(?:\[[^\]]*\])?)*")

# --------------------------------------------------------------------------
# Member semantics that change across platforms
# --------------------------------------------------------------------------

STRUCT_KIND = {"TIMER": "timer", "FBD_TIMER": "timer", "COUNTER": "counter", "FBD_COUNTER": "counter",
               "CONTROL": "control", "PID": "pid", "PIDE_AUTOTUNE": "pid", "MESSAGE": "message",
               "TON": "iec_timer", "TOF": "iec_timer", "TP": "iec_timer", "TONR": "iec_timer",
               "IEC_TIMER": "iec_timer", "TON_TIME": "iec_timer", "CTU": "iec_counter", "CTD": "iec_counter",
               "CTUD": "iec_counter", "IEC_COUNTER": "iec_counter"}
SLC_FILE_KIND = {"T": "timer", "C": "counter", "R": "control", "PD": "pid", "MG": "message"}

MEMBER_RULES = {
    "timer": {
        "acc": ("high", "Logix/SLC .ACC is a DINT/INT count of milliseconds (or time-base ticks) that the HMI reads as a number. "
                        "An IEC/S7 timer exposes ET as a TIME value; it is not the same type and resets differently "
                        "(TON ET resets when IN goes false; RTO-style retention has no IEC TON equivalent). No direct equivalent: "
                        "add an explicit DINT tag (e.g. TIME_TO_DINT(ET)) for the HMI or re-point and rescale the HMI object."),
        "pre": ("medium", ".PRE is a DINT ms (or ticks) preset; IEC PT is TIME. An HMI numeric entry writing .PRE needs a new "
                          "DINT setpoint tag converted to TIME in logic, and SLC time-base scaling must be applied."),
        "dn": ("medium", ".DN maps to Q (TON/TOF); re-point the HMI reference."),
        "en": ("medium", ".EN maps to the IN input; it is not exposed as a status bit in S7 IEC_TIMER, so expose it explicitly."),
        "tt": ("high", ".TT (timing) has no IEC equivalent; compute IN AND NOT Q into a new BOOL for the HMI."),
    },
    "counter": {
        "acc": ("medium", ".ACC maps to CV (INT/DINT). Check width: S7 CTU CV is INT unless CTU_DINT is used."),
        "pre": ("medium", ".PRE maps to PV."),
        "dn": ("medium", ".DN maps to Q / QU."),
        "cu": ("high", ".CU (rung-condition memory) has no IEC equivalent; edge memory is internal to CTU."),
        "cd": ("high", ".CD has no IEC equivalent."),
        "ov": ("high", ".OV overflow bit has no IEC equivalent; IEC counters stop at PVmax / type limit instead of wrapping."),
        "un": ("high", ".UN underflow bit has no IEC equivalent."),
    },
    "control": {m: ("high", "CONTROL .%s (file/FIFO/sequencer instruction state) has no IEC equivalent; the instruction must be re-implemented." % m.upper())
                for m in ("pos", "len", "dn", "en", "er", "ul", "em", "eu", "in", "fd", "ip", "um")},
    "pid": {m: ("high", "PID .%s: loop structure, gain form (dependent/independent) and units differ between Logix PID/PIDE, "
                        "Siemens PID_Compact and IEC libraries; the HMI faceplate must be re-mapped and re-tuned." % m.upper())
            for m in ("sp", "pv", "cv", "kp", "ki", "kd", "so", "mo", "sws", "cvh", "cvl", "mode")},
    "message": {m: ("high", "MSG .%s: messaging is protocol-specific (DH+/CIP/EtherNet/IP); the target communication block "
                            "has different status members." % m.upper()) for m in ("dn", "er", "en", "st", "err", "exerr", "tmo")},
    "iec_timer": {
        "et": ("high", "IEC ET (TIME) -> Logix .ACC (DINT ms): type changes and an RTO/TON reset difference applies; the HMI must be re-pointed and re-scaled."),
        "pt": ("medium", "IEC PT (TIME) -> Logix .PRE (DINT ms)."),
        "q": ("medium", "Q -> .DN."),
        "in": ("medium", "IN -> rung condition / .EN."),
    },
    "iec_counter": {"cv": ("medium", "CV -> .ACC"), "pv": ("medium", "PV -> .PRE"), "q": ("medium", "Q -> .DN"),
                    "qu": ("medium", "QU -> .DN"), "qd": ("high", "QD has no single Logix equivalent (use ACC <= 0)")},
}

STOPWORDS = {"the", "a", "an", "of", "to", "for", "and", "or", "in", "on", "at", "is", "pb", "no", "normally", "closed", "open", "-", "1", "2"}

ST_KEYWORDS = set("""IF THEN ELSE ELSIF END_IF CASE OF END_CASE FOR TO BY DO END_FOR WHILE END_WHILE REPEAT UNTIL
END_REPEAT AND OR XOR NOT MOD DIV TRUE FALSE RETURN EXIT CONTINUE REGION END_REGION GOTO JMP BEGIN VAR END_VAR
AND_THEN OR_ELSE THIS SUPER NULL""".split())
ST_FUNCS = set("""ABS SQRT SQR LN LOG EXP SIN COS TAN ASIN ACOS ATAN EXPT MIN MAX LIMIT SEL MUX MOVE SHL SHR ROL ROR
LEN LEFT RIGHT MID CONCAT INSERT DELETE REPLACE FIND TRUNC ROUND CEIL FLOOR NORM_X SCALE_X SIZEOF ADR REF
TIME_TO_DINT DINT_TO_TIME TIME_TO_REAL REAL_TO_TIME TO_INT TO_DINT TO_REAL TO_BOOL TO_TIME
SCALE UNSCALE PEEK POKE SWAP UPPER_BOUND LOWER_BOUND T_ADD T_SUB T_DIFF WR_SYS_T RD_SYS_T RD_LOC_T""".split())
CONV_RE = re.compile(r"^[A-Z]+_TO_[A-Z]+$", re.I)


# --------------------------------------------------------------------------
# Normalisation and symbol index
# --------------------------------------------------------------------------

def norm_slc(addr):
    a = addr.upper().lstrip("#")
    m = re.match(r"^B(\d+)/(\d+)$", a)
    if m:
        bit = int(m.group(2))
        return "B%s:%d/%d" % (m.group(1), bit // 16, bit % 16)
    m = re.match(r"^([IO]):(\d+)\.0/(\d+)$", a)
    if m:
        a = "%s:%s/%s" % m.groups()
    a = re.sub(r"/(ACC|PRE|DN|EN|TT|CU|CD|OV|UN|UA|LEN|POS|ER|EU|EM|FD|IN|UL|RN|FN|SP|PV|CV)$", r".\1", a)
    return a


# Siemens absolute addresses (as the SimaticML and STL readers write them): %I0.1, %QW64, %MD10, %T2, %DB1.DBX0.0
SIEMENS_ABS_RE = re.compile(r"%(?:p?[iqeam]|m|l)[xbwd]?\d+(?:\.\d+)?|%[tcz]\d+|%d[bi]\d*\.d[bi][xbwd]\d+(?:\.\d+)?",
                            re.I)


def norm_path(s):
    s = s.strip().strip("{}").strip()
    if SLC_RE.fullmatch(s):
        return norm_slc(s)
    s = s.replace('"', "")
    s = re.sub(r"\s*\[\s*", "[", s)
    s = re.sub(r"\s*\]\s*", "]", s)
    return s.lower()


def strip_index(p):
    return re.sub(r"\[[^\]]*\]", "[]", p)


def unindexed(p):
    """a[i + 1].b[j] -> a.b: an array element resolves to its array tag."""
    return re.sub(r"\[[^\]]*\]", "", p)


class Index(object):
    """Declared symbols (lowercase key -> info)."""

    def __init__(self):
        self.sym = {}
        self.gvls = set()     # global variable list names: GVL_IO.bStart is the global bStart
        self.enums = set()    # enumeration type names and their values: constants, never tags
        self.enum_keys = set()   # the values of a withheld enumeration, as keys (parse_project.member_key)

    def add(self, key, **info):
        key = key.lower()
        cur = self.sym.setdefault(key, {"labels": []})
        for k, v in info.items():
            if k == "label":
                if v and v not in [l["text"] for l in cur["labels"]]:
                    cur["labels"].append({"source": info.get("label_source", "plc"), "text": v})
            elif v is not None and k != "label_source":
                cur.setdefault(k, v)
        return cur

    def resolve(self, path, prefixes):
        """Return (base_key, member) for a normalised path, trying scope prefixes."""
        if SIEMENS_ABS_RE.fullmatch(path):
            return path, ""   # %I0.1 is input bit 1 of byte 0, not member "1" of a tag %I0
        if SLC_RE.fullmatch(path.upper()) or path.upper().startswith(("I:", "O:", "S:")):
            base = re.split(r"[./]", path, 1)[0] if re.match(r"^[TCR]\d*:\d+[./]", path.upper()) else path
            if re.match(r"^(N|F|L|B|ST|A|D)\d*:\d+/\d+$", path.upper()):
                return path.upper(), ""
            member = path[len(base) + 1:] if len(path) > len(base) else ""
            return base.upper(), member.lower()
        parts = re.split(r"(?<=[^\\])\.", unindexed(path))
        if len(parts) > 1 and parts[0] in self.gvls and parts[1] in self.sym:
            return parts[1], ".".join(parts[2:])   # a qualified global: GVL name, then the variable
        for pre in prefixes:
            for n in range(len(parts), 0, -1):
                cand = pre + ".".join(parts[:n])
                if cand in self.sym:
                    return cand, ".".join(parts[n:])
        return prefixes[-1] + parts[0] if prefixes else parts[0], ".".join(parts[1:])


def build_index(projects):
    idx = Index()
    for pr in projects:
        fmt = pr["format"]
        io_labels = {}
        for m in pr.get("io_modules", []):
            if m.get("parent") == "Local" and m.get("address") and m.get("name") != "Local":
                prefix = "local:%s" % m["address"]
            else:
                prefix = m.get("name", "").lower()
            for c in m.get("io_comments", []):
                key = "%s:%s%s" % (prefix, "i" if c["direction"] == "input" else "o", (c.get("operand") or "").lower())
                io_labels[key] = c.get("comment")
                idx.add(key, label=c.get("comment"), label_source="io module comment", physical_input=c["direction"] == "input",
                        safety=m.get("safety"))
        for e in pr.get("excluded_safety") or []:
            if e.get("value_keys") and e.get("run") == pp.RUN_ID:
                idx.enums.add((e.get("name") or "").lower())
                idx.enum_keys.update(e["value_keys"])
        for dt in pr.get("data_types", []):
            if dt.get("kind") == "enum":
                idx.enums.add(dt["name"].lower())
                idx.enums.update((v[0] if isinstance(v, list) else v).lower() for v in dt.get("values") or [])   # [name, value] pairs
        for t in pr.get("tags", []):
            name = t.get("name") or ""
            scope = t.get("scope", "")
            if scope.startswith("global:") and scope != "global:":
                # a list named with its place (Plant/CPU1/GVL_Cell) is still GVL_Cell in code (GVL_Cell.x)
                idx.gvls.add(scope.split(":", 1)[1].lower())
                idx.gvls.add(scope.rsplit("/", 1)[-1].split(":", 1)[-1].lower())
            if scope.startswith("program:"):
                key = "program:%s.%s" % (scope.split(":", 1)[1], name)
            else:
                key = name
            key = norm_path(key) if not SLC_RE.fullmatch(name) else norm_slc(name)
            alias = t.get("alias_for")
            addr = t.get("address")
            phys_in = bool(
                (alias and re.search(r":I(\.|$)", alias, re.I)) or (addr and re.match(r"^%?I[XBWD]?(\d|\*)", addr, re.I)) or
                (addr and re.match(r"^I:", addr, re.I)) or re.match(r"^I:", name, re.I) or t.get("usage") == "Input")
            info = idx.add(key, display=name if not scope.startswith("program:") else "Program:%s.%s" % (scope.split(":", 1)[1], name),
                           data_type=t.get("data_type"), alias_for=alias, address=addr, physical_input=phys_in or None,
                           constant=t.get("constant"), safety=t.get("safety"), scope=scope,
                           label=t.get("description"), label_source="io map" if scope == "io map" else "plc tag description")
            if alias:
                al = io_labels.get(norm_path(alias))
                if al:
                    idx.add(key, label=al, label_source="io module comment")
            if addr and scope == "io map":
                a = norm_slc(addr) if SLC_RE.fullmatch(addr) else norm_path(addr)
                idx.add(a, display=addr, label=t.get("description"), label_source="io map")
        for r in pr.get("routines", []):
            owner = r["id"].lower()
            if r.get("kind") in ("method", "property", "function"):
                # a method, property or function assigns its own name to return a value
                ret = r["id"].rsplit(".", 1)[0] if r.get("kind") == "property" else r["id"]
                rkey = ret.lower() if r.get("kind") != "function" else "%s.%s" % (owner, owner)
                idx.add(rkey, display="%s (%s value)" % (ret, "property" if r.get("kind") == "property" else "return"),
                        scope="local:" + ret)
            for sec in r.get("interface", []):
                s = sec["section"].lower()
                for m in sec["members"]:
                    idx.add("%s.%s" % (owner, m["name"].lower()), display="%s.%s" % (r["id"], m["name"]),
                            data_type=m.get("data_type"), physical_input=("input" in s or "inout" in s or "in_out" in s or
                                                                          bool(m.get("address") and m["address"].upper().startswith("%I"))) or None,
                            constant=m.get("constant"), address=m.get("address"), scope="local:" + r["id"],
                            label=m.get("description"), label_source="plc declaration comment")
        for a in pr.get("aois", []):
            owner = "aoi:%s" % a["name"].lower()
            for p in a.get("parameters", []) + a.get("local_tags", []):
                idx.add("%s.%s" % (owner, p["name"].lower()), display="%s.%s" % (a["name"], p["name"]),
                        data_type=p.get("data_type"), physical_input=p.get("usage") in ("Input", "InOut") or None,
                        scope="aoi:" + a["name"], label=p.get("description"), label_source="aoi parameter")
    join_io_map(projects, idx)
    return idx


def join_io_map(projects, idx):
    """Give an I/O-list row's label and address to the IEC POU input/output with the same name.

    An I/O list names the signal (PE_Pick); in IEC ST it is a member of the POU interface (CellControl.PE_Pick).
    Joined only when exactly one POU input/output has that name; otherwise the row can't say which one it is."""
    members = {}
    for pr in projects:
        for r in pr.get("routines", []):
            for sec in r.get("interface", []):
                s = sec["section"].lower()
                if not ("input" in s or "output" in s or "inout" in s or "in_out" in s):
                    continue
                for m in sec["members"]:
                    members.setdefault(m["name"].lower(), []).append("%s.%s" % (r["id"].lower(), m["name"].lower()))
    for pr in projects:
        for t in pr.get("tags", []):
            name = t.get("name") or ""
            if t.get("scope") != "io map" or "." in name or SLC_RE.fullmatch(name):
                continue
            keys = members.get(name.lower(), [])
            if len(keys) == 1:
                idx.add(keys[0], address=t.get("address"), label=t.get("description"), label_source="io map")


# --------------------------------------------------------------------------
# Reference extraction from code
# --------------------------------------------------------------------------

def split_args(s):
    args, depth, cur = [], 0, []
    for ch in s:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur or args:
        args.append("".join(cur).strip())
    return args


def operand_tokens(op):
    """Tag tokens inside an operand or expression (literals and functions removed)."""
    out = []
    op = re.sub(r"'[^']*'", " ", op)
    taken = []
    for m in SLC_RE.finditer(op):
        out.append(m.group(0))
        taken.append((m.start(), m.end()))
    for m in LOGIX_TOKEN_RE.finditer(op):
        if any(a <= m.start() < b for a, b in taken):
            continue
        tok = m.group(0)
        tail = op[m.end():].lstrip()
        if tok.upper() in CPT_FUNCS and tail.startswith("("):
            continue
        if tok.upper() in ("AND", "OR", "XOR", "NOT", "MOD"):
            continue
        if re.match(r"^\d", tok):
            continue
        out.append(tok)
        inner = re.findall(r"\[([^\]]*)\]", tok)
        for i in inner:
            out.extend(t for t in operand_tokens(i))
    return out


def ladder_instructions(text):
    """Yield (mnemonic, [operands]) from Logix neutral text or SLC ASCII."""
    if re.search(r"[A-Za-z_]\w*\(", text):
        i = 0
        for m in re.finditer(r"([A-Za-z_]\w*)\(", text):
            if m.start() < i:
                continue
            depth, j = 1, m.end()
            while j < len(text) and depth:
                if text[j] == "(":
                    depth += 1
                elif text[j] == ")":
                    depth -= 1
                j += 1
            i = j
            yield m.group(1).upper(), split_args(text[m.end():j - 1])
        return
    toks = text.split()
    k = 0
    while k < len(toks):
        mn = toks[k].upper()
        k += 1
        if mn in SLC_STRUCT:
            continue
        n = SLC_ARITY.get(mn)
        if n is None:
            ops = []
            while k < len(toks) and not (re.match(r"^[A-Z]{2,5}$", toks[k]) and toks[k] not in ("ACC", "PRE")):
                ops.append(toks[k])
                k += 1
            yield mn, ops
        else:
            yield mn, toks[k:k + n]
            k += n


def refs_from_ladder(text, aoi_params):
    out = []
    for mn, ops in ladder_instructions(text):
        if mn == "JSR":
            continue
        skip = NON_TAG_ARGS.get(mn, [])
        if skip == "all":
            continue
        if mn in aoi_params:
            params = aoi_params[mn]
            for i, op in enumerate(ops):
                if i == 0:
                    acc = "write"
                elif i - 1 < len(params):
                    u = params[i - 1].get("usage")
                    acc = "read" if u == "Input" else "write" if u == "Output" else "unknown"
                else:
                    acc = "unknown"
                for t in operand_tokens(op):
                    out.append((t, acc if t == op.strip() else "read", mn))
            continue
        if mn == "PID" and len(ops) == 3:
            writes = [0, 2]
        elif MOTION_PREFIX.match(mn):
            writes = [1]
        elif mn in WRITES:
            writes = WRITES[mn]
        elif mn in READS_ONLY:
            writes = []
        else:
            writes = None
        for i, op in enumerate(ops):
            if i in skip:
                continue
            toks = operand_tokens(op)
            for t in toks:
                if writes is None:
                    acc = "unknown"
                elif i in writes and t == op.strip().lstrip("#"):
                    acc = "write"
                elif i in writes and t == op.strip():
                    acc = "write"
                else:
                    acc = "read"
                out.append((t.lstrip("#"), acc, mn))
    return out


def _blank(m):
    return re.sub(r"[^\n]", " ", m.group(0))


def _zero(m):
    return (" 0" + " " * len(m.group(0)))[:len(m.group(0))]


def _empty_str(m):
    q = m.group(0)[0]
    return (q * 2 + " " * len(m.group(0)))[:len(m.group(0))]


PAREN_COMMENT_RE = linear_re.SpanRegex("<<paren>>", paren=linear_re.PAREN_COMMENT)
SLASH_COMMENT_RE = linear_re.SpanRegex("<<slash>>", slash=linear_re.SLASH_COMMENT)
# strings: a $ before a line break is not an escape here
SINGLE_QUOTED_RE = linear_re.SpanRegex("<<q>>", q=linear_re.Span("'", r"(?:[^'$]|\$.)*'", body=r"(?:[^'$]|\$.)*"))
DOUBLE_QUOTED_RE = linear_re.SpanRegex("<<q>>", q=linear_re.Span('"', r'(?:[^"$]|\$.)*"', body=r'(?:[^"$]|\$.)*'))


def strip_st(text, siemens):
    """Blank out comments, strings and typed literals. Keeps every character position (and line break)."""
    text = PAREN_COMMENT_RE.sub(_blank, textsniff.settle_comments(text))
    text = SLASH_COMMENT_RE.sub(_blank, text)
    text = re.sub(r"//[^\n]*", _blank, text)
    text = SINGLE_QUOTED_RE.sub(_empty_str, text)
    if not siemens:
        text = DOUBLE_QUOTED_RE.sub(_empty_str, text)
    text = re.sub(r"\b(T|TIME|LT|LTIME|TOD|D|DT|DATE|TIME_OF_DAY|DATE_AND_TIME)#[\w.:-]+", _zero, text, flags=re.I)
    text = re.sub(r"\b\w+#[\w.]+", _zero, text)  # typed literals 16#FF, INT#5
    return REGION_TITLE_RE.sub(lambda m: m.group(1) + " " * len(m.group(2)), text)


# SCL REGION / END_REGION: the rest of the line is a title in free text (REGION Alarming), not code. A variable
# called region (region := 1, region.x) is left alone.
REGION_TITLE_RE = re.compile(r"(?im)^([ \t]*(?:END_)?REGION\b)(?!\s*(?::=|[:.(,;])|\[)([^\n]*)")


# A member may be a bit number (wStatus.3 := TRUE writes bit 3 of wStatus, IEC 61131-3 bit access): without
# it the write was read as wStatus written by nothing, then ".3" dropped, and a false read_never_written followed.
ST_OPERAND_RE = re.compile(
    r'(?:"[^"]+"|#?[A-Za-z_]\w*|%[IQMiqm][XBWDLxbwdl]?\d+(?:\.\d+)?)(?:\s*\[[^\]]*\])?(?:\.(?:"[^"]+"|[A-Za-z_%]\w*|\d+\b)(?:\s*\[[^\]]*\])?)*')


SPACE_RE = re.compile(r"\s*")


def refs_from_st(text, siemens, known_types, positions=False):
    """Return (token, access, kind) for an ST/SCL body; with positions, (token, access, kind, offset in text).

    Variables inside an array subscript are reads of their own (kind "index")."""
    s = strip_st(text, siemens)
    found = []
    depth_at = []
    d = 0
    for ch in s:
        depth_at.append(d)
        if ch == "(":
            d += 1
        elif ch == ")":
            d -= 1
    for m in ST_OPERAND_RE.finditer(s):
        tok = m.group(0)
        head = re.split(r"[.\[]", tok.lstrip("#"), 1)[0].strip('"')
        if head.upper() in ST_KEYWORDS:
            continue
        for b in re.finditer(r"\[([^\]]*)\]", tok):
            for im in ST_OPERAND_RE.finditer(b.group(1)):
                ih = re.split(r"[.\[]", im.group(0).lstrip("#"), 1)[0].strip('"')
                after_i = b.group(1)[im.end():].lstrip()
                if ih.upper() in ST_KEYWORDS or ih.upper() in ST_FUNCS or CONV_RE.match(ih.upper()) or after_i.startswith("("):
                    continue
                found.append((im.group(0), "read", "index", m.start() + b.start(1) + im.start()))
        # what is next to the operand: s up to left, and from right on
        left, right = m.start(), SPACE_RE.match(s, m.end()).end()
        while left and s[left - 1].isspace():
            left -= 1
        if s.endswith("=>", 0, left):
            found.append((tok, "write", "output-param", m.start()))
            continue
        if s.startswith((":=", "S=", "R="), right):
            dep = depth_at[m.start()] if m.start() < len(depth_at) else 0
            if dep == 0:
                found.append((tok, "write", "assign", m.start()))
            # inside a call: formal parameter name, not a tag
            continue
        if s.startswith("=>", right):
            continue  # formal output parameter name
        if s.startswith("(", right):
            up = head.upper()
            if up in ST_FUNCS or CONV_RE.match(up) or up in known_types or s.endswith(":", 0, left):
                continue
            found.append((tok, "write", "call", m.start()))  # FB instance call updates the instance
            continue
        if s.endswith(":", 0, left):
            continue  # declaration / case label / type
        found.append((tok, "read", "expr", m.start()))
    found.sort(key=lambda x: x[3])
    return found if positions else [x[:3] for x in found]


def scope_prefixes(fmt, r):
    """The key prefixes a name used in routine r is looked up with, innermost scope first (Index.resolve)."""
    if fmt in pp.LOGIX_FORMATS:
        prog = r.get("program") or ""
        return (["aoi:%s." % prog[4:].lower()] if prog.startswith("AOI:") else []) + ["program:%s." % prog.lower(), ""]
    if fmt.startswith("siemens"):
        return [r["id"].lower() + ".", ""]
    return [r["id"].lower() + "."] + ([r["program"].lower() + "."] if r.get("program") else []) + [""]


def code_refs(projects):
    """Yield dicts describing every reference in PLC code."""
    aoi_params = {}
    known_types = set()
    for pr in projects:
        for a in pr.get("aois", []):
            aoi_params[a["name"].upper()] = [p for p in a.get("parameters", [])
                                             if p.get("required") and p["name"] not in ("EnableIn", "EnableOut")]
        for r in pr.get("routines", []):
            known_types.add(r["name"].upper())
        for dt in pr.get("data_types", []):
            known_types.add(dt["name"].upper())
    for pr in projects:
        fmt = pr["format"]
        siemens = fmt.startswith("siemens")
        for r in pr.get("routines", []):
            rid = r["id"]
            prefixes = scope_prefixes(fmt, r)
            items = [("rung", x) for x in r.get("rungs", [])] + [("line", x) for x in r.get("lines", [])] + \
                    [("network", x) for x in r.get("networks", [])]
            st_lines = [x for kind, x in items if kind == "line"]
            if st_lines:
                # analyse statements across line breaks, then attribute to the line of the token
                body = "\n".join(x["text"] for x in st_lines)
                offsets = []
                pos = 0
                for x in st_lines:
                    offsets.append((pos, x["number"]))
                    pos += len(x["text"]) + 1
                lang_siemens = siemens or r.get("language") == "SCL"
                for tok, acc, kind, pos in refs_from_st(body, lang_siemens, known_types, positions=True):
                    yield {"routine": rid, "where": "%s line %s" % (rid, line_at(pos, offsets)), "token": tok,
                           "access": acc, "instr": kind, "prefixes": prefixes, "siemens": lang_siemens,
                           "system": "plc", "file": pr["file"]}
            for kind, x in items:
                if kind == "line":
                    continue
                where = "%s %s %s" % (rid, kind, x.get("number"))
                if x.get("withheld"):
                    continue
                if x.get("refs"):
                    for ref in x["refs"]:
                        yield {"routine": rid, "where": where, "token": ref["tag"], "access": ref["access"],
                               "instr": ref.get("instr"), "prefixes": prefixes, "siemens": siemens, "system": "plc",
                               "file": pr["file"]}
                    continue
                if kind == "network" and x.get("language") == "STL" and pr.get("format") == "siemens-simaticml":
                    continue  # SimaticML STL: the parser gives refs per instruction; none means no operands
                txt = x.get("text") or ""
                if kind == "network" and (r.get("language") in ("SCL", "STL") or x.get("language") in ("SCL", "STL")):
                    found = refs_from_st(txt, True, known_types)
                else:
                    found = refs_from_ladder(txt, aoi_params)
                for tok, acc, instr in found:
                    yield {"routine": rid, "where": where, "token": tok, "access": acc, "instr": instr,
                           "prefixes": prefixes, "siemens": siemens, "system": "plc", "file": pr["file"]}


def line_at(pos, offsets):
    """Source line number of a character offset in a body joined from (offset, line number) pieces, in order."""
    if not offsets:
        return 0
    return offsets[max(0, bisect.bisect_left(offsets, (pos + 1,)) - 1)][1]


def code_token_path(tok, siemens, prefixes):
    t = tok.strip()
    if SLC_RE.fullmatch(t):
        return norm_slc(t), [""]
    if siemens and t.startswith("#"):
        return norm_path(t[1:]), prefixes[:1]
    if siemens and t.startswith('"'):
        return norm_path(t), [""]
    if t.startswith("\\") and any(p.startswith("program:") for p in prefixes):
        return "program:" + norm_path(t[1:]), [""]   # Logix \Program.Parameter: a tag of that program
    return norm_path(t.lstrip("\\")), prefixes


class Readers(object):
    """Who reads a tag that changed logic writes. A write and a read meet when they name the same declared tag
    (scopes resolved as in the dependency map, aliases and tags with an address followed to what they stand for) and
    the same member, or one names the whole of what the other names a part of. A block's own variable (an AOI
    parameter, a function block's output) also meets the reads of that member of its instances, and the reverse; and
    what a block writes to its output or in-out goes on to the variable its calls bind there. An array is followed as
    a whole: a reader of an element that is not known to be the written one is listed and says so."""

    def __init__(self, projects, old_projects=()):
        self.idx = build_index(projects)
        self.old = build_index(old_projects) if old_projects else self.idx
        self.types, self.instance_dbs, self.extends = {}, {}, {}
        inouts = set()   # "block.variable" for each in-out: what is bound to it is written by the block
        for pr in projects:
            for d in pr.get("data_types", []) or []:
                self.add_type(d.get("name"), d.get("members"))
            for a in pr.get("aois", []) or []:
                self.add_type(a.get("name"), (a.get("parameters") or []) + (a.get("local_tags") or []))
                inouts.update("%s.%s" % (a["name"], p["name"]) for p in a.get("parameters") or []
                              if p.get("usage") == "InOut")
            for r in pr.get("routines", []) or []:
                if r.get("interface"):
                    self.add_type(r.get("id"), [m for sec in r["interface"] for m in sec.get("members") or []])
                    inouts.update("%s.%s" % (r["id"], m["name"]) for sec in r["interface"]
                                  if re.match(r"(?i)(var_)?in_?out\b", sec["section"]) for m in sec.get("members") or [])
                if r.get("extends"):
                    self.extends[r["id"].lower()] = [x.lower() for x in r["extends"]]
                if r.get("instance_of"):
                    self.instance_dbs[r["name"].lower()] = r["instance_of"].strip('"').lower()
            for name, fb in (pr.get("instance_dbs") or {}).items():
                self.instance_dbs[name.lower()] = fb.lower()
        inouts = set(x.lower() for x in inouts)
        # base -> [(member, indexes, ref)], and block name -> [the same] for reads through an instance and inside it
        self.by_base, self.through, self.inside = {}, {}, {}
        self.bound = {}   # "block.variable" -> [(token, siemens, prefixes, where)]: the variables calls bind to it
        for c in itertools.chain(code_refs(projects), call_operands(projects)):
            if c["access"] not in ("read", "unknown", "bind"):
                continue
            base, member = self.resolve(c["token"], c["siemens"], c["prefixes"])
            at = self.indexes(c["token"], c["siemens"], c["prefixes"], member)
            real, rest, real_at = self.real(base, member, at)
            owners = self.owners(base, member, at)
            owners += [x for x in self.owners(real, rest, real_at) if x[:2] not in [y[:2] for y in owners]]
            own = self.own(base, member, at)
            if c.get("operand"):
                for name in set("%s.%s" % x[:2] for x in owners + ([own] if own else [])):
                    if c["access"] == "read" or name in inouts:
                        self.bound.setdefault(name, []).append((c["operand"], c["siemens"], c["prefixes"], c["where"]))
            if c["access"] == "bind":
                continue
            ref = dict(c, base=base, member=member)
            self.by_base.setdefault(real, []).append((rest, real_at, ref))
            for owner, rest, owner_at in owners:
                self.through.setdefault(owner, []).append((rest, owner_at, ref))
            if own:
                self.inside.setdefault(own[0], []).append(own[1:] + (ref,))

    def add_type(self, name, members):
        if name:
            self.types.setdefault(name.strip('"').lower(), {}).update(
                (m["name"].lower(), self.type_name(m.get("data_type"))) for m in members or [] if m.get("name"))

    @staticmethod
    def type_name(text):
        """The type a declaration names: X for "X", X[10] and ARRAY [0..9] OF X."""
        t = re.sub(r"(?is)^\s*array\b.*\bof\b", "", text or "")
        return re.sub(r"[\[(].*$", "", t).strip().strip('"').lower()

    def resolve(self, token, siemens, prefixes):
        path, prefixes = code_token_path(token, siemens, prefixes)
        if ADDRESS_BIT_RE.match(path):
            return one_address(path), ""
        head = path.split(".", 2)
        if len(head) > 1 and self.instance_dbs.get(head[1]) == head[0]:
            path = path[len(head[0]) + 1:]   # FB_Mixer.DB_Mixer1: the classic call names the block, then its data
        base, member = self.idx.resolve(path, prefixes)
        if base not in self.idx.sym and self.extends:
            # not declared where it is used: a variable the block inherits (EXTENDS)
            for block in [b for p in prefixes if p for b in self.lineage(p[:-1])[1:]]:
                was, rest = self.idx.resolve(path, [block + "."])
                if was in self.idx.sym:
                    return was, rest.lower()
        return base, member.lower()

    def lineage(self, block):
        """The block and every block it extends, nearest first."""
        out = [block]
        for b in out:
            out += [x for x in self.extends.get(b, ()) if x not in out]
        return out

    @staticmethod
    def indexes(token, siemens, prefixes, member):
        """{0: an index of the tag itself, 1: of the first step of member, ...} as written, for a[2].b[i]."""
        if "[" not in token:
            return {}
        segs = re.split(r"\.(?![^\[\]]*\])", code_token_path(token, siemens, prefixes)[0])
        first = len(segs) - 1 - len(steps(member))
        return dict((n - first, ",".join("".join(x.split()) for x in re.findall(r"\[([^\]]*)\]", seg)))
                    for n, seg in enumerate(segs) if "[" in seg and n >= first)

    def real(self, base, member, at=()):
        """(base, member, indexes) with aliases, and addresses a tag is declared at, followed to the end."""
        at = dict(at)
        for _ in range(8):
            info = self.idx.sym.get(base) or {}
            target = info.get("alias_for") or info.get("address")
            if not target or "*" in target:   # %Q*: placed by the build, no address to compare
                break
            scope = info.get("scope") or ""
            path = norm_path(target)
            scopes = ([scope.lower() + "."] if scope.startswith("program:") else []) + [""]
            to, rest = self.idx.resolve(path, scopes)
            if to == base:
                break
            down, was = len(steps(rest)), at
            at = self.indexes(target, False, scopes, rest)
            for n, i in was.items():
                at[n + down] = "%s,%s" % (at[n + down], i) if n + down in at else i
            base, member = to, ".".join(x for x in (rest.lower(), member) if x)
        return one_address(base), member, at

    def own(self, base, member, at=()):
        """(block, its variable, the indexes in it) for a variable declared inside a block, else None."""
        scope = (self.idx.sym.get(base) or {}).get("scope") or ""
        kind, _, block = scope.lower().partition(":")
        if kind not in ("aoi", "local"):
            return None
        name = base[len("aoi:" if kind == "aoi" else "") + len(block) + 1:]
        return block, ".".join(x for x in (name, member) if x), dict((n + 1, i) for n, i in dict(at).items())

    def owners(self, base, member, at=()):
        """[(block or data type, the rest of the member, the indexes in it)] for each step down from an instance:
        m.f.q in a type U whose f is an F gives (u, f.q) and (f, q)."""
        out, at, down = [], dict(at), len(steps(member))
        head = base.split(".")[0]
        if head in self.instance_dbs:
            typ, member = self.instance_dbs[head], ".".join(x for x in (base[len(head) + 1:], member) if x)
        else:
            typ = self.type_name((self.idx.sym.get(base) or {}).get("data_type"))
        while member and typ in self.types:
            family = self.lineage(typ)
            gone = down - len(steps(member))
            out += [(t, member, dict((n - gone, i) for n, i in at.items() if n > gone)) for t in family]
            seg, _, member = member.partition(".")
            typ = next((self.types[t][seg] for t in family if seg in self.types.get(t, ())), None)
        return out

    def of(self, writes, places=()):
        """Reader texts, sorted, the uncertain array elements last, for writes [(token, siemens, prefixes, old, whole)]; old: the write is in the version
        before, so the name means what it was declared as there; whole: a token with no index is the whole array (not
        a token whose index is not known). A use whose direction is not known (an
        instruction Rungstone does not have in its table) is listed as one that may read, unless it is in places
        (the changed logic itself)."""
        out = {}

        def meet(refs, member, at, whole, direct, call=None):
            for rest, ref_at, ref in refs:
                if not (rest == member or not rest or not member or rest.startswith(member + ".") or
                        member.startswith(rest + ".")):
                    continue
                if ref["access"] == "unknown" and (ref["where"] in places or ref["where"] == call):
                    continue
                text = ref["where"]
                if direct and ref["base"] == base:
                    text += " (.%s)" % ref["member"] if ref["member"] else ""
                else:
                    text += " (as %s)" % ref["token"]
                text += " (may read: %s)" % ref["instr"] if ref["access"] == "unknown" else ""
                far = other_element(at, ref_at, min(len(steps(rest)), len(steps(member))), whole)
                note = far and " (%s%s)" % (far, "" if " (as " in text else ": " + ref["token"])
                if text not in out or (out[text] and not note):   # the same line may also read the element written
                    out[text] = note or ""
        todo, done = [], set()
        for token, siemens, prefixes, old, whole in writes:
            base, member = self.resolve(token, siemens, prefixes)
            if old:
                was, rest = self.old.resolve(*code_token_path(token, siemens, prefixes))
                if was in self.old.sym:
                    base, member = was, rest.lower()
            todo.append((base, member, self.indexes(token, siemens, prefixes, member), whole, True, None))
        while todo:
            base, member, at, whole, direct, call = todo.pop()
            real, rest, real_at = self.real(base, member, at)
            key = (real, rest, tuple(sorted(real_at.items())), direct, call)
            if key in done:
                continue
            done.add(key)
            meet(self.by_base.get(real, ()), rest, real_at, whole, direct, call)
            owners = self.owners(base, member, at)
            owners += [x for x in self.owners(real, rest, real_at) if x[:2] not in [y[:2] for y in owners]]
            for owner, rest, owner_at in owners:
                meet(self.inside.get(owner, ()), rest, owner_at, whole, False)
            own = self.own(base, member, at)
            if not own:
                continue
            meet(self.through.get(own[0], ()), own[1], own[2], whole, False)
            name, _, rest = own[1].partition(".")
            for token, siemens, prefixes, call in self.bound.get("%s.%s" % (own[0], name), ()):
                # the block writes its output or in-out: the variable a call binds there is written too
                base, member = self.resolve(token, siemens, prefixes)
                down = len(steps(member))
                at = self.indexes(token, siemens, prefixes, member)
                for n, i in own[2].items():
                    at[n - 1 + down] = "%s,%s" % (at[n - 1 + down], i) if n - 1 + down in at else i
                todo.append((base, ".".join(x for x in (member, rest) if x), at, whole, False, call))
        return [text + note for text, note in sorted(out.items(), key=lambda x: (x[1] != "", x[0]))]


def steps(member):
    return member.split(".") if member else []


# %QX0.1, %Q0.1 and %qx0.1 are one bit
ADDRESS_BIT_RE = re.compile(r"%([iqm])x?(\d+(?:\.\d+)*)$", re.I)


def one_address(path):
    """One spelling for a bit address; any other name as it is."""
    m = ADDRESS_BIT_RE.match(path)
    return "%%%s%s" % (m.group(1).lower(), m.group(2)) if m else path


def other_element(written, read, depth, whole):
    """What to say when a read names an array element that is not known to be the written one, else None. written and
    read: {step: index}, compared down to depth steps; whole: a written step with no index is the whole array."""
    said = None
    for n in range(depth + 1):
        a, b = written.get(n), read.get(n)
        if b is None or (a is None and whole):
            continue   # one side is the whole array
        if a is not None and re.match(r"[\d,]+$", a) and re.match(r"[\d,]+$", b):
            if a != b:
                return "another element"
        else:
            said = "may be another element"
    return said


def call_operands(projects):
    """The variables calls bind to a block's outputs and in-outs: {"token": "instance.parameter", "operand": what is
    bound to it, "access": ...}. "read" is a read of the block's output (instance(q => x) in text, an AOI call that
    passes the parameter an operand); "bind" is instance(r := x), which is of interest for an in-out only."""
    aois = dict((a["name"].upper(), [p for p in a.get("parameters", []) if p.get("required") and
                                     p["name"] not in ("EnableIn", "EnableOut")])
                for pr in projects for a in pr.get("aois", []) or [])
    for pr in projects:
        siemens = pr["format"].startswith("siemens")
        for r in pr.get("routines", []) or []:
            base = {"prefixes": scope_prefixes(pr["format"], r), "access": "read", "instr": "output-param"}
            lines = r.get("lines") or []
            if any("=>" in x["text"] or ":=" in x["text"] for x in lines) and any("(" in x["text"] for x in lines):
                scl = siemens or r.get("language") == "SCL"
                body = strip_st("\n".join(x["text"] for x in lines), scl)
                offsets, pos = [], 0
                for x in lines:
                    offsets.append((pos, x["number"]))
                    pos += len(x["text"]) + 1
                opened = []   # the operand before each bracket still open: the instance of a call
                last = None
                for m in re.finditer(r"%s|=>|:=|[();]" % ST_OPERAND_RE.pattern, body, ST_OPERAND_RE.flags):
                    t = m.group(0)
                    if t == "(":
                        opened.append(last)
                    elif t == ")":
                        opened = opened[:-1]
                    elif t == ";":
                        opened = []
                    elif t in ("=>", ":="):
                        after = SPACE_RE.match(body, m.end()).end()
                        operand = ST_OPERAND_RE.match(body, after)
                        # f(q => , e => ): nothing is bound, so nothing reads the output there
                        if opened and opened[-1] and last and body[after:after + 1] not in ("", ",", ")", ";") and \
                                (operand or t == "=>"):
                            yield dict(base, where="%s line %s" % (r["id"], line_at(m.start(), offsets)),
                                       token="%s.%s" % (opened[-1], last), siemens=scl,
                                       access="read" if t == "=>" else "bind", operand=operand and operand.group(0))
                    else:
                        last = t
            for x in r.get("rungs", []) or []:
                for mn, ops in ladder_instructions(x.get("text") or "") if aois and not x.get("withheld") else ():
                    for p, op in zip(aois.get(mn, ()), ops[1:]):
                        if p.get("usage") in ("Output", "InOut") and op.strip() not in ("", "?"):
                            yield dict(base, where="%s rung %s" % (r["id"], x.get("number")), siemens=False,
                                       token="%s.%s" % (ops[0].strip(), p["name"]), operand=op.strip())


# --------------------------------------------------------------------------
# HMI / SCADA extraction
# --------------------------------------------------------------------------

HMI_BRACED_RE = re.compile(r"\{(?:::)?\[([^\]]+)\]([^}]+)\}")
HMI_SHORTCUT_RE = re.compile(r"(?:::)?\[([A-Za-z_][\w ]*)\]((?:Program:)?[A-Za-z_][\w:.\[\]/]*)")
OPC_RE = re.compile(r"ns=\d+;s=(?:\[([^\]]+)\])?([^\s\"'<>,;]+)")
SIEMENS_SYM_RE = re.compile(r'"[^"]+"(?:\.[A-Za-z_]\w*)*')
WRITER_WORDS = re.compile(r"(?i)(button|input|numeric.?entry|write|setpoint|toggle|maintained|momentary|latched|slider|"
                          r"entry|recipe|setvalue|set_value|onclick|push|selector|spinner)")
LABEL_ATTRS = ("caption", "text", "label", "description", "tooltip", "tooltiptext", "title", "documentation", "alias")
REF_ATTRS = ("tag", "tagname", "address", "expression", "connection", "value", "source", "item", "itempath",
             "opcitempath", "variable", "plctag", "tagref", "tagpath", "binding", "indicator")
SCRIPT_WRITE_RE = re.compile(r"(?i)(write|\.value\s*=(?!=)|settag|setvalue|set_value|tags?\(.+\)\s*=(?!=)|"
                             r"smarttags\(.+\)\s*=(?!=)|\bput\b)")
SCRIPT_EXT = (".vbs", ".vba", ".bas", ".js", ".py", ".cs", ".txt", ".vb", ".ps1", ".jy")


def hmi_ref(raw):
    """Return (device, path) or None for an HMI reference string."""
    m = HMI_BRACED_RE.search(raw)
    if m:
        return m.group(1), m.group(2)
    m = OPC_RE.search(raw)
    if m:
        return m.group(1), m.group(2)
    m = HMI_SHORTCUT_RE.search(raw)
    if m:
        return m.group(1), m.group(2)
    return None


def hmi_path(path):
    p = path.strip()
    m = re.match(r"(?i)^program:([^.]+)\.(.+)$", p)
    if m:
        return "program:%s.%s" % (m.group(1).lower(), norm_path(m.group(2)))
    return norm_path(p)


def scan_csv(path_, text):
    rows = list(csv.reader(io.StringIO(text)))
    hi = None
    for i, row in enumerate(rows[:30]):
        low = [c.strip().strip(";").lower() for c in row]
        if any(c in ("address", "tag name", "name", "tagname", "item", "opc item", "plc tag", "connection", "source",
                     "tag", "data source", "opcitempath") for c in low) and len(low) > 1:
            hi = i
            header = low
            break
    out = []
    if hi is None:
        return out

    def col(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    ci_name = col("tag name", "tagname", "name", "tag")
    ci_addr = col("address", "opc item", "item", "plc tag", "connection", "opcitempath", "source tag", "external tag")
    ci_desc = col("tag description", "description", "comment", "label", "documentation")
    ci_ro = col("read only", "readonly")
    ci_acc = col("access", "access mode", "accessrights", "direction", "rw")
    for n, row in enumerate(rows[hi + 1:], start=hi + 2):
        cells = [c.strip() for c in row]
        if not any(cells):
            continue
        g = lambda i: cells[i] if i is not None and i < len(cells) else ""
        target = None
        for cand in ([g(ci_addr)] if ci_addr is not None else []) + cells:
            r = hmi_ref(cand)
            if r:
                target = r
                break
        if target is None and ci_addr is not None and g(ci_addr):
            target = (None, g(ci_addr))
        if target is None:
            continue
        ro, acc = g(ci_ro).lower(), g(ci_acc).lower()
        if ro in ("t", "true", "yes", "1", "y"):
            access = "read"
        elif ro in ("f", "false", "no", "0", "n"):
            access = "may_write"
        elif acc:
            access = "may_write" if "w" in acc else "read"
        else:
            access = "read"
        out.append({"device": target[0], "path": target[1], "access": access, "label": g(ci_desc) or None,
                    "hmi_name": g(ci_name) or None, "where": "%s row %d%s" % (os.path.basename(path_), n,
                                                                              " (%s)" % g(ci_name) if g(ci_name) else "")})
    return out


def scan_xml(path_, text, known):
    out = []
    try:
        root = safe_xml.fromstring(text)
    except (safe_xml.UnsafeXMLError, safe_xml.ParseError) as e:
        return [{"error": "XML parse error in %s: %s" % (path_, e)}]

    def walk(el, ancestry, label):
        n = pp.lname(el)
        attrs = dict((k.split("}")[-1].lower(), v) for k, v in el.attrib.items())
        lab = next((attrs[a] for a in LABEL_ATTRS if attrs.get(a)), None) or label
        anc = ancestry + [n] + [attrs.get("name", ""), attrs.get("type", "")]
        writer = bool(WRITER_WORDS.search(" ".join(anc[-6:])))
        vals = [(k, v) for k, v in attrs.items()] + ([("#text", el.text)] if el.text and el.text.strip() else [])
        for k, v in vals:
            r = hmi_ref(v)
            refs = []
            if r:
                refs.append(r)
                for m in HMI_BRACED_RE.finditer(v):
                    if (m.group(1), m.group(2)) != r:
                        refs.append((m.group(1), m.group(2)))
            elif k in REF_ATTRS or k == "#text":
                for m in SIEMENS_SYM_RE.finditer(v):
                    refs.append((None, m.group(0)))
                for m in SLC_RE.finditer(v):
                    refs.append((None, m.group(0)))
                if not refs and k in REF_ATTRS and v.strip().lower() in known:
                    refs.append((None, v.strip()))
            for dev, pth in refs:
                acc = "write" if writer and k.lower() in ("value", "tag", "connection", "expression", "#text", "tagname",
                                                          "address", "binding", "variable") else "read"
                out.append({"device": dev, "path": pth, "access": acc, "label": lab,
                            "where": "%s <%s%s>" % (os.path.basename(path_), n,
                                                     " name=%s" % attrs["name"] if attrs.get("name") else "")})
        for c in list(el):
            walk(c, anc, lab)

    walk(root, [], None)
    return out


IGN_TYPES = {}  # UDT definitions of every tag export in the run (scan_hmi_files fills it first)


def scan_ign_tags(path_, data, ign_map, known):
    """Ignition tag export through the shared reader: UDT parameter bindings, reference tags, tag event scripts.
    Definitions (and their members, whose bindings are filled per instance) give no address."""
    got = ignition.read_tags(path_, data, IGN_TYPES)
    out = [{"error": g} for g in got["gaps"]]
    base = os.path.basename(path_)
    for t in got["tags"]:
        if t.get("tag_type") in ("UdtInstance", "UdtType") or t.get("udt_definition"):
            continue
        full = t["name"]
        lab = t.get("documentation") or t.get("tooltip")
        if t.get("opc_item_path") and not t.get("opc_unresolved"):
            item = t["opc_item_path"]
            r = hmi_ref(item) or (None, item)
            m = re.match(r"^\s*ns=\d+;s=(?:\[([^\]]+)\])?(.+?)\s*$", item)
            if m:
                r = (m.group(1), m.group(2))
            ign_map[full.lower()] = r
            out.append({"device": r[0], "path": r[1], "access": "read" if t.get("read_only") else "may_write",
                        "label": lab, "hmi_name": full, "where": "%s tag %s" % (base, full)})
        elif t.get("source_tag"):
            out.append({"ignition_path": "[~]" + t["source_tag"], "access": "read" if t.get("read_only") else "may_write",
                        "label": lab, "hmi_name": full, "alias": full,
                        "where": "%s tag %s (%s of %s)" % (base, full, t.get("value_source"), t["source_tag"])})
        for ev in t.get("event_scripts", []):
            folder = t.get("folder", "")
            text = re.sub(r"([\"'])\[[.~]\]([^\"']*)\1",
                          lambda m: m.group(1) + "[~]" + (ignition.relative_path(m.group(0)[1:-1],
                                                                                 folder.split("/") if folder else [])
                                                          or m.group(0)[1:-1]) + m.group(1), ev["script"])
            for g in scan_script(path_, text, known):
                if "where" in g:
                    g["where"] = "%s tag %s %s script %s" % (base, full, ev.get("event"), g["where"].split(" ", 1)[-1])
                out.append(g)
    return out


def scan_project(path_, known, ign_map):
    """Ignition project export or folder: views, .py scripts and experimental JSON picks; the rest are gaps."""
    proj = ignition.read_project(path_)
    out = [{"error": g} for g in proj["gaps"]]
    for where, data in proj["tag_exports"]:
        for g in scan_ign_tags(where, data, ign_map, known):
            g["file"] = where
            out.append(g)
    for name, where, data in proj["views"]:
        for g in scan_json(where, json.dumps(data), ign_map, known):
            g["file"] = where
            out.append(g)
    for sc in proj["scripts"]:
        for g in scan_script(sc["file"], sc["text"], known):
            if sc["status"] == "experimental" and "where" in g:
                g["where"] += " (experimental: script picked from an undocumented JSON resource)"
            g["file"] = sc["file"]
            out.append(g)
    for e in proj["experimental"]:
        out.append({"ignition_path": e["value"], "access": "read", "label": None, "file": e["file"],
                    "where": "%s %s (experimental: tag path picked from an undocumented JSON resource; direction "
                             "not known)" % (os.path.basename(e["file"]), e["pointer"])})
    return out


def scan_json(path_, text, ign_map, known=None):
    out = []
    try:
        data = json.loads(text)
    except ValueError as e:
        return [{"error": "JSON parse error in %s: %s" % (path_, e)}]
    if ignition.is_tag_export(data) and not (isinstance(data, dict) and isinstance(data.get("root"), dict)):
        return scan_ign_tags(path_, data, ign_map, known or set())

    def walk(o, folder, label):
        if isinstance(o, dict):
            name = o.get("name")
            lab = o.get("documentation") or o.get("tooltip") or o.get("tooltipText") or label
            if o.get("opcItemPath"):
                r = hmi_ref(str(o["opcItemPath"])) or (None, str(o["opcItemPath"]))
                ro = str(o.get("readOnly", "")).lower() == "true" or "read_only" in str(o.get("accessRights", "")).lower()
                full = "/".join([f for f in folder + [name or ""] if f])
                ign_map[full.lower()] = r
                out.append({"device": r[0], "path": r[1], "access": "read" if ro else "may_write", "label": lab,
                            "hmi_name": full, "where": "%s tag %s" % (os.path.basename(path_), full)})
            if o.get("tagPath"):
                tp = str(o["tagPath"])
                out.append({"ignition_path": tp, "access": "write" if o.get("bidirectional") else "read",
                            "label": lab, "where": "%s binding %s" % (os.path.basename(path_), tp)})
            sub = folder + [name] if o.get("tagType") == "Folder" and name else folder
            for k, v in o.items():
                if k in ("script", "code") and isinstance(v, str):
                    # Perspective scripts: event scripts, property change scripts, message handlers, custom methods
                    # (key script) and script transforms (key code)
                    for g in scan_script(path_, v, known or set()):
                        if "where" in g:
                            g["where"] = "%s script %s" % (os.path.basename(path_), g["where"].split(" ", 1)[-1])
                        out.append(g)
                    continue
                walk(v, sub, lab)
        elif isinstance(o, list):
            for v in o:
                walk(v, folder, label)

    walk(data, [], None)
    return out


def scan_script(path_, text, known):
    out = []
    for n, line in enumerate(text.splitlines(), start=1):
        if re.match(r"^\s*('|//|#|REM\b)", line, re.I):
            continue
        write = bool(SCRIPT_WRITE_RE.search(line))
        for m in re.finditer(r"\"([^\"]+)\"|'([^']+)'", line):
            s = m.group(1) or m.group(2)
            if re.match(r"^\[[^\]]*\][^\s\[\]]*/[^\s\[\]]*$", s.strip()) or re.match(r"^\[[.~]\]\S", s.strip()):
                # an Ignition tag path ([provider]Folder/Tag): resolved through the tag exports, not read as a PLC address
                out.append({"ignition_path": s.strip(), "access": "write" if write else "read",
                            "where": "%s line %d" % (os.path.basename(path_), n)})
                continue
            r = hmi_ref(s)
            if r is None and (SLC_RE.fullmatch(s.strip()) or s.strip().lower() in known):
                r = (None, s.strip())
            if r is None and re.match(r"^\[[^\]]+\]", s):
                out.append({"ignition_path": s, "access": "write" if write else "read",
                            "where": "%s line %d" % (os.path.basename(path_), n)})
                continue
            if r:
                out.append({"device": r[0], "path": r[1], "access": "write" if write else "read",
                            "where": "%s line %d" % (os.path.basename(path_), n)})
    return out


def add_hmi_not_read(res, items):
    """HMI files refused as a whole go under not_read, and the coverage says not everything was analysed."""
    if not items:
        return
    res["not_read"] = (res.get("not_read") or []) + items
    res["summary"]["not_read"] = len(res["not_read"])
    cov = dict(res.get("coverage") or {})
    cov["items_not_read"] = cov.get("items_not_read", 0) + len(items)
    if cov.get("status") == "complete":
        cov["status"] = "partial"
    res["coverage"] = cov


def scan_hmi_files(files, known):
    refs, errors, ign_map = [], [], {}
    pending_ign = []
    not_read = []   # HMI files refused as a whole: nothing in them was read
    IGN_TYPES.clear()
    for f in files:  # UDT definitions first, so an instance can use a definition exported in another file
        try:
            if ignition.is_project(f):
                for _, data in ignition.read_project(f)["tag_exports"]:
                    ignition.collect_types(data, IGN_TYPES)
            elif f.lower().endswith(".json"):
                data = json.loads(pp.read_text(f))
                if ignition.is_tag_export(data):
                    ignition.collect_types(data, IGN_TYPES)
        except (ValueError, OSError):
            pass
    for f in files:
        before = (len(refs), len(pending_ign), len(errors))
        scan_one_hmi(f, known, ign_map, refs, errors, pending_ign)
        if len(refs) == before[0] and len(pending_ign) == before[1] and len(errors) > before[2]:
            not_read.append({"file": os.path.basename(f), "item": None,
                             "reason": "HMI file not read: %s" % errors[before[2]]})
    resolve_ignition(pending_ign, ign_map, refs, errors)
    return refs, errors, not_read


def scan_one_hmi(f, known, ign_map, refs, errors, pending_ign):
    """The references of one HMI file, added to refs (Ignition paths to resolve to pending_ign, problems to errors)."""
    if ignition.is_project(f):
        for g in scan_project(f, known, ign_map):
            g.setdefault("file", f)
            if "error" in g:
                errors.append(g["error"])
            elif "ignition_path" in g:
                pending_ign.append(g)
            else:
                refs.append(g)
        return
    text, enc = pp.read_text_enc(f)
    ext = os.path.splitext(f)[1].lower()
    av = aveva.read(f, text, enc) if ext == ".csv" and aveva.detect(text) else None
    if av:
        got = aveva.plc_refs(av)
        errors.extend("%s: %s" % (g["where"], g["what"]) for g in av["gaps"])
    elif ext == ".csv":
        got = scan_csv(f, text)
    elif ext == ".json":
        got = scan_json(f, text, ign_map, known)
    elif text.lstrip().startswith("<"):
        got = scan_xml(f, text, known)
    elif ext in SCRIPT_EXT or True:
        got = scan_script(f, text, known)
    for g in got:
        g["file"] = f
        if "error" in g:
            errors.append(g["error"])
        elif "ignition_path" in g:
            pending_ign.append(g)
        else:
            refs.append(g)


def resolve_ignition(pending_ign, ign_map, refs, errors):
    """Resolve Ignition tag paths (and aliases) against the tag exports read, into refs or errors."""
    aliases = [g for g in pending_ign if g.get("alias")]
    for _ in range(8):
        found = False
        for g in aliases:
            r = ign_map.get(re.sub(r"^\[[^\]]*\]", "", g["ignition_path"]).lower())
            if r and g["alias"].lower() not in ign_map:
                ign_map[g["alias"].lower()] = r
                found = True
        if not found:
            break
    for g in pending_ign:
        tp = re.sub(r"^\[[^\]]*\]", "", g["ignition_path"]).lower()
        r = ign_map.get(tp)
        g.pop("alias", None)
        if r:
            g = dict(g, device=r[0], path=r[1])
            refs.append(g)
        else:
            errors.append("%s: Ignition tag path %s not found in any supplied tag export; supply the tag JSON to resolve it."
                          % (g["where"], g["ignition_path"]))


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------

def struct_kind(info, base):
    dt = (info or {}).get("data_type") or ""
    k = STRUCT_KIND.get(dt.upper())
    if k:
        return k
    m = re.match(r"^(T|C|R|PD|MG)\d*:\d+$", base.upper())
    if m:
        return SLC_FILE_KIND.get(m.group(1))
    return None


def words(s):
    return set(w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in STOPWORDS)


OPPOSITES = [("open", "closed"), ("open", "close"), ("start", "stop"), ("on", "off"), ("high", "low"), ("full", "empty"),
             ("rejected", "accepted"), ("rejected", "completed"), ("rejected", "good"), ("reject", "accept"),
             ("fault", "ok"), ("fault", "healthy"), ("fill", "drain"), ("forward", "reverse"), ("up", "down"),
             ("raise", "lower"), ("enable", "disable"), ("enabled", "disabled"), ("auto", "manual"), ("in", "out"),
             ("inlet", "outlet"), ("left", "right"), ("min", "max"), ("minimum", "maximum"), ("pass", "fail"),
             ("heat", "cool"), ("extend", "retract"), ("lock", "unlock"), ("energize", "deenergize")]


NEGATORS = {"no", "not", "non", "without"}
NEG_SKIP = {"a", "an", "the", "any", "at", "is", "be", "been"}


def wiring_words(text):
    """Lower-case words, with normally open / normally closed contact wiring folded to one word each.

    The upper-case two-letter wiring abbreviations of I/O lists are folded; lower-case 'no' stays a negation."""
    t = re.sub(r"\bnormally[\s-]+open\b", " normallyopen ", text or "", flags=re.I)
    t = re.sub(r"\bnormally[\s-]+closed\b", " normallyclosed ", t, flags=re.I)
    t = re.sub(r"\bN\.?C\b\.?", " normallyclosed ", t)
    t = re.sub(r"\bN\.?O\b\.?", " normallyopen ", t)
    return re.findall(r"[a-z]+", t.lower())


def negated_words(ws):
    """(words that follow a negator, words that appear without one)."""
    neg, plain, pending = set(), set(), 0
    for w in ws:
        if w in NEGATORS:
            pending = 3
            continue
        if pending and w in NEG_SKIP:
            pending -= 1
            continue
        if pending:
            neg.add(w)
            pending = 0
        else:
            plain.add(w)
    return neg, plain


def contradiction(a, b):
    la, lb = wiring_words(a), wiring_words(b)
    wa, wb = set(la), set(lb)
    for x, y in OPPOSITES + [("normallyopen", "normallyclosed")]:
        if (x in wa and y in wb and y not in wa and x not in wb) or (y in wa and x in wb and x not in wa and y not in wb):
            return "normally open/closed" if x == "normallyopen" else "%s/%s" % (x, y)
    if any(re.search(r"\bfalse\b|\d\s*=", x or "", re.I) for x in (a, b)):
        return None  # 'FALSE while pressed' or a value list ('0 = no fault'): words alone can't give the polarity
    na, pa = negated_words(la)
    nb, pb = negated_words(lb)
    for w in sorted((na & pb) - pa - nb) + sorted((nb & pa) - pb - na):
        if w not in STOPWORDS:
            return "not %s/%s" % (w, w)
    return None


def jaccard(a, b):
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return 1.0
    return len(wa & wb) / float(len(wa | wb))


def load_mapping(path_):
    rows = list(csv.reader(io.StringIO(pp.read_text(path_))))
    if not rows:
        return {}
    head = [c.strip().lower().replace("_", " ") for c in rows[0]]
    old_names = ("old", "source", "from", "old address", "old tag", "legacy", "old symbol")
    # every "old" column is a key: Logix tags have a symbol but no address, SLC data has an address
    ois = [i for i, h in enumerate(head) if h in old_names] or [0]
    ni = next((i for i, h in enumerate(head) if h in ("new", "target", "to", "new address", "new tag")), 1)
    start = 1 if any(h in old_names for h in head) else 0
    out = {}
    for r in rows[start:]:
        if len(r) <= ni:
            continue
        for oi in ois:
            k = r[oi].strip() if len(r) > oi else ""
            if k:
                out[norm_slc(k) if SLC_RE.fullmatch(k) else norm_path(k)] = r[ni].strip()
    return out


def load_new_addresses(path_):
    """old address/symbol -> new_address column of a Rungstone mapping.csv (for the OpenPLC Modbus check)."""
    out = {}
    for r in csv.DictReader(io.StringIO(pp.read_text(path_))):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        new = r.get("new_address")
        for k in (r.get("old_address"), r.get("old_symbol")):
            if k and new:
                out[norm_slc(k) if SLC_RE.fullmatch(k) else norm_path(k)] = new
    return out


def analyse(projects, hmi_refs, target=None, mapping=None, new_addresses=None):
    idx = build_index(projects)
    refs = []
    for c in code_refs(projects):
        path_, prefixes = code_token_path(c["token"], c["siemens"], c["prefixes"])
        base, member = idx.resolve(path_, prefixes)
        if base not in idx.sym and (base.rsplit(".", 1)[-1] in idx.enums or
                                    (idx.enum_keys and pp.member_key(base.rsplit(".", 1)[-1]) in idx.enum_keys)):
            continue   # an enumeration value (E_State.IDLE or IDLE): a constant, not a tag
        refs.append({"base": base, "member": member, "path": base + ("." + member if member else ""),
                     "display": c["token"], "access": c["access"], "instr": c["instr"], "system": "plc",
                     "where": c["where"], "file": os.path.basename(c["file"]), "routine": c["routine"]})
    unresolved = []
    for h in hmi_refs:
        p = hmi_path(h["path"])
        if SLC_RE.fullmatch(h["path"].strip()):
            p = norm_slc(h["path"].strip())
        parts = p.split(".")
        found = None
        for start in range(len(parts)):
            cand = ".".join(parts[start:])
            b, m = idx.resolve(cand, [""])
            if b in idx.sym or SLC_RE.fullmatch(b) or b.upper().startswith(("I:", "O:")):
                found = (b, m)
                break
        rec = {"display": h["path"], "access": h["access"], "instr": "hmi", "system": "hmi", "where": h["where"],
               "file": os.path.basename(h["file"]), "label": h.get("label"), "device": h.get("device"),
               "hmi_name": h.get("hmi_name")}
        if found is None:
            b, m = idx.resolve(p, [""])
            rec.update(base=b, member=m, path=p, unresolved=True)
            unresolved.append(rec)
        else:
            rec.update(base=found[0], member=found[1], path=found[0] + ("." + found[1] if found[1] else ""))
        refs.append(rec)

    by_base = {}
    for r in refs:
        by_base.setdefault(r["base"], []).append(r)

    conflicts = []
    questions = []

    def add(ctype, sev, tag, detail, evidence):
        conflicts.append({"type": ctype, "severity": sev, "tag": tag, "detail": detail,
                          "evidence": sorted(set(evidence))[:12]})

    # broken links
    for r in unresolved:
        add("broken_link", "high", r["display"],
            "%s references '%s' but no PLC tag or address with that name exists in the supplied PLC files." % (r["system"].upper(), r["display"]),
            [r["where"]])

    for base, rs in by_base.items():
        info = idx.sym.get(base, {})
        disp = info.get("display") or rs[0]["display"].split(".")[0].strip("{}") if not info.get("display") else info["display"]
        if info.get("safety"):
            continue  # safety tags are listed but never analysed further
        plc_w = [r for r in rs if r["system"] == "plc" and r["access"] == "write"]
        plc_unknown = [r for r in rs if r["system"] == "plc" and r["access"] == "unknown"]
        hmi_w = [r for r in rs if r["system"] == "hmi" and r["access"] == "write"]
        hmi_mw = [r for r in rs if r["system"] == "hmi" and r["access"] == "may_write"]
        reads = [r for r in rs if r["access"] == "read"]

        # competing writers, per exact path (array indices collapsed)
        paths = {}
        for r in plc_w + hmi_w + hmi_mw:
            paths.setdefault(strip_index(r["path"]), []).append(r)
        for p, ws in paths.items():
            p = ws[0]["display"] if strip_index(norm_path(ws[0]["display"].lstrip("#"))).endswith(p.split(".")[-1]) else p
            ote = [w for w in ws if w["instr"] in ("OTE", "Coil", "coil", "assign") and w["system"] == "plc"]
            ote_coils = [w for w in ws if w["instr"] in ("OTE", "Coil", "coil")]
            timers = [w for w in ws if w["instr"] in ("TON", "TOF", "RTO", "CTU", "CTD", "TONR", "TOFR", "RTOR", "CTUD")]
            plc_routines = set(w["where"] for w in ws if w["system"] == "plc")
            moves = [w for w in ws if w["system"] == "plc" and w["instr"] not in ("OTL", "OTU", "SCoil", "RCoil", "coil:set", "coil:reset")]
            if len(ote_coils) > 1:
                add("competing_writers", "high", p, "Destructive output written by %d coils (OTE/=) - only the last one executed in the scan wins; "
                    "translation may reorder execution." % len(ote_coils), [w["where"] for w in ote_coils])
            if len(set(w["where"] for w in timers)) > 1:
                add("competing_writers", "high", p, "Same timer/counter structure driven by more than one instruction.",
                    [w["where"] for w in timers])
            p_hmi_w = [w for w in ws if w["system"] == "hmi" and w["access"] == "write"]
            p_hmi_mw = [w for w in ws if w["system"] == "hmi" and w["access"] == "may_write"]
            p_plc = [w for w in ws if w["system"] == "plc"]
            if p_hmi_w and p_plc and (ote or moves):
                add("competing_writers", "high", p, "HMI/SCADA writes this tag and PLC logic also writes it; the PLC will overwrite the operator value.",
                    [w["where"] for w in p_hmi_w + ote + moves])
            elif p_hmi_mw and ote:
                add("competing_writers", "medium", p, "HMI tag is not read-only but the PLC drives this tag every scan; any HMI write is overwritten.",
                    [w["where"] for w in p_hmi_mw + ote])
            ass = [w for w in moves if w["instr"] not in ("OTE", "Coil", "coil") and w["instr"] not in
                   ("TON", "TOF", "RTO", "CTU", "CTD", "TONR", "TOFR", "RTOR", "CTUD", "ONS", "OSR", "OSF", "call", "RES")]
            # several ST assignments inside one POU are normal (state machines, set/clear); report across POUs only
            one_pou = all(w["instr"] == "assign" for w in ass) and len(set(w.get("routine") for w in ass)) == 1
            if len(set(w["where"] for w in ass)) > 1 and not ote_coils and not one_pou:
                add("competing_writers", "low", p, "Written from %d places; confirm the writes are mutually exclusive (sequence state, mode select)."
                    % len(set(w["where"] for w in ass)), [w["where"] for w in ass])

        # read but never written
        only_broken = all(r.get("unresolved") for r in rs)
        if reads and not only_broken and not plc_w and not plc_unknown and not hmi_w and not info.get("physical_input") and not info.get("constant"):
            if base.upper().startswith(("I:", "S:")) or re.match(r"^local:\d+:i", base) or re.search(r":i(\.|$)", base) \
                    or re.match(r"^%?i[xbwd]?\d", base) or ":i." in base:
                pass
            elif hmi_mw:
                questions.append({"tag": disp, "question": "'%s' is read by the PLC but only the HMI can write it (%s). Confirm it is an operator "
                                                          "setpoint/command and what its default is after a power cycle." % (disp, ", ".join(sorted(set(r["where"] for r in hmi_mw)))[:200]),
                                  "evidence": sorted(set(r["where"] for r in reads))[:8]})
            else:
                add("read_never_written", "medium", disp, "Read in logic/HMI but never written by any supplied PLC code or HMI file.",
                    [r["where"] for r in reads])
                questions.append({"tag": disp, "question": "Who or what sets '%s'? It is read (%s) but never written in the files supplied. "
                                                          "Possibilities: written by another controller/SCADA, set once from the programming terminal, "
                                                          "a forced bit, dead logic, or a field input whose I/O alias/map was not supplied." % (disp, ", ".join(sorted(set(r["where"] for r in reads)))[:240]),
                                  "evidence": sorted(set(r["where"] for r in reads))[:8]})

        # label mismatch: contradictions anywhere (incl. HMI labels on members), weak overlap on whole-tag labels
        labels = list(info.get("labels", []))
        for r in rs:
            if r.get("label") and r["system"] == "hmi":
                labels.append({"source": "hmi " + r["file"], "text": r["label"], "member": r.get("member")})
        seen_pairs = set()
        for i in range(len(labels)):
            for j in range(i + 1, len(labels)):
                a, b = labels[i], labels[j]
                if a["source"] == b["source"] or (a["text"], b["text"]) in seen_pairs:
                    continue
                seen_pairs.add((a["text"], b["text"]))
                opp = contradiction(a["text"], b["text"])
                if opp:
                    add("label_mismatch", "high", disp, "Descriptions contradict (%s): '%s' (%s) vs '%s' (%s)" % (
                        opp, a["text"], a["source"], b["text"], b["source"]), [a["source"], b["source"]])
                elif not a.get("member") and not b.get("member") and jaccard(a["text"], b["text"]) < 0.2:
                    add("label_mismatch", "medium", disp, "Descriptions disagree: '%s' (%s) vs '%s' (%s)" % (
                        a["text"], a["source"], b["text"], b["source"]), [a["source"], b["source"]])

        # translation breaks
        kind = struct_kind(info, base)
        external = [r for r in rs if r["system"] == "hmi"]
        for r in external:
            mem = (r.get("member") or "").split(".")[0].lower()
            rule = MEMBER_RULES.get(kind or "", {}).get(mem)
            ctype = "translation_break" if target else "translation_watch"
            if rule:
                add(ctype, rule[0], "%s.%s" % (disp, mem.upper()), rule[1], [r["where"]])
            elif target and (r["base"].upper().startswith(("I:", "O:", "N", "B", "F", "T", "C")) and SLC_RE.fullmatch(r["base"])):
                add(ctype, "high", r["display"], "Data-table address will not exist on the target; the HMI must be re-pointed to the new symbol.",
                    [r["where"]])
            if mapping is not None:
                key = r["path"]
                if key not in mapping and r["base"] not in mapping:
                    add("translation_break", "high", r["display"], "Referenced by HMI/SCADA but missing from the old->new mapping table.",
                        [r["where"]])

    # OpenPLC serves HMI/SCADA over Modbus only: every HMI-referenced tag needs a Modbus-visible address
    if target == "openplc":
        for base, rs in by_base.items():
            hmi = [r for r in rs if r["system"] == "hmi"]
            if not hmi:
                continue
            disp = (idx.sym.get(base) or {}).get("display") or rs[0]["display"]
            new_addr = (new_addresses or {}).get(base)
            mb = openplc_check.modbus_of(new_addr)
            if mb:
                add("translation_break", "medium", disp, "OpenPLC serves HMI/SCADA over Modbus only: rebind the HMI "
                    "object to %s (%s, zero-based; many HMIs number from 1)." % (mb, new_addr), [r["where"] for r in hmi])
            else:
                add("translation_break", "high", disp, "OpenPLC serves HMI/SCADA over Modbus only. Give the new tag a "
                    "Modbus-visible address (%%QX/%%IX bit, %%IW, %%QW, %%MW, %%MD or %%ML) and rebind the HMI to that "
                    "register.%s" % (" The mapped address %s is not reachable over Modbus." % new_addr if new_addr else ""),
                    [r["where"] for r in hmi])

    # IEC 61499 has no tag addresses: HMI/SCADA data goes through communication FBs
    if target == "iec61499":
        for base, rs in by_base.items():
            hmi = [r for r in rs if r["system"] == "hmi"]
            if hmi:
                disp = (idx.sym.get(base) or {}).get("display") or rs[0]["display"]
                add("translation_break", "high", disp, "IEC 61499 has no tag addresses for an HMI to read. Make this a data "
                    "input or output of the FB and connect it to a communication FB (OPC UA, MQTT/PUBLISH-SUBSCRIBE, "
                    "SERVER), then rebind the HMI to that.", [r["where"] for r in hmi])

    # tag table
    table = []
    for base, rs in sorted(by_base.items(), key=lambda kv: kv[0]):
        info = idx.sym.get(base, {})
        row = {"tag": info.get("display") or rs[0]["display"], "key": base,
               "status": "not found in PLC" if all(r.get("unresolved") for r in rs) else None, "data_type": info.get("data_type"),
               "address": info.get("address") or info.get("alias_for"),
               "descriptions": info.get("labels", []) + [{"source": "hmi " + r["file"], "text": r["label"]}
                                                          for r in rs if r.get("label") and r["system"] == "hmi"],
               "readers": sorted(set("%s%s" % (r["where"], " (." + r["member"] + ")" if r.get("member") else "") for r in rs if r["access"] == "read")),
               "writers": sorted(set("%s [%s]%s" % (r["where"], r["instr"], " (." + r["member"] + ")" if r.get("member") else "")
                                     for r in rs if r["access"] == "write")),
               "may_write": sorted(set(r["where"] for r in rs if r["access"] == "may_write")),
               "unknown_access": sorted(set("%s [%s]" % (r["where"], r["instr"]) for r in rs if r["access"] == "unknown")),
               "systems": sorted(set(r["system"] for r in rs))}
        if info.get("safety"):
            row["safety"] = info["safety"]
        if info.get("physical_input") or re.match(r"^I:", base) or re.match(r"^local:\d+:i", base):
            row["physical_input"] = True
        table.append(pp.compact(row))

    sev_rank = {"high": 0, "medium": 1, "low": 2, "info": 3}
    conflicts.sort(key=lambda c: (sev_rank.get(c["severity"], 9), c["type"], c["tag"]))
    excluded = [dict(e, file=os.path.basename(pr["file"])) for pr in projects for e in pr.get("excluded_safety", [])]
    not_read = pp.not_read_items(projects)
    # TwinCAT parts read only in part or not at all, and what a .plcproj leaves out, that the readers do not
    # mark as not read themselves (each listed once)
    seen = {(x["file"], x["item"]) for x in not_read}
    not_read += [x for x in not_read_parts(projects) if (x["file"], x["item"]) not in seen]
    notes = [mt.Own("Access is derived statically from instruction semantics; indirect addressing, pointers and "
                    "communications instructions can hide additional readers/writers."),
             mt.Own("Safety-flagged tags are listed but not analysed; excluded safety logic was not read.")]
    if not_read:
        notes.append(mt.Own("%d file(s) or object(s) were not read (listed under not_read); their readers and writers are "
                     "missing from this map, so a tag they use can look unused, never written or never read." % len(not_read)))
    return {
        "tool": "rungstone/dependency_map",
        "target": target,
        "summary": {"tags": len(table), "references": len(refs), "conflicts": len(conflicts),
                    "by_type": dict((t, sum(1 for c in conflicts if c["type"] == t)) for t in sorted(set(c["type"] for c in conflicts))),
                    "open_questions": len(questions), "excluded_safety_items": len(excluded),
                    "not_read": len(not_read)},
        "tags": table,
        "conflicts": conflicts,
        "open_questions": questions,
        "excluded_safety": excluded,
        "not_read": not_read,
        "coverage": pp.coverage(projects),
        "notes": notes,
    }


def not_read_parts(projects):
    """Code the parser saw but could not read (a TwinCAT graphical body, a file a TwinCAT project lists but
    Rungstone does not read): readers and writers in it are missing from the map, so each one is listed."""
    out = []
    for pr in projects:
        f = os.path.basename(pr.get("file") or "")
        for r in pr.get("routines", []):
            for g in r.get("graph_gaps") or []:
                out.append({"item": r["id"], "file": f, "reason": g})
        if pr.get("format") == "beckhoff-twincat-plcproj":
            for w in pr.get("warnings") or []:
                out.append({"item": f, "file": f, "reason": w})
        elif pr.get("format") == "beckhoff-twincat":
            gapped = {r["id"] for r in pr.get("routines", []) if r.get("graph_gaps")}
            for w in pr.get("warnings") or []:
                if w.split(":", 1)[0] not in gapped:
                    out.append({"item": w.split(":", 1)[0], "file": f, "reason": w.split(":", 1)[-1].strip()})
    return out


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def to_markdown(res):
    """The dependency map as Markdown: every tag, place and sentence from the exports through _shared/mdtext.py."""
    C, T, Ts = mt.code, mt.cell, mt.cells
    sev = ("high", "medium", "low", "info")
    L = ["# Dependency map", ""] + pp.coverage_md(res.get("coverage"))
    s = res["summary"]
    L.append("%d tags, %d references, %d conflicts (%s), %d open questions. Target: %s." % (
        s["tags"], s["references"], s["conflicts"], ", ".join("%s %d" % (mt.key(k), v) for k, v in s["by_type"].items())
        or "none", s["open_questions"], C(res.get("target")) if res.get("target") else "not specified"))
    if res.get("not_read"):
        L += [""] + pp.not_read_md(res["not_read"])[:-1]
    if res.get("warnings"):
        # what was not read or not found: without it the tables below look complete when they are not
        L += ["", "## Warnings", ""] + ["- %s" % C(w) for w in res["warnings"]]
    if res["excluded_safety"]:
        L += ["", "## Excluded safety logic (not analysed)", "", "| Item | Kind | Reason | Confidence | File |", "|---|---|---|---|---|"]
        for e in res["excluded_safety"]:
            L.append("| %s | %s | %s | %s | %s |" % (T(e["name"]), T(e["kind"]), T(e["reason"]), T(e["confidence"]),
                                                    T(e["file"])))
    if res.get("not_read"):
        L += ["", "## Not read (readers and writers in these are missing from this map)", "",
              "| Item | File | Why |", "|---|---|---|"]
        for e in res["not_read"]:
            L.append("| %s | %s | %s |" % (T(e["item"]), T(e["file"]), T(e["reason"])))
    L += ["", "## Conflicts", "", "| Severity | Type | Tag | Detail | Evidence |", "|---|---|---|---|---|"]
    for c in res["conflicts"]:
        L.append("| %s | %s | %s | %s | %s |" % (mt.word(c["severity"], sev, True), mt.key(c["type"], True), T(c["tag"]),
                                                T(c["detail"]), Ts(c["evidence"], "; ")))
    if not res["conflicts"]:
        L.append("| - | - | - | none found | - |")
    L += ["", "## Open questions", ""]
    for i, q in enumerate(res["open_questions"], 1):
        L.append("%d. %s" % (i, C(q["question"])))
    if not res["open_questions"]:
        L.append("None.")
    L += ["", "## Cross-reference", "", "| Tag | Type | Address/alias | Descriptions | Readers | Writers | Notes |",
          "|---|---|---|---|---|---|---|"]
    for t in res["tags"]:
        notes = []
        if t.get("safety"):
            notes.append("SAFETY - not analysed")
        if t.get("physical_input"):
            notes.append("physical/block input")
        if t.get("may_write"):
            notes.append("HMI may write: " + Ts(t["may_write"], "; "))
        if t.get("unknown_access"):
            notes.append("unknown access: " + Ts(t["unknown_access"], "; "))
        L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            T(t["tag"]), T(t.get("data_type")) if t.get("data_type") else "",
            T(t.get("address")) if t.get("address") else "",
            "; ".join("%s (%s)" % (T(d["text"]), T(d["source"])) for d in t.get("descriptions", [])),
            Ts(t.get("readers", []), "; "), Ts(t.get("writers", []), "; "), "; ".join(notes)))
    L += ["", "_Static analysis of supplied files only. %s_" % " ".join(mt.text(n) for n in res["notes"])]
    return "\n".join(L) + "\n"


# the formats whose declarations the text view (plc_text.py) reads and diff_exports.diff_declarations compares
DECLARATION_FORMATS = ("plcopen-xml", "beckhoff-twincat", "beckhoff-twincat-plcproj", "beckhoff-twincat-system",
                       "iec-st", "siemens-scl", "siemens-stl")


def saved_parse_not_read(pr, path_):
    """A saved parse (parse_project JSON) holds less than the export it was made from: no declaration text, no
    Rockwell tag data and no SimaticML start values. What it lacks is recorded as not read (parse_project.mark_not_read), so the comparison's
    coverage is partial, the report says so at its top, and the command exits at least 1, as for any input not
    read: a comparison of saved parses never passes as complete."""
    src = os.path.basename(str(pr.get("file") or "?"))
    fmt = str(pr.get("format") or "")
    if fmt in DECLARATION_FORMATS:
        pp.mark_not_read(pr, "%s declarations" % src,
                         "read from a saved parse (%s), which holds no declaration text: initial values, comments and "
                         "pragmas written in declarations are not compared; compare the exports themselves to see "
                         "them." % os.path.basename(path_))
    if fmt.startswith("rockwell") and "_tag_data" not in pr:
        pp.mark_not_read(pr, "%s tag data" % src,
                         "read from a saved parse (%s), which holds no tag data: tag values are not compared; compare "
                         "the exports themselves to see them." % os.path.basename(path_))
    if fmt == "siemens-simaticml" and "_tag_data" not in pr:
        pp.mark_not_read(pr, "%s start values" % src,
                         "read from a saved parse (%s), which holds no start values: the start values of data blocks, "
                         "block interfaces and PLC data types are not compared; compare the exports themselves to see "
                         "them." % os.path.basename(path_))
    return pr


def load_projects(files, allow, listing_only=False, consult=None, unknown=False, facts=False):
    """The projects of files (exports, or parse_project JSON). consult: more projects, already parsed, read only to
    decide which data types are withheld as safety-related across the whole project (git mode reads only changed
    files: diff_exports.consult_projects) and never returned; unknown: part of the project could not be read
    (pp.withhold_across). facts: read to be compared (pp.Ctx)."""
    ctx = pp.Ctx(allow, listing_only, facts=facts)
    projects, parsed = [], []
    for f in files:
        if f.lower().endswith(".json"):
            try:
                d = json.loads(pp.read_text(f))
                if d.get("tool") == "rungstone/parse_project":
                    for pr in d["projects"]:
                        saved_parse_not_read(pr, f)
                        pr["_saved"] = True
                    projects.extend(d["projects"])
                    continue
            except ValueError:
                pass
        pr = pp.parse_file(f, ctx)
        parsed.append(pr)
        projects.append(pr)
    # a given file its reader could not read (a parse error, a format not recognised) is part of the project not
    # read: types naming a type nothing read defines are withheld (diff_exports names the file under Not compared)
    unknown = unknown or any(pp.file_not_read(pr) for pr in parsed)
    pp.withhold_across(parsed + list(consult or []), unknown=unknown)   # data types holding a withheld type of another file
    for pr in parsed:
        pp.flag_safety_refs(pr)
    for pr in projects:
        for k in ("tags", "routines", "aois", "io_modules", "excluded_safety", "data_types"):
            pr.setdefault(k, [])
    return projects


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--plc", nargs="+", required=True, help="PLC exports or parse_project.py JSON")
    ap.add_argument("--hmi", nargs="*", default=[], help="HMI/SCADA files: tag CSV, display XML, Ignition JSON, scripts")
    ap.add_argument("--target", choices=["siemens-scl", "iec-st", "rockwell", "openplc", "iec61499"], help="planned translation target")
    ap.add_argument("--mapping", help="CSV with old,new columns (address mapping table from a translation)")
    ap.add_argument("--allow-suspected", action="append", default=[], metavar="NAME")
    ap.add_argument("-o", "--output", help="write JSON here (default stdout)")
    ap.add_argument("--md", help="also write a Markdown report here")
    args = ap.parse_args(argv)
    pp.textdecode.reset()  # encoding warnings are per run

    projects = load_projects(args.plc, args.allow_suspected)
    idx = build_index(projects)
    known = set(k for k in idx.sym).union(k.split(".")[-1] for k in idx.sym)
    hmi_refs, errors, hmi_not_read = scan_hmi_files(args.hmi, known)
    mapping = load_mapping(args.mapping) if args.mapping else None
    new_addresses = load_new_addresses(args.mapping) if args.mapping and args.target == "openplc" else None
    res = analyse(projects, hmi_refs, args.target, mapping, new_addresses)
    add_hmi_not_read(res, hmi_not_read)
    if errors:
        res["warnings"] = errors
    for pr in projects:
        for w in pr.get("warnings", []):
            res.setdefault("warnings", []).append(w)
    for w in pp.textdecode.not_utf8_warnings():
        if w not in res.get("warnings", []):
            res.setdefault("warnings", []).append(w)
    s = json.dumps(res, indent=2, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(s)
    else:
        sys.stdout.write(s + "\n")
    if args.md:
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(to_markdown(res))
    sm = res["summary"]
    sys.stderr.write("dependency map: %d tags, %d conflicts, %d open questions, %d safety exclusions, %d not read\n" % (
        sm["tags"], sm["conflicts"], sm["open_questions"], sm["excluded_safety_items"], sm["not_read"]))


if __name__ == "__main__":
    main()
