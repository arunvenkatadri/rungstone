"""
export_facts.py - what a SimaticML, PLCopen XML or I/O list input holds beside the logic, tags and types.

The readers of parse_project.py turn an export into logic, interfaces, tags and types. The rest of what a block, a
type or a signal row says is taken here, for a comparison only (parse_project.Ctx.facts): a block's number and other
properties, the types of call parameters and constants, whether a GRAPH transition has its condition, the columns of
an I/O list. diff_exports.py compares these one by one. Each part of a block also gets a fingerprint without layout,
ids and dates: when it differs and nothing reported covers that part, the part is named as not compared.
"""

import hashlib
import re

# attributes and elements that change when a project is saved or a drawing is tidied, and hold no logic. The execution
# order numbers and the start values are compared elsewhere (graph_diff.py, tag_data.py)
NOISE_ATTRS = {"ID", "UId", "Id", "Guid", "GUID", "ObjectId", "localId", "refLocalId", "executionOrderId", "width",
               "height", "creationDateTime", "modificationDateTime"}
NOISE_ELEMENTS = {"position", "relPosition", "DocumentInfo", "StartValue", "LineIds", "LineId", "ObjectProperties",
                  "scaling", "coordinateInfo"}
DATE_PROPERTY_RE = re.compile(r"(?:Date|Modified)$|^IsConsistent$")
READ_PROPERTIES = {"Interface", "Name", "Number", "ProgrammingLanguage", "InstanceOfName"}


def lname(el):
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def words(text):
    return " ".join((text or "").split())


def digest(*els):
    """A fingerprint of elements as written, without NOISE_ATTRS, NOISE_ELEMENTS, comments and spacing."""
    h = hashlib.sha256()
    todo = [e for e in reversed(els) if e is not None]
    while todo:   # a stack, not recursion: an export can nest deeply
        e = todo.pop()
        if isinstance(e, str):
            h.update(e.encode("utf-8", "surrogatepass"))
            continue
        n = lname(e)
        if not n or n in NOISE_ELEMENTS:
            continue
        attrs = " ".join("%s=%r" % (k.rsplit("}", 1)[-1], v) for k, v in sorted(e.attrib.items())
                         if k.rsplit("}", 1)[-1] not in NOISE_ATTRS)
        h.update(("<%s %s>%s" % (n, attrs, words(e.text))).encode("utf-8", "surrogatepass"))
        todo.append("</%s>" % n)
        for c in reversed(list(e)):
            if words(c.tail):
                todo.append(words(c.tail))
            todo.append(c)
    return h.hexdigest()[:16]


def child(el, name):
    return next((c for c in list(el) if lname(c) == name), None) if el is not None else None


def text(el):
    return words("".join(el.itertext())) if el is not None else None


def member_attributes(iface):
    """{variable of a SimaticML interface: {attribute: value}}: what a declaration says beside its name, type and
    start value (Remanence, the ExternalAccessible and SetPoint kind of attribute), for every variable."""
    out, todo = {}, [(c, "") for c in list(iface)] if iface is not None else []
    while todo:
        e, path = todo.pop()
        n = lname(e)
        if n == "Member":
            path = path + ("." if path else "") + (e.attrib.get("Name") or "?")
            out.setdefault(path, {}).update((k, v) for k, v in e.attrib.items() if k not in ("Name", "Datatype"))
        elif n.endswith("Attribute") and path in out:
            out[path][e.attrib.get("Name") or n] = text(e)
        if n not in NOISE_ELEMENTS:
            todo += [(c, path) for c in list(e)]
    return out


def simaticml_block(blk, title=None, comment=None):
    """{"values": {what: value}, "uses": {what: [value of each place]}, "parts": {part: fingerprint}} of a block."""
    al, objects = child(blk, "AttributeList"), child(blk, "ObjectList")
    values, uses, parts, rest, n = {}, {}, {}, [], 0
    for c in list(al) if al is not None else []:
        k = lname(c)
        if k == "Number":
            values["block number"] = text(c)
        elif k == "ProgrammingLanguage" and lname(blk).endswith("DB"):   # a block of code says it with its networks
            values["language"] = text(c)
        elif k == "InstanceOfName":
            values["instance of"] = text(c)
        elif k and k not in READ_PROPERTIES and not DATE_PROPERTY_RE.search(k):
            values["property %s" % k] = text(c)
    values["block title"], values["block comment"] = title, comment
    parts["interface"] = digest(child(al, "Interface"))
    for c in list(objects) if objects is not None else []:
        if lname(c) == "SW.Blocks.CompileUnit":
            n += 1
            parts["network %d" % n] = digest(c)
        elif lname(c) != "MultilingualText":
            rest.append(c)
    parts["other content"] = digest(*rest)
    for e in blk.iter():
        k = lname(e)
        if k == "Access":
            con = child(e, "Constant")
            typ, val = text(child(con, "ConstantType")), text(child(con, "ConstantValue"))
            if val:
                uses.setdefault("type of constant %s" % val, []).append(typ or "(none written)")
        elif k in ("CallInfo", "Instruction"):
            inst = child(e, "Instance")
            name = e.attrib.get("Name") or ".".join(c.attrib.get("Name") or "?" for c in inst.iter()
                                                    if lname(c) == "Component") if inst is not None or e.attrib.get("Name") \
                else "?"
            for p in list(e):
                if lname(p) == "Parameter":
                    said = " ".join(p.attrib[a] for a in ("Section", "Type") if p.attrib.get(a))
                    if said:
                        uses.setdefault("parameter %s of %s" % (p.attrib.get("Name"), name), []).append(said)
        elif k == "Transition":
            uses.setdefault("condition of transition %s" % (e.attrib.get("Name") or e.attrib.get("Number")), []).append(
                "missing" if e.attrib.get("IsMissing") == "true" else "present")
    return {"values": dict((k, v) for k, v in values.items() if v is not None), "uses": uses, "parts": parts,
            "members": member_attributes(child(al, "Interface"))}


def plcopen_pou(pou):
    """The parts of a PLCopen POU, as simaticml_block gives them."""
    named = ("interface", "body", "actions", "transitions")
    parts = dict((k, digest(child(pou, k))) for k in named)
    parts["vendor data and documentation"] = digest(*[c for c in list(pou) if lname(c) not in named])
    parts["type"] = pou.attrib.get("pouType") or ""
    return {"values": {}, "uses": {}, "parts": parts, "members": {}}


def changed_values(a, b):
    """{what: {"old", "new"}} for the values of two versions of a block that differ. A constant or parameter is
    compared where both versions use it: by the type at each use, or, when one version uses it more often, by the
    types it is used with."""
    out = {}
    for k in sorted(set(a["values"]).union(b["values"])):
        if a["values"].get(k) != b["values"].get(k):
            out[k] = {"old": a["values"].get(k), "new": b["values"].get(k)}
    for k in sorted(set(a["members"]) & set(b["members"])):
        x, y = a["members"][k], b["members"][k]
        for f in sorted(set(x).union(y)):
            if x.get(f) != y.get(f):
                out["%s of %s" % (f, k)] = {"old": x.get(f), "new": y.get(f)}
    for k in sorted(set(a["uses"]) & set(b["uses"])):
        x, y = a["uses"][k], b["uses"][k]
        same = sorted(x) == sorted(y) if len(x) == len(y) else set(x) == set(y)
        if not same:
            out[k] = {"old": ", ".join(sorted(set(x))), "new": ", ".join(sorted(set(y)))}
            if out[k]["old"] == out[k]["new"]:   # the same types, at other places
                out[k] = {"old": ", ".join(x), "new": ", ".join(y)}
    return out


def changed_parts(a, b):
    return sorted(k for k in set(a["parts"]).union(b["parts"]) if a["parts"].get(k) != b["parts"].get(k))


# --------------------------------------------------------------------------
# What a comparison does not show
# --------------------------------------------------------------------------

def under(names, name):
    """Whether one of names is name, or something in it (NAME.x, NAME/x, "NAME network 3", "NAME (its copy)")."""
    return any(x == name or str(x).startswith((name + ".", name + "/", name + " network ", name + " (")) for x in names if x)


class Shown(object):
    """What a comparison result (diff_exports.compare) reports, by the name of the block or type it is about."""

    def __init__(self, res):
        r, t = res["routines"], res["data_types"]
        self.entries = dict((c["routine"], c) for c in r["changed"])
        self.routines = set(c["routine"] for g in ("changed", "added", "removed") for c in r[g])
        self.declared = set(d["object"] for d in res["declarations"])
        self.scopes = set(x.get("scope") or "" for g in ("added", "removed", "changed") for x in res["tags"][g])
        self.types = set(x if isinstance(x, str) else x["name"] for g in ("added", "removed", "changed") for x in t[g])
        self.any = bool(self.routines or self.declared or self.scopes or self.types or res["tasks"])
        self.data = set(x for g in ("changed", "not_detailed", "running_only", "only_in_one")
                        for e in res["tag_data"].get(g) or [] for x in (e.get("name"), e.get("scope")) if x)
        self.safety = set(x["name"] for x in res["safety"] if not x["change"].startswith(("unchanged", "present")))

    def in_data(self, name):
        return any(name in x for x in self.data)

    def part(self, key, name, part):
        """Whether something reported covers this part of a block."""
        c = self.entries.get(key) or {}
        meta, others = c.get("meta") or {}, self.routines - {key}
        if part == "body" or part.startswith("network"):
            return bool(c.get("hunks") or c.get("graph") or c.get("graph_gaps") or "content_digest" in meta
                        or under(self.safety, name))
        if part == "interface":
            return bool(c.get("interface") or "extends" in meta or "implements" in meta or "db:" + name in self.scopes
                        or name in self.declared or any(str(x).startswith(name + " (") for x in self.declared)
                        or self.in_data(name))
        if part == "type":
            return "kind" in meta
        return under(others, name) or under(self.declared - {name}, name)

    def rest(self, what, name):
        """Whether something reported covers a data type or a tag table."""
        if what == "data type":
            return name in self.types or name in self.safety or name in self.declared or self.in_data(name or "?")
        if what == "tag table":
            return bool(self.scopes & {"tag table:%s" % name, "constant"})
        if what == "global variable list":
            return any(x.startswith("global") for x in self.scopes) or under(self.declared, name)
        # the part of a PLCopen export outside its blocks: lists, tasks, interfaces and what vendors add to it
        return name is None and what.startswith("the export") and self.any


def not_shown(res, old_projects, new_projects, old_routines, new_routines):
    """[(old file, new file, item, reason)] for each part of a block, data type, tag table or I/O list that differs
    between the versions while nothing in the result covers it: named, so that it never reads as "no differences"."""
    def file_name(pr):
        return pr.get("rel") or str(pr.get("file") or "").replace("\\", "/").rsplit("/", 1)[-1]
    shown, out = Shown(res), []
    files = dict((id(r), file_name(pr)) for pr in list(old_projects) + list(new_projects) for r in pr.get("routines") or [])
    for k in sorted(set(old_routines) & set(new_routines), key=str):
        a, b = old_routines[k], new_routines[k]
        fa, fb = a.get("_facts"), b.get("_facts")
        if not (fa and fb):
            continue
        left = [p for p in changed_parts(fa, fb) if not shown.part(k, b.get("name") or "", p)]
        said = changed_values(fa, fb)
        if any(w in fa["uses"] for w in said):
            # the type of a constant or a parameter is reported: it is what differs in the networks
            left = [p for p in left if not p.startswith("network")]
        if any(" of " in w and w.split(" of ", 1)[1] in fa["members"] for w in said):
            left = [p for p in left if p != "interface"]
        if left:
            out.append((files[id(a)], files[id(b)], k, "its %s differs between the versions in something Rungstone does "
                        "not compare." % ", ".join(left)))
    pairs = [(old_projects[0], new_projects[0])] if len(old_projects) == len(new_projects) == 1 else \
        [(a, b) for a in old_projects for b in new_projects if file_name(a) == file_name(b)]
    for a, b in pairs:
        ra, rb = a.get("_rest") or {}, b.get("_rest") or {}
        lists = any(w == "global variable list" and ra[w, n] != rb[w, n] for w, n in set(ra) & set(rb))
        for what, name in sorted(set(ra) & set(rb), key=str):
            if what.startswith("the export") and lists:
                continue   # the list that differs is named itself, or shown
            if ra[what, name] != rb[what, name] and not shown.rest(what, name):
                out.append((file_name(a), file_name(b), "%s %s" % (what, name) if name else what,
                            "it differs between the versions in something Rungstone does not compare."))
    return out
