"""
pid_block.py - read PID block settings from a PLC export (read-only), for the loop analysis.

Finds PID blocks and their configured values in:
  * Rockwell .L5X           tags of data type PIDE or PID (the tag's decorated data values)
  * Siemens SimaticML .xml  instance DBs of PID_Compact or CONT_C (start values)
  * IEC Structured Text     CODESYS PID / PID_FIXCYCLE and TwinCAT FB_CTRL_PID instances and ST_CTRL_PID_PARAMS
    (.st, .exp, .TcPOU)     structures: declaration initialisers and calls with literal arguments
  * JSON                    a block description written by hand, {"type", "name", "params": {...}} or
                            {"blocks": [...]}, when the export cannot be read or holds no values

Values in a project export are the values saved with the project; the running controller may hold others
(online edits, HMI faceplates, autotune results). Every report says so.

A block in safety-rated logic (GuardLogix Class="Safety", Siemens F-blocks) or whose name reads as a safety
function is returned with safety_related set and is never analysed.

Usage:
  python3 pid_block.py FILE [--name TAG]     JSON list of the blocks found, as interpreted by pid_forms
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _shared import linear_re  # noqa: E402
from _shared import safe_xml  # noqa: E402
from _shared import textsniff  # noqa: E402
import pid_forms as pf  # noqa: E402

ST_TYPES = {"pid": "codesys_pid", "pid_fixcycle": "codesys_pid", "fb_ctrl_pid": "twincat_fb_ctrl_pid",
            "st_ctrl_pid_params": "twincat_fb_ctrl_pid"}


def lname(el):
    t = el.tag
    return t.split("}", 1)[1] if t.startswith("{") else t


def children(el, name):
    return [c for c in el if lname(c) == name]


def read_l5x(root, source):
    out = []

    def walk(el, program=None, prog_safety=False):
        for c in el:
            n = lname(c)
            if n == "Program":
                walk(c, c.attrib.get("Name"), c.attrib.get("Class") == "Safety")
            elif n == "Tag" and c.attrib.get("DataType") in ("PIDE", "PID"):
                params = {}
                for d in c.iter():
                    if lname(d) == "DataValueMember" and d.attrib.get("Name") is not None:
                        params.setdefault(d.attrib["Name"], d.attrib.get("Value"))
                name = c.attrib.get("Name")
                reasons = []
                if c.attrib.get("Class") == "Safety":
                    reasons.append("tag is Class=Safety (GuardLogix safety)")
                if prog_safety:
                    reasons.append("in safety program %s (Class=Safety)" % program)
                reasons += ["name %r reads as a safety function" % x for x in pf.safety_named(name, program)]
                out.append({"type": "rockwell_pide" if c.attrib["DataType"] == "PIDE" else "rockwell_pid",
                            "name": name, "program": program, "params": params, "source": source,
                            "safety_related": bool(reasons), "safety_reasons": reasons,
                            "no_values": not params})
            else:
                walk(c, program, prog_safety)

    walk(root)
    return out


def _sml_members(el, prefix, params):
    for m in el:
        if lname(m) != "Member":
            if lname(m) in ("Sections", "Section"):
                _sml_members(m, prefix, params)
            continue
        name = prefix + m.attrib.get("Name", "")
        sv = [c for c in m if lname(c) == "StartValue"]
        if sv and sv[0].text is not None:
            params[name] = sv[0].text.strip()
        _sml_members(m, name + ".", params)


def read_simaticml(root, source):
    out = []
    for blk in root.iter():
        if lname(blk) not in ("SW.Blocks.InstanceDB", "SW.Blocks.GlobalDB"):
            continue
        attrs = next((c for c in blk if lname(c) == "AttributeList"), None)
        if attrs is None:
            continue
        get = lambda n: next((c.text for c in attrs if lname(c) == n), None)
        inst, name = (get("InstanceOfName") or "").strip(), (get("Name") or "").strip()
        lang = (get("ProgrammingLanguage") or "").strip()
        vid = {"pid_compact": "siemens_pid_compact", "cont_c": "siemens_cont_c", "fb41": "siemens_cont_c"}.get(inst.lower())
        if not vid:
            continue
        params = {}
        for iface in attrs.iter():
            if lname(iface) == "Sections":
                for sec in iface:
                    _sml_members(sec, "", params)
                break
        reasons = []
        if lang.upper().startswith("F_") or inst.upper().startswith("F_") or get("IsFailsafe") in ("true", "True"):
            reasons.append("Siemens F-block (F-system, safety-rated)")
        reasons += ["name %r reads as a safety function" % x for x in pf.safety_named(name)]
        out.append({"type": vid, "name": name, "params": params, "source": source, "safety_related": bool(reasons),
                    "safety_reasons": reasons, "no_values": not params})
    return out


_DECL = re.compile(r"(?is)\b([A-Za-z_]\w*)\s*:\s*(PID_FIXCYCLE|PID|FB_CTRL_PID|ST_CTRL_PID_PARAMS)\b\s*(?::=\s*\((.*?)\))?\s*;")
_CALL = re.compile(r"(?is)\b([A-Za-z_]\w*)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*;")
_ARG = re.compile(r"(?is)\b([A-Za-z_]\w*)\s*:=\s*([^,]+)")
_LIT = re.compile(r"(?i)^\s*(?:[-+]?\d[\d_]*(?:\.\d+)?(?:e[-+]?\d+)?|t(?:ime)?#[\w.]+|true|false)\s*$")


_PAREN_COMMENT = linear_re.SpanRegex("<<paren>>", paren=linear_re.PAREN_COMMENT)
_SLASH_COMMENT = linear_re.SpanRegex("<<slash>>", slash=linear_re.SLASH_COMMENT)


def _strip_comments(text):
    text = _PAREN_COMMENT.sub(" ", text)
    text = _SLASH_COMMENT.sub(" ", text)
    return re.sub(r"//[^\n]*", " ", text)


def read_st(text, source):
    text = _strip_comments(text)
    blocks = {}
    for m in _DECL.finditer(text):
        name, typ, init = m.group(1), m.group(2), m.group(3) or ""
        b = blocks.setdefault(name, {"type": ST_TYPES[typ.lower()], "name": name, "params": {}, "source": source,
                                     "declared_as": typ, "non_literal": []})
        for a in _ARG.finditer(init):
            _put(b, a.group(1), a.group(2))
    for m in _CALL.finditer(text):
        b = blocks.get(m.group(1))
        if b is None:
            continue
        for a in _ARG.finditer(m.group(2)):
            _put(b, a.group(1), a.group(2))
    pous = re.findall(r"(?i)\b(?:PROGRAM|FUNCTION_BLOCK)\s+([A-Za-z_]\w*)", text)
    out = []
    for b in blocks.values():
        reasons = ["name %r reads as a safety function" % x for x in pf.safety_named(b["name"], *pous)]
        b.update(safety_related=bool(reasons), safety_reasons=reasons, no_values=not b["params"])
        out.append(b)
    return out


def _put(b, k, v):
    v = v.strip()
    if _LIT.match(v):
        b["params"][k] = v.replace("_", "") if not v.lower().startswith("t") else v
    else:
        b["non_literal"].append(k)


def read_json(data, source):
    items = data.get("blocks") if isinstance(data, dict) and "blocks" in data else data
    if isinstance(items, dict):
        items = [items]
    out = []
    for b in items:
        b = dict(b)
        b.setdefault("source", source)
        reasons = list(b.get("safety_reasons") or [])
        if b.get("safety_related"):
            reasons.append("marked safety-related in the block description")
        reasons += ["name %r reads as a safety function" % x for x in pf.safety_named(b.get("name"))]
        b["safety_related"], b["safety_reasons"] = bool(reasons), reasons
        out.append(b)
    return out


def read_blocks(path):
    source = os.path.basename(path)
    with open(path, "rb") as f:
        head = f.read(4096)
    low = path.lower()
    if low.endswith(".json"):
        with open(path, encoding="utf-8") as f:
            return read_json(json.load(f), source)
    if head.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
        root = safe_xml.parse_file(path)
        if lname(root) == "RSLogix5000Content":
            return read_l5x(root, source)
        if lname(root) == "Document":
            return read_simaticml(root, source)
        if low.endswith(".tcpou"):
            texts = [el.text or "" for el in root.iter() if lname(el) in ("Declaration", "ST")]
            return read_st("\n".join(texts), source)
        raise SystemExit("%s: no PID block reader for this XML (L5X, SimaticML and TwinCAT .TcPOU are read); "
                         "describe the block in JSON instead" % source)
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    if low.endswith(".l5k") or textsniff.is_l5k(text):
        raise SystemExit("%s: PID blocks are read from the tag data values of an .L5X. The L5K reader reads tags "
                         "without their values, so no PID block was read from it. Save the project as .L5X in Studio "
                         "5000, or describe the block in JSON." % source)
    if textsniff.is_stl_source(text):
        raise SystemExit("%s: PID blocks are not read from STEP 7 STL source, so none was read from it. Export the "
                         "block from TIA Portal as SimaticML XML, or describe it in JSON." % source)
    return read_st(text, source)


def pick(blocks, name=None):
    if name:
        hit = [b for b in blocks if (b.get("name") or "").lower() == name.lower()]
        if not hit:
            raise SystemExit("no PID block named %r (found: %s)" % (name, ", ".join(b.get("name") or "?" for b in blocks)))
        return hit[0]
    if len(blocks) != 1:
        raise SystemExit("%d PID blocks found (%s); name one with --block-name" % (
            len(blocks), ", ".join(b.get("name") or "?" for b in blocks)))
    return blocks[0]


def main(argv=None):
    ap = argparse.ArgumentParser(description="List PID blocks and their saved settings in a PLC export (read-only).")
    ap.add_argument("file")
    ap.add_argument("--name")
    a = ap.parse_args(argv)
    blocks = read_blocks(a.file)
    if a.name:
        blocks = [pick(blocks, a.name)]
    out = []
    for b in blocks:
        if b.get("safety_related"):
            out.append({"name": b.get("name"), "type": b.get("type"), "safety_related": True,
                        "safety_reasons": b["safety_reasons"], "note": "excluded: safety-related; not read further"})
            continue
        try:
            d = pf.interpret(b)
        except ValueError as e:
            d = {"name": b.get("name"), "type": b.get("type"), "problems": [str(e)]}
        d["non_literal"] = b.get("non_literal") or []
        out.append(d)
    sys.stdout.write(json.dumps(out, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()
