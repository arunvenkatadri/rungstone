"""
change_report.py - one report of what changed between a before and an after export, for a person to review.

The engineer exports the project before a change and again after it (made by an AI assistant driving the
vendor editor, by a colleague, or by themselves), and this script puts everything Rungstone can say about the
difference into one report:

- what needs the engineer's attention first: changes that touch interlocks, permissives, stops, guards or
  safety-related items, and review questions about conditions that no longer gate an output;
- textual logic that changed (Structured Text, SCL, ladder text), line by line;
- graphical logic that changed (LD, FBD, CFC, SFC, GRAPH): elements, parameters and wires, with a
  side-by-side before and after drawing per changed network when --svg-dir is given;
- tags, data types, declarations, tasks and I/O mapping that changed;
- what else the change can reach: other readers of every tag the changed logic writes, physical outputs it
  drives, and removed tags the after version still reads;
- the review questions from review_change.py;
- a separate list of everything that could not be read or compared (files in formats Rungstone does not read,
  parts of files read only in part, graphical content compared by fingerprint only, safety-related logic,
  and what Rungstone never compares), so no gap is silent.

It composes diff_exports.py, graph_diff.py, review_change.py and dependency_map.py and adds no analysis of
its own beyond sorting their results. It is read-only: the inputs are only read (their sha256 is recorded
before and after), git is only read through git_safe.py, nothing is written to a PLC, and the report files
are written only where -o, --md and --svg-dir say, never over an input or inside an input folder (a
.rungstone/ folder inside one is allowed). Safety-rated logic is excluded, as everywhere in Rungstone.

The report describes the change. It does not say whether the change is right: the engineer who owns it
decides. Every trace in it is traced by reading the exports, not simulated or hardware-tested.

Usage:
  python3 change_report.py BEFORE AFTER [--svg-dir DIR] [--md report.md] [-o report.json]
  python3 change_report.py --git REV_BEFORE [REV_AFTER] [--repo DIR] [--path P ...] [--svg-dir DIR] [--md ...] [-o ...]
      (BEFORE and AFTER are files or project folders; REV_AFTER defaults to the working tree)
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dependency_map as dm  # noqa: E402
import diff_exports as de  # noqa: E402
import git_safe  # noqa: E402
import graph_diff as gd  # noqa: E402
import parse_project as pp  # noqa: E402
import review_change as rc  # noqa: E402

TOOL = "rungstone/change_report"
LABEL = "traced by reading, not simulated or hardware-tested"
NOTE = ("This report describes what changed between the two exports. It does not say whether the change is "
        "right: the engineer who owns the change reviews it and decides. Everything in it is %s." % LABEL)

# formats parse_project.py names when it cannot read a file
NOT_READ_FORMATS = ("unknown", "unknown-xml", "binary-project", "refused-xml")
SAFETY_FORMATS = ("twinsafe",)
# names that read like a stop, an interlock, a permissive, a guard or a safety-related signal
ATTENTION_RE = re.compile(r"(?i)(stop|halt|abort|interlock|permissive|perm_|_perm\b|guard|e_?stop|emerg|"
                          r"light_?curtain|lockout|door|safe|trip|reset|bypass|override|inhibit|jog|manual|"
                          r"mute|muting)")
ATTENTION_CATEGORIES = ("safety", "interlock")
GRAPHICAL_LANGS = ("LD", "LAD", "FBD", "CFC", "SFC", "GRAPH", "NWL", "RLL")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- inputs

def walk(paths):
    """(PLC files the diff reads, other files found in the folders) for one side. Skipped folders (.git,
    .rungstone, TwinCAT build output) are left out of both lists, as in diff_exports.py."""
    plc, other = [], []
    for p in paths:
        if os.path.isdir(p):
            for dp, dns, fns in os.walk(p):
                dns[:] = sorted(d for d in dns if d not in de.SKIP_DIRS and not d.startswith("."))
                for f in sorted(fns):
                    if f.startswith("."):
                        continue
                    (plc if f.lower().endswith(de.PLC_EXT) else other).append(os.path.join(dp, f))
        else:
            plc.append(p)
    return plc, other


def other_file_reason(path):
    """Why a file found in a folder is not read: a binary vendor project (with how to export it), a safety
    project file, or a file type the diff does not compare."""
    pr = pp.parse_file(path, pp.Ctx([])) if os.path.splitext(path)[1].lower() in BINARY_EXT else None
    if pr is not None:
        if pr.get("format") in SAFETY_FORMATS:
            return "safety", "safety project file (excluded on purpose, never read)"
        return "not_read", " ".join(pr.get("warnings") or []) or "binary project archive"
    return "not_read", "%s files are not compared by this report (it compares PLC project exports; HMI/SCADA files, " \
                       "documents and other files are left out)" % (os.path.splitext(path)[1] or "extension-less")


# extensions parse_project.py answers for without reading the file
BINARY_EXT = (".acd", ".rss", ".ap17", ".ap18", ".ap19", ".ap20", ".zap17", ".zap18", ".project", ".s7p",
              ".sal", ".splcproj", ".tsc")


def outside_inputs(target, inputs, what):
    """Refuse an output path that is an input file or lies inside an input folder (a .rungstone/ folder inside
    one is allowed): the report never writes over or into the exports it reads."""
    t = os.path.realpath(os.path.abspath(target))
    for p in inputs:
        r = os.path.realpath(os.path.abspath(p))
        if t == r:
            raise SystemExit("%s %s is one of the inputs; write the report somewhere else" % (what, target))
        if os.path.isdir(r) and de.inside(t, r):
            rel = os.path.relpath(t, r).replace("\\", "/").split("/")
            if ".rungstone" not in rel:
                raise SystemExit("%s %s is inside the input folder %s; write the report outside it (or under "
                                 "its .rungstone/ folder)" % (what, target, p))


# ---------------------------------------------------------------- the report

def file_status(pr):
    fmt = pr.get("format")
    if fmt in NOT_READ_FORMATS:
        return "not read"
    if fmt in SAFETY_FORMATS:
        return "safety (excluded)"
    if pr.get("warnings"):
        return "partly read"
    return "read"


def gap(kind, side, what, why):
    return {"kind": kind, "side": side, "what": what, "why": why}


def collect_gaps(seen, others, listing, git_others, res):
    """Everything that could not be read or compared, by kind: not_read, partly_read, safety_excluded,
    never_compared."""
    out = []
    for side, projects in (("before", seen[0]), ("after", seen[1])):
        for pr in projects:
            st = file_status(pr)
            name = pr.get("_label") or pr.get("file")
            if st == "not read":
                out.append(gap("not_read", side, name, " ".join(pr.get("warnings") or []) or
                               "format not recognised (%s)" % pr.get("format")))
            elif st == "safety (excluded)":
                out.append(gap("safety_excluded", side, name, "safety project file (excluded on purpose, never read)"))
            elif st == "partly read":
                for w in pr["warnings"]:
                    out.append(gap("partly_read", side, name, w))
            for t in pr.get("third_party") or []:
                if "protected" in (t.get("evidence") or ""):
                    out.append(gap("partly_read", side, "%s (%s)" % (t.get("name"), name),
                                   "%s %s is protected; its logic is not read or compared" % (t.get("kind") or "block",
                                                                                              t.get("name"))))
    for side, files in (("before", others[0]), ("after", others[1])):
        for f in files:
            kind, why = other_file_reason(f["path"])
            out.append(gap("safety_excluded" if kind == "safety" else "not_read", side, f["label"], why))
    for x in listing or []:
        if str(x.get("status", "")).startswith("skipped"):
            out.append(gap("not_read", "both", x.get("path"), x["status"]))
    for st, a, b in git_others or []:
        kind, why = other_file_reason(b or a)
        out.append(gap("safety_excluded" if kind == "safety" else "not_read", "both", b or a,
                       "%s between the revisions; %s" % (st, why)))
    for c in res["routines"]["changed"]:
        if "content_digest" in (c.get("meta") or {}):
            v = c["meta"]["content_digest"]
            out.append(gap("partly_read", "both", c["routine"],
                           "graphical (%s) content changed (fingerprint %s -> %s) but is not read: open both versions "
                           "in the vendor editor, or export the POU as PLCopen XML for an element-by-element "
                           "comparison" % (de.graphical_label(c.get("language")), v["old"], v["new"])))
        for d in c.get("graph") or []:
            for g in d.get("gaps") or []:
                out.append(gap("partly_read", "both", "%s %s %s" % (c["routine"], d.get("kind") or "network",
                                                                   d["new"] if d.get("new") is not None else d.get("old")),
                               "not read from the export, so not compared: %s" % g))
    # IEC 61499 basic FBs: the diff compares algorithms and the interface, not the execution control chart
    eccs = ({}, {})
    for i, projects in enumerate(seen):
        for pr in projects:
            for r in pr.get("routines") or []:
                if "ecc" in r:
                    eccs[i][r.get("name")] = r["ecc"]
    for n in sorted(set(eccs[0]).union(eccs[1]), key=str):
        differs = n in eccs[0] and n in eccs[1] and eccs[0][n] != eccs[1][n]
        out.append(gap("partly_read", "both", n, "IEC 61499 execution control chart (ECC): its states and transitions are "
                       "read but not compared by this report%s" % (
                           "; they differ between before and after, so open both in 4diac" if differs else "")))
    for s in res.get("safety") or []:
        out.append(gap("safety_excluded", "both", s["name"], "%s; %s" % (s.get("reason") or "safety-related",
                                                                          s["change"])))
    for x in res.get("not_compared") or []:
        out.append(gap("never_compared", "both", None, x))
    uniq, keys = [], set()
    for g in out:
        k = (g["kind"], g["side"], g["what"], g["why"])
        if k not in keys:
            keys.add(k)
            uniq.append(g)
    # a file read on both sides with the same warning is one gap, not two
    merged = []
    for g in uniq:
        twin = next((m for m in merged if m["kind"] == g["kind"] and m["why"] == g["why"] and m["side"] != "both"
                     and m["side"] != g["side"] and base(m["what"]) == base(g["what"])), None)
        if twin:
            twin["side"] = "both"
            continue
        merged.append(g)
    return merged


def base(p):
    return os.path.basename(str(p or "").rstrip("/\\"))


def names_in(lines):
    return rc.idents(lines)


def attention_items(res, questions):
    """Changes the engineer should look at first: review questions about safety-related items and conditions
    that no longer gate something, safety-related items that changed or were not compared, and any changed
    logic, tag or type whose names read like a stop, an interlock, a permissive, a guard or a bypass."""
    out, seen = [], set()

    def add(where, why, ref=None):
        key = (where, why)
        if key not in seen:
            seen.add(key)
            out.append({"where": where, "why": why, "ref": ref})
    asked_safety = set(q["where"] for q in questions if q["category"] == "safety")
    for s in res.get("safety") or []:
        if not s["change"].startswith("unchanged") and s["name"] not in asked_safety:
            add(s["name"], "Safety-related item, %s. Rungstone does not read it; the safety team reviews any change "
                "to it in the vendor's safety tools." % s["change"])
    for q in questions:
        if q["category"] in ATTENTION_CATEGORIES:
            add(q["where"], q["question"], q["id"])
    asked = set(x["where"] for x in out)
    for c in res["routines"]["changed"]:
        for h in c["hunks"]:
            if h["op"] == "comment" or rc.where(c["routine"], h) in asked:
                continue
            hit = sorted(n for n in names_in((h.get("old") or []) + (h.get("new") or [])) if ATTENTION_RE.search(n))
            if hit:
                add(rc.where(c["routine"], h), "This change is in logic that reads or writes %s, whose names read "
                    "like a stop, interlock, permissive, guard or bypass signal." % ", ".join("`%s`" % n for n in hit))
        for d in c.get("graph") or []:
            if d.get("layout_only") or rc.graph_where(c["routine"], d) in asked:
                continue
            els = [e["element"] for k in ("added", "removed", "changed") for e in d["elements"][k]]
            els += [x["element"] for x in d.get("drives") or []]
            hit = sorted(set(e.split(" ", 1)[1] if " " in e else e for e in els if ATTENTION_RE.search(e)))
            if hit:
                add(rc.graph_where(c["routine"], d), "Graphical elements that read like a stop, interlock, "
                    "permissive, guard or bypass signal changed here: %s." % ", ".join("`%s`" % n for n in hit))
    for key, verb in (("added", "added"), ("removed", "removed"), ("changed", "changed")):
        for t in res["tags"][key]:
            if ATTENTION_RE.search(t["name"]):
                add(("%s %s" % (t.get("scope") or "", t["name"])).strip(), "Tag `%s` was %s; its name reads like a "
                    "stop, interlock, permissive, guard or bypass signal." % (t["name"], verb))
    return out


def reach(res, after_projects):
    """What else the change can reach: readers of written tags, outputs driven, and removed tags or POUs the
    after version still names."""
    still = []
    gone = [(t["name"], t.get("scope") or "") for t in res["tags"]["removed"]]
    gone += [(r["routine"].split("/")[-1], "") for r in res["routines"]["removed"]]
    if gone and after_projects:
        dep = dm.analyse(after_projects, [])
        for name, scope in gone:
            low = name.lower()
            hits = [t for t in dep["tags"] if t["tag"].lower() == low or t["tag"].lower().endswith("." + low)]
            rd = sorted(set(r for t in hits for r in (t.get("readers") or []) + (t.get("writers") or [])))
            if rd:
                still.append({"name": name, "scope": scope, "still_used_by": rd[:12]})
    return {"affects": res.get("affects") or [], "outputs_written": res.get("outputs_written") or [],
            "removed_still_used": still}


def split_logic(res):
    textual, graphical = [], []
    for c in res["routines"]["changed"]:
        g = bool(c.get("graph")) or "content_digest" in (c.get("meta") or {}) or \
            (c.get("language") or "").upper() in GRAPHICAL_LANGS
        (graphical if g else textual).append(c)
    return textual, graphical


def build(res, seen, others, listing, git_others, inputs, before, after, mode, svg_dir):
    review = rc.review(res)
    questions = review["questions"]
    textual, graphical = split_logic(res)
    gaps = collect_gaps(seen, others, listing, git_others, res)
    after_projects = [pr for pr in seen[1] if pr.get("format") not in de.DROP_FORMATS]
    attention = attention_items(res, questions)
    sm = res["summary"]
    changes = any(v for k, v in sm.items() if k != "safety_items" and isinstance(v, int) and not isinstance(v, bool)) \
        or bool(sm.get("graph_changes")) or bool(res.get("third_party")) \
        or any(s["change"] in ("added", "removed") or s["change"].startswith("changed") for s in res.get("safety") or [])
    by_kind = dict((k, sum(1 for g in gaps if g["kind"] == k)) for k in
                   ("not_read", "partly_read", "safety_excluded", "never_compared"))
    return {
        "tool": TOOL, "version": 1, "mode": mode, "before": before, "after": after, "note": NOTE, "label": LABEL,
        "summary": {"changed": changes, "attention": len(attention), "questions": len(questions),
                    "textual_routines_changed": len(textual), "graphical_routines_changed": len(graphical),
                    "routines_added": sm["routines_added"], "routines_removed": sm["routines_removed"],
                    "tags_added": sm["tags_added"], "tags_removed": sm["tags_removed"],
                    "tags_changed": sm["tags_changed"], "data_types_changed": sm.get("data_types_changed", 0),
                    "declarations_changed": sm.get("declarations_changed", 0), "tasks_changed": sm["tasks_changed"],
                    "io_links_changed": sm.get("io_links_changed", 0), "graph_changes": sm.get("graph_changes") or {},
                    "gaps": by_kind},
        "attention": attention,
        "logic": {"textual": textual, "graphical": graphical,
                  "added": res["routines"]["added"], "removed": res["routines"]["removed"]},
        "drawings": res.get("drawings") or [], "drawings_written": bool(svg_dir),
        "data": {"tags": res["tags"], "data_types": res["data_types"], "declarations": res.get("declarations") or [],
                 "tasks": res["tasks"], "io_links": res.get("io_links") or {}, "third_party": res.get("third_party") or []},
        "reach": reach(res, after_projects),
        "questions": questions,
        "gaps": gaps,
        "inputs": inputs,
        "files": listing,
    }


# ---------------------------------------------------------------- Markdown

def rel(path, link_base):
    if not link_base:
        return path
    try:
        return os.path.relpath(path, link_base).replace("\\", "/")
    except ValueError:
        return path


def cell(v):
    return str(v if v is not None else "").replace("|", "\\|").replace("\n", " ")


GAP_TITLES = [
    ("not_read", "Not read", "Files Rungstone could not read, so nothing in them was compared."),
    ("partly_read", "Read in part", "Files or parts of the logic that were read only in part; what was not read was "
                                    "not compared."),
    ("safety_excluded", "Safety-related logic (excluded on purpose)",
     "Never read, shown or compared. If any of it may have changed, the safety team reviews it in the vendor's "
     "safety tools."),
    ("never_compared", "Never compared by Rungstone", "What this kind of report does not cover for any project."),
]


def to_markdown(r, link_base=None):
    s = r["summary"]
    out = ["# What changed: %s -> %s" % (r["before"], r["after"]), "", r["note"], ""]
    g = s["gaps"]
    out += ["- Needs the engineer's attention: **%d**" % s["attention"],
            "- Could not read or compare: **%d** item(s) (%d file(s) not read, %d read in part, %d safety-related "
            "item(s) excluded), listed under *Could not read or compare*" % (
                g["not_read"] + g["partly_read"] + g["safety_excluded"], g["not_read"], g["partly_read"],
                g["safety_excluded"]),
            "- Logic: %d textual and %d graphical POU(s)/routine(s) changed, %d added, %d removed" % (
                s["textual_routines_changed"], s["graphical_routines_changed"], s["routines_added"], s["routines_removed"]),
            "- Data: %d tag(s) added, %d removed, %d changed; %d data type change(s); %d declaration(s) changed; "
            "%d task change(s); %d I/O mapping change(s)" % (
                s["tags_added"], s["tags_removed"], s["tags_changed"], s["data_types_changed"],
                s["declarations_changed"], s["tasks_changed"], s["io_links_changed"]),
            "- Review questions: %d" % s["questions"], ""]
    if not s["changed"]:
        out += ["No differences in what Rungstone compares. That covers only what it read: see *Could not read or "
                "compare*.", ""]

    out += ["## Needs the engineer's attention", ""]
    if r["attention"]:
        out += ["Changes that touch interlocks, permissives, stops, guards, bypasses or safety-related items. Look at "
                "these first.", ""]
        for i, a in enumerate(r["attention"], 1):
            out.append("%d. **%s**: %s%s" % (i, a["where"], a["why"], " (%s)" % a["ref"] if a.get("ref") else ""))
        out.append("")
    else:
        out += ["The rules found no change touching interlocks, permissives, stops, guards, bypasses or "
                "safety-related items. That is a statement about names and rules, not about the machine: read the "
                "changes below.", ""]

    out += ["## Could not read or compare", ""]
    for kind, title, intro in GAP_TITLES:
        items = [x for x in r["gaps"] if x["kind"] == kind]
        if not items:
            continue
        out += ["### %s" % title, "", intro, ""]
        for x in items:
            out.append("- %s%s" % ("`%s` (%s): " % (x["what"], x["side"]) if x["what"] else "", x["why"]))
        out.append("")

    lg = r["logic"]
    out += ["## Textual logic changes", ""]
    if not lg["textual"]:
        out += ["None.", ""]
    for c in lg["textual"]:
        out += ["### %s%s" % (c["routine"], " (%s)" % c["language"] if c.get("language") else ""), ""]
        out += routine_body(c)
    out += ["## Graphical logic changes", ""]
    if not lg["graphical"]:
        out += ["None.", ""]
    for c in lg["graphical"]:
        out += ["### %s (%s)" % (c["routine"], de.graphical_label(c.get("language"))), ""]
        if c.get("graph"):
            out += ["Element by element and wire by wire:", ""] + gd.markdown(c["routine"], c["graph"]) + [""]
            for d in c["graph"]:
                if d.get("svg"):
                    w = "%s %s" % (d.get("kind") or "network", d["new"] if d.get("new") is not None else d.get("old"))
                    out += ["Before and after, %s (Rungstone's redrawing, not the vendor editor view):" % w, "",
                            "![%s %s, before and after](%s)" % (c["routine"], w, rel(d["svg"], link_base)), ""]
            if not r["drawings_written"]:
                out += ["(No drawings: run with --svg-dir DIR for a side-by-side redrawing of each changed network.)", ""]
        if "content_digest" in (c.get("meta") or {}):
            out += ["Changed, but its graphical content is not read (see *Could not read or compare*). Open both "
                    "versions in the vendor editor.", ""]
        out += routine_body(c, graph=True)
    for label, key in (("Added", "added"), ("Removed", "removed")):
        if lg[key]:
            out += ["## %s POUs / routines" % label, ""]
            out += ["- `%s` (%s, %d items)%s" % (x["routine"], x.get("kind") or "", x["items"],
                                                 ": writes " + ", ".join("`%s`" % w for w in x["writes"])
                                                 if x["writes"] else "") for x in lg[key]] + [""]

    out += data_section(r["data"])
    out += reach_section(r["reach"])

    out += ["## Review questions", "",
            "Questions for the engineer who owns the change, not findings (from review_change.py; the evidence is in "
            "the sections above).", ""]
    if not r["questions"]:
        out += ["None came up from the rules. That says nothing about whether the change does what it should.", ""]
    for q in r["questions"]:
        out.append("- **%s** (%s, %s): %s" % (q["id"], q["category"], q["where"], q["question"]))
    out.append("")

    out += ["## Inputs", "", "Each input was read only; its sha256 was taken before and after the report.", "",
            "| Side | File | Format | Read | sha256 |", "|---|---|---|---|---|"]
    if not r["inputs"]:
        out.append("| | (no PLC file differs) | | | |")
    for x in r["inputs"]:
        out.append("| %s | %s | %s | %s | `%s` |" % (x["side"], cell(x["path"]), cell(x.get("format") or ""),
                                                    x["status"], (x.get("sha256") or "")[:16]))
    out += ["", "## How this report was made", "",
            "- Rungstone read the two exports (%s) and compared what it read. Nothing was written to a PLC, and the "
            "input files were not changed." % ("git revisions, read through git_safe.py" if r["mode"] == "git"
                                               else "files and folders"),
            "- The report lists changes and questions. It does not say whether the change is right, and it is %s."
            % LABEL,
            "- Drawings are Rungstone's redrawings of the exported graph, not the vendor editor view.",
            "- Safety-rated logic is excluded from every Rungstone workflow."]
    return "\n".join(out) + "\n"


def routine_body(c, graph=False):
    out = []
    for g in c.get("graph_gaps") or []:
        out.append("- %s" % g)
    for k, v in (c.get("meta") or {}).items():
        if k != "content_digest":
            out.append("- %s: %s -> %s" % (k, v["old"], v["new"]))
    for i in c.get("interface") or []:
        out.append("- Declaration `%s`: %s -> %s" % (i["name"], i["old"] or "(none)", i["new"] or "(removed)"))
    for h in c["hunks"]:
        nums = [x["number"] for x in (h["new"] or h["old"])]
        where = "%s %s" % (h["kind"], nums[0] if len(nums) == 1 else "%s-%s" % (nums[0], nums[-1])) if nums else h["kind"]
        if h["op"] == "comment":
            out.append("- %s comment: \"%s\" -> \"%s\"" % (where, h["old"][0]["comment"] or "", h["new"][0]["comment"] or ""))
            continue
        out += ["", "**%s %s**%s%s" % (h["op"].capitalize(), where,
                                      " (the graph above, as text)" if graph and h["kind"] == "network" else "",
                                      " (writes: %s)" % ", ".join(h["writes"]) if h.get("writes") else ""),
                "```diff"]
        if h["old"]:
            out.append(de.code(h["old"], "-"))
        if h["new"]:
            out.append(de.code(h["new"], "+"))
        out.append("```")
    return out + [""]


def data_section(d):
    out = ["## Tags, data types and declarations", ""]
    t = d["tags"]
    empty = True
    if t["added"] or t["removed"] or t["changed"]:
        empty = False
        out += ["| Change | Tag | Scope | Detail |", "|---|---|---|---|"]
        for x in t["added"]:
            out.append("| added | %s | %s | %s |" % (cell(x["name"]), cell(x.get("scope")), cell(de.tag_detail(x))))
        for x in t["removed"]:
            out.append("| removed | %s | %s | %s |" % (cell(x["name"]), cell(x.get("scope")), cell(de.tag_detail(x))))
        for x in t["changed"]:
            out.append("| changed | %s | %s | %s |" % (cell(x["name"]), cell(x.get("scope")), cell("; ".join(
                "%s: %s -> %s" % (k, v["old"], v["new"]) for k, v in sorted(x["changes"].items())))))
        out.append("")
    dt = d["data_types"]
    if dt["added"] or dt["removed"] or dt["changed"]:
        empty = False
        out += ["Data types:", ""] + ["- added: `%s`" % x for x in dt["added"]] + ["- removed: `%s`" % x for x in dt["removed"]]
        for x in dt["changed"]:
            out.append("- `%s`: %s" % (x["name"], "; ".join("%s %s -> %s" % (m["name"], m["old"] or "(none)",
                                                                            m["new"] or "(removed)") for m in x["members"])))
        out.append("")
    if d["tasks"]:
        empty = False
        out += ["Tasks:", ""]
        for x in d["tasks"]:
            if not x["old"] or not x["new"]:
                out.append("- %s: %s" % (x["name"], "added" if x["new"] else "removed"))
                continue
            out.append("- %s: %s" % (x["name"], "; ".join("%s %s -> %s" % (k, x["old"].get(k), x["new"].get(k))
                                                          for k in sorted(set(x["old"]).union(x["new"]))
                                                          if x["old"].get(k) != x["new"].get(k))))
        out.append("")
    io = d["io_links"]
    if any(io.values()):
        empty = False
        out += ["I/O mapping:", "", "| Change | PLC variable | Device channel |", "|---|---|---|"]
        out += ["| linked | %s | %s |" % (cell(x["plc"]), cell("; ".join(x["device"]))) for x in io.get("added", [])]
        out += ["| unlinked | %s | %s |" % (cell(x["plc"]), cell("; ".join(x["device"]))) for x in io.get("removed", [])]
        out += ["| moved | %s | %s -> %s |" % (cell(x["plc"]), cell("; ".join(x["old"])), cell("; ".join(x["new"])))
                for x in io.get("changed", [])]
        out.append("")
    if d["declarations"]:
        empty = False
        out += ["Declarations (initial values, comments and pragmas included):", ""]
        for x in d["declarations"]:
            out += ["**%s %s**" % (x["kind"], x["object"]), "```diff"]
            for h in x["hunks"]:
                if h["old"]:
                    out.append(de.code(h["old"], "-"))
                if h["new"]:
                    out.append(de.code(h["new"], "+"))
            out += ["```", ""]
    if d["third_party"]:
        empty = False
        out += ["Library / OEM code:", ""] + ["- `%s` %s" % (x["name"], x["change"]) for x in d["third_party"]] + [""]
    if empty:
        out += ["None.", ""]
    return out


def reach_section(rr):
    out = ["## What else the change can reach", "",
           "Found by reading the after version: where else each tag written by changed logic is read, and what "
           "still names a removed tag or POU. Communications, HMI files, indirect addressing and other projects "
           "are not seen.", ""]
    if rr["outputs_written"]:
        out += ["Outputs the changed logic writes: " + "; ".join("`%s` (%s)" % (o["tag"], o["kind"])
                                                                for o in rr["outputs_written"]), ""]
    if rr["affects"]:
        out += ["| Tag written by changed logic | Changed in | Also read by |", "|---|---|---|"]
        out += ["| %s | %s | %s |" % (cell(a["tag"]), cell("; ".join(a["changed_in"])),
                                      cell("; ".join(a["read_by"]) or "nothing else Rungstone read"))
                for a in rr["affects"]]
        out.append("")
    if rr["removed_still_used"]:
        out += ["Removed, but the after version still names it:", ""]
        out += ["- `%s`: %s" % (x["name"], "; ".join(x["still_used_by"])) for x in rr["removed_still_used"]] + [""]
    if not (rr["outputs_written"] or rr["affects"] or rr["removed_still_used"]):
        out += ["Nothing found.", ""]
    return out


# ---------------------------------------------------------------- driver

def describe_inputs(side, files, projects, labels, hashes):
    by_file = dict((pr.get("file"), pr) for pr in projects)
    out = []
    for f in files:
        pr = by_file.get(f)
        out.append({"side": side, "path": labels.get(f, f), "format": pr.get("format") if pr else None,
                    "status": file_status(pr) if pr else "not read", "sha256": hashes.get(f)})
    return out


def note_bytes(report):
    """For a file that was not read (or read in part), say whether its bytes differ between the two sides: a
    changed file nobody could read is the gap that matters most."""
    sides = {}
    for x in report["inputs"]:
        sides.setdefault(x["path"], {})[x["side"]] = x.get("sha256")
    for g in report["gaps"]:
        if g["kind"] not in ("not_read", "partly_read") or g["what"] not in sides:
            continue
        h = sides[g["what"]]
        if "before" in h and "after" in h:
            g["bytes"] = "differ" if h["before"] != h["after"] else "same"
            g["why"] += (" The file's bytes differ between before and after, so it changed: review it in its own "
                         "tool." if g["bytes"] == "differ" else " Same bytes before and after.")
        else:
            g["bytes"] = "only " + ("before" if "before" in h else "after")
            g["why"] += " The file is only in the %s export." % ("before" if "before" in h else "after")


def run_files(a):
    plc_b, oth_b = walk([a.before])
    plc_a, oth_a = walk([a.after])
    all_files = plc_b + oth_b + plc_a + oth_a
    for f in all_files:
        if not os.path.exists(f):
            raise SystemExit("no such file or folder: %s" % f)
    hashes = dict((f, sha256(f)) for f in all_files)
    seen = ([], [])
    res = de.run(plc_b, plc_a, a.allow_suspected, a.context, None, a.svg_dir,
                 (base(a.before) or "before", base(a.after) or "after"), seen=seen)
    changed = [f for f in all_files if not os.path.exists(f) or sha256(f) != hashes[f]]
    labels = {}
    for root, files in ((a.before, plc_b + oth_b), (a.after, plc_a + oth_a)):
        for f in files:
            labels[f] = os.path.relpath(f, root).replace("\\", "/") if os.path.isdir(root) else os.path.basename(f)
    for pr in seen[0] + seen[1]:
        pr["_label"] = labels.get(pr.get("file"), pr.get("file"))
    inputs = describe_inputs("before", plc_b, seen[0], labels, hashes) + \
        describe_inputs("after", plc_a, seen[1], labels, hashes)
    inputs += [{"side": "before", "path": labels[f], "format": None, "status": "not read", "sha256": hashes[f]}
               for f in oth_b]
    inputs += [{"side": "after", "path": labels[f], "format": None, "status": "not read", "sha256": hashes[f]}
               for f in oth_a]
    inputs.sort(key=lambda x: (x["side"] != "before", x["path"]))
    others = ([{"path": f, "label": labels[f]} for f in oth_b], [{"path": f, "label": labels[f]} for f in oth_a])
    report = build(res, seen, others, None, None, inputs, a.before, a.after, "files", a.svg_dir)
    note_bytes(report)
    for f in changed:
        report["gaps"].insert(0, gap("not_read", "both", f, "this input changed while it was being read; run the "
                                                           "report again on a stable copy"))
    return report


def run_git(a):
    if len(a.git) > 2 or a.before or a.after:
        raise SystemExit("--git takes one or two revisions and no BEFORE/AFTER paths")
    rev_b, rev_a = a.git[0], (a.git[1] if len(a.git) > 1 else None)
    tmp = tempfile.mkdtemp(prefix="rungstone-change-")
    try:
        of, nf, cf, listing = de.git_sides(a.repo, rev_b, rev_a, a.path, tmp)
        top = de.git(a.repo, "rev-parse", "--show-toplevel").decode().strip()
        sb = de.resolve_rev(top, rev_b)
        sa = de.resolve_rev(top, rev_a) if rev_a else None
        git_others = de.git_changes(top, sb, sa, a.path, wanted=lambda n: bool(n) and not de.wanted(n) and not any(
            part in de.SKIP_DIRS for part in n.replace("\\", "/").split("/")[:-1]))
        hashes = dict((f, sha256(f)) for f in of + nf)
        seen = ([], [])
        res = de.run(of, nf, a.allow_suspected, a.context, cf, a.svg_dir, (rev_b, rev_a or "working tree"), seen=seen)
        labels = dict((f, os.path.relpath(f, os.path.join(tmp, side)).replace("\\", "/"))
                      for side, fs in (("old", of), ("new", nf)) for f in fs)
        for pr in seen[0] + seen[1]:
            pr["_label"] = labels.get(pr.get("file"), pr.get("file"))
        inputs = describe_inputs("before", of, seen[0], labels, hashes) + describe_inputs("after", nf, seen[1], labels, hashes)
        report = build(res, seen, ([], []), listing, git_others, inputs, rev_b, rev_a or "working tree", "git", a.svg_dir)
        status = dict((x.get("path"), x.get("status")) for x in listing)
        for g in report["gaps"]:
            if g["kind"] in ("not_read", "partly_read") and g["what"] in status and \
                    not str(status[g["what"]]).startswith("skipped"):
                g["why"] += " This file is %s between the revisions: review it in its own tool." % status[g["what"]]
        for pr in seen[0] + seen[1]:
            pr.pop("_label", None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("before", nargs="?", help="the export before the change: a file or a project folder")
    ap.add_argument("after", nargs="?", help="the export after the change: a file or a project folder")
    ap.add_argument("--git", nargs="+", metavar="REV", help="compare two git revisions (one: against the working tree)")
    ap.add_argument("--repo", default=".", help="repository for --git (default: current folder)")
    ap.add_argument("--path", action="append", default=[], help="with --git: only these folders or files")
    ap.add_argument("--svg-dir", help="write a side-by-side before/after SVG of each changed graphical network here")
    ap.add_argument("--md", help="write the Markdown report here")
    ap.add_argument("-o", "--out", help="write the JSON report here")
    ap.add_argument("--link-base", help="folder the Markdown's drawing links are relative to (default: the --md folder)")
    ap.add_argument("--context", type=int, default=1)
    ap.add_argument("--allow-suspected", action="append", default=[])
    a = ap.parse_args(argv)
    if a.git:
        inputs = [a.repo]
    elif a.before and a.after:
        inputs = [a.before, a.after]
    else:
        ap.error("give BEFORE and AFTER (files or folders), or --git REV [REV]")
    for what, p in (("--md", a.md), ("-o", a.out), ("--svg-dir", a.svg_dir)):
        if p:
            outside_inputs(p, inputs, what)
    if a.git:
        git_safe.check_repo(a.repo)
        report = run_git(a)
    else:
        report = run_files(a)
    link_base = a.link_base or (os.path.dirname(os.path.abspath(a.md)) if a.md else None)
    if a.md:
        os.makedirs(os.path.dirname(os.path.abspath(a.md)), exist_ok=True)
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(to_markdown(report, link_base))
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(json.dumps({"written": a.out, "md": a.md, "summary": report["summary"]}))
    else:
        print(text)


if __name__ == "__main__":
    main()
