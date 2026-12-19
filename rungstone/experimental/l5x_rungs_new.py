"""
l5x_rungs_new.py - EXPERIMENTAL, DRAFT-ONLY: write Logix ladder rungs from a graph model (rungstone/graph@1 RLL
networks in a JSON file) into a rung-level .L5X draft for an engineer to review.

Draft-only, and left out of a release (see rungstone/experimental/__init__.py): real Studio 5000 rung exports always
carry the definitions of the tags, data types and add-on instructions their rungs use, and a model has none to
copy, so the file is shaped like no real export. Only an import trial in Studio 5000 settles it.

Every file this writes is an untested draft. It has not been imported into Studio 5000 Logix Designer and the rung
text has not been checked by Logix Designer. The engineer owns every decision about it.
"""

import argparse
import json
import sys

from rungstone.experimental import _scripts, sha256_of  # noqa: F401  (puts the readers on sys.path)
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
from rungstone.experimental.l5x_rungs import (  # noqa: E402
    DRAFT_MARKER, NOTICE, DraftError, compare, refuse_safety_io, unmark, l5x_document, new_output, placeholder_rungs, refuse_safety, reread_text, rung_text,
    write_new)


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
    given, out = out, new_output(out, [model_path])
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
    if any(DRAFT_MARKER in (net.get("comment") or "") for net in nets):
        raise DraftError("a model comment already holds Rungstone's draft marker; remove it first")
    unsure = refuse_safety_io(None, nets)   # no export to resolve names in: every name is listed as not established
    rungs = [{"number": net["number"], "text": rung_text(net), "comment": net.get("comment")} for net in nets]
    doc = l5x_document(controller or "Controller", program, routine, rungs, software_revision)
    back = reread_text(doc, out, program, routine)
    diffs = unmark(back) + compare(nets, gd.routine_graphs(back))
    if diffs:
        raise DraftError("the written rungs do not read back as the model, nothing written: " + "; ".join(diffs))
    write_new(out, doc)
    return {"mode": "new", "sha256": sha256_of(out), "written": given, "routine": "%s/%s" % (program, routine), "rungs": len(rungs),
            "graphs_identical": True, "rung_text": [r["text"] for r in rungs],
            "rungs_with_placeholder_operands": placeholder_rungs(nets), "context": {}, "not_established": unsure,
            "draft_marker": DRAFT_MARKER, "notice": NOTICE}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rungstone experimental-l5x-rungs new",
                                 description="Write rungs from a graph model as a rung-level draft (draft-only).")
    ap.add_argument("model")
    ap.add_argument("--program", required=True)
    ap.add_argument("--routine", required=True)
    ap.add_argument("--software-revision", required=True, help="the Logix Designer version of the target project, e.g. 33.01")
    ap.add_argument("--controller", help="controller name for the context element (default: Controller)")
    ap.add_argument("--out", required=True, help="new .L5X file (never overwritten)")
    args = ap.parse_args(argv)
    try:
        res = new(args.model, args.program, args.routine, args.software_revision, args.out, args.controller)
    except DraftError as e:
        sys.stderr.write("experimental-l5x-rungs: %s\n" % e)
        sys.exit(3)
    print(json.dumps(res))
    return res


if __name__ == "__main__":
    main()
