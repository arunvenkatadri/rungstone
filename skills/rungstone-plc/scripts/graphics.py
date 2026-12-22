"""
graphics.py - read the graphical logic of PLC exports as exact graphs and redraw it as SVG.

Reads anything parse_project.py reads (safety-rated logic is excluded there and never drawn) and writes,
into the output folder only:

  graph.json   every graphical network (ladder rungs, FBD sheets and networks, CFC bodies, SFC/GRAPH charts)
               in Rungstone's vendor-neutral graph form (schema rungstone/graph@1): elements, pins, wires with
               source and target pins, positions where the export has them, execution order where the export
               defines it, and "gaps": anything the export held that was not read (never guessed)
  <routine>_<network>.svg   one redrawing per network, labelled as a redrawing, not the vendor editor view
  index.md     what was drawn, the exact text of each network, and every gap, per routine

Nothing here writes a file a vendor tool can import: the drawings and the JSON are for reading and review.

Usage:
  python3 graphics.py FILE|FOLDER ... -o OUT_DIR [--routine NAME ...] [--allow-suspected NAME ...]
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import diff_exports as de  # noqa: E402
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import graph_svg as gs  # noqa: E402
import parse_project as pp  # noqa: E402
from _shared import mdtext as mt  # noqa: E402

SUPPORT = [
    ("Rockwell L5X", "RLL (ladder rungs)", "full", "From the rung text: every instruction, series step and branch. "
                                                   "Instruction behaviour beyond contacts and coils is not modelled."),
    ("Rockwell L5X", "FBD sheets", "full", "IRef/ORef, blocks, functions, AOI blocks, ICon/OCon across sheets, text boxes and "
                                          "every Wire with its pins. Not in the export: execution order and the values "
                                          "of unwired pins (tag data)."),
    ("Rockwell L5X", "SFC", "full", "Steps (with preset and limit expressions), transitions (ST conditions, or the BOOL "
                                    "tag that drives them), branches, stops, actions with presets and ST bodies. Plain "
                                    "presets live in tag data (not read); other languages are gaps."),
    ("Siemens SimaticML", "LAD and FBD (FlgNet)", "full", "Every Part, Call (with its parameters), operand (absolute "
                                                          "addresses, slices and indexes included), label, jump and Wire. No positions in the export, so the layout is computed."),
    ("Siemens SimaticML", "GRAPH", "partial", "Steps, transitions (conditions as LAD/FBD networks), branches, connections, "
                                              "jumps, actions, interlocks, supervisions and pre/post operations, in the "
                                              "wrappers real TIA exports use. Alarm settings are not read; anything not "
                                              "recognised is a gap."),
    ("PLCopen XML", "LD, FBD", "full", "All TC6 elements, pin negation and edges, routed wire points. Execution order "
                                      "only when every executing element has its own distinct executionOrderId."),
    ("PLCopen XML", "SFC", "partial", "Steps, macro steps with their bodies, transitions (inline ST, referenced, wired or "
                                      "negated conditions), divergences, jump steps, action blocks. Inline FBD/LD/IL "
                                      "conditions and action bodies are gaps."),
    ("PLCopen XML (CODESYS)", "CFC", "partial", "The CODESYS CFC body in addData, read like FBD. CODESYS-only elements "
                                                "are gaps."),
    ("TwinCAT native (.TcPOU)", "LD/FBD (NWL), SFC, CFC", "none", gm.twincat_gap("NWL").split(";")[0] + ". Export the "
                                                                    "POUs as PLCopen XML to get their graphs."),
]


def collect(projects, only=None):
    """[(routine id, source file, format, [graphs], text lines)] for every routine with graphical content."""
    out = []
    for pr in projects:
        for r in pr.get("routines", []):
            rid = r.get("id")
            if only and rid not in only and r.get("name") not in only:
                continue
            graphs = gd.routine_graphs(r)
            if graphs or r.get("graph_gaps"):
                out.append({"routine": rid, "file": pr.get("file"), "format": pr.get("format"),
                            "language": r.get("language"), "graphs": graphs, "gaps": r.get("graph_gaps") or []})
    return out


def write(items, out_dir, not_read=None):
    os.makedirs(out_dir, exist_ok=True)
    files = []
    md = ["# Graphical logic, redrawn", "",
          "Redrawings by Rungstone from the exports below, not the vendor editor view. Each network is read as an "
          "exact graph (elements, pins, wires); anything the export held that was not read is listed as a gap and "
          "nothing is guessed in its place. Check anything important in the vendor software.", ""]
    md += pp.not_read_md(not_read)
    counts = {}
    for it in items:
        counts[it["routine"]] = counts.get(it["routine"], 0) + 1
    for it in items:
        # the same routine read from two files (two versions) gets the file name in front, so nothing is overwritten
        prefix = "" if counts[it["routine"]] == 1 else gs.safe_name(os.path.splitext(os.path.basename(it["file"] or ""))[0]) + "_"
        md += ["## %s" % mt.code(it["routine"]), "", "%s (%s, %s)" % (
            mt.code(os.path.basename(it["file"] or "")), mt.key(it["format"]), mt.code(it["language"])), ""]
        for g in it["gaps"]:
            md.append("- Not read: %s" % mt.code(g))
        for net in it["graphs"]:
            name = "%s%s_%s.svg" % (prefix, gs.safe_name(it["routine"]), gs.safe_name(net.get("number")))
            path_ = os.path.join(out_dir, name)
            with open(path_, "w", encoding="utf-8") as f:
                f.write(gs.render(net, it["routine"], os.path.basename(it["file"] or "")))
            files.append(path_)
            text = gm.describe(it["graphs"], net)[0]
            body = [mt.fenced_line(x)[1] + mt.fenced_line(x)[0] for x in text.split("\n")]
            md += ["### %s" % mt.code(gs.title_of(net)), "", "Drawing: %s" % mt.code(name), ""] + mt.fence(body) + [""]
            for g in net.get("gaps", []):
                md.append("- Not read from the export: %s" % mt.code(g))
            if net.get("gaps"):
                md.append("")
    doc = {"schema": gm.SCHEMA, "tool": "rungstone/graphics",
           "note": "Exact graphs read from the exports. A redrawing, not the vendor editor view; gaps list what was not read.",
           "routines": [{"routine": it["routine"], "file": it["file"], "format": it["format"], "language": it["language"],
                         "gaps": it["gaps"], "networks": it["graphs"]} for it in items],
           "not_read": not_read or [],
           "support": [{"format": a, "content": b, "parsed": c, "detail": d} for a, b, c, d in SUPPORT]}
    gj = os.path.join(out_dir, "graph.json")
    with open(gj, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
    md += ["## What each format gives", "", "| Format | Content | Read | Detail |", "|---|---|---|---|"]
    md += ["| %s | %s | %s | %s |" % row for row in SUPPORT]
    ix = os.path.join(out_dir, "index.md")
    with open(ix, "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    return [gj, ix] + files


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--out", required=True, help="output folder (created; only files in it are written)")
    ap.add_argument("--routine", action="append", default=[], help="only this routine / POU (id or name; repeatable)")
    ap.add_argument("--allow-suspected", action="append", default=[])
    a = ap.parse_args(argv)
    if os.path.exists(a.out) and not os.path.isdir(a.out):
        ap.error("-o %s is a file, not a folder: give a folder for the drawings" % a.out)
    ctx = pp.Ctx(a.allow_suspected)
    projects = [pp.parse_file(f, ctx) for f in de.expand(a.files)]
    items = collect(projects, set(a.routine) or None)
    not_read = pp.not_read_items(projects)
    written = write(items, a.out, not_read)
    excluded = [e for pr in projects for e in pr.get("excluded_safety", [])]
    print(json.dumps({"written": len(written), "out": a.out, "routines": len(items), "not_read": not_read,
                      "networks": sum(len(i["graphs"]) for i in items),
                      "gaps": sum(len(n.get("gaps", [])) for i in items for n in i["graphs"]) + sum(len(i["gaps"]) for i in items),
                      "excluded_safety": sorted({e.get("name") for e in excluded})}))


if __name__ == "__main__":
    main()
