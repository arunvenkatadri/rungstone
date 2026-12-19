"""
plcopen_draft.py - EXPERIMENTAL: write one ladder (LD) or function block diagram (FBD) POU as a PLCopen TC6 XML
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
  python3 plcopen_draft.py roundtrip EXPORT.xml --pou NAME -o OUT.xml [--schema tc6_xml_v201.xsd]
  python3 plcopen_draft.py new MODEL.json -o OUT.xml [--schema tc6_xml_v201.xsd]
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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
    pass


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
    out = os.path.abspath(path)
    if os.path.exists(out):
        raise DraftError("%s already exists; give a new file name (nothing is overwritten)" % path)
    if any(os.path.abspath(i) == out for i in inputs):
        raise DraftError("the output must be a new file, not an input")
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
    if os.path.exists(tmp):
        raise DraftError("%s exists; remove it first" % tmp)
    try:
        write_new(tmp, doc)
        pr = pp.parse_file(tmp, pp.Ctx())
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


def roundtrip(src, pou_name, out, schema=None):
    out = new_output(out, [src])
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
    body = gm.kid(pou_el, "body")
    lang_el = gm.kid(body, r["language"])
    dts, dep_pous, dt_names, pou_names = dependencies(root, pou_el)
    refuse_safety([pou_name] + dt_names + pou_names, nets)
    for el in [pou_el] + dts + dep_pous:
        raw = ET.tostring(el, encoding="unicode")
        if pp.PLCOPEN_SAFETY_RE.search(raw):
            raise DraftError("refused: %s or something it uses calls a PLCopen safety block. Rungstone does not "
                             "write safety-related logic." % pou_name)
    new_pou = ET.Element(q("pou"), dict((k, v) for k, v in pou_el.attrib.items() if k in ("name", "pouType")))
    iface = gm.kid(pou_el, "interface")
    if iface is not None:
        new_pou.append(renamespace(iface))
    b = sub(new_pou, "body")
    b.append(body_element(copy.deepcopy(nets[0]), r["language"], Hints(lang_el)))
    docu = gm.kid(pou_el, "documentation")
    if docu is not None:
        new_pou.append(renamespace(docu))
    ch = next((c for c in root.iter() if gm.lname(c) == "contentHeader"), None)
    ci = gm.kid(ch, "coordinateInfo") if ch is not None else None
    notice = NOTICE_BASE % NOTICE_COPIED
    doc = document((ch.attrib.get("name") if ch is not None else None) or "Rungstone draft",
                   [renamespace(p) for p in dep_pous] + [new_pou], [renamespace(d) for d in dts], notice,
                   renamespace(ci) if ci is not None else None)
    back, schema_result = check(doc, out, pou_name, schema)
    diffs = []
    if gd.routine_graphs(back) != nets:
        diffs.append("the body reads back as a different graph")
    if back.get("interface") != r.get("interface") or back.get("kind") != r.get("kind"):
        diffs.append("the interface or POU type reads back differently")
    if diffs:
        raise DraftError("round trip failed, nothing written: " + "; ".join(diffs))
    write_new(out, doc)
    return {"mode": "roundtrip", "written": out, "pou": pou_name, "language": r["language"],
            "elements": len(nets[0]["nodes"]), "wires": len(nets[0]["wires"]), "graph_identical": True,
            "copied": {"data_types": dt_names, "pous": pou_names},
            "schema_check": schema_result or "not run (no --schema given)", "notice": notice}


def load_model(path):
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    if not isinstance(m, dict):
        raise DraftError("the model must be a JSON object")
    for k in ("name", "pouType", "language", "nodes", "wires"):
        if k not in m:
            raise DraftError("the model has no %r" % k)
    if not NAME_RE.match(str(m["name"])):
        raise DraftError("POU name %r is not an IEC identifier" % m["name"])
    if m["pouType"] not in POU_TYPES:
        raise DraftError("pouType must be one of %s" % ", ".join(POU_TYPES))
    if m["language"] not in ("LD", "FBD"):
        raise DraftError("language must be LD or FBD")
    return m


def interface_element(m):
    iface = ET.Element(q("interface"))
    if m["pouType"] == "function":
        if not m.get("returnType"):
            raise DraftError("a function needs a returnType")
        type_element(sub(iface, "returnType"), m["returnType"])
    spec = m.get("interface") or {}
    for sec in spec:
        if sec not in VAR_SECTIONS:
            raise DraftError("interface section %r is not one of %s" % (sec, ", ".join(VAR_SECTIONS)))
    for sec in VAR_SECTIONS:
        vs = spec.get(sec) or []
        if not vs:
            continue
        s = sub(iface, sec)
        for v in vs:
            if not NAME_RE.match(str(v.get("name") or "")):
                raise DraftError("variable name %r is not an IEC identifier" % v.get("name"))
            ve = sub(s, "variable", {"name": v["name"]})
            type_element(sub(ve, "type"), v.get("type") or "")
            if v.get("initial") is not None:
                sub(sub(ve, "initialValue"), "simpleValue", {"value": str(v["initial"])})
            if v.get("comment"):
                p = ET.SubElement(sub(ve, "documentation"), "{%s}p" % XHTML)
                p.text = str(v["comment"])
    return iface


def type_element(parent, t):
    t = str(t)
    if t.upper() == "STRING":
        sub(parent, "string")
    elif t.upper() == "WSTRING":
        sub(parent, "wstring")
    elif t.upper() in ELEMENTARY:
        sub(parent, t.upper())
    elif NAME_RE.match(t):
        sub(parent, "derived", {"name": t})
    else:
        raise DraftError("type %r is not written (elementary types and named types only)" % t)


def layout(net):
    """Positions for a model network: columns by longest path from the sources, stacked top to bottom."""
    nodes = net["nodes"]
    preds = dict((n["id"], []) for n in nodes)
    for w in net["wires"]:
        preds[w["to"][0]].append(w["from"][0])
    depth = {}

    def d(i, seen=()):
        if i in depth:
            return depth[i]
        if i in seen:
            raise DraftError("the network has a feedback loop through %s; this experiment lays out loop-free "
                             "networks only" % i)
        depth[i] = 1 + max([d(p, seen + (i,)) for p in preds[i]] or [-1])
        return depth[i]
    for n in nodes:
        d(n["id"])
    y = {}
    for n in nodes:
        col = depth[n["id"]]
        pins = n.get("pins", [])
        size = default_size(n, [p["name"] for p in pins if p.get("dir") in ("in", "inout")],
                            [p["name"] for p in pins if p.get("dir") in ("out", "inout")])
        top = y.get(col, 40)
        n["pos"] = [40 + 170 * col, top]
        n["size"] = size
        y[col] = top + size[1] + 30


def model_network(m):
    """The model's nodes and wires in reader form: localIds 1..N in list order, pins implied for every kind but
    blocks and rails (whose pins the model lists, or a single 'out'/'in' for rails)."""
    ids, nodes = {}, []
    for k, n in enumerate(m["nodes"]):
        if not isinstance(n, dict) or "id" not in n or "kind" not in n:
            raise DraftError("node %d needs an id and a kind" % k)
        if n["id"] in ids:
            raise DraftError("two nodes share the id %s" % n["id"])
        ids[n["id"]] = str(k + 1)
    for n in m["nodes"]:
        kind = n["kind"]
        if kind not in WRITTEN_KINDS:
            raise DraftError("node %s: kind %s is not written (LD and FBD elements only)" % (n["id"], kind))
        x = dict((k, v) for k, v in n.items() if k not in ("id", "pins", "pos", "size") and gm.keep(v))
        x["id"] = ids[n["id"]]
        if kind == "block":
            pins = n.get("pins") or []
            if not pins:
                raise DraftError("block %s lists no pins" % n["id"])
            x["pins"] = [dict((k, v) for k, v in p.items() if gm.keep(v)) for p in pins]
        elif kind == "left_rail":
            x["pins"] = [{"name": "out", "dir": "out"}]
        elif kind in ("right_rail", "out_var", "connector", "jump", "return"):
            x["pins"] = [{"name": "in", "dir": "in"}]
        elif kind in ("in_var", "continuation"):
            x["pins"] = [{"name": "out", "dir": "out"}]
        elif kind in ("inout_var", "contact", "coil"):
            x["pins"] = [{"name": "in", "dir": "in"}, {"name": "out", "dir": "out"}]
        nodes.append(x)
    wires = []
    for w in m["wires"]:
        try:
            (a, ap), (b, bp) = w["from"], w["to"]
        except (KeyError, TypeError, ValueError):
            raise DraftError("a wire needs from: [node, pin] and to: [node, pin]")
        if a not in ids or b not in ids:
            raise DraftError("a wire refers to a node that is not in the model (%s -> %s)" % (a, b))
        wires.append({"from": [ids[a], ap], "to": [ids[b], bp]})
    by_id = dict((n["id"], n) for n in nodes)
    for w in wires:
        for (i, p), d in ((w["from"], ("out", "inout")), (w["to"], ("in", "inout"))):
            if not any(x["name"] == p and x.get("dir") in d for x in by_id[i].get("pins", [])):
                raise DraftError("a wire uses pin %s of node %s, which has no such %s pin" % (p, i, d[0]))
    return {"nodes": nodes, "wires": wires}


def semantic(net):
    """What a network means, without layout: kinds and fields per localId, block pins, wires as a sorted list."""
    keys = ("kind", "operand", "expr", "type", "instance", "negated", "negated_in", "negated_out", "edge", "storage",
            "name", "target", "text")
    nodes = dict((n["id"], dict((k, n.get(k)) for k in keys if n.get(k) is not None and n.get(k) is not False))
                 for n in net["nodes"])
    for n in net["nodes"]:
        if n["kind"] == "block":
            nodes[n["id"]]["pins"] = [(p["name"], p.get("dir"), bool(p.get("negated")), p.get("edge")) for p in n.get("pins", [])]
    return nodes, sorted((tuple(w["from"]), tuple(w["to"])) for w in net["wires"])


def new(model_path, out, schema=None):
    out = new_output(out, [model_path])
    m = load_model(model_path)
    net = model_network(m)
    names = [m["name"]] + [v.get("name") for s in (m.get("interface") or {}).values() for v in s or []]
    refuse_safety(names, [net])
    layout(net)
    pou = ET.Element(q("pou"), {"name": m["name"], "pouType": m["pouType"]})
    pou.append(interface_element(m))
    sub(pou, "body").append(body_element(copy.deepcopy(net), m["language"], Hints(), wire_points=True))
    notice = NOTICE_BASE % NOTICE_NEW
    doc = document(m.get("project") or "Rungstone draft", [pou], [], notice)
    back, schema_result = check(doc, out, m["name"], schema)
    got = gd.routine_graphs(back)
    if len(got) != 1 or got[0].get("gaps") or semantic(got[0]) != semantic(net):
        raise DraftError("the written POU reads back differently from the model, nothing written")
    write_new(out, doc)
    return {"mode": "new", "written": out, "pou": m["name"], "language": m["language"],
            "elements": len(net["nodes"]), "wires": len(net["wires"]), "graph_identical": True,
            "schema_check": schema_result or "not run (no --schema given)", "notice": notice}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    s = ap.add_subparsers(dest="mode")
    s.required = True
    a = s.add_parser("roundtrip", help="read one LD/FBD POU and write it back as a TC6 2.01 draft")
    a.add_argument("export")
    a.add_argument("--pou", required=True)
    a.add_argument("-o", "--out", required=True, help="new .xml file (never overwritten)")
    a.add_argument("--schema", help="a TC6 XSD you supply; xmllint checks the draft against it")
    b = s.add_parser("new", help="write one LD/FBD POU from a model as a TC6 2.01 draft")
    b.add_argument("model")
    b.add_argument("-o", "--out", required=True, help="new .xml file (never overwritten)")
    b.add_argument("--schema", help="a TC6 XSD you supply; xmllint checks the draft against it")
    args = ap.parse_args(argv)
    try:
        if args.mode == "roundtrip":
            res = roundtrip(args.export, args.pou, args.out, args.schema)
        else:
            res = new(args.model, args.out, args.schema)
    except DraftError as e:
        sys.stderr.write("plcopen_draft: %s\n" % e)
        sys.exit(3)
    print(json.dumps(res))
    return res


if __name__ == "__main__":
    main()
