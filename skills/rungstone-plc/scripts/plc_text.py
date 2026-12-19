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
        label = TWINCAT_KINDS.get(kind, kind.upper())
        lang, body = tc_impl(o)
        out.append(obj(label, name, clean(pp.text_of(pp.kid(o, "Declaration"))), body, lang))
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
    for pou in pp.descendants(root, "pou"):
        name = pou.attrib.get("name")
        iface = pp.kid(pou, "interface")
        meta = pp.po_codesys_meta(pou, iface)
        lang, body = po_body_lines(pp.kid(pou, "body"))
        out.append(obj("POU", name, [po_header(name, pou.attrib.get("pouType"), meta)] + po_interface(iface), body, lang))
        for prop in pp.descendants(pou, "Property"):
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
    for gv in pp.descendants(root, "globalVars"):
        out.append(obj("GVL", gv.attrib.get("name") or "(global)", po_section(gv, "VAR_GLOBAL")))
    for task in pp.descendants(root, "task"):
        t = {"interval": task.attrib.get("interval"), "priority": task.attrib.get("priority"),
             "programs": [pi.attrib.get("typeName") for pi in pp.descendants(task, "pouInstance")]}
        out.append(obj("TASK", task.attrib.get("name"), body=task_lines(t)))
    return out


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------

def fingerprint(o):
    h = hashlib.sha256("\n".join(o["declaration"] + o["body"]).encode("utf-8")).hexdigest()
    return h[:16]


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
    return fmt, objs


TEXT_FORMATS = ("siemens-scl", "iec-st")


def declaration_head(kind, chunk):
    """The declaration part of a text block: up to BEGIN (SCL) or the last END_VAR before the body (IEC). A
    TYPE is all declaration. DB start values after BEGIN are left out (they are listed as not compared)."""
    lines = chunk.splitlines()
    if kind == "TYPE":
        return lines
    end = None
    for i, ln in enumerate(lines):
        if re.match(r"^\s*BEGIN\b", ln, re.I):
            end = i
            break
        if re.match(r"^\s*END_VAR\b", ln, re.I):
            end = i + 1
    return lines[:end] if end is not None else lines[:1]


def text_objects(path_, ctx=None):
    """Declaration objects of an IEC ST / SCL / .EXP source file, so diff compares them line by line as it does
    TwinCAT and PLCopen declarations: every TYPE it declares, and each block's declaration part. [] for other files."""
    text = pp.read_text(path_)
    if text.lstrip().startswith("<"):
        return []
    parsed = pp.parse_file(path_, ctx or pp.Ctx())
    if parsed.get("format") not in TEXT_FORMATS:
        return []
    chunks = pp.iec_text_chunks(pp.parse_configuration(pp.new_project(path_, parsed["format"]), text)) or []
    objs = []
    for kind, name, chunk, _ in chunks:
        parts = (pp.split_type_block(chunk) if kind == "TYPE" else None) or [(name, chunk)]
        for n, t in parts:
            decl = [ln.rstrip() for ln in declaration_head(kind, t) if ln.strip()]
            objs.append({"kind": "TYPE" if kind == "TYPE" else kind, "name": n, "parent": None,
                         "declaration": decl, "body": []})
    excluded = {}
    for e in parsed.get("excluded_safety", []):
        excluded[(e.get("name") or "").split("/")[-1]] = e.get("reason") or "safety-related"
    for o in objs:
        reason = excluded.get(o["name"])
        if reason:
            o["fingerprint"] = fingerprint(o)
            o["excluded"] = reason
            o["declaration"] = []
    return objs


def render(objs):
    out = []
    for o in objs:
        out.append("==== %s %s ====" % (o["kind"], o["name"]))
        if o.get("excluded"):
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
