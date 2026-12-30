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

Text taken from the exports (names, comments, descriptions, and the report's sentences that quote them) is
untrusted. Every name and value, and every sentence of the report's that may quote one, is inserted through
_shared/mdtext.py as a code span sized to it, so none of it is read as Markdown; a line break or another invisible
character in it is shown as an escape and marked (escaped). Headings, lists and emphasis are the draft's own.

It writes only to a new file named with -o (or to standard output): an existing file or a symbolic link is
refused, the file is created exclusively and never appended to. It is never written inside an input of the run
(except its top-level .rungstone/ folder), inside a .git folder (any letter case) or a bare repository, or over
the report it reads. On macOS and Linux the folders are opened one by one without following links and checked
again before the file is created; on Windows the file is only created exclusively.
Safety-rated logic stays excluded: the report it reads never contains it.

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
from _shared import mdtext as mt  # noqa: E402

TOOL = "rungstone/change_report"
DRAFT_NOTE = ("**Draft for the engineer to edit.** Rungstone wrote it from the what-changed report of this change. "
              "It says what changed in what Rungstone read and asks the report's questions; it does not say whether "
              "the change is right, and it is not a record that anyone reviewed it. Edit it, answer or remove the "
              "questions, and copy what you keep into the changelog yourself: Rungstone never writes there.")
GAP_LABELS = {"not_read": "not read", "partly_read": "read in part", "changed_not_read": "changed, not read by Rungstone",
              "safety_excluded": "safety-related, excluded", "never_compared": "never compared"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------- text from the exports, as code

SHOWN_RE = re.compile(r"` \(escaped\)|` \(cut: ")
SHOWN_NOTE = ("Some text from the exports is shown with escapes and marked (escaped): `\\n` for a line break, `\\r` "
              "for a carriage return, `\\t` for a tab, `\\xHH`, `\\uHHHH` or `\\UHHHHHHHH` for another control, "
              "format or space character, `\\x20` for a space at the start or end, and `\\\\` for a backslash in such "
              "text. Text longer than %d characters is cut and marked with its length and the start of its SHA-256. "
              "Read the exports themselves for the exact text." % mt.LIMIT)


class Display(object):
    """Report values for the draft: every value, and every sentence that may quote one, through _shared/mdtext.py
    (a sized code span); only Rungstone's own words (mt.Own) are shown as text."""

    @staticmethod
    def code(v):
        return mt.code(v)

    @staticmethod
    def text(v):
        return mt.text(v)

    @staticmethod
    def codes(values):
        return mt.codes(values)


# ---------------------------------------------------------------- plain words per routine

def span(lines):
    nums = [x.get("number") for x in lines or [] if x.get("number") is not None]
    if not nums:
        return ""
    return " %s" % nums[0] if len(nums) == 1 else " %s-%s" % (nums[0], nums[-1])


def writes_words(D, h):
    out = []
    if h.get("writes"):
        out.append("writes %s" % D.codes(h["writes"]))
    for key, verb in (("writes_added", "now also writes"), ("writes_removed", "no longer writes")):
        if h.get(key):
            out.append("%s %s" % (verb, D.codes(h[key])))
    return out


def hunk_where(D, h):
    lines = (h.get("old") if h.get("op") == "removed" else None) or h.get("new") or h.get("old") or []
    nums = [x.get("number") for x in lines or [] if x.get("number") is not None]
    kind = mt.word(h.get("kind") or "part", ("line", "rung", "network", "part"))
    if not nums:
        return kind
    return "%s %s" % (kind, mt.num(nums[0]) if len(nums) == 1 else "%s-%s" % (mt.num(nums[0]), mt.num(nums[-1])))


def hunk_sentence(D, h):
    where = hunk_where(D, h)
    if h.get("op") == "comment":
        old = (h.get("old") or [{}])[0].get("comment") or ""
        new = (h.get("new") or [{}])[0].get("comment") or ""
        return "%s comment changed: %s -> %s" % (where, D.code(old), D.code(new))
    op = {"changed": "changed", "added": "added", "removed": "removed"}.get(h.get("op"), D.text(h.get("op") or "changed"))
    w = writes_words(D, h)
    return "%s %s%s" % (where, op, " (%s)" % "; ".join(w) if w else "")


def graph_sentences(D, d):
    where = "%s %s" % (mt.word(d.get("kind") or "network", gd.NET_KINDS),
                       D.code(d["new"] if d.get("new") is not None else d.get("old")))
    status = d.get("status")
    if status in ("changed", "moved"):
        out = ["%s: %s" % (where, D.text(gd.summary_line(d)))]
    else:
        out = ["%s %s (%s)" % (where, mt.word(status, ("added", "removed")), D.text(gd.summary_line(d)))]
    if status == "moved":
        return out
    els = d.get("elements") or {}
    for grp in ("added", "removed"):
        names = [e["element"] for e in els.get(grp) or []]
        if names:
            out.append("%s: %s" % ("elements " + grp if status != "changed" else grp, D.codes(names)))
    for e in els.get("changed") or []:
        out.append("changed %s: %s" % (D.code(e["element"]), D.text(gd.describe_change(e))))
    for t in d.get("twins") or []:
        out.append("%s has %d identical copies side by side, which cannot be told apart" % (
            D.code(t.get("element")), t.get("count") or 0))
    for x in d.get("drives") or []:
        out.append("what drives %s changed: %s before, %s now" % (
            D.code("%s.%s" % (x["element"], x["pin"])), D.code(x.get("old") or "not connected"),
            D.code(x.get("new") or "not connected")))
    for x in d.get("legs") or []:
        out.append(D.text(gd.legs_sentence(x)))
    if d.get("run_order"):
        out.append(D.text(gd.run_order_sentence(d["run_order"])))
    if d.get("moved") and not d.get("layout_only"):
        out.append("moved only: %s" % D.codes(d["moved"]))
    for f in d.get("unexplained") or []:
        out.append("the comparison's safety net found: %s" % D.text(f))
    for g in d.get("gaps") or []:
        out.append("not read from the export, so not compared: %s" % D.text(g))
    return out


def routine_lines(D, c, graphical):
    out = []
    for g in c.get("graph_gaps") or []:
        out.append("not read, so not compared: %s" % D.text(g))
    meta = c.get("meta") or {}
    if "content_digest" in meta:
        out.append("its graphical content changed but is not read (see *Could not read or compare*)")
    for k, v in sorted(meta.items()):
        if k != "content_digest":
            out.append("%s changed: %s -> %s" % (D.code(k), D.code(v.get("old")), D.code(v.get("new"))))
    for i in c.get("interface") or []:
        if not i.get("old"):
            out.append("declaration %s added: %s" % (D.code(i["name"]), D.code(i.get("new"))))
        elif not i.get("new"):
            out.append("declaration %s removed (was: %s)" % (D.code(i["name"]), D.code(i.get("old"))))
        else:
            out.append("declaration %s changed: %s -> %s" % (D.code(i["name"]), D.code(i["old"]), D.code(i["new"])))
    graphs = c.get("graph") or []
    for d in graphs:
        out += graph_sentences(D, d)
    for h in c.get("hunks") or []:
        if graphical and graphs and h.get("kind") == "network" and h.get("op") != "comment":
            # the network as text was said element by element above; what it writes is still said here
            w = writes_words(D, h)
            if w:
                out.append("%s as text: %s" % (hunk_where(D, h), "; ".join(w)))
            continue
        out.append(hunk_sentence(D, h))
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


def data_lines(D, d):
    out = []
    t = d.get("tags") or {}
    for grp in ("added", "removed"):
        for x in t.get(grp) or []:
            out.append("tag %s %s (%s%s)" % (D.code(x["name"]), grp, D.code(x["scope"]) if x.get("scope") else "",
                                              ", " + D.code(tag_detail(x)) if tag_detail(x) else ""))
    for x in t.get("changed") or []:
        out.append("tag %s changed (%s): %s" % (D.code(x["name"]), D.code(x["scope"]) if x.get("scope") else "", "; ".join(
            "%s %s -> %s" % (D.code(k), D.code(v.get("old")), D.code(v.get("new")))
            for k, v in sorted((x.get("changes") or {}).items()))))
    dt = d.get("data_types") or {}
    out += ["data type %s added" % D.code(x) for x in dt.get("added") or []]
    out += ["data type %s removed" % D.code(x) for x in dt.get("removed") or []]
    for x in dt.get("changed") or []:
        out.append("data type %s changed: %s" % (D.code(x["name"]), "; ".join(
            "%s %s -> %s" % (D.code(m["name"]), D.code(m.get("old") or "(none)"), D.code(m.get("new") or "(removed)"))
            for m in x.get("members") or [])))
    for x in d.get("declarations") or []:
        out.append("declarations of %s %s changed (initial values, comments or pragmas included)" % (
            D.code(x["kind"]) if x.get("kind") else "", D.code(x.get("object"))))
    for x in d.get("tasks") or []:
        if not x.get("old") or not x.get("new"):
            out.append("task %s %s" % (D.code(x["name"]), "added" if x.get("new") else "removed"))
            continue
        keys = sorted(set(x["old"]).union(x["new"]))
        out.append("task %s changed: %s" % (D.code(x["name"]), "; ".join(
            "%s %s -> %s" % (D.code(k), D.code(x["old"].get(k)), D.code(x["new"].get(k)))
            for k in keys if x["old"].get(k) != x["new"].get(k))))
    io = d.get("io_links") or {}
    out += ["I/O link added: %s to %s" % (D.code(x["plc"]), D.codes(x.get("device") or [])) for x in io.get("added") or []]
    out += ["I/O link removed: %s from %s" % (D.code(x["plc"]), D.codes(x.get("device") or []))
            for x in io.get("removed") or []]
    out += ["I/O link moved: %s from %s to %s" % (D.code(x["plc"]), D.codes(x.get("old") or []), D.codes(x.get("new") or []))
            for x in io.get("changed") or []]
    out += ["library / OEM code %s %s" % (D.code(x["name"]), D.text(x.get("change"))) for x in d.get("third_party") or []]
    # Rockwell tag data (tag_data.py): each tag whose data changed, with its values where they were compared
    tdata = d.get("tag_data") or {}
    for x in tdata.get("changed") or []:
        out.append("%s of %s (%s) changed: %s" % (
            "start values" if x.get("where") == "start values" else "tag data", D.code(x["name"]), D.code(x.get("scope")), "; ".join(
            "%s %s -> %s" % (D.code(e.get("member")), D.code(e.get("old")), D.code(e.get("new")))
            for e in (x.get("edits") or []) + (x.get("running") or []))))
    for x in tdata.get("not_detailed") or []:
        out.append("tag data of %s (%s) changed, values not compared in detail" % (D.code(x["name"]),
                                                                                 D.code(x.get("scope"))))
    for x in tdata.get("running_only") or []:
        out.append("tag data of %s (%s) changed in values that also change while the controller runs"
                   % (D.code(x["name"]), D.code(x.get("scope"))))
    for x in tdata.get("only_in_one") or []:
        out.append("tag data of %s (%s) held in one version only" % (D.code(x["name"]), D.code(x.get("scope"))))
    return out


# ---------------------------------------------------------------- the draft

SIDES = ("before", "after", "both")
# review_change.py's question categories (Rungstone's own words)
CATEGORIES = ("unexplained", "parts", "safety", "graphical", "interlock", "output", "flow", "sequence", "parameter",
              "io", "timer", "data", "task", "type", "removed", "library")


def qid(v):
    """A question's number (Q1, Q2, ...) as it is; anything else as code."""
    return v if isinstance(v, str) and re.match(r"^Q[0-9]+$", v) else mt.code(v)


def check_report(r):
    if not isinstance(r, dict) or r.get("tool") != TOOL or not isinstance(r.get("summary"), dict) \
            or "attention" not in r or "gaps" not in r or "logic" not in r:
        raise SystemExit("refused: this is not a what-changed report (give the JSON from `rungstone what-changed "
                         "--json` or change_report.py -o)")


def draft(r, date=None):
    """The changelog draft for report R (a change_report.py result), as Markdown."""
    check_report(r)
    D = Display()
    date = date or datetime.date.today().isoformat()
    s = r["summary"]
    lg = r["logic"]
    gaps = r["gaps"]
    partial = any(g.get("kind") in ("not_read", "partly_read", "changed_not_read", "safety_excluded") for g in gaps)
    body = ["### What changed", ""]
    if partial:
        body += ["As far as Rungstone read: some files or parts were not read or not compared (see *Could not read "
                 "or compare*), and what they hold is not in this list.", ""]
    if not s.get("changed"):
        body += ["No differences in what Rungstone compares. That covers only what it read: see *Could not read or "
                 "compare* below.", ""]
    for graphical, key in ((False, "textual"), (True, "graphical")):
        for c in lg.get(key) or []:
            lang = language(c, graphical)
            body.append("- **%s**%s: %s." % (D.code(c["routine"]), " (%s)" % D.code(lang) if lang else "",
                                            "; ".join(x.rstrip(".") for x in routine_lines(D, c, graphical))))
    for label, key in (("added", "added"), ("removed", "removed")):
        for x in lg.get(key) or []:
            body.append("- **%s** %s (%s%s)%s." % (
                D.code(x["routine"]), label, D.code(x["kind"]) if x.get("kind") else "POU / routine",
                ", %d items" % x["items"] if isinstance(x.get("items"), int) else "",
                ": writes " + D.codes(x["writes"]) if x.get("writes") else ""))
    data = data_lines(D, r.get("data") or {})
    if data:
        body.append("- **Tags and data**: %s." % "; ".join(data))
    unread = [g for g in gaps if g.get("kind") == "changed_not_read"]
    if unread:
        body.append("- **Parts Rungstone does not read**: %d changed, listed under *Could not read or compare*; what "
                    "changed in them is not shown." % len(unread))
    rr = r.get("reach") or {}
    if rr.get("outputs_written"):
        body.append("- Outputs the changed logic writes: %s." % "; ".join(
            "%s (%s)" % (D.code(o["tag"]), mt.word(o.get("kind"), ("physical output", "function block output")))
            for o in rr["outputs_written"]))
    for a in rr.get("affects") or []:
        body.append("- %s, written by the changed logic in %s, %s." % (
            D.code(a["tag"]), D.codes(a.get("changed_in") or []),
            "is also read by %s%s" % (D.codes(a["read_by"]), " and %d more" % a["read_by_more"]
                                      if a.get("read_by_more") else "") if a.get("read_by") else "is read by nothing else Rungstone read"))
    for x in rr.get("removed_still_used") or []:
        body.append("- %s was removed, but the after version still names it: %s." % (
            D.code(x["name"]), D.codes(x.get("still_used_by") or [])))
    body.append("")

    body += ["### Questions before this entry is kept", "",
             "Every item the report lists under *Needs the engineer's attention*. The list comes from names and "
             "rules and can miss a change. Answer each one in your own words, or say who will.", ""]
    if not r["attention"]:
        body += ["The rules found nothing to flag. That says nothing about whether the change does what it should.", ""]
    for i, a in enumerate(r["attention"], 1):
        why = a.get("why") or ""
        ask = "" if "?" in why else " Who looks at this, and was it intended?"
        body.append("%d. **%s**: %s%s%s" % (i, D.code(a.get("where")), D.text(why), ask,
                                            " (%s)" % qid(a["ref"]) if a.get("ref") else ""))
    if r["attention"]:
        body.append("")
    in_attention = set(a.get("ref") for a in r["attention"] if a.get("ref"))
    rest = [q for q in r.get("questions") or [] if q.get("id") not in in_attention]
    if rest:
        body += ["Other review questions from the report:", ""]
        body += ["- **%s** (%s, %s): %s" % (qid(q.get("id")), mt.word(q.get("category"), CATEGORIES),
                                            D.code(q.get("where")), D.text(q.get("question"))) for q in rest]
        body.append("")

    body += ["### Could not read or compare", "",
             "What this comparison did not cover. A changed file listed here is part of the change that no tool "
             "compared: review it in its own tool.", ""]
    if not gaps:
        body += ["None listed.", ""]
    order = list(GAP_LABELS) + sorted(set(g.get("kind") for g in gaps if g.get("kind") not in GAP_LABELS), key=str)
    for kind in order:
        label = GAP_LABELS.get(kind) or D.code(kind)
        for g in [x for x in gaps if x.get("kind") == kind]:
            body.append("- %s%s" % ("%s (%s, %s): " % (D.code(g["what"]), label, mt.word(g.get("side"), SIDES))
                                    if g.get("what") else "(%s) " % label, D.text(g.get("why"))))
    if gaps:
        body.append("")
    body += ["_Drafted by Rungstone from the what-changed report (%d attention item(s), %d review question(s)); %s._"
             % (s.get("attention", 0), s.get("questions", 0), D.code(r.get("label"))), ""]

    head = ["## %s: %s -> %s (draft)" % (date if isinstance(date, str) and DATE_RE.match(date) else D.code(date),
                                         D.code(r.get("before")), D.code(r.get("after"))), "", DRAFT_NOTE, ""]
    if any(SHOWN_RE.search(x) for x in body):
        head += [SHOWN_NOTE, ""]
    return "\n".join(head + body)


# ---------------------------------------------------------------- writing

def _is_git_dir(folder):
    """A .git folder (any letter case) or a folder git keeps a repository in: a bare repository, a renamed or
    separate git dir, .git/modules/<name> (HEAD with objects/ and refs/)."""
    return os.path.basename(folder).lower() == ".git" or (
        os.path.isfile(os.path.join(folder, "HEAD")) and os.path.isdir(os.path.join(folder, "objects")) and
        os.path.isdir(os.path.join(folder, "refs")))


def _same(a, b):
    try:
        return os.path.samestat(os.stat(a), os.stat(b))
    except OSError:
        return False


def work_tree_top(folder):
    """The top of the git work tree FOLDER is in (the nearest folder with a .git entry), or FOLDER itself."""
    d = os.path.realpath(os.path.abspath(folder))
    while True:
        if os.path.lexists(os.path.join(d, ".git")):
            return d
        if os.path.dirname(d) == d:
            return os.path.realpath(os.path.abspath(folder))
        d = os.path.dirname(d)


def _real_target(path):
    """PATH with its folder's links resolved; the last part is kept as given (it must not exist)."""
    a = os.path.abspath(path)
    return os.path.join(os.path.realpath(os.path.dirname(a)), os.path.basename(a))


def check_output(path, report_path=None, report=None, inputs=()):
    """Refuse an -o target that already exists (a file, a folder or a symbolic link, whatever it points at), that is
    the report, or whose real path lies inside a git directory (a .git folder in any letter case, or a bare
    repository) or inside an input of this run, except under that input's top-level .rungstone/ folder. INPUTS
    are the folders this run reads (in git mode the repository's work tree); a saved report's own input
    folders (file mode) are added. Folders are compared as the file system sees them (same folder, whatever
    the letter case or the link that reaches it)."""
    if os.path.lexists(path):
        raise SystemExit("refused: %s already exists%s. The draft is only written to a new file: name one that does "
                         "not exist yet" % (path, " (a symbolic link)" if os.path.islink(path) else ""))
    t = _real_target(path)
    if report_path and (t == os.path.realpath(os.path.abspath(report_path))):
        raise SystemExit("refused: -o %s is the report this draft is read from; write the draft somewhere else" % path)
    if any(part.lower() == ".git" for part in t.replace("\\", "/").split("/")[:-1]):
        raise SystemExit("refused: -o %s is inside a .git folder" % path)
    roots = [p for p in inputs if p]
    if report_path and (report or {}).get("mode") != "git":
        base = os.path.dirname(os.path.abspath(report_path))
        for k in ("before", "after"):
            v = (report or {}).get(k)
            if v:
                roots += [os.path.abspath(v), os.path.join(base, v)]
    roots = [r for r in roots if os.path.isdir(r)]
    # every existing folder above the target, nearest first
    d = os.path.dirname(t)
    while not os.path.isdir(d) and os.path.dirname(d) != d:
        d = os.path.dirname(d)
    while True:
        if _is_git_dir(d):
            raise SystemExit("refused: -o %s is inside the git directory %s" % (path, d))
        for r in roots:
            if _same(d, r) and os.path.relpath(t, d).replace("\\", "/").split("/")[0].lower() != ".rungstone":
                raise SystemExit("refused: -o %s is inside the input %s; write the draft outside it (or under its "
                                 "top-level .rungstone/ folder)" % (path, r))
        if os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)


def write(path, text, recheck=None):
    """Create PATH exclusively and write TEXT: never over an existing file and never through a symbolic link,
    in the last part or in a folder above it that was swapped for a link after the checks. The folders are
    opened one by one from the nearest existing one without following links, missing ones are made inside the
    opened folder, and the opened folder must still be the checked one (RECHECK runs the checks again on it)
    before the file is created in it. That protection needs directory descriptors (macOS, Linux); without them
    (Windows) the file is only created exclusively."""
    t = _real_target(path)
    parent, name = os.path.dirname(t), os.path.basename(t)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if not (os.open in os.supports_dir_fd and os.mkdir in os.supports_dir_fd and nofollow and
            hasattr(os, "O_DIRECTORY")):
        # no directory descriptors here (Windows): the folders are made and the file is created exclusively,
        # without the protection against a folder swapped for a link after the checks
        os.makedirs(parent, exist_ok=True)
        try:
            fd = os.open(t, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow | getattr(os, "O_BINARY", 0), 0o644)
        except FileExistsError:
            raise SystemExit("refused: %s already exists. The draft is only written to a new file" % path)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return
    missing, d = [], parent
    while not os.path.isdir(d) and os.path.dirname(d) != d:
        missing.insert(0, os.path.basename(d))
        d = os.path.dirname(d)
    dflags = os.O_RDONLY | os.O_DIRECTORY | nofollow
    try:
        fd = os.open(d, dflags)
    except OSError as e:
        raise SystemExit("refused: cannot open the folder %s of -o %s without following a link (%s)" % (d, path, e))
    try:
        # the opened folder is still the one checked, and the checks still pass, before anything is made in it
        if os.path.realpath(d) != d or not os.path.samestat(os.fstat(fd), os.stat(d)):
            raise SystemExit("refused: a folder of -o %s changed while the draft was written" % path)
        if recheck:
            recheck()
        for part in missing:
            try:
                os.mkdir(part, 0o777, dir_fd=fd)
            except FileExistsError:
                pass
            try:
                nfd = os.open(part, dflags, dir_fd=fd)
            except OSError as e:
                raise SystemExit("refused: cannot open the folder %s of -o %s without following a link (%s)"
                                 % (part, path, e))
            os.close(fd)
            fd = nfd
        try:
            out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o644, dir_fd=fd)
        except FileExistsError:
            raise SystemExit("refused: %s already exists. The draft is only written to a new file" % path)
    finally:
        os.close(fd)
    with os.fdopen(out, "w", encoding="utf-8") as f:
        f.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--report", required=True, help="the JSON what-changed report (change_report.py -o, or "
                                                    "`rungstone what-changed --json`)")
    ap.add_argument("--date", help="date of the entry, YYYY-MM-DD (default: today)")
    ap.add_argument("-o", "--out", help="write the draft to this new file (default: standard output)")
    a = ap.parse_args(argv)
    if a.date and not DATE_RE.match(a.date):
        ap.error("--date must be YYYY-MM-DD")
    try:
        with open(a.report, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit("cannot read the report %s: %s" % (a.report, e))
    check_report(report)
    if a.out:
        check_output(a.out, a.report, report)
    text = draft(report, a.date)
    if a.out:
        write(a.out, text, lambda: check_output(a.out, a.report, report))
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    sys.exit(main())
