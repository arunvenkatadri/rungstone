"""
l5x_parts.py - every part of a Rockwell export accounted for, so that a change Rungstone does not read is never
reported as "no differences".

Each element, attribute and piece of text in an .L5X export (and in the element tree the .L5K reader builds, see
l5k_source.py) is one of:

- read: a named reader compares it (SCHEMA below names the reader of each part). A part read as a whole by a reader
  that may not compare every detail of it (a rung's text, an ST line, an FBD or SFC sheet) is also fingerprinted, and
  when its fingerprint differs while that reader found no change in the routine, the part is reported;
- ignored, for the reason written in IGNORED (when and by whom the file was exported or the definition last edited),
  listed in docs/no-ai-mode.md;
- not read: everything else, by default. A part that is not read is fingerprinted (tag_data.fingerprint: exact, only
  what the format defines as insignificant is left out) and, when its fingerprint differs between the two versions,
  reported as "changed, not read by Rungstone" with its path in the file
  (Controller/Modules/Module[AI]/Communications/ConfigData). An element or attribute a future Logix version adds is
  not in SCHEMA, so it is "not read", never "ignored".

Safety-related parts (a part of a safety I/O module, a part whose element or attribute name says Safety, a
Class=Safety tag or task, a tag whose data is safety-rated, and every part of a possible GuardLogix .L5K) are reported
by path only, as safety items. Content excluded as safety-related (a safety program, routine, rung or AOI) is
compared by its own fingerprint in parse_project and is not walked here.
"""

import re

import tag_data as td
from _shared import mdtext as mt

R_TAG = "the tag comparison (diff_exports: data type, alias, usage, dimensions, constant, external access, description)"
R_DATA = "tag data (tag_data.py)"
R_DESC = "the description comparison"
R_ROUTINE = "the routine comparison (diff_exports)"
R_GRAPH = "the graphical routine comparison (graph_diff)"
R_TYPE = "the data type comparison (diff_exports: members, their data types and order)"
R_AOI = "the add-on instruction comparison (diff_exports.diff_aois)"
R_TASK = "the task comparison (diff_exports: type, rate, priority, class, programs)"

# Parts left out on purpose, with the reason (docs/no-ai-mode.md lists the same): when and by whom a file was
# exported or a definition last edited. They change on every export or save without the project changing.
IGNORED = {
    ("RSLogix5000Content", "ExportDate"): "when the file was exported",
    ("RSLogix5000Content", "ExportOptions"): "which forms the export was asked to write; data written in another "
                                             "form is compared as tag data, and a part left out is seen as gone",
    ("RSLogix5000Content", "Owner"): "the person and company the software is registered to",
    ("RSLogix5000Content", "TargetLastEdited"): "when the project was last edited",
    ("Controller", "LastModifiedDate"): "when the project was last edited",
    ("Controller", "ProjectCreationDate"): "when the project was created",
    ("AddOnInstructionDefinition", "CreatedDate"): "when the AOI was created",
    ("AddOnInstructionDefinition", "CreatedBy"): "who created the AOI",
    ("AddOnInstructionDefinition", "EditedDate"): "when the AOI was last edited",
    ("AddOnInstructionDefinition", "EditedBy"): "who last edited the AOI",
}


class Spec(object):
    """How one element is read. read: attributes a reader compares; key: the attribute naming it in a path (also
    compared, as its identity); kids: {child name: Spec}; whole: the reader that reads the whole subtree; check: the
    reader that reads the whole subtree and may not compare every detail (its fingerprint is checked against the
    routine's result); anchor: a reader reports this element being added or removed (checked against the reader's
    result like a check); many: the readers read every child of this name, not only the first (the readers take a
    container such as Tags or Description with kid(), which returns the first: a second one is not read).

    An attribute is read only under its exact name: a namespaced attribute ({uri}Name) is never the key or a read
    attribute, as the readers look attributes up by their plain name."""

    def __init__(self, read=(), key=None, kids=None, whole=None, check=None, anchor=False, many=False):
        self.read = set(read)
        self.key = key
        self.kids = kids or {}
        self.whole = whole
        self.check = check
        self.anchor = anchor
        self.many = many


def _schema():
    data = Spec(key="Format", whole=R_DATA, anchor=True, many=True)
    desc = Spec(check=R_DESC, anchor=True)
    tag = Spec(key="Name", read=("DataType", "AliasFor", "Usage", "Dimensions", "Constant", "ExternalAccess"), anchor=True,
               many=True, kids={"Description": desc, "Data": data})
    rung = Spec(key="Number", anchor=True, many=True, kids={"Text": Spec(check=R_ROUTINE, anchor=True),
                                                 "Comment": Spec(check=R_ROUTINE, anchor=True)})
    routine = Spec(key="Name", read=("Type",), anchor=True, many=True, kids={
        "RLLContent": Spec(anchor=True, kids={"Rung": rung}),
        "STContent": Spec(anchor=True, kids={"Line": Spec(key="Number", check=R_ROUTINE, anchor=True, many=True)}),
        "FBDContent": Spec(check=R_GRAPH, anchor=True),
        "SFCContent": Spec(check=R_GRAPH, anchor=True)})
    routines = Spec(anchor=True, kids={"Routine": routine})
    param = Spec(key="Name", read=("DataType", "Usage", "Required", "Visible", "ExternalAccess", "Dimensions", "Constant", "Radix"),
                 anchor=True, many=True, kids={"Description": desc, "DefaultData": data})
    local = Spec(key="Name", read=("DataType", "ExternalAccess", "Dimensions", "Radix"), anchor=True, many=True,
                 kids={"Description": desc, "DefaultData": data})
    aoi = Spec(key="Name", read=("Revision", "ExecutePrescan", "ExecutePostscan", "ExecuteEnableInFalse"), anchor=True,
               many=True, kids={
        "Description": desc, "Parameters": Spec(anchor=True, kids={"Parameter": param}),
        "LocalTags": Spec(anchor=True, kids={"LocalTag": local}), "Routines": routines})

    def member(el):
        if (el.attrib.get("Hidden") or "").lower() == "true":
            return Spec(key="Name", many=True)   # a hidden member is not compared: only its name identifies it
        return Spec(key="Name", read=("DataType", "Hidden"), anchor=True, many=True)
    dtype = Spec(key="Name", anchor=True, many=True, kids={"Members": Spec(anchor=True, kids={"Member": member})})
    task = Spec(key="Name", read=("Type", "Rate", "RateL5K", "Priority", "Class"), anchor=True, many=True, kids={
        "ScheduledPrograms": Spec(anchor=True, kids={"ScheduledProgram": Spec(key="Name", anchor=True, many=True)})})
    program = Spec(key="Name", many=True, kids={"Tags": Spec(anchor=True, kids={"Tag": tag}), "Routines": routines})
    holder = Spec(anchor=True, kids={"Data": data})   # a module's configuration, input or output tag
    module = Spec(key="Name", many=True, kids={"Communications": Spec(kids={
        "ConfigTag": holder,
        "Connections": Spec(kids={"Connection": Spec(key="Name", many=True, kids={"InputTag": holder, "OutputTag": holder})})})})
    controller = Spec(anchor=True, kids={
        "Tasks": Spec(anchor=True, kids={"Task": task}),
        "DataTypes": Spec(anchor=True, kids={"DataType": dtype}),
        "Modules": Spec(anchor=True, kids={"Module": module}),
        "AddOnInstructionDefinitions": Spec(anchor=True, kids={"AddOnInstructionDefinition": aoi}),
        "Tags": Spec(anchor=True, kids={"Tag": tag}),
        "Programs": Spec(anchor=True, kids={"Program": program})})
    return Spec(anchor=True, kids={"Controller": controller})


SCHEMA = _schema()
READERS = {"Data": R_DATA, "DefaultData": R_DATA, "Description": R_DESC, "Tag": R_TAG, "Routine": R_ROUTINE,
           "DataType": R_TYPE, "Member": R_TYPE, "AddOnInstructionDefinition": R_AOI, "Parameter": R_AOI,
           "LocalTag": R_AOI, "Task": R_TASK}
KEY_ATTRS = ("Name", "Operand", "Number", "Index", "ID", "Id")
SAFETY_WORD_RE = re.compile(r"safety", re.I)


def lname(el):
    return td.lname(el)


COVERED = "(covered)"   # owner of a part reported by other means (excluded safety content, the root)


def _keyed(el, spec, siblings, by_place=False):
    """The [key] of an element in a path: its key attribute (an element no reader reads: its name, number, operand,
    index or id), else its place among the siblings of the same name when there is more than one. by_place: only
    its place (a part no reader knows, under a safety-related part: its attributes are not shown)."""
    if by_place:
        return "[%d]" % siblings if siblings else "[1]" if spec is not None else ""
    for k in ((spec.key,) if spec.key else ()) if spec is not None else KEY_ATTRS:
        v = el.attrib.get(k)
        if v is not None:
            return "[%s]" % v
    return "[%d]" % siblings if siblings else ""


def walk(root, covered=None, safety_ids=None, summaries=None, safety_module_re=None):
    """The parts of one export: {"walked": {path: (anchor, parent path)}, "items": {key: (fingerprint, parent path,
    display path, kind, safety reason or None, module path or None)}, "checks": {display path: (fingerprint, owner,
    parent path, reader, safety reason or None, module path or None)}}. A check is a part a reader compares (a read
    attribute, a description, a rung's text): its exact fingerprint is kept too, and it is reported when it differs
    and the reader found no change in its owner (owner_key: a routine, tag, AOI, data type or task). covered: {id(element): reason} of content
    excluded as safety-related (compared by its own fingerprint); safety_ids: {id(element): reason} of tags whose data
    is safety-rated."""
    covered = covered or {}
    safety_ids = safety_ids or {}
    out = {"walked": {}, "items": {}, "checks": {}}
    walked, items, checks = out["walked"], out["items"], out["checks"]
    datakey = {}

    def safety_of(el, name):
        if id(el) in safety_ids:
            return safety_ids[id(el)]
        if SAFETY_WORD_RE.search(name):
            return "a part named %s" % name
        a = el.attrib
        if name == "Module" and ((safety_module_re is not None and safety_module_re.search(a.get("CatalogNumber") or ""))
                                 or (a.get("SafetyEnabled") or "").lower() == "true"):
            return "a part of safety I/O module %s" % (a.get("Name") or "(no name)")
        if (a.get("Class") or "") == "Safety":
            return "a Class=Safety %s" % name.lower()
        return None

    def add(key, fp, parent, display, kind, safety, module):
        items[key] = (fp, parent, display, kind, safety, module)

    def visit(el, spec, path, safety, module, program, owner):
        name = lname(el)
        for k, v in el.attrib.items():
            kn = k   # the exact name: a namespaced attribute ({uri}Name) is not the one the readers look up
            if kn == spec.key or (name, kn) in IGNORED:
                continue
            if kn in spec.read:
                # a reader compares it, perhaps in a folded form (a missing "false", "0" dimensions): kept exactly too
                checks["%s attribute %s" % (path, kn)] = (td.fingerprint_text(v), owner, path,
                                                          READERS.get(name, R_TAG), safety, module)
                continue
            add(path + "@" + kn, td.fingerprint_text(v), path, "%s attribute %s" % (path, kn), "attribute",
                safety or ("an attribute named %s" % kn if SAFETY_WORD_RE.search(kn) else None), module)
        kids = [c for c in el if isinstance(c.tag, str)]
        text = el.text or ""
        if text.strip():
            add(path + "#text", td.fingerprint_text(text), path, "%s text" % path, "text", safety, module)
        count, seen = {}, {}
        for c in kids:
            n = lname(c)
            count[n] = count.get(n, 0) + 1
        place = {}
        for c in kids:
            n = lname(c)
            place[n] = place.get(n, 0) + 1
            cs = spec.kids.get(n)
            if callable(cs):
                cs = cs(c)
            if cs is not None and not cs.many and place[n] > 1:
                cs = None   # a second container or description: the readers read the first only
            csafety = safety or safety_of(c, n)
            # under a safety-related part, a part no reader knows is named by its place, never by its own attributes
            # under a safety-related part, a part is never named by its own Name (a member of a safety type, a part no
            # reader knows): only by its place. Its own key is kept when it is not a name (a data form, a number).
            hide = bool(csafety) and (cs is None or (bool(safety) and cs.key == "Name"))
            seg = n + _keyed(c, cs, place[n] if count[n] > 1 else 0, by_place=hide)
            seen[seg] = seen.get(seg, 0) + 1
            if seen[seg] > 1:
                seg += "#%d" % seen[seg]   # the same name twice: kept apart, in file order
            cpath = path + "/" + seg if path else seg
            cmodule = module or (cpath if n == "Module" else None)
            tail = c.tail or ""
            if tail.strip():
                add(cpath + "#tail", td.fingerprint_text(tail), path, "%s (text after it)" % cpath, "text after an element",
                    csafety, cmodule)
            if id(c) in covered:
                walked[cpath] = (True, path, COVERED, csafety, cmodule)   # excluded: compared by its own fingerprint
                continue
            if cs is None:
                add(cpath, td.fingerprint(c, summaries), path, cpath, "element", csafety, cmodule)
                continue
            cprogram, cowner = program, owner
            cname = c.attrib.get("Name") or ""
            if n in ("Program",):
                cprogram = cname
            elif n == "AddOnInstructionDefinition":
                cprogram = "AOI:" + cname
                cowner = owner_key("aoi", cname)
            elif n == "Routine":
                cprogram = "%s/%s" % (program, cname) if program else cname
                cowner = owner_key("routine", cprogram)
            elif n == "Tag":
                cowner = owner_key("tag", "program:" + program if program else "controller", cname)
            elif n == "DataType":
                cowner = owner_key("type", cname)
            elif n == "Task":
                cowner = owner_key("task", cname)
            # the data of a tag, an AOI default or a module's configuration: tag data reports its change ("data:" owner),
            # which says nothing about the tag's other parts (its description, its attributes)
            if n == "Tag":
                datakey[cpath] = owner_key("data", "program:" + program if program else "controller", cname)
            elif n in ("Parameter", "LocalTag") and (program or "").startswith("AOI:"):
                datakey[cpath] = owner_key("data", "aoi:" + program[4:], cname)
            elif n == "ConfigTag" and module:
                datakey[cpath] = owner_key("data", "controller", module.rsplit("Module[", 1)[-1].rstrip("]") + ":C")
            elif n in ("Data", "DefaultData"):
                cowner = datakey.get(path)
            walked[cpath] = (cs.anchor, path, cowner, csafety, cmodule)
            if cs.whole:
                continue
            if cs.check:
                checks[cpath] = (td.fingerprint(c, summaries), cowner, path, cs.check, csafety, cmodule)
                continue
            visit(c, cs, cpath, csafety, cmodule, cprogram, cowner)

    rn = lname(root)
    walked[rn] = (True, "", COVERED, None, None)
    if rn != "RSLogix5000Content":
        add(rn, td.fingerprint(root, summaries), "", rn, "element", None, None)
        return out
    visit(root, SCHEMA, rn, None, None, None, None)
    return out


def owner_key(kind, *names):
    """What a reader reports a change in: ("routine", "Program/Routine"), ("tag", scope, name), ("aoi", name),
    ("type", name), ("task", name); compared without letter case, as Logix names are."""
    return "%s:%s" % (kind, ":".join(str(n) for n in names).lower())


def mark_all_safety(parts, reason):
    """Every part of an export is safety-related (a possible GuardLogix .L5K)."""
    for k, v in list(parts["items"].items()):
        parts["items"][k] = v[:4] + (v[4] or reason,) + v[5:]
    for k, v in list(parts["checks"].items()):
        parts["checks"][k] = v[:4] + (v[4] or reason,) + v[5:]


def short(path):
    """A path as reported: without the file's root element."""
    return path.split("/", 1)[1] if path.startswith("RSLogix5000Content/") else path


def compare(old_projects, new_projects, changed_routines, changed_owners=()):
    """{"changed": [...], "not_compared": [...]}: the parts that are not read (or read, with no difference found by
    their reader) and differ between the two versions. changed_routines: routine keys ("Program/Routine",
    "AOI:Name/Routine") the routine comparison found changed, added or removed; changed_owners: owner_key()s of the
    tags, AOIs, data types and tasks their readers found changed."""
    out = {"changed": [], "not_compared": []}

    def sides(projects):
        return [pr for pr in projects if str(pr.get("format") or "").startswith("rockwell") and "_parts" in pr]
    a, b = sides(old_projects), sides(new_projects)
    if not a or not b:
        return out

    def label(pr):
        return pr.get("rel") or (pr.get("file") or "").replace("\\", "/").rsplit("/", 1)[-1]
    pairs = []
    if len(a) == 1 and len(b) == 1:
        pairs = [(a[0], b[0], "")]
    else:
        bl = dict((label(pr), pr) for pr in b)
        for pr in a:
            if label(pr) in bl:
                pairs.append((pr, bl[label(pr)], label(pr)))
    changed = set()
    for k in changed_routines:
        k = re.sub(r" \[.*\]$", "", k).lower()
        changed.add(k)
        head, _, last = k.rpartition("/")
        # an SFC action or transition body is compared as a routine of its own: "Program/Routine.Step_action"
        changed.add((head + "/" if head else "") + last.split(".", 1)[0])
    changed = set(owner_key("routine", k) for k in changed).union(changed_owners)
    for pa, pb, lab in pairs:
        if pa.get("format") != pb.get("format"):
            out["not_compared"].append(
                "%s: the before and after versions are in different formats (%s and %s), so the parts of the export "
                "Rungstone does not read are not compared between them." % (lab or "the export", pa.get("format"),
                                                                           pb.get("format")))
            continue
        out["changed"] += compare_pair(pa["_parts"], pb["_parts"], changed, lab)
    out["changed"].sort(key=lambda x: (x.get("file") or "", td.natural(x["path"])))
    return out


def compare_pair(pa, pb, changed_routines, lab):
    wa, wb = pa["walked"], pb["walked"]
    res = []

    def both(path):
        return path == "" or (path in wa and path in wb)

    def entry(display, change, kind, safety, module, reader=None):
        e = {"path": short(display), "change": change, "part": kind}
        if safety:
            e["safety"] = safety
        if module:
            e["module"] = short(module)
        if reader:
            e["reader"] = reader
        if lab:
            e["file"] = lab
        res.append(e)
    # elements a reader reads, present in one version only: reported unless their reader reported a change there
    for side, here, there in (("before", wa, wb), ("after", wb, wa)):
        for path, (anchor, parent, owner, safety, module) in here.items():
            if path in there or not both(parent) or owner == COVERED:
                continue
            if not anchor:
                entry(path, "only in the %s version" % side, "element", safety, module)
            elif owner not in changed_routines:
                entry(path, "only in the %s version, and its reader reported no change there" % side,
                      "element read in part", safety, module)
    ia, ib = pa["items"], pb["items"]
    for k in sorted(set(ia).union(ib), key=td.natural):
        x, y = ia.get(k), ib.get(k)
        v = y or x
        if x and y:
            if x[0] != y[0]:
                entry(v[2], "changed", v[3], v[4], v[5])
        elif both(v[1]):
            entry(v[2], "only in the %s version" % ("after" if y else "before"), v[3], v[4], v[5])
    ca, cb = pa["checks"], pb["checks"]
    for k in sorted(set(ca).union(cb), key=td.natural):
        x, y = ca.get(k), cb.get(k)
        v = y or x
        if v[1] in changed_routines:
            continue   # the reader reports a change in this routine, tag, AOI, data type or task
        if x and y:
            if x[0] != y[0]:
                entry(k, "changed, and %s found no difference in what it compares" % v[3].split(" (")[0],
                      "content read in part", v[4], v[5], v[3])
        elif both(v[2]):
            entry(k, "only in the %s version" % ("after" if y else "before"), "content read in part", v[4], v[5], v[3])
    return res


GROUP_RE = re.compile(r"^(.*?\])(?:/|$| )")


def group_of(path):
    """The first named part of a path (Controller/Modules/Module[AI]), for one review question per thing."""
    m = GROUP_RE.match(path)
    return m.group(1) if m else path.split(" ", 1)[0]


def describe(e):
    """One line for an entry, every path a code span."""
    flags = []
    if e.get("safety"):
        flags.append("safety-related: %s" % e["safety"])
    if e.get("module") and not e.get("safety"):
        flags.append("module configuration or connection")
    return "%s%s (%s): %s%s" % ("%s: " % td.code(e["file"]) if e.get("file") else "", td.code(e["path"]), e["part"],
                               e["change"], "; %s" % "; ".join(flags) if flags else "")


def describe_md(e):
    """describe() for Markdown: file, path and the reader's words as code (_shared/mdtext.py)."""
    C = mt.code
    flags = []
    if e.get("safety"):
        flags.append("safety-related: %s" % C(e["safety"]))
    if e.get("module") and not e.get("safety"):
        flags.append("module configuration or connection")
    return "%s%s (%s): %s%s" % ("%s: " % C(e["file"]) if e.get("file") else "", C(e["path"]), C(e["part"]),
                               C(e["change"]), "; %s" % "; ".join(flags) if flags else "")


MD_CAP = 200


def markdown(sec, heading="##"):
    ch = sec.get("changed") or []
    if not ch:
        return []
    out = ["%s Changed, not read by Rungstone (%d part(s))" % (heading, len(ch)), "",
           "These parts of the export differ between the two versions, and Rungstone does not read them (or reads "
           "them without finding the difference), so what changed in them is not shown here. Open both versions in "
           "the vendor tool to see the change. Each path is the part's place in the file.", ""]
    out += ["- " + describe_md(e) for e in ch[:MD_CAP]]
    if len(ch) > MD_CAP:
        out.append("- and %d more (all are in the JSON output)" % (len(ch) - MD_CAP))
    return out + [""]


def safety_items(sec):
    """Safety items (diff_exports res["safety"]) for safety-related parts that changed: one per named thing (a
    module, a tag, the controller), by path only."""
    by = {}
    for e in sec.get("changed") or []:
        if e.get("safety"):
            g = (e.get("file") or "", group_of(e["path"]))
            by.setdefault(g, []).append(e)
    out = []
    for (f, g), es in sorted(by.items()):
        out.append({"name": td.safe_name(("%s: %s" % (f, g)) if f else g),
                    "change": "changed (not read by Rungstone: %d part(s), %s)" % (
                        len(es), ", ".join(td.code(e["path"][len(g):].lstrip("/ ") or e["path"]) for e in es[:4])
                        + (" and more" if len(es) > 4 else "")),
                    "reason": es[0]["safety"]})
    return out


def module_attention(sec):
    """Attention items: a module's configuration or connection changed in a part Rungstone does not read (one per
    module; safety-related ones are safety items)."""
    by = {}
    for e in sec.get("changed") or []:
        if e.get("module") and not e.get("safety"):
            by.setdefault(e["module"], []).append(e)
    out = []
    for m, es in sorted(by.items()):
        out.append({"where": "%s (module, not read by Rungstone)" % td.code(m), "why": (
            "Parts of module %s that Rungstone does not read changed: %s%s. They set how the module and its "
            "connection work (configuration, connection, keying, inhibit); compare them in the vendor tool." % (
                td.code(m), ", ".join(td.code(e["path"]) for e in es[:4]),
                " and %d more" % (len(es) - 4) if len(es) > 4 else ""))})
    return out
