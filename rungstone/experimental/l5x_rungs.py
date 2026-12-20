"""
l5x_rungs.py - EXPERIMENTAL: write Logix ladder rungs as a rung-level .L5X draft for an engineer to review.

Every file this writes is an untested draft. It has not been imported into Studio 5000 Logix Designer and the rung
text has not been checked by Logix Designer. A round trip carries the tag, data type and add-on instruction
definitions the rungs use, copied unchanged from the export, as real rung exports do. The engineer owns every
decision about it.

One mode, writing one new file the user names (an existing file is never overwritten, and the input is only read):

  roundtrip  read a routine's rungs from an existing .L5X export as graphs (graph_model.rll_graph), write each
             graph back as Logix rung text, and re-read the written file to check that every rung gives the same
             graph again. A rung whose graph does not come back the same is not written; the run stops.

Safety: Rungstone does not write drafts from projects that contain safety content. An export that shows safety
content anywhere is refused whole before any tracing (safety_gate). For the rest, a routine or program the parser
excludes as safety-related and a rung holding a safety instruction are refused, and every name a rung uses that does
not resolve to something positively known to be standard is listed as not established (refuse_safety_io). Nothing
here connects to a controller.

Usage:
  python3 -m rungstone experimental-l5x-rungs roundtrip EXPORT.L5X --routine PROGRAM/ROUTINE --out OUT.L5X
"""

import argparse
import json
import os
import re
import sys
import time
from xml.sax.saxutils import escape, quoteattr

from rungstone.experimental import _scripts  # noqa: F401,E402  (puts the readers on sys.path)
from rungstone.experimental import DRAFT_MARKER, mark, printable, sha256_of, strip_marker  # noqa: E402,F401
from rungstone.experimental._files import refuse_existing  # noqa: E402
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import parse_project as pp  # noqa: E402
import dependency_map as dm  # noqa: E402

NOTICE_BASE = ("UNTESTED DRAFT written by Rungstone (experimental). It has not been imported into Studio 5000 Logix "
               "Designer and nothing in it has been checked by Logix Designer. %s For an engineer to review; the "
               "engineer owns every decision about it.")
NOTICE_COPIED = ("The tag, data type and add-on instruction definitions these rungs use were copied unchanged from the "
                 "source export, tag values included. I/O modules are not in this file, and module I/O tags (names "
                 "such as Local:1:I) are in it only when the source export carried them as tags.")
NOTICE_NO_TAGS = "The tags these rungs use are not in this file; they must already exist in the project."
NOTICE = NOTICE_BASE % NOTICE_NO_TAGS
SEARCH_BUDGET = 200000
MAX_NEST = 4  # branches opened at one point of a rung before its first instruction
MNEMONIC_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CONTACT_TYPES = {"XIC": False, "XIO": True}
COIL_TYPES = {"OTE": None, "OTL": "set", "OTU": "reset"}
LEGACY_KEYWORDS = ("BST", "NXB", "BND", "SOR", "EOR")   # RSLogix 500 rung text, which Logix 5000 does not take


class DraftError(Exception):
    def __str__(self):
        return printable(Exception.__str__(self))   # names come from the export: no terminal escapes


# --------------------------------------------------------------------------
# Graph -> Logix rung text
# --------------------------------------------------------------------------

def instruction_text(n):
    """One instruction of a rung graph as Logix neutral text."""
    kind = n.get("kind")
    if kind == "contact":
        mn = n.get("type") or ("XIO" if n.get("negated") else "XIC")
        if mn not in CONTACT_TYPES or CONTACT_TYPES[mn] != bool(n.get("negated")):
            raise DraftError("contact %s: type %s does not match negated=%s" % (n["id"], mn, bool(n.get("negated"))))
        if not n.get("operand"):
            raise DraftError("contact %s has no operand" % n["id"])
        return "%s(%s)" % (mn, n["operand"])
    if kind == "coil":
        mn = n.get("type") or {None: "OTE", "set": "OTL", "reset": "OTU"}.get(n.get("storage"))
        if mn not in COIL_TYPES or COIL_TYPES[mn] != n.get("storage"):
            raise DraftError("coil %s: type %s does not match storage %s" % (n["id"], mn, n.get("storage")))
        if not n.get("operand"):
            raise DraftError("coil %s has no operand" % n["id"])
        return "%s(%s)" % (mn, n["operand"])
    if kind == "block":
        mn = n.get("type") or ""
        if mn.upper() in LEGACY_KEYWORDS:
            raise DraftError("block %s: %s is an RSLogix 500 branch or rung keyword, not Logix rung text; Logix 5000 "
                             "writes branches as [ , ]" % (n["id"], mn))
        if not MNEMONIC_RE.match(mn):
            raise DraftError("block %s: %r is not an instruction mnemonic" % (n["id"], mn))
        params = n.get("params") or {}
        args = []
        for k in range(1, len(params) + 1):
            if "arg%d" % k not in params:
                raise DraftError("block %s: parameters must be arg1..argN, got %s" % (n["id"], sorted(params)))
            args.append(str(params["arg%d" % k]))
        return "%s(%s)" % (mn, ",".join(args))
    raise DraftError("element %s of kind %s cannot be written as a Logix ladder instruction" % (n.get("id"), kind))


def rung_text(net):
    """Logix rung text whose rll_graph reading gives exactly net's nodes and wires, or DraftError.

    The text is found by a bounded search over the rung grammar (series steps, branches with two or more legs, at
    most one empty leg per branch), placing instruction i<k> only where the wires into it are exactly the current
    power flow, in the order the reader produces. Every candidate is re-read and compared before it is accepted,
    so a rung is never written in a form that reads back differently."""
    nodes = [n for n in net.get("nodes", []) if n["kind"] != "left_rail"]
    rails = [n for n in net.get("nodes", []) if n["kind"] == "left_rail"]
    if len(rails) != 1 or rails[0]["id"] != "rail":
        raise DraftError("rung %s: a rung graph has exactly one left rail with id 'rail'" % net.get("number"))
    if net.get("gaps"):
        raise DraftError("rung %s was not read completely (%s)" % (net.get("number"), "; ".join(net["gaps"])))
    ids = ["i%d" % (k + 1) for k in range(len(nodes))]
    if [n["id"] for n in nodes] != ids:
        raise DraftError("rung %s: instruction ids must be i1..i%d in rung order" % (net.get("number"), len(nodes)))
    texts = [instruction_text(n) for n in nodes]
    preds = dict((i, []) for i in ids)
    for w in net.get("wires", []):
        src, dst = w["from"], w["to"]
        if dst[0] not in preds or src[1] != "out" or dst[1] != "in" or (src[0] != "rail" and src[0] not in preds):
            raise DraftError("rung %s: wire %s -> %s is not a ladder wire" % (net.get("number"), src, dst))
        preds[dst[0]].append(src[0])
    preds = [tuple(preds[i]) for i in ids]
    N = len(ids)
    if N == 0:
        raise DraftError("rung %s has no instructions" % net.get("number"))
    steps = [0]
    memo_seq, memo_branch = {}, {}

    def tick():
        steps[0] += 1
        if steps[0] > SEARCH_BUDGET:
            raise DraftError("rung %s: no rung text found within the search budget" % net.get("number"))

    def seq(k, cur, nest):
        """{(k', cur'): tokens}: every place a series run starting at instruction k with power flow cur can stop,
        with one text for each (what follows depends only on k' and cur'). nest counts branches opened at k
        before any instruction, bounded by MAX_NEST. Insertion order is preference: plainest text first."""
        key = (k, cur, nest)
        if key in memo_seq:
            return memo_seq[key]
        tick()
        res = {}
        # the next instruction (in a series step, or as the first of a branch) needs exactly this power flow
        if k < N and preds[k] == cur:
            for (k2, c2), t in seq(k + 1, (ids[k],), 0).items():
                res.setdefault((k2, c2), [texts[k]] + t)
            if nest < MAX_NEST:
                for (k1, outs, has_empty), t1 in branch(k, cur, nest + 1).items():
                    for (k2, c2), t2 in seq(k1, outs, 0).items():
                        if has_empty and k2 == k1:
                            continue  # an empty leg is only written where something follows the branch
                        res.setdefault((k2, c2), [t1] + t2)
        res.setdefault((k, cur), [])
        memo_seq[key] = res
        return res

    def branch(k0, base, nest):
        """{(k', outs, has_empty_leg): text} for every branch opened at instruction k0 on power flow base: two or
        more legs, at least one instruction, at most one empty leg."""
        key = (k0, base, nest)
        if key in memo_branch:
            return memo_branch[key]
        memo_legs = {}

        def legs(kk, outs, n, empty_used):
            lk = (kk, outs, n, empty_used)
            if lk in memo_legs:
                return memo_legs[lk]
            tick()
            res = {}
            for (k2, c2), t in seq(kk, base, nest).items():
                empty = k2 == kk
                if empty and empty_used:
                    continue
                outs2 = outs + tuple(x for x in c2 if x not in outs)
                e2, n2, leg = empty_used or empty, min(n + 1, 2), " ".join(t)  # real exports: XIC(a) OTE(b) inside a leg
                if n2 >= 2 and k2 > k0:
                    res.setdefault((k2, outs2, e2), [leg])
                for (k3, o3, e3), rest in legs(k2, outs2, n2, e2).items():
                    res.setdefault((k3, o3, e3), [leg] + rest)
            memo_legs[lk] = res
            return res
        out = dict(((k2, o, e), "[" + " ,".join(parts) + " ]") for (k2, o, e), parts in legs(k0, (), 0, False).items())
        memo_branch[key] = out
        return out

    # The reader upper-cases mnemonics; an add-on instruction is written in its own spelling, so compare upper case.
    want = ([dict(n, type=n["type"].upper()) if n.get("kind") == "block" and n.get("type") else n
             for n in net.get("nodes")], net.get("wires"))
    for (k2, _cur), toks in seq(0, ("rail",), 0).items():
        if k2 != N:
            continue
        text = "".join(toks) + ";"
        back = gm.rll_graph(text, net.get("number"))
        if (back.get("nodes"), back.get("wires")) == want and not back.get("gaps"):
            return text
    raise DraftError("rung %s: its graph has no Logix rung text that reads back the same "
                     "(not a series/branch ladder shape)" % net.get("number"))


# --------------------------------------------------------------------------
# Safety
# --------------------------------------------------------------------------

def placeholder_rungs(nets):
    """Numbers of rungs with a ? operand. The manual writes TON(timer,preset,accum) (1756-RM014E p.221) and does not
    describe ?; real Studio 5000 exports write TON(Watchdog_Timer,?,?) (see reports/importable-output.md). Both forms
    are written as given; these rungs are listed so the engineer checks them first."""
    out = []
    for net in nets:
        for n in net.get("nodes", []):
            if any(str(v).strip() == "?" for v in list((n.get("params") or {}).values()) + [n.get("operand")]):
                out.append(net.get("number"))
                break
    return out


def refuse_safety(program, routine, nets):
    ctx = pp.Ctx()
    hit = ctx.name_is_suspected(program, routine)
    if hit:
        raise DraftError("refused: %s suggests a safety function. Rungstone does not write safety-related logic." % hit)
    for net in nets:
        for n in net.get("nodes", []):
            t = (n.get("type") or "").upper()
            if t in pp.ROCKWELL_SAFETY_INSTR:
                raise DraftError("refused: rung %s uses safety instruction %s. Rungstone does not write "
                                 "safety-related logic." % (net.get("number"), t))
            if n.get("kind") == "block" and ctx.name_is_suspected(n.get("type") or ""):
                raise DraftError("refused: rung %s calls %s, whose name suggests a safety function. Rungstone does "
                                 "not write safety-related logic." % (net.get("number"), n.get("type")))
            for v in [n.get("operand")] + list((n.get("params") or {}).values()):
                if v and ctx.name_is_suspected(str(v)):
                    raise DraftError("refused: rung %s names %s, which suggests a safety function. Rungstone does "
                                     "not write safety-related logic." % (net.get("number"), v))


# --------------------------------------------------------------------------
# Rung-level .L5X
# --------------------------------------------------------------------------

def cdata(s):
    return "<![CDATA[%s]]>" % str(s).replace("]]>", "]]]]><![CDATA[>")


# ExportOptions of real Studio 5000 rung exports (v32.02, v33.01, v37.00; links in reports/importable-output.md)
EXPORT_OPTIONS = ("References NoRawData L5KData DecoratedData Context RoutineLabels AliasExtras IOTags NoStringData "
                  "ForceProtectedEncoding AllProjDocTrans")


def l5x_document(controller, program, routine, rungs, software_revision, context=None, notice=None):
    """A rung-level .L5X laid out like a real Studio 5000 rung export: root TargetType="Rung" TargetCount
    ContainsContext="true" (no TargetName); the controller, data types, add-on instructions, tags, program, routine
    and RLLContent are context (Use="Context"), each rung a target (Use="Target"). The routine element carries no
    Type in a rung export. context: raw definitions copied verbatim from the source export, each list in the order
    the manual requires (a definition before anything that uses it, 1756-RM014E pp.78 and 101):
    {"datatypes": [...], "aois": [...], "controller_tags": [...], "program_tags": [...]}.
    rungs: [{"number", "text", "comment"?, "type"?}]."""
    if not re.match(r"^\d+\.\d+$", software_revision or ""):
        raise DraftError("software revision must look like 33.01, got %r" % software_revision)
    c = context or {}
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
           "<!-- %s -->" % (notice or NOTICE).replace("--", "- -"),
           '<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision=%s TargetType="Rung" TargetCount="%d" '
           'ContainsContext="true" ExportDate=%s ExportOptions="%s">'
           % (quoteattr(software_revision), len(rungs), quoteattr(time.strftime("%a %b %d %H:%M:%S %Y")),
              EXPORT_OPTIONS if any(c.values()) else EXPORT_OPTIONS.replace("References ", "")),
           '<Controller Use="Context" Name=%s>' % quoteattr(controller),
           '<DataTypes Use="Context">'] + list(c.get("datatypes") or []) + ['</DataTypes>']
    if c.get("aois"):
        out += ['<AddOnInstructionDefinitions Use="Context">'] + c["aois"] + ['</AddOnInstructionDefinitions>']
    if c.get("controller_tags"):
        out += ['<Tags Use="Context">'] + c["controller_tags"] + ['</Tags>']
    out += ['<Programs Use="Context">', '<Program Use="Context" Name=%s>' % quoteattr(program)]
    if c.get("program_tags"):
        out += ['<Tags Use="Context">'] + c["program_tags"] + ['</Tags>']
    out += ['<Routines Use="Context">',
            '<Routine Use="Context" Name=%s>' % quoteattr(routine),
            '<RLLContent Use="Context">']
    for r in rungs:
        out.append('<Rung Use="Target" Number="%d" Type=%s>' % (int(r["number"]), quoteattr(r.get("type") or "N")))
        # the draft marker, as the comment's own first line, travels with the rung into the project
        out.append("<Comment>\n%s\n</Comment>" % cdata(mark(r.get("comment"))))
        out.append("<Text>\n%s\n</Text>" % cdata(r["text"]))
        out.append("</Rung>")
    out += ["</RLLContent>", "</Routine>", "</Routines>", "</Program>", "</Programs>", "</Controller>",
            "</RSLogix5000Content>", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------
# Referenced definitions, copied verbatim from the source export
# --------------------------------------------------------------------------

# A tag name, with the :slot:type parts of a module I/O tag such as Local:1:I kept.
IDENT_RE = re.compile(r"(?<![.\w#$:])([A-Za-z_]\w*(?::\w+)*)")


def raw_elements(section, tag):
    """{Name: raw text} of every <tag Name=...> element in section, copied byte for byte (CDATA kept). Tag, DataType
    and AddOnInstructionDefinition elements never nest inside themselves, so the first closing tag ends each one."""
    out = {}
    for m in re.finditer(r'<%s\b[^>]*?\bName="([^"]*)"[^>]*?(/?)>' % tag, section):
        if m.group(2):
            out[m.group(1)] = m.group(0)
            continue
        end = section.find("</%s>" % tag, m.end())
        if end < 0:
            raise DraftError("the source export has an unterminated <%s Name=\"%s\">" % (tag, m.group(1)))
        out[m.group(1)] = section[m.start():end + len(tag) + 3]
    return out


def referenced_context(src_text, program, nets):
    """The definitions a real rung export would carry for these rungs: the program and controller tags the rungs name
    (program scope first), their alias targets, the user data types and add-on instructions those tags and
    instructions use, with everything they depend on, in dependency order."""
    pi = src_text.find("<Programs")
    head = src_text if pi < 0 else src_text[:pi]
    pm = re.search(r'<Program\b[^>]*\bName="%s"' % re.escape(program), src_text)
    prog = ""
    if pm:
        prog = src_text[pm.start():src_text.find("</Program>", pm.end())]
        ri = prog.find("<Routines")
        prog = prog if ri < 0 else prog[:ri]
    ctrl_tags, prog_tags = raw_elements(head, "Tag"), raw_elements(prog, "Tag")
    types, aois = raw_elements(head, "DataType"), raw_elements(head, "AddOnInstructionDefinition")
    # Logix names are not case-sensitive: XIC(MOTOR_RUN) uses the tag Motor_Run. Program scope comes first.
    prog_l = dict((k.lower(), k) for k in prog_tags)
    ctrl_l = dict((k.lower(), k) for k in ctrl_tags)
    aoi_l = dict((k.lower(), k) for k in aois)
    names, aoi_calls = operand_names(nets), set()
    for net in nets:
        for n in net.get("nodes", []):
            if n.get("kind") == "block" and (n.get("type") or "").lower() in aoi_l:
                aoi_calls.add(aoi_l[n["type"].lower()])

    def find(x):
        """("program"|"controller", tag name as defined) or None."""
        if x.lower() in prog_l:
            return "program", prog_l[x.lower()]
        if x.lower() in ctrl_l:
            return "controller", ctrl_l[x.lower()]
        return None
    used_p, used_c, todo = [], [], [find(x) for x in sorted(names) if find(x)]
    seen = set()
    while todo:
        scope, t = todo.pop(0)
        if (scope, t) in seen:
            continue
        seen.add((scope, t))
        raw = prog_tags[t] if scope == "program" else ctrl_tags[t]
        (used_p if scope == "program" else used_c).append(t)
        alias = re.search(r'\bAliasFor="([^"]+)"', raw.split(">", 1)[0])
        if alias:
            todo += [find(x) for x in IDENT_RE.findall(alias.group(1))[:1] if find(x)]
    out_types, out_aois, state = [], [], {}

    def need(name):
        """Depth-first: dependencies are appended before the definition that uses them."""
        if name in state or (name not in types and name not in aois):
            return
        state[name] = 1
        raw = types.get(name) or aois.get(name)
        deps = re.findall(r'\bDataType="([^"]+)"', raw) + re.findall(r'<Dependency\b[^>]*\bName="([^"]+)"', raw)
        for d in deps:
            if d != name:
                need(d)
        (out_types if name in types else out_aois).append(name)
    for raw in [prog_tags[t] for t in used_p] + [ctrl_tags[t] for t in used_c]:
        dt = re.search(r'\bDataType="([^"]+)"', raw.split(">", 1)[0])
        if dt:
            need(dt.group(1))
    for n in sorted(aoi_calls):
        need(n)
    ctx = {"datatypes": [types[x] for x in out_types], "aois": [aois[x] for x in out_aois],
           "controller_tags": [ctrl_tags[x] for x in used_c], "program_tags": [prog_tags[x] for x in used_p]}
    for raw in ctx["controller_tags"] + ctx["program_tags"] + ctx["aois"] + ctx["datatypes"]:
        if re.search(r'\bClass="Safety"', raw.split(">", 1)[0]):
            raise DraftError("refused: a referenced definition is safety-class (%s). Rungstone does not write "
                             "safety-related logic." % raw.split(">", 1)[0][:80])
    names_out = {"datatypes": out_types, "aois": out_aois, "controller_tags": used_c, "program_tags": used_p}
    not_names = set(x.lower() for x in re.findall(r'<(?:Routine|Program|Task)\b[^>]*?\bName="([^"]+)"', src_text))
    missing = sorted(x for x in names if not find(x) and x.lower() not in aoi_l and ":" not in x and x.lower() not in
                     set(k.lower() for k in types) and x.lower() not in not_names)
    return ctx, names_out, missing


# Words inside instruction operands that are not tags: Logix expression operators and functions (CPT, CMP, FAL,
# FSC), with the IEC spellings some exports use.
EXPRESSION_WORDS = set(dm.CPT_FUNCS) | {"ATAN", "ASIN", "ACOS", "EXP", "EXPT", "NEG", "TRUE", "FALSE", "ALL", "INC",
                                        "BNOT", "BAND", "BOR", "BXOR"}


# Arguments that name a routine, a label or a system object rather than a tag. JSR's first argument is the routine;
# the rest (the input count, then input and return parameters) are operands.
NON_TAG_ARGS = {"JSR": [0], "JMP": [0], "LBL": [0], "GSV": [0, 1, 2], "SSV": [0, 1, 2], "TND": "all",
                "EVENT": [0]}   # EVENT's argument is a task name


def operand_names(nets):
    """Every name the rungs use as a tag, a module I/O tag or a member path's root: not the arguments that name a
    routine, a label or a system object class (JSR, JMP, LBL, GSV, SSV), and not expression operators."""
    names = set()
    for net in nets:
        for n in net.get("nodes", []):
            skip = NON_TAG_ARGS.get((n.get("type") or "").upper(), [])
            params = n.get("params") or {}
            vals = [n.get("operand")]
            for k in range(1, len(params) + 1):
                if skip != "all" and (k - 1) not in skip:
                    vals.append(params.get("arg%d" % k))
            for v in vals:
                names.update(x for x in IDENT_RE.findall(str(v or "")) if x.upper() not in EXPRESSION_WORDS)
    return names


# --------------------------------------------------------------------------
# Module I/O references: safety I/O modules
# --------------------------------------------------------------------------

SAFETY_GATE = ("refused: Rungstone does not write drafts from projects that contain safety content; this export contains: %s. "
               "Nothing was written.")
# Studio 5000 writes safety instructions in upper case; a generated file may not
SAFETY_INSTR_ANY_CASE_RE = re.compile(pp.ROCKWELL_SAFETY_RE.pattern, re.I)
SAFETY_INFO_CONTROLLER = ("SafetyLevel", "SafetyLocked", "SignatureRunModeProtect", "ConfigureSafetyIOAlways")


def safety_gate(src_text, pr):
    """Refuse the whole export, before any tracing, if it shows safety content anywhere: a safety controller type,
    a safety task, program, routine, tag, data type or add-on instruction (Class="Safety"), a safety signature or
    a safety controller's settings, a safety module or catalog (also as a module tag's data type), SafetyEnabled,
    a safety partner, a safety instruction in any logic, or anything the reader excludes as vendor-flagged safety."""
    root = pp.safe_xml.fromstring(src_text.encode("utf-8"))
    found = []
    for el in root.iter():
        a = el.attrib
        tag = el.tag if isinstance(el.tag, str) else ""
        where = ("%s %s" % (tag, a["Name"])) if a.get("Name") else tag
        if (a.get("Class") or "").lower() == "safety":
            found.append("%s is safety-class (Class=\"%s\")" % (where, a["Class"]))
        if (a.get("SafetyEnabled") or "").strip().lower() == "true":
            found.append("%s has SafetyEnabled=\"%s\"" % (where, a["SafetyEnabled"]))
        if tag == "SafetyTagMap":
            found.append("a safety tag map (SafetyTagMap)")
        for k in ("ProcessorType", "CatalogNumber"):
            m = pp.SAFETY_MODULE_RE.search(a.get(k, ""))
            if m:
                found.append("%s has the safety %s %s" % (where, "controller type" if k == "ProcessorType"
                                                           else "catalog number", a[k]))
        dt = a.get("DataType", "")
        if dt.startswith("AB:") and pp.SAFETY_MODULE_RE.search(dt.replace("_", "-")):
            found.append("%s has the safety module data type %s" % (where, dt))
        if tag == "SafetyInfo":
            if any(k in a for k in SAFETY_INFO_CONTROLLER):
                found.append("a safety controller's settings (SafetyInfo %s)" % ", ".join(
                    "%s=%s" % (k, a[k]) for k in SAFETY_INFO_CONTROLLER if k in a))
            if re.search(r"[1-9A-Fa-f]", a.get("SafetySignature", "").replace("16#", "")):
                found.append("a safety signature (%s)" % a["SafetySignature"])
        if tag in ("Text", "Line") and el.text:
            m = SAFETY_INSTR_ANY_CASE_RE.search(el.text)
            if m:
                found.append("the safety instruction %s in its logic" % m.group(1))
    for e in pr.get("excluded_safety", []):
        if e.get("confidence") == "vendor-flagged":
            found.append("%s %s (%s)" % (e.get("kind"), e.get("name"), e.get("reason")))
    if found:
        seen = []
        for f in found:
            if f not in seen:
                seen.append(f)
        raise DraftError(SAFETY_GATE % "; ".join(seen[:6] + (["and %d more" % (len(seen) - 6)] if len(seen) > 6 else [])))


def source_modules(src_text):
    """[{name, parent, port, slot, catalog, use, safety (reason or None)}] of the source export's Modules section,
    or None when the export has none (rung and routine exports may carry none)."""
    if src_text is None or not re.search(r"<Modules\b", src_text):
        return None
    root = pp.safe_xml.fromstring(src_text.encode("utf-8"))
    out = []
    for m in root.iter("Module"):
        a = m.attrib
        ports = [p.attrib for p in m.iter("Port") if p.attrib.get("Address")]
        up = next((p for p in ports if p.get("Upstream") == "true"), ports[0] if ports else {})
        raw = pp.safe_xml.tostring(m)
        why = None
        if pp.SAFETY_MODULE_RE.search(a.get("CatalogNumber", "")):
            why = "safety I/O module (catalog %s)" % a.get("CatalogNumber")
        elif (a.get("SafetyEnabled") or "").strip().lower() == "true":
            why = "safety-enabled module (SafetyEnabled=\"true\")"
        elif (a.get("Class") or "").lower() == "safety":
            why = "safety-class module (Class=\"Safety\")"
        elif pp.SAFETY_MODULE_RE.search(raw.replace("_", "-")):
            why = "its definition names safety I/O (%s)" % pp.SAFETY_MODULE_RE.search(raw.replace("_", "-")).group(0)
        out.append({"name": a.get("Name") or "", "parent": a.get("ParentModule") or "",
                    "port": a.get("ParentModPortId"), "slot": up.get("Address"), "catalog": a.get("CatalogNumber"),
                    "use": a.get("Use"), "safety": why})
    return out


PROG_REF_RE = re.compile(r"\\([A-Za-z_]\w*)\.([A-Za-z_]\w*)")   # \Program.Tag: another program's tag or parameter
PARAM_USAGES = ("Input", "Output", "InOut", "Public")
STATUS_FLAGS = ("FS", "N", "Z", "V", "C", "MINOR")   # S:FS and the like: controller status flags, not a module S
# Known standard catalog numbers: positive evidence, incomplete by design. Families: Rockwell's ControlLogix (1756),
# POINT I/O (1734), CompactLogix 1769, FLEX I/O (1794), Compact 5000 I/O (5069), FLEX 5000 I/O (5094), 5032,
# ArmorBlock (1732E), ArmorPOINT (1738), 1719 Ex I/O, Stratix (1783), CompactLogix 1768: the families seen in the real
# exports Rungstone was checked against. In Rockwell's catalog numbering the safety form of a part carries an S in the
# suffix, after the number (1734-IB8S, 1756-L73SXT, 1768-L43S, 5069-L330ERMS2), and the GuardLogix partners are
# 1756-LSP, L7SP and L8SP. So a catalog counts as known standard only when it is in one of these families, is not
# matched by the safety pattern, has no S after its first digit and, for a controller (body starting with L), no S
# at all. Anything else, including drives, third-party modules, 1715 redundant I/O (sold for SIL-rated systems) and
# any family not listed, is not established.
STANDARD_FAMILIES = ("1756", "1734", "1769", "1794", "5069", "5094", "5032", "1732E", "1738", "1719", "1783", "1768")


def known_standard_catalog(catalog):
    c = re.sub(r"/[A-Z]$", "", (catalog or "").strip().upper())   # a series letter, 1756-IB16/A
    m = re.match(r"^(\d{4}E?)-([A-Z0-9]+)$", c)
    if not m or m.group(1) not in STANDARD_FAMILIES or pp.SAFETY_MODULE_RE.search(c):
        return False
    body = m.group(2)
    if body.startswith("L") and "S" in body:
        return False
    d = re.search(r"\d", body)
    if not d:
        return "S" not in body   # no number to place the suffix after (1734-SSI, 1756-HSC): any S is not known
    return "S" not in body[d.start():]


SUBROUTINE_ARGS = ("SBR", "RET")


def status_flag(ref):
    p = ref.split(":")
    return len(p) == 2 and p[0].upper() == "S" and p[1].upper() in STATUS_FLAGS


def endpoint(text, scope):
    """(program or None, root name) of a tag reference: \Prog.Tag.member -> (Prog, Tag); Tag.member, Name:I.x or
    Local:3:I.Data[2] -> (scope, root)."""
    text = (text or "").strip()
    m = PROG_REF_RE.match(text)
    if m:
        return m.group(1), m.group(2)
    roots = IDENT_RE.findall(text)
    return (scope, roots[0]) if roots else None


class SourceIndex(object):
    """What the source export says about tags, program parameters and modules, read with the XML parser."""

    def __init__(self, src_text):
        root = pp.safe_xml.fromstring(src_text.encode("utf-8"))
        ctrl = root.find("Controller")
        self.ctrl = {}
        self.progs = {}
        self.conns = []
        if ctrl is not None:
            self.ctrl = dict((t.attrib.get("Name", "").lower(), t) for t in ctrl.findall("Tags/Tag"))
            for p in ctrl.findall("Programs/Program"):
                self.progs[p.attrib.get("Name", "").lower()] = dict((t.attrib.get("Name", "").lower(), t)
                                                                    for t in p.findall("Tags/Tag"))
            # Studio 5000 writes ParameterConnections under the Controller; a program may hold its own. An endpoint
            # without \Program. is a controller-scope name.
            for c in ctrl.iter("ParameterConnection"):
                self.conns.append((endpoint(c.attrib.get("EndPoint1"), None), endpoint(c.attrib.get("EndPoint2"), None)))
        self.modules = source_modules(src_text)
        # source-protected add-on instructions and routines not marked standard: their logic is not visible
        self.protected = set(e.attrib.get("Name", "").lower() for e in root.iter("EncodedData")
                             if (e.attrib.get("Class") or "").lower() != "standard")
        # what each visible add-on instruction's own logic calls, to find protected content nested inside it
        self.names = dict((e.attrib.get("Name", "").lower(), e.attrib.get("Name", ""))
                          for e in root.iter() if e.tag in ("EncodedData", "AddOnInstructionDefinition"))
        self.aoi_calls = {}
        for d in root.iter("AddOnInstructionDefinition"):
            text = " ".join(x.text or "" for x in d.iter() if x.tag in ("Text", "Line"))
            self.aoi_calls[d.attrib.get("Name", "").lower()] = set(
                c.lower() for c in re.findall(r"([A-Za-z_]\w*)\s*\(", text))

    def protected_path(self, name, seen=()):
        """[name, ..., protected name] when NAME is protected content not marked standard or a visible add-on
        instruction whose logic calls one, at any depth; else None."""
        k = name.lower()
        if k in self.protected:
            return [self.names.get(k, name)]
        if k in seen or k not in self.aoi_calls:
            return None
        for c in sorted(self.aoi_calls[k]):
            p = self.protected_path(c, seen + (k,))
            if p:
                return [self.names.get(k, name)] + p
        return None

    def tag(self, scope, name):
        """(scope the tag is defined in, element) or (None, None); program scope first, as Logix resolves names."""
        if scope and name.lower() in self.progs.get(scope.lower(), {}):
            return scope, self.progs[scope.lower()][name.lower()]
        if name.lower() in self.ctrl:
            return None, self.ctrl[name.lower()]
        return None, None

    def connected(self, scope, name):
        key = ((scope or "").lower(), name.lower())
        out = []
        for a, b in self.conns:
            for x, y in ((a, b), (b, a)):
                if x and y and x[0] and (x[0].lower(), x[1].lower()) == key:
                    out.append(y)
        return out


def module_hits(modules, ref):
    """(label, [modules]) for a module reference: Name:I... by name, Parent:slot:I... by parent and slot, or a bare
    module name (IOT, GSV/SSV of the Module class, a message path)."""
    parts = ref.split(":")
    if len(parts) > 2 and parts[1].isdigit():
        return "slot %s of %s" % (parts[1], parts[0]), [
            m for m in modules or [] if m["parent"].lower() == parts[0].lower() and m["slot"] == parts[1]
            and m["name"].lower() != parts[0].lower()]
    return parts[0], [m for m in modules or [] if m["name"].lower() == parts[0].lower()]


def io_seeds(nets):
    """(scope, name, subroutine?) for every name in the rungs: tag and module-tag names, \Program.Tag references,
    the module named by GSV/SSV of the Module class; SBR and RET operands are marked."""
    seeds = []
    for net in nets:
        for n in net.get("nodes", []):
            t = (n.get("type") or "").upper()
            params = n.get("params") or {}
            for x in sorted(operand_names([{"nodes": [n]}])):
                seeds.append((None, x, t in SUBROUTINE_ARGS))
            for v in [n.get("operand")] + list(params.values()):
                seeds += [(m.group(1), m.group(2), False) for m in PROG_REF_RE.finditer(str(v or ""))]
            if t in ("GSV", "SSV") and str(params.get("arg1", "")).lower() == "module":
                seeds.append(("#module", str(params.get("arg2", "")), False))
    return seeds


SAFETY_CHECK = ("Safety I/O check: Rungstone does not write drafts from exports that show safety content anywhere (a "
                "safety controller, task, program, routine, tag, data type or add-on instruction, a safety signature or "
                "tag map, a safety module, catalog or partner, SafetyEnabled, a safety instruction, in any letter case). "
                "For the rest, a name a rung uses is listed under \"Not "
                "established\" unless it resolves, in this export, to a tag of standard class or to the I/O of a module "
                "whose catalog number Rungstone positively recognises as a standard part (protected content not marked "
                "standard is listed when a rung uses it: an instance, a call, a JSR into it, or a visible add-on "
                "instruction that calls it), following aliases, program "
                "parameter connections, other programs' tags, message paths and axis-to-drive links. That list is "
                "short and incomplete by design: Rockwell families seen in real exports, with every catalog that has an "
                "S in the safety position left out, so any other part is listed. This is a reading of what the export "
                "says. It does not follow data that reaches a tag through other logic, another controller, or anything "
                "the export does not describe, so a routine with nothing listed has not been shown to be free of safety "
                "data; the engineer decides.")


def refuse_safety_io(src_text, nets, program=None):
    """Second line, behind safety_gate: follow every name the rungs use (module I/O tags, aliases, program parameters
    and their connections, other programs' tags, JSR parameters, consumed and produced tags, message paths hop by
    hop, axis-to-drive links, modules named by IOT or GSV/SSV). Refuse the rungs if a path reaches a safety module;
    return [{"reference", "why"}] for every name that does not resolve to something positively known to be
    standard: a tag of standard class, or the I/O of a module whose catalog is a known standard one."""
    idx = SourceIndex(src_text) if src_text is not None else None
    modules = idx.modules if idx else None
    notes = {}

    def note(origin, why):
        notes.setdefault(origin, why)

    def module_ok(ref, origin, route):
        """None when ref is the I/O of a known standard module; else why not. Refuses a safety module."""
        label, hits = module_hits(modules, ref)
        for m in hits:
            if m["safety"]:
                raise DraftError("refused: the rungs use %s%s, which reaches module %s (%s). Rungstone does not write "
                                 "logic that reads or writes safety I/O." % (origin, route, label, m["safety"]))
        if not hits:
            if modules is None:
                return "the source export has no Modules section, so module %s is not described in it" % label
            parts = ref.split(":")
            if label.startswith("slot ") and any(m["name"].lower() == parts[0].lower() for m in modules):
                return "the source export does not say which module is in slot %s of %s" % (parts[1], parts[0])
            if label.startswith("slot "):
                return "the source export's Modules section has no module %s (the rungs use its slot %s)" % (
                    parts[0], parts[1])
            return "the source export's Modules section has no module %s" % label
        m = hits[0]
        if not m["catalog"]:
            return "module %s is listed in the export only by name (Use=\"Reference\"), with no catalog number" % label
        if not known_standard_catalog(m["catalog"]):
            return "module %s has catalog %s, which is not one Rungstone recognises as a standard part" % (label, m["catalog"])
        return None

    def path_ok(path, origin, route):
        """Walk a message path hop by hop: Module, port, address, port, address ... Each module reached must be a
        known standard one; a hop that leaves the modules the export describes is not established."""
        hops = [h.strip() for h in path.split(",")]
        if hops == ["THIS"]:
            return None   # the controller itself
        if not hops[0] or hops[0].isdigit():
            cur, rest = "Local", hops   # a path that starts with a port starts at the controller
        else:
            cur, rest = hops[0], hops[1:]
        why = module_ok(cur, origin, route)
        if why:
            return why
        for k in range(0, len(rest) - 1, 2):
            port, addr = rest[k], rest[k + 1]
            nxt = [m for m in modules or [] if m["parent"].lower() == cur.lower() and m["port"] == port
                   and (m["slot"] or "").lower() == addr.lower() and m["name"].lower() != cur.lower()]
            if not nxt:
                return ("message path %r leaves the modules the export describes at port %s, address %s of %s"
                        % (path, port, addr, cur))
            cur = nxt[0]["name"]
            why = module_ok(cur, origin, route)
            if why:
                return why
        return None

    def resolve(scope, ref, origin, chain, depth, seen=frozenset()):
        """None when established; else why not. Raises DraftError on a safety module."""
        route = "" if not chain else " (%s)" % ", ".join(chain)
        if depth > 40:
            return "the chain of aliases and connections from %s is too long to follow" % origin
        if scope == "#module":
            if idx is None:
                return "no source export describes module %s" % ref
            return module_ok(ref, origin, route)
        if status_flag(ref):
            return None
        if idx is None:
            return "there is no source export to resolve it in (new rungs)"
        tscope, el = idx.tag(scope, ref)
        if ":" in ref:
            why = module_ok(ref, origin, route)
            if why and el is not None and el.attrib.get("DataType", "").startswith("AB:"):
                why += "; the export holds its tag %s but not the module" % ref
            return why
        if el is None:
            label, hits = module_hits(modules, ref)
            if hits:
                return module_ok(ref, origin, route)
            return "%s is not defined in this export" % ref
        a = el.attrib
        name = a.get("Name", ref)
        if (a.get("Class") or "Standard").lower() != "standard":
            return "%s has class %s" % (name, a.get("Class"))
        alias = a.get("AliasFor")
        if alias:
            e = endpoint(alias, tscope)
            if not e:
                return "%s is an alias for %s, which does not name a tag" % (name, alias)
            why = resolve(e[0], e[1], origin, chain + ["%s is an alias for %s" % (name, alias)], depth + 1, seen)
            if why:
                return "%s is an alias for %s: %s" % (name, alias, why)
        if tscope and a.get("Usage") in PARAM_USAGES:
            ends = idx.connected(tscope, name)
            if not ends and a.get("Usage") != "Public" and not alias:
                return ("%s is a program %s parameter, and this export holds no connection for it"
                        % (name, a.get("Usage").lower()))
            here = ((tscope or "").lower(), name.lower())
            for e in ends:
                if ((e[0] or "").lower(), e[1].lower()) in seen | {here}:
                    continue   # a connection is read from both ends; do not walk back the way we came
                shown = ("\\%s.%s" % e) if e[0] else e[1]
                why = resolve(e[0], e[1], origin, chain + ["%s is connected to %s" % (name, shown)], depth + 1,
                              seen | {here})
                if why:
                    return "%s is connected to %s: %s" % (name, shown, why)
        if a.get("TagType") == "Consumed":
            info = el.find("ConsumeInfo")
            producer = info.attrib.get("Producer", "") if info is not None else ""
            if producer:
                label, hits = module_hits(modules, producer)
                if any(m["safety"] for m in hits):
                    return "%s is consumed from %s, a safety controller (%s)" % (name, producer, hits[0]["catalog"])
            return "%s is consumed from %s: its data comes from another controller" % (
                name, producer or "a producer the export does not name")
        if a.get("TagType") == "Produced":
            return "%s is a produced tag: other controllers, which this export does not describe, consume it" % name
        dt = a.get("DataType", "").upper()
        if dt.lower() in idx.protected:
            return ("%s is an instance of %s, which is source-protected (EncodedData) and not marked "
                    "Class=\"Standard\": its logic is not visible in this export" % (name, a.get("DataType")))
        if dt == "MESSAGE":
            mp = el.find(".//MessageParameters")
            path = (mp.attrib.get("ConnectionPath") or mp.attrib.get("Path") or "") if mp is not None else ""
            if not path.strip():
                return "message %s has no path in this export" % name
            why = path_ok(path, origin, route + " (message path %s)" % path)
            if why:
                return "message %s: %s" % (name, why)
        if dt.startswith("AXIS_") and dt != "AXIS_VIRTUAL":
            ap = el.find(".//AxisParameters")
            mm = (ap.attrib.get("MotionModule") if ap is not None else None) or a.get("MotionModule") or ""
            if not mm or mm == "<NA>":
                return "axis %s names no drive in this export" % name
            why = module_ok(mm.split(":")[0], origin, route + " (axis %s on %s)" % (name, mm))
            if why:
                return "axis %s runs on %s: %s" % (name, mm, why)
        return None

    for net in nets:
        for n in net.get("nodes", []):
            t = n.get("type") or ""
            if idx is None:
                continue
            if t.upper() == "JSR":
                r = str((n.get("params") or {}).get("arg1") or "")
                if r.lower() in idx.protected:
                    note(r, "routine %s is source-protected (EncodedData) and not marked Class=\"Standard\": its "
                            "logic is not visible in this export" % r)
                continue
            path = idx.protected_path(t)
            if path and len(path) == 1:
                note(path[0], "add-on instruction %s is source-protected (EncodedData) and not marked "
                              "Class=\"Standard\": its logic is not visible in this export" % path[0])
            elif path:
                note(path[0], "add-on instruction %s calls %s, which is source-protected (EncodedData) and not "
                              "marked Class=\"Standard\": its logic is not visible in this export"
                     % (path[0], " -> ".join(path[1:])))
    for scope, ref, sub in io_seeds(nets):
        origin = ref if scope in (None, "#module") else "\\%s.%s" % (scope, ref)
        if origin in notes:
            continue
        why = resolve(program if scope is None else scope, ref, origin, [], 0)
        if sub and not why:
            why = ("%s is a subroutine parameter (SBR/RET): what the routine's callers pass in or take back is not "
                   "followed" % ref)
        if why:
            note(origin, why)
    return [{"reference": k, "why": v} for k, v in sorted(notes.items())]


def refuse_copied_safety(pr, ctx, names):
    """Nothing Rungstone's reader excludes as safety-related, and nothing that looks safety-related, is copied into
    a draft: not an add-on instruction, a data type, a tag, nor anything inside one of them."""
    c = pp.Ctx()
    excluded = set()
    for e in pr.get("excluded_safety", []):
        n = str(e.get("name") or "")
        excluded.add(n.lower())
        m = re.match(r"^AOI:([^/]+)/", n)   # a safety instruction in an AOI's own logic excludes that routine
        if m:
            excluded.add(m.group(1).lower())
    flagged = set(str(t.get("name") or "").split(":")[-1].lower() for t in pr.get("tags", []) if t.get("safety"))
    for kind, label in (("aois", "add-on instruction"), ("datatypes", "data type"),
                        ("controller_tags", "controller tag"), ("program_tags", "program tag")):
        for name, raw in zip(names[kind], ctx[kind]):
            why = None
            if name.lower() in excluded:
                why = "Rungstone's reader excludes it as safety-related"
            elif kind.endswith("tags") and name.lower() in flagged:
                why = "Rungstone's reader marks it as safety-related"
            elif c.name_is_suspected(name):
                why = "its name suggests a safety function"
            elif re.search(r'\bClass="Safety"', raw):
                why = "it is safety-class (Class=\"Safety\")"
            elif pp.ROCKWELL_SAFETY_RE.search(raw):
                why = "it holds safety instruction %s" % pp.ROCKWELL_SAFETY_RE.search(raw).group(1)
            elif pp.SAFETY_MODULE_RE.search(raw.replace("_", "-")):
                why = "it belongs to safety I/O (%s)" % pp.SAFETY_MODULE_RE.search(raw.replace("_", "-")).group(0)
            if why:
                raise DraftError("refused: the rungs use %s %s, and %s. Rungstone does not write or copy "
                                 "safety-related logic." % (label, name, why))


def aoi_cased(src_text, nets):
    """Copies of nets whose add-on instruction calls carry the definition's own spelling (aoi_Test, not AOI_TEST), as
    real exports write them. The reader upper-cases every mnemonic, so the graphs read back the same either way."""
    spell = dict((x.upper(), x) for x in re.findall(r'<AddOnInstructionDefinition\b[^>]*?\bName="([^"]+)"', src_text))
    out = []
    for net in nets:
        nodes = []
        for n in net.get("nodes", []):
            if n.get("kind") == "block" and (n.get("type") or "").upper() in spell:
                n = dict(n, type=spell[n["type"].upper()])
            nodes.append(n)
        out.append(dict(net, nodes=nodes))
    return out


def new_output(path, inputs):
    why = refuse_existing(path, inputs)
    if why:
        raise DraftError(why)
    out = os.path.abspath(path)
    if not out.lower().endswith(".l5x"):
        raise DraftError("the output file name must end in .L5X")
    return out


def write_new(path, text):
    """Write a new file (never an existing one) with a UTF-8 byte order mark, as Studio 5000 exports have, and the
    line endings already in text."""
    with open(path, "x", encoding="utf-8-sig", newline="") as f:
        f.write(text)


def reread(path, program, routine):
    """The rung graphs and rung entries of PROGRAM/ROUTINE in a written file, read the way any export is read."""
    pr = pp.parse_file(path, pp.Ctx())
    # Last line of defence, whatever path a definition took into the draft: the written file, read the way any
    # export is read, may hold nothing the reader excludes or marks as safety-related.
    flagged = [str(e.get("name")) for e in pr.get("excluded_safety", [])] + \
        [str(t.get("name")) for t in pr.get("tags", []) if t.get("safety")]
    if flagged:
        raise DraftError("refused, nothing written: the draft would hold content Rungstone's reader treats as "
                         "safety-related (%s). Rungstone does not write safety-related logic." % ", ".join(flagged[:5]))
    rid = "%s/%s" % (program, routine)
    r = next((x for x in pr.get("routines", []) if x.get("id") == rid), None)
    if r is None:
        raise DraftError("the written file does not read back routine %s" % rid)
    return r


def unmark(back):
    """Strip the draft marker from every rung comment read back, in place; a difference for each rung without it."""
    diffs = []
    for x in back.get("rungs", []):
        c = x.get("comment")
        if c != DRAFT_MARKER and not (c or "").startswith(DRAFT_MARKER + "\n"):
            diffs.append("rung %s reads back without the draft marker" % x.get("number"))
        x["comment"] = strip_marker(c)
        if x["comment"] is None:
            x.pop("comment")
    return diffs


def compare(want, got):
    """[] when every rung graph matches, else a list of differences."""
    diffs = []
    if len(want) != len(got):
        diffs.append("%d rungs written, %d read back" % (len(want), len(got)))
    for a, b in zip(want, got):
        if a != b:
            diffs.append("rung %s reads back differently" % a.get("number"))
    return diffs


# --------------------------------------------------------------------------
# Modes
# --------------------------------------------------------------------------

def roundtrip(src, routine_id, out):
    given, out = out, new_output(out, [src])
    if "/" not in routine_id:
        raise DraftError("--routine takes PROGRAM/ROUTINE")
    program, routine = routine_id.split("/", 1)
    pr = pp.parse_file(src, pp.Ctx())
    if pr.get("format") != "rockwell-l5x":
        raise DraftError("%s is not a Rockwell .L5X export (read as %s)" % (src, pr.get("format")))
    with open(src, encoding="utf-8-sig", errors="replace") as f:
        safety_gate(f.read(), pr)   # before any tracing: an export with safety content anywhere is not drafted from
    for e in pr.get("excluded_safety", []):
        name = str(e.get("name") or "")
        if name in (routine_id, program) or name.startswith(routine_id + " "):
            raise DraftError("refused: %s is excluded as safety-related (%s). Rungstone does not write "
                             "safety-related logic." % (name, e.get("reason")))
    if routine_id.startswith("AOI:"):
        raise DraftError("%s is the logic of an add-on instruction; a rung-level draft cannot carry it back into the "
                         "add-on instruction (its parameters and local tags are not program tags), so it is not "
                         "written" % routine_id)
    r = next((x for x in pr.get("routines", []) if x.get("id") == routine_id), None)
    if r is None:
        raise DraftError("routine %s not found in %s" % (routine_id, src))
    if r.get("language") != "RLL" or not r.get("rungs"):
        raise DraftError("routine %s is not a ladder (RLL) routine with rungs" % routine_id)
    if r.get("protected"):
        raise DraftError("routine %s is source-protected" % routine_id)
    if localized_comments(src, program, routine):
        raise DraftError("routine %s has rung comments in several languages (LocalizedComment); this experiment "
                         "writes one comment per rung and would merge them, so it is not written" % routine_id)
    nets = []
    for x in r["rungs"]:
        if x.get("withheld"):
            raise DraftError("refused: rung %s of %s holds safety logic" % (x.get("number"), routine_id))
        if x.get("type"):
            raise DraftError("rung %s of %s is marked Type=%s (an online edit in progress); only finished rungs "
                             "(Type N) are written" % (x.get("number"), routine_id, x["type"]))
        # the reader takes RSLogix 500 keyword branches (BST NXB BND) as branches; this writer only writes the
        # bracket form, so a rung written that way would not come back as the export holds it
        bare = x.get("text") or ""
        while re.search(r"\([^()]*\)", bare):          # operands out, so a tag named BST is not a keyword
            bare = re.sub(r"\([^()]*\)", "", bare)
        legacy = [t for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", bare) if t.upper() in LEGACY_KEYWORDS]
        if legacy:
            raise DraftError("rung %s of %s: %s is an RSLogix 500 branch or rung keyword, not Logix rung text; Logix "
                             "5000 writes branches as [ , ], so the rung is not written" % (
                                 x.get("number"), routine_id, legacy[0]))
        nets.append(gm.rll_graph(x.get("text") or "", x.get("number"), comment=x.get("comment")))
    refuse_safety(program, routine, nets)
    with open(src, encoding="utf-8-sig", errors="replace") as f:
        src_text = f.read()
    with open(src, "rb") as f:
        crlf = b"\r\n" in f.read(4000)
    cased = aoi_cased(src_text, nets)
    rungs = []
    for x, net in zip(r["rungs"], cased):
        if DRAFT_MARKER in (x.get("comment") or ""):
            raise DraftError("rung %s of %s already holds Rungstone's draft marker in its comment; remove the marker "
                             "line from the source first, so that the draft's marker cannot be confused with the "
                             "export's own comment" % (x.get("number"), routine_id))
        rungs.append({"number": x["number"], "text": rung_text(net), "comment": x.get("comment")})
    sw = re.search(r'SoftwareRevision="([^"]+)"', src_text[:4000])
    ctx, ctx_names, missing = referenced_context(src_text, program, cased)
    refuse_copied_safety(pr, ctx, ctx_names)
    unsure = refuse_safety_io(src_text, cased, program)
    doc = l5x_document((pr.get("controller") or {}).get("name") or "Controller", program, routine, rungs,
                       sw.group(1) if sw else "", ctx, NOTICE_BASE % NOTICE_COPIED)
    if crlf:  # keep the source export's line endings, so copied definitions stay byte for byte the same
        doc = doc.replace("\n", "\r\n")
    back = reread_text(doc, out, program, routine)
    diffs = unmark(back)
    diffs += compare(nets, gd.routine_graphs(back))
    if [x.get("type") for x in r["rungs"]] != [x.get("type") for x in back.get("rungs", [])]:
        diffs.append("rung types read back differently")
    got = context_names(out, doc)
    if got != ctx_names:
        diffs.append("the copied definitions read back as %s, not %s" % (got, ctx_names))
    if diffs:
        raise DraftError("round trip failed, nothing written: " + "; ".join(diffs))
    write_new(out, doc)
    digest = sha256_of(out)
    same_text = sum(1 for x, y in zip(r["rungs"], rungs) if re.sub(r"\s+", "", x.get("text") or "") == re.sub(r"\s+", "", y["text"]))
    return {"mode": "roundtrip", "written": given, "routine": routine_id, "rungs": len(rungs),
            "graphs_identical": True, "text_identical_ignoring_spaces": same_text,
            "rungs_with_placeholder_operands": placeholder_rungs(nets), "context": ctx_names,
            "tags_not_in_source": missing, "not_established": unsure, "safety_check": SAFETY_CHECK, "draft_marker": DRAFT_MARKER, "sha256": digest,
            "notice": NOTICE_BASE % NOTICE_COPIED}


def localized_comments(src, program, routine):
    """True when a rung of PROGRAM/ROUTINE in the export carries LocalizedComment elements."""
    with open(src, "rb") as f:
        root = pp.safe_xml.fromstring(f.read())
    for p in root.iter("Program"):
        if p.attrib.get("Name") != program:
            continue
        for r in p.iter("Routine"):
            if r.attrib.get("Name") == routine and any(True for _ in r.iter("LocalizedComment")):
                return True
    return False


def context_names(out, doc):
    """The names of the definitions in a written document, read with the XML parser (not the regexes that copied
    them), so a copy that cut an element short or swallowed its neighbour shows up as a difference."""
    root = pp.safe_xml.fromstring(doc)
    ctrl = root.find("Controller")
    prog = ctrl.find("Programs/Program")

    def names(el, path):
        return [x.attrib.get("Name") for x in el.findall(path)] if el is not None else []
    return {"datatypes": names(ctrl, "DataTypes/DataType"), "aois": names(ctrl, "AddOnInstructionDefinitions/AddOnInstructionDefinition"),
            "controller_tags": names(ctrl, "Tags/Tag"), "program_tags": names(prog, "Tags/Tag")}


def reread_text(doc, out, program, routine):
    """Read a document back through parse_project before anything is written, via a temporary file beside OUT."""
    tmp = out + ".rungstone-check.tmp"
    if os.path.lexists(tmp):
        raise DraftError("%s exists; remove it first" % tmp)
    try:
        write_new(tmp, doc)
        return reread(tmp, program, routine)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rungstone experimental-l5x-rungs roundtrip",
                                 description="Read a routine's rungs from an .L5X export and write them back as a "
                                             "rung-level draft.")
    ap.add_argument("export")
    ap.add_argument("--routine", required=True, help="PROGRAM/ROUTINE")
    ap.add_argument("--out", required=True, help="new .L5X file (never overwritten)")
    args = ap.parse_args(argv)
    try:
        res = roundtrip(args.export, args.routine, args.out)
    except DraftError as e:
        sys.stderr.write("experimental-l5x-rungs: %s\n" % e)
        sys.exit(3)
    print(json.dumps(res))
    return res


if __name__ == "__main__":
    main()
