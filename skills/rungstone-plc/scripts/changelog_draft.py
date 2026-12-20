"""
changelog_draft.py - a short, dated changelog entry drafted from a what-changed report, for the engineer to edit.

A team that keeps its PLC exports in git with a changelog wants each commit's entry to say what changed. This
script turns the JSON report change_report.py (or `rungstone what-changed --json`) wrote into a Markdown draft:

- what changed per POU / routine, and in tags, data types, declarations, tasks and I/O mapping, in plain words;
- every item of the report's "Needs the engineer's attention" list, as questions, and the other review questions;
- everything the report lists as not read, read in part, excluded as safety-related or never compared.

It is derived only from that report: it runs no comparison of its own and adds no analysis. Nothing is dropped
from the attention list or the not-read list (tests/test_changelog_draft.py holds it to that). The draft says it
is a draft; it describes what changed and never says whether the change is right. The engineer edits it and
decides what goes into the changelog.

It writes only where -o says (or to standard output). It never writes into an existing changelog file, never
appends to any file, and never writes over the report it reads. Safety-rated logic stays excluded: the report
it reads never contains it.

Usage:
  python3 changelog_draft.py --report what-changed.json [--date YYYY-MM-DD] [-o draft.md]
"""

import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import graph_diff as gd  # noqa: E402

TOOL = "rungstone/change_report"
DRAFT_NOTE = ("**Draft for the engineer to edit.** Rungstone wrote it from the what-changed report of this change. "
              "It says what changed in what Rungstone read and asks the report's questions; it does not say whether "
              "the change is right, and it is not a record that anyone reviewed it. Edit it, answer or remove the "
              "questions, and copy what you keep into the changelog yourself: Rungstone never writes there.")
GAP_LABELS = {"not_read": "not read", "partly_read": "read in part", "safety_excluded": "safety-related, excluded",
              "never_compared": "never compared"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------- plain words per routine

def span(lines):
    nums = [x.get("number") for x in lines or [] if x.get("number") is not None]
    if not nums:
        return ""
    return " %s" % nums[0] if len(nums) == 1 else " %s-%s" % (nums[0], nums[-1])


def hunk_sentence(h):
    lines = h.get("new") or h.get("old") or []
    where = "%s%s" % (h.get("kind") or "part", span(lines))
    if h.get("op") == "comment":
        old = (h.get("old") or [{}])[0].get("comment") or ""
        new = (h.get("new") or [{}])[0].get("comment") or ""
        return "%s comment changed: \"%s\" -> \"%s\"" % (where, old, new)
    op = {"changed": "changed", "added": "added", "removed": "removed"}.get(h.get("op"), h.get("op") or "changed")
    if h.get("op") == "removed":
        where = "%s%s" % (h.get("kind") or "part", span(h.get("old")))
    s = "%s %s" % (where, op)
    if h.get("writes"):
        s += " (writes %s)" % ", ".join("`%s`" % w for w in h["writes"])
    for key, verb in (("writes_added", "now also writes"), ("writes_removed", "no longer writes")):
        if h.get(key):
            s += "; %s %s" % (verb, ", ".join("`%s`" % w for w in h[key]))
    return s


def graph_sentences(d):
    where = "%s %s" % (d.get("kind") or "network", d["new"] if d.get("new") is not None else d.get("old"))
    status = d.get("status")
    head = "%s: %s" % (where, gd.summary_line(d)) if status in ("changed", "moved") else \
        "%s %s (%s)" % (where, status, gd.summary_line(d))
    out = [head]
    if status != "changed":
        return out
    els = d.get("elements") or {}
    for grp in ("added", "removed"):
        names = [e["element"] for e in els.get(grp) or []]
        if names:
            out.append("%s: %s" % (grp, ", ".join("`%s`" % n for n in names)))
    for e in els.get("changed") or []:
        out.append("changed `%s`: %s" % (e["element"], gd.describe_change(e)))
    for x in d.get("drives") or []:
        out.append("what drives %s.%s changed: `%s` before, `%s` now" % (
            x["element"], x["pin"], x.get("old") or "not connected", x.get("new") or "not connected"))
    for x in d.get("legs") or []:
        out.append(gd.legs_sentence(x))
    if d.get("run_order"):
        out.append(gd.run_order_sentence(d["run_order"]))
    for f in d.get("unexplained") or []:
        out.append("the comparison's safety net found: %s" % f)
    for g in d.get("gaps") or []:
        out.append("not read from the export, so not compared: %s" % g)
    return out


def routine_lines(c, graphical):
    out = []
    for g in c.get("graph_gaps") or []:
        out.append("not read, so not compared: %s" % g)
    meta = c.get("meta") or {}
    if "content_digest" in meta:
        out.append("its graphical content changed but is not read (see *Could not read or compare*)")
    for k, v in sorted(meta.items()):
        if k != "content_digest":
            out.append("%s changed: %s -> %s" % (k, v.get("old"), v.get("new")))
    for i in c.get("interface") or []:
        if not i.get("old"):
            out.append("declaration `%s` added: %s" % (i["name"], i.get("new")))
        elif not i.get("new"):
            out.append("declaration `%s` removed (was: %s)" % (i["name"], i.get("old")))
        else:
            out.append("declaration `%s` changed: %s -> %s" % (i["name"], i["old"], i["new"]))
    graphs = c.get("graph") or []
    for d in graphs:
        out += graph_sentences(d)
    for h in c.get("hunks") or []:
        if graphical and graphs and h.get("kind") == "network" and h.get("op") != "comment":
            continue   # the same network as text, already said element by element
        out.append(hunk_sentence(h))
    return out or ["changed"]


def language(c, graphical):
    if graphical:
        try:
            import diff_exports as de
            return de.graphical_label(c.get("language"))
        except Exception:  # the label is cosmetic; never let it take the draft down
            return c.get("language") or "graphical"
    return c.get("language") or ""


def tag_detail(x):
    parts = [x.get("data_type") or x.get("alias_for"), "AT %s" % x["address"] if x.get("address") else None]
    return " ".join(str(p) for p in parts if p)


def data_lines(d):
    out = []
    t = d.get("tags") or {}
    for grp in ("added", "removed"):
        for x in t.get(grp) or []:
            out.append("tag `%s` %s (%s%s)" % (x["name"], grp, x.get("scope") or "",
                                                ", " + tag_detail(x) if tag_detail(x) else ""))
    for x in t.get("changed") or []:
        out.append("tag `%s` changed (%s): %s" % (x["name"], x.get("scope") or "", "; ".join(
            "%s %s -> %s" % (k, v.get("old"), v.get("new")) for k, v in sorted((x.get("changes") or {}).items()))))
    dt = d.get("data_types") or {}
    out += ["data type `%s` added" % x for x in dt.get("added") or []]
    out += ["data type `%s` removed" % x for x in dt.get("removed") or []]
    for x in dt.get("changed") or []:
        out.append("data type `%s` changed: %s" % (x["name"], "; ".join(
            "%s %s -> %s" % (m["name"], m.get("old") or "(none)", m.get("new") or "(removed)")
            for m in x.get("members") or [])))
    for x in d.get("declarations") or []:
        out.append("declarations of %s `%s` changed (initial values, comments or pragmas included)" % (
            x.get("kind") or "", x.get("object")))
    for x in d.get("tasks") or []:
        if not x.get("old") or not x.get("new"):
            out.append("task `%s` %s" % (x["name"], "added" if x.get("new") else "removed"))
            continue
        keys = sorted(set(x["old"]).union(x["new"]))
        out.append("task `%s` changed: %s" % (x["name"], "; ".join(
            "%s %s -> %s" % (k, x["old"].get(k), x["new"].get(k)) for k in keys if x["old"].get(k) != x["new"].get(k))))
    io = d.get("io_links") or {}
    out += ["I/O link added: `%s` to %s" % (x["plc"], "; ".join(x.get("device") or [])) for x in io.get("added") or []]
    out += ["I/O link removed: `%s` from %s" % (x["plc"], "; ".join(x.get("device") or []))
            for x in io.get("removed") or []]
    out += ["I/O link moved: `%s` from %s to %s" % (x["plc"], "; ".join(x.get("old") or []), "; ".join(x.get("new") or []))
            for x in io.get("changed") or []]
    out += ["library / OEM code `%s` %s" % (x["name"], x.get("change")) for x in d.get("third_party") or []]
    return out


# ---------------------------------------------------------------- the draft

def check_report(r):
    if not isinstance(r, dict) or r.get("tool") != TOOL or not isinstance(r.get("summary"), dict) \
            or "attention" not in r or "gaps" not in r or "logic" not in r:
        raise SystemExit("refused: this is not a what-changed report (give the JSON from `rungstone what-changed "
                         "--json` or change_report.py -o)")


def draft(r, date=None):
    """The changelog draft for report R (a change_report.py result), as Markdown."""
    check_report(r)
    date = date or datetime.date.today().isoformat()
    s = r["summary"]
    lg = r["logic"]
    out = ["## %s: %s -> %s (draft)" % (date, r.get("before"), r.get("after")), "", DRAFT_NOTE, ""]

    out += ["### What changed", ""]
    if not s.get("changed"):
        out += ["No differences in what Rungstone compares. That covers only what it read: see *Could not read or "
                "compare* below.", ""]
    for graphical, key in ((False, "textual"), (True, "graphical")):
        for c in lg.get(key) or []:
            lang = language(c, graphical)
            out.append("- **%s**%s: %s." % (c["routine"], " (%s)" % lang if lang else "",
                                           "; ".join(x.rstrip(".") for x in routine_lines(c, graphical))))
    for label, key in (("added", "added"), ("removed", "removed")):
        for x in lg.get(key) or []:
            out.append("- **%s** %s (%s%s)%s." % (
                x["routine"], label, x.get("kind") or "POU / routine",
                ", %d items" % x["items"] if x.get("items") is not None else "",
                ": writes " + ", ".join("`%s`" % w for w in x["writes"]) if x.get("writes") else ""))
    data = data_lines(r.get("data") or {})
    if data:
        out.append("- **Tags and data**: %s." % "; ".join(data))
    rr = r.get("reach") or {}
    if rr.get("outputs_written"):
        out.append("- Outputs the changed logic writes: %s." % "; ".join(
            "`%s` (%s)" % (o["tag"], o.get("kind")) for o in rr["outputs_written"]))
    for x in rr.get("removed_still_used") or []:
        out.append("- `%s` was removed, but the after version still names it: %s." % (
            x["name"], "; ".join(x.get("still_used_by") or [])))
    out.append("")

    out += ["### Questions before this entry is kept", "",
            "Every item the report lists under *Needs the engineer's attention*. The list comes from names and "
            "rules and can miss a change. Answer each one in your own words, or say who will.", ""]
    if not r["attention"]:
        out += ["The rules found nothing to flag. That says nothing about whether the change does what it should.", ""]
    for i, a in enumerate(r["attention"], 1):
        why = a.get("why") or ""
        ask = "" if "?" in why else " Who looks at this, and was it intended?"
        out.append("%d. **%s**: %s%s%s" % (i, a.get("where"), why, ask, " (%s)" % a["ref"] if a.get("ref") else ""))
    if r["attention"]:
        out.append("")
    in_attention = set(a.get("ref") for a in r["attention"] if a.get("ref"))
    rest = [q for q in r.get("questions") or [] if q.get("id") not in in_attention]
    if rest:
        out += ["Other review questions from the report:", ""]
        out += ["- **%s** (%s, %s): %s" % (q.get("id"), q.get("category"), q.get("where"), q.get("question"))
                for q in rest]
        out.append("")

    out += ["### Could not read or compare", "",
            "What this comparison did not cover. A changed file listed here is part of the change that no tool "
            "compared: review it in its own tool.", ""]
    gaps = r["gaps"]
    if not gaps:
        out += ["None listed.", ""]
    for kind in ("not_read", "partly_read", "safety_excluded", "never_compared"):
        for g in [x for x in gaps if x.get("kind") == kind]:
            out.append("- %s%s" % ("`%s` (%s, %s): " % (g["what"], GAP_LABELS[kind], g.get("side"))
                                   if g.get("what") else "(%s) " % GAP_LABELS[kind], g.get("why")))
    others = [x for x in gaps if x.get("kind") not in GAP_LABELS]
    for g in others:
        out.append("- %s%s" % ("`%s` (%s): " % (g["what"], g.get("kind")) if g.get("what") else "", g.get("why")))
    if gaps:
        out.append("")
    out += ["_Drafted by Rungstone from the what-changed report (%d attention item(s), %d review question(s)); %s._"
            % (s.get("attention", 0), s.get("questions", 0), r.get("label") or ""), ""]
    return "\n".join(out)


# ---------------------------------------------------------------- writing

def looks_like_changelog(path):
    return os.path.basename(path).lower().startswith(("changelog", "change_log", "change-log"))


def check_output(path, report_path=None):
    """Refuse a target that is the report, or an existing changelog file: the draft only ever goes to a file the
    engineer names, and Rungstone never writes into their changelog."""
    t = os.path.realpath(os.path.abspath(path))
    if report_path and t == os.path.realpath(os.path.abspath(report_path)):
        raise SystemExit("refused: -o %s is the report this draft is read from; write the draft somewhere else" % path)
    if os.path.exists(t) and looks_like_changelog(t):
        raise SystemExit("refused: %s already exists and its name reads like a changelog. Rungstone never writes "
                         "into a changelog: write the draft to a new file and copy what you keep" % path)
    if os.path.isdir(t):
        raise SystemExit("refused: -o %s is a folder; give a file name" % path)


def write(path, text):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:   # a whole new draft each time, never appended
        f.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--report", required=True, help="the JSON what-changed report (change_report.py -o, or "
                                                    "`rungstone what-changed --json`)")
    ap.add_argument("--date", help="date of the entry, YYYY-MM-DD (default: today)")
    ap.add_argument("-o", "--out", help="write the draft here (default: standard output)")
    a = ap.parse_args(argv)
    if a.date and not DATE_RE.match(a.date):
        ap.error("--date must be YYYY-MM-DD")
    if a.out:
        check_output(a.out, a.report)
    try:
        with open(a.report, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit("cannot read the report %s: %s" % (a.report, e))
    text = draft(report, a.date)
    if a.out:
        write(a.out, text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    sys.exit(main())
