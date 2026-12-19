"""
l5x_rung_draft.py - EXPERIMENTAL: write Logix ladder rungs as a rung-level .L5X draft for an engineer to review.

Every file this writes is an untested draft. It has not been imported into Studio 5000 Logix Designer and the rung
text has not been checked by Logix Designer. A round trip carries the tag, data type and add-on instruction
definitions the rungs use, copied unchanged from the export, as real rung exports do; new rungs carry none, so their
tags must already exist in the project the engineer imports into. The engineer owns every decision about it.

Two modes, both writing one new file the user names (an existing file is never overwritten, and the input is
only read):

  roundtrip  read a routine's rungs from an existing .L5X export as graphs (graph_model.rll_graph), write each
             graph back as Logix rung text, and re-read the written file to check that every rung gives the same
             graph again. A rung whose graph does not come back the same is not written; the run stops.
  new        write rungs from a graph model (rungstone/graph@1 RLL networks in a JSON file: left_rail, contact,
             coil and block nodes and their wires) into a rung-level .L5X for a named program and routine.

Safety: a routine or program the parser excludes as safety-related, a rung holding a safety instruction, or a
model whose names or instructions suggest a safety function is refused, as everywhere in Rungstone. Nothing here
connects to a controller.

Usage:
  python3 l5x_rung_draft.py roundtrip EXPORT.L5X --routine PROGRAM/ROUTINE -o OUT.L5X
  python3 l5x_rung_draft.py new MODEL.json --program NAME --routine NAME --software-revision 33.01 -o OUT.L5X
"""

import argparse
import json
import os
import re
import sys
import time
from xml.sax.saxutils import escape, quoteattr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import parse_project as pp  # noqa: E402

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


class DraftError(Exception):
    pass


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
        if r.get("comment"):
            out.append("<Comment>\n%s\n</Comment>" % cdata(r["comment"]))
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
    names = set()
    for net in nets:
        for n in net.get("nodes", []):
            if n.get("kind") == "block" and n.get("type") in aois:
                names.add(n["type"])
            for v in [n.get("operand")] + list((n.get("params") or {}).values()):
                names.update(IDENT_RE.findall(str(v or "")))
    used_p, used_c, todo = [], [], [x for x in sorted(names) if x in prog_tags or x in ctrl_tags]
    seen = set()
    while todo:
        t = todo.pop(0)
        if t in seen:
            continue
        seen.add(t)
        raw = prog_tags.get(t) or ctrl_tags.get(t)
        (used_p if t in prog_tags else used_c).append(t)
        alias = re.search(r'\bAliasFor="([^"]+)"', raw.split(">", 1)[0])
        if alias:
            todo += [x for x in IDENT_RE.findall(alias.group(1))[:1] if x in prog_tags or x in ctrl_tags]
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
    for t in used_p + used_c:
        dt = re.search(r'\bDataType="([^"]+)"', (prog_tags.get(t) or ctrl_tags.get(t)).split(">", 1)[0])
        if dt:
            need(dt.group(1))
    for n in sorted(names):
        if n in aois:
            need(n)
    ctx = {"datatypes": [types[x] for x in out_types], "aois": [aois[x] for x in out_aois],
           "controller_tags": [ctrl_tags[x] for x in used_c], "program_tags": [prog_tags[x] for x in used_p]}
    for raw in ctx["controller_tags"] + ctx["program_tags"] + ctx["aois"] + ctx["datatypes"]:
        if re.search(r'\bClass="Safety"', raw.split(">", 1)[0]):
            raise DraftError("refused: a referenced definition is safety-class (%s). Rungstone does not write "
                             "safety-related logic." % raw.split(">", 1)[0][:80])
    names_out = {"datatypes": out_types, "aois": out_aois, "controller_tags": used_c, "program_tags": used_p}
    io_missing = sorted(x for x in names if ":" in x and x not in seen)
    return ctx, names_out, io_missing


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
    out = os.path.abspath(path)
    if os.path.exists(out):
        raise DraftError("%s already exists; give a new file name (nothing is overwritten)" % path)
    if any(os.path.abspath(i) == out for i in inputs):
        raise DraftError("the output must be a new file, not an input")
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
    rid = "%s/%s" % (program, routine)
    r = next((x for x in pr.get("routines", []) if x.get("id") == rid), None)
    if r is None:
        raise DraftError("the written file does not read back routine %s" % rid)
    return r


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
    out = new_output(out, [src])
    if "/" not in routine_id:
        raise DraftError("--routine takes PROGRAM/ROUTINE")
    program, routine = routine_id.split("/", 1)
    pr = pp.parse_file(src, pp.Ctx())
    if pr.get("format") != "rockwell-l5x":
        raise DraftError("%s is not a Rockwell .L5X export (read as %s)" % (src, pr.get("format")))
    for e in pr.get("excluded_safety", []):
        name = str(e.get("name") or "")
        if name in (routine_id, program) or name.startswith(routine_id + " "):
            raise DraftError("refused: %s is excluded as safety-related (%s). Rungstone does not write "
                             "safety-related logic." % (name, e.get("reason")))
    r = next((x for x in pr.get("routines", []) if x.get("id") == routine_id), None)
    if r is None:
        raise DraftError("routine %s not found in %s" % (routine_id, src))
    if r.get("language") != "RLL" or not r.get("rungs"):
        raise DraftError("routine %s is not a ladder (RLL) routine with rungs" % routine_id)
    if r.get("protected"):
        raise DraftError("routine %s is source-protected" % routine_id)
    nets = []
    for x in r["rungs"]:
        if x.get("withheld"):
            raise DraftError("refused: rung %s of %s holds safety logic" % (x.get("number"), routine_id))
        if x.get("type"):
            raise DraftError("rung %s of %s is marked Type=%s (an online edit in progress); only finished rungs "
                             "(Type N) are written" % (x.get("number"), routine_id, x["type"]))
        nets.append(gm.rll_graph(x.get("text") or "", x.get("number"), comment=x.get("comment")))
    refuse_safety(program, routine, nets)
    with open(src, encoding="utf-8-sig", errors="replace") as f:
        src_text = f.read()
    with open(src, "rb") as f:
        crlf = b"\r\n" in f.read(4000)
    cased = aoi_cased(src_text, nets)
    rungs = []
    for x, net in zip(r["rungs"], cased):
        rungs.append({"number": x["number"], "text": rung_text(net), "comment": x.get("comment")})
    sw = re.search(r'SoftwareRevision="([^"]+)"', src_text[:4000])
    ctx, ctx_names, io_missing = referenced_context(src_text, program, cased)
    for e in pr.get("excluded_safety", []):
        if e.get("kind") == "aoi" and e.get("name") in ctx_names["aois"]:
            raise DraftError("refused: add-on instruction %s is excluded as safety-related (%s). Rungstone does not "
                             "write safety-related logic." % (e.get("name"), e.get("reason")))
    doc = l5x_document((pr.get("controller") or {}).get("name") or "Controller", program, routine, rungs,
                       sw.group(1) if sw else "", ctx, NOTICE_BASE % NOTICE_COPIED)
    if crlf:  # keep the source export's line endings, so copied definitions stay byte for byte the same
        doc = doc.replace("\n", "\r\n")
    back = reread_text(doc, out, program, routine)
    diffs = compare(nets, gd.routine_graphs(back))
    if [x.get("type") for x in r["rungs"]] != [x.get("type") for x in back.get("rungs", [])]:
        diffs.append("rung types read back differently")
    got = context_names(out, doc)
    if got != ctx_names:
        diffs.append("the copied definitions read back as %s, not %s" % (got, ctx_names))
    if diffs:
        raise DraftError("round trip failed, nothing written: " + "; ".join(diffs))
    write_new(out, doc)
    same_text = sum(1 for x, y in zip(r["rungs"], rungs) if re.sub(r"\s+", "", x.get("text") or "") == re.sub(r"\s+", "", y["text"]))
    return {"mode": "roundtrip", "written": out, "routine": routine_id, "rungs": len(rungs),
            "graphs_identical": True, "text_identical_ignoring_spaces": same_text,
            "rungs_with_placeholder_operands": placeholder_rungs(nets), "context": ctx_names,
            "io_tags_not_in_source": io_missing, "notice": NOTICE_BASE % NOTICE_COPIED}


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
    if os.path.exists(tmp):
        raise DraftError("%s exists; remove it first" % tmp)
    try:
        write_new(tmp, doc)
        return reread(tmp, program, routine)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def canonical(net, number):
    """A model network in the form rll_graph produces: number, optional comment, rail first, pins in/out,
    wires grouped by target in node order (the order of sources within a target kept)."""
    nodes, order = [], {}
    for n in net.get("nodes", []):
        if n.get("kind") == "left_rail":
            continue
        order[n["id"]] = len(order)
    rename = dict((old, "i%d" % (k + 1)) for old, k in order.items())
    rename["rail"] = "rail"
    rails = [n for n in net.get("nodes", []) if n.get("kind") == "left_rail"]
    if len(rails) != 1:
        raise DraftError("rung %s: a model rung needs exactly one left_rail node" % number)
    rename[rails[0]["id"]] = "rail"
    nodes.append({"id": "rail", "kind": "left_rail", "pins": [{"name": "out", "dir": "out"}]})
    for n in net.get("nodes", []):
        if n.get("kind") == "left_rail":
            continue
        kind = n.get("kind")
        if kind == "contact":
            m = {"id": rename[n["id"]], "kind": "contact", "operand": n.get("operand"),
                 "negated": bool(n.get("negated")) or n.get("type") == "XIO",
                 "type": n.get("type") or ("XIO" if n.get("negated") else "XIC")}
        elif kind == "coil":
            st = n.get("storage") or {"OTL": "set", "OTU": "reset"}.get(n.get("type"))
            m = {"id": rename[n["id"]], "kind": "coil", "operand": n.get("operand"), "storage": st,
                 "type": n.get("type") or {None: "OTE", "set": "OTL", "reset": "OTU"}.get(st)}
        elif kind == "block":
            m = {"id": rename[n["id"]], "kind": "block", "type": (n.get("type") or "").upper(), "params": n.get("params") or {}}
        else:
            raise DraftError("rung %s: element kind %s cannot be written as Logix ladder" % (number, kind))
        m = dict((k, v) for k, v in m.items() if gm.keep(v))
        m["pins"] = [{"name": "in", "dir": "in"}, {"name": "out", "dir": "out"}]
        nodes.append(m)
    wires = []
    for w in net.get("wires", []):
        a, b = w.get("from") or [], w.get("to") or []
        if len(a) != 2 or len(b) != 2 or a[0] not in rename or b[0] not in rename:
            raise DraftError("rung %s: wire %s refers to an element that is not in the model" % (number, w))
        wires.append({"from": [rename[a[0]], "out"], "to": [rename[b[0]], "in"]})
    wires.sort(key=lambda w: int(w["to"][0][1:]))
    d = {"number": number, "kind": "rung", "language": "RLL"}
    if net.get("comment"):
        d["comment"] = net["comment"]
    d.update({"nodes": nodes, "wires": wires, "order": "export"})
    return d


def new(model_path, program, routine, software_revision, out, controller=None):
    out = new_output(out, [model_path])
    with open(model_path, encoding="utf-8") as f:
        model = json.load(f)
    raw = model.get("networks") if isinstance(model, dict) else model
    if not isinstance(raw, list) or not raw:
        raise DraftError("the model must be a list of rung networks, or {\"networks\": [...]}")
    for n in raw:
        if n.get("language", "RLL") != "RLL" or n.get("kind", "rung") != "rung":
            raise DraftError("only Logix ladder rungs (language RLL, kind rung) can be written")
    nets = [canonical(n, n.get("number", k)) for k, n in enumerate(raw)]
    refuse_safety(program, routine, nets)
    rungs = [{"number": net["number"], "text": rung_text(net), "comment": net.get("comment")} for net in nets]
    doc = l5x_document(controller or "Controller", program, routine, rungs, software_revision)
    back = reread_text(doc, out, program, routine)
    diffs = compare(nets, gd.routine_graphs(back))
    if diffs:
        raise DraftError("the written rungs do not read back as the model, nothing written: " + "; ".join(diffs))
    write_new(out, doc)
    return {"mode": "new", "written": out, "routine": "%s/%s" % (program, routine), "rungs": len(rungs),
            "graphs_identical": True, "rung_text": [r["text"] for r in rungs],
            "rungs_with_placeholder_operands": placeholder_rungs(nets), "context": {}, "notice": NOTICE}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="mode")
    sub.required = True
    a = sub.add_parser("roundtrip", help="read a routine's rungs and write them back as a rung-level draft")
    a.add_argument("export")
    a.add_argument("--routine", required=True, help="PROGRAM/ROUTINE")
    a.add_argument("-o", "--out", required=True, help="new .L5X file (never overwritten)")
    b = sub.add_parser("new", help="write rungs from a graph model as a rung-level draft")
    b.add_argument("model")
    b.add_argument("--program", required=True)
    b.add_argument("--routine", required=True)
    b.add_argument("--software-revision", required=True, help="the Logix Designer version of the target project, e.g. 33.01")
    b.add_argument("--controller", help="controller name for the context element (default: Controller)")
    b.add_argument("-o", "--out", required=True, help="new .L5X file (never overwritten)")
    args = ap.parse_args(argv)
    try:
        if args.mode == "roundtrip":
            res = roundtrip(args.export, args.routine, args.out)
        else:
            res = new(args.model, args.program, args.routine, args.software_revision, args.out, args.controller)
    except DraftError as e:
        sys.stderr.write("l5x_rung_draft: %s\n" % e)
        sys.exit(3)
    print(json.dumps(res))
    return res


if __name__ == "__main__":
    main()
