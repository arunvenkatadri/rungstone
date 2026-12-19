"""
plcopen.py - EXPERIMENTAL: write one ladder (LD) or function block diagram (FBD) POU as a PLCopen TC6 XML
(version 2.01) draft for an engineer to review.

Every file this writes is an untested draft. It has not been imported into any PLC editor (CODESYS, OpenPLC
Editor, Beremiz or another), and no editor or compiler has checked the logic in it. The engineer owns every
decision about it.

Two modes, both writing one new file the user names (an existing file is never overwritten, and the input is
only read):

  roundtrip  read one LD or FBD POU from a PLCopen XML export as a graph (graph_model.plcopen_graph), write the
             graph back as a TC6 2.01 body, and re-read the written file: the POU must give the same graph and the
             same interface, or nothing is written. The POU's interface and documentation, and the user data
             types and POUs it uses, are copied unchanged from the export (moved into the TC6 2.01 namespace).
             Layout comes from the export: positions, sizes and wire points from the graph, connection point
             positions (relPosition) from the export's elements.
  new        write one POU from a model (JSON: name, pouType, language, interface, and a rungstone/graph@1
             network of nodes and wires) with a generated left-to-right layout.

--schema XSD (optional): also check the written document against a TC6 schema file the user supplies, with the
system's xmllint, and write nothing if it reports an error. Rungstone does not ship the PLCopen schema.

Safety: a POU the parser excludes as safety-related, a PLCopen safety block (SF_...), or a name that suggests a
safety function is refused, as everywhere in Rungstone. Nothing here connects to a controller.

Usage:
  python3 -m rungstone experimental-plcopen roundtrip EXPORT.xml --pou NAME --out OUT.xml [--schema XSD]
  python3 -m rungstone experimental-plcopen new MODEL.json --out OUT.xml [--schema XSD]   (draft-only: plcopen_new.py)
"""

import argparse
import copy
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET  # building and writing only; reading goes through safe_xml

from rungstone.experimental import _scripts  # noqa: F401,E402  (puts the readers on sys.path)
from rungstone.experimental import DRAFT_MARKER, mark, printable, sha256_of, strip_marker  # noqa: E402,F401
from rungstone.experimental._files import refuse_existing  # noqa: E402
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import parse_project as pp  # noqa: E402

NS = "http://www.plcopen.org/xml/tc6_0201"
XHTML = "http://www.w3.org/1999/xhtml"
ET.register_namespace("", NS)
ET.register_namespace("xhtml", XHTML)

NOTICE_BASE = ("UNTESTED DRAFT written by Rungstone (experimental). It has not been imported into any PLC editor "
               "(CODESYS, OpenPLC Editor, Beremiz or another) and no editor or compiler has checked the logic in it. "
               "%s For an engineer to review; the engineer owns every decision about it.")
NOTICE_COPIED = ("The POU's interface and documentation, and the user data types and POUs it uses, were copied "
                 "unchanged from the source export; global variables and configurations are not in this file.")
NOTICE_NEW = ("The layout is generated; global variables, configurations and any user data types or POUs the POU "
              "uses are not in this file and must already exist in the project.")
WRITTEN_KINDS = ("in_var", "out_var", "inout_var", "block", "contact", "coil", "left_rail", "right_rail",
                 "connector", "continuation", "label", "jump", "return", "comment")
LD_ONLY = ("contact", "coil", "left_rail", "right_rail")
EDGES = ("rising", "falling")
STORAGES = ("set", "reset")
POU_TYPES = ("program", "functionBlock", "function")
VAR_SECTIONS = ("inputVars", "outputVars", "inOutVars", "localVars", "tempVars", "externalVars")
# The elementary types of the TC6 2.01 schema (group elementaryTypes); anything else is written as a derived type.
ELEMENTARY = ("BOOL", "BYTE", "WORD", "DWORD", "LWORD", "SINT", "INT", "DINT", "LINT", "USINT", "UINT", "UDINT",
              "ULINT", "REAL", "LREAL", "TIME", "DATE", "DT", "TOD", "string", "wstring")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class DraftError(Exception):
    def __str__(self):
        return printable(Exception.__str__(self))   # names come from the export: no terminal escapes


def q(name):
    return "{%s}%s" % (NS, name)


def fmt(v):
    v = gm.num(v)
    if v is None:
        raise DraftError("a coordinate is not a usable number")
    return str(int(v)) if v == int(v) else repr(float(v))


def sub(parent, name, attrs=None, text=None):
    el = ET.SubElement(parent, q(name))
    for k, v in (attrs or {}).items():
        if v is not None:
            el.set(k, str(v))
    if text is not None:
        el.text = text
    return el


def point(parent, name, xy):
    return sub(parent, name, {"x": fmt(xy[0]), "y": fmt(xy[1])})


# --------------------------------------------------------------------------
# Safety
# --------------------------------------------------------------------------

def refuse_safety(names, nets):
    ctx = pp.Ctx()
    hit = ctx.name_is_suspected(*[n for n in names if n])
    if hit:
        raise DraftError("refused: %s suggests a safety function. Rungstone does not write safety-related logic." % hit)
    for net in nets:
        for n in net.get("nodes", []):
            t = n.get("type") or ""
            if pp.PLCOPEN_SAFETY_RE.search(t):
                raise DraftError("refused: the POU uses PLCopen safety block %s. Rungstone does not write "
                                 "safety-related logic." % t)
            for v in (n.get("operand"), n.get("expr"), n.get("instance"), t, n.get("name"), n.get("target")):
                if v and ctx.name_is_suspected(str(v)):
                    raise DraftError("refused: the POU names %s, which suggests a safety function. Rungstone does "
                                     "not write safety-related logic." % v)


# --------------------------------------------------------------------------
# Layout hints
# --------------------------------------------------------------------------

class Hints(object):
    """Connection point positions (relPosition) read from the export's own elements, by localId. Missing hints
    fall back to computed positions, so the same writer serves new networks."""

    def __init__(self, body=None):
        self.el = {}
        for e in gm.kids(body):
            if e.attrib.get("localId") is not None:
                self.el[e.attrib["localId"]] = e

    @staticmethod
    def _rel(cp):
        r = gm.kid(cp, "relPosition")
        return gm.pos_of(r.attrib.get("x"), r.attrib.get("y")) if r is not None else None

    def simple(self, nid, which):
        """relPosition of connectionPointIn (which="in") or connectionPointOut ("out") of a one-pin element."""
        e = self.el.get(nid)
        return self._rel(gm.kid(e, "connectionPointIn" if which == "in" else "connectionPointOut")) if e is not None else None

    def block(self, nid, pin, which):
        e = self.el.get(nid)
        if e is None:
            return None
        for sec in ("inputVariables", "inOutVariables", "outputVariables"):
            for v in gm.kids(gm.kid(e, sec), "variable"):
                if v.attrib.get("formalParameter") == pin:
                    return self._rel(gm.kid(v, "connectionPointIn" if which == "in" else "connectionPointOut"))
        return None

    def block_hidden(self, nid, pin):
        e = self.el.get(nid)
        for sec in ("inputVariables", "inOutVariables", "outputVariables"):
            for v in gm.kids(gm.kid(e, sec), "variable") if e is not None else []:
                if v.attrib.get("formalParameter") == pin and v.attrib.get("hidden") == "true":
                    return True
        return False

    def left_rail(self, nid):
        """[(formalParameter, relPosition)] for each connectionPointOut of a left rail."""
        e = self.el.get(nid)
        return [(c.attrib.get("formalParameter") or "", self._rel(c)) for c in gm.kids(e, "connectionPointOut")] \
            if e is not None else []

    def right_rail(self, nid):
        """[(relPosition, number of connections)] for each connectionPointIn of a right rail."""
        e = self.el.get(nid)
        return [(self._rel(c), len(gm.kids(c, "connection"))) for c in gm.kids(e, "connectionPointIn")] if e is not None else []


# --------------------------------------------------------------------------
# Graph -> TC6 body
# --------------------------------------------------------------------------

def default_size(n, ins, outs):
    k = n["kind"]
    if k in ("contact", "coil"):
        return [21, 20]
    if k in ("in_var", "out_var", "inout_var"):
        return [max(30, 8 * len(n.get("expr") or "") + 12), 30]
    if k == "block":
        return [max(70, 9 * len(n.get("type") or "") + 30), 20 + 30 * max(1, len(ins), len(outs))]
    if k == "left_rail":
        return [10, 40 * max(1, len(outs))]
    if k == "right_rail":
        return [10, 40 * max(1, len(ins))]
    if k == "comment":
        return [max(120, 7 * len(n.get("text") or "")), 40]
    return [max(60, 8 * len(n.get("name") or n.get("target") or "") + 20), 20]


def pin_rel(n, size, pin, which, ins, outs):
    """Computed connection point positions, used when the export gives none."""
    w, h = size
    if n["kind"] == "block":
        names = ins if which == "in" else outs
        k = names.index(pin) if pin in names else 0
        return [0 if which == "in" else w, 35 + 30 * k]
    if n["kind"] == "left_rail":
        return [w, 20 + 40 * (outs.index(pin) if pin in outs else 0)]
    return [0 if which == "in" else w, h / 2.0 if h % 2 else h // 2]


def body_element(net, language, hints, ids=None, wire_points=False):
    """The <LD> or <FBD> element for one network. ids maps node id -> localId (identity when None). Wire points
    are written as the graph has them; wire_points=True draws a straight two-point wire where the graph has none
    (new networks)."""
    lang = ET.Element(q(language))
    nodes = net.get("nodes", [])
    by_id = dict((n["id"], n) for n in nodes)
    lid = (lambda i: ids[i]) if ids else (lambda i: i)
    for n in nodes:
        if n["kind"] not in WRITTEN_KINDS:
            raise DraftError("element %s of kind %s is not written by this experiment (LD and FBD elements only)"
                             % (n["id"], n["kind"]))
        if language == "FBD" and n["kind"] in LD_ONLY:
            raise DraftError("element %s is a %s, which an FBD body cannot hold" % (n["id"], n["kind"]))
        if not re.match(r"^\d+$", str(lid(n["id"]))):
            raise DraftError("element id %s is not a number; TC6 localIds are unsigned integers" % lid(n["id"]))
    into = {}
    for w in net.get("wires", []):
        into.setdefault(tuple(w["to"]), []).append(w)
    for n in nodes:
        pins = n.get("pins", [])
        ins = [p["name"] for p in pins if p.get("dir") in ("in", "inout")]
        outs = [p["name"] for p in pins if p.get("dir") in ("out", "inout")]
        size = n.get("size") or default_size(n, ins, outs)
        pos = n.get("pos")
        if pos is None:
            raise DraftError("element %s has no position" % n["id"])
        n["_size"], n["_ins"], n["_outs"] = size, ins, outs

    def rel(n, pin, which):
        if n["kind"] == "block":
            r = hints.block(n["id"], pin, which)
        elif n["kind"] == "left_rail":
            r = next((rp for fp, rp in hints.left_rail(n["id"]) if (fp or "out") == pin), None)
        else:
            r = hints.simple(n["id"], which)
        return r or pin_rel(n, n["_size"], pin, which, n["_ins"], n["_outs"])

    def abs_point(n, pin, which):
        r = rel(n, pin, which)
        return [gm.num(n["pos"][0]) + gm.num(r[0]), gm.num(n["pos"][1]) + gm.num(r[1])]

    def connections(cp, n, pin, wires):
        for w in wires:
            src = by_id[w["from"][0]]
            spin = w["from"][1]
            attrs = {"refLocalId": lid(src["id"])}
            if src["kind"] == "block" or (src["kind"] == "left_rail" and spin != "out"):
                attrs["formalParameter"] = spin
            c = sub(cp, "connection", attrs)
            pts = w.get("points") or ([abs_point(n, pin, "in"), abs_point(src, spin, "out")] if wire_points else [])
            for p in pts:
                point(c, "position", p)

    def cp_in(parent, n, pin, wires):
        cp = sub(parent, "connectionPointIn")
        point(cp, "relPosition", rel(n, pin, "in"))
        connections(cp, n, pin, wires)
        return cp

    def cp_out(parent, n, pin, attrs=None):
        cp = sub(parent, "connectionPointOut", attrs)
        point(cp, "relPosition", rel(n, pin, "out"))
        return cp

    for n in nodes:
        k, i = n["kind"], n["id"]
        a = {"localId": lid(i), "height": fmt(n["_size"][1]), "width": fmt(n["_size"][0])}
        order = n.get("order")
        if order is not None:
            a["executionOrderId"] = str(order)
        edge = n.get("edge")
        if edge is not None and edge not in EDGES:
            raise DraftError("element %s: edge %r is not rising or falling" % (i, edge))
        if k in ("in_var", "out_var"):
            if n.get("negated"):
                a["negated"] = "true"
            if edge:
                a["edge"] = edge
            el = sub(lang, "inVariable" if k == "in_var" else "outVariable", a)
            point(el, "position", n["pos"])
            if k == "in_var":
                cp_out(el, n, "out")
            else:
                cp_in(el, n, "in", into.get((i, "in"), []))
            sub(el, "expression", text=n.get("expr") or "")
        elif k == "inout_var":
            if edge:
                raise DraftError("element %s: an edge on an in-out variable is not written (TC6 has edgeIn and "
                                 "edgeOut; the reader keeps one edge)" % i)
            if n.get("negated_in"):
                a["negatedIn"] = "true"
            if n.get("negated_out"):
                a["negatedOut"] = "true"
            el = sub(lang, "inOutVariable", a)
            point(el, "position", n["pos"])
            cp_in(el, n, "in", into.get((i, "in"), []))
            cp_out(el, n, "out")
            sub(el, "expression", text=n.get("expr") or "")
        elif k == "block":
            if not n.get("type"):
                raise DraftError("block %s has no type" % i)
            a["typeName"] = n["type"]
            if n.get("instance"):
                a["instanceName"] = n["instance"]
            el = sub(lang, "block", dict(a))
            point(el, "position", n["pos"])
            secs = dict((s, sub(el, s)) for s in ("inputVariables", "inOutVariables", "outputVariables"))
            for p in n.get("pins", []):
                va = {"formalParameter": p["name"]}
                if p.get("negated"):
                    va["negated"] = "true"
                if p.get("edge"):
                    if p["edge"] not in EDGES:
                        raise DraftError("block %s pin %s: edge %r is not rising or falling" % (i, p["name"], p["edge"]))
                    va["edge"] = p["edge"]
                if hints.block_hidden(i, p["name"]):
                    va["hidden"] = "true"
                d = p.get("dir")
                if d == "in":
                    cp_in(sub(secs["inputVariables"], "variable", va), n, p["name"], into.get((i, p["name"]), []))
                elif d == "inout":
                    v = sub(secs["inOutVariables"], "variable", va)
                    cp_in(v, n, p["name"], into.get((i, p["name"]), []))
                    cp_out(v, n, p["name"])
                elif d == "out":
                    cp_out(sub(secs["outputVariables"], "variable", va), n, p["name"])
                else:
                    raise DraftError("block %s pin %s has no direction" % (i, p["name"]))
        elif k in ("contact", "coil"):
            if n.get("negated"):
                a["negated"] = "true"
            if edge:
                a["edge"] = edge
            st = n.get("storage")
            if st:
                if st not in STORAGES or k != "coil":
                    raise DraftError("element %s: storage %r is not written" % (i, st))
                a["storage"] = st
            if not n.get("operand"):
                raise DraftError("%s %s has no variable" % (k, i))
            el = sub(lang, k, a)
            point(el, "position", n["pos"])
            cp_in(el, n, "in", into.get((i, "in"), []))
            cp_out(el, n, "out")
            sub(el, "variable", text=n["operand"])
        elif k == "left_rail":
            el = sub(lang, "leftPowerRail", a)
            point(el, "position", n["pos"])
            got = hints.left_rail(i)
            if got and sorted(set(fp or "out" for fp, _r in got)) == sorted(n["_outs"]):
                # The export's own connection points: OpenPLC Editor gives a rail one unnamed point per rung, which
                # the reader keeps as the single pin "out"; all of them are written back.
                for fp, r in got:
                    cp = sub(el, "connectionPointOut", {"formalParameter": fp})
                    point(cp, "relPosition", r or pin_rel(n, n["_size"], fp or "out", "out", n["_ins"], n["_outs"]))
            else:
                for p in n["_outs"]:
                    cp_out(el, n, p, {"formalParameter": "" if p == "out" else p})
        elif k == "right_rail":
            el = sub(lang, "rightPowerRail", a)
            point(el, "position", n["pos"])
            wires = into.get((i, "in"), [])
            groups = hints.right_rail(i)
            if sum(c for _r, c in groups) != len(wires):
                groups = [(None, 1) for _w in wires]
            at = 0
            for r, c in groups:
                cp = sub(el, "connectionPointIn")
                point(cp, "relPosition", r or [0, 20 + 40 * at])
                connections(cp, n, "in", wires[at:at + c])
                at += c
        elif k in ("connector", "continuation"):
            if not n.get("name"):
                raise DraftError("%s %s has no name" % (k, i))
            a["name"] = n["name"]
            el = sub(lang, k, a)
            point(el, "position", n["pos"])
            if k == "connector":
                cp_in(el, n, "in", into.get((i, "in"), []))
            else:
                cp_out(el, n, "out")
        elif k == "label":
            a["label"] = n.get("name") or ""
            point(sub(lang, "label", a), "position", n["pos"])
        elif k == "jump":
            a["label"] = n.get("target") or ""
            el = sub(lang, "jump", a)
            point(el, "position", n["pos"])
            cp_in(el, n, "in", into.get((i, "in"), []))
        elif k == "return":
            el = sub(lang, "return", a)
            point(el, "position", n["pos"])
            cp_in(el, n, "in", into.get((i, "in"), []))
        elif k == "comment":
            a.pop("executionOrderId", None)
            el = sub(lang, "comment", a)
            point(el, "position", n["pos"])
            content = sub(el, "content")
            p = ET.SubElement(content, "{%s}p" % XHTML)
            p.text = n.get("text") or ""
    for n in nodes:
        for x in ("_size", "_ins", "_outs"):
            n.pop(x, None)
    return lang


# --------------------------------------------------------------------------
# Document
# --------------------------------------------------------------------------

def renamespace(el):
    """A deep copy of a source element with every PLCopen element moved into the TC6 2.01 namespace (XHTML and
    other namespaces kept)."""
    el = copy.deepcopy(el)
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        if e.tag.startswith("{"):
            ns, local = e.tag[1:].split("}", 1)
            if "plcopen.org" in ns:
                e.tag = q(local)
        else:
            e.tag = q(e.tag)
    return el


def document(name, pous, datatypes, notice, coordinate_info=None):
    """A complete TC6 2.01 project holding pous (Elements) and datatypes (Elements); configurations empty."""
    root = ET.Element(q("project"))
    now = datetime.datetime.now().replace(microsecond=0).isoformat()
    sub(root, "fileHeader", {"companyName": "Rungstone", "productName": "Rungstone (experimental draft)",
                             "productVersion": "draft", "creationDateTime": now,
                             "contentDescription": notice})
    ch = sub(root, "contentHeader", {"name": name, "modificationDateTime": now})
    sub(ch, "Comment", text=notice)
    if coordinate_info is not None:
        ch.append(coordinate_info)
    else:
        ci = sub(ch, "coordinateInfo")
        for lang in ("fbd", "ld", "sfc"):
            sub(sub(ci, lang), "scaling", {"x": "0", "y": "0"})
    types = sub(root, "types")
    dts = sub(types, "dataTypes")
    for d in datatypes:
        dts.append(d)
    ps = sub(types, "pous")
    for p in pous:
        ps.append(p)
    sub(sub(root, "instances"), "configurations")
    if hasattr(ET, "indent"):
        ET.indent(root, space="  ")
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!-- %s -->\n' % notice.replace("--", "- -")
            + ET.tostring(root, encoding="unicode") + "\n")


def new_output(path, inputs):
    why = refuse_existing(path, inputs)
    if why:
        raise DraftError(why)
    out = os.path.abspath(path)
    if not out.lower().endswith(".xml"):
        raise DraftError("the output file name must end in .xml")
    return out


def write_new(path, text):
    with open(path, "x", encoding="utf-8") as f:
        f.write(text)


def check(doc, out, pou, schema=None):
    """Write doc to a temporary file beside out, read it back with parse_project, and (when schema is given) run
    xmllint against it. Returns (routine entry, schema result)."""
    tmp = out + ".rungstone-check.tmp"
    if os.path.lexists(tmp):
        raise DraftError("%s exists; remove it first" % tmp)
    try:
        write_new(tmp, doc)
        pr = pp.parse_file(tmp, pp.Ctx())
        # Last line of defence, whatever path content took into the draft: the written file, read the way any
        # export is read, may hold nothing the reader excludes as safety-related.
        if pr.get("excluded_safety"):
            raise DraftError("refused, nothing written: the draft would hold content Rungstone's reader excludes as "
                             "safety-related (%s). Rungstone does not write safety-related logic."
                             % ", ".join("%s: %s" % (e.get("name"), e.get("reason")) for e in pr["excluded_safety"][:3]))
        r = next((x for x in pr.get("routines", []) if x.get("id") == pou), None)
        if r is None:
            raise DraftError("the written file does not read back POU %s" % pou)
        result = None
        if schema:
            result = schema_check(tmp, schema)
        return r, result
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def schema_check(path, schema):
    if not os.path.isfile(schema):
        raise DraftError("schema file %s not found" % schema)
    exe = shutil.which("xmllint")
    if not exe:
        raise DraftError("--schema needs the xmllint program, which is not on this system")
    p = subprocess.run([exe, "--noout", "--nonet", "--schema", schema, path], capture_output=True, text=True)
    if p.returncode != 0:
        errs = [l.replace(path, "draft") for l in p.stderr.strip().splitlines()][:5]
        raise DraftError("xmllint reports the draft does not match %s, nothing written: %s"
                         % (os.path.basename(schema), " | ".join(errs)))
    return "xmllint found no errors against %s" % os.path.basename(schema)


# --------------------------------------------------------------------------
# Modes
# --------------------------------------------------------------------------

def dependencies(root, pou_el):
    """The source dataType and pou elements pou_el uses (derived types, user blocks), dependencies first."""
    types = dict((d.attrib.get("name"), d) for d in root.iter() if gm.lname(d) == "dataType" and d.attrib.get("name"))
    pous = dict((p.attrib.get("name"), p) for p in root.iter() if gm.lname(p) == "pou" and p.attrib.get("name"))
    out_t, out_p, state = [], [], set()

    def uses(el):
        names = []
        for e in el.iter():
            if not isinstance(e.tag, str):
                continue
            if gm.lname(e) == "derived" and e.attrib.get("name"):
                names.append(e.attrib["name"])
            if gm.lname(e) == "block" and e.attrib.get("typeName"):
                names.append(e.attrib["typeName"])
        return names

    def need(name, top=False):
        if name in state:
            return
        state.add(name)
        el = pou_el if top else (types.get(name) or pous.get(name))
        if el is None:
            return
        for d in uses(el):
            if d != name:
                need(d)
        if not top:
            (out_t if name in types else out_p).append(name)
    need(pou_el.attrib.get("name"), top=True)
    return [types[x] for x in out_t], [pous[x] for x in out_p], out_t, out_p


# Attributes whose absence means the schema default; every other attribute must come back as the export had it.
SCHEMA_DEFAULTS = {"negated": "false", "negatedIn": "false", "negatedOut": "false", "edge": "none",
                   "edgeIn": "none", "edgeOut": "none", "storage": "none", "storageIn": "none", "storageOut": "none",
                   "hidden": "false"}
NUMERIC = ("x", "y", "width", "height", "localId", "refLocalId", "executionOrderId")
FORMATTED_TEXT = ("documentation", "content")   # xhtml or plain text; compared as text


def canon_attrs(el):
    out = {}
    for k, v in el.attrib.items():
        if SCHEMA_DEFAULTS.get(k) == v:
            continue
        if k in NUMERIC and gm.num(v) is not None:
            v = gm.num(v)
        out[k] = v
    return out


def first_difference(a, b, path=""):
    """None when element b carries everything element a does (tags, attributes other than schema defaults,
    text, children in order), else a sentence naming the first thing b lacks or changes."""
    here = "%s/%s" % (path, gm.lname(a)) if path else gm.lname(a)
    if a.attrib.get("localId"):
        here += "[localId %s]" % a.attrib["localId"]
    if gm.lname(a) != gm.lname(b):
        return "%s: <%s> where the export has <%s>" % (here, gm.lname(b), gm.lname(a))
    if gm.lname(a) in FORMATTED_TEXT:
        ta, tb = (" ".join("".join(x.itertext()).split()) for x in (a, b))
        return None if ta == tb else "%s: the text differs" % here
    ca, cb = canon_attrs(a), canon_attrs(b)
    for k in sorted(set(ca) | set(cb)):
        if ca.get(k) != cb.get(k):
            if k not in cb:
                return "%s: attribute %s=\"%s\" is not carried" % (here, k, a.attrib.get(k))
            return "%s: attribute %s is %r, the export has %r" % (here, k, cb.get(k), ca.get(k))
    ka, kb = gm.kids(a), gm.kids(b)
    if not any(gm.lname(x) == "relPosition" for x in ka):
        # a connection point position the writer computes where the export gave none: layout only
        kb = [x for x in kb if gm.lname(x) != "relPosition"]
    if not ka and (a.text or "").strip() != (b.text or "").strip():
        return "%s: the text differs" % here
    for x, y in zip(ka, kb):
        d = first_difference(x, y, here)
        if d:
            return d
    if len(ka) > len(kb):
        return "%s: <%s> is not carried" % (here, gm.lname(ka[len(kb)]))
    if len(kb) > len(ka):
        return "%s: <%s> was added" % (here, gm.lname(kb[len(ka)]))
    return None


def mark_pou(pou):
    """Put the draft marker into the POU's documentation, which editors show as the POU's description and keep on
    import: as the first line of the documentation's one XHTML element (the schema allows exactly one), or as a new
    <xhtml:p> when the POU has none. The body is not touched."""
    docu = gm.kid(pou, "documentation")
    if docu is None:
        ET.SubElement(sub(pou, "documentation"), "{%s}p" % XHTML).text = DRAFT_MARKER
        return
    holder = gm.kids(docu)[0] if gm.kids(docu) else docu
    holder.text = mark(holder.text if holder.text and holder.text.strip() else None)


def unmark_pou(pou, added):
    """A copy of a written POU with exactly the draft marker taken out of its documentation (the documentation
    itself removed when the writer added it, added=True), or DraftError when the marker is not there as written."""
    pou = copy.deepcopy(pou)
    docu = gm.kid(pou, "documentation")
    holder = None if docu is None else (gm.kids(docu)[0] if gm.kids(docu) else docu)
    text = None if holder is None else holder.text
    if text != DRAFT_MARKER and not (text or "").startswith(DRAFT_MARKER + "\n"):
        raise DraftError("the written POU does not carry the draft marker in its documentation")
    holder.text = strip_marker(text)
    if added:
        if holder.text is not None or len(gm.kids(docu)) != 1 or gm.kids(holder):
            raise DraftError("the documentation added for the draft marker holds more than the marker")
        pou.remove(docu)
    return pou


def refuse_copied_safety(pr, items):
    """items: [(kind, name, element)] for everything copied from the export. Nothing the reader excludes as
    safety-related, nothing holding a safety block or type, and no safety-sounding name is copied."""
    excluded = dict((str(e.get("name") or "").lower(), e.get("reason")) for e in pr.get("excluded_safety", []))
    c = pp.Ctx()
    for kind, name, el in items:
        why = None
        if (name or "").lower() in excluded:
            why = "Rungstone's reader excludes it as safety-related (%s)" % excluded[name.lower()]
        elif c.name_is_suspected(name or ""):
            why = "its name suggests a safety function"
        else:
            m = pp.text_safety_match(ET.tostring(el, encoding="unicode"))
            if m:
                why = "it uses safety function or type %s" % m.group(0)
        if why:
            raise DraftError("refused: the POU needs %s %s, and %s. Rungstone does not write or copy "
                             "safety-related logic." % (kind, name, why))


SCHEMA_NOT_RUN = ("not run (no --schema given): the file may not match the TC6 2.01 schema, for example where "
                  "content copied from a 2.00 export uses types 2.01 lacks")


def roundtrip(src, pou_name, out, schema=None):
    given, out = out, new_output(out, [src])
    pr = pp.parse_file(src, pp.Ctx())
    if pr.get("format") != "plcopen-xml":
        raise DraftError("%s is not a PLCopen XML export (read as %s)" % (src, pr.get("format")))
    for e in pr.get("excluded_safety", []):
        if str(e.get("name") or "").split(" ")[0] in (pou_name,):
            raise DraftError("refused: %s is excluded as safety-related (%s). Rungstone does not write "
                             "safety-related logic." % (pou_name, e.get("reason")))
    r = next((x for x in pr.get("routines", []) if x.get("id") == pou_name), None)
    if r is None:
        raise DraftError("POU %s not found in %s" % (pou_name, src))
    if r.get("language") not in ("LD", "FBD"):
        raise DraftError("POU %s is in %s; only LD and FBD bodies are written" % (pou_name, r.get("language")))
    nets = gd.routine_graphs(r)
    if len(nets) != 1:
        raise DraftError("POU %s does not read as one network" % pou_name)
    if any(x.get("withheld") for x in r.get("networks", []) or []):
        raise DraftError("refused: POU %s holds safety logic" % pou_name)
    if nets[0].get("gaps"):
        raise DraftError("POU %s was not read completely (%s)" % (pou_name, "; ".join(nets[0]["gaps"][:3])))
    with open(src, "rb") as f:
        root = pp.safe_xml.fromstring(f.read())
    pou_el = next((p for p in root.iter() if gm.lname(p) == "pou" and p.attrib.get("name") == pou_name), None)
    if pou_el is None:
        raise DraftError("%s is not a POU (it is an action or transition body inside one); only whole POUs are "
                         "written" % pou_name)
    body = gm.kid(pou_el, "body")
    lang_el = gm.kid(body, r["language"])
    dts, dep_pous, dt_names, pou_names = dependencies(root, pou_el)
    refuse_safety([pou_name] + dt_names + pou_names, nets)
    refuse_copied_safety(pr, [("POU", pou_name, pou_el)] + [("data type", n, e) for n, e in zip(dt_names, dts)]
                         + [("POU", n, e) for n, e in zip(pou_names, dep_pous)])
    new_pou = ET.Element(q("pou"), dict((k, v) for k, v in pou_el.attrib.items() if k in ("name", "pouType")))
    iface = gm.kid(pou_el, "interface")
    if iface is not None:
        new_pou.append(renamespace(iface))
    b = sub(new_pou, "body")
    b.append(body_element(copy.deepcopy(nets[0]), r["language"], Hints(lang_el)))
    docu = gm.kid(pou_el, "documentation")
    if docu is not None:
        if DRAFT_MARKER in "".join(docu.itertext()):
            raise DraftError("POU %s already holds Rungstone's draft marker in its documentation; remove the marker "
                             "line from the source first, so that the draft's marker cannot be confused with the "
                             "export's own documentation" % pou_name)
        new_pou.append(renamespace(docu))
    mark_pou(new_pou)   # the draft marker, which survives import; the identity check below strips exactly it
    ch = next((c for c in root.iter() if gm.lname(c) == "contentHeader"), None)
    ci = gm.kid(ch, "coordinateInfo") if ch is not None else None
    notice = NOTICE_BASE % NOTICE_COPIED
    doc = document((ch.attrib.get("name") if ch is not None else None) or "Rungstone draft",
                   [renamespace(p) for p in dep_pous] + [new_pou], [renamespace(d) for d in dts], notice,
                   renamespace(ci) if ci is not None else None)
    # Everything that affects behaviour, not only what the graph model holds: the written POU must carry every
    # element and attribute of the export's POU, or the POU is refused naming what would be lost.
    written = next(p for p in pp.safe_xml.fromstring(doc.encode("utf-8")).iter()
                   if gm.lname(p) == "pou" and p.attrib.get("name") == pou_name)
    lost = first_difference(pou_el, unmark_pou(written, added=docu is None))
    if lost:
        raise DraftError("refused, nothing written: this experiment does not write everything POU %s holds (%s)"
                         % (pou_name, lost))
    back, schema_result = check(doc, out, pou_name, schema)
    diffs = []
    if gd.routine_graphs(back) != nets:
        diffs.append("the body reads back as a different graph")
    if back.get("interface") != r.get("interface") or back.get("kind") != r.get("kind"):
        diffs.append("the interface or POU type reads back differently")
    if diffs:
        raise DraftError("round trip failed, nothing written: " + "; ".join(diffs))
    write_new(out, doc)
    return {"mode": "roundtrip", "written": given, "sha256": sha256_of(out), "pou": pou_name, "language": r["language"],
            "elements": len(nets[0]["nodes"]), "wires": len(nets[0]["wires"]), "graph_identical": True,
            "copied": {"data_types": dt_names, "pous": pou_names},
            "schema_check": schema_result or SCHEMA_NOT_RUN, "draft_marker": DRAFT_MARKER, "notice": notice}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rungstone experimental-plcopen roundtrip",
                                 description="Read one LD/FBD POU and write it back as a TC6 2.01 draft.")
    ap.add_argument("export")
    ap.add_argument("--pou", required=True)
    ap.add_argument("--out", required=True, help="new .xml file (never overwritten)")
    ap.add_argument("--schema", help="a TC6 XSD you supply; xmllint checks the draft against it")
    args = ap.parse_args(argv)
    try:
        res = roundtrip(args.export, args.pou, args.out, args.schema)
    except DraftError as e:
        sys.stderr.write("experimental-plcopen: %s\n" % e)
        sys.exit(3)
    print(json.dumps(res))
    return res


if __name__ == "__main__":
    main()
