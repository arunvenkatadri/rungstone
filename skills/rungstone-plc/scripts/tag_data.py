"""
tag_data.py - values held in Rockwell tag data (.L5X and .L5K exports), and what changed in them.

A Logix export keeps each tag's values next to its declaration: a timer's preset, a counter's preset, a setpoint, a
recipe array, a module's configuration. Changing one of them, and nothing else, changes what the machine does, so the
comparison must see it. Three layers, each safe on its own:

1. Fingerprint. Every form the export holds a tag's data in (<Data Format="L5K">, "Decorated", "String", "Message",
   "Alarm" ...; <DefaultData> of an AOI parameter or local tag; a module's configuration, input and output tags) gets a
   fingerprint of what is written there. When a form both versions hold differs, the tag's data changed. When nothing
   below explains that change, the report says "data changed, values not compared in detail": a change is never
   left out because its values could not be read.
2. Values. Decorated data (and the String form of a STRING tag) is read member by member: atomic values (BOOL, SINT,
   INT, DINT, LINT, REAL ...), TIMER, COUNTER and CONTROL members, strings, arrays, and members of UDT and AOI
   instances by path (Mixer_Timer.PRE 5000 -> 3000). Anything the reader does not know makes the whole tag fall back
   to layer 1: a value is never guessed.
3. Values that also change while the controller runs. An export taken from a running controller differs in
   accumulated values and status bits without anyone editing anything. Those changes are still reported, in their own
   group, and are not attention items unless a preset or configuration member of the same tag also changed. A value
   belongs to that group by what holds it, never by the tag's name:
   - the status and accumulator members of the built-in TIMER (ACC, EN, TT, DN), COUNTER (ACC, CU, CD, DN, OV, UN) and
     CONTROL (POS, EN, EU, DN, EM, ER, UL, IN, FD) structures and of FBD_TIMER and FBD_COUNTER (RUNNING_MEMBERS),
     wherever they are (a tag, a UDT member, an array);
   - EnableIn and EnableOut of an AOI instance, its Output parameters, its required Input parameters (the call copies
     the argument in on every scan) and the members the AOI's own logic writes;
   - a value the logic that was read writes (an OTE/OTL/OTU coil, a MOV destination, an ST assignment ...): the exact
     member, or a whole atomic tag or array; a whole structure written by an instruction (a TON's timer, a PID's
     block) does not put its other members in the group;
   - consumed tags (written by the producing controller) and the input and output tags of a module (the I/O image).
   Values written by an HMI or another controller, or by logic that was not read, cannot be told from edits and are
   reported as edits.

Safety-rated tag data (a Class=Safety tag, a tag of an excluded safety program, the defaults of an excluded safety
AOI) is never read: only its fingerprint is compared, to say that it changed.
"""

import hashlib
import os
import re

DATA_ELEMENTS = ("Data", "DefaultData")
# forms whose values the reader takes apart; every other form is fingerprinted only
VALUE_FORMATS = ("Decorated", "String")

# built-in structures: which members change while the controller runs (the rest are presets and configuration)
RUNNING_MEMBERS = {
    "TIMER": {"ACC", "EN", "TT", "DN"},
    "COUNTER": {"ACC", "CU", "CD", "DN", "OV", "UN"},
    "CONTROL": {"POS", "EN", "EU", "DN", "EM", "ER", "UL", "IN", "FD"},
    # the ST/FBD timer and counter blocks (TONR, TOFR, RTOR, CTUD): status and accumulator outputs
    "FBD_TIMER": {"ENABLEIN", "ENABLEOUT", "ACC", "EN", "TT", "DN", "STATUS", "INSTRUCTFAULT", "PRESETINV"},
    "FBD_COUNTER": {"ENABLEIN", "ENABLEOUT", "ACC", "CU", "CD", "DN", "OV", "UN"},
}
MEMBER_LABELS = {
    ("TIMER", "PRE"): "timer preset", ("TIMER", "ACC"): "timer accumulated time",
    ("COUNTER", "PRE"): "counter preset", ("COUNTER", "ACC"): "counter accumulated count",
    ("FBD_TIMER", "PRE"): "timer preset", ("FBD_TIMER", "ACC"): "timer accumulated time",
    ("FBD_COUNTER", "PRE"): "counter preset", ("FBD_COUNTER", "ACC"): "counter accumulated count",
    ("CONTROL", "LEN"): "control length", ("CONTROL", "POS"): "control position",
}
AOI_RUNNING = {"ENABLEIN", "ENABLEOUT"}

TIMER_INSTR = {"TON", "TOF", "RTO", "TONR", "TOFR", "RTOR"}
COUNTER_INSTR = {"CTU", "CTD", "CTUD"}
COMPARE_INSTR = {"EQU", "NEQ", "LES", "LEQ", "GRT", "GEQ", "LIM", "MEQ", "CMP"}
COIL_INSTR = {"OTE", "OTL", "OTU"}
ST_CALL_RE = re.compile(r"\b(TONR|TOFR|RTOR|CTUD)\s*\(\s*([A-Za-z_][\w.:\[\]]*)", re.I)
ST_COMPARE_RE = re.compile(r"<>|<=|>=|(?<![:<>])=|<|>")
MEMBER_CAP = 200      # member changes kept per tag in the JSON (the count is always given)
MD_MEMBER_CAP = 12    # and listed per tag in the Markdown


def lname(el):
    t = el.tag
    return t.split("}", 1)[1] if isinstance(t, str) and t.startswith("{") else t


def fingerprint(el):
    """sha256 (16 hex) of what an element holds: names, attributes and text, whitespace folded. Two exports that
    write the same data the same way get the same fingerprint; any edit to a value changes it."""
    h = hashlib.sha256()

    def walk(e):
        h.update(("<%s" % lname(e)).encode("utf-8"))
        for k in sorted(e.attrib):
            h.update((" %s=%s" % (k.split("}", 1)[-1], e.attrib[k])).encode("utf-8"))
        h.update((">" + " ".join((e.text or "").split())).encode("utf-8"))
        for c in list(e):
            walk(c)
        h.update(("</%s>" % lname(e)).encode("utf-8"))
    walk(el)
    return h.hexdigest()[:16]


class Unreadable(Exception):
    pass


def _value(el):
    v = el.attrib.get("Value")
    if v is not None:
        return v
    if el.text is not None and el.text.strip() != "" or (el.attrib.get("Radix") or "").upper() == "ASCII":
        return (el.text or "").strip()
    raise Unreadable("<%s Name=\"%s\"> has no value" % (lname(el), el.attrib.get("Name") or ""))


STRING_CHAR_RE = re.compile(r"\$[0-9A-Fa-f]{2}|\$.|.", re.S)


def _string_value(members):
    """The text of a LEN + DATA structure (STRING and string types), else None. A LEN that does not match the
    text's length is kept with it, so a change to either is seen."""
    if len(members) == 2 and [lname(m) for m in members] == ["DataValueMember", "DataValueMember"]:
        by = dict((m.attrib.get("Name"), m) for m in members)
        if set(by) == {"LEN", "DATA"} and (by["DATA"].attrib.get("Radix") or "").upper() == "ASCII":
            text = (by["DATA"].text or "").strip()
            if text.startswith("'") and text.endswith("'") and len(text) >= 2:
                text = text[1:-1]
            ln = by["LEN"].attrib.get("Value")
            if ln is None:
                raise Unreadable("a string with no LEN value")
            chars = len(STRING_CHAR_RE.findall(text))
            return "'%s'" % text if ln.strip() == str(chars) else "'%s' (LEN %s)" % (text, ln)
    return None


def _members(el, prefix, stype, out):
    kids = list(el)
    s = _string_value(kids)
    if s is not None:
        out[prefix] = (s, stype, None, None, None)
        return
    for c in kids:
        n, name = lname(c), c.attrib.get("Name")
        if not name:
            raise Unreadable("a member with no name in %s" % (stype or "a structure"))
        path = "%s.%s" % (prefix, name)
        if n == "DataValueMember":
            out[path] = (_value(c), c.attrib.get("DataType"), stype, name, c.attrib.get("Radix"))
        elif n == "StructureMember":
            _members(c, path, c.attrib.get("DataType"), out)
        elif n == "ArrayMember":
            _elements(c, path, c.attrib.get("DataType"), out)
        else:
            raise Unreadable("<%s> in %s" % (n, stype or "a structure"))


def _elements(el, prefix, etype, out):
    for c in el:
        if lname(c) != "Element" or not c.attrib.get("Index"):
            raise Unreadable("<%s> in an array" % lname(c))
        path = prefix + c.attrib["Index"].replace(" ", "")
        inner = list(c)
        if not inner:
            out[path] = (_value(c), etype, None, None, el.attrib.get("Radix"))
        elif len(inner) == 1 and lname(inner[0]) == "Structure":
            _members(inner[0], path, inner[0].attrib.get("DataType") or etype, out)
        else:
            raise Unreadable("an array element holding <%s>" % lname(inner[0]))


def read_values(data):
    """{member path: (value as written, data type, type of the structure it is a member of, member name, radix)} of
    one Decorated or String data element; raises Unreadable for anything the reader does not know."""
    fmt = data.attrib.get("Format")
    out = {}
    if fmt == "String":
        out[""] = ("'%s'" % (data.text or "").strip().strip("'"), "STRING", None, None, "ASCII")
        return out
    kids = list(data)
    if len(kids) != 1:
        raise Unreadable("Decorated data with %d top elements" % len(kids))
    top = kids[0]
    n = lname(top)
    if n == "DataValue":
        out[""] = (_value(top), top.attrib.get("DataType"), None, None, top.attrib.get("Radix"))
    elif n == "Structure":
        _members(top, "", top.attrib.get("DataType"), out)
    elif n == "Array":
        _elements(top, "", top.attrib.get("DataType"), out)
    else:
        raise Unreadable("<%s>" % n)
    return out


def summarize(data):
    """What one data element holds: its form, fingerprint and, for a form whose values are read, the values (or
    why they could not be read)."""
    fmt = data.attrib.get("Format") or "(no format)"
    s = {"format": fmt, "fp": fingerprint(data)}
    if fmt in VALUE_FORMATS:
        try:
            s["values"] = read_values(data)
        except Unreadable as e:
            s["unread"] = "the %s data holds %s, which the reader does not take apart" % (fmt, e)
    return s


def on_drop(summaries):
    """A safe_xml.parse_file on_drop callback that keeps the summary of each tag data element it drops."""
    def keep(el):
        if lname(el) in DATA_ELEMENTS:
            summaries[el] = summarize(el)
    return keep


def record(holder, summaries, name, scope, where, data_type=None, safety=None, running=None, tag_type=None):
    """The tag data record of one tag (or AOI default, or module tag), from the data elements directly under holder;
    None when it holds none. summaries: elements already summarised while streaming (their content is gone)."""
    forms = [c for c in holder if lname(c) in DATA_ELEMENTS]
    if not forms and where != "tag":
        return None   # a tag with no data is kept (with no forms), so data that appears or goes is seen
    rec = {"name": name, "scope": scope, "where": where, "data_type": data_type, "formats": {}}
    if tag_type:
        rec["tag_type"] = tag_type
    for d in forms:
        s = (summaries or {}).get(d) or summarize(d)
        fmt, n = s["format"], 1
        while fmt in rec["formats"]:   # the same form twice: each is compared, none hides the other
            n += 1
            fmt = "%s #%d" % (s["format"], n)
        rec["formats"][fmt] = s["fp"]
        if n > 1:
            continue
        if safety:
            continue   # safety-rated data: the fingerprint only, values are never kept
        if "values" in s and "values" not in rec and "unread" not in rec:
            rec["values"], rec["values_format"] = s["values"], s["format"]
        elif "unread" in s and "values" not in rec:
            rec["unread"] = s["unread"]
    if safety:
        rec["safety"] = safety
    if running:
        rec["running"] = running
    return rec


# ------------------------------------------------------------------ comparison

def _key(r):
    return "%s::%s" % (r["scope"], r["name"])


def side_index(projects):
    """{key: record} of one side; a key defined in two files of the side gets the file added, as diff_exports does."""
    files_of = {}
    for pr in projects:
        for r in pr.get("_tag_data") or []:
            files_of.setdefault(_key(r), set()).add(id(pr))
    out = {}
    for pr in projects:
        seen = {}
        for r in pr.get("_tag_data") or []:
            k = _key(r)
            if len(files_of[k]) > 1:
                k = "%s [%s]" % (k, pr.get("rel") or os.path.basename(pr.get("file") or ""))
            seen[k] = seen.get(k, 0) + 1
            if seen[k] > 1:   # the same name twice in one file (modules with no name): kept apart, in file order
                k = "%s #%d" % (k, seen[k])
            out[k] = r
    return out


def norm_path(p):
    """Tag.Member[3].X -> tag.member.x: array indexes dropped, lower case."""
    return re.sub(r"\[[^\]]*\]", "", p or "").lower()


def _local_tags(projects):
    """{program name lower: set of its tag names lower}, to resolve a name used in a program to its tag."""
    out = {}
    for pr in projects:
        for t in pr.get("tags") or []:
            sc = t.get("scope") or ""
            if sc.startswith("program:"):
                out.setdefault(sc[len("program:"):].lower(), set()).add((t.get("name") or "").lower())
    return out


def scan_logic(projects, dm, gm):
    """(uses, writes, aoi_writes) of the logic that was read in projects.
    uses: {(scope, tag lower): [(where, instruction or None, kinds)]}; writes: {(scope, tag lower): set of member
    paths written (normalized, "" for the whole tag)}; aoi_writes: {aoi name upper: set of member names upper its own
    logic writes}."""
    local = _local_tags(projects)
    aoi_params = {}
    for pr in projects:
        for a in pr.get("aois") or []:
            if a.get("name"):
                aoi_params[a["name"]] = a.get("parameters") or []
    aoi_names = set(n.upper() for n in aoi_params)
    known_types = set(n.upper() for pr in projects for n in
                      [d.get("name") for d in pr.get("data_types") or []] + list(aoi_params) if n)
    uses, writes, aoi_writes = {}, {}, {}

    def resolve(program, operand):
        base = re.split(r"[.\[]", operand.lstrip("#"), 1)[0].lower()
        if not base:
            return None, None
        if program and base in local.get(program.lower(), ()):
            return ("program:%s" % program).lower(), base
        return "controller", base

    def note(program, where, refs, kinds_of):
        if program and program.startswith("AOI:"):
            aoi = program[4:].upper()
            for t, acc, _ in refs:
                if acc == "write":
                    aoi_writes.setdefault(aoi, set()).add(re.split(r"[.\[]", t, 1)[0].upper())
            return
        for t, acc, instr in refs:
            scope, base = resolve(program, t)
            if not base:
                continue
            uses.setdefault((scope, base), []).append((where, instr, kinds_of(t, acc, instr)))
            if acc == "write":
                member = norm_path(t.lstrip("#"))[len(base):]
                writes.setdefault((scope, base), set()).add(member)

    for pr in projects:
        if not str(pr.get("format") or "").startswith("rockwell"):
            continue
        for r in pr.get("routines") or []:
            program = r.get("program")
            rid = "%s/%s" % (program, r.get("name")) if program else r.get("name")
            for x in r.get("rungs") or []:
                if x.get("withheld") or not (x.get("text") or "").strip():
                    continue
                try:
                    refs = dm.refs_from_ladder(x["text"], aoi_params)
                except Exception:   # a rung the reference reader cannot take apart: it gives no use
                    continue
                coil = any(i in COIL_INSTR for _, _, i in refs)

                def kinds(t, acc, instr, coil=coil):
                    k = set()
                    if instr in TIMER_INSTR:
                        k.add("timer")
                    if instr in COUNTER_INSTR:
                        k.add("counter")
                    if instr in COMPARE_INSTR:
                        k.add("comparison")
                    if instr in COIL_INSTR or (coil and acc == "read"):
                        k.add("output")
                    if (instr or "").upper() in aoi_names:
                        k.add("add-on instruction")
                    return k or {"other instruction"}
                note(program, "%s rung %s" % (rid, x.get("number")), refs, kinds)
            for x in r.get("lines") or []:
                text = x.get("text") or ""
                if not text.strip():
                    continue
                try:
                    refs = dm.refs_from_st(text, False, known_types)
                except Exception:
                    continue
                calls = dict((m.group(2).lower(), m.group(1).upper()) for m in ST_CALL_RE.finditer(text))
                compare = bool(ST_COMPARE_RE.search(text.replace(":=", "  ")))

                def kinds(t, acc, instr, calls=calls, compare=compare):
                    k = set()
                    c = calls.get(t.lower())
                    if c in TIMER_INSTR:
                        k.add("timer")
                    elif c in COUNTER_INSTR:
                        k.add("counter")
                    if compare and acc == "read":
                        k.add("comparison")
                    if acc == "write":
                        k.add("output")
                    return k or {"expression"}
                refs = [(t, acc, calls.get(t.lower()) or instr) for t, acc, instr in refs]
                note(program, "%s line %s" % (rid, x.get("number")), refs, kinds)
            graphs = [n["graph"] for n in r.get("networks") or [] if n.get("graph")]
            for n in r.get("networks") or []:
                if not n.get("graph"):
                    continue
                try:
                    lines = gm.describe_lines(graphs, n["graph"])
                except Exception:
                    continue
                refs = [(t["tag"], t["access"], None) for _, rs in lines for t in rs]
                note(program, "%s network %s" % (rid, n.get("number")), refs,
                     lambda t, acc, instr: {"graphical logic"})
    return uses, writes, aoi_writes


def aoi_running(projects, aoi_writes):
    """{AOI name upper: member names upper that change while the controller runs}."""
    out = {}
    for pr in projects:
        for a in pr.get("aois") or []:
            n = (a.get("name") or "").upper()
            s = out.setdefault(n, set(AOI_RUNNING))
            for p in a.get("parameters") or []:
                if p.get("usage") == "Output" or (p.get("usage") == "Input" and p.get("required")):
                    s.add((p.get("name") or "").upper())
            s.update(aoi_writes.get(n, ()))
    return out


def running_reason(rec, path, leaf, written, aois):
    """Why the value at path changes while the controller runs, or None (it is a preset, a setting or a start
    value)."""
    if rec.get("running"):
        return rec["running"]
    _, _, parent, member, _ = leaf
    p, m = (parent or "").upper(), (member or "").upper()
    if p in RUNNING_MEMBERS and m in RUNNING_MEMBERS[p]:
        return "%s is a status or accumulated value of the %s structure" % (member, parent)
    if p in aois and m in aois[p]:
        return "%s of an instance of %s is set by the instruction on each scan" % (member, parent)
    n = norm_path(path)
    for w in written:
        if w == n or (w.startswith(n + ".") and w[len(n) + 1:].isdigit()):
            return "written by logic that was read"
    return None


def describe(rec, path, leaf):
    _, dtype, parent, member, _ = leaf
    label = MEMBER_LABELS.get(((parent or "").upper(), (member or "").upper()))
    return label or (dtype or "")


def value_changes(a, b):
    out = []
    for p in list(a) + [p for p in b if p not in a]:
        va, vb = a.get(p), b.get(p)
        if (va and va[0]) != (vb and vb[0]):
            out.append((p, va, vb))
    return out


def natural(s):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", s)]


def use_text(u):
    where, instr, kinds = u
    return "%s (%s)" % (where, instr) if instr and instr not in ("expr", "assign", "call") else where


def compare(old_projects, new_projects, dm, gm):
    """The tag data section of a comparison, and the safety items its safety-rated data adds."""
    a, b = side_index(old_projects), side_index(new_projects)
    sec = {"changed": [], "not_detailed": [], "running_only": [], "only_in_one": [], "not_compared": []}
    safety = []
    for side, projects in (("old", old_projects), ("new", new_projects)):
        for pr in projects:
            if str(pr.get("format") or "").startswith("rockwell") and "_tag_data" not in pr:
                sec["not_compared"].append(
                    "In the %s version, %s: tag data was not read (a parse_project JSON or an input without it), so a "
                    "change to a tag value there is not shown." % (side, os.path.basename(str(pr.get("file") or "?"))))
    # tags added or removed are in the tag table; module tags and AOI defaults have no other place
    for side, here, there in (("old", a, b), ("new", b, a)):
        for k in sorted(here, key=str):
            r = here[k]
            if k not in there and r["where"] != "tag" and not r.get("safety"):
                sec["only_in_one"].append({"name": r["name"], "scope": r["scope"], "where": r["where"], "side": side})
    both = [k for k in a if k in b]
    if not any(a[k]["formats"] != b[k]["formats"] for k in both):
        return sec, safety
    new_uses, writes, aoi_w = scan_logic(new_projects, dm, gm)
    _, old_writes, old_aoi_w = scan_logic(old_projects, dm, gm)
    for k, v in old_writes.items():
        writes.setdefault(k, set()).update(v)
    for k, v in old_aoi_w.items():
        aoi_w.setdefault(k, set()).update(v)
    aois = aoi_running(list(old_projects) + list(new_projects), aoi_w)
    safety_changed = {}
    for k in sorted(both, key=str):
        ra, rb = a[k], b[k]
        fa, fb = ra["formats"], rb["formats"]
        if fa == fb:
            continue
        common = [f for f in fa if f in fb]
        differ = [f for f in common if fa[f] != fb[f]]
        if common and not differ:
            continue   # every form both versions hold is the same: one only adds a form the other leaves out
        if ra.get("safety") or rb.get("safety"):
            safety_changed.setdefault(rb["scope"], []).append(rb["name"])
            continue
        uk = (rb["scope"].lower(), rb["name"].lower())
        used = new_uses.get(uk) or []
        entry = {"name": rb["name"], "scope": rb["scope"], "where": rb["where"], "data_type": rb.get("data_type"),
                 "used_by": sorted(set(use_text(u) for u in used), key=natural)[:12],
                 "use_kinds": sorted(set(x for u in used for x in u[2]))}
        if rb.get("tag_type"):
            entry["tag_type"] = rb["tag_type"]
        if not fa or not fb:
            entry["why"] = ("only the %s version holds data for this tag (an export written without tag data, or a "
                            "tag that became or stopped being an alias, for example), so its values are not compared"
                            % ("after" if fb else "before"))
        elif not common:
            entry["why"] = ("the two versions hold this data in different forms (%s before, %s after), so it is not "
                            "compared value by value" % (", ".join(sorted(fa)) or "none", ", ".join(sorted(fb)) or "none"))
        elif ra.get("values") is not None and rb.get("values") is not None and \
                ra.get("values_format") == rb.get("values_format") and ra["values_format"] in differ:
            changes = value_changes(ra["values"], rb["values"])
            if not changes:
                entry["why"] = ("the %s data differs but every value read is the same (a detail the reader does "
                                "not report changed, such as the radix a value is shown in)" % ra["values_format"])
            else:
                written = writes.get(uk, set())
                edits, running = [], []
                for p, va, vb in changes:
                    leaf = vb or va
                    why = running_reason(rb, p, leaf, written, aois)
                    item = {"member": rb["name"] + p, "old": va[0] if va else None, "new": vb[0] if vb else None,
                            "what": describe(rb, p, leaf)}
                    if why:
                        item["why_running"] = why
                        running.append(item)
                    else:
                        edits.append(item)
                entry["edits"], entry["running"] = edits[:MEMBER_CAP], running[:MEMBER_CAP]
                entry["counts"] = {"edits": len(edits), "running": len(running)}
                (sec["changed"] if edits else sec["running_only"]).append(entry)
                continue
        else:
            unread = rb.get("unread") or ra.get("unread")
            entry["why"] = ("only the %s form of the data changed, and its values are not read" % ", ".join(differ)
                            if not unread else unread)
            if rb.get("values_format") and rb["values_format"] not in differ:
                entry["why"] = ("the %s data differs while the %s values read are the same" % (
                    ", ".join(differ), rb["values_format"]))
        entry["formats_changed"] = differ
        if rb.get("running"):
            entry["running_reason"] = rb["running"]
            sec["running_only"].append(entry)
        else:
            sec["not_detailed"].append(entry)
    for scope, names in sorted(safety_changed.items()):
        safety.append({"name": "Safety-rated tag data (%s)" % scope, "change": "changed (content not compared)",
                       "reason": "safety-rated tag data: %d tag(s) whose data differs; values are not read" % len(names)})
    return sec, safety


def attention(sec):
    """Attention items for tag data: an edited value (or data changed but not compared in detail) of a tag that logic
    which was read uses. Values that also change while the controller runs are not attention items on their own."""
    out = []
    for e in sec.get("changed", []) + sec.get("not_detailed", []):
        if e.get("where") == "module configuration tag":
            out.append({"where": "%s (module configuration)" % e["name"], "why": (
                "The configuration data of module tag `%s` changed (%s): it sets how the module reads or drives its "
                "signals (ranges, filters, alarms)." % (e["name"], ", ".join(
                    "`%s` %s -> %s" % (x["member"], fmt(x["old"]), fmt(x["new"])) for x in e["edits"][:4])
                    if e.get("edits") else e.get("why")))})
            continue
        if not e.get("used_by"):
            continue
        uses = "; ".join(e["used_by"][:4]) + (" and more" if len(e["used_by"]) > 4 else "")
        kinds = ", ".join(e.get("use_kinds") or [])
        if e.get("edits"):
            what = ", ".join("`%s` %s -> %s" % (x["member"], fmt(x["old"]), fmt(x["new"])) for x in e["edits"][:4])
            more = e["counts"]["edits"] - min(4, len(e["edits"]))
            why = ("Tag data changed: %s%s. Logic that was read uses this tag (%s: %s), so the new value can change "
                   "what that logic does." % (what, " and %d more" % more if more > 0 else "", kinds, uses))
        else:
            why = ("The data of tag `%s` changed and its values were not compared in detail (%s). Logic that was read "
                   "uses this tag (%s: %s): compare its values in the vendor tool." % (e["name"], e["why"], kinds, uses))
        out.append({"where": "%s %s (tag data)" % (e["scope"], e["name"]), "why": why})
    return out


def fmt(v):
    return "(none)" if v is None else str(v)


def counts(sec):
    return {"tag_data_changed": len(sec.get("changed", [])) + len(sec.get("not_detailed", []))
            + len(sec.get("only_in_one", [])),
            "tag_data_running_only": len(sec.get("running_only", []))}


def markdown(sec, cell=lambda s: s, heading="##"):
    """Markdown lines of the tag data section (empty when nothing changed)."""
    if not (sec.get("changed") or sec.get("not_detailed") or sec.get("running_only") or sec.get("only_in_one")):
        return []
    out = ["%s Tag data (values held in the export)" % heading, "",
           "Values written in the export's tag data, compared tag by tag. Values that also change while the "
           "controller runs are listed apart, below, so the edits stand out; how a value is put in that group is in "
           "docs/no-ai-mode.md.", ""]

    def used(e):
        return ("Used by: %s." % "; ".join(cell(u) for u in e["used_by"]) if e.get("used_by") else
                "Not used by any logic that was read.")

    def head(e):
        return "**%s** (%s%s)" % (cell(e["name"]), cell(e["scope"]), ", " + cell(e["data_type"]) if e.get("data_type") else "")

    def items(e, key, cap):
        lines = []
        for x in e[key][:cap]:
            lines.append("  - `%s`%s: %s -> %s%s" % (cell(x["member"]), " (%s)" % cell(x["what"]) if x.get("what") else "",
                                                    cell(fmt(x["old"])), cell(fmt(x["new"])),
                                                    "; %s" % cell(x["why_running"]) if key == "running" else ""))
        more = e["counts"][key] - len(e[key][:cap])
        if more > 0:
            lines.append("  - and %d more" % more)
        return lines
    if sec.get("changed"):
        out += ["Values changed:", ""]
        for e in sec["changed"]:
            out.append("- %s. %s" % (head(e), used(e)))
            out += items(e, "edits", MD_MEMBER_CAP)
            if e.get("running"):
                out.append("  - also changed, values that change while the controller runs:")
                out += ["  " + l for l in items(e, "running", MD_MEMBER_CAP)]
        out.append("")
    if sec.get("not_detailed"):
        out += ["Data changed, values not compared in detail:", ""]
        for e in sec["not_detailed"]:
            out.append("- %s: %s. %s" % (head(e), cell(e["why"]), used(e)))
        out.append("")
    if sec.get("running_only"):
        out += ["Values that also change while the controller runs (no preset or setting of these tags changed):", ""]
        for e in sec["running_only"]:
            if e.get("running"):
                out.append("- %s. %s" % (head(e), used(e)))
                out += items(e, "running", MD_MEMBER_CAP)
            else:
                out.append("- %s: data changed, values not compared in detail (%s); %s. %s" % (
                    head(e), cell(e["why"]), cell(e.get("running_reason") or ""), used(e)))
        out.append("")
    if sec.get("only_in_one"):
        out += ["Data in one version only (its values are not compared):", ""]
        out += ["- %s %s (%s): only in the %s version" % (cell(x["where"]), cell(x["name"]), cell(x["scope"]),
                                                          "before" if x["side"] == "old" else "after")
                for x in sec["only_in_one"]] + [""]
    return out
