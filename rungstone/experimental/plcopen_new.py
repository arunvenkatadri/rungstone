"""
plcopen_new.py - EXPERIMENTAL, DRAFT-ONLY: write one ladder (LD) or function block (FBD) POU from a JSON model as a
PLCopen TC6 2.01 draft, with a generated layout, for an engineer to review.

Draft-only, and left out of a release (see rungstone/experimental/__init__.py) until the model check is complete
and an editor has opened the generated layout.

Every file this writes is an untested draft. It has not been imported into any PLC editor. The engineer owns every
decision about it.
"""

import argparse
import copy
import json
import sys
import xml.etree.ElementTree as ET  # building only

from rungstone.experimental import _scripts, sha256_of  # noqa: F401  (puts the readers on sys.path)
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import parse_project as pp  # noqa: E402
from rungstone.experimental.plcopen import (  # noqa: E402
    ELEMENTARY, NAME_RE, NOTICE_BASE, NOTICE_NEW, POU_TYPES, SCHEMA_NOT_RUN, VAR_SECTIONS, WRITTEN_KINDS, XHTML, DraftError, Hints,
    DRAFT_MARKER, body_element, check, default_size, document, mark_pou, new_output, q, refuse_safety, sub,
    write_new)


# Every key the writer writes. Anything else in a model (pin storage, a storage on a variable, ...) would be dropped
# without a word, so it is refused by name instead.
MODEL_KEYS = ("note", "name", "pouType", "language", "interface", "returnType", "project", "nodes", "wires")
NODE_KEYS = {"in_var": ("expr", "negated", "edge", "order"), "out_var": ("expr", "negated", "edge", "order"),
             "inout_var": ("expr", "negated_in", "negated_out", "order"),
             "block": ("type", "instance", "pins", "order"), "contact": ("operand", "negated", "edge", "order"),
             "coil": ("operand", "negated", "edge", "storage", "order"), "left_rail": ("order",),
             "right_rail": ("order",), "connector": ("name", "order"), "continuation": ("name", "order"),
             "label": ("name", "order"), "jump": ("target", "order"), "return": ("order",), "comment": ("text",)}
PIN_KEYS = ("name", "dir", "negated", "edge")
VAR_KEYS = ("name", "type", "initial", "comment")
WIRE_KEYS = ("from", "to")


def refuse_unwritten_keys(m):
    def bad(where, keys, allowed):
        extra = sorted(k for k in keys if k not in allowed)
        if extra:
            raise DraftError("%s has %s, which this experiment does not write; remove it or write the POU another "
                             "way" % (where, ", ".join(repr(k) for k in extra)))
    bad("the model", m, MODEL_KEYS)
    for sec, vs in (m.get("interface") or {}).items():
        for v in vs or []:
            bad("variable %s in %s" % (v.get("name"), sec), v, VAR_KEYS)
    for n in m.get("nodes") or []:
        kind = n.get("kind")
        if kind not in NODE_KEYS:
            raise DraftError("node %s: kind %s is not written (LD and FBD elements only)" % (n.get("id"), kind))
        bad("node %s (%s)" % (n.get("id"), kind), n, ("id", "kind") + NODE_KEYS[kind])
        for pin in n.get("pins") or []:
            bad("pin %s of node %s" % (pin.get("name"), n.get("id")), pin, PIN_KEYS)
    for w in m.get("wires") or []:
        bad("a wire", w, WIRE_KEYS)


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
    refuse_unwritten_keys(m)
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
    given, out = out, new_output(out, [model_path])
    m = load_model(model_path)
    net = model_network(m)
    variables = [v for s in (m.get("interface") or {}).values() for v in s or []]
    names = [m["name"]] + [v.get("name") for v in variables]
    types = [str(v.get("type") or "") for v in variables] + [str(m.get("returnType") or "")]
    refuse_safety(names + types, [net])
    for t in types:
        hit = pp.text_safety_match(t)
        if hit:
            raise DraftError("refused: the interface uses safety type %s. Rungstone does not write safety-related "
                             "logic." % hit.group(0))
    layout(net)
    pou = ET.Element(q("pou"), {"name": m["name"], "pouType": m["pouType"]})
    pou.append(interface_element(m))
    sub(pou, "body").append(body_element(copy.deepcopy(net), m["language"], Hints(), wire_points=True))
    mark_pou(pou)   # the draft marker, in the POU's documentation, survives import; the logic is not touched
    notice = NOTICE_BASE % NOTICE_NEW
    doc = document(m.get("project") or "Rungstone draft", [pou], [], notice)
    back, schema_result = check(doc, out, m["name"], schema)
    got = gd.routine_graphs(back)
    if len(got) != 1 or got[0].get("gaps") or semantic(got[0]) != semantic(net):
        raise DraftError("the written POU reads back differently from the model, nothing written")
    write_new(out, doc)
    return {"mode": "new", "written": given, "sha256": sha256_of(out), "pou": m["name"], "language": m["language"],
            "elements": len(net["nodes"]), "wires": len(net["wires"]), "graph_identical": True,
            "schema_check": schema_result or SCHEMA_NOT_RUN, "draft_marker": DRAFT_MARKER, "notice": notice}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rungstone experimental-plcopen new",
                                 description="Write one LD/FBD POU from a model as a TC6 2.01 draft (draft-only).")
    ap.add_argument("model")
    ap.add_argument("--out", required=True, help="new .xml file (never overwritten)")
    ap.add_argument("--schema", help="a TC6 XSD you supply; xmllint checks the draft against it")
    args = ap.parse_args(argv)
    try:
        res = new(args.model, args.out, args.schema)
    except DraftError as e:
        sys.stderr.write("experimental-plcopen: %s\n" % e)
        sys.exit(3)
    print(json.dumps(res))
    return res


if __name__ == "__main__":
    main()
