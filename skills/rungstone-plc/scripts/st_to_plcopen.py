"""
st_to_plcopen.py - wrap a generated IEC 61131-3 .st file as PLCopen XML (TC6 v2.01).

For OpenPLC Editor / Beremiz, which keep projects as PLCopen XML (plc.xml), and for any other tool
that imports PLCopenXML. Reads Rungstone's own generated ST: TYPE blocks (struct, enum, alias),
PROGRAM / FUNCTION_BLOCK / FUNCTION with their VAR sections, and the CONFIGURATION (tasks, program
instances, globals). Bodies stay ST. Comments after declarations become documentation.

Scalar initial values are kept; array/struct initialisers are not (listed under "warnings").

Usage:
  python3 st_to_plcopen.py FILE.st -o plc.xml [--project-name NAME]
"""

import argparse
import datetime
import json
import os
import re
import sys
from xml.sax.saxutils import quoteattr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _shared import linear_re  # noqa: E402
import parse_project as pp  # noqa: E402

ELEMENTARY = {"BOOL", "SINT", "INT", "DINT", "LINT", "USINT", "UINT", "UDINT", "ULINT", "REAL", "LREAL", "TIME",
              "DATE", "TOD", "DT", "TIME_OF_DAY", "DATE_AND_TIME", "BYTE", "WORD", "DWORD", "LWORD"}
SECTION_XML = {"VAR_INPUT": "inputVars", "VAR_OUTPUT": "outputVars", "VAR_IN_OUT": "inOutVars", "VAR": "localVars",
               "VAR_TEMP": "tempVars", "VAR_EXTERNAL": "externalVars", "VAR_GLOBAL": "globalVars"}
POU_XML = {"PROGRAM": "program", "FUNCTION_BLOCK": "functionBlock", "FUNCTION": "function"}
NS = "http://www.plcopen.org/xml/tc6_0201"
XHTML = "http://www.w3.org/1999/xhtml"


def split_comment(line):
    # with no closer at the end of the line there is no match, and looking for it from each opener takes long
    m = re.search(r"\(\*(.*?)\*\)\s*$", line) if line.rstrip().endswith("*)") else None
    if m:
        return line[:m.start()].rstrip(), m.group(1).strip()
    return line.rstrip(), None


def type_xml(t):
    t = t.strip()
    u = t.upper()
    m = re.match(r"ARRAY\s*\[(.+?)\]\s*OF\s+(.+)$", t, re.I)
    if m:
        dims = "".join('<dimension lower="%s" upper="%s"/>' % tuple(x.strip() for x in d.split(".."))
                       for d in m.group(1).split(","))
        return "<array>%s<baseType>%s</baseType></array>" % (dims, type_xml(m.group(2)))
    m = re.match(r"(W?STRING)\s*[\[(]\s*(\d+)\s*[\])]$", t, re.I)
    if m:
        return '<%s length="%s"/>' % (m.group(1).lower(), m.group(2))
    if u in ("STRING", "WSTRING"):
        return "<%s/>" % u.lower()
    if u in ELEMENTARY:
        return "<%s/>" % {"TIME_OF_DAY": "TOD", "DATE_AND_TIME": "DT"}.get(u, u)
    return "<derived name=%s/>" % quoteattr(t)


def parse_decl(line, warnings, where):
    """'a, b AT %IX0.0 : BOOL := TRUE; (* c *)' -> list of dicts."""
    body, comment = split_comment(line)
    m = re.match(r"^\s*([\w\s,]+?)\s*(?:AT\s+(%\S+))?\s*:\s*(.+?)\s*(?::=\s*(.+?))?\s*;\s*$", body, re.I)
    if not m or any(re.search(r"\S\s+\S", n.strip()) for n in m.group(1).split(",")):   # c AT d : T; is no name list
        return []
    init = m.group(4)
    if init and (init.strip().startswith(("[", "(")) or "," in init):
        warnings.append("%s: initial value '%s' not exported (array/struct initialiser); set it in the editor." % (where, init))
        init = None
    return [{"name": n.strip(), "address": m.group(2), "type": m.group(3).strip(), "init": init, "doc": comment}
            for n in m.group(1).split(",") if n.strip()]


def var_xml(v, indent):
    attrs = ' name=%s' % quoteattr(v["name"])
    if v.get("address"):
        attrs += " address=%s" % quoteattr(v["address"])
    out = '%s<variable%s><type>%s</type>' % (indent, attrs, type_xml(v["type"]))
    if v.get("init"):
        out += '<initialValue><simpleValue value=%s/></initialValue>' % quoteattr(v["init"].strip())
    if v.get("doc"):
        out += '<documentation><xhtml:p><![CDATA[%s]]></xhtml:p></documentation>' % v["doc"].replace("]]>", "]] >")
    return out + "</variable>"


def sections_xml(sections, indent):
    out = []
    for sec in sections:
        tag = SECTION_XML.get(sec["kind"])
        if not tag or not sec["vars"]:
            continue
        q = "".join(' %s="true"' % k for k in ("retain", "constant") if sec.get(k))
        out.append("%s<%s%s>" % (indent, tag, q))
        out += [var_xml(v, indent + "  ") for v in sec["vars"]]
        out.append("%s</%s>" % (indent, tag))
    return out


def read_sections(lines, warnings, where):
    sections, cur = [], None
    # a, b : BOOL; as one declaration per name, also over several lines or with comments between the names
    lines = pp.split_name_lists("\n".join(lines)).split("\n")
    code = pp.mask_code("\n".join(lines)).split("\n")
    for ln, has_code in zip(lines, code):
        s = ln.strip()
        m = re.match(r"^(VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR_TEMP|VAR_EXTERNAL|VAR_GLOBAL|VAR)\b(.*)$", s, re.I)
        if m and cur is None:
            q = m.group(2).upper()
            cur = {"kind": m.group(1).upper(), "vars": [], "retain": "RETAIN" in q and "NON_RETAIN" not in q,
                   "constant": "CONSTANT" in q}
            sections.append(cur)
            continue
        if re.match(r"^END_VAR\b", s, re.I):
            cur = None
            continue
        if cur is not None and s and not s.startswith("(*"):
            read = parse_decl(s, warnings, where)
            cur["vars"] += read
            if not read and has_code.strip():
                warnings.append("%s: a declaration line of a form this converter does not read is not in the output: %s"
                                % (where, s))
    return sections


TYPE_RE = linear_re.block_regex(("TYPE",))
CONFIG_RE = linear_re.block_regex(("CONFIGURATION",), r"\s+\w+")
POU_RE = linear_re.block_regex(("PROGRAM", "FUNCTION_BLOCK", "FUNCTION"), r"\s+\w+", r"\s*(?::\s*\w+)?")
TYPE_HEAD_RE = re.compile(r"\s*TYPE", re.I)
CONFIG_HEAD_RE = re.compile(r"\s*CONFIGURATION\s+(\w+)", re.I)
POU_HEAD_RE = re.compile(r"\s*(\w+)\s+(\w+)\s*(?::\s*(\w+))?")
STRUCT_RE = linear_re.SpanRegex("<<struct>>", re.S | re.I, struct=linear_re.Span(r"\w+\s*:\s*STRUCT\b", r".*?END_STRUCT\s*;"))
STRUCT_PARTS_RE = re.compile(r"(\w+)\s*:\s*STRUCT\b(.*)END_STRUCT\s*;", re.S | re.I)


def split_block(head_re, block):
    """The groups of head_re at the start of a block's text, then the text between the head and the line of the
    end keyword."""
    end = block.rfind("\n") + 1        # the end keyword's line is the block's last
    # white space after the head belongs to the head, except the line break above the end keyword
    m = head_re.match(block, 0, end)
    return m.groups() + (linear_re.before_end(block[m.end():end]),)


def split_blocks(regex, head_re, text):
    for m in regex.finditer(text):
        yield split_block(head_re, m.group(0))


def type_blocks(text):
    """(text between TYPE and END_TYPE,) of each block."""
    return split_blocks(TYPE_RE, TYPE_HEAD_RE, text)


def configuration_blocks(text):
    """(name, text up to END_CONFIGURATION) of each block."""
    return split_blocks(CONFIG_RE, CONFIG_HEAD_RE, text)


def without_configuration(text, m):
    """The text without the block m, a match of CONFIG_RE or None, and without the blank lines above it."""
    return text[:linear_re.first_blank_line(text, m.start())] + text[m.end():] if m else text


def pou_blocks(text):
    """(PROGRAM, FUNCTION_BLOCK or FUNCTION as written, name, type after the name or None, text up to its end
    keyword) of each block."""
    return split_blocks(POU_RE, POU_HEAD_RE, text)


COMMENT_RE = linear_re.SpanRegex("<<comment>>", 0, comment=linear_re.PAREN_COMMENT)


def split_pou(inner, warnings, where):
    """(declaration lines, body text) of a POU's text between its header and its END_: the body starts after the
    last END_VAR, on that line when code follows there. Code above it, between two sections, is not converted: said
    in the warnings."""
    lines = inner.splitlines()
    last_end = max([i for i, l in enumerate(lines) if re.match(r"^\s*END_VAR\b", l, re.I)], default=-1)
    body = lines[last_end + 1:]
    if last_end >= 0:
        code = re.sub(r"^\s*END_VAR\b[\s;]*", "", lines[last_end], flags=re.I)
        if re.sub(r"\(\*.*?\*\)|//.*", "", code).strip():
            body.insert(0, code)
    in_var = False
    for l in COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), "\n".join(lines[:max(last_end, 0)])).split("\n"):
        if re.match(r"^\s*VAR(_\w+)?\b", l, re.I):
            in_var = True
        if not in_var and re.search(r":=.*;", l.split("//")[0]):
            warnings.append("%s: code between its declaration sections is not converted; move it below the last "
                            "END_VAR." % where)
            break
        if re.search(r"\bEND_VAR\b", l, re.I):
            in_var = False
    return lines[:last_end + 1], "\n".join(body).strip("\n")


def convert(text, project_name="Rungstone"):
    warnings = []
    pous, types, tasks, globals_ = [], [], [], []
    header = re.match(r"\s*\(\*(.*?)\*\)", text, re.S)
    header = header.group(1).strip() if header else ""

    for (body,) in type_blocks(text):
        for sm in (STRUCT_PARTS_RE.match(m.group(0)) for m in STRUCT_RE.finditer(body)):
            members = []
            for ln in pp.split_name_lists("VAR\n%s\nEND_VAR" % sm.group(2)).splitlines()[1:-1]:
                members += parse_decl(ln, warnings, "TYPE " + sm.group(1))
            types.append({"name": sm.group(1), "kind": "struct", "members": members})
        rest = STRUCT_RE.sub("", body)
        for em in re.finditer(r"(\w+)\s*:\s*\(([^)]*)\)\s*(?::=\s*(\w+))?\s*;", rest):
            types.append({"name": em.group(1), "kind": "enum", "values": [v.strip() for v in em.group(2).split(",") if v.strip()]})
        rest = re.sub(r"(\w+)\s*:\s*\([^)]*\)[^;]*;", "", rest)
        for am in re.finditer(r"(\w+)\s*:\s*([^;:=]+?)\s*(?::=[^;]*)?;", rest):
            types.append({"name": am.group(1), "kind": "alias", "base": am.group(2).strip()})

    cfg = CONFIG_RE.search(text)
    cfg_name, res_name = "Config0", "Res0"
    if cfg:
        cfg_name, cfg_text = split_block(CONFIG_HEAD_RE, cfg.group(0))
        rm = re.search(r"RESOURCE\s+(\w+)\s+ON\s+\w+", cfg_text, re.I)
        res_name = rm.group(1) if rm else res_name
        for tm in re.finditer(r"TASK\s+(\w+)\s*\(([^)]*)\)", cfg_text, re.I):
            args = dict((k.strip().upper(), v.strip()) for k, v in (a.split(":=", 1) for a in tm.group(2).split(",") if ":=" in a))
            tasks.append({"name": tm.group(1), "interval": args.get("INTERVAL"), "priority": args.get("PRIORITY", "0"), "instances": []})
        for pm in re.finditer(r"PROGRAM\s+(\w+)\s+WITH\s+(\w+)\s*:\s*(\w+)\s*;", cfg_text, re.I):
            for t in tasks:
                if t["name"].lower() == pm.group(2).lower():
                    t["instances"].append((pm.group(1), pm.group(3)))
        for sec in read_sections(cfg_text.splitlines(), warnings, "CONFIGURATION"):
            if sec["kind"] == "VAR_GLOBAL":
                globals_.append(sec)

    for kind, name, ret, inner in pou_blocks(without_configuration(text, cfg)):
        kind = kind.upper()
        decl_lines, body = split_pou(inner, warnings, "%s %s" % (kind, name))
        sections = read_sections(decl_lines, warnings, "%s %s" % (kind, name))
        body = "\n".join(l[2:] if l.startswith("  ") else l for l in body.splitlines())
        pous.append({"kind": kind, "name": name, "return": ret, "sections": sections, "body": body})

    now = datetime.datetime.now().replace(microsecond=0).isoformat()
    x = ['<?xml version="1.0" encoding="utf-8"?>',
         '<!-- GENERATED BY Rungstone - DRAFT FOR ENGINEER REVIEW - NOT APPROVED. Not for use on a production system '
         'without review and testing by a qualified engineer. -->',
         '<project xmlns="%s" xmlns:xhtml="%s" xmlns:xsd="http://www.w3.org/2001/XMLSchema">' % (NS, XHTML),
         '  <fileHeader companyName="Rungstone" productName="Rungstone" productVersion="1" creationDateTime="%s"/>' % now,
         '  <contentHeader name=%s modificationDateTime="%s">' % (quoteattr(project_name), now),
         '    <coordinateInfo><fbd><scaling x="10" y="10"/></fbd><ld><scaling x="10" y="10"/></ld>'
         '<sfc><scaling x="10" y="10"/></sfc></coordinateInfo>',
         '  </contentHeader>', '  <types>', '    <dataTypes>']
    for t in types:
        x.append('      <dataType name=%s><baseType>' % quoteattr(t["name"]))
        if t["kind"] == "struct":
            x.append("        <struct>")
            x += [var_xml(v, "          ") for v in t["members"]]
            x.append("        </struct>")
        elif t["kind"] == "enum":
            x.append("        <enum><values>%s</values></enum>" % "".join(
                "<value name=%s/>" % quoteattr(v.split(":=")[0].strip()) for v in t["values"]))
        else:
            x.append("        %s" % type_xml(t["base"]))
        x.append("      </baseType></dataType>")
    x += ["    </dataTypes>", "    <pous>"]
    for p in pous:
        x.append('      <pou name=%s pouType="%s">' % (quoteattr(p["name"]), POU_XML[p["kind"]]))
        x.append("        <interface>")
        if p["return"]:
            x.append("          <returnType>%s</returnType>" % type_xml(p["return"]))
        x += sections_xml(p["sections"], "          ")
        x.append("        </interface>")
        x.append("        <body><ST><xhtml:p><![CDATA[%s]]></xhtml:p></ST></body>" % p["body"].replace("]]>", "]] >"))
        if p is pous[0] and header:
            x.append("        <documentation><xhtml:p><![CDATA[%s]]></xhtml:p></documentation>" % header.replace("]]>", "]] >"))
        x.append("      </pou>")
    x += ["    </pous>", "  </types>", "  <instances>", "    <configurations>",
          '      <configuration name=%s>' % quoteattr(cfg_name), '        <resource name=%s>' % quoteattr(res_name)]
    for t in tasks:
        attrs = ' name=%s priority=%s' % (quoteattr(t["name"]), quoteattr(t["priority"]))
        if t["interval"]:
            attrs += " interval=%s" % quoteattr(t["interval"])
        x.append("          <task%s>" % attrs)
        x += ['            <pouInstance name=%s typeName=%s/>' % (quoteattr(i), quoteattr(ty)) for i, ty in t["instances"]]
        x.append("          </task>")
    x += sections_xml(globals_, "          ")
    x += ["        </resource>", "      </configuration>", "    </configurations>", "  </instances>", "</project>"]
    if not pous:
        warnings.append("No PROGRAM / FUNCTION_BLOCK / FUNCTION found.")
    return "\n".join(x) + "\n", {"pous": [p["name"] for p in pous], "types": [t["name"] for t in types],
                                 "tasks": [t["name"] for t in tasks], "warnings": warnings}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--project-name", default="Rungstone translation")
    a = ap.parse_args(argv)
    with open(a.file, encoding="utf-8") as f:
        xml, info = convert(f.read(), a.project_name)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(xml)
    info["written"] = a.out
    print(json.dumps(info, indent=1))


if __name__ == "__main__":
    main()
