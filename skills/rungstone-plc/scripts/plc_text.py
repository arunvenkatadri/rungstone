"""
plc_text.py - a stable, readable text view of a CODESYS or TwinCAT project file, for diffs.

TwinCAT stores each POU, GVL, DUT and task as XML (.TcPOU, .TcGVL, .TcDUT, .TcTTO) with GUIDs and
line-id tables that change on every save, and its system manager file (.tsproj, .xti) holds the
real-time tasks and the I/O mapping as XML. CODESYS projects are binary; their PLCopen XML export
holds the code. A plain line diff of any of these is mostly noise.

This prints one object after another in a fixed order: declarations and code as the engineer wrote
them, tasks and I/O links as one line each, and no GUIDs, line ids or timestamps. git uses it as a
"textconv" filter (git_setup.py writes the two settings) so that `git diff`, `git log -p` and pull
request tools that honour textconv show readable changes. diff_exports.py reads the same objects
to compare declarations line by line.

Safety-related objects (vendor-flagged or by name, as parse_project.py decides) are never printed:
their place shows a one-line notice and a fingerprint, so a change is visible without the content.

Reads the file as text only and never writes anything. Files it does not recognise are printed
unchanged, so a diff never fails because of this filter.

Usage:
  python3 plc_text.py FILE            print the text view
  python3 plc_text.py FILE --json     the objects as JSON
"""

import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import parse_project as pp  # noqa: E402
from _shared import safe_xml  # noqa: E402

TWINCAT_KINDS = {"POU": "POU", "GVL": "GVL", "DUT": "DUT", "Itf": "INTERFACE", "Task": "TASK"}
SECTION_NAMES = {"inputVars": "VAR_INPUT", "outputVars": "VAR_OUTPUT", "inOutVars": "VAR_IN_OUT",
                 "localVars": "VAR", "tempVars": "VAR_TEMP", "externalVars": "VAR_EXTERNAL",
                 "globalVars": "VAR_GLOBAL", "accessVars": "VAR_ACCESS"}
POU_TYPES = {"program": "PROGRAM", "functionBlock": "FUNCTION_BLOCK", "function": "FUNCTION"}


def clean(text):
    """Code text with line ends normalised and trailing blanks removed."""
    lines = [l.rstrip() for l in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    return lines


# a structured-text name: plain or #local, or (in Siemens SCL) a double-quoted global, block or DB name, with
# .member and [index] parts ("DB1".Motor, #inst.Q, "Recipe".items[3])
ST_NAME = r'(?:"[^"\n]*"|#?[A-Za-z_]\w*)(?:\.(?:"[^"\n]*"|#?[A-Za-z_]\w*)|\[[^\]\n]*\])*'


NOT_CODE_RE = re.compile(r"['\"{]|\(\*|/\*|//")   # what st_code_lines looks at closer
# a pragma that decides whether code is compiled: {IF defined (SIM)}, {ELSE}, {END_IF}, {define SIM}
CONDITIONAL_RE = re.compile(r"\{\s*\$?\s*(?:IFN?(?:DEF)?|ELSE?IF|ELSE|END_?IF|(?:UN)?DEF(?:INE)?)\b", re.I)
PRAGMA_LINES = 20        # a pragma that decides over code is looked for this far


def st_code_lines(lines, scl=False, strings=False):
    """Structured text or SCL lines with everything that is not code blanked: (* *) and /* */ comments across
    lines (nested, as CODESYS and TwinCAT allow), // comments, '...' literals ($ escapes kept inside), "..."
    literals in IEC structured text, and {...} pragmas or attributes. In SCL (scl=True) a double-quoted token
    is a name, not a string, and is kept. One string per input line, same count, so a caller can tokenise code
    knowing that no keyword it finds comes from a comment, a string or a pragma. strings=True keeps the literals, all
    written with single quotes, for a caller that reads them as one token, and the pragmas CONDITIONAL_RE finds, each as a
    whole in the line it starts on."""
    out, depth, close, ends = [], 0, None, (-1, 0)
    for at, line in enumerate(lines):
        if not depth and not (line and NOT_CODE_RE.search(line)):
            out.append(line or "")
            continue
        buf, i, n = [], 0, len(line or "")
        line = line or ""
        if at <= ends[0]:       # in a pragma of an earlier line
            i = ends[1] if at == ends[0] else n
        while i < n:
            if depth:
                if line.startswith(close, i):
                    depth -= 1
                    i += 2
                elif line.startswith("(*" if close == "*)" else "/*", i):
                    depth += 1
                    i += 2
                else:
                    i += 1
                buf.append(" ")
                continue
            two = line[i:i + 2]
            if two in ("(*", "/*"):
                depth, close = 1, "*)" if two == "(*" else "*/"
                buf.append("  ")
                i += 2
                continue
            if two == "//":
                break
            c = line[i]
            if c == '"' and scl:
                j = line.find('"', i + 1)
                j = n if j < 0 else j + 1
                buf.append(line[i:j])
                i = j
                continue
            if c in "'\"":
                j = i + 1
                while j < n and line[j] != c:
                    j += 2 if line[j] == "$" else 1
                if strings:
                    text = line[i + 1:j]
                    text = text if c == "'" else text.replace("'", "$'")
                    if (len(text) - len(text.rstrip("$"))) % 2:     # the end of the line, after a $
                        text += "$"
                    buf.append("'%s'" % text)
                else:
                    buf.append(" " * (min(j + 1, n) - i))
                i = j + 1
                continue
            if c == "{":
                j = line.find("}", i)
                if strings and CONDITIONAL_RE.match(line, i):
                    last = at if j >= 0 else next((k for k in range(at + 1, min(len(lines), at + PRAGMA_LINES))
                                                   if "}" in (lines[k] or "")), None)
                    if last is not None:
                        ends = (last, (lines[last] or "").index("}", i if last == at else 0) + 1)
                        text = line[i:ends[1]] if last == at else " ".join(
                            [line[i:]] + [x or "" for x in lines[at + 1:last]] + [lines[last][:ends[1]]])
                        buf.append("{%s}" % text[1:-1].replace("{", " "))
                        i = ends[1] if last == at else n
                        continue
                j = n if j < 0 else j + 1
                buf.append(" " * (j - i))
                i = j
                continue
            buf.append(c)
            i += 1
        out.append("".join(buf))
    return out


def obj(kind, name, declaration=None, body=None, language=None, parent=None):
    return {"kind": kind, "name": name, "parent": parent, "declaration": declaration or [], "body": body or [],
            "language": language}


# --------------------------------------------------------------------------
# TwinCAT .TcPOU / .TcGVL / .TcDUT / .TcIO / .TcTTO
# --------------------------------------------------------------------------

def tc_impl(el):
    impl = pp.kid(el, "Implementation")
    if impl is None or not len(impl):
        return None, []
    lang_el = list(impl)[0]
    lang = pp.lname(lang_el)
    if lang == "ST":
        return "ST", clean(pp.text_of(lang_el))
    return lang, ["(%s implementation: graphical, not shown as text; open it in the vendor tool or export as PLCopen XML to read it)" % lang,
                  "graphical content digest: %s (changes whenever the graphical content changes)" % pp.content_digest(impl)]


def tc_objects(root):
    out = []
    for o in list(root):
        kind = pp.lname(o)
        name = o.attrib.get("Name")
        if not name:
            continue
        if kind == "Task":
            t = pp.twincat_tto_task(o)
            out.append(obj("TASK", name, body=task_lines(t)))
            continue
        if kind not in TWINCAT_KINDS:
            out.append(obj(kind.upper(), name, body=[
                "(TwinCAT %s object: not read by Rungstone, not shown as text)" % kind,
                "content digest: %s (changes whenever the content changes)" % pp.content_digest(o)]))
            continue
        label = TWINCAT_KINDS.get(kind, kind.upper())
        lang, body = tc_impl(o)
        out.append(obj(label, name, clean(pp.text_of(pp.kid(o, "Declaration"))), body, lang))
        if label == "DUT":
            out[-1]["_el"] = o
        for sub in list(o):
            sk = pp.lname(sub)
            if sk in ("Method", "Action", "Transition"):
                slang, sbody = tc_impl(sub)
                out.append(obj(sk.upper(), "%s.%s" % (name, sub.attrib.get("Name")),
                               clean(pp.text_of(pp.kid(sub, "Declaration"))), sbody, slang, parent=name))
            elif sk == "Property":
                pname = "%s.%s" % (name, sub.attrib.get("Name"))
                out.append(obj("PROPERTY", pname, clean(pp.text_of(pp.kid(sub, "Declaration"))), parent=name))
                for acc in pp.kids(sub, "Get") + pp.kids(sub, "Set"):
                    alang, abody = tc_impl(acc)
                    out.append(obj("PROPERTY " + pp.lname(acc).upper(), "%s.%s" % (pname, pp.lname(acc)),
                                   clean(pp.text_of(pp.kid(acc, "Declaration"))), abody, alang, parent=name))
    return out


def task_lines(t):
    lines = []
    if t.get("interval"):
        lines.append("cycle time: %s" % t["interval"])
    if t.get("priority") is not None:
        lines.append("priority: %s" % t["priority"])
    for p in t.get("programs") or []:
        lines.append("calls: %s" % p)
    return lines


def plcproj_objects(path_, root):
    """A TwinCAT .plcproj as the files it lists (with Rungstone's read status) and its libraries."""
    pr = pp.parse_plcproj(path_, root, pp.Ctx(listing_only=True))
    pl = pr.get("project_listing") or {}
    name = pl.get("name") or os.path.splitext(os.path.basename(path_))[0]
    out = [obj("PROJECT FILES", name, body=["%s (%s)" % (f["path"], f.get("status")) for f in
                                             sorted(pl.get("files") or [], key=lambda f: f["path"].lower())])]
    libs = ["%s: %s%s" % (x["name"], x.get("resolution") or "-",
                          "; set to %s" % x["resolution_set"] if x.get("resolution_set") else "")
            for x in sorted(pl.get("libraries") or [], key=lambda x: x["name"].lower())]
    if libs:
        out.append(obj("LIBRARIES", name, body=libs))
    return out


def system_objects(path_, root):
    pr = pp.parse_twincat_system(path_, root, pp.Ctx())
    out = [obj("TASK", t["name"], body=task_lines(t)) for t in pr["tasks"]]
    links = sorted(pr["io_links"], key=lambda l: (l.get("plc") or "", l.get("device") or ""))
    if links:
        body = ["%s (%s) <-> %s" % (l.get("plc"), l.get("image") or l.get("direction") or "?", l.get("device"))
                for l in links]
        out.append(obj("I/O MAPPING", os.path.splitext(os.path.basename(path_))[0], body=body))
    return out


# --------------------------------------------------------------------------
# PLCopen XML (CODESYS, TwinCAT and others)
# --------------------------------------------------------------------------

def po_init(v):
    iv = pp.kid(v, "initialValue")
    if iv is None:
        return None
    sv = pp.kid(iv, "simpleValue")
    if sv is not None:
        return sv.attrib.get("value")
    return "(structured initial value)"


def po_decl_line(v):
    line = "%s%s : %s" % (v.attrib.get("name"), " AT " + v.attrib["address"] if v.attrib.get("address") else "",
                          pp.po_type(v) or "?")
    init = po_init(v)
    if init is not None:
        line += " := %s" % init
    line += ";"
    doc = pp.po_doc(v)
    if doc:
        line += " // " + " ".join(doc.split())
    return line


def po_section(sec, label):
    qual = [q for q in ("constant", "retain", "persistent") if sec.attrib.get(q) == "true"]
    lines = [" ".join([label] + [q.upper() for q in qual])]
    lines += ["    " + po_decl_line(v) for v in pp.kids(sec, "variable")]
    lines.append("END_VAR")
    return lines


def po_interface(iface):
    lines = []
    if iface is None:
        return lines
    rt = pp.kid(iface, "returnType")
    if rt is not None and len(rt):
        lines.append("RETURN : %s" % pp.po_type_from(rt))
    for sec in list(iface):
        label = SECTION_NAMES.get(pp.lname(sec))
        if label:
            lines += po_section(sec, label)
    return lines


def po_body_lines(body):
    lang, content = pp.po_body(body)
    if lang in ("ST", "IL"):
        return lang, [x["text"] for x in content or []]
    lines = ["network %s: %s" % (n.get("number"), " ".join((n.get("text") or "").split())) for n in content or []]
    if body is not None and len(body):
        # the network summaries leave out layout and some connections: the digest catches every change
        lines.append("graphical content digest: %s (changes whenever the graphical content changes)" % pp.content_digest(body))
    return lang, lines


def po_header(name, ptype, meta):
    h = "%s %s" % (POU_TYPES.get(ptype, ptype or "POU"), name)
    if meta.get("extends"):
        h += " EXTENDS " + ", ".join(meta["extends"])
    if meta.get("implements"):
        h += " IMPLEMENTS " + ", ".join(meta["implements"])
    return h


def plcopen_objects(root):
    out = []
    for dt in pp.descendants(root, "dataType"):
        bt = pp.kid(dt, "baseType")
        inner = list(bt)[0] if bt is not None and len(bt) else None
        kind = pp.lname(inner) if inner is not None else "alias"
        lines = ["TYPE %s :" % dt.attrib.get("name")]
        if kind in ("struct", "union"):
            lines.append(kind.upper())
            lines += ["    " + po_decl_line(v) for v in pp.kids(inner, "variable")]
            lines.append("END_" + kind.upper())
        elif kind == "enum":
            vals = pp.descendants(inner, "value")
            lines.append("(" + ", ".join("%s%s" % (v.attrib.get("name"), " := " + v.attrib["value"] if v.attrib.get("value") else "")
                                         for v in vals) + ")")
        else:
            lines.append(pp.po_type_from(bt) or kind)
        lines.append("END_TYPE")
        out.append(obj("DUT", dt.attrib.get("name"), lines))
        out[-1]["_el"] = dt
        out[-1]["_owner"] = id(dt)
    for pou in pp.descendants(root, "pou"):
        name = pou.attrib.get("name")
        iface = pp.kid(pou, "interface")
        meta = pp.po_codesys_meta(pou, iface)
        lang, body = po_body_lines(pp.kid(pou, "body"))
        out.append(obj("POU", name, [po_header(name, pou.attrib.get("pouType"), meta)] + po_interface(iface), body, lang))
        out[-1]["_owner"] = id(pou)
        for prop in pp.descendants(pou, "Property"):
            pname = "%s.%s" % (name, prop.attrib.get("name"))
            out.append(obj("PROPERTY", pname, ["PROPERTY %s" % pname] + po_interface(pp.kid(prop, "interface")), parent=name))
            for acc_name in ("GetAccessor", "SetAccessor"):
                acc = pp.kid(prop, acc_name)
                if acc is None:
                    continue
                alang, abody = po_body_lines(pp.kid(acc, "body"))
                out.append(obj("PROPERTY " + acc_name[:3].upper(), "%s.%s.%s" % (name, prop.attrib.get("name"), acc_name[:3]),
                               po_interface(pp.kid(acc, "interface")), abody, alang, parent=name))
        for sub_name in ("action", "transition", "Method", "method"):
            for sub in pp.descendants(pou, sub_name):
                if sub.attrib.get("name") is None or pp.kid(sub, "body") is None:
                    continue
                slang, sbody = po_body_lines(pp.kid(sub, "body"))
                out.append(obj(sub_name.upper(), "%s.%s" % (name, sub.attrib.get("name")),
                               po_interface(pp.kid(sub, "interface")), sbody, slang, parent=name))
    places, full = pp.po_global_containers(root), pp.po_global_places(root)
    for gv in pp.descendants(root, "globalVars"):
        out.append(obj("GVL", places.get(id(gv)) or "(global)", po_section(gv, "VAR_GLOBAL")))
        out[-1]["_owner"] = id(gv)
        if full.get(id(gv)) and full[id(gv)] != places.get(id(gv)):
            out[-1]["place"] = full[id(gv)]   # its identity across versions (parse_project.po_global_places)
    for task in pp.descendants(root, "task"):
        t = {"interval": task.attrib.get("interval"), "priority": task.attrib.get("priority"),
             "programs": [pi.attrib.get("typeName") for pi in pp.descendants(task, "pouInstance")]}
        out.append(obj("TASK", task.attrib.get("name"), body=task_lines(t)))
    add_plain_copies(root, out)
    return out


def add_plain_copies(root, objs):
    """Each object gets "plain", [(name, lines)]: the plain-text copies of declarations a CODESYS export holds in it
    (diff_exports compares them; no view prints them). A copy in a named part of an object (a method, a property) is
    named with it. One outside every object goes to the first object that is not withheld (objects())."""
    owners = dict((o.pop("_owner"), o) for o in objs if "_owner" in o)
    left = []

    def walk(el, owner, names):
        if id(el) in owners:
            owner = owners[id(el)]
            names = [owner["name"] or ""]
        elif el.attrib.get("name") and pp.lname(el) != "data":
            names = names + [el.attrib["name"]]
        elif pp.lname(el) in ("GetAccessor", "SetAccessor"):
            names = names + [pp.lname(el)[:3]]
        for text in pp.po_plain_text(el):
            (owner.setdefault("plain", []) if owner is not None else left).append((".".join(names), clean(text)))
        for c in el:
            if isinstance(c.tag, str):
                walk(c, owner, names)
    walk(root, None, [])
    if left and objs:
        objs[0]["_loose_plain"] = left


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------

def object_id(el):
    """The object GUID an XML element carries (a TwinCAT Id attribute, a PLCopen ObjectId or globalId), or None."""
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        if pp.lname(e) == "ObjectId" and (e.text or "").strip():
            return e.text.strip()
        for k, v in e.attrib.items():
            if k.split("}")[-1].lower() in ("id", "objectid", "globalid", "guid") and len(v.strip("{} ")) >= 16:
                return v
    return None


def fingerprint(o):
    """The fingerprint of an excluded object. A data type read from XML (a TwinCAT DUT, a PLCopen dataType) is
    fingerprinted from its whole element exactly, so every change in it shows; the element's object GUID, which
    this view never prints, is part of it, so a printed fingerprint cannot be matched against a guessed definition.
    An element without an object id (a PLCopen export written without them) is keyed with the run's key instead
    (pp.keyed), and so is the data type of a text file: such a value compares only within one run and is never
    printed (o["fingerprint_run"]; render)."""
    el = o.get("_el")
    if el is not None and object_id(el):
        return hashlib.sha256(pp._exact_fp(el).encode("utf-8")).hexdigest()[:16]
    if el is not None or o.get("kind") == "DUT":
        o["fingerprint_run"] = True
        return pp.keyed(el if el is not None else "\n".join(o["declaration"] + o["body"]))
    h = hashlib.sha256("\n".join(o["declaration"] + o["body"]).encode("utf-8")).hexdigest()
    return h[:16]


def _done(objs):
    for o in objs:
        o.pop("_el", None)
    return objs


def objects(path_, ctx=None):
    """Return (format, objects) for a file, or (None, None) if it is not a format this view handles.

    Safety-related objects keep their kind and name, lose their content, and carry `excluded`
    (the reason) and `fingerprint` (changes whenever the content changes)."""
    text = pp.read_text(path_)
    if not text.lstrip().startswith("<"):
        return None, None
    try:
        root = safe_xml.fromstring(text)
    except Exception:  # unreadable or refused XML: the caller shows the file unchanged
        return None, None
    rn = pp.lname(root)
    if rn == "TcPlcObject":
        fmt, objs = "beckhoff-twincat", tc_objects(root)
    elif rn in ("TcSmProject", "TcSmItem"):
        fmt, objs = "beckhoff-twincat-system", system_objects(path_, root)
    elif rn == "Project" and path_.lower().endswith(".plcproj"):
        return "beckhoff-twincat-plcproj", plcproj_objects(path_, root)   # no code, so nothing to withhold
    elif rn == "project" and "plcopen" in (root.tag + text[:500]).lower():
        fmt, objs = "plcopen-xml", plcopen_objects(root)
    else:
        return None, None
    parsed = pp.parse_file(path_, ctx or pp.Ctx())
    excluded = {}
    for e in parsed.get("excluded_safety", []):
        excluded[(e.get("name") or "").split("/")[-1]] = e.get("reason") or "safety-related"
    for o in objs:
        reason = excluded.get(o["parent"] or o["name"])
        if reason:
            o["fingerprint"] = fingerprint(o)
            o["excluded"] = reason
            o["declaration"], o["body"] = [], []
            o.pop("plain", None)
    loose = [x for o in objs for x in o.pop("_loose_plain", [])]
    keep = next((o for o in objs if not o.get("excluded")), None)
    if loose and keep is not None:
        keep.setdefault("plain", []).extend(loose)
    return fmt, _done(objs)


TEXT_KINDS = {"PROGRAM": "POU", "FUNCTION_BLOCK": "POU", "FUNCTION": "POU", "ORGANIZATION_BLOCK": "POU",
              "TYPE": "DUT", "DATA_BLOCK": "DB", "INTERFACE": "INTERFACE", "METHOD": "METHOD", "ACTION": "ACTION",
              "PROPERTY": "PROPERTY", "CONFIGURATION": "CONFIGURATION"}
TEXT_START_RE = re.compile(r'^\s*(FUNCTION_BLOCK|FUNCTION|ORGANIZATION_BLOCK|DATA_BLOCK|TYPE|PROGRAM|INTERFACE|METHOD|'
                           r'ACTION|PROPERTY|CONFIGURATION)\b\s*(?:(?:ABSTRACT|FINAL|PUBLIC|PRIVATE|PROTECTED|INTERNAL)\s+)*'
                           r'("[^"]+"|[A-Za-z_][\w.]*)?', re.I)
TEXT_VAR_RE = re.compile(r"^\s*VAR(?:_[A-Z_]+)?\b", re.I)
TEXT_VAR_WORD_RE = re.compile(r"\b(?:END_VAR|VAR(?:_(?:INPUT|OUTPUT|IN_OUT|TEMP|GLOBAL|EXTERNAL|STAT|INST|CONFIG|ACCESS))?)\b", re.I)
TEXT_BEGIN_RE = re.compile(r"^\s*BEGIN\b", re.I)
TEXT_PRAGMA_LINE_RE = re.compile(r"^\s*\{[^{}]*\}\s*$")


def var_open(code, was):
    """Whether a VAR section is open after a line (its code only, see mask_code), given whether one was before it."""
    words = TEXT_VAR_WORD_RE.findall(code) if was or TEXT_VAR_RE.search(code) else []
    return words[-1].upper() != "END_VAR" if words else was


def text_objects(path_, ctx=None):
    """Objects of an IEC 61131-3 ST, SCL or STEP 7 STL source file, in the same shape as objects(): per POU, type, DB,
    configuration and global variable block, its declaration lines (header, VAR ... END_VAR sections with
    initial values, CONSTANT and RETAIN; a TYPE or CONFIGURATION entirely; a DATA_BLOCK's start values) and
    its code. Returns None for files that are not ST, SCL or STL source. Safety-related blocks lose their content
    and keep a fingerprint, as in objects()."""
    text = pp.read_text(path_)
    if text.lstrip().startswith("<"):
        return None
    parsed = pp.parse_file(path_, ctx or pp.Ctx())
    if parsed.get("format") not in ("iec-st", "siemens-scl", "siemens-stl"):
        return None
    if parsed.get("format") == "siemens-stl":   # FUNCTION_BLOCK FB 12 is block FB12, as parse_project names it
        text = pp.STL_BLOCK_NO_RE.sub(lambda m: m.group(1) + m.group(2).upper() + m.group(3), text)
    objs, stack, globals_n = [], [], 0
    in_var = False
    lead = []   # {attribute ...} lines between two blocks belong to the block below (parse_project's gap rule)
    lines = clean(text)
    # keywords are looked for in the code alone: not in a comment, a string, a pragma or a "quoted name"
    codes = pp.mask_code("\n".join(lines), names=True).split("\n")
    for line, code in zip(lines, codes):
        m = TEXT_START_RE.match(line) if TEXT_START_RE.match(code) else None
        if not stack and not in_var and not m and (TEXT_PRAGMA_LINE_RE.match(line) or not line.strip()):
            if line.strip():
                lead.append(line)
            continue
        lead, held = [], lead
        if m and not in_var:
            if stack and stack[-1].get("_head"):   # a parent with no VAR section or BEGIN: its lines were code
                stack[-1]["body"] += stack[-1]["_head"]
                stack[-1]["_head"] = None
            kw = m.group(1).upper()
            name = (m.group(2) or kw).strip('"')
            parent = stack[-1]["name"] if stack else None
            o = obj(TEXT_KINDS[kw], "%s.%s" % (parent, name) if parent and kw in ("METHOD", "ACTION", "PROPERTY")
                    else name, parent=parent if kw in ("METHOD", "ACTION", "PROPERTY") else None)
            o["_end"] = re.compile(r"\bEND_%s\b" % kw, re.I)
            o["_all_decl"] = kw in ("TYPE", "CONFIGURATION", "DATA_BLOCK")
            # lines between the header and the first VAR section or BEGIN (SCL attributes, TITLE, VERSION,
            # AUTHOR, attribute pragmas) are declaration; held until that VAR or BEGIN shows they are not code
            o["_head"] = None if o["_all_decl"] else []
            o["declaration"] += (held if not stack else []) + [line]
            objs.append(o)
            if o["_end"].search(code):   # the whole block on its header's line
                o["_head"] = None
                continue
            stack.append(o)
            if not o["_all_decl"] and re.search(r"\bVAR", code[m.end():], re.I):   # its first section starts there
                in_var, o["_head"] = var_open(code, True), None
            continue
        if not stack:
            # global variable blocks outside any POU
            if TEXT_VAR_RE.match(code):
                globals_n += 1
                stem = os.path.splitext(os.path.basename(path_))[0]
                o = obj("GVL", stem if globals_n == 1 else "%s (%d)" % (stem, globals_n))
                o["_all_decl"] = True
                o["declaration"].append(line)
                objs.append(o)
                in_var = var_open(code, True)
                if in_var:
                    stack.append(o)
            continue
        cur = stack[-1]
        if cur["kind"] == "GVL":
            cur["declaration"].append(line)
            in_var = var_open(code, True)
            if not in_var:
                stack.pop()
            continue
        end = cur["_end"].search(code) if not in_var else None
        if end:
            if cur.get("_head"):   # no VAR section or BEGIN: those lines were code
                cur["body"] += cur["_head"]
            cur["_head"] = None
            # code before the END_ keyword on its line is code
            cur["body" if code[:end.start()].strip() and not cur["_all_decl"] else "declaration"].append(line)
            stack.pop()
            continue
        if cur["_all_decl"]:
            cur["declaration"].append(line)
            continue
        if cur.get("_head") is not None and not in_var:
            if TEXT_VAR_RE.match(code) or TEXT_BEGIN_RE.match(code):
                cur["declaration"] += [ln for ln in cur["_head"] if ln.strip()]
                cur["_head"] = None
            else:
                cur["_head"].append(line)
                continue
        if in_var or TEXT_VAR_RE.match(code):
            cur["declaration"].append(line)
            in_var = var_open(code, True)
            continue
        cur["body"].append(line)
    # a TYPE block declaring several types gives one object per type, as parse_project lists them
    split = []
    for o in objs:
        parts = pp.split_type_block("\n".join(o["declaration"])) if o["kind"] == "DUT" else None
        for n, t in parts or []:
            split.append(dict(o, name=n.strip('"'), declaration=[ln.rstrip() for ln in t.splitlines() if ln.strip()]))
        if not parts:
            if o["kind"] == "DUT" and o["name"].upper() == "TYPE":   # TYPE on its own line: name it after its type
                m = re.search(r"\bTYPE\b", pp.mask_code("\n".join(o["declaration"])), re.I)
                d = m and pp.TYPE_DECL_START_RE.match("\n".join(o["declaration"]), m.end())
                if d:
                    o = dict(o, name=d.group(1).strip('"'))
            split.append(o)
    objs = split
    excluded = {}
    for e in parsed.get("excluded_safety", []):
        excluded[(e.get("name") or "").split("/")[-1]] = e.get("reason") or "safety-related"
    # text after the END_ keyword that closes a block, on its line, has no certain owner (parse_project's gap
    # rule): when the next block is excluded, it is not shown under the block it follows
    tops = [o for o in objs if not o.get("parent")]
    for prev, nxt in zip(tops, tops[1:]):
        if excluded.get(nxt["name"]):
            for k in range(len(prev["declaration"]) - 1, -1, -1):
                e = re.match(r"^\s*END_[A-Z_]+\b", prev["declaration"][k], re.I)
                if e:
                    prev["declaration"][k] = e.group(0)
                    break
    for o in objs:
        o.pop("_end", None)
        o.pop("_all_decl", None)
        o.pop("_head", None)
        reason = excluded.get(o["parent"] or o["name"])
        if reason:
            o["fingerprint"] = fingerprint(o)
            o["excluded"] = reason
            o["declaration"], o["body"] = [], []
    return objs


def render(objs):
    out = []
    for o in objs:
        out.append("==== %s %s ====" % (o["kind"], o["name"]))
        if o.get("excluded") and o.get("fingerprint_run"):
            out.append("(safety-related, not shown: %s. No fingerprint is shown: the export holds no object id to "
                       "key one with, so a printed one could be matched against a guessed definition; rungstone diff "
                       "says whether it changed; the safety team reviews it in the vendor tool.)" % o["excluded"])
        elif o.get("excluded"):
            out.append("(safety-related, not shown: %s. Fingerprint %s changes whenever its content changes; "
                       "the safety team reviews it in the vendor tool.)" % (o["excluded"], o["fingerprint"]))
        out += o["declaration"]
        if o["body"]:
            if o["declaration"]:
                out.append("---- %s ----" % ("implementation (%s)" % o["language"] if o.get("language") else "settings"))
            out += o["body"]
        out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("--json", action="store_true", help="print the objects as JSON instead of text")
    a = ap.parse_args(argv)
    out = getattr(sys.stdout, "buffer", None)
    try:
        fmt, objs = objects(a.file)
    except Exception as e:  # a textconv filter must never break git diff: fall back to the file as it is
        fmt, objs = None, None
        sys.stderr.write("plc_text: %s: %s; showing the file unchanged\n" % (a.file, e))
    if a.json:
        sys.stdout.write(json.dumps({"tool": "rungstone/plc_text", "file": a.file, "format": fmt, "objects": objs}, indent=1) + "\n")
        return
    if objs is None:
        with open(a.file, "rb") as f:
            data = f.read()
        stem = os.path.splitext(os.path.basename(a.file))[0]
        if pp.SAFETY_NAME_RE.search(stem):
            # unreadable, but its name marks it as safety-related: never print the content
            data = ("# %s (Rungstone text view)\n\n(safety-related by its name and not readable here, so not shown. "
                    "Fingerprint %s changes whenever the file changes; the safety team reviews it in the vendor tool.)\n"
                    % (os.path.basename(a.file), hashlib.sha256(data).hexdigest()[:16])).encode("utf-8")
        if out:
            out.write(data)
        else:
            sys.stdout.write(data.decode("utf-8", "replace"))
        return
    text = "# %s (Rungstone text view: %s)\n\n%s" % (os.path.basename(a.file), fmt, render(objs))
    if out:
        out.write(text.encode("utf-8"))
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
