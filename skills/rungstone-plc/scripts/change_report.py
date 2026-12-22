"""
change_report.py - one report of what changed between a before and an after export, for a person to review.

The engineer exports the project before a change and again after it (made by an AI assistant driving the
vendor editor, by a colleague, or by themselves), and this script puts everything Rungstone can say about the
difference into one report:

- what needs the engineer's attention first: changes that touch interlocks, permissives, stops, guards or
  safety-related items, review questions about conditions that no longer gate an output, I/O, tasks and time
  values, and files that changed but were not compared (found by names and rules, so it can miss a change);
- textual logic that changed (Structured Text, SCL, ladder text), line by line;
- graphical logic that changed (LD, FBD, CFC, SFC, GRAPH): elements, parameters and wires, with a
  side-by-side before and after drawing per changed network when --svg-dir is given;
- tags, data types, declarations, tasks and I/O mapping that changed;
- what else the change can reach: other readers of every tag the changed logic writes, physical outputs it
  drives, and removed tags the after version still reads;
- the review questions from review_change.py;
- a separate list of everything that could not be read or compared (files in formats Rungstone does not read,
  parts of files read only in part, graphical content compared by fingerprint only, safety-related logic,
  and what Rungstone never compares). Every file in the inputs is either compared or listed there with whether
  its bytes changed.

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
      (--path is relative to the repository top; one that matches no file in either side is an input error)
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
import rung_page  # noqa: E402
import l5x_parts  # noqa: E402
import tag_data as td  # noqa: E402

PAGE_FAILED = 5    # exit code when the page could not be built (the text report is still written in full)

TOOL = "rungstone/change_report"
LABEL = "traced by reading, not simulated or hardware-tested"
NOTE = ("This report describes what changed between the two exports. It does not say whether the change is "
        "right: the engineer who owns the change reviews it and decides. Everything in it is %s." % LABEL)

SAFETY_FORMATS = ("twinsafe",)
# Names that read like a stop, an interlock, a permissive, a guard or a bypass, in one table. "part" terms are
# found anywhere in the name (case and underscores ignored); "word" terms only as a whole word of the name
# (split at camel case, underscores and digits, a plural s allowed), and, in an all-caps word, also at its start
# (ILKOK, ESTPPB), so rMilkFlow or iLastPart do not match. Mostly English conventions plus common German,
# French and Spanish terms; a name written another way is not matched, so the attention list can miss.
ATTENTION_NAMES = (
    # term, how, meaning
    ("stop", "part", "stop"), ("halt", "part", "halt"), ("abort", "part", "abort"),
    ("interlock", "part", "interlock"), ("interlck", "part", "interlock"), ("intlk", "part", "interlock"),
    ("ilk", "word", "interlock"), ("permissive", "part", "permissive"), ("permit", "part", "permit"),
    ("perm", "word", "permissive"), ("guard", "part", "guard"), ("estop", "part", "emergency stop"),
    ("estp", "word", "emergency stop"), ("stp", "word", "stop"), ("emerg", "part", "emergency"),
    ("emo", "word", "emergency off"), ("esd", "word", "emergency shutdown"), ("lightcurtain", "part", "light curtain"),
    ("lockout", "part", "lockout"), ("door", "part", "door"), ("safe", "part", "safety"), ("trip", "part", "trip"),
    ("sto", "word", "safe torque off"), ("pullcord", "part", "pull cord"), ("twohand", "part", "two-hand control"),
    ("kill", "word", "kill switch"), ("emg", "word", "emergency"),
    ("reset", "part", "reset"), ("bypass", "part", "bypass"), ("byp", "word", "bypass"),
    ("override", "part", "override"), ("inhibit", "part", "inhibit"), ("jog", "part", "jog"),
    ("manual", "part", "manual"), ("mute", "part", "muting"), ("muting", "part", "muting"),
    # German
    # (not Freigabe or Schutz alone: Freigabe is any enable, Schutzgas is shielding gas)
    ("notaus", "part", "emergency stop"), ("nothalt", "part", "emergency stop"), ("verriegel", "part", "interlock"),
    ("schutztuer", "part", "guard door"), ("schutztür", "part", "guard door"), ("schutzgitter", "part", "guard"),
    ("schutzhaube", "part", "guard"), ("lichtgitter", "part", "light curtain"), ("lichtvorhang", "part", "light curtain"),
    ("zweihand", "part", "two-hand control"), ("sicherheit", "part", "safety"),
    # French (not AU alone: it reads as German Aus, off)
    ("urgence", "part", "emergency"), ("verrouill", "part", "interlock"), ("barrierephoto", "part", "light curtain"),
    # Spanish
    ("paro", "word", "stop"), ("enclavamiento", "part", "interlock"), ("seguridad", "part", "safety"),
    ("cortinaluz", "part", "light curtain"),
)
ATTENTION_PART = tuple(t for t, how, _ in ATTENTION_NAMES if how == "part")
ATTENTION_WORD = set(t for t, how, _ in ATTENTION_NAMES if how == "word")
# all-caps run-ons accepted for these short forms only (ILKS, ILKOK, ESTPPB, STPPB)
ATTENTION_CAPS_PREFIX = ("ilk", "estp", "stp")
ATTENTION_CAPS_NOT = ("stpt",)  # STPT is a setpoint
NAME_WORD_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")


def attention_name(name):
    name = name or ""
    flat = name.lower().replace("_", "")
    if any(t in flat for t in ATTENTION_PART):
        return True
    for w in NAME_WORD_RE.findall(name):
        lw = w.lower()
        if lw in ATTENTION_WORD or (lw.endswith("s") and len(lw) > 3 and lw[:-1] in ATTENTION_WORD):
            return True
        if w.isupper() and lw.startswith(ATTENTION_CAPS_PREFIX) and not lw.startswith(ATTENTION_CAPS_NOT):
            return True
    return False


# question categories that go to the attention list: conditions that no longer gate something, safety-related
# items, I/O addresses, tasks (a POU that no longer runs, a cycle time) and time values
ATTENTION_CATEGORIES = ("safety", "interlock", "io", "task", "timer", "flow", "unexplained")
GRAPHICAL_LANGS = ("LD", "LAD", "FBD", "CFC", "SFC", "GRAPH", "NWL", "RLL")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def try_sha256(path):
    """(sha256, None), or (None, why) for a file that cannot be opened."""
    try:
        return sha256(path), None
    except OSError as e:
        return None, "could not be opened (%s)" % (e.strerror or e)


# folders summarised as one entry each: their files are not PLC exports (git's object store, Rungstone's own
# state), so they are listed, with whether their content differs, but not file by file. Only a real git
# directory and Rungstone's own state folder at the root of an input (recognised by its marker) count: any
# other folder with one of these names is user content and is compared like the rest.
SUMMARY_DIRS = (".git", ".rungstone")
STATE_MARKER = ".rungstone/rungstone-state.json"
# build-output and library folders whose files are listed, not compared; a .git or .rungstone folder that walk()
# did not summarise is user content and is compared
SKIP_FOLDERS = set(de.SKIP_DIRS) - set(SUMMARY_DIRS)


def is_git_dir(full):
    return os.path.basename(full) == ".git" and os.path.isfile(os.path.join(full, "HEAD")) and \
        os.path.isdir(os.path.join(full, "objects")) and os.path.isdir(os.path.join(full, "refs"))


def is_state_dir(full, root):
    """Rungstone's own state folder: .rungstone at the root of an input, holding the marker this report writes
    there or the project.json that state.py writes."""
    if os.path.basename(full) != ".rungstone" or \
            os.path.normpath(os.path.dirname(full)) != os.path.normpath(root):
        return False
    if os.path.isfile(os.path.join(os.path.dirname(full), STATE_MARKER)):
        return True
    try:
        with open(os.path.join(full, "project.json"), encoding="utf-8") as f:
            return str(json.load(f).get("schema", "")).startswith("rungstone/project")
    except (OSError, ValueError, AttributeError):
        return False


def mark_state_dir(target, inputs):
    """When the report is written into an input's top-level .rungstone folder, leave the marker that lets a
    rerun recognise the folder as Rungstone's own state (and not compare its own earlier reports)."""
    t = os.path.realpath(os.path.abspath(target))
    for p in inputs:
        r = os.path.realpath(os.path.abspath(p))
        if os.path.isdir(r) and de.inside(t, r) and \
                os.path.relpath(t, r).replace("\\", "/").split("/")[0] == ".rungstone":
            m = os.path.join(r, STATE_MARKER)
            if not os.path.exists(m):
                os.makedirs(os.path.dirname(m), exist_ok=True)
                with open(m, "w", encoding="utf-8") as f:
                    f.write(json.dumps({"schema": "rungstone/state-marker@1", "note": "Rungstone's own state and "
                                        "reports; compared as one entry by what-changed"}) + "\n")
FOLDER_HASH_CAP = 64 * 1024 * 1024


def folder_digest(folder):
    """A digest of a folder's file names and contents (names and sizes only past FOLDER_HASH_CAP bytes), and
    how many files it holds."""
    h, total, n, by_size = hashlib.sha256(), 0, 0, False
    for dp, dns, fns in os.walk(folder):
        dns.sort()
        for f in sorted(fns):
            p = os.path.join(dp, f)
            rel_ = os.path.relpath(p, folder).replace("\\", "/")
            n += 1
            try:
                size = os.path.getsize(p)
                total += size
                if total > FOLDER_HASH_CAP or os.path.islink(p):
                    by_size = True
                    h.update(("%s\0%d\n" % (rel_, size)).encode("utf-8", "replace"))
                else:
                    h.update(("%s\0%s\n" % (rel_, sha256(p))).encode("utf-8", "replace"))
            except OSError:
                h.update(("%s\0unreadable\n" % rel_).encode("utf-8", "replace"))
    return h.hexdigest(), n, by_size


# ---------------------------------------------------------------- inputs

def walk(paths):
    """(PLC files the diff compares, every other file, folders summarised or not followed) for one side.
    Nothing in the inputs is skipped without a trace: hidden files and folders are compared like any other;
    files in build-output and library folders (_Boot, _CompileInfo, _Libraries, ...) and files that are not
    PLC exports go into the second list, to be listed as not compared with whether their bytes changed;
    .git and .rungstone are summarised as one entry each, and links to folders are listed as not followed."""
    plc, other, folders = [], [], []
    for p in paths:
        if not os.path.isdir(p):
            plc.append(p)
            continue
        for dp, dns, fns in os.walk(p):
            keep = []
            for d in sorted(dns):
                full = os.path.join(dp, d)
                if os.path.islink(full):
                    folders.append({"path": full, "kind": "link"})
                elif is_git_dir(full) or is_state_dir(full, p):
                    folders.append({"path": full, "kind": "summary"})
                    # PLC source in there is compared whatever markers the folder holds: a marker file or a
                    # HEAD/objects/refs layout never keeps a POU out of the comparison or the attention list
                    for sdp, sdns, sfns in os.walk(full):
                        sdns[:] = sorted(x for x in sdns if not os.path.islink(os.path.join(sdp, x)))
                        plc.extend(os.path.join(sdp, f) for f in sorted(sfns)
                                   if f.lower().endswith(de.PLC_EXT) and os.access(os.path.join(sdp, f), os.R_OK))
                else:
                    keep.append(d)
            dns[:] = keep
            rel_parts = os.path.relpath(dp, p).replace("\\", "/").split("/")
            in_skip = any(x in SKIP_FOLDERS for x in rel_parts)
            for f in sorted(fns):
                full = os.path.join(dp, f)
                if f.lower().endswith(de.PLC_EXT) and not in_skip and os.access(full, os.R_OK):
                    plc.append(full)
                else:
                    other.append(full)
    return plc, other, folders


def file_type(path):
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1]
    if name.startswith(".") and name.count(".") == 1:
        return "`%s`" % name
    return "%s files" % ext if ext else "files without an extension"


def other_file_reason(path, rel_path=None):
    """Why a file found in the inputs is not compared: it sits in a build-output or library folder, it is a
    binary vendor project (with how to export it), a safety project file, a file that cannot be opened, or a
    file type the diff does not compare. rel_path is the path inside the input, for the folder test."""
    parts = (rel_path or path).replace("\\", "/").split("/")[:-1]
    skip = next((x for x in parts if x in SKIP_FOLDERS), None)
    ext = os.path.splitext(path)[1].lower()
    if ext in BINARY_EXT:
        pr = pp.parse_file(path, pp.Ctx([]))
        if pr.get("format") in SAFETY_FORMATS:
            return "safety", "safety project file (excluded on purpose, never read)"
        return "not_read", " ".join(pr.get("warnings") or []) or "binary project archive"
    if os.path.isfile(path) and not os.access(path, os.R_OK):
        return "not_read", "the file could not be opened (no read permission)"
    if skip:
        return "not_read", "in a `%s` folder, which this report does not compare (build output, library cache or " \
                           "tool state; a POU there would collide with the project's own)" % skip
    t = file_type(path)
    return "not_read", "%s %s not compared by this report (it compares PLC project exports; HMI/SCADA files, " \
                       "documents and other files are left out)" % (t, "is" if t.startswith("`") else "are")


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
            if rel[0] != ".rungstone":
                raise SystemExit("%s %s is inside the input folder %s; write the report outside it (or under "
                                 "its top-level .rungstone/ folder)" % (what, target, p))


# ---------------------------------------------------------------- the report

def whole_file_not_read(pr):
    """The reader's record that it left this file as a whole out (parse_project.mark_not_read with the file's
    name), or None."""
    name = os.path.basename(pr.get("file") or "")
    return next((n for n in pr.get("not_read") or [] if n.get("item") in (None, name)), None)


def file_status(pr):
    """From what the reader reports for the file, not from a list kept here: "not read" when it refused the
    format or recorded the file as not read and gave nothing from it to analyse, so a format a reader refuses
    later is listed as not read too."""
    fmt = pr.get("format")
    if fmt in pp.NOT_READ_FORMATS or (whole_file_not_read(pr) and pp.coverage([pr])["status"] == "none"):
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
            # what a reader recorded as not read (parse_project.mark_not_read): a whole file, or one object in
            # it, listed here once with the file's name; never folded into "Never compared"
            # a record naming the file while something in it was read (text before the first block header, say)
            # is a part of the file, not the whole of it
            listed = set(g["what"] for g in out if g["side"] == side)
            for n in pr.get("not_read") or []:
                item = n.get("item")
                whole = item in (None, os.path.basename(pr.get("file") or "")) and st == "not read"
                what = name if whole else "%s: %s" % (name, "part of the file" if n is whole_file_not_read(pr) else item)
                # an object in a file already listed (with the reader's warnings) is covered by that entry
                if what not in listed and name not in listed:
                    out.append(gap("not_read" if whole else "partly_read", side, what, n.get("reason") or "not read"))
                    if not whole and n is whole_file_not_read(pr):
                        out[-1]["file"] = name  # nothing else tells whether that part changed: the file's bytes do
                    listed.add(what)
            for t in pr.get("third_party") or []:
                if "protected" in (t.get("evidence") or ""):
                    out.append(gap("partly_read", side, "%s (%s)" % (t.get("name"), name),
                                   "%s %s is protected; its logic is not read or compared" % (t.get("kind") or "block",
                                                                                              t.get("name"))))
    for side, files in (("before", others[0]), ("after", others[1])):
        for f in files:
            if f.get("why"):
                kind, why = f.get("kind", "not_read"), f["why"]
            else:
                kind, why = other_file_reason(f["path"], f["label"])
            out.append(gap("safety_excluded" if kind == "safety" else kind, side, f["label"], why))
    for x in listing or []:
        if str(x.get("status", "")).startswith("skipped"):
            out.append(gap("not_read", "both", x.get("path"), x["status"]))
            out[-1]["bytes"] = "differ"  # git lists only files that changed between the revisions
    for st, a, b in git_others or []:
        kind, why = other_file_reason(b or a, b or a)
        out.append(gap("safety_excluded" if kind == "safety" else "not_read", "both", b or a,
                       "%s between the revisions; %s" % (st, why)))
        out[-1]["bytes"] = "only after" if not a else "only before" if not b else "differ"
    for c in res["routines"]["changed"]:
        if "content_digest" in (c.get("meta") or {}):
            v = c["meta"]["content_digest"]
            # one side may have no fingerprint (its body was read as text there)
            prints = ("fingerprint %s -> %s" % (v["old"], v["new"]) if v["old"] and v["new"] else
                      "fingerprint %s %s; the %s version has none, as its body was read as text" % (
                          v["old"] or v["new"], "before" if v["old"] else "after", "after" if v["old"] else "before"))
            out.append(gap("partly_read", "both", c["routine"],
                           "graphical (%s) content changed (%s) but is not read: open both versions "
                           "in the vendor editor, or export the POU as PLCopen XML for an element-by-element "
                           "comparison" % (de.graphical_label(c.get("language")), prints)))
        for d in c.get("graph") or []:
            if d.get("gap_listed"):
                continue   # the reader already listed this rung as read in part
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
    # parts of a Rockwell export that Rungstone does not read, and that differ (l5x_parts.py)
    for e in (res.get("parts") or {}).get("changed") or []:
        out.append(gap("changed_not_read", "both", "%s%s" % ("%s: " % e["file"] if e.get("file") else "", e["path"]),
                       "%s (%s)%s" % (e["change"], e["part"], "; safety-related: %s" % e["safety"] if e.get("safety")
                                      else "; module configuration or connection" if e.get("module") else "")))
    # diff_exports puts one "Not read (old/new version) ..." line per not-read file or object at the front of
    # not_compared; they are listed above per file, so only the rest is what Rungstone never compares
    per_file = sum(len(v) for v in (res.get("not_read") or {}).values())
    for x in (res.get("not_compared") or [])[per_file:]:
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
    """Changes the engineer should look at first: review questions about safety-related items, conditions that
    no longer gate something, I/O addresses, tasks and time values; safety-related items that changed or were not
    compared; and any changed logic, declaration, interface or tag whose names read like a stop, an interlock, a
    permissive, a guard or a bypass. Name and rule based: it can miss a change, so it never replaces reading
    every change in the report."""
    out, seen = [], set()

    def add(where, why, ref=None, scope=None, removed=False):
        key = (where, why)
        if key not in seen:
            seen.add(key)
            # removed: about a network that was removed (named by its old number, which a kept one can share)
            out.append(dict({"where": where, "why": why, "ref": ref}, **dict(
                ({"scope": scope} if scope else {}), **({"removed": True} if removed else {}))))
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
            hit = sorted(n for n in names_in((h.get("old") or []) + (h.get("new") or [])) if attention_name(n))
            if hit:
                add(rc.where(c["routine"], h), "This change is in logic that reads or writes %s, whose names read "
                    "like a stop, interlock, permissive, guard or bypass signal." % ", ".join("`%s`" % n for n in hit),
                    scope="names")
        for d in c.get("graph") or []:
            if d.get("layout_only") or rc.graph_where(c["routine"], d) in asked:
                continue
            els = [e["element"] for k in ("added", "removed", "changed") for e in d["elements"][k]]
            els += [x["element"] for x in d.get("drives") or []]
            hit = sorted(set(e.split(" ", 1)[1] if " " in e else e for e in els if attention_name(e)))
            if hit:
                add(rc.graph_where(c["routine"], d), "Graphical elements that read like a stop, interlock, "
                    "permissive, guard or bypass signal changed here: %s." % ", ".join("`%s`" % n for n in hit),
                    scope="names", removed=d["status"] == "removed")
    for d in res.get("declarations") or []:
        w = "%s %s" % (d["kind"], d["object"])
        if w in asked:
            continue
        hit = sorted(set(n for h in d["hunks"] for x in (h.get("old") or []) + (h.get("new") or [])
                         for n in [rc.decl_name(x.get("text"))] if n and attention_name(n)))
        if hit:
            add(w, "The declaration of %s changed; the name%s read%s like a stop, interlock, permissive, guard or "
                "bypass signal." % (", ".join("`%s`" % n for n in hit), "s" if len(hit) > 1 else "",
                                    "" if len(hit) > 1 else "s"))
    for c in res["routines"]["changed"]:
        hit = sorted(x["name"] for x in c.get("interface") or [] if attention_name(x["name"]))
        if hit and c["routine"] not in asked:
            add(c["routine"], "The interface of `%s` changed for %s, whose names read like a stop, interlock, "
                "permissive, guard or bypass signal." % (c["routine"], ", ".join("`%s`" % n for n in hit)))
    for r in res["routines"]["added"] + res["routines"]["removed"]:
        hit = sorted(n for n in r.get("writes") or [] if attention_name(n))
        if hit and r["routine"] not in asked:
            add(r["routine"], "`%s` was %s; it writes %s, whose names read like a stop, interlock, permissive, "
                "guard or bypass signal." % (r["routine"], "added" if r in res["routines"]["added"] else "removed",
                                            ", ".join("`%s`" % n for n in hit)))
    for key, verb in (("added", "added"), ("removed", "removed"), ("changed", "changed")):
        for t in res["tags"][key]:
            if attention_name(t["name"]):
                add(("%s %s" % (t.get("scope") or "", t["name"])).strip(), "Tag `%s` was %s; its name reads like a "
                    "stop, interlock, permissive, guard or bypass signal." % (t["name"], verb))
    return out


def tag_data_attention(sec):
    """Tag data changes for the attention list (tag_data.attention): an edited value, or data changed but not
    compared in detail, in a tag that logic which was read uses; and the same for a tag whose name reads like a stop,
    interlock, permissive, guard or bypass signal, used or not. Values that also change while the controller runs
    are not attention items on their own."""
    out = [dict(a, ref=None) for a in td.attention(sec)]
    for e in sec.get("changed", []) + sec.get("not_detailed", []):
        if not e.get("used_by") and attention_name(e["name"]):
            out.append({"where": "%s (tag data)" % td.code("%s %s" % (e["scope"], e["name"])), "ref": None,
                        "why": "The data of tag %s changed; its name reads like a stop, interlock, permissive, guard "
                               "or bypass signal." % td.code(e["name"])})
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
    attention = attention_items(res, questions) + tag_data_attention(res.get("tag_data") or {}) + [
        dict(a, ref=None) for a in l5x_parts.module_attention(res.get("parts") or {})]
    sm = res["summary"]
    # not_read counts files and objects that were not read: they are gaps, not changes
    changes = any(v for k, v in sm.items() if k not in ("safety_items", "not_read") and isinstance(v, int)
                  and not isinstance(v, bool)) \
        or bool(sm.get("graph_changes")) or bool(res.get("third_party")) \
        or any(s["change"] in ("added", "removed") or s["change"].startswith("changed") for s in res.get("safety") or [])
    by_kind = dict((k, sum(1 for g in gaps if g["kind"] == k)) for k in
                   ("not_read", "partly_read", "safety_excluded", "changed_not_read", "never_compared"))
    return {
        "tool": TOOL, "version": 1, "mode": mode, "before": before, "after": after, "note": NOTE, "label": LABEL,
        "summary": {"changed": changes, "attention": len(attention), "questions": len(questions),
                    "textual_routines_changed": len(textual), "graphical_routines_changed": len(graphical),
                    "routines_added": sm["routines_added"], "routines_removed": sm["routines_removed"],
                    "tags_added": sm["tags_added"], "tags_removed": sm["tags_removed"],
                    "tags_changed": sm["tags_changed"], "data_types_changed": sm.get("data_types_changed", 0),
                    "declarations_changed": sm.get("declarations_changed", 0), "tasks_changed": sm["tasks_changed"],
                    "io_links_changed": sm.get("io_links_changed", 0), "graph_changes": sm.get("graph_changes") or {},
                    "tag_data_changed": sm.get("tag_data_changed", 0),
                    "tag_data_running_only": sm.get("tag_data_running_only", 0),
                    "gaps": by_kind},
        "attention": attention,
        "logic": {"textual": textual, "graphical": graphical,
                  "added": res["routines"]["added"], "removed": res["routines"]["removed"]},
        "drawings": res.get("drawings") or [], "drawings_written": bool(svg_dir),
        "data": {"tags": res["tags"], "data_types": res["data_types"], "declarations": res.get("declarations") or [],
                 "tasks": res["tasks"], "io_links": res.get("io_links") or {}, "third_party": res.get("third_party") or [],
                 "tag_data": res.get("tag_data") or {}},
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
    ("changed_not_read", "Changed, not read by Rungstone",
     "Parts of the export that differ between before and after and that Rungstone does not read (or reads without "
     "finding the difference): what changed in them is not shown. Each is named by its place in the file; compare "
     "them in the vendor tool."),
    ("safety_excluded", "Safety-related logic (excluded on purpose)",
     "Never read, shown or compared. If any of it may have changed, the safety team reviews it in the vendor's "
     "safety tools."),
    ("never_compared", "Never compared by Rungstone", "What this kind of report does not cover for any project."),
]


# Text from the exports in the Markdown report. Every value is shown on one line, so text from an export can never
# start a line of its own: no heading, list item, quote or fence of its own. Control and direction characters are
# shown as U+FFFD, and a literal break mark as U+23CE, so neither can imitate anything. Outside code spans and code
# blocks, the characters Markdown or HTML read as markup (<, ](, &) and the starts of automatic links (http:,
# www., a@b) are escaped, and a value that starts a list item has a first character that would open a block
# escaped. This works on finished lines, so it is a hardening, not a proof: emphasis, code-span boundaries,
# @mentions and emoji from an export can still show. Showing every export value as a sized code span where it is
# inserted is the planned full fix. The JSON keeps the text as read.
LINE_BREAKS_RE = re.compile("\r\n|[\r\n\u2028\u2029\x85\x0b\x0c]")
LINE_BREAK_MARK = " \u23ce "
CONTROLS_RE = re.compile("[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
# only what can make markup is escaped, so ordinary PLC text (ARRAY[1..20], a < b, [Get]) is shown as before:
# an HTML tag, comment or angle-bracket link (< then a letter, /, ! or ?), an inline link or image (]( ), an
# entity (&name; &#9166;), an e-mail autolink (x@y.z) and the automatic links http://, https://, ftp://, www.,
# mailto: and xmpp:
MARKUP_RE = re.compile(r"<(?=[A-Za-z/!?])|\](?=\()|&(?=#?[0-9A-Za-z]+;)|(?<=[0-9A-Za-z._+-])@(?=[0-9A-Za-z-]+\.[0-9A-Za-z])"
                       r"|(?i:(?<![0-9a-z])(?:https?|ftp)(?=://))|(?i:(?<![0-9a-z])(?:mailto|xmpp)(?=:))"
                       r"|(?i:(?<![0-9a-z])www(?=\.))")
TICKS_RE = re.compile(r"`+")


def one_line(o, count):
    """A copy of O with every line break inside a string value shown as the mark ⏎, every control or direction
    character as U+FFFD and a literal ⏎ as U+23CE; COUNT[0] counts the strings changed. Strings with none of
    these are returned as they are; dict keys (Rungstone's own field names) are kept."""
    if isinstance(o, str):
        t = o.replace("\u23ce", "U+23CE") if "\u23ce" in o else o
        t = CONTROLS_RE.sub("\ufffd", LINE_BREAKS_RE.sub(LINE_BREAK_MARK, t))
        if t != o:
            count[0] += 1
        return t
    if isinstance(o, dict):
        return dict((k, one_line(v, count)) for k, v in o.items())
    if isinstance(o, list):
        return [one_line(v, count) for v in o]
    return o


# backslashes just before a character that is escaped are doubled first, so a backslash from the export cannot
# cancel the escape (\<h1> would otherwise become \\<h1>: a literal backslash, then a live tag)
MARKUP_BS_RE = re.compile(r"(\\*)(%s)" % MARKUP_RE.pattern)
# a value that starts a list item ("- name: added") must not open a heading, quote, nested list or
# fence there: its first character is escaped (only such characters: a name that starts with a letter, a digit
# or _ is shown as before). "[" is escaped too, which stops a task box in CommonMark but not on GitHub, whose
# task-list step ignores the backslash; the planned code-span redesign closes that.
LEAD_RE = re.compile(r"^(?:[#>\[~]|`{3}|[-+*](?=\s|$)|\d{1,9}(?=[.)](?:\s|$)))")


def _escape(m):
    bs, t = m.group(1), m.group(2)
    if t in "<]&@":
        return bs * 2 + "\\" + t
    return bs + t + "\\"         # www\. and http\:// : no automatic link


def lead(v, count):
    """V placed at the start of a list item, with a first character that would make structure escaped."""
    v = "" if v is None else str(v)
    m = LEAD_RE.match(v)
    if not m:
        return v
    count[0] += 1
    if m.group(0)[0].isdigit():
        return v[:m.end()] + "\\" + v[m.end():]
    return "\\" + v


def inert(text, count):
    """TEXT (one line) with markup escaped outside its code spans; COUNT[0] counts the escapes."""
    out, i = [], 0
    while i < len(text):
        m = TICKS_RE.match(text, i)
        if m:
            close = re.compile(r"(?<!`)`{%d}(?!`)" % len(m.group(0))).search(text, m.end())
            end = close.end() if close else m.end()
            out.append(text[i:end])     # a code span shows its content as written; an unmatched run is literal
            i = end
            continue
        # the next backtick that starts a run: one after an odd number of backslashes is a literal backtick
        j = i
        while True:
            j = text.find("`", j)
            if j < 0:
                j = len(text)
                break
            k = j
            while k > i and text[k - 1] == "\\":
                k -= 1
            if (j - k) % 2 == 0:
                break
            j += 1
        part, n = MARKUP_BS_RE.subn(_escape, text[i:j])
        count[0] += n
        out.append(part)
        i = j
    return "".join(out)


def inert_lines(lines, count):
    """The report's lines with markup from the exports escaped, except inside code blocks (shown as written)
    and the drawing lines, whose alt text is escaped where it is written."""
    out, fence = [], False
    for line in lines:
        if line.startswith("```"):
            fence = not fence
            out.append(line)
        elif fence or line.startswith("!["):
            out.append(line)
        else:
            out.append(inert(line, count))
    return out


def to_markdown(r, link_base=None):
    count = [0]
    r = one_line(r, count)
    s = r["summary"]
    out = ["# What changed: %s -> %s" % (r["before"], r["after"]), "", r["note"], ""]
    g = s["gaps"]
    out += ["- Needs the engineer's attention: **%d**" % s["attention"],
            "- Could not read or compare: **%d** item(s) (%d file(s) not read, %d read in part, %d safety-related "
            "item(s) excluded, %d part(s) changed that Rungstone does not read), listed under *Could not read or "
            "compare*" % (
                g["not_read"] + g["partly_read"] + g["safety_excluded"] + g.get("changed_not_read", 0), g["not_read"],
                g["partly_read"], g["safety_excluded"], g.get("changed_not_read", 0)),
            "- Logic: %d textual and %d graphical POU(s)/routine(s) changed, %d added, %d removed" % (
                s["textual_routines_changed"], s["graphical_routines_changed"], s["routines_added"], s["routines_removed"]),
            "- Data: %d tag(s) added, %d removed, %d changed; %d data type change(s); %d declaration(s) changed; "
            "%d task change(s); %d I/O mapping change(s)" % (
                s["tags_added"], s["tags_removed"], s["tags_changed"], s["data_types_changed"],
                s["declarations_changed"], s["tasks_changed"], s["io_links_changed"]),
            "- Review questions: %d" % s["questions"], ""]
    if s.get("tag_data_changed") or s.get("tag_data_running_only"):
        out[-1:-1] = ["- Tag data: %d tag(s) with changed data, %d with only values that also change while the "
                      "controller runs, listed under *Tag data*" % (s.get("tag_data_changed", 0),
                                                                    s.get("tag_data_running_only", 0))]
    if not s["changed"]:
        out += ["No differences in what Rungstone compares. That covers only what it read: see *Could not read or "
                "compare*.", ""]

    out += ["## Needs the engineer's attention", ""]
    if r["attention"]:
        out += ["Changes that touch interlocks, permissives, stops, guards, bypasses, safety-related items, I/O "
                "addresses, tasks or time values. Look at these first. This list comes from names and rules: a "
                "signal with an unusual name, or a change written in a way the rules do not recognise, does not "
                "appear here, so it does not replace reading every change below.", ""]
        for i, a in enumerate(r["attention"], 1):
            out.append("%d. **%s**: %s%s" % (i, a["where"], a["why"], " (%s)" % a["ref"] if a.get("ref") else ""))
        out.append("")
    else:
        out += ["The rules found no change touching interlocks, permissives, stops, guards, bypasses, "
                "safety-related items, I/O addresses, tasks or time values. This list comes from names and rules "
                "and can miss a change: it says nothing about the machine, so read the changes below.", ""]

    out += ["## Could not read or compare", ""]
    for kind, title, intro in GAP_TITLES:
        items = [x for x in r["gaps"] if x["kind"] == kind]
        if not items:
            continue
        out += ["### %s" % title, "", intro, ""]
        for x in items:
            out.append("- %s%s" % ("%s (%s): " % (td.code(x["what"]), x["side"]) if x["what"] else "",
                                    x["why"] if x["what"] else lead(x["why"], count)))
        out.append("")

    lg = r["logic"]
    out += ["## Textual logic changes", ""]
    if not lg["textual"]:
        out += ["None.", ""]
    for c in lg["textual"]:
        out += ["### %s%s" % (c["routine"], " (%s)" % c["language"] if c.get("language") else ""), ""]
        out += routine_body(c, count=count)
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
                            "![%s, before and after](%s)" % (inert("%s %s" % (c["routine"], w), count),
                                                             rel(d["svg"], link_base)), ""]
            if not r["drawings_written"]:
                out += ["(No drawings: run with --svg-dir DIR for a side-by-side redrawing of each changed network.)", ""]
        if "content_digest" in (c.get("meta") or {}):
            out += ["Changed, but its graphical content is not read (see *Could not read or compare*). Open both "
                    "versions in the vendor editor.", ""]
        out += routine_body(c, graph=True, count=count)
    for label, key in (("Added", "added"), ("Removed", "removed")):
        if lg[key]:
            out += ["## %s POUs / routines" % label, ""]
            out += ["- `%s` (%s, %d items)%s" % (x["routine"], x.get("kind") or "", x["items"],
                                                 ": writes " + ", ".join("`%s`" % w for w in x["writes"])
                                                 if x["writes"] else "") for x in lg[key]] + [""]

    out += data_section(r["data"], count)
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
    out = inert_lines(out, count)
    if count[0]:
        out[4:4] = ["Text from the exports (or Rungstone's words quoting it) in %d place(s) held line breaks, "
                    "control characters or characters that Markdown or HTML would read as markup. This report shows such text on one line (\u23ce where "
                    "a break was, \ufffd for a control character) with that markup escaped, so it shows as "
                    "written and adds nothing to the report: altered for display. The JSON report and the exports "
                    "have the text as read." % count[0], ""]
    return "\n".join(out) + "\n"


def routine_body(c, graph=False, count=None):
    count = [0] if count is None else count
    out = []
    for g in c.get("graph_gaps") or []:
        out.append("- %s" % lead(g, count))
    for k, v in (c.get("meta") or {}).items():
        if k != "content_digest":
            out.append("- %s: %s -> %s" % (lead(k, count), v["old"], v["new"]))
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


def data_section(d, count=None):
    count = [0] if count is None else count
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
                out.append("- %s: %s" % (lead(x["name"], count), "added" if x["new"] else "removed"))
                continue
            out.append("- %s: %s" % (lead(x["name"], count), "; ".join("%s %s -> %s" % (k, x["old"].get(k), x["new"].get(k))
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
    tdl = td.markdown(d.get("tag_data") or {}, heading="###")
    if tdl:
        empty = False
        out += tdl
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
    by_side = dict((sd, [p for p, h in sides.items() if sd in h]) for sd in ("before", "after"))
    if len(by_side["before"]) == 1 and len(by_side["after"]) == 1 and len(sides) == 2:
        # one file compared with one file of another name: they are each other's other side
        pair = dict(sides[by_side["before"][0]], **sides[by_side["after"][0]])
        sides = dict((p, pair) for p in sides)
    for g in report["gaps"]:
        key = g.get("file") or g["what"]
        if g["kind"] not in ("not_read", "partly_read", "safety_excluded") or key not in sides:
            continue
        h = sides[key]
        if "before" in h and "after" in h:
            if h["before"] is None or h["after"] is None:
                g["bytes"] = "unknown"
                g["why"] += " Whether it changed is unknown (it could not be read on both sides)."
                continue
            g["bytes"] = "differ" if h["before"] != h["after"] else "same"
            g["why"] += (" The file's bytes differ between before and after, so it changed: review it in its own "
                         "tool." if g["bytes"] == "differ" else " Same bytes before and after.")
        else:
            g["bytes"] = "only " + ("before" if "before" in h else "after")
            g["why"] += " The file is only in the %s export." % ("before" if "before" in h else "after")


def own_folder(what, own):
    """A real git directory or Rungstone's own state folder (or a path inside one), as walk() recognised them:
    they stay in the gap list with whether their bytes changed, but a rerun or a second clone must not put them
    first in the attention list. A folder that only has one of those names is user content."""
    what = str(what or "").replace("\\", "/")
    return any(what == o or what.startswith(o) for o in own)


def attend_unread(report, own=()):
    """Files that changed but were not compared (not read, read in part, or safety-related and excluded) go to
    the attention list too: a change there is one this report cannot describe."""
    hit = [g for g in report["gaps"] if g["kind"] in ("not_read", "partly_read", "safety_excluded")
           and g.get("bytes") in ("differ", "only before", "only after", "unknown") and not own_folder(g["what"], own)]
    if not hit:
        return
    # a file with a gap on each side is named once
    seen, one = set(), []
    for g in hit:
        if g["what"] not in seen:
            seen.add(g["what"])
            one.append(g)
    hit = one
    names = ", ".join("`%s`%s" % (g["what"], "" if g["bytes"] == "differ" else " (%s)" % g["bytes"]) for g in hit[:12])
    report["attention"].insert(0, {"where": "files not compared", "ref": None, "why": (
        "These files changed, or could not be checked on both sides, and this report did not compare them: %s%s. "
        "Review each in its own tool; see *Could not read or compare*." % (
            names, ", and %d more" % (len(hit) - 12) if len(hit) > 12 else ""))})
    report["summary"]["attention"] = len(report["attention"])


def folder_entries(folders, root):
    """Inputs rows and gap entries for folders summarised (.git, .rungstone) or not followed (links)."""
    out = []
    for x in folders:
        label = os.path.relpath(x["path"], root).replace("\\", "/") + "/"
        if x["kind"] == "link":
            out.append((label, None, "a link to a folder; not followed, so nothing in it was compared"))
        else:
            digest, n, by_size = folder_digest(x["path"])
            what = "git's own data" if os.path.basename(x["path"]) == ".git" else "Rungstone's own state"
            out.append((label, digest, "%s (%d files), not a PLC export: not compared, and not an attention item%s%s" % (
                what, n, "; use --git to compare revisions" if what.startswith("git") else "",
                "; past %d MiB compared by file names and sizes only" % (FOLDER_HASH_CAP // 1048576) if by_size else "")))
    return out


def run_files(a):
    for p in (a.before, a.after):
        if not os.path.exists(p):
            raise SystemExit("no such file or folder: %s" % p)
    sides = []
    for root in (a.before, a.after):
        plc, other, folders = walk([root])
        hashes, unreadable = {}, {}
        for f in plc + other:
            hashes[f], why = try_sha256(f)
            if why:
                unreadable[f] = why
        # a PLC file that cannot be opened is listed, not compared
        other += [f for f in plc if f in unreadable]
        plc = [f for f in plc if f not in unreadable]
        labels = dict((f, os.path.relpath(f, root).replace("\\", "/") if os.path.isdir(root) else os.path.basename(f))
                      for f in plc + other)
        sides.append({"root": root, "plc": plc, "other": sorted(other), "folders": folder_entries(folders, root),
                      "own": [os.path.relpath(x["path"], root).replace("\\", "/") + "/" for x in folders
                              if x["kind"] == "summary"],
                      "hashes": hashes, "unreadable": unreadable, "labels": labels})
    b, af = sides
    seen = ([], [])
    res = de.run(b["plc"], af["plc"], a.allow_suspected, a.context, None, a.svg_dir,
                 (base(a.before) or "before", base(a.after) or "after"), seen=seen,
                 roots=(a.before, a.after), keep=a.keep)
    changed = [f for sd in sides for f in sd["plc"] + sd["other"]
               if sd["hashes"].get(f) and try_sha256(f)[0] != sd["hashes"][f]]
    labels = dict(b["labels"])
    labels.update(af["labels"])
    for pr in seen[0] + seen[1]:
        pr["_label"] = labels.get(pr.get("file"), pr.get("file"))
    inputs = describe_inputs("before", b["plc"], seen[0], labels, b["hashes"]) + \
        describe_inputs("after", af["plc"], seen[1], labels, af["hashes"])
    others = ([], [])
    for i, (side, sd) in enumerate((("before", b), ("after", af))):
        for f in sd["other"]:
            inputs.append({"side": side, "path": sd["labels"][f], "format": None, "status": "not read",
                           "sha256": sd["hashes"].get(f)})
            entry = {"path": f, "label": sd["labels"][f]}
            if f in sd["unreadable"]:
                entry["why"] = "the file %s" % sd["unreadable"][f]
            others[i].append(entry)
        for label, digest, why in sd["folders"]:
            inputs.append({"side": side, "path": label, "format": "folder", "status": "not read", "sha256": digest})
            others[i].append({"path": label, "label": label, "why": why})
    inputs.sort(key=lambda x: (x["side"] != "before", x["path"]))
    report = build(res, seen, others, None, None, inputs, a.before, a.after, "files", a.svg_dir)
    note_bytes(report)
    for f in changed:
        report["gaps"].insert(0, gap("not_read", "both", labels.get(f, f), "this input changed while it was being "
                                                                         "read; run the report again on a stable copy"))
        report["gaps"][0]["bytes"] = "unknown"
    attend_unread(report, b["own"] + af["own"])
    return report


def run_git(a):
    if len(a.git) > 2 or a.before or a.after:
        raise SystemExit("--git takes one or two revisions and no BEFORE/AFTER paths")
    rev_b, rev_a = a.git[0], (a.git[1] if len(a.git) > 1 else None)
    tmp = tempfile.mkdtemp(prefix="rungstone-change-")
    top_dir = git_safe._git_dir(a.repo)[1]
    if os.path.realpath(tmp).startswith(os.path.join(os.path.realpath(top_dir), "")):
        shutil.rmtree(tmp, ignore_errors=True)
        raise SystemExit("refused: the temporary folder (%s) is inside the repository; set TMPDIR to a folder outside "
                         "it, so nothing is written into the repository" % tmp)
    try:
        consult = {}
        of, nf, cf, listing = de.git_sides(a.repo, rev_b, rev_a, a.path, tmp, consult=consult)
        top = de.git(a.repo, "rev-parse", "--show-toplevel").decode().strip()
        sb = de.resolve_rev(top, rev_b)
        sa = de.resolve_rev(top, rev_a) if rev_a else None
        # every other changed file, build-output and state folders included, is listed as not compared
        git_others = de.git_changes(top, sb, sa, a.path, wanted=lambda n: bool(n) and not de.wanted(n))
        hashes = dict((f, sha256(f)) for f in of + nf)
        seen = ([], [])
        res = de.run(of, nf, a.allow_suspected, a.context, cf, a.svg_dir, (rev_b, rev_a or "working tree"), seen=seen,
                     roots=(os.path.join(tmp, "old"), os.path.join(tmp, "new")), listing_only=True,
                     keep=a.keep, consult=consult)
        de.add_git_safety(res, listing)   # changed files in a TwinSAFE folder: named, bytes compared, never read
        if not rev_a:
            res.setdefault("not_compared", []).append(
                "Working-tree files that git ignores (.gitignore and the repository's exclude list): they are not "
                "part of either revision.")
        labels = dict((f, os.path.relpath(f, os.path.join(tmp, side)).replace("\\", "/"))
                      for side, fs in (("old", of), ("new", nf)) for f in fs)
        for pr in seen[0] + seen[1]:
            pr["_label"] = labels.get(pr.get("file"), pr.get("file"))
        inputs = describe_inputs("before", of, seen[0], labels, hashes) + describe_inputs("after", nf, seen[1], labels, hashes)
        report = build(res, seen, ([], []), listing, git_others, inputs, rev_b, rev_a or "working tree", "git", a.svg_dir)
        # the revisions were checked out into a temporary folder: a path in it reads as the repository path
        report = de.scrub_roots(report, [os.path.join(r, side) for r in set((tmp, os.path.realpath(tmp)))
                                      for side in ("old", "new")])
        status = dict((x.get("path"), x.get("status")) for x in listing)
        for g in report["gaps"]:
            if g["kind"] in ("not_read", "partly_read") and g["what"] in status and \
                    not str(status[g["what"]]).startswith("skipped"):
                g["why"] += " This file is %s between the revisions: review it in its own tool." % status[g["what"]]
                g["bytes"] = "differ"
        # files under the repository's own Rungstone state folder (with its marker) are the tool's output
        attend_unread(report, [".rungstone/"] if is_state_dir(os.path.join(top, ".rungstone"), top) else [])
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
    ap.add_argument("--html", help="write the visual page here: one self-contained HTML file with changed ladder rungs "
                                   "drawn before and after (rung_page.py)")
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
    for what, p in (("--md", a.md), ("-o", a.out), ("--svg-dir", a.svg_dir), ("--html", a.html)):
        if p:
            outside_inputs(p, inputs, what)
    a.keep = {} if a.html else None
    if a.git:
        if not os.path.isdir(a.repo):
            raise SystemExit("--repo %s is not a folder" % a.repo)
        if git_safe._git_dir(a.repo) is None:
            raise SystemExit("refused: %s is not inside a git repository, so --git has no revisions to read. Give the "
                             "repository with --repo, or compare two folders of exports instead." % a.repo)
        git_safe.check_repo(a.repo)
        report = run_git(a)
    else:
        report = run_files(a)
    link_base = a.link_base or (os.path.dirname(os.path.abspath(a.md)) if a.md else None)
    if a.md:
        os.makedirs(os.path.dirname(os.path.abspath(a.md)), exist_ok=True)
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(to_markdown(report, link_base))
    page_error = None
    if a.html:
        # the page must never take the text report down: if building it raises, the Markdown and JSON are still
        # written in full, the reason is printed, and the exit code is the internal-error one
        try:
            page, stats = rung_page.page(report, a.keep, to_markdown(report, link_base))
        except Exception as e:  # a bug in the page builder
            page_error = "the page could not be built (%s: %s); no page was written; the text report is complete" % (
                type(e).__name__, e)
            report["page"] = {"html": None, "error": page_error}
            sys.stderr.write("change_report: %s\n" % page_error)
        else:
            report["page"] = {"html": a.html, "drawn": stats["drawn"], "shown_as_text": stats["text"],
                              "words_and_drawing_disagree": stats["disagree"],
                              "rung_text_laid_out": stats["rung_text_laid_out"],
                              "rung_text_shown_as_one_line": stats["rung_text_plain"]}
            os.makedirs(os.path.dirname(os.path.abspath(a.html)), exist_ok=True)
            with open(a.html, "w", encoding="utf-8") as f:
                f.write(page)
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    written = [p for p in (a.md, a.out, a.svg_dir, None if page_error else a.html) if p]
    for p in written:
        mark_state_dir(p, inputs)
    if written:
        print(json.dumps({"written": a.out, "md": a.md, "html": None if page_error else a.html,
                          "summary": report["summary"]}))
    else:
        print(text)
    return PAGE_FAILED if page_error else None


if __name__ == "__main__":
    sys.exit(main())
