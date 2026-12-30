"""
diff_exports.py - what changed between two exports of the same PLC project, and what it affects.

Compares two versions (L5X, SimaticML, SCL, PLCopen XML, TwinCAT, ST, ladder text: anything
parse_project.py reads) and reports, per routine/POU, the rungs or lines that were added, removed or
changed, with the tags each change reads and writes, plus changes to tags, data types, interfaces,
tasks and library code. "Affects" lists where else the written tags are read, so the engineer can see
what a change reaches beyond the lines that moved. For CODESYS and TwinCAT, whose project files are
binary or noisy in version control, this gives a readable review of a change:

- each side can be one file or a project folder (TwinCAT .TcPOU/.TcGVL/.TcDUT/.TcTTO plus the
  .tsproj or .xti with the real-time tasks and I/O mapping; CODESYS PLCopen XML exports);
- or two git revisions of a repository (--git), read with `git diff --name-status` and `git show`
  only: nothing is checked out, written to the repository or changed in it;
- declarations of TwinCAT and PLCopen POUs, GVLs and DUTs are also compared line by line (the
  plc_text.py view), so initial values, comments and pragmas that changed show up;
- TwinCAT I/O mapping links (PLC variable <-> device channel) are compared when the .tsproj or .xti
  is part of the input;
- graphical networks (LD, FBD, CFC, SFC, GRAPH; see graph_model.py) are compared as graphs: elements,
  parameters, steps, transitions and wires added, removed or changed, and with --svg-dir a side-by-side
  SVG redrawing per changed network is written into that folder (and nowhere else).

Safety logic is excluded from both versions and its content never compared: a fingerprint of it (or of
its file's bytes) says only whether it changed. If anything safety-related was added, removed or changed,
say so and hand it to the safety team.

Rockwell tag data and SimaticML start values are compared under Tag data (tag_data.py), and every other part of a Rockwell export is
accounted for (l5x_parts.py): a part Rungstone does not read that differs is listed under "Changed, not read by
Rungstone" with its path in the file.

Not compared: HMI files, device configuration other than TwinCAT I/O links, and
CODESYS I/O mapping other than AT addresses. Initial values written in declarations (TwinCAT, PLCopen, ST and SCL
source) are compared when the export itself is given; a saved parse holds no declaration text, and what it lacks is
recorded as not read (dependency_map.saved_parse_not_read).

Usage:
  python3 diff_exports.py OLD NEW [--md report.md] [-o out.json] [--context 1] [--svg-dir DIR]
  python3 diff_exports.py --git REV_OLD [REV_NEW] [--repo DIR] [--path P ...] [--md ...] [-o ...]
      (REV_NEW defaults to the working tree; --path limits the comparison to those folders or files)
"""

import argparse
import difflib
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dependency_map as dm  # noqa: E402
import export_facts  # noqa: E402
import git_safe  # noqa: E402
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import graph_svg as gs  # noqa: E402
import input_files  # noqa: E402
import plc_text  # noqa: E402
import st_guards  # noqa: E402
from line_match import LineMatcher  # noqa: E402
import l5x_parts  # noqa: E402
import acd_source  # noqa: E402
import tag_data as td  # noqa: E402
from _shared import linear_re  # noqa: E402
from _shared import mdtext as mt  # noqa: E402

# Files a project folder or a git change set is searched for. Plain .txt and .csv are left out of
# folder searches (too common); name them directly to include them.
PLC_EXT = dm.pp.PLC_EXT          # one list for folder mode, git mode and parse_project.py
SKIP_DIRS = dm.pp.SKIP_DIRS
DROP_FORMATS = dm.pp.NOT_READ_FORMATS   # reported under "Not read", never compared


READ_BY_CAP = 12   # readers listed per changed tag; the rest are counted in read_by_more


def readers_md(a, nothing):
    """The "also read by" cell of one entry of "affects"."""
    if not a["read_by"]:
        return nothing
    more = a.get("read_by_more")
    return mt.codes(a["read_by"], "; ", table=True) + ("; and %d more" % more if more else "")


def norm(text):
    return re.sub(r"\s+", " ", (text or "").strip())


def items_of(r):
    if r.get("rungs"):
        return "rung", [(x.get("number"), x.get("text") or "", x.get("comment")) for x in r["rungs"]]
    if r.get("lines"):
        return "line", [(x.get("number"), x.get("text") or "", None) for x in r["lines"]]
    if r.get("networks"):
        graphs = [x["graph"] for x in r["networks"] if x.get("graph")]
        out = []
        for x in r["networks"]:
            if not x.get("graph"):
                if x.get("refs") is not None or x.get("language") == "STL":
                    # a text network that carries its own references (STL): one item per statement, with what
                    # that statement reads, and what its network writes (the statements of a network feed its
                    # assignments), not an ST reading of its text
                    rs = x.get("refs") or []
                    stmts = [t for t in (x.get("text") or "").split("\n") if t.strip()] or [""]
                    writes = set(t["tag"].lstrip("#").split("[")[0] for t in rs if t["access"] in ("write", "unknown"))
                    for i, text in enumerate(stmts):
                        mine = [t for t in rs if t.get("stmt", 0) == i] if len(stmts) > 1 else rs
                        reads = set(t["tag"].lstrip("#").split("[")[0] for t in mine if t["access"] == "read")
                        own = set(t["tag"].lstrip("#").split("[")[0] for t in mine
                                  if t["access"] in ("write", "unknown"))
                        out.append(("%s.%d" % (x.get("number"), i + 1) if len(stmts) > 1 else x.get("number"), text,
                                    (x.get("comment") or x.get("title")) if i == 0 else None, (reads, writes), own))
                    continue
                out.append((x.get("number"), x.get("text") or "", x.get("comment") or x.get("title")))
                continue
            # a graphical network: one item per statement of its exact text, with the references the graph gives.
            # In a ladder body that holds several networks (PLCopen LD), each statement is numbered by the network
            # it is in (body.network, and body.network.k when a network holds several), networks in document order
            lines = gm.describe_lines(graphs, x["graph"], with_node=True)
            nets = gm.ld_networks(x["graph"])
            if nets and all(nid in nets for _, _, nid in lines):
                per = {}
                for text, rs, nid in lines:
                    per.setdefault(nets[nid], []).append((text, rs))
                numbered = [("%s.%d" % (x.get("number"), n) if len(per[n]) == 1 else "%s.%d.%d" % (x.get("number"), n, k + 1),
                             text, rs) for n in sorted(per) for k, (text, rs) in enumerate(per[n])]
            else:
                numbered = [("%s.%d" % (x.get("number"), i + 1), text, rs) for i, (text, rs, _) in enumerate(lines)]
            for i, (number, text, rs) in enumerate(numbered):
                reads = set(t["tag"].lstrip("#").split("[")[0] for t in rs if t["access"] == "read")
                writes = set(t["tag"].lstrip("#").split("[")[0] for t in rs if t["access"] in ("write", "unknown"))
                out.append((number, text, (x.get("comment") or x.get("title")) if i == 0 else None, (reads, writes)))
        return "network", out
    return "item", []


def code_in_comments(items, scl):
    """{index: code} for the lines of structured-text items that a comment over several lines covers, in whole or in
    part: the line with everything that is not code blanked. Read on its own, such a line looks like code."""
    texts = [x[1] for x in items]
    if not any("(*" in t or "/*" in t for t in texts):
        return {}
    out = {}
    for k, (text, code) in enumerate(zip(texts, plc_text.st_code_lines(texts, scl))):
        if code == text:   # nothing blanked: no comment here
            continue
        alone, after = plc_text.st_code_lines([text, "x"], scl)
        if code != alone or after != "x":
            out[k] = code
    return out


def item_refs(items, kind, language, known_types):
    """Reads and writes of a run of items: from the graph where an item carries them, else from its text."""
    reads, writes = set(), set()
    plain = [x for x in items if len(x) < 4]
    for x in items:
        if len(x) >= 4:
            reads.update(x[3][0])
            writes.update(x[3][1])
    if plain:
        r, w = refs("\n".join(x[1] for x in plain), kind, language, known_types)
        reads.update(r)
        writes.update(w)
    return reads, writes


def written_tokens(items, kind, language, known_types):
    """{a name item_refs gives as written: [the tokens that write it, with their indexes and members]} for (number,
    text, ...) items of a ladder or text routine. A network's names come from its graph, which does not keep indexes."""
    text = "\n".join(x[1] or "" for x in items)
    if kind not in ("rung", "line") or not text.strip():
        return {}
    ladder = kind == "rung" and language not in ("ST", "SCL")
    out = {}
    for t, a, _ in dm.refs_from_ladder(text, {}) if ladder else dm.refs_from_st(text, language == "SCL", known_types):
        if a in ("write", "unknown") and t.lstrip("#") not in out.setdefault(t.lstrip("#").split("[")[0], []):
            out[t.lstrip("#").split("[")[0]].append(t.lstrip("#"))
    return out


def own_writes(items, writes):
    """What the items themselves write: an STL statement item carries its own writes as a 5th element (its 4th
    holds what its whole network writes); for every other item, the writes item_refs gave."""
    if not any(len(x) >= 5 for x in items):
        return writes
    out = set()
    for x in items:
        out.update(x[4] if len(x) >= 5 else x[3][1] if len(x) >= 4 else ())
    return out


def rid(r):
    return "%s/%s" % (r["program"], r["name"]) if r.get("program") and r.get("program") != r.get("name") else r.get("name")


def refs(text, kind, language, known_types):
    if not text.strip():
        return set(), set()
    if kind == "rung" and language not in ("ST", "SCL"):
        rs = dm.refs_from_ladder(text, {})
    else:
        rs = dm.refs_from_st(text, language == "SCL", known_types)
    reads = {t.lstrip("#").split("[")[0] for t, a, _ in rs if a == "read"}
    writes = {t.lstrip("#").split("[")[0] for t, a, _ in rs if a in ("write", "unknown")}
    return reads, writes


def index(projects):
    """Routines, tags, types, tasks, safety exclusions and library items of one side, by name. A name defined in
    more than one file of the same side (a POU in a backup copy, two exports of the same block) gets the file
    added to its key, "Main [old/Main.st]", so no definition silently replaces another."""
    getters = (
        lambda pr: [(rid(r), r) for r in pr.get("routines", [])],
        # a global is matched by where its list is in full (a PLCopen list named with its place only when another
        # list of its name is in the file: parse_project.po_global_places), so it keeps its identity when such a
        # list is added or removed; it is shown with the scope its own version gives it
        lambda pr: [(("global:" + t["place"] if t.get("place") else (t.get("scope") or "")) + "::" + (t.get("name") or ""), t)
                    for t in pr.get("tags", [])],
        lambda pr: [(d.get("name"), d) for d in pr.get("data_types", [])],
        lambda pr: [("%s (%s)" % (t.get("name"), t["source"]) if t.get("source") else t.get("name"), t)
                    for t in pr.get("tasks", [])],
        lambda pr: [(e.get("name"), e) for e in pr.get("excluded_safety", [])],
        lambda pr: [(e.get("name"), e) for e in pr.get("third_party", [])],
    )
    out = []
    for get in getters:
        files_of = {}
        for pr in projects:
            for k, _ in get(pr):
                files_of.setdefault(k, set()).add(id(pr))
        d, numbers = {}, {}
        for pr in projects:
            for k, v in get(pr):
                if len(files_of[k]) > 1:
                    k = "%s [%s]" % (k, pr.get("rel") or os.path.basename(pr.get("file") or ""))
                d[unique_key(d, k, numbers)] = v
        out.append(d)
    return tuple(out)


def unique_key(d, k, numbers):
    """k, or, when one file states the same name twice, k with its place in document order ("x (2)"), so the
    second never silently replaces the first. numbers: a dict kept with d, the next number to try for each name."""
    if k not in d:
        return k
    n = numbers.get(k, 2)
    while "%s (%d)" % (k, n) in d:
        n += 1
    numbers[k] = n + 1
    return "%s (%d)" % (k, n)


def type_text(t):
    """A data type as written, with spacing that does not change it removed (ARRAY [0..9] OF X = ARRAY[0..9] OF X)."""
    if not t:
        return t
    t = re.sub(r"\s*(\[|\.\.|,)\s*", r"\1", " ".join(t.split()))
    return re.sub(r"\s+\]", "]", t)


def withheld_places(a, b):
    """What changed in the definition of a data type withheld as safety-related, said by place only: a and b are
    its [place, fingerprint] lists before and after (parse_project.withhold_safety_types)."""
    places = [x[0] for x in (b if len(b) >= len(a) else a)]
    fa, fb = [x[1] for x in a], [x[1] for x in b]
    changed = [p for i, p in enumerate(places) if (fa[i] if i < len(fa) else None) != (fb[i] if i < len(fb) else None)]
    what = ("%d member place(s) differ: %s" % (len(changed), ", ".join(td.code(p) for p in changed))
            if changed else "no member place differs, so the change is elsewhere in the definition (for example an "
            "initial or start value, a comment, a pragma, an attribute or the type's own declaration)")
    return ("the definition changed; %s (%d before, %d after). Member names, types, values and descriptions are "
            "withheld because the data type is excluded as safety-related" % (what, len(a), len(b)))


def enum_map(d):
    """Enum value -> its value, in declaration order. A value with none written takes the one before it plus one
    (the first takes 0), so reordering implicit values shows as renumbering; after a value that is not a plain
    integer it is shown as "(implicit, after NAME)"."""
    out, prev = {}, (None, -1)
    for n, v in d.get("values") or []:
        if v is None:
            num = prev[1] + 1 if isinstance(prev[1], int) else None
            out[n] = "%d (implicit)" % num if num is not None else "(implicit, after %s)" % prev[0]
        else:
            out[n], num = v, int_value(v)
        prev = (n, num)
    return out


def int_value(v):
    """An enum value written as a plain integer (5, -1, 16#1F, INT#3), else None."""
    v = re.sub(r"^[A-Z]*INT#", "", (v or "").strip().replace("_", ""), flags=re.I)
    m = re.fullmatch(r"(2|8|16)#([0-9A-F]+)", v, re.I)
    try:
        return int(m.group(2), int(m.group(1))) if m else int(v)
    except ValueError:
        return None


AOI_PARAM_FIELDS = ("data_type", "usage", "required", "visible", "external_access", "dimensions", "constant", "radix",
                    "description")
AOI_LOCAL_FIELDS = ("data_type", "external_access", "dimensions", "radix", "description")


def diff_aois(old_projects, new_projects):
    """Add-On Instruction definitions: added, removed, and for those in both: revision, description, the scan modes
    it executes (Prescan, Postscan, EnableInFalse), parameter order, each parameter's type, usage, Required, Visible,
    ExternalAccess, Dimensions, Constant, Radix and description, and each local tag's type, ExternalAccess,
    Dimensions, Radix and description. Default values are tag data and are not compared. The AOI's routines are
    compared with the other routines. The order of the local tags is compared too."""
    def idx(projects):
        return {a.get("name"): a for pr in projects for a in pr.get("aois") or [] if a.get("name")}
    a, b = idx(old_projects), idx(new_projects)
    out = {"added": sorted(set(b) - set(a), key=str), "removed": sorted(set(a) - set(b), key=str), "changed": []}
    for k in sorted(set(a) & set(b), key=str):
        changes = []
        for f, item in (("revision", "revision"), ("description", "description"), ("execute", "scan modes executed")):
            if a[k].get(f) != b[k].get(f):
                changes.append({"item": item, "old": a[k].get(f), "new": b[k].get(f)})
        # operands of an AOI call in ladder are positional: a new parameter order changes every call
        oa = [p.get("name") for p in a[k].get("parameters") or []]
        ob = [p.get("name") for p in b[k].get("parameters") or []]
        if [n for n in oa if n in ob] != [n for n in ob if n in oa]:
            changes.append({"item": "parameter order", "old": ", ".join(n for n in oa if n in ob),
                            "new": ", ".join(n for n in ob if n in oa)})
        # local tags in another order: reported as written, with no claim about what it changes
        la = [p.get("name") for p in a[k].get("local_tags") or []]
        lb = [p.get("name") for p in b[k].get("local_tags") or []]
        if [n for n in la if n in lb] != [n for n in lb if n in la]:
            changes.append({"item": "local tag order", "old": ", ".join(n for n in la if n in lb),
                            "new": ", ".join(n for n in lb if n in la)})
        for group, fields in (("parameters", AOI_PARAM_FIELDS), ("local_tags", AOI_LOCAL_FIELDS)):
            pa = {p.get("name"): p for p in a[k].get(group) or []}
            pb = {p.get("name"): p for p in b[k].get(group) or []}
            label = "parameter" if group == "parameters" else "local tag"
            for n in [x for x in pa if x not in pb]:
                changes.append({"item": "%s %s" % (label, n), "old": "present", "new": "removed"})
            for n in [x for x in pb if x not in pa]:
                changes.append({"item": "%s %s" % (label, n), "old": None, "new": "added"})
            for n in [x for x in pa if x in pb]:
                for f in fields:
                    if pa[n].get(f) != pb[n].get(f):
                        changes.append({"item": "%s %s %s" % (label, n, f), "old": pa[n].get(f), "new": pb[n].get(f)})
        if changes:
            out["changed"].append({"name": k, "changes": changes})
    return out


def order_numbers(r):
    """The execution order numbers a graphical routine stores, element by element in the export's order."""
    return [[n.get("order") for n in x["graph"].get("nodes") or []] for x in r.get("networks") or [] if x.get("graph")]


def iface(r):
    out = {}
    for sec in r.get("interface") or []:
        for m in sec.get("members") or []:
            out[m.get("name")] = "%s %s" % (sec.get("section"), m.get("data_type"))
    for name, sig in (r.get("members_sig") or {}).items():  # interface methods and properties (TwinCAT)
        out[name] = sig
    return out


ST_ASSIGN_RE = re.compile(r"^\s*(%s)\s*:=" % plc_text.ST_NAME)


ST_WORD_RE = re.compile(r"[A-Za-z_]\w*")
ST_OPENERS = {"IF", "CASE", "FOR", "WHILE", "REPEAT"}
ST_CLOSERS = {"END_IF", "END_CASE", "END_FOR", "END_WHILE", "END_REPEAT"}


def branch_numbers(items, scl=False):
    """Numbers of structured-text lines inside IF, CASE, FOR, WHILE or REPEAT (or opening one): statements
    there run only on some scans, or many times in one. Keywords count only as whole words of code: comments
    (also across lines and nested), strings and pragmas are blanked first."""
    out, depth = set(), 0
    for x, code in zip(items, plc_text.st_code_lines([x[1] for x in items], scl)):
        words = [w.upper() for w in ST_WORD_RE.findall(re.sub(r'"[^"]*"', " ", code))]  # a quoted name is no keyword
        opens = sum(1 for w in words if w in ST_OPENERS)
        closes = sum(1 for w in words if w in ST_CLOSERS)
        if depth > 0 or opens:
            out.add(x[0])
        depth = max(0, depth + opens - closes)
    return out


def st_writes(items, scl=False):
    """[(index, number, target, top level)] for each structured-text assignment, read from code only."""
    branch = branch_numbers(items, scl)
    out = []
    for k, (x, code) in enumerate(zip(items, plc_text.st_code_lines([x[1] for x in items], scl))):
        for m in re.finditer(r"(?:^|;|\bTHEN\b|\bELSE\b|\bDO\b|:(?!=))\s*(%s)\s*:=" % plc_text.ST_NAME, code, re.I):
            t = m.group(1)
            if t.upper() not in ST_OPENERS and t.upper() != "FOR":
                out.append((k, x[0], t, x[0] not in branch))
    return out


def assigned_twice(items, scl=False):
    """Targets that more than one top-level structured-text line of a routine assigns (outside IF, CASE and
    loops): there the later assignment overrides the earlier one on every scan."""
    seen, twice = set(), set()
    for _, _, t, top in st_writes(items, scl):
        if top:
            (twice if t in seen else seen).add(t)
    return twice


def written_after_top(items, scl=False):
    """{target: line numbers} of writes inside a branch that come after a top-level write of the same target:
    on the scans where the branch runs, they override the top-level write (a maintenance or test bypass)."""
    first_top, out = {}, {}
    for k, num, t, top in st_writes(items, scl):
        if top:
            first_top.setdefault(t, k)
        elif t in first_top:
            out.setdefault(t, []).append(num)
    return out


# ST tokens for line_detail: comments and strings whole, typed literals (T#5S, 16#FF, INT#3), numbers, operands
# with their members and indexes (Tank.Level, Steps[i + 1]), then operators
ST_TOKEN_RE = linear_re.SpanRegex(
    r"<<paren>>|//.*|<<single>>|<<double>>|[A-Za-z_]\w*#[\w.:+\-#]+|\d+#[\w.]+"
    r"|\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?|#?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*|\[[^\]\[]*\])*"
    r"|:=|<=|>=|<>|=>|\*\*|\S", paren=linear_re.PAREN_COMMENT,
    single=linear_re.Span("'", r"(?:\$.|[^'$])*'", body=r"(?:\$.|[^'$])*"),
    double=linear_re.Span('"', r'(?:\$.|[^"$])*"', body=r'(?:\$.|[^"$])*'))
ST_WORDS = {"AND", "OR", "XOR", "NOT", "MOD", "IF", "THEN", "ELSIF", "ELSE", "END_IF", "CASE", "OF", "END_CASE",
            "FOR", "TO", "BY", "DO", "END_FOR", "WHILE", "END_WHILE", "REPEAT", "UNTIL", "END_REPEAT", "RETURN",
            "EXIT", "TRUE", "FALSE", "AND_THEN", "OR_ELSE", "CONTINUE", "JMP"}
ST_BINARY = {"AND", "OR", "XOR", "MOD", "AND_THEN", "OR_ELSE", "&", "+", "-", "*", "/", "**", "=", "<>", "<", ">", "<=",
             ">=", ","}


def line_detail(old_items, new_items):
    """What changed inside each changed ST line, by token: [{"old", "new", "line_old", "line_new", "changes":
    [{"old": text, "new": text, "names": [operands], "joined_by": operator}]}]. Lines are paired in order when the
    hunk holds as many old lines as new ones. A NOT added or removed is told with the operand it applies to
    (NOT Run_Prev -> Run_Prev); a term added or removed whole is told without the AND/OR that joins it, which is
    named apart. A line changed in more than half of its tokens is said as rewritten (its old and new text are in
    the hunk). The whole lines stay in the hunk: this only names the parts."""
    if len(old_items) != len(new_items):
        return []
    out = []
    for x, y in zip(old_items, new_items):
        ma, mb = [list(ST_TOKEN_RE.finditer(z.get("code", z["text"]) or "")) for z in (x, y)]
        ta, tb = [m.group(0) for m in ma], [m.group(0) for m in mb]

        def text(ms, i, j):   # the line's own text from token i to token j - 1, as written
            return ms[i].string[ms[i].start():ms[j - 1].end()] if j > i else None
        if ta == tb:
            continue   # differs only in spacing (lines are compared with spaces folded)
        sm = LineMatcher([t.upper() for t in ta], [t.upper() for t in tb])
        entry = {"line_old": x["number"], "line_new": y["number"], "changes": []}
        if sm.ratio() < 0.5:
            entry["rewritten"] = True
            out.append(entry)
            continue
        # changes a few tokens apart are one change: NOT x -> (NOT x OR y), not "(" added and "y )" added
        for op, i1, i2, j1, j2 in gd.merge_short_equal(sm.get_opcodes(), short=2):
            if op == "equal":
                continue
            if op in ("delete", "insert"):
                # a run added or removed can often stand one or more tokens to the left or right with the same
                # result (AND NOT x AND NOT y -> AND NOT y: "x AND NOT" or "AND NOT x"): the place that makes it a
                # whole term with its joining operator is taken
                toks, s, e = (ta, i1, i2) if op == "delete" else (tb, j1, j2)
                s, e = term_aligned(toks, s, e)
                i1, i2, j1, j2 = (s, e, j1, j2) if op == "delete" else (i1, i2, s, e)
            # NOT (or a unary minus) alone added or removed: told with the operand it applies to
            if all(t.upper() in ("NOT", "-") for t in ta[i1:i2] + tb[j1:j2]) and i2 < len(ta) and j2 < len(tb) \
                    and ta[i2].upper() == tb[j2].upper():
                i2, j2 = i2 + 1, j2 + 1
            joined = None
            if (i2 > i1) != (j2 > j1):   # a term added or removed whole: without the operator that joins it
                if i2 - i1 > 1 and ta[i1].upper() in ST_BINARY:
                    joined, i1 = ta[i1], i1 + 1
                elif i2 - i1 > 1 and ta[i2 - 1].upper() in ST_BINARY:
                    joined, i2 = ta[i2 - 1], i2 - 1
                elif j2 - j1 > 1 and tb[j1].upper() in ST_BINARY:
                    joined, j1 = tb[j1], j1 + 1
                elif j2 - j1 > 1 and tb[j2 - 1].upper() in ST_BINARY:
                    joined, j2 = tb[j2 - 1], j2 - 1
            sa, sb = ta[i1:i2], tb[j1:j2]
            names = sorted(set(t for t in sa + sb if re.match(r"^#?[A-Za-z_]", t) and t.upper() not in ST_WORDS
                               and "#" not in t[1:]))
            c = {"old": text(ma, i1, i2), "new": text(mb, j1, j2), "names": names}
            if joined:
                c["joined_by"] = joined
            entry["changes"].append(c)
        out.append(entry)
    return out


def term_aligned(toks, s, e):
    """(s, e) of a run of tokens added or removed, slid left or right over identical tokens to where it starts with
    a joining operator and ends with an operand (else ends with one and starts with an operand); unchanged when
    no such place exists."""
    up = [t.upper() for t in toks]
    cands = [(s, e)]
    a, b = s, e
    while a > 0 and up[a - 1] == up[b - 1]:
        a, b = a - 1, b - 1
        cands.append((a, b))
    a, b = s, e
    while b < len(up) and up[a] == up[b]:
        a, b = a + 1, b + 1
        cands.append((a, b))

    def score(c):
        x, y = c
        first, last = up[x], up[y - 1]
        operand = lambda t: t not in ST_BINARY and t not in ("NOT", "(", ")", ";")  # noqa: E731
        if first in ST_BINARY and operand(last):
            return 2
        if last in ST_BINARY and operand(first):
            return 1
        return 0
    best = max(cands, key=score)
    return best if score(best) else (s, e)


def detail_md(h):
    """Markdown lines naming what changed inside each changed line of a hunk (line_detail), every part from the
    export as a code span."""
    C = mt.code
    out = []
    for d in h.get("within") or []:
        where = "line %s" % mt.num(d["line_new"]) + (" (was %s)" % mt.num(d["line_old"]) if d["line_old"] != d["line_new"] else "")
        if d.get("rewritten"):
            out.append("- %s: rewritten (most of the line changed; both versions are above)" % where)
            continue
        parts = []
        for c in d["changes"]:
            j = " (with the %s joining it)" % C(c["joined_by"]) if c.get("joined_by") else ""
            if c["old"] is None:
                parts.append("%s added%s" % (C(c["new"]), j))
            elif c["new"] is None:
                parts.append("%s removed%s" % (C(c["old"]), j))
            else:
                parts.append("%s -> %s" % (C(c["old"]), C(c["new"])))
        out.append("- %s: %s" % (where, "; ".join(parts)))
    return out


def line_opcodes(a, b):
    """difflib's opcodes for two lists of lines. Equal lists are one equal block, as difflib finds."""
    if a == b:
        return [("equal", 0, len(a), 0, len(b))] if a else []
    return LineMatcher(a, b).get_opcodes()


def diff_routine(old, new, context, known_types):
    kind, a = items_of(old)
    _, b = items_of(new)
    lang = new.get("language") or old.get("language")
    scl = (lang or "").upper() == "SCL"  # Siemens SCL: "..." is a name, not a string
    newly_twice = (assigned_twice(b, scl) - assigned_twice(a, scl)) if kind == "line" else set()
    branch_b = branch_numbers(b, scl) if kind == "line" else set()
    in_a, in_b = (code_in_comments(a, scl), code_in_comments(b, scl)) if kind == "line" else ({}, {})
    code_b = dict(zip([x[0] for x in b], plc_text.st_code_lines([x[1] for x in b], scl))) if kind == "line" else {}
    over_a = written_after_top(a, scl) if kind == "line" else {}
    over_b = dict((t, ns) for t, ns in written_after_top(b, scl).items() if t not in over_a) if kind == "line" else {}
    hunks = []
    for op, i1, i2, j1, j2 in line_opcodes(*[[(norm(x[1]), norm(c[k]) if k in c else norm(x[1])) for k, x in enumerate(s)]
                                               for s, c in ((a, in_a), (b, in_b))]):
        if op == "equal":
            # comment-only changes on otherwise equal items
            for k in range(i2 - i1):
                ca, cb = a[i1 + k][2], b[j1 + k][2]
                if norm(ca) != norm(cb):
                    hunks.append({"op": "comment", "kind": kind, "old": [{"number": a[i1 + k][0], "comment": ca}],
                                  "new": [{"number": b[j1 + k][0], "comment": cb}], "reads": [], "writes": []})
            continue
        old_items = [dict({"number": x[0], "text": x[1]}, **({"code": in_a[k]} if k in in_a else {}))
                     for k, x in enumerate(a[i1:i2], i1)]
        new_items = [dict({"number": x[0], "text": x[1]}, **({"code": in_b[k]} if k in in_b else {}))
                     for k, x in enumerate(b[j1:j2], j1)]
        ro, wo = item_refs([(x[0], in_a.get(k, x[1])) + x[2:] for k, x in enumerate(a[i1:i2], i1)], kind, lang, known_types)
        rn, wn = item_refs([(x[0], in_b.get(k, x[1])) + x[2:] for k, x in enumerate(b[j1:j2], j1)], kind, lang, known_types)
        before = [{"number": x[0], "text": x[1]} for x in a[max(0, i1 - context):i1]] if context else []
        hunks.append({"op": {"replace": "changed", "delete": "removed", "insert": "added"}[op], "kind": kind,
                      "old": old_items, "new": new_items, "context_before": before,
                      "reads": sorted(ro | rn), "writes": sorted(wo | wn),
                      "writes_removed": sorted(own_writes(a[i1:i2], wo) - own_writes(b[j1:j2], wn)),
                      "writes_added": sorted(own_writes(b[j1:j2], wn) - own_writes(a[i1:i2], wo))})
        if kind == "line" and op == "replace":
            within = line_detail(old_items, new_items)
            if within:
                hunks[-1]["within"] = within
        if kind == "line":
            # top-level lines that hold code (not a comment or blank line), for the constant-write rule
            hunks[-1]["top_level"] = [x["number"] for x in new_items
                                      if x["number"] not in branch_b and code_b.get(x["number"], "").strip()]
            nums = set(x["number"] for x in new_items)
            again_in_branch = sorted(t for t, ns in over_b.items() if nums.intersection(ns))
            if again_in_branch:
                hunks[-1]["written_in_branch"] = again_in_branch
        again = sorted(set(m.group(1) for m in (ST_ASSIGN_RE.match(code_b.get(x["number"], "")) for x in new_items
                                                if x["number"] not in branch_b) if m) & newly_twice)
        if again:
            # a target the new version assigns on more than one line, and the old one did not: the later
            # assignment overrides the earlier one each scan unless they sit in different branches
            hunks[-1]["assigned_again"] = again
    io, inew = iface(old), iface(new)
    iface_changes = []
    for n in sorted(set(io).union(inew), key=str):
        if io.get(n) != inew.get(n):
            iface_changes.append({"name": n, "old": io.get(n), "new": inew.get(n)})
    meta = {}
    for k in ("language", "extends", "implements", "kind", "content_digest"):
        if old.get(k) != new.get(k):
            meta[k] = {"old": old.get(k), "new": new.get(k)}
    return hunks, iface_changes, meta


def io_index(projects):
    out = {}
    for pr in projects:
        for l in pr.get("io_links", []):
            out.setdefault(l.get("plc"), set()).add(l.get("device"))
    return out


def decl_index(objs, names=None):
    """Declarations by "KIND name"; a name declared in two files gets the file added, as in index(). An object
    with a place (a PLCopen global list: parse_project.po_global_places) is keyed by it, so it is matched across
    versions by where it is; names, when given, gets the name each key is shown with."""
    objs = [o for o in objs or [] if not o.get("excluded") and o.get("declaration")]
    files_of = {}
    for o in objs:
        files_of.setdefault("%s %s" % (o["kind"], o.get("place") or o["name"]), set()).add(o.get("_file"))
    out, numbers = {}, {}
    for o in objs:
        base = "%s %s" % (o["kind"], o.get("place") or o["name"])
        k = base
        if len(files_of[k]) > 1:
            k = "%s [%s]" % (k, o.get("rel") or os.path.basename(o.get("_file") or ""))
        k = unique_key(out, k, numbers)
        out[k] = o["declaration"]
        if names is not None:
            names[k] = o["name"] + k[len(base):]
    return out


class Hunks(list):
    """The hunks of one declaration part; old, new: all its lines in each version (review_change reads the whole
    declaration a changed line is part of). Not printed."""
    old = new = None


PLAIN_COPY = "%s (plain-text copy of the interface)"
DECLARED_RE = re.compile(r'^\s*("[^"]+"|[A-Za-z_]\w*)\s*(?:,|(?:AT\s+\S+\s*)?:(?!=))', re.I)


def plain_copies(objs):
    """The plain-text copies of interfaces a CODESYS PLCopen export holds (plc_text), as objects of their own."""
    return [dict(o, name=name, declaration=lines, place=None) for o in objs or [] if not o.get("excluded")
            for name, lines in o.get("plain") or []]


def plain_changes(old_objs, new_objs, context, shown):
    """The changes in plain-text copies that the changes of the elements (shown) do not already say: a line of a
    variable that is not in them, or a line with other words."""
    out = []
    for d in _diff_declarations(plain_copies(old_objs), plain_copies(new_objs), context):
        lines = [x["text"] for e in shown if (e["object"] + ".").startswith(d["object"].split(" [")[0] + ".")
                 for h in e["hunks"] for x in h["old"] + h["new"]]
        names = set(m.group(1).upper() for m in map(DECLARED_RE.match, lines) if m)
        words = set(w.upper() for l in lines for w in re.findall(r"\w+", l))

        def said(text):
            m = DECLARED_RE.match(text)
            return m.group(1).upper() in names if m else set(w.upper() for w in re.findall(r"\w+", text)) <= words
        kept = [h for h in d["hunks"] if not all(said(x["text"]) for x in h["old"] + h["new"])]
        if kept:
            hunks = Hunks(kept)
            hunks.old, hunks.new = d["hunks"].old, d["hunks"].new
            out.append(dict(d, object=PLAIN_COPY % d["object"], hunks=hunks))
    return out


def diff_declarations(old_objs, new_objs, context):
    """Line diffs of declarations present in both versions (initial values, comments, pragmas included)."""
    out = _diff_declarations(old_objs, new_objs, context)
    return out + plain_changes(old_objs, new_objs, context, out)


def _diff_declarations(old_objs, new_objs, context):
    shown_a, shown_b = {}, {}
    a = decl_index(old_objs, shown_a)
    b = decl_index(new_objs, shown_b)
    # the name both versions give it; a list the two versions name differently (another list of its name was
    # added or removed) is shown with where it is, which both share
    shown = dict((k, shown_b[k] if shown_a.get(k) == shown_b.get(k) else k.split(" ", 1)[1]) for k in shown_b)
    out = []
    for k in sorted(set(a) & set(b)):
        x, y = a[k], b[k]
        if [norm(l) for l in x] == [norm(l) for l in y]:
            continue
        sm = LineMatcher([norm(l) for l in x], [norm(l) for l in y])
        hunks = Hunks()
        hunks.old, hunks.new = x, y
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            hunks.append({"op": {"replace": "changed", "delete": "removed", "insert": "added"}[op],
                          "old": [{"number": i + 1, "text": x[i]} for i in range(i1, i2)],
                          "new": [{"number": j + 1, "text": y[j]} for j in range(j1, j2)],
                          "context_before": [{"number": i + 1, "text": x[i]} for i in range(max(0, i1 - context), i1)]})
        kind, name = k.split(" ", 1)
        out.append({"object": shown.get(k, name), "kind": kind, "hunks": hunks})
    return out


# objects a reader gives no routine, type or task for: one that shows no variable either leaves no other trace
ONLY_DECLARED = ("DB", "CONFIGURATION", "PROPERTY")


def declared_in_one(old_objs, new_objs, old_projects, new_projects):
    """Entries, as diff_declarations gives, for the data blocks, configurations and properties that only one version
    declares and nothing else in the result names: an instance data block with no variables of its own that was
    added, removed or renamed. A side read from a saved parse holds no declarations, so nothing is said about it."""
    if any(pr.get("_saved") for pr in list(old_projects) + list(new_projects)):
        return []
    sides, blocks = [], []
    for objs, projects in ((old_objs, old_projects), (new_objs, new_projects)):
        named = set((t.get("scope") or "").split(":", 1)[-1].strip('"').upper() for pr in projects for t in pr.get("tags") or [])
        ids = [(r.get("id") or rid(r) or "").replace("/", ".").upper() for pr in projects for r in pr.get("routines") or []]
        named |= set(x.rsplit(".", 1)[0] for x in ids)   # a property by its Get or Set routine (POU.Property.Get)
        blocks.append(set(ids))
        sides.append((decl_index([o for o in objs or [] if o["kind"] in ONLY_DECLARED]), named))
    out = []
    for (mine, named), (other, _), op, side in ((sides[0], sides[1], "removed", "old"), (sides[1], sides[0], "added", "new")):
        for k in sorted(set(mine) - set(other)):
            kind, name = k.split(" ", 1)
            if name.strip('"').upper() in named or \
                    (kind == "PROPERTY" and not all(name.rsplit(".", 1)[0].upper() in b for b in blocks)):
                continue   # shown by its variables or routines, or with the block it belongs to
            hunk = {"op": op, "old": [], "new": [], "context_before": []}
            hunk[side] = [{"number": i + 1, "text": x} for i, x in enumerate(mine[k])]
            out.append({"object": name, "kind": kind, "hunks": [hunk]})
    return out


OUTPUT_ADDR_RE = re.compile(r"^%Q|^O:|:O[.:]|^Q\d|^A\d|^%A", re.I)


# a Siemens absolute output address as the STL and SimaticML readers write it: %Q4.0, %QW256, %PQW256 (%A, %PA German)
SIEMENS_OUT_ABS_RE = re.compile(r"%p?[qa][xbwd]?\d+(?:\.\d+)?", re.I)


def classify_outputs(written, projects, res):
    """Which written tags are physical outputs (output address or an output I/O link) or FB outputs."""
    phys, fb_out = set(), set()
    for pr in projects:
        for t in pr.get("tags", []):
            if OUTPUT_ADDR_RE.search(t.get("address") or "") and t.get("name"):
                scope = (t.get("scope") or "").split(":", 1)[-1]
                phys.update({t["name"].lower(), ("%s.%s" % (scope, t["name"])).lower()})
        for l in pr.get("io_links", []):
            if l.get("direction") == "output" and l.get("plc"):
                phys.add(l["plc"].lower())
                phys.add(l["plc"].split(".")[-1].lower())
        for r in pr.get("routines", []):
            for sec in r.get("interface") or []:
                for m in sec.get("members") or []:
                    if not m.get("name"):
                        continue
                    if OUTPUT_ADDR_RE.search(m.get("address") or ""):
                        phys.add(m["name"].lower())
                    elif sec.get("section") in ("VAR_OUTPUT", "outputVars", "Output"):
                        fb_out.add(m["name"].lower())
    out = []
    for t in written:
        k = t.lower().lstrip("#")
        # a bare name that is also an FB's own VAR_OUTPUT is read as that output (the FB writes its own outputs)
        if k in fb_out:
            out.append({"tag": t, "kind": "function block output"})
        elif k in phys or k.split("[")[0] in phys or SIEMENS_OUT_ABS_RE.fullmatch(k):
            out.append({"tag": t, "kind": "physical output"})
    return out


def listing_index(projects):
    """TwinCAT .plcproj facts: {"files": {path: status}, "libraries": {name: entry}, "not_listed": set}."""
    out = {"files": {}, "libraries": {}, "not_listed": set(), "defines": set(), "settings": {}}
    for pr in projects:
        pl = pr.get("project_listing")
        if not pl:
            continue
        out["defines"].update(pl.get("compiler_defines") or [])
        name = pl.get("name") or os.path.basename(pr.get("file") or "")
        for k, v in (pl.get("settings") or {}).items():
            out["settings"]["%s: %s" % (name, k)] = v
        for f in pl.get("files") or []:
            out["files"][f["path"].lower()] = (f["path"], f.get("status"))
        for lib in pl.get("libraries") or []:
            out["libraries"][lib["name"].lower()] = lib
        out["not_listed"].update(pl.get("not_listed") or [])
    return out


def library_changes(changes):
    """One line for a library's changes: version fields, then each parameter."""
    parts = ["%s %s -> %s" % (f.replace("_", " "), v["old"], v["new"]) for f, v in sorted(changes.items())
             if f != "parameters"]
    for key, v in sorted((changes.get("parameters") or {}).items()):
        parts.append("parameter %s %s -> %s" % (key, "(not set)" if v["old"] is None else v["old"],
                                                "(removed)" if v["new"] is None else v["new"]))
    return "; ".join(parts)


def diff_listing(old_projects, new_projects):
    """What changed in the TwinCAT project file: files added to or dropped from the project, libraries added,
    removed, resolved to another version or given other parameters, compiler defines, files in the folder the
    project does not list, and the names of any other project settings that changed (values not shown)."""
    a, b = listing_index(old_projects), listing_index(new_projects)
    out = {"files_added": [], "files_removed": [], "libraries_added": [], "libraries_removed": [],
           "libraries_changed": [], "not_listed_added": [], "not_listed_removed": []}
    for k in sorted(set(b["files"]) - set(a["files"])):
        out["files_added"].append({"path": b["files"][k][0], "status": b["files"][k][1]})
    for k in sorted(set(a["files"]) - set(b["files"])):
        out["files_removed"].append({"path": a["files"][k][0], "status": a["files"][k][1]})
    for k in sorted(set(b["libraries"]) - set(a["libraries"])):
        out["libraries_added"].append(b["libraries"][k])
    for k in sorted(set(a["libraries"]) - set(b["libraries"])):
        out["libraries_removed"].append(a["libraries"][k])
    for k in sorted(set(a["libraries"]) & set(b["libraries"])):
        la, lb = a["libraries"][k], b["libraries"][k]
        ch = {f: {"old": la.get(f), "new": lb.get(f)} for f in ("kind", "resolution", "resolution_set", "namespace")
              if la.get(f) != lb.get(f)}
        pa, pb = la.get("parameters") or {}, lb.get("parameters") or {}
        prm = {key: {"old": pa.get(key), "new": pb.get(key)} for key in sorted(set(pa) | set(pb))
               if pa.get(key) != pb.get(key)}
        if prm:
            ch["parameters"] = prm
        if ch:
            out["libraries_changed"].append({"name": lb["name"], "changes": ch})
    if a["defines"] != b["defines"]:
        out["compiler_defines"] = {"added": sorted(b["defines"] - a["defines"]),
                                   "removed": sorted(a["defines"] - b["defines"])}
    out["project_settings_changed"] = sorted(k for k in set(a["settings"]) | set(b["settings"])
                                             if a["settings"].get(k) != b["settings"].get(k))
    out["not_listed_added"] = sorted(b["not_listed"] - a["not_listed"])
    out["not_listed_removed"] = sorted(a["not_listed"] - b["not_listed"])
    return {k: v for k, v in out.items() if v}


def compare(old_projects, new_projects, context=1, old_objs=None, new_objs=None, context_projects=None):
    ro, to, dto, tko, eo, tpo = index(old_projects)
    rn, tn, dtn, tkn, en, tpn = index(new_projects)
    # a data type withheld as safety-related (parse_project.withhold_safety_types) is compared under safety, by its
    # fingerprints only: its name in a version where it is not withheld still marks it, so no member of it is listed
    withheld = set(k for d in (dto, dtn) for k, v in d.items() if v.get("safety"))
    in_old, in_new = set(dto), set(dtn)   # a type withheld in one version only is still a type of both
    dto, dtn = [dict((k, v) for k, v in d.items() if k not in withheld) for d in (dto, dtn)]
    known_types = {n.upper() for n in list(dto) + list(dtn) + list(withheld) if n}
    res = {"tool": "rungstone/diff", "routines": {"added": [], "removed": [], "changed": []},
           "tags": {"added": [], "removed": [], "changed": []}, "data_types": {"added": [], "removed": [], "changed": []},
           "tasks": [], "io_links": {"added": [], "removed": [], "changed": []}, "declarations": [],
           "safety": [], "third_party": [], "affects": []}
    for k in sorted(set(rn) - set(ro), key=str):
        r = rn[k]
        kind, items = items_of(r)
        rd, wr = item_refs(items, kind, r.get("language"), known_types)
        res["routines"]["added"].append({"routine": k, "kind": r.get("kind"), "items": len(items), "writes": sorted(wr)})
    for k in sorted(set(ro) - set(rn), key=str):
        r = ro[k]
        kind, items = items_of(r)
        rd, wr = item_refs(items, kind, r.get("language"), known_types)
        res["routines"]["removed"].append({"routine": k, "kind": r.get("kind"), "items": len(items), "writes": sorted(wr)})
    drawings, renumbered = [], []
    # alias tags of either version, by base name: an alias and its base are one tag where order matters
    aliases = dict((name.split("::", 1)[-1].upper(), gd.gm.tag_base(t["alias_for"]))
                   for tags in (to, tn) for name, t in tags.items() if t.get("alias_for"))
    for k in sorted(set(ro) & set(rn), key=str):
        hunks, ifc, meta = diff_routine(ro[k], rn[k], context, known_types)
        if ro[k].get("_facts") and rn[k].get("_facts"):
            meta.update(export_facts.changed_values(ro[k]["_facts"], rn[k]["_facts"]))
        graph = gd.diff_routine(ro[k], rn[k], aliases) if (gd.has_graph(ro[k]) or gd.has_graph(rn[k])) else []
        if graph and "content_digest" in meta and not any(d.get("gaps") for d in graph) \
                and gd.has_graph(ro[k]) and gd.has_graph(rn[k]):
            del meta["content_digest"]   # the graph diff shows what changed; the digest is no longer needed
        if gd.has_graph(ro[k]) and gd.has_graph(rn[k]) and "content_digest" in meta and not graph:
            del meta["content_digest"]   # only ids, comments or formatting changed: nothing the graph holds
        if hunks or ifc or meta or graph:
            entry = {"routine": k, "hunks": hunks, "interface": ifc, "meta": meta,
                     "language": rn[k].get("language") or ro[k].get("language")}
            if any(h["kind"] == "line" and h["op"] != "comment" for h in hunks) and entry["language"] not in ("STL", "IL"):
                entry.update(st_guards.compare(
                    items_of(ro[k])[1], items_of(rn[k])[1], (entry["language"] or "").upper() == "SCL",
                    [set(x["number"] for h in hunks if h["op"] != "comment" for x in h[side]) for side in ("old", "new")]))
            if graph:
                entry["graph"] = gd.public(graph)
                drawings.append((k, graph))
            if rn[k].get("graph_gaps") or ro[k].get("graph_gaps"):
                entry["graph_gaps"] = sorted(set((rn[k].get("graph_gaps") or []) + (ro[k].get("graph_gaps") or [])))
            res["routines"]["changed"].append(entry)
        elif order_numbers(ro[k]) != order_numbers(rn[k]):
            renumbered.append(k)
    res["_drawings"] = drawings
    # for the visual page (rung_page.py): each side's routines with the format of the file that holds them
    fmt = dict((id(r), pr.get("format")) for pr in list(old_projects) + list(new_projects) for r in pr.get("routines", []))
    res["_routines"] = {"old": dict((k, (r, fmt.get(id(r)))) for k, r in ro.items()),
                        "new": dict((k, (r, fmt.get(id(r)))) for k, r in rn.items())}

    tag_fields = ("data_type", "alias_for", "address", "description", "retain", "persistent", "constant",
                  "dimensions", "usage", "external_access", "value")

    def tag_view(t):
        # dimensions (array size), usage (Input/Output/InOut of a program tag) and external access (what an HMI or
        # another controller may read or write) are part of a tag's declaration
        v = {k: t.get(k) for k in tag_fields if t.get(k) is not None}
        # an I/O list's columns beside the name, address and description: compared as written
        v.update(("column %s" % c, x) for c, x in (t.get("_columns") or {}).items() if x is not None)
        if v.get("data_type"):
            v["data_type"] = type_text(v["data_type"])
        return v
    for k in sorted(set(tn) - set(to)):
        res["tags"]["added"].append(dict(name=k.split("::", 1)[1], scope=tn[k].get("scope") or "", **tag_view(tn[k])))
    for k in sorted(set(to) - set(tn)):
        res["tags"]["removed"].append(dict(name=k.split("::", 1)[1], scope=to[k].get("scope") or "", **tag_view(to[k])))
    for k in sorted(set(to) & set(tn)):
        a, b = tag_view(to[k]), tag_view(tn[k])
        if a != b:
            res["tags"]["changed"].append({"name": k.split("::", 1)[1], "scope": tn[k].get("scope") or "",
                                           "changes": {f: {"old": a.get(f), "new": b.get(f)}
                                                       for f in tag_fields + tuple(x for x in list(a) + list(b) if x not in tag_fields)
                                                       if a.get(f) != b.get(f)}})
    for k in sorted(set(dtn) - set(dto), key=str):
        res["data_types"]["added"].append(k)
    for k in sorted(set(dto) - set(dtn), key=str):
        res["data_types"]["removed"].append(k)
    for k in sorted(set(dto) & set(dtn), key=str):
        ma = {m.get("name"): type_text(m.get("data_type")) for m in dto[k].get("members") or []}
        mb = {m.get("name"): type_text(m.get("data_type")) for m in dtn[k].get("members") or []}
        va, vb = enum_map(dto[k]), enum_map(dtn[k])
        pa, pb = dto[k].get("pragmas") or [], dtn[k].get("pragmas") or []
        # member order sets the memory layout (and the order of an L5X UDT or SimaticML UDT on the wire)
        oa, ob = [n for n in ma if n in mb], [n for n in mb if n in ma]
        if ma != mb or va != vb or pa != pb or oa != ob or dto[k].get("kind") != dtn[k].get("kind"):
            entry = {"name": k, "members": [
                {"name": n, "old": ma.get(n), "new": mb.get(n)} for n in sorted(set(ma).union(mb), key=str) if ma.get(n) != mb.get(n)]}
            if oa != ob:
                entry["member_order"] = {"old": oa, "new": ob}
            if va != vb:
                entry["values"] = [{"name": n, "old": va.get(n), "new": vb.get(n)}
                                   for n in list(va) + [n for n in vb if n not in va] if va.get(n) != vb.get(n)]
            if dto[k].get("kind") != dtn[k].get("kind"):
                entry["kind"] = {"old": dto[k].get("kind"), "new": dtn[k].get("kind")}
            if pa != pb:
                entry["pragmas"] = {"old": pa, "new": pb}
            res["data_types"]["changed"].append(entry)
    res["aois"] = diff_aois(old_projects, new_projects)
    for k in sorted(set(tko).union(tkn), key=str):
        a, b = tko.get(k), tkn.get(k)
        if a != b:
            res["tasks"].append({"name": k, "old": a, "new": b})
    io_a, io_b = io_index(old_projects), io_index(new_projects)
    for k in sorted(set(io_a).union(io_b), key=str):
        a, b = sorted(io_a.get(k, ())), sorted(io_b.get(k, ()))
        if a == b:
            continue
        if not a:
            res["io_links"]["added"].append({"plc": k, "device": b})
        elif not b:
            res["io_links"]["removed"].append({"plc": k, "device": a})
        else:
            res["io_links"]["changed"].append({"plc": k, "old": a, "new": b})
    res["declarations"] = diff_declarations(old_objs, new_objs, context) + declared_in_one(
        old_objs, new_objs, old_projects, new_projects)
    res["project_listing"] = diff_listing(old_projects, new_projects)
    for k in sorted(set(eo).union(en), key=str):
        if (k not in eo or k not in en) and k in in_old and k in in_new:
            # a data type in both versions, withheld in one only: its definition is not compared (that would show
            # it), and it is a change
            side = "after" if k in en else "before"
            res["safety"].append({"name": k, "reason": (en.get(k) or eo.get(k)).get("reason"), "change": (
                "changed (content not compared): the data type is in both versions and excluded as safety-related "
                "in the %s version only, so its definition is withheld from both" % side)})
        elif k not in eo:
            res["safety"].append({"name": k, "change": "added", "reason": en[k].get("reason")})
        elif k not in en:
            res["safety"].append({"name": k, "change": "removed", "reason": eo[k].get("reason")})
        else:
            entry = {"name": k, "change": "present in both (not compared)", "reason": en[k].get("reason")}
            fa, fb = eo[k].get("fingerprint"), en[k].get("fingerprint")
            if eo[k].get("files") is not None and en[k].get("files") is not None:
                # byte fingerprints per file (a TwinSAFE folder): which files changed, never what
                entry["files"] = safety_file_changes(eo[k], en[k])
                entry["change"] = "changed (content not compared)" if any(
                    f["change"] != "same bytes" for f in entry["files"]) else "unchanged (content not compared)"
            elif fa and fb and eo[k].get("run") != en[k].get("run"):
                # a withheld data type's fingerprints are keyed per run (parse_project.keyed): two saved results of
                # different runs cannot be compared, so this is said as a change, never as no change
                entry["change"] = ("changed or not, not known (content not compared): the two versions were read in "
                                   "different runs, and a withheld data type is fingerprinted per run; give both "
                                   "exports to one run to compare it")
            elif fa and fb:
                # the parser keeps a fingerprint of excluded content (never the content): it says whether it changed
                entry["change"] = "changed (content not compared)" if fa != fb else "unchanged (content not compared)"
                if fa != fb and eo[k].get("places") is not None and en[k].get("places") is not None:
                    entry["detail"] = withheld_places(eo[k]["places"], en[k]["places"])
                    entry["change"] += ": " + entry["detail"]
            res["safety"].append(entry)
    for k in sorted(set(tpo).union(tpn), key=str):
        if (k in tpo) != (k in tpn):
            res["third_party"].append({"name": k, "change": "added" if k in tpn else "removed"})
    # values held in Rockwell tag data (tag_data.py): compared by fingerprint, and value by value where they are read
    res["tag_data"], data_safety = td.compare(old_projects, new_projects, dm, gm)
    res["safety"] += data_safety
    # every other part of a Rockwell export (l5x_parts.py): a part no reader compares, changed, is listed
    read_owners = set(l5x_parts.owner_key("tag", t.get("scope"), t.get("name")) for k in ("added", "removed", "changed")
                 for t in res["tags"][k])
    read_owners |= set(l5x_parts.owner_key("aoi", n) for k in ("added", "removed") for n in res["aois"][k])
    read_owners |= set(l5x_parts.owner_key("aoi", a["name"]) for a in res["aois"]["changed"])
    read_owners |= set(l5x_parts.owner_key("type", n if isinstance(n, str) else n.get("name"))
                  for k in ("added", "removed", "changed") for n in res["data_types"][k])
    read_owners |= set(l5x_parts.owner_key("task", t.get("name")) for t in res["tasks"])
    # tag data reports a change in a tag's data only: its Data forms, not its other parts
    read_owners |= set(l5x_parts.owner_key("data", e.get("scope"), e.get("name")) for k in ("changed", "not_detailed",
                       "running_only", "only_in_one") for e in res["tag_data"].get(k) or [])
    res["parts"] = l5x_parts.compare(old_projects, new_projects, [c["routine"] for k in ("changed", "added", "removed")
                                                                  for c in res["routines"][k]], read_owners)
    res["safety"] += l5x_parts.safety_items(res["parts"])

    res["_not_shown"] = export_facts.not_shown(res, old_projects, new_projects, ro, rn)

    # what the changed writes reach: every other reader of those tags in the new version
    written, shown, uses, places = {}, {}, {}, set()
    formats = dict((id(r), pr["format"]) for pr in old_projects + new_projects for r in pr.get("routines", []))

    def wrote(tag, routine, place, tokens=None):
        key = tag.lower()
        shown.setdefault(key, tag)
        written.setdefault(key, set()).add(place)
        r = rn.get(routine) or ro[routine]
        siemens = formats[id(r)].startswith("siemens") or r.get("language") == "SCL"
        for old in [side is ro for side in (ro, rn) if routine in side]:
            # a name means what the scope of the routine that writes it makes it mean, in the version it is written in
            for token in (tokens or {}).get(tag) or [tag]:
                use = (token, siemens, dm.scope_prefixes(formats[id(r)], r), old, tag in (tokens or {}))
                if use not in uses.setdefault(key, []):
                    uses[key].append(use)

    for c in res["routines"]["changed"]:
        for h in c["hunks"]:
            nums = [x["number"] for x in (h["new"] or h["old"])]
            # the readers name a routine by its program too (Main/Main), where the diff has one name for both
            places.update("%s %s %s" % (name, h["kind"], n) for n in nums
                          for name in set([c["routine"], (rn.get(c["routine"]) or ro[c["routine"]])["id"]]))
            tokens = written_tokens([(x["number"], x.get("text")) for x in h["old"] + h["new"]], h["kind"],
                                    c["language"], known_types) if h.get("writes") else {}
            for t in h.get("writes", []):
                wrote(t, c["routine"], "%s %s %s" % (c["routine"], h["kind"], ",".join(str(n) for n in nums)), tokens)
    # an element of a graphical network that writes a variable and was added, removed or changed (an execution
    # order change has no text change of its own): its readers are looked up too
    for c in res["routines"]["changed"]:
        for d in c.get("graph") or []:
            for grp in ("added", "removed", "changed"):
                for e in d["elements"][grp]:
                    t = e.get("writes")
                    if not t or not re.match(r"^[A-Za-z_][\w.\[\]]*$", t):
                        continue
                    num = d["new"] if d.get("new") is not None else d.get("old")
                    # the same place the text items name (diff_routine numbers a ladder body's statements by
                    # network: body.network)
                    wrote(t, c["routine"], "%s network %s.%s" % (c["routine"], num, e["network"])
                          if e.get("network") is not None else "%s %s %s" % (c["routine"], d.get("kind") or "network", num))
    for c in res["routines"]["added"] + res["routines"]["removed"]:
        r = rn.get(c["routine"]) or ro[c["routine"]]
        kind, items = items_of(r)
        tokens = written_tokens(items, kind, r.get("language"), known_types)
        for t in c["writes"]:
            wrote(t, c["routine"], c["routine"], tokens)
    if written:
        readers = dm.Readers(context_projects or new_projects, old_projects)
        for tag, srcs in sorted(written.items()):
            rd = readers.of(uses[tag], places)
            row = {"tag": shown[tag], "changed_in": sorted(srcs), "read_by": rd[:READ_BY_CAP]}
            if len(rd) > READ_BY_CAP:
                row["read_by_more"] = len(rd) - READ_BY_CAP
            res["affects"].append(row)
    # unchanged files (an unchanged GVL with AT %Q, an unchanged .tsproj) say what is an output: in git mode
    # they come in as context_projects
    res["outputs_written"] = classify_outputs(sorted(shown[t] for t in written),
                                              old_projects + new_projects + list(context_projects or []), res)
    n = res["routines"]
    gsum = {}
    for c in n["changed"]:
        for d in c.get("graph") or []:
            for key, v in (d.get("counts") or {}).items():
                gsum[key] = gsum.get(key, 0) + v
    res["summary"] = {"routines_added": len(n["added"]), "routines_removed": len(n["removed"]),
                      "routines_changed": len(n["changed"]),
                      "graph_changes": gsum,
                      "items_changed": sum(len(c["hunks"]) for c in n["changed"]),
                      "tags_added": len(res["tags"]["added"]), "tags_removed": len(res["tags"]["removed"]),
                      "tags_changed": len(res["tags"]["changed"]), "tasks_changed": len(res["tasks"]),
                      "data_types_changed": sum(len(v) for v in res["data_types"].values()),
                      "declarations_changed": len(res["declarations"]),
                      "io_links_changed": sum(len(v) for v in res["io_links"].values()),
                      "aoi_changes": sum(len(v) for v in res["aois"].values()),
                      "project_listing_changed": sum(
                          len(v.get("added", []) + v.get("removed", [])) if isinstance(v, dict) else len(v)
                          for v in res["project_listing"].values()),
                      "safety_items": len(res["safety"])}
    res["summary"].update(td.counts(res["tag_data"]))
    res["summary"]["parts_not_read_changed"] = len(res["parts"]["changed"])
    # Rungstone's own sentences (mt.Own): a Markdown report shows them as text, everything else as code
    res["not_compared"] = [mt.Own(x) for x in [
                           "Safety logic (excluded from both versions).",
                           "Graphical content an export holds in a form Rungstone does not read: TwinCAT's native "
                           "LD/FBD/IL, CFC, UML and SFC chart implementations (only a content fingerprint is compared; "
                           "export the POUs as PLCopen XML for a graph diff) and anything listed under a network's gaps.",
                           "TwinCAT objects other than POUs, GVLs, DUTs, interfaces and tasks (visualizations, text "
                           "lists and the like), and object files a .plcproj does not list (folder and git mode read "
                           "only the listed ones; skipped files are named in the file list).",
                           "Tag values held outside declarations other than Rockwell tag data and TIA SimaticML start "
                           "values. Initial values written in declarations (TwinCAT, PLCopen, ST and SCL source, "
                           "including SCL DB start values) are compared under Declarations. Rockwell tag data (.L5X and "
                           ".L5K tags, AOI defaults, module tags) is compared under Tag data: value by value where it is "
                           "held in Decorated or String form and every part of it is read, otherwise by a fingerprint "
                           "of the data as written (data changed, values not compared in detail). The start values a "
                           "SimaticML export writes for a data block, a block's interface or a PLC data type are "
                           "compared under Tag data value by value; what logic reads them is not traced. All of these "
                           "are compared only where the export itself is given: a saved parse (parse --json) holds no "
                           "declaration text and no tag data, and each side read from one is listed under Not read.",
                           "Interfaces in a CODESYS PLCopen XML export (held in vendor data Rungstone does not read; "
                           "TwinCAT .TcIO interfaces are compared).",
                           "TwinCAT project options and other .plcproj settings (ProjectExtensions, PropertyGroup "
                           "values other than compiler defines): a change is named under TwinCAT project file, its "
                           "content is not compared. Library parameters and compiler defines are compared.",
                           "Whitespace inside a line: lines are compared with runs of spaces and tabs folded to one, "
                           "including inside string literals ('A  B' and 'A B' compare equal). In a Rockwell export, "
                           "a rung or line that differs only so is listed under Changed, not read by Rungstone.",
                           "HMI/SCADA files; device and network configuration other than TwinCAT I/O mapping links "
                           "(compared only when the .tsproj or .xti is part of the input); CODESYS I/O mapping other "
                           "than AT addresses (the device tree is not in a PLCopen export)."]]
    if renumbered:
        res["not_compared"].append(mt.Said(
            "Execution order numbers (executionOrderId) that differ while the elements run in the same order, in %s: a "
            "tool renumbers them when it saves, so only the order they give is compared.", renumbered))
    res["not_compared"] += res["tag_data"].pop("not_compared", [])
    res["not_compared"] += res["parts"].pop("not_compared", [])
    # a declaration read only in part (name and type, no initial value) is compared only as far as it was read
    for side, projects in (("old", old_projects), ("new", new_projects)):
        for pr in projects:
            for g in dm.pp.decl_gaps(pr):
                res["not_compared"].append("In the %s version, %s, %s." % (
                    side, os.path.basename(str(pr.get("file") or "?")), g))
    return res


# TwinCAT's element names for graphical implementations, as engineers know them
GRAPHICAL_LABELS = {"NWL": "LD/FBD/IL", "LD": "LD", "FBD": "FBD", "SFC": "SFC", "CFC": "CFC", "UML": "UML"}


def graphical_label(lang):
    return GRAPHICAL_LABELS.get((lang or "").upper(), lang or "LD/FBD/SFC")


def tag_detail(x):
    return " ".join(str(v) for v in (x.get("data_type") or x.get("alias_for"), x.get("address") and "AT " + x["address"]) if v)


def tag_detail_md(x):
    """tag_detail for a Markdown table cell: the data type and the address as code."""
    t, a = x.get("data_type") or x.get("alias_for"), x.get("address")
    return " ".join(p for p in (mt.cell(t) if t else "", "AT %s" % mt.cell(a) if a else "") if p)


def fmt_value(v):
    return "(none)" if v is None else str(v).lower() if isinstance(v, bool) else str(v)


def fmt_value_md(v):
    return "(none)" if v is None else mt.code(str(v).lower() if isinstance(v, bool) else v)


def code(lines, sign):
    """Rows of a fenced diff block (give them all to mt.block): the sign and a line number are Rungstone's own prefix,
    the line's text is from the export."""
    out = []
    for x in lines:
        n, t = x.get("number"), x["text"] or ""
        if isinstance(n, int) and not isinstance(n, bool):
            out.append(("%s %d: " % (sign, n), t))
        else:
            out.append(("%s " % sign, t if n is None else "%s: %s" % (n, t)))
    return out


HUNK_KINDS = ("line", "rung", "network", "part")
HUNK_OPS = ("changed", "added", "removed", "comment")
FILE_STATUS = ("added", "removed", "changed", "renamed")
SAFETY_CHANGES = ("added", "removed", "present in both (not compared)", "changed (content not compared)",
                  "unchanged (content not compared)", "same bytes", "changed", "bytes differ")


def or_word(v, word):
    return mt.code(v) if v else word


def library_changes_md(changes):
    """library_changes for Markdown: every version and parameter value, and every parameter name, as code."""
    C = mt.code
    parts = ["%s %s -> %s" % (f.replace("_", " "), C(v["old"]), C(v["new"])) for f, v in sorted(changes.items())
             if f != "parameters"]
    for key, v in sorted((changes.get("parameters") or {}).items()):
        parts.append("parameter %s %s -> %s" % (C(key), "(not set)" if v["old"] is None else C(v["old"]),
                                                "(removed)" if v["new"] is None else C(v["new"])))
    return "; ".join(parts)


def to_markdown(res, old_name, new_name):
    """The diff as Markdown. Every name, value, path and line from the exports is inserted through
    _shared/mdtext.py (a sized code span, a table cell or a fenced line); the rest is Rungstone's own words."""
    C, T, Cs, Ts, N = mt.code, mt.cell, mt.codes, mt.cells, mt.num
    s = res["summary"]
    out = ["# Changes: %s -> %s" % (C(old_name), C(new_name)), ""] + dm.pp.coverage_md(res.get("coverage")) + (
        acd_source.banner(res, C)) + [
           "%d routine(s) changed (%d rung/line changes), %d added, %d removed; %d tag(s) added, %d removed, %d changed; "
           "%d data type change(s); %d declaration(s) changed; %d task change(s); %d I/O mapping change(s); "
           "%d AOI definition change(s)."
           % (s["routines_changed"], s["items_changed"], s["routines_added"], s["routines_removed"],
              s["tags_added"], s["tags_removed"], s["tags_changed"], s.get("data_types_changed", 0),
              s.get("declarations_changed", 0), s["tasks_changed"], s.get("io_links_changed", 0),
              s.get("aoi_changes", 0)), ""]
    if s.get("tag_data_changed") or s.get("tag_data_running_only"):
        out += ["Tag data: %d tag(s) with changed data, %d with only values that also change while the controller "
                "runs." % (s.get("tag_data_changed", 0), s.get("tag_data_running_only", 0)), ""]
    if s.get("parts_not_read_changed"):
        out += ["Parts of the export Rungstone does not read: %d changed, listed under Changed, not read by "
                "Rungstone." % s["parts_not_read_changed"], ""]
    if res.get("files"):
        out += ["Files compared: " + "; ".join("%s %s" % (mt.word(f["status"], FILE_STATUS), C(f["path"])) for f in res["files"]), ""]
    changed_safety = [x for x in res["safety"] if x["change"] in ("added", "removed") or x["change"].startswith("changed")]
    if changed_safety:
        out += ["## Safety-related content changed (excluded: not read, not compared)", "",
                "Rungstone does not read safety logic; it compares the files' bytes only, to say that they changed. "
                "The safety team reviews these changes in the vendor's safety tools.", ""]
        for x in changed_safety:
            out.append("- %s: %s" % (C(x["name"]), mt.word(x["change"], SAFETY_CHANGES)))
            for f in x.get("files") or []:
                if f["change"] != "same bytes":
                    out.append("  - %s: %s" % (C(f["path"]), mt.word(f["change"], SAFETY_CHANGES)))
        out.append("")
    if res["safety"]:
        out += ["**Safety logic is not compared.** " + "; ".join("%s: %s%s" % (
            C(x["name"]), mt.word(x["change"], SAFETY_CHANGES), " (%d file(s), %s)" % (len(x["files"]), ", ".join(
                mt.word(w, SAFETY_CHANGES) for w in sorted(set(f["change"] for f in x["files"])))) if x.get("files")
            else "") for x in res["safety"]) +
                ". If it may have changed, the safety team reviews it.", ""]
    if res["affects"]:
        out += ["## What the changes reach", "", "| Tag written by changed logic | Changed in | Also read by |", "|---|---|---|"]
        for a in res["affects"]:
            out.append("| %s | %s | %s |" % (T(a["tag"]), Ts(a["changed_in"], "; "), readers_md(a, "nothing else")))
        out.append("")
    changed = res["routines"]["changed"]
    comment_only = [c for c in changed if c["hunks"] and all(h["op"] == "comment" for h in c["hunks"])
                    and not (c.get("graph") or c.get("graph_gaps") or c["meta"] or c["interface"])]
    for heading, group in (("## Logic changes", [c for c in changed if c not in comment_only]),
                           ("## Comment-only changes (no logic changed)", comment_only)):
        if not group:
            continue
        out += [heading, ""]
        for c in group:
            out.append("### %s" % C(c["routine"]))
            if c.get("graph"):
                out.append("Graph changes (element by element, wire by wire):")
                out += gd.markdown_md(c["graph"])
                for d in c["graph"]:
                    if d.get("svg"):
                        out.append("  - side-by-side drawing: %s" % C(d["svg"]))
                out.append("")
            for g in c.get("graph_gaps") or []:
                out.append("- %s" % C(g))
            for k, v in c["meta"].items():
                if k == "content_digest" and (c.get("language") or "").upper() == "IL":
                    out.append("- IL body changed (digest %s -> %s). Rungstone does not read Instruction List, so the "
                               "change is not shown line by line: compare both versions in the vendor tool."
                               % (C(v["old"]), C(v["new"])))
                    continue
                if k == "content_digest":
                    out.append("- Graphical (%s) content changed (digest %s -> %s). It is not shown as text here: open "
                               "both versions in the vendor tool." % (graphical_label_md(c.get("language")),
                                                                      C(v["old"]), C(v["new"])))
                    continue
                out.append("- %s: %s -> %s" % (C(k), C(v["old"]), C(v["new"])))
            for i in c["interface"]:
                out.append("- Declaration %s: %s -> %s" % (C(i["name"]), or_word(i["old"], "(none)"),
                                                           or_word(i["new"], "(removed)")))
            for h in c["hunks"]:
                nums = [x["number"] for x in (h["new"] or h["old"])]
                kind = mt.word(h["kind"], HUNK_KINDS)
                where = "%s %s" % (kind, N(nums[0]) if len(nums) == 1 else "%s-%s" % (N(nums[0]), N(nums[-1]))) \
                    if nums else kind
                if h["op"] == "comment":
                    out.append("- %s comment: %s -> %s" % (where, C(h["old"][0]["comment"] or ""),
                                                           C(h["new"][0]["comment"] or "")))
                    continue
                out.append("")
                out.append("**%s %s**%s" % (mt.word(h["op"].capitalize(), ("Changed", "Added", "Removed", "Comment")), where,
                                           " (writes: %s)" % Cs(h["writes"]) if h["writes"] else ""))
                out += mt.block((code(h["old"], "-") if h["old"] else []) + (code(h["new"], "+") if h["new"] else []),
                                "diff")
                out += detail_md(h)
            out.append("")
    for label, key in (("Added", "added"), ("Removed", "removed")):
        if res["routines"][key]:
            out += ["## %s routines / POUs" % label, ""]
            out += ["- %s (%s, %d items)%s" % (C(r["routine"]), C(r.get("kind") or ""), r["items"],
                                               ": writes " + Cs(r["writes"]) if r["writes"] else "") for r in res["routines"][key]]
            out.append("")
    t = res["tags"]
    if t["added"] or t["removed"] or t["changed"]:
        out += ["## Tags and global variables", "", "| Change | Tag | Scope | Detail |", "|---|---|---|---|"]
        for x in t["added"]:
            out.append("| added | %s | %s | %s |" % (T(x["name"]), T(x.get("scope") or ""), tag_detail_md(x)))
        for x in t["removed"]:
            out.append("| removed | %s | %s | %s |" % (T(x["name"]), T(x.get("scope") or ""), tag_detail_md(x)))
        for x in t["changed"]:
            out.append("| changed | %s | %s | %s |" % (T(x["name"]), T(x.get("scope") or ""),
                                                       "; ".join("%s: %s -> %s" % (T(k), T(v["old"]), T(v["new"]))
                                                                 for k, v in sorted(x["changes"].items()))))
        out.append("")
    out += td.markdown(res.get("tag_data") or {})
    out += l5x_parts.markdown(res.get("parts") or {})
    d = res["data_types"]
    if d["added"] or d["removed"] or d["changed"]:
        out += ["## Data types", ""]
        out += ["- added: %s" % C(x) for x in d["added"]] + ["- removed: %s" % C(x) for x in d["removed"]]
        for x in d["changed"]:
            parts = ["%s %s -> %s" % (C(m["name"]), or_word(m["old"], "(none)"), or_word(m["new"], "(removed)"))
                     for m in x["members"]]
            parts += ["value %s %s -> %s" % (C(v["name"]), or_word(v["old"], "(none)"), or_word(v["new"], "(removed)"))
                      for v in x.get("values") or []]
            if x.get("member_order"):
                parts.append("member order %s -> %s" % (Cs(x["member_order"]["old"]), Cs(x["member_order"]["new"])))
            if x.get("kind"):
                parts.append("kind %s -> %s" % (C(x["kind"]["old"]), C(x["kind"]["new"])))
            if x.get("pragmas"):
                parts.append("pragmas %s -> %s" % (Cs(x["pragmas"]["old"], " ") or "(none)",
                                                   Cs(x["pragmas"]["new"], " ") or "(none)"))
            out.append("- %s: %s" % (C(x["name"]), "; ".join(parts)))
        out.append("")
    ao = res.get("aois") or {}
    if any(ao.values()):
        out += ["## Add-On Instruction definitions", ""]
        out += ["- added: %s" % C(x) for x in ao["added"]] + ["- removed: %s" % C(x) for x in ao["removed"]]
        for x in ao["changed"]:
            out.append("- %s: %s" % (C(x["name"]), "; ".join("%s %s -> %s" % (C(c["item"]), fmt_value_md(c["old"]),
                                                                             fmt_value_md(c["new"]))
                                                            for c in x["changes"])))
        out.append("")
    if res["tasks"]:
        out += ["## Tasks", ""]
        for x in res["tasks"]:
            if not x["old"] or not x["new"]:
                out.append("- %s: %s" % (C(x["name"]), "added" if x["new"] else "removed"))
                continue
            out.append("- %s: %s" % (C(x["name"]), "; ".join("%s %s -> %s" % (C(k), C(x["old"].get(k)), C(x["new"].get(k)))
                                                             for k in sorted(set(x["old"]).union(x["new"]))
                                                             if x["old"].get(k) != x["new"].get(k))))
        out.append("")
    io = res.get("io_links") or {}
    if any(io.values()):
        out += ["## I/O mapping", "", "| Change | PLC variable | Device channel |", "|---|---|---|"]
        for x in io["added"]:
            out.append("| linked | %s | %s |" % (T(x["plc"]), Ts(x["device"], "; ")))
        for x in io["removed"]:
            out.append("| unlinked | %s | %s |" % (T(x["plc"]), Ts(x["device"], "; ")))
        for x in io["changed"]:
            out.append("| moved | %s | %s -> %s |" % (T(x["plc"]), Ts(x["old"], "; "), Ts(x["new"], "; ")))
        out.append("")
    pl = res.get("project_listing") or {}
    if pl:
        out += ["## TwinCAT project file", ""]
        for x in pl.get("files_added", []):
            out.append("- Now part of the project: %s (%s)" % (C(x["path"]), C(x.get("status") or "?")))
        for x in pl.get("files_removed", []):
            out.append("- No longer part of the project: %s" % C(x["path"]))
        for x in pl.get("libraries_added", []):
            out.append("- Library added: %s (%s)" % (C(x["name"]), C(x.get("resolution_set") or x.get("resolution") or "?")))
        for x in pl.get("libraries_removed", []):
            out.append("- Library removed: %s" % C(x["name"]))
        for x in pl.get("libraries_changed", []):
            out.append("- Library %s: %s" % (C(x["name"]), library_changes_md(x["changes"])))
        cd = pl.get("compiler_defines") or {}
        if cd.get("added"):
            out.append("- Compiler defines added: %s" % Cs(cd["added"]))
        if cd.get("removed"):
            out.append("- Compiler defines removed: %s" % Cs(cd["removed"]))
        if pl.get("project_settings_changed"):
            out.append("- Other project settings changed (named here, values not compared): %s"
                       % Cs(pl["project_settings_changed"]))
        for x in pl.get("not_listed_added", []):
            out.append("- In the folder but not listed in the project (not compiled, not read): %s" % C(x))
        for x in pl.get("not_listed_removed", []):
            out.append("- No longer an unlisted file: %s" % C(x))
        out.append("")
    if res.get("declarations"):
        out += ["## Declarations", "", "Line-level changes in POU, GVL, DUT and TYPE declarations, initial values, member order and comments included.", ""]
        for d in res["declarations"]:
            out.append("### %s %s" % (C(d["kind"]), C(d["object"])))
            lines = []
            for h in d["hunks"]:
                if h["old"]:
                    lines += code(h["old"], "-")
                if h["new"]:
                    lines += code(h["new"], "+")
            out += mt.block(lines, "diff") + [""]
    if res["third_party"]:
        out += ["## Library / OEM code", ""] + ["- %s %s" % (C(x["name"]), mt.word(x["change"], FILE_STATUS)) for x in res["third_party"]] + [""]
    out += ["## Not compared", ""] + ["- " + mt.text(x) for x in res["not_compared"]]
    return "\n".join(out) + "\n"


def graphical_label_md(lang):
    """graphical_label for Markdown: Rungstone's own label, or the export's language name as code."""
    return GRAPHICAL_LABELS.get((lang or "").upper()) or ("LD/FBD/SFC" if not lang else mt.code(lang))


def expand(paths):
    """Files to read for one side: files as given, folders searched for PLC project files (below a TwinCAT
    .plcproj, only the files it lists; see parse_project.expand_inputs)."""
    return dm.pp.expand_inputs(paths)


def folder_rest(root, taken, exclude=()):
    """({path in the folder: file}, [folders not searched], [links to folders], [paths left out by exclude]) of a
    folder given as input: every file in it that is not in taken. The files of a TwinSAFE folder are left out: its
    .splcproj stands for them and compares their fingerprints. Of a folder that is not searched (SKIP_DIRS) only PLC
    source is in the first part, and nothing of a git directory."""
    taken = set(taken)
    rest, closed, links, left, found = {}, [], [], [], []
    for dp, dns, fns in os.walk(root):
        here = os.path.relpath(dp, root).replace("\\", "/")
        inner = here == "." or not any(x in SKIP_DIRS for x in here.split("/"))
        for d in sorted(dns):
            rel = d if here == "." else here + "/" + d
            if input_files.excluded(rel, exclude):
                continue
            if inner and d in SKIP_DIRS:
                closed.append(rel)
            elif os.path.islink(os.path.join(dp, d)):
                links.append(rel)
        dns[:] = sorted(d for d in dns if not input_files.is_git_dir(os.path.join(dp, d)))
        found += [os.path.join(dp, f) for f in sorted(fns)]
    safety = dm.pp.twinsafe_folders(found)
    for f in found:
        rel = os.path.relpath(f, root).replace("\\", "/")
        if input_files.excluded(rel, exclude):
            left.append(rel)
            continue
        if f in taken or any(x in SKIP_DIRS for x in rel.split("/")[:-1]) and not f.lower().endswith(PLC_EXT):
            continue
        real = os.path.realpath(os.path.dirname(os.path.abspath(f))).lower() + os.sep
        if not any(real.startswith(d + os.sep) for d in safety):
            rest[rel] = f
    return rest, closed, links, left


def same_file_bytes(a, b):
    try:
        return os.path.getsize(a) == os.path.getsize(b) and dm.pp.file_fingerprint(a) == dm.pp.file_fingerprint(b)
    except OSError:
        return False


def classed(name, a, b, change=None, kind=None):
    """What account() needs about a file no comparison takes: a and b are its two versions (a path, or None when a
    side has none), change says how it changed when the caller knows (git mode), kind what it was taken as."""
    change = change or ("the same bytes in both versions" if a and b and same_file_bytes(a, b) else
                        "its bytes differ between the versions" if a and b else
                        "only in the %s version" % ("old" if a else "new"))
    ignored, taken_as = False, kind
    if not kind:
        got = [input_files.file_class(name, x) for x in (b, a) if x]
        ignored = all(i for i, _ in got)
        taken_as = next((t for i, t in got if i == ignored), "")
    return {"file": name, "ignored": ignored, "taken_as": taken_as, "change": change,
            "sides": [s_ for s_, x in (("old", a), ("new", b)) if x]}


def folder_files(rest):
    """classed() for each file of two folder_rest() results."""
    return [classed(n, rest[0].get(n), rest[1].get(n)) for n in sorted(set(rest[0]).union(rest[1]))]


SAME_BYTES = "the same bytes in both versions"
NAMED_CAP = 12   # files named in a sentence; the JSON has them all


def not_taken_reason(x):
    ext = os.path.splitext(x["file"])[1].lower()
    if x["taken_as"].startswith("PLC source"):
        why = "in a folder that is not searched" if "folder" in x["taken_as"] else \
            "not compiled, because no .plcproj of the folder lists it"
    elif x["taken_as"] in input_files.NO_READER:
        why = "taken as %s, which Rungstone does not read; compare it in another tool" % x["taken_as"]
    elif ext in input_files.SNIFFED_EXT:
        why = "taken as %s, which is not taken from a folder or a repository; give the file itself on both sides to " \
              "have it compared" % x["taken_as"]
    else:
        why = "%s, not a type Rungstone takes from a folder or a repository" % x["taken_as"]
    return "%s (%s)." % (why, x["change"])


def some(names):
    names = list(names)
    more = len(names) - NAMED_CAP
    return mt.Said("%s and " + "%d more" % more, names[:NAMED_CAP]) if more > 0 else names


def account(res, rest, nothing=False):
    """Account in a comparison for the files it did not take (classed()), by the three classes of input_files.py:
    ignored files are named in one sentence and change nothing else; any other file is named when it is the same in
    both versions, and listed under Not read, with partial coverage, when it is not. nothing: neither side holds a file to
    read, so the coverage is "none", never "complete"."""
    ignored = [x for x in rest if x["ignored"]]
    same = [x for x in rest if not x["ignored"] and x["change"] == SAME_BYTES]
    named = {"old": [], "new": []}
    for x in rest:
        if not x["ignored"] and (nothing or x["change"] != SAME_BYTES):
            for side in x["sides"]:
                named[side].append({"file": x["file"], "item": None, "reason": not_taken_reason(x)})
    count, cov = len(named["old"]) + len(named["new"]), res["coverage"]
    if count:
        nr = res.get("not_read") or {}
        res.pop("not_read", None)
        # add_not_read writes a line for each item: only the new ones, then both lists together
        add_not_read(res, named["old"], named["new"])
        res["not_read"] = dict((k, (nr.get(k) or []) + named[k]) for k in ("old", "new"))
        res["summary"]["not_read"] = len(res["not_read"]["old"]) + len(res["not_read"]["new"])
    if nothing:
        res["coverage"] = {"status": "none", "files": 0, "files_not_read": 0, "items_not_read": count}
    elif count:
        res["coverage"] = dict(cov, status="partial" if cov["status"] == "complete" else cov["status"],
                               items_not_read=cov["items_not_read"] + count)
    if same and not nothing:
        kinds = {}
        for x in same:
            kinds.setdefault(x["taken_as"], []).append(x["file"])
        for kind in sorted(kinds):
            res["not_compared"].append(mt.Said(
                "Files that are not taken from a folder, with the same bytes in both versions (taken as " + kind
                + "): %s.", some(kinds[kind])))
    texts = [x["file"] for x in ignored if x["taken_as"] == input_files.UNKNOWN_TEXT and x["change"] != SAME_BYTES]
    if texts:
        # never shortened: what such a file holds is not known
        res["not_compared"].append(mt.Said(
            "Text files that changed, were added or were removed, and were not compared (no reader recognises them, so they "
            "are taken as documents; look at each): %s.", sorted(texts)))
    if ignored:
        ignored.sort(key=lambda x: (x["change"] == SAME_BYTES, x["file"]))
        res["not_compared"].append(mt.Said(
            "Files left out as no control project files (documents, images, archives, backups, tool files; a .txt or "
            ".csv file is judged by its content): %s.", some(x["file"] for x in ignored)))
        res["ignored_files"] = [{"file": x["file"], "taken_as": x["taken_as"], "change": x["change"]} for x in ignored]


def say_excluded(res, patterns, left):
    """Name what --exclude left out: a report with a pattern always says so."""
    if not patterns:
        return
    left = sorted(set(left))
    res["excluded_paths"] = {"patterns": list(patterns), "files": left}
    if left:
        res["not_compared"].append(mt.Said("%s file(s) left out with --exclude (%s), whether they changed or not: %s.",
                                           mt.Own("%d" % len(left)), list(patterns), some(left)))
    else:
        res["not_compared"].append(mt.Said("--exclude (%s) matches no file.", list(patterns)))


def split_excluded(root, files, exclude):
    """(files to read, PLC files left out by exclude) of expand([root]). The scope of a TwinCAT or TwinSAFE project is
    decided before, on the whole folder, so leaving a project file out never makes its files read as others."""
    if not exclude or not os.path.isdir(root):
        return files, []
    out = [f for f in files if inside(f, root) and
           input_files.excluded(os.path.relpath(f, root).replace("\\", "/"), exclude)]
    return [f for f in files if f not in out], out


def folder_links(links):
    """classed() for links to folders in two folders: what is behind a link is not looked at."""
    return [classed(n, n if n in links[0] else None, n if n in links[1] else None,
                    "not followed, so whether anything in it changed is not known", "a link to a folder")
            for n in sorted(set(links[0]).union(links[1]))]


def run_inputs(old, new, allow, context, svg_dir=None, exclude=(), keep=None):
    """run() for two inputs as a user gives them (a file or a folder each), with every file of a folder accounted
    for (account()). When neither side holds a file to read, coverage is "none", never "complete"."""
    exclude = input_files.clean(exclude)
    all_files = [expand([p]) for p in (old, new)]
    files, out = zip(*[split_excluded(p, f, exclude) for p, f in zip((old, new), all_files)])
    labels = tuple(os.path.basename(p.rstrip("/\\")) for p in (old, new))
    # the types of a file left out still decide what is withheld as safety-related
    consult = {"old": [(f, f) for f in out[0]], "new": [(f, f) for f in out[1]]} if out[0] or out[1] else None
    res = run(files[0], files[1], allow, context, None, svg_dir, labels, keep=keep, consult=consult)
    folders = [os.path.isdir(p) for p in (old, new)]
    rest, closed, links, left = zip(*[folder_rest(p, f, exclude) if d else ({}, [], [], [])
                                      for p, f, d in zip((old, new), all_files, folders)])
    nothing = not files[0] and not files[1]
    account(res, folder_files(rest) + folder_links(links), nothing)
    if not nothing:
        for side, how, f, d in zip(("old", "new"), ("added", "removed"), files, folders):
            if d and not f:
                res["not_compared"].append(mt.Own(
                    "The %s folder holds no file Rungstone reads, so everything in the other one shows as %s." % (side, how)))
    shut = sorted(set(closed[0] + closed[1]))
    if shut:
        res["not_compared"].append(mt.Said("Folders that are not searched (build output, libraries, version control; "
                                           "PLC source in them that differs is listed under Not read): %s.", shut))
    say_excluded(res, exclude, left[0] + left[1])
    return res


def load_side(files, allow, not_read=None, covs=None, seen=None, listing_only=False, consult=None, unknown=False):
    """(projects, text-view objects) for a list of files. Files no reader recognises are left out of the
    comparison and, with everything else that was not read, appended to not_read. covs, when given, gets the
    side's coverage (parse_project.coverage) when the side has files. seen, when given, receives every parsed
    file, including the ones left out of the comparison (for a report of what was not read). listing_only:
    see pp.Ctx. consult: the side's other files, parsed (git mode: consult_tree, consult_projects), read only for
    which data types are withheld; unknown: part of the side's tree could not be read (pp.withhold_across)."""
    loaded = dm.load_projects(files, allow, listing_only, consult=consult, unknown=unknown, facts=True)
    if seen is not None:
        seen.extend(loaded)
    if not_read is not None:
        not_read.extend(dm.pp.not_read_items(loaded))
    if covs is not None and loaded:
        covs.append(dm.pp.coverage(loaded))
    projects = [pr for pr in loaded if pr.get("format") not in DROP_FORMATS]
    ctx = dm.pp.Ctx(allow)
    objs = []
    for f in files:
        if f.lower().endswith(".acd"):
            continue   # binary, and it holds no declaration text
        try:
            got = plc_text.objects(f, ctx)[1]
            got = got if got is not None else (plc_text.text_objects(f, ctx) or [])
            for o in got:
                o["_file"] = f
            objs += got
        except Exception:  # the declaration view is extra detail; the main comparison does not depend on it
            pass
    # a data type withheld because it holds a type of another file (parse_project.withhold_across): the text view
    # read its file alone, so it is withheld here too
    held = set((e.get("name") or "").upper() for pr in loaded for e in pr.get("excluded_safety") or []
               if e.get("kind") == "data type")
    for o in objs:
        if o.get("kind") == "DUT" and not o.get("excluded") and (o.get("name") or "").upper() in held:
            o["fingerprint"] = plc_text.fingerprint(o)
            o["excluded"] = "a data type excluded as safety-related"
            o["declaration"], o["body"] = [], []
    return projects, objs


def git(repo, *args):
    """git through git_safe: no repository-configured command runs, no transport is used."""
    r = git_safe.run(repo, *args)
    if r.returncode:
        raise SystemExit("git %s: %s" % (" ".join(args[:2]), git_safe.explain(r.stderr)))
    return r.stdout


def resolve_rev(repo, rev):
    """The commit SHA for a revision the user named. A value starting with "-" is refused, so it can never
    reach git as an option (for example --output=FILE, which would write a file)."""
    if not rev or rev.startswith("-"):
        raise SystemExit("not a revision: %r (revisions may not start with '-')" % rev)
    r = git_safe.run(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", rev + "^{commit}")
    if r.returncode:
        raise SystemExit("unknown revision: %r (not a commit in %s)" % (rev, repo))
    return r.stdout.decode().strip()


def wanted(name):
    """A PLC project file outside the folders Rungstone skips (its own .rungstone/ state and translations,
    TwinCAT build output such as _Boot and _CompileInfo, ...), as in folder mode."""
    if not name or not name.lower().endswith(PLC_EXT):
        return False
    return not any(part in SKIP_DIRS for part in name.replace("\\", "/").split("/")[:-1])


def _names(raw):
    return [n for n in raw.decode("utf-8", "replace").split("\0") if n]


MAX_WORKTREE_BYTES = 128 * 1024 * 1024   # files (working tree or revision) larger than this are listed as skipped, not read


def tree_blobs(repo, rev, paths):
    """{path: (mode, object id)} of the regular files at a revision (links and submodules left out)."""
    out = {}
    for entry in _names(git(repo, "ls-tree", "-r", "-z", "--full-tree", rev, "--", *paths)):
        meta, _, name = entry.partition("\t")
        mode, kind, oid = meta.split()
        if kind == "blob" and mode in ("100644", "100755"):
            out[name] = (mode, oid)
    return out


def worktree_files(repo, paths):
    """(tracked, untracked) file names in the working tree, read from the index and .gitignore only; files
    that are gone are left out (links are kept, and git_write refuses those that leave the repository)."""
    def keep(n):
        p = os.path.join(repo, n)
        return os.path.islink(p) or os.path.isfile(p)
    tracked = [n for n in _names(git(repo, "ls-files", "-z", "--cached", "--", *paths)) if keep(n)]
    others = [n for n in _names(git(repo, "ls-files", "-z", "--others", "--exclude-standard", "--", *paths)) if keep(n)]
    return tracked, others


def readable(repo, name):
    """Why a working-tree file is not read (a link, outside the repository, over the size cap), or None."""
    p = os.path.join(repo, name)
    if os.path.islink(p) or not inside(p, repo) or not os.path.isfile(p):
        return "skipped (link or path outside the repository)"
    if os.path.getsize(p) > MAX_WORKTREE_BYTES:
        return size_skip()
    return None


def read_worktree(repo, name):
    with open(os.path.join(repo, name), "rb") as f:
        return f.read()


def same_blob(data, oid, fmt):
    """Whether these working-tree bytes are blob oid; a file that differs only in CRLF line endings counts as
    the same."""
    if git_safe.blob_id(data, fmt) == oid:
        return True
    return b"\r\n" in data and git_safe.blob_id(data.replace(b"\r\n", b"\n"), fmt) == oid


def file_mode_tracked(repo):
    """core.fileMode as git would use it for this repository (default true, except on Windows)."""
    r = git_safe.run(repo, "config", "--bool", "core.fileMode")
    v = r.stdout.decode().strip()
    return v == "true" if v else os.name != "nt"


def worktree_mode(repo, name):
    return "100755" if os.stat(os.path.join(repo, name)).st_mode & 0o111 else "100644"


def similar(a, b, threshold=0.5):
    """git's default rename test (-M, 50%), approximated on lines."""
    la, lb = a.splitlines(), b.splitlines()
    sm = LineMatcher(la, lb)
    return sm.real_quick_ratio() >= threshold and sm.quick_ratio() >= threshold and sm.ratio() >= threshold


def git_changes(repo, rev_old, rev_new, paths, wanted=wanted):
    """[(status, old path or None, new path or None)] for PLC project files that differ between two revisions
    (rev_new None: the working tree, untracked files included). Revisions must be resolved SHAs. wanted picks
    the files (default: PLC project files, as in folder mode)."""
    out = []
    if rev_new:
        args = ["diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "-M", rev_old, rev_new, "--"] + list(paths)
        parts = git(repo, *args).decode("utf-8", "replace").split("\0")
        i = 0
        while i < len(parts) and parts[i]:
            st = parts[i]
            if st[0] in "RC":
                a, b = parts[i + 1], parts[i + 2]
                i += 3
            else:
                a = b = parts[i + 1]
                i += 2
            if not (wanted(a) or wanted(b)):
                continue
            out.append({"A": ("added", None, b), "D": ("removed", a, None)}.get(st[0], ("renamed" if st[0] == "R" else "changed", a, b)))
        return out
    # Working tree: compare the revision's blob ids and modes with the files' own bytes and modes, without asking
    # git to look at the files (that would run fsmonitor and clean filters configured by the repository). As
    # with `git diff -M REV`: tracked (staged) new files can be renames of removed ones, exact or at least 50%
    # similar; untracked files are listed as added.
    fmt = git_safe.object_format(repo)
    modes = file_mode_tracked(repo)
    old = {n: v for n, v in tree_blobs(repo, rev_old, paths).items() if wanted(n)}
    tracked, others = worktree_files(repo, paths)
    tracked = [n for n in tracked if wanted(n)]
    untracked = [n for n in others if wanted(n) and n not in old]
    present = set(tracked).union(n for n in others if wanted(n))
    removed = [n for n in sorted(old) if n not in present]
    added = []
    for n in sorted(present):
        if n not in old:
            if n in tracked:
                added.append(n)
            continue
        if readable(repo, n):
            out.append(("changed", n, n))   # git_sides lists it as skipped
            continue
        mode, oid = old[n]
        if not same_blob(read_worktree(repo, n), oid, fmt) or (modes and worktree_mode(repo, n) != mode):
            out.append(("changed", n, n))
    # renames: exact bytes first, then similar content
    for exact in (True, False):
        for n in list(added):
            if readable(repo, n):
                continue
            data = read_worktree(repo, n)
            for r in removed:
                if exact:
                    hit = same_blob(data, old[r][1], fmt)
                else:
                    hit = similar(git(repo, "cat-file", "blob", old[r][1]).decode("utf-8", "replace"),
                                  data.decode("utf-8", "replace"))
                if hit:
                    removed.remove(r)
                    added.remove(n)
                    out.append(("renamed", r, n))
                    break
    out += [("added", None, n) for n in added]
    out += [("added (untracked)", None, n) for n in sorted(untracked)]
    out += [("removed", n, None) for n in removed]
    return out


def git_files(repo, rev, paths):
    """Every PLC project file at a revision (None = working tree, untracked files included), for the
    "affects" lookup and the output classification."""
    if rev:
        return [n for n in sorted(tree_blobs(repo, rev, paths)) if wanted(n)]
    tracked, others = worktree_files(repo, paths)
    return [n for n in tracked + others if wanted(n)]


def inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def blob_too_big(repo, rev, name):
    """Why a file of a revision is not read (over the size cap), or None. git reports the size first."""
    size = int(git(repo, "cat-file", "-s", "%s:%s" % (rev, name)).decode().strip() or 0)
    return size_skip() if size > MAX_WORKTREE_BYTES else None


def size_skip():
    cap = MAX_WORKTREE_BYTES
    return "skipped (larger than %s)" % ("%d MiB" % (cap // 1048576) if cap >= 1048576 else "%d bytes" % cap)


def git_write(repo, rev, name, dest_root):
    """Copy one file of a revision (None = working tree) to dest_root. Returns None for a path that would
    leave dest_root, a working-tree file that is a link to somewhere outside the repository, or a file over
    the size cap."""
    dest = os.path.join(dest_root, name)
    if not inside(dest, dest_root):
        return None
    if rev:
        if blob_too_big(repo, rev, name):
            return None
        data = git(repo, "cat-file", "blob", "%s:%s" % (rev, name))
    else:
        if readable(repo, name):
            return None
        data = read_worktree(repo, name)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(data)
    return dest


def git_scope(repo, rev):
    """The TwinCAT projects at a revision (None = working tree): [(project folder, repository-relative and
    lowercased, "" for the top; the files its .plcproj lists, same form; the .plcproj path)]. As in folder
    mode, a TwinCAT object file below a .plcproj that does not list it is not part of the build."""
    out = []
    for n in git_files(repo, rev, []):
        if not n.lower().endswith(".plcproj"):
            continue
        if rev:
            if blob_too_big(repo, rev, n):
                continue
            data = git(repo, "cat-file", "blob", "%s:%s" % (rev, n))
        else:
            if readable(repo, n):
                continue
            data = read_worktree(repo, n)
        listed = dm.pp.plcproj_listed(data.decode("utf-8-sig", "replace"))
        if listed is None:
            continue
        d = posixpath.dirname(n).lower()
        out.append((d, {posixpath.normpath(posixpath.join(d, x)).lower() for x in listed}, n))
    return out


def safety_dirs(repo, rev):
    """{repository-relative lowercased folder: its .splcproj path} for the folders that hold a TwinSAFE project
    (.splcproj) and no PLC or system project at a revision (as pp.twinsafe_folders)."""
    files = git_files(repo, rev, [])
    projects = {posixpath.dirname(n).lower() for n in files if n.lower().endswith(dm.pp.PROJECT_FOLDER_EXT)}
    return {posixpath.dirname(n).lower(): n for n in files
            if n.lower().endswith(".splcproj") and posixpath.dirname(n).lower() not in projects}


def safety_project_name(splcproj):
    """The name parse_project gives a TwinSAFE project: its folder / its .splcproj."""
    return "%s/%s" % (posixpath.basename(posixpath.dirname(splcproj)), posixpath.basename(splcproj))


def in_safety(dirs, name):
    """The TwinSAFE folder a file sits in (the .splcproj itself is not: it stands for the folder), or None."""
    low = (name or "").lower()
    if low.endswith(".splcproj"):
        return None
    return next((d for d in sorted(dirs) if low.startswith(d + "/")), None)


def git_bytes_differ(repo, rev_old, rev_new, a, b):
    """True when a file's bytes differ between the two sides (added or removed counts as differing)."""
    if not a or not b:
        return True
    old = git(repo, "rev-parse", "%s:%s" % (rev_old, a)).decode().strip()
    if rev_new:
        return old != git(repo, "rev-parse", "%s:%s" % (rev_new, b)).decode().strip()
    if readable(repo, b):
        return True
    return not same_blob(read_worktree(repo, b), old, git_safe.object_format(repo))


def add_git_safety(res, listing):
    """Fold the changed files of TwinSAFE folders found by git_sides into res["safety"]."""
    for f in listing:
        name = f.get("safety_project")
        if not name:
            continue
        s = next((x for x in res["safety"] if x["name"] == name), None)
        if s is None:
            s = {"name": name, "change": "present in both (not compared)",
                 "reason": "TwinSAFE safety project (its folder is not read)"}
            res["safety"].append(s)
        change = "bytes differ" if f["bytes_differ"] else "same bytes"
        if f["change"].startswith("added"):
            change = "added"
        elif f["change"] == "removed":
            change = "removed"
        s.setdefault("files", []).append({"path": f["path"], "change": change})
        if f["bytes_differ"] and not s["change"] in ("added", "removed"):
            s["change"] = "changed (content not compared)"
    count_safety(res)


def count_safety(res):
    res["summary"]["safety_changed"] = sum(
        1 for x in res["safety"] if x["change"] in ("added", "removed") or x["change"].startswith("changed"))


def safety_file_changes(old, new):
    """Per-file comparison of two excluded safety items' byte fingerprints: [{path, change}]."""
    a, b = old.get("files") or {}, new.get("files") or {}
    out = []
    for k in sorted(set(a) | set(b), key=str.lower):
        out.append({"path": k, "change": "added" if k not in a else "removed" if k not in b else
                    "bytes differ" if a[k] != b[k] else "same bytes"})
    return out


def in_build(scope, name):
    """(True, None) when a file is part of the build at that revision, (False, the .plcproj) when a TwinCAT
    object file sits below .plcproj files none of which lists it."""
    low = name.lower()
    if not low.endswith(dm.pp.TC_OBJECT_EXT):
        return True, None
    gov = [(listed, proj) for d, listed, proj in scope if not d or low.startswith(d + "/")]
    if not gov or any(low in listed for listed, _ in gov):
        return True, None
    return False, gov[0][1]


def check_paths_match(top, rev_old, rev_new, paths):
    """Stop (an input error) when a --path names no file in either revision (or, with one revision, in the
    working tree): the comparison would otherwise read as "no differences" for files it never looked at."""
    for p in paths:
        listed = _names(git(top, "ls-tree", "-r", "-z", "--name-only", "--full-tree", rev_old, "--", p))
        if not listed and rev_new:
            listed = _names(git(top, "ls-tree", "-r", "-z", "--name-only", "--full-tree", rev_new, "--", p))
        if not listed and not rev_new:
            listed = [n for args in (("--cached",), ("--others", "--exclude-standard"))
                      for n in _names(git(top, "ls-files", "-z", *(args + ("--", p))))]
        if not listed:
            raise SystemExit("--path %s matches no file in %s or %s, so nothing under it was compared. Paths are "
                             "relative to the top of the repository (%s); check the spelling and letter case"
                             % (p, rev_old[:12], rev_new[:12] if rev_new else "the working tree", top))


def git_rest(top, rev_old, rev_new, paths, tmp, safe, kinds_old, kinds_new):
    """classed() for each changed file git mode does not take: no PLC file, or one in a folder that is not searched. A
    file whose class depends on its content is copied into tmp to be told, a link or submodule never."""
    out = []
    for st, a, b in git_changes(top, rev_old, rev_new, paths, wanted=lambda n: bool(n) and not wanted(n)
                                and not in_safety(safe, n)):
        if wanted(a) or wanted(b) or in_safety(safe, a) or in_safety(safe, b):
            continue   # renamed from or to a file that is compared: git_sides has it
        name, kind_a, kind_b = b or a, kinds_old.get(a, "file") if a else None, kinds_new.get(b, "file") if b else None
        if kind_b == "link" and not rev_new and kinds_old.get(b) == "link":
            # git_changes takes a link of the working tree for a new file
            if git(top, "cat-file", "blob", "%s:%s" % (rev_old, b)) == os.fsencode(os.readlink(os.path.join(top, b))):
                continue
            st, a = "changed", b
        other = next((k for k in (kind_b, kind_a) if k not in (None, "file")), None)

        def copy(rev, n, side):
            try:
                return git_write(top, rev, n, os.path.join(tmp, "rest", side))
            except SystemExit:   # a blob the repository does not have (a partial clone)
                return None
        if other:
            ignored = other == "link" and bool(os.path.splitext(name)[1]) and input_files.file_class(name, None)[0]
            x = classed(name, a, b, st, "a link, not followed" if other == "link" else "a submodule or other entry, not entered")
            x["ignored"] = ignored
        else:
            got = [input_files.file_class(n, lambda: copy(r, n, s_)) for r, n, s_ in
                   ((rev_new, b, "new"), (rev_old, a, "old")) if n]
            ignored = all(i for i, _ in got)
            x = classed(name, a, b, st, next(t for i, t in got if i == ignored))
            x["ignored"] = ignored
        x["change"] = "%s between the revisions" % st
        out.append(x)
    return out


def git_sides(repo, rev_old, rev_new, paths, tmp, max_context=400, consult=None, exclude=()):
    """Copies the changed files of each side into tmp (never into the repository) and returns
    (old files, new files, new-side context files, change list). Revisions are resolved to SHAs first.
    consult: a dict, given {"old": files, "new": files, "unread": [(side, path, why)]}: every other PLC file of the
    whole tree at each side (--path narrows what is compared, not this), copied into tmp too, read only to decide
    which data types are withheld as safety-related (see consult_tree)."""
    git_safe.check_repo(repo)
    top = git(repo, "rev-parse", "--show-toplevel").decode().strip()
    rev_old = resolve_rev(top, rev_old)
    rev_new = resolve_rev(top, rev_new) if rev_new else None
    check_paths_match(top, rev_old, rev_new, paths)
    exclude = input_files.clean(exclude)

    def out(c):
        """Left out by --exclude: every name the change has."""
        return bool(exclude) and all(input_files.excluded(n, exclude) for n in c[1:] if n)
    left = [n for c in git_changes(top, rev_old, rev_new, paths, wanted=bool) if out(c) for n in c[1:] if n] \
        if exclude else []
    changes = [c for c in git_changes(top, rev_old, rev_new, paths) if not out(c)]
    scope_old, scope_new = git_scope(top, rev_old), git_scope(top, rev_new)
    safe = dict(safety_dirs(top, rev_old))
    safe.update(safety_dirs(top, rev_new))
    # every changed file inside a TwinSAFE folder, whatever its type (.sal, .sds, configuration): named, and
    # whether its bytes differ; never copied or read
    in_safe = [c for c in git_changes(top, rev_old, rev_new, paths, wanted=lambda n: bool(in_safety(safe, n)))
               if not out(c)]
    changes = [c for c in changes if not (in_safety(safe, c[1]) or in_safety(safe, c[2]))]
    # files whose content did not change but which entered or left a project's file list
    seen = {x for _, a, b in changes for x in (a, b) if x}
    old_names, new_names = [set(n for n in git_files(top, r, paths) if not input_files.excluded(n, exclude))
                            for r in (rev_old, rev_new)]
    for n in sorted(old_names & new_names - seen):
        was, is_ = in_build(scope_old, n)[0], in_build(scope_new, n)[0]
        if was != is_:
            changes.append(("changed", n, n))
    old_root, new_root, ctx_root = (os.path.join(tmp, x) for x in ("old", "new", "context"))
    old_files, new_files, listing = [], [], []
    comp = {"old": {}, "new": {}}   # compared files: repository path -> the copy, None when not read
    kinds_old = dict((e[0], e[1]) for e in tree_entries(top, rev_old))
    kinds_new = dict((e[0], e[1]) for e in tree_entries(top, rev_new))
    for st, a, b in in_safe:
        sd = in_safety(safe, a) or in_safety(safe, b)
        differs = git_bytes_differ(top, rev_old, rev_new, a, b)
        listing.append({"status": "%s: TwinSAFE safety logic, not read; %s; the safety team reviews it" % (
                            st, "bytes differ" if differs else "same bytes (only the file mode or name changed)"),
                        "path": b or a, "safety_project": safety_project_name(safe[sd]),
                        "bytes_differ": differs, "change": st})
    for st, a, b in changes:
        ia, pa = in_build(scope_old, a) if a else (True, None)
        ib, pb = in_build(scope_new, b) if b else (True, None)
        if not ia and not ib or (not ia and not b) or (not ib and not a):
            listing.append({"status": "skipped (not listed in %s: TwinCAT does not compile it, not read)" % (pb or pa),
                            "path": b or a})
            continue
        if not ia:
            st, a = "added to the build (now listed in %s)" % pa, None
        elif not ib:
            st, b = "removed from the build (no longer listed in %s)" % pb, None
        # a compared path is copied only when it is a plain file on that side: a link (its blob is the target's
        # path), a gitlink or an entry of any other kind is never followed or read (consult_tree names it)
        kind_a = kinds_old.get(a, "file") if a else "file"
        kind_b = kinds_new.get(b, "file") if b else "file"
        fa = git_write(top, rev_old, a, old_root) if a and kind_a == "file" else None
        fb = git_write(top, rev_new, b, new_root) if b and kind_b == "file" else None
        if (a and not fa) or (b and not fb):
            fa = fb = None   # neither side is compared, so neither side is read
        if a:
            comp["old"][a] = fa
        if b:
            comp["new"][b] = fb
        if (a and not fa) or (b and not fb):
            # not read: a link or path that leads outside the repository, a file over the size cap, or a file
            # gone meanwhile
            why = ("skipped (a %s, not followed)" % (kind_a if kind_a != "file" else kind_b)
                   if "file" != kind_a or "file" != kind_b else None) or \
                ((readable(top, b) if not rev_new else blob_too_big(top, rev_new, b)) if b and not fb else None) or \
                (blob_too_big(top, rev_old, a) if a and not fa else None) or "skipped (link or path outside the repository)"
            listing.append({"status": why, "path": b or a})
            continue
        old_files += [fa] if fa else []
        new_files += [fb] if fb else []
        listing.append({"status": st, "path": b or a, "old_path": a if a and a != b else None})
    ctx_files = []
    if changes:
        for n in [n for n in git_files(top, rev_new, paths)
                  if in_build(scope_new, n)[0] and not in_safety(safe, n) and n in new_names][:max_context]:
            try:
                f = git_write(top, rev_new, n, ctx_root)
            except SystemExit:   # a blob the repository does not have (a partial clone): named by consult_tree
                f = None
            if f:
                ctx_files.append(f)
    if consult is not None:
        consult["rest"] = [x for x in git_rest(top, rev_old, rev_new, paths, tmp, safe, kinds_old, kinds_new)
                           if not input_files.excluded(x["file"], exclude)]
        # the exports folder holds no PLC file at either revision: nothing was there to analyse
        consult["nothing"] = not old_names and not new_names
        consult["excluded"] = (exclude, left)
        consult.update(consult_tree(top, rev_old, rev_new, comp, safe, tmp))
    return old_files, new_files, ctx_files, [compact_entry(x) for x in listing]


# The whole-tree read for withholding (consult_tree) is bounded: a file over CONSULT_FILE_CAP, and every file past
# CONSULT_BYTES or CONSULT_FILES (distinct contents, both sides together), is not read and counts as part of the tree
# not read. Text sources are read declarations only (pp.Ctx), at about 1.1 MB/s (a 16 MiB ST file: 14 s, 210 MB peak
# memory, measured 2026-12-22), so the caps hold the added time near a minute and the memory near that of one cap-size
# file, at worst; a typical project is far below them.
CONSULT_FILE_CAP = 16 * 1024 * 1024
CONSULT_BYTES = 64 * 1024 * 1024
CONSULT_FILES = 5000
LFS_POINTER = b"version https://git-lfs."


def tree_entries(top, rev):
    """[(name, kind, mode, object id or None)] for every entry of a revision's tree as git lists it (rev None: the
    index and the untracked files, as the working tree has them). kind: "file" (a plain blob, 100644 or 100755),
    "link" (120000), "gitlink" (160000: a submodule, whose content is not here), or git's own word for any other
    kind, so a kind git adds later is never taken for a file."""
    out = []
    if rev:
        for entry in _names(git(top, "ls-tree", "-r", "-z", "--full-tree", rev)):
            meta, _, name = entry.partition("\t")
            mode, kind, oid = (meta.split() + ["", "", ""])[:3]
            k = "file" if kind == "blob" and mode in ("100644", "100755") else \
                "link" if mode == "120000" else "gitlink" if mode == "160000" else "%s (mode %s)" % (kind, mode)
            out.append((name, k, mode, oid))
        return out
    staged = {}
    for entry in _names(git(top, "ls-files", "-s", "-z")):
        meta, _, name = entry.partition("\t")
        staged[name] = meta.split()[0] if meta.split() else ""
    others = _names(git(top, "ls-files", "-z", "--others", "--exclude-standard"))
    for name in sorted(set(staged) | set(others)):
        p = os.path.join(top, name)
        if os.path.islink(p):
            out.append((name, "link", "120000", None))
        elif staged.get(name) == "160000" or os.path.isdir(p):
            out.append((name, "gitlink", staged.get(name) or "", None))
        elif os.path.isfile(p):
            out.append((name, "file", staged.get(name) or "", None))
    return out


def may_hold_plc(name, kind):
    """Whether a tree entry that is not read may hold PLC content: a gitlink or an entry of an unknown kind always;
    a link when its name is a PLC file's or has no extension (it may lead to a folder)."""
    if kind == "file":
        return wanted(name)
    if kind == "link":
        return wanted(name) or not os.path.splitext(name)[1]
    return True


def consult_tree(top, rev_old, rev_new, comp, safe, tmp):
    """{"old": [(file, key)], "new": [(file, key)], "unread": [(side, path, why)]}: each side's PLC files of the whole
    tree that are not among the compared ones (git mode reads only the changed files), in its build and outside
    TwinSAFE folders, copied into tmp; key names the content (one parse serves both sides). They are never compared
    or reported: whether a data type is withheld as safety-related is decided on the whole project at each side (a
    type holding a safety type of an unchanged file), not on the changed files only.

    Only a plain blob is read. No link is followed, no submodule entered and no Git LFS content fetched: a link, a
    gitlink, an LFS pointer, an entry of any other kind, a blob the repository does not have (a partial clone), a
    file over CONSULT_FILE_CAP or past the CONSULT_BYTES / CONSULT_FILES budget, and a compared file that was not
    read, is named in unread; a type its side then names but nothing read defines is withheld (pp.withhold_across,
    unknown=True). comp: {"old"/"new": {compared path: its copy, or None when not read}}."""
    out = {"old": [], "new": [], "unread": []}
    want = {}
    for side, rev in (("old", rev_old), ("new", rev_new)):
        scope = git_scope(top, rev)
        want[side] = []
        for name, kind, mode, oid in tree_entries(top, rev):
            if in_safety(safe, name) or not may_hold_plc(name, kind) or not in_build(scope, name)[0]:
                continue
            if name in comp[side]:
                f = comp[side][name]
                if f is None:   # git_write copies no link and nothing over its cap
                    out["unread"].append((side, name, "a compared file that was not read"))
                else:
                    with open(f, "rb") as fh:
                        if fh.read(len(LFS_POINTER)) == LFS_POINTER:
                            out["unread"].append((side, name, "a Git LFS pointer: its content is not fetched"))
                continue
            if kind == "file":
                want[side].append((name, oid))
            elif kind == "link":
                out["unread"].append((side, name, "a link, not followed"))
            elif kind == "gitlink":
                out["unread"].append((side, name, "a submodule (gitlink), not entered"))
            else:
                out["unread"].append((side, name, "a tree entry of a kind Rungstone does not read: %s" % kind))
    # sizes first (git cat-file --batch-check; the working tree's from the file system), then the caps, then one read
    oids = sorted(set(o for side in want for _n, o in want[side] if o))
    sizes = blob_sizes(top, oids)
    size_of = {}
    for side in want:
        for n, o in want[side]:
            key = o or ("worktree", n)
            if key not in size_of:
                size_of[key] = sizes.get(o) if o else (None if readable(top, n) else os.path.getsize(os.path.join(top, n)))
    chosen, used, why_not = set(), 0, {}
    for side in ("new", "old"):
        for n, o in sorted(want[side]):
            key = o or ("worktree", n)
            if key in chosen or key in why_not:
                continue
            size = size_of.get(key)
            if size is None:
                why_not[key] = (readable(top, n) if not o else None) or "not readable (git: missing)"
            elif size > CONSULT_FILE_CAP:
                why_not[key] = "over the %d MiB cap for this read" % (CONSULT_FILE_CAP // 1048576)
            elif used + size > CONSULT_BYTES or len(chosen) >= CONSULT_FILES:
                why_not[key] = "past the budget of this read (%d MiB, %d files)" % (CONSULT_BYTES // 1048576,
                                                                                  CONSULT_FILES)
            else:
                chosen.add(key)
                used += size
    data = blobs_batch(top, sorted(k for k in chosen if isinstance(k, str)))
    written = {}
    for side in ("old", "new"):
        for n, o in want[side]:
            key = o or ("worktree", n)
            if key not in written:
                why, got = why_not.get(key), None
                if why is None:
                    got = data.get(key) if o else read_worktree(top, n)
                    if isinstance(got, str):
                        why = got
                    elif got[:len(LFS_POINTER)] == LFS_POINTER:
                        why = "a Git LFS pointer: its content is not fetched"
                dest = os.path.join(tmp, "tree", o or "worktree", n)
                if why is None and not inside(dest, os.path.join(tmp, "tree")):
                    why = "skipped (link or path outside the repository)"
                if why is None:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with open(dest, "wb") as fh:
                        fh.write(got)
                written[key] = (None, why) if why else (dest, None)
            f, why = written[key]
            if f:
                out[side].append((f, key if isinstance(key, str) else "worktree:" + n))
            else:
                out["unread"].append((side, n, why))
    return out


def blob_sizes(top, oids):
    """{object id: size} for blobs git has (git cat-file --batch-check; none is read or fetched)."""
    out = {}
    if not oids:
        return out
    r = git_safe.run_input(top, ("\n".join(oids) + "\n").encode(), "cat-file", "--batch-check")
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        f = line.split()
        if len(f) == 3 and f[1] == "blob" and f[2].isdigit():
            out[f[0]] = int(f[2])
    return out


def blobs_batch(top, oids):
    """{object id: bytes, or why it was not read} for blobs, read in one git cat-file --batch (consult_tree checks
    their sizes first); a blob the repository does not have (a partial clone) is named missing (no fetch is made)."""
    out = {}
    if not oids:
        return out
    r = git_safe.run_input(top, ("\n".join(oids) + "\n").encode(), "cat-file", "--batch")
    buf, pos = r.stdout, 0
    for oid in oids:
        nl = buf.find(b"\n", pos)
        if nl < 0:
            out[oid] = "not readable (git gave no answer: %s)" % git_safe.explain(r.stderr)[:200]
            continue
        head = buf[pos:nl].decode("utf-8", "replace").split()
        pos = nl + 1
        if len(head) == 3 and head[1] == "blob":
            size = int(head[2])
            out[oid] = buf[pos:pos + size]
            pos += size + 1
        else:
            out[oid] = "not readable (git: %s)" % " ".join(head[1:] or ["no answer"])
    return out


def compact_entry(d):
    return {k: v for k, v in d.items() if v is not None}


def consult_projects(consult, allow, listing_only):
    """Parse the consult_tree files, declarations only, once per content, and give each side its own light copy
    (what pp.withhold_across reads: data type entries and their private _type_info, and the names of excluded
    items, blocks and AOIs). A file that cannot be parsed is named in consult["unread"]."""
    ctx = dm.pp.Ctx(allow, listing_only, declarations_only=True)
    cache, sides = {}, {}
    for side in ("old", "new"):
        sides[side] = []
        for f, key in consult.get(side) or []:
            if key not in cache:
                try:
                    pr = dm.pp.parse_file(f, ctx)
                    cache[key] = pr if isinstance(pr, dict) else None
                    if isinstance(pr, dict) and dm.pp.file_not_read(pr):
                        cache[key] = "not read by its reader (%s)" % dm.pp.file_not_read(pr)[:200]
                except Exception as e:   # noqa: BLE001 - any reader failure: the file's types are not known
                    cache[key] = "could not be parsed (%s)" % type(e).__name__
                if isinstance(cache[key], dict):
                    pr = cache[key]
                    cache[key] = {
                        "file": f,
                        "data_types": [dict((k, d[k]) for k in ("name", "safety") if k in d)
                                       for d in pr.get("data_types") or [] if isinstance(d, dict)],
                        "excluded_safety": [{"name": e.get("name"), "kind": e.get("kind")}
                                            for e in pr.get("excluded_safety") or []],
                        "routines": [{"name": r.get("name")} for r in pr.get("routines") or []],
                        "aois": [{"name": a.get("name")} for a in pr.get("aois") or []],
                        "_type_info": dict(pr.get("_type_info") or {})}
            got = cache[key]
            if isinstance(got, dict):
                sides[side].append({"file": got["file"], "data_types": [dict(d) for d in got["data_types"]],
                                    "excluded_safety": list(got["excluded_safety"]), "routines": got["routines"],
                                    "aois": got["aois"], "_type_info": dict(got["_type_info"])})
            elif got:
                rel = f.split(os.sep + "tree" + os.sep, 1)[-1].split(os.sep, 1)[-1]
                consult.setdefault("unread", []).append((side, rel, got))
    return sides


def file_label(pr, roots, k):
    """A parsed file's name for a report: its path inside the side's input folder, else its file name."""
    f = pr.get("file") or ""
    root = (roots or (None, None))[k]
    if root and os.path.isdir(root) and inside(f, root):
        return os.path.relpath(f, root).replace("\\", "/")
    return os.path.basename(f)


def run(old_files, new_files, allow, context, ctx_files=None, svg_dir=None, labels=("old", "new"), seen=None,
        roots=None, listing_only=False, keep=None, consult=None):
    """The comparison of two sides. seen, when given, is a pair of lists that receive every parsed file of
    each side, including the ones left out of the comparison (for a report of what was not read). roots (the
    two input folders) name files by their path inside the input when a name is defined in two files.
    listing_only: the files were copied out of git without their whole project folder (see pp.Ctx). keep,
    when given, is a dict that receives the graph diffs with their networks ("drawings") and each side's
    routines ("routines"), for drawing."""
    nr_old, nr_new, covs = [], [], []
    consult = consult or {}
    others = consult_projects(consult, allow, listing_only) if consult else {}
    unread = consult.get("unread") or []
    seen = seen or ([], [])
    po, oo = load_side(old_files, allow, nr_old, covs, seen[0], listing_only,
                       others.get("old"), any(u[0] == "old" for u in unread) if consult else False)
    pn, on = load_side(new_files, allow, nr_new, covs, seen[1], listing_only,
                       others.get("new"), any(u[0] == "new" for u in unread) if consult else False)
    acd = acd_source.logic_only(po, pn)
    if acd:
        for nr, gone in zip((nr_old, nr_new), acd):
            nr.extend({"file": f, "item": item, "reason": why} for f, item, why in gone)
    # a compared (or given) file its reader could not read is part of the project not read too (dm.load_projects
    # withholds as for consult_tree's entries)
    unread = list(unread) + [(side, file_label(pr, roots, k), "not read by its reader (%s)" % dm.pp.file_not_read(pr)[:200])
                             for k, side in enumerate(("old", "new")) for pr in seen[k] if dm.pp.file_not_read(pr)]
    for projects, root in zip((po, pn), roots or (None, None)):
        for pr in projects:
            f = pr.get("file") or ""
            pr["rel"] = os.path.relpath(f, root).replace("\\", "/") if root and os.path.isdir(root) \
                else os.path.basename(f)
    for objs, root in zip((oo, on), roots or (None, None)):
        for o in objs:
            f = o.get("_file") or ""
            o["rel"] = os.path.relpath(f, root).replace("\\", "/") if root and os.path.isdir(root) \
                else os.path.basename(f)
    cp = [pr for pr in dm.load_projects(ctx_files, allow, listing_only) if pr.get("format") not in DROP_FORMATS] \
        if ctx_files else None
    res = compare(po, pn, context, oo, on, cp)
    # a changed file git mode did not copy (a link, gitlink or other entry, a file over the cap) is a change whose
    # content is not shown: named under Not read, so the run never reads as "no differences"
    skipped = [(s_, n) for s_, n, w in consult.get("unread") or [] if w == "a compared file that was not read"]
    for s_, n in skipped:
        (nr_old if s_ == "old" else nr_new).append({"file": n, "item": None, "reason": (
            "a changed entry that was not copied or read (the file list says why: a link, gitlink or other "
            "entry is never followed, a file over the size cap is not read).")})
    not_shown = res.pop("_not_shown", [])
    if acd:
        res["acd"] = acd[2]
        if not acd[2].get("refused"):
            res["not_compared"].insert(0, mt.Own(acd_source.NOT_COMPARED))
    for fa, fb, item, reason in not_shown:
        nr_old.append({"file": fa, "item": item, "reason": reason})
        nr_new.append({"file": fb, "item": item, "reason": reason})
    comments, moved, more = text_not_shown(res, po, pn)
    if moved:
        res["not_compared"].append(mt.Said(
            "The order of the blocks in a text source. It differs in: %s; nothing else outside the comments of these files "
            "does.", [b for _, b in moved]))
    if comments:
        res["not_compared"].append(mt.Said(
            "Comments outside the blocks and lists of a text source, and comments in STL code. They differ in: %s; "
            "nothing else in these files does.", [b for _, b in comments]))
    for fa, fb in more:
        why = "the text differs between the versions outside its comments, in something Rungstone does not compare."
        nr_old.append({"file": fa, "item": None, "reason": why})
        nr_new.append({"file": fb, "item": None, "reason": why})
    add_not_read(res, nr_old, nr_new)
    if consult:
        res["withholding_consulted"] = {"old": len(consult.get("old") or []), "new": len(consult.get("new") or []),
                                        "unread": [{"side": s_, "path": n, "why": w} for s_, n, w in unread]}
    if unread:
        res.setdefault("not_compared", []).append(
            "Part of the project could not be read to decide which data types are withheld as safety-related (%s). "
            "A data type that names a type nothing read defines is withheld; one is judged by the definitions that "
            "could be read." % "; ".join("%s side: %s, %s" % (s_, n, w) for s_, n, w in unread[:20])
            + (" and %d more" % (len(unread) - 20) if len(unread) > 20 else ""))
    res["coverage"] = dm.pp.merge_coverage(*covs) or {"status": "complete", "files": 0, "files_not_read": 0,
                                                     "items_not_read": 0}
    if skipped and res["coverage"]["status"] != "none":
        res["coverage"] = dict(res["coverage"], status="partial",
                               items_not_read=res["coverage"].get("items_not_read", 0) + len(skipped))
    if acd and res["coverage"]["status"] != "none":
        res["coverage"] = dict(res["coverage"], status="partial",
                               items_not_read=res["coverage"].get("items_not_read", 0) + len(acd[0]) + len(acd[1]))
    if not_shown and res["coverage"]["status"] != "none":
        res["coverage"] = dict(res["coverage"], status="partial",
                               items_not_read=res["coverage"].get("items_not_read", 0) + 2 * len(not_shown))
    if more and res["coverage"]["status"] != "none":
        res["coverage"] = dict(res["coverage"], status="partial",
                               items_not_read=res["coverage"].get("items_not_read", 0) + 2 * len(more))
    if listing_only and res["coverage"]["status"] == "none" and cp and dm.pp.coverage(cp)["status"] != "none":
        # git mode reads only the changed files: the project they belong to is there, as it is for two folders
        res["coverage"] = dict(res["coverage"], status="partial")
    if "rest" in consult:
        account(res, consult["rest"], consult.get("nothing") and res["coverage"]["files"] == 0)
        say_excluded(res, *consult["excluded"])
    mark_safety_changes(res, oo, on)
    count_safety(res)
    drawings = res.pop("_drawings", [])
    routines = res.pop("_routines", {})
    if keep is not None:
        keep["drawings"], keep["routines"] = drawings, routines
    if svg_dir:
        write_drawings(res, drawings, svg_dir, labels)
    return res


TEXT_SOURCES = ("iec-st", "siemens-scl", "siemens-stl")


def text_not_shown(res, old_projects, new_projects):
    """(files that differ in comments only, in the order of their blocks, in more) for the ST, SCL and STL sources of a
    comparison that found no change at all: their text says whether that is so. A file listed as not read in part is
    left out, and so is every file when safety-related content changed, which is said apart."""
    quiet = ("safety_items", "not_read", "graph_changes")
    if any(v for k, v in res["summary"].items() if k not in quiet) or \
            any(not x["change"].startswith(("present", "unchanged")) for x in res["safety"]):
        return [], [], []
    sides = [[pr for pr in projects if pr.get("format") in TEXT_SOURCES and not pr.get("_saved") and not pr.get("not_read")]
             for projects in (old_projects, new_projects)]
    pairs = [(sides[0][0], sides[1][0])] if len(sides[0]) == len(sides[1]) == 1 else \
        [(a, b) for a in sides[0] for b in sides[1] if a["rel"] == b["rel"]]
    comments, moved, more = [], [], []
    for a, b in pairs:
        ta, tb = dm.pp.read_text(a["file"]), dm.pp.read_text(b["file"])
        if norm(ta) == norm(tb):
            continue
        ta, tb = dm.pp.strip_comments(ta, pragmas=False), dm.pp.strip_comments(tb, pragmas=False)
        if norm(ta) == norm(tb):
            comments.append((a["rel"], b["rel"]))
            continue
        pa, pb = top_level_pieces(ta), top_level_pieces(tb)
        (moved if pa and pb and sorted(pa) == sorted(pb) else more).append((a["rel"], b["rel"]))
    return comments, moved, more


TOP_LEVEL_RE = re.compile(r"(?:^|;)[ \t]*(END_)(VAR|CONFIGURATION|%s)\b[ \t]*;?|^[ \t]*(VAR_GLOBAL|CONFIGURATION|%s)\b" % ((
    dm.pp.BLOCK_KINDS + "|TYPE|DATA_BLOCK|INTERFACE",) * 2), re.I | re.M)


def top_level_pieces(text):
    """The text of each block, global list and configuration of a source without comments, and what stands between
    them, spaces folded: two sources with the same pieces hold the same blocks in another order. A block is taken whole,
    with the methods and actions in it. None when the blocks and their ends do not pair up."""
    out, stack, at = [], [], 0
    for m in TOP_LEVEL_RE.finditer(text):
        kind = (m.group(2) or m.group(3)).upper()
        if stack and stack[0] == "CONFIGURATION" and not (m.group(1) and kind == "CONFIGURATION"):
            continue
        if not m.group(1):
            if kind == "VAR_GLOBAL" and stack:
                return None
            if not stack:
                out.append(text[at:m.start()])
                at = m.start()
            stack.append(kind)
        elif kind == "VAR" and (not stack or stack[-1] != "VAR_GLOBAL"):
            continue   # the end of a block's own section
        elif not stack or stack.pop() not in (kind, "VAR_GLOBAL" if kind == "VAR" else kind):
            return None
        elif not stack:
            out.append(text[at:m.end()])
            at = m.end()
    return None if stack else [p for p in (norm(p) for p in out + [text[at:]]) if p]


def add_not_read(res, old, new):
    """Files and objects that were not read on either side: listed, counted, and never reported as unchanged."""
    if not (old or new):
        return
    res["not_read"] = {"old": old, "new": new}
    res["summary"]["not_read"] = len(old) + len(new)
    for side, items in (("old", old), ("new", new)):
        for x in items:
            where = x["file"] if x["item"] in (None, x["file"]) else "%s: %s" % (x["file"], x["item"])
            res["not_compared"].insert(0, "Not read (%s version) %s: %s Any change in it is not shown."
                                       % (side, where, x["reason"]))


def write_drawings(res, drawings, svg_dir, labels):
    """One side-by-side SVG per changed graphical network, written into svg_dir only."""
    os.makedirs(svg_dir, exist_ok=True)
    by_routine = dict((c["routine"], c) for c in res["routines"]["changed"])
    written = []
    for routine, diffs in drawings:
        entry = by_routine.get(routine)
        for i, d in enumerate(diffs):
            o, n = d["_nets"]
            dr = d["_draw"]
            name = "diff_%s_%s.svg" % (gs.safe_name(routine), gs.safe_name((n or o).get("number")))
            svg = gs.side_by_side(o, n, routine, labels[0], labels[1], dr["old_hl"], dr["new_hl"], dr["old_ws"],
                                  dr["new_ws"], summary="Changes: %s." % gd.summary_line(d))
            path_ = os.path.join(svg_dir, name)
            with open(path_, "w", encoding="utf-8") as f:
                f.write(svg)
            written.append(path_)
            if entry is not None and i < len(entry.get("graph") or []):
                entry["graph"][i]["svg"] = path_
    res["drawings"] = written


def mark_safety_changes(res, old_objs, new_objs):
    """For safety items in both versions, say whether their content changed, from the text view's
    fingerprint only (the content itself is never read into the result)."""
    def fps(objs):
        out = {}
        for o in objs or []:
            if o.get("excluded"):
                out.setdefault(o.get("parent") or o["name"], []).append(o["fingerprint"])
        return out
    a, b = fps(old_objs), fps(new_objs)
    for s in res["safety"]:
        n = s["name"].split("/")[-1]
        if s["change"].startswith("present in both") and n in a and n in b:
            s["change"] = "changed (content not compared)" if sorted(a[n]) != sorted(b[n]) else "unchanged (content not compared)"


def scrub_roots(x, roots):
    """x with every root/ in its strings removed (root/exp/A.L5X -> exp/A.L5X), longest root first."""
    roots = sorted((os.path.join(r, "") for r in roots), key=len, reverse=True)
    if isinstance(x, mt.Own):
        return x    # Rungstone's own words hold no path
    if isinstance(x, mt.Said):    # the sentence stays a sentence, with its values scrubbed
        return mt.Said(x.form, *[scrub_roots(v, roots) for v in x.values])
    if isinstance(x, mt.Raw):
        return mt.Raw(scrub_roots(str(x), roots))
    if isinstance(x, str):
        for r in roots:
            x = x.replace(r, "")
            if os.sep != "/":
                x = x.replace(r.replace(os.sep, "/"), "")
        return x
    if isinstance(x, dict):
        return dict((scrub_roots(k, roots), scrub_roots(v, roots)) for k, v in x.items())
    if isinstance(x, list):
        return [scrub_roots(v, roots) for v in x]
    if isinstance(x, tuple):
        return tuple(scrub_roots(v, roots) for v in x)
    return x


EXCLUDE_HELP = ("leave files out: a path or glob inside the folders or the repository (docs, '*.bak', 'archive/*'; "
                "repeatable). The report names what it left out")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("old", nargs="?", help="older export: a file or a project folder")
    ap.add_argument("new", nargs="?", help="newer export: a file or a project folder")
    ap.add_argument("--git", nargs="+", metavar="REV", help="compare two git revisions (one: against the working tree)")
    ap.add_argument("--repo", default=".", help="repository for --git (default: current folder)")
    ap.add_argument("--path", action="append", default=[], help="with --git: only these folders or files")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB", help=EXCLUDE_HELP)
    ap.add_argument("--md")
    ap.add_argument("-o", "--out")
    ap.add_argument("--context", type=int, default=1)
    ap.add_argument("--svg-dir", help="write a side-by-side SVG redrawing of each changed graphical network here")
    ap.add_argument("--ladder-html", metavar="FILE", help="also write one self-contained page that draws every changed "
                                                          "ladder routine whole, before and after (ladder_page.py)")
    ap.add_argument("--allow-suspected", action="append", default=[])
    ap.add_argument("--acd-untested", action="store_true", help=ACD_HELP)
    a = ap.parse_args(argv)
    with acd_source.reading((a.old, a.new), a.acd_untested):
        return compare_and_write(ap, a)


ACD_HELP = ("experimental .ACD input: also read a file whose Studio 5000 version or controller this reader was not tested "
            "with; the report calls it untested. Safety content is refused all the same")


def compare_and_write(ap, a):
    keep = {} if a.ladder_html else None
    if keep is not None:
        import change_report   # here, not at the top: change_report imports this module
        import page_text
        change_report.outside_inputs(a.ladder_html, [a.repo] if a.git else [x for x in (a.old, a.new) if x], "--ladder-html")
        page_text.open_page(a.ladder_html)
    if a.git:
        if len(a.git) > 2 or a.old or a.new:
            ap.error("--git takes one or two revisions and no OLD/NEW files")
        rev_old, rev_new = a.git[0], (a.git[1] if len(a.git) > 1 else None)
        tmp = tempfile.mkdtemp(prefix="rungstone-diff-")
        try:
            consult = {}
            of, nf, cf, listing = git_sides(a.repo, rev_old, rev_new, a.path, tmp, consult=consult,
                                            exclude=a.exclude)
            res = run(of, nf, a.allow_suspected, a.context, cf, a.svg_dir, (rev_old, rev_new or "working tree"),
                      listing_only=True, keep=keep, consult=consult)
            add_git_safety(res, listing)
            res = scrub_roots(res, [os.path.join(r, side) for r in set((tmp, os.path.realpath(tmp)))
                                    for side in ("old", "new")])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        res["old"], res["new"], res["files"] = rev_old, rev_new or "working tree", listing
        old_name, new_name = rev_old, rev_new or "working tree"
    else:
        if not (a.old and a.new):
            ap.error("give OLD and NEW (files or folders), or --git REV [REV]")
        res = run_inputs(a.old, a.new, a.allow_suspected, a.context, a.svg_dir, a.exclude, keep)
        res["old"], res["new"] = a.old, a.new
        old_name, new_name = os.path.basename(a.old.rstrip("/\\")), os.path.basename(a.new.rstrip("/\\"))
    if a.md:
        os.makedirs(os.path.dirname(os.path.abspath(a.md)), exist_ok=True)
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(to_markdown(res, old_name, new_name))
    failed = None
    if keep is not None:
        failed = write_ladder_page(res, keep, a.ladder_html, old_name, new_name)
    text = json.dumps(res, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(json.dumps({"written": a.out, "md": a.md, "summary": res["summary"]}))
    else:
        print(text)
    return PAGE_FAILED if failed else None


PAGE_FAILED = 5    # the exit code when the ladder page could not be built or not be written (the comparison is still written in full)


def write_ladder_page(res, keep, path, old_name, new_name):
    """Write the ladder page and note it in res. A page that cannot be built, or would leave a rung out, is not
    written, and one may not be writable: the reason is returned (and printed), and the comparison stands as it is.
    An older page at PATH is gone by now (page_text.open_page)."""
    import ladder_page   # here, not at the top: it reads this module's result through review_change
    import page_text
    try:
        html, stats = ladder_page.page(res, keep, to_markdown(res, old_name, new_name), (old_name, new_name))
    except Exception as e:  # a bug in the page builder must not take the comparison down
        why = "the ladder page could not be built (%s: %s); no page was written; the comparison is complete" % (
            type(e).__name__, e)
        res["ladder_page"] = {"html": None, "error": why}
    else:
        why = page_text.write_page(path, html)
        res["ladder_page"] = {"html": None, "error": why, "built": True} if why else dict(stats, html=path)
    if why:
        sys.stderr.write("diff_exports: %s\n" % why)
    return why


if __name__ == "__main__":
    sys.exit(main())
