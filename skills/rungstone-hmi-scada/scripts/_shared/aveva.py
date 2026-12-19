"""aveva.py - read AVEVA InTouch DBDump CSV files and System Platform Galaxy dump CSV files as text.

Both are the vendor's own CSV export formats. Everything here follows AVEVA's public documentation
(docs.aveva.com); where that documentation is silent, the reader reports a gap instead of guessing.
Nothing is executed and the files are never written.

InTouch DBDump (InTouch HMI > Maintain > Export and import InTouch components > Tagname dictionary
import file format):
  * keywords start with a colon; a keyword row names the section (`:IOAccess`, `:AlarmGroup`,
    `:IODisc`, `:IOReal`, ...) and its remaining cells name the attributes of that section's columns;
  * the rows beneath it are records of that type, the record name sits in the keyword's column;
  * `;` starts a comment, `\\` at the end of a line continues it, `:mode=...` sets the import mode,
    `:KEYWORD=value` sets a default for empty fields of later records and `:RESET` clears them;
  * `""` is a blank string, an empty field takes the default.
  The attributes are read by name from the keyword row, never by position (the documentation says
  they may be in any order).

Galaxy dump (System Platform > Application Server > Export instances to a CSV file (galaxy dump),
About the CSV file structure, About quotation marks and carriage returns, I/O auto assignment):
  * `;` comment lines, `:TEMPLATE=$Name` starts the instances of one template, the next row starting
    with `:Tagname` names the columns, each following row is one instance;
  * one column per unlocked, configuration-time-writeable attribute; a header starting with the
    infinity sign (or the yen sign the same byte becomes in some code pages) is an Object Wizard value;
  * carriage returns in scripts are written as `\\n` (and a literal backslash-n as `\\\\n`);
  * I/O references are `DIObject.ScanGroup.Item`; `---Auto---` and `<IODevice>.` mean I/O auto
    assignment that the file does not resolve.
  Attribute names used: `<attr>.InputSource`, `<attr>.OutputDest`, alarm `.Priority`, `.DescAttrName`,
  `.Category`, `.Alarmed`, `.Limit`, `.ActiveAlarmState`, script `<script>.ExecuteText` (and
  StartupText, OnScanText, OffScanText, ShutdownText, DeclarationsText), `.Expression`, `.TriggerType`.

Output records use the same tag, alarm and script shapes as the other HMI/SCADA readers
(parse_hmi.py), with PLC references as {"device", "path"}; callers add their own normalised key.
"""

import os
import re

PLATFORM_IT = "AVEVA InTouch"
PLATFORM_GR = "AVEVA System Platform"

# --------------------------------------------------------------------------------------------- CSV cells

def split_cells(line):
    """Split one CSV line into (value, quoted) pairs; "" is a quoted blank, an empty cell is unquoted."""
    out, i, n = [], 0, len(line)
    while True:
        while i < n and line[i] in " \t":
            i += 1
        if i < n and line[i] == '"':
            i += 1
            buf = []
            while i < n:
                c = line[i]
                if c == '"':
                    if i + 1 < n and line[i + 1] == '"':
                        buf.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                buf.append(c)
                i += 1
            rest = []
            while i < n and line[i] != ",":
                rest.append(line[i])
                i += 1
            out.append(("".join(buf) + "".join(rest).rstrip(), True))
        else:
            j = line.find(",", i)
            j = n if j < 0 else j
            out.append((line[i:j].strip(), False))
            i = j
        if i >= n:
            break
        i += 1  # the comma
        if i >= n:
            out.append(("", False))
            break
    return out


def _lines(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


# --------------------------------------------------------------------------------------------- detection

IT_SECTIONS = {
    "ioaccess": "access", "alarmgroup": "alarm group",
    "memorydisc": "Memory Discrete", "iodisc": "I/O Discrete", "memoryint": "Memory Integer",
    "ioint": "I/O Integer", "memoryreal": "Memory Real", "ioreal": "I/O Real", "memorymsg": "Memory Message",
    "iomsg": "I/O Message", "groupvar": "Group Var", "historytrend": "Hist Trend", "tagid": "Tag ID",
    "indirectdisc": "Indirect Discrete", "indirectanalog": "Indirect Analog", "indirectmsg": "Indirect Message",
}
IT_IO = ("iodisc", "ioint", "ioreal", "iomsg")
IT_ANALOG = ("memoryint", "ioint", "memoryreal", "ioreal")
IT_DISCRETE = ("memorydisc", "iodisc")


def detect(text):
    """'intouch-dbdump', 'galaxy-dump' or None, from the first meaningful lines."""
    seen = 0
    for raw in _lines(text[:200000]):
        s = raw.strip().lstrip("﻿")
        if not s or s.startswith(";"):
            continue
        seen += 1
        first = s.split(",", 1)[0].strip().strip('"').lower()
        if first.startswith(":template="):
            return "galaxy-dump"
        if first == ":tagname":
            return "galaxy-dump"
        if first.startswith(":mode=") or first[1:] in IT_SECTIONS:
            return "intouch-dbdump"
        if seen > 40:
            break
    return None


# --------------------------------------------------------------------------------------------- values

def yes(v):
    return (v or "").strip().lower() in ("yes", "on", "true", "1")


def no(v):
    return (v or "").strip().lower() in ("no", "off", "false", "0")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v if v not in (None, "") else None
    return int(f) if f == int(f) and "." not in str(v) and "e" not in str(v).lower() else f


def compact(d):
    return dict((k, v) for k, v in d.items() if v not in (None, "", [], {}))


# --------------------------------------------------------------------------------------------- InTouch

IT_LIMITS = (("LoLo", "LoLo", "LoLoAlarmDisable"), ("Lo", "Lo", "LoAlarmDisable"), ("Hi", "Hi", "HiAlarmDisable"),
             ("HiHi", "HiHi", "HiHiAlarmDisable"))
DDE_PROTOCOL = {"no": "SuiteLink", "yes": "DDE", "mx": "Message Exchange"}
PRIORITY_SCALE = "1 (most severe) to 999"


def _it_logical_lines(text):
    """(line number, text) with `\\` continuations joined and comments dropped."""
    out, buf, start = [], "", None
    for n, raw in enumerate(_lines(text), 1):
        line = raw.lstrip("﻿") if n == 1 else raw
        if start is None:
            start = n
        if line.rstrip().endswith("\\"):
            buf += line.rstrip()[:-1]
            continue
        buf += line
        if buf.strip() and not buf.lstrip().startswith(";"):
            out.append((start, buf))
        buf, start = "", None
    if buf.strip() and not buf.lstrip().startswith(";"):
        out.append((start, buf))
    return out


def read_intouch(path, text):
    """Read an InTouch DBDump / DBLoad CSV. Returns a dict of tags, alarms, access names, alarm groups,
    gaps (what was not read and why) and the import mode line."""
    res = {"format": "intouch-dbdump", "file": path, "platform": PLATFORM_IT, "mode": None, "access_names": [],
           "alarm_groups": [], "tags": [], "alarms": [], "gaps": [], "sections": {}}
    section, attrs, defaults = None, [], {}
    skipped = {}
    for ln, line in _it_logical_lines(text):
        cells = split_cells(line)
        first = cells[0][0].strip()
        if first.startswith(":"):
            key = first[1:].strip()
            low = key.lower()
            if "=" in key and not any(v for v, _ in cells[1:]):
                name, _, value = key.partition("=")
                if name.strip().lower() == "mode":
                    res["mode"] = value.strip()
                else:
                    defaults[name.strip().lower()] = value.strip().strip('"')
                continue
            if low == "reset":
                defaults = {}
                continue
            if low in IT_SECTIONS:
                section = low
                attrs = [v.strip().lower() for v, _ in cells[1:]]
                continue
            section, attrs = "?" + key, []
            res["gaps"].append({"where": "%s line %d" % (path, ln),
                                "what": "keyword :%s is not one AVEVA documents for DBLoad files; the records "
                                        "under it were not read" % key})
            continue
        if section is None:
            res["gaps"].append({"where": "%s line %d" % (path, ln), "what": "record before any keyword row; not read"})
            continue
        if section.startswith("?"):
            skipped[section] = skipped.get(section, 0) + 1
            continue
        rec = {"_name": first, "_line": ln}
        for i, a in enumerate(attrs, 1):
            if not a:
                continue
            if i < len(cells):
                v, quoted = cells[i]
                if v == "" and not quoted and a in defaults:
                    v = defaults[a]
            else:
                v = defaults.get(a, "")
            rec[a] = v
        if len(cells) - 1 > len(attrs) and any(v for v, _ in cells[len(attrs) + 1:]):
            res["gaps"].append({"where": "%s line %d" % (path, ln),
                                "what": "record %s has more values than its keyword row names; the extra "
                                        "values were not read" % first})
        res["sections"][":" + _section_label(section)] = res["sections"].get(":" + _section_label(section), 0) + 1
        if section == "ioaccess":
            res["access_names"].append(_it_access(rec, path))
        elif section == "alarmgroup":
            res["alarm_groups"].append(_it_group(rec, path))
        else:
            _it_tag(section, rec, path, res)
    for sec, n in sorted(skipped.items()):
        res["gaps"].append({"where": path, "what": "%d record(s) under :%s not read" % (n, sec[1:])})
    res["sections"] = dict((k, v) for k, v in res["sections"].items() if v)
    _it_link(res)
    return res


SECTION_NAMES = {"ioaccess": "IOAccess", "alarmgroup": "AlarmGroup", "memorydisc": "MemoryDisc", "iodisc": "IODisc",
                 "memoryint": "MemoryInt", "ioint": "IOInt", "memoryreal": "MemoryReal", "ioreal": "IOReal",
                 "memorymsg": "MemoryMsg", "iomsg": "IOMsg", "groupvar": "GroupVar", "historytrend": "HistoryTrend",
                 "tagid": "TagID", "indirectdisc": "IndirectDisc", "indirectanalog": "IndirectAnalog",
                 "indirectmsg": "IndirectMsg"}


def _section_label(sec):
    return SECTION_NAMES.get(sec, sec)


def _it_access(rec, path):
    proto = DDE_PROTOCOL.get((rec.get("ddeprotocol") or "").strip().lower(), rec.get("ddeprotocol") or None)
    sec_proto = DDE_PROTOCOL.get((rec.get("secddeprotocol") or "").strip().lower(), rec.get("secddeprotocol") or None)
    return compact({"name": rec["_name"], "application": rec.get("application"), "topic": rec.get("topic"),
                    "protocol": proto, "advise_active_only": rec.get("adviseactive"),
                    "secondary_application": rec.get("secapplication"), "secondary_topic": rec.get("sectopic"),
                    "secondary_protocol": sec_proto if rec.get("secapplication") or rec.get("sectopic") else None,
                    "failover_expression": rec.get("failoverexpression"), "file": path, "line": rec["_line"]})


GROUP_DISABLES = (("loloalarmdisable", "LoLo"), ("loalarmdisable", "Lo"), ("hialarmdisable", "Hi"),
                  ("hihialarmdisable", "HiHi"), ("mindevalarmdisable", "MinorDev"), ("majdevalarmdisable", "MajorDev"),
                  ("rocalarmdisable", "ROC"), ("dscalarmdisable", "Discrete"))


def _it_group(rec, path):
    return compact({"name": rec["_name"], "parent": rec.get("group"), "comment": rec.get("comment"),
                    "disabled": [k for a, k in GROUP_DISABLES if yes(rec.get(a))], "file": path, "line": rec["_line"]})


def _it_tag(section, rec, path, res):
    name = rec["_name"]
    kind = IT_SECTIONS[section]
    io = section in IT_IO
    ro = yes(rec.get("readonly"))
    tag = {"name": name, "platform": PLATFORM_IT, "file": path, "row": rec["_line"], "data_type": kind,
           "description": rec.get("comment"), "alarm_group": rec.get("group"),
           "eng_units": rec.get("engunits"), "min_eu": _num(rec.get("mineu")), "max_eu": _num(rec.get("maxeu")),
           "min_raw": _num(rec.get("minraw")), "max_raw": _num(rec.get("maxraw")),
           "min_value": _num(rec.get("minvalue")), "max_value": _num(rec.get("maxvalue")),
           "conversion": rec.get("conversion") or rec.get("dconversion"),
           "on_msg": rec.get("onmsg"), "off_msg": rec.get("offmsg")}
    if io:
        acc = rec.get("accessname")
        item = rec.get("itemname")
        use_tag = yes(rec.get("itemusetagname"))
        if use_tag:
            item, tag["item_basis"] = name, "ItemUseTagname=Yes: the item is the tag name"
        tag["access"] = "read" if ro else "read/write"
        tag["access_name"] = acc
        if item:
            tag["plc_ref"] = {"device": acc or None, "path": item}
        else:
            res["gaps"].append({"where": "%s line %d" % (path, rec["_line"]),
                                "what": "I/O tag %s has no item name and ItemUseTagname is not Yes; its PLC "
                                        "address is unknown" % name})
    else:
        tag["value_source"] = "memory" if section.startswith("memory") else section
        tag["access"] = "read/write"
    res["tags"].append(compact(tag))
    msg = rec.get("alarmcomment") or rec.get("comment") or None
    base = {"tag": name, "platform": PLATFORM_IT, "file": path, "row": rec["_line"], "group": rec.get("group"),
            "priority_scale": PRIORITY_SCALE, "ack_model": rec.get("alarmackmodel")}
    if section in IT_DISCRETE:
        state = (rec.get("alarmstate") or "").strip()
        if state.lower() in ("on", "off"):
            res["alarms"].append(compact(dict(base, name="%s.Discrete" % name, condition="discrete: alarm when %s" % state,
                                              setpoint=1 if state.lower() == "on" else 0,
                                              priority=_num(rec.get("alarmpri")), message=msg,
                                              disabled=True if yes(rec.get("dscalarmdisable")) else None,
                                              inhibitor=rec.get("dscalarminhibitor"))))
    if section in IT_ANALOG:
        for lim, cond, dis in IT_LIMITS:
            if yes(rec.get(lim.lower() + "alarmstate")):
                res["alarms"].append(compact(dict(base, name="%s.%s" % (name, lim), condition=cond,
                                                  setpoint=_num(rec.get(lim.lower() + "alarmvalue")),
                                                  priority=_num(rec.get(lim.lower() + "alarmpri")), message=msg,
                                                  deadband=_num(rec.get("alarmvaluedeadband")),
                                                  disabled=True if yes(rec.get(dis.lower())) else None,
                                                  inhibitor=rec.get(lim.lower() + "alarminhibitor"))))
        for lim, short in (("Minor", "MinDev"), ("Major", "MajDev")):
            if yes(rec.get(lim.lower() + "devalarmstate")):
                res["alarms"].append(compact(dict(base, name="%s.%sDev" % (name, lim),
                                                  condition="%s deviation (percent) from target" % lim.lower(),
                                                  setpoint=_num(rec.get(lim.lower() + "devalarmvalue")),
                                                  target=_num(rec.get("devtarget")),
                                                  priority=_num(rec.get(lim.lower() + "devalarmpri")), message=msg,
                                                  deadband=_num(rec.get("alarmdevdeadband")),
                                                  disabled=True if yes(rec.get(short.lower() + "alarmdisable")) else None,
                                                  inhibitor=rec.get(short.lower() + "alarminhibitor"))))
        if yes(rec.get("rocalarmstate")):
            res["alarms"].append(compact(dict(base, name="%s.ROC" % name,
                                              condition="rate of change (percent per %s)" % (rec.get("roctimebase") or "Min"),
                                              setpoint=_num(rec.get("rocalarmvalue")),
                                              priority=_num(rec.get("rocalarmpri")), message=msg,
                                              disabled=True if yes(rec.get("rocalarmdisable")) else None,
                                              inhibitor=rec.get("rocalarminhibitor"))))


def _it_link(res):
    """Attach access-name details to PLC references, flag access names the file does not define, and note
    (as experimental) alarms whose group has its own disable flag set for that alarm kind."""
    acc = dict((a["name"].lower(), a) for a in res["access_names"])
    groups = dict((g["name"].lower(), g) for g in res["alarm_groups"])
    missing = {}
    for t in res["tags"]:
        r = t.get("plc_ref")
        if not r:
            continue
        a = acc.get((r.get("device") or "").lower())
        if a:
            r["topic"] = a.get("topic")
            r["application"] = a.get("application")
        elif r.get("device"):
            missing.setdefault(r["device"], []).append(t["name"])
    for name, tags in sorted(missing.items()):
        res["gaps"].append({"where": res["file"], "what": "access name %s (used by %s) is not defined under :IOAccess "
                                                          "in this file; its application and topic are unknown"
                                                          % (name, ", ".join(tags[:5]) + (" ..." if len(tags) > 5 else ""))})
    by_tag = dict((t["name"].lower(), t) for t in res["tags"])
    for a in res["alarms"]:
        t = by_tag.get(a["tag"].lower())
        if t and t.get("plc_ref"):
            a["plc_ref"] = dict(t["plc_ref"])
        g = groups.get((a.get("group") or "").lower())
        kind = a["name"].rsplit(".", 1)[-1]
        if g and kind in (g.get("disabled") or []):
            a["group_disable"] = {"group": g["name"], "status": "experimental",
                                  "note": "the alarm group's own %s disable flag is set; AVEVA's documentation lists the "
                                          "flag but does not say how it applies to the tags in the group" % kind}


# --------------------------------------------------------------------------------------------- Galaxy dump

GR_GENERAL = ("area", "securitygroup", "container", "containedname", "aliasname", "iodevice", "shortdesc", "host",
              "executionrelatedobject", "executionrelativeorder")
GR_SCRIPT_TEXT = ("ExecuteText", "StartupText", "OnScanText", "OffScanText", "ShutdownText", "DeclarationsText")
GR_LIMITS = ("HiHi", "Hi", "Lo", "LoLo")
GR_ALARM_FIELDS = ("Priority", "DescAttrName", "Category", "Alarmed", "Limit", "ActiveAlarmState")
AUTO = "---auto---"
WIZARD_MARKS = ("∞", "¥")  # infinity sign; yen sign is how the same byte shows in some code pages


def unescape_script(s):
    """`\\n` -> newline, `\\\\n` -> backslash + n (AVEVA: About quotation marks and carriage returns)."""
    out, i = [], 0
    while i < len(s):
        if s.startswith("\\\\n", i):
            out.append("\\n")
            i += 3
        elif s.startswith("\\n", i):
            out.append("\n")
            i += 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def io_ref(value):
    """Classify an InputSource / OutputDest value.

    Returns (kind, ref): kind is 'plc' (DIObject.ScanGroup.Item), 'auto' (I/O auto assignment, not
    resolved in the file), 'galaxy' (a reference to another object's attribute, Object.Attribute) or
    None for an empty value."""
    v = (value or "").strip().replace("‑", "-")
    if not v:
        return None, None
    if v.lower() == AUTO or v.lower().startswith("<iodevice>"):
        return "auto", {"raw": v}
    parts = v.split(".")
    if len(parts) >= 3:
        return "plc", {"device": parts[0], "scan_group": parts[1], "path": ".".join(parts[2:]), "raw": v}
    return "galaxy", {"raw": v}


def _attr_of(col, suffix):
    base = col[: -len(suffix) - 1]
    for strip in (".Input", ".Output"):
        if base.endswith(strip):
            return base[: -len(strip)]
    return base


def read_galaxy(path, text):
    """Read a System Platform Galaxy dump CSV. Returns objects, tags (one per attribute with an I/O
    reference), alarms, scripts, galaxy-internal references and gaps."""
    res = {"format": "galaxy-dump", "file": path, "platform": PLATFORM_GR, "galaxy": None, "objects": [],
           "tags": [], "alarms": [], "scripts": [], "galaxy_refs": [], "gaps": [], "templates": {}}
    template, cols = None, None
    blob_cols = set()
    for ln, raw in enumerate(_lines(text), 1):
        line = raw.lstrip("﻿") if ln == 1 else raw
        s = line.strip()
        if not s:
            continue
        if s.startswith(";"):
            m = re.search(r"from Galaxy:\s*(.+)$", s)
            if m and not res["galaxy"]:
                res["galaxy"] = m.group(1).strip()
            continue
        cells = split_cells(line)
        first = cells[0][0].strip()
        if first.lower().startswith(":template="):
            template, cols = first.split("=", 1)[1].strip(), None
            res["templates"].setdefault(template, 0)
            continue
        if first.lower() == ":tagname":
            cols = [v.strip() for v, _ in cells]
            continue
        if first.startswith(":"):
            res["gaps"].append({"where": "%s line %d" % (path, ln),
                                "what": "line %s is not a documented Galaxy dump keyword; not read" % first.split(",")[0]})
            continue
        if cols is None:
            res["gaps"].append({"where": "%s line %d" % (path, ln),
                                "what": "instance row before any :Tagname header row; not read"})
            continue
        vals = [v for v, _ in cells]
        row = {}
        for i, c in enumerate(cols):
            if i == 0 or not c:
                continue
            row[c] = vals[i] if i < len(vals) else ""
        if len(vals) > len(cols) and any(v for v in vals[len(cols):]):
            res["gaps"].append({"where": "%s line %d" % (path, ln),
                                "what": "instance %s has more values than its header row names; the extra values "
                                        "were not read" % first})
        if template is not None:
            res["templates"][template] = res["templates"].get(template, 0) + 1
        _gr_instance(first, template, row, path, ln, res, blob_cols)
    for c in sorted(blob_cols):
        res["gaps"].append({"where": path, "what": "column %s holds an XML description whose layout AVEVA does not "
                                                   "document publicly; not read (user-defined attributes, extensions "
                                                   "or commands defined there are known only through their own "
                                                   "columns)" % c})
    res["gaps"].append({"where": path, "what": "attributes locked in a template are not in a Galaxy dump (AVEVA: only "
                                               "unlocked, configuration-time-writeable attributes are exported); I/O, "
                                               "alarm and script settings locked in a template were not read"})
    _gr_link(res)
    return res


def _gr_instance(name, template, row, path, ln, res, blob_cols):
    general = {}
    attrs = {}
    wizard = {}
    for c, v in row.items():
        key = c.lower().replace(" ", "")
        if c[:1] in WIZARD_MARKS:
            wizard[c[1:]] = v
            attrs[c[1:]] = v
            continue
        if key in GR_GENERAL:
            general[key] = v
            continue
        if v.lstrip().startswith("<") and v.rstrip().endswith(">") and not v.lower().startswith("<iodevice>"):
            blob_cols.add(c)
            continue
        attrs[c] = v
    obj = compact({"name": name, "template": template, "area": general.get("area"),
                   "container": general.get("container"), "contained_name": general.get("containedname"),
                   "io_device": general.get("iodevice"), "short_desc": general.get("shortdesc"),
                   "security_group": general.get("securitygroup"), "file": path, "row": ln,
                   "wizard_choices": wizard, "attribute_count": len(attrs)})
    res["objects"].append(obj)
    desc = general.get("shortdesc") or None
    # I/O references
    io = {}
    for c, v in attrs.items():
        last = c.rsplit(".", 1)[-1]
        if last == "InputSource" and "." in c:
            io.setdefault(_attr_of(c, "InputSource"), {})["in"] = (c, v)
        elif last == "OutputDest" and "." in c:
            io.setdefault(_attr_of(c, "OutputDest"), {})["out"] = (c, v)
    for attr in sorted(io):
        full = "%s.%s" % (name, attr)
        ins, outs = io[attr].get("in"), io[attr].get("out")
        ik, ir = io_ref(ins[1]) if ins else (None, None)
        ok, orf = io_ref(outs[1]) if outs else (None, None)
        for kind, ref, col, direction in ((ik, ir, ins and ins[0], "input"), (ok, orf, outs and outs[0], "output")):
            if kind == "auto":
                res["gaps"].append({"where": "%s line %d" % (path, ln),
                                    "what": "%s.%s is %s (I/O auto assignment); the DI object and scan group are "
                                            "assigned in the IDE and are not in the file, so its PLC address is "
                                            "unknown" % (name, col, ref["raw"])})
            elif kind == "galaxy":
                res["galaxy_refs"].append({"object": name, "attribute": attr, "direction": direction,
                                           "reference": ref["raw"], "file": path, "row": ln})
        same = ik == "plc" and ok == "plc" and ir["raw"] == orf["raw"]
        base = {"platform": PLATFORM_GR, "file": path, "row": ln, "object_description": desc, "object": name,
                "attribute": attr, "template": template}
        if ik == "plc":
            res["tags"].append(compact(dict(base, name=full, plc_ref=_plc(ir), access="read/write" if same else "read",
                                            io="input and output" if same else "input")))
        if ok == "plc" and not same:
            res["tags"].append(compact(dict(base, name=full + " (output)", plc_ref=_plc(orf), access="read/write",
                                            io="output")))
    # alarms: group columns by prefix
    groups = {}
    for c, v in attrs.items():
        if "." not in c:
            continue
        pre, last = c.rsplit(".", 1)
        if last in GR_ALARM_FIELDS:
            groups.setdefault(pre, {})[last] = v
    for pre in sorted(groups):
        g = groups[pre]
        if not any((g.get(k) or "").strip() for k in ("Priority", "Limit", "Alarmed", "ActiveAlarmState")):
            continue
        segs = pre.split(".")
        if segs[-1] in GR_LIMITS:
            attr, cond = ".".join(segs[:-1]) or segs[-1], segs[-1]
            setpoint = _num(g.get("Limit"))
        else:
            attr = pre
            st = g.get("ActiveAlarmState")
            cond = "state alarm when %s" % st if st else "alarm condition of %s (type not stated in the file)" % pre
            setpoint = _num(st) if st else None
            if st and st.strip().lower() in ("true", "false"):
                setpoint = 1 if st.strip().lower() == "true" else 0
        alarmed = (g.get("Alarmed") or "").strip() or None
        if alarmed is not None and no(alarmed):
            continue
        msg = g.get("DescAttrName") or None
        msg_basis = None
        if msg and msg.lower().startswith("me."):
            target = msg[3:]
            if attrs.get(target):
                msg, msg_basis = attrs[target], "from %s.%s" % (name, target)
            else:
                msg_basis = "reference %s; its text is not in the file" % msg
        runtime_msg = None
        if not msg and desc:
            runtime_msg = "%s (the object's ShortDesc, which AVEVA shows when no alarm message is set)" % desc
        res["alarms"].append(compact({
            "name": "%s.%s" % (name, pre), "tag": "%s.%s" % (name, attr), "object": name, "platform": PLATFORM_GR,
            "file": path, "row": ln, "condition": cond, "setpoint": setpoint, "priority": _num(g.get("Priority")),
            "priority_scale": PRIORITY_SCALE, "category": g.get("Category"), "message": msg,
            "message_basis": msg_basis, "runtime_message": runtime_msg,
            "enabled": None if alarmed is not None else "not stated in the file (locked in the template or left at its "
                                                        "default)"}))
    # scripts
    scripts = {}
    for c, v in attrs.items():
        if "." not in c:
            continue
        pre, last = c.rsplit(".", 1)
        if last in GR_SCRIPT_TEXT and v.strip():
            scripts.setdefault(pre, {})[last] = unescape_script(v)
        elif last in ("Expression", "TriggerType", "TriggerPeriod") and v.strip():
            scripts.setdefault(pre, {})[last] = v
    for pre in sorted(scripts):
        sc = scripts[pre]
        for part in GR_SCRIPT_TEXT:
            if part in sc:
                res["scripts"].append(compact({"name": "%s.%s.%s" % (name, pre, part), "object": name, "script": pre,
                                               "part": part, "language": "quickscript", "text": sc[part],
                                               "trigger": sc.get("TriggerType"), "expression": sc.get("Expression"),
                                               "file": path, "line": ln}))


def _plc(ref):
    return {"device": ref["device"], "path": ref["path"], "scan_group": ref["scan_group"]}


def _gr_link(res):
    by_attr = {}
    for t in res["tags"]:
        key = ("%s.%s" % (t["object"], t["attribute"])).lower()
        by_attr.setdefault(key, []).append(t)
    for a in res["alarms"]:
        ts = by_attr.get(a["tag"].lower()) or []
        inp = [t for t in ts if t.get("io") != "output"]
        if inp:
            a["plc_ref"] = dict(inp[0]["plc_ref"])
    objs = dict((o["name"], o) for o in res["objects"])
    for s in res["scripts"]:
        o = objs.get(s["object"], {})
        s.update(quickscript_summary(s["text"], s["object"], o.get("container"), o.get("area")))


# --------------------------------------------------------------------------------------------- QuickScript

QS_KEYWORDS = {"if", "then", "else", "elseif", "endif", "end", "while", "for", "next", "to", "step", "dim", "as",
               "return", "exit", "and", "or", "not", "mod", "try", "catch", "endtry", "each", "in", "true", "false",
               "null", "nothing", "integer", "float", "double", "string", "boolean", "message", "discrete",
               "real", "object", "elapsedtime", "time", "me", "endwhile", "loop"}
QS_REF = re.compile(r"(?<![\w.\"])((?:[A-Za-z_][\w]*)(?:\[[^\]]*\])?(?:\.[A-Za-z_][\w]*(?:\[[^\]]*\])?)+)(?![\w(])")
QS_WRITE = re.compile(r"^\s*([A-Za-z_][\w]*(?:\[[^\]]*\])?(?:\.[A-Za-z_][\w]*(?:\[[^\]]*\])?)+)\s*=(?!=)")
QS_GUARD = re.compile(r"(?is)^\s*(?:(?:else)?if\b.*?\bthen|else)\s+(.+)$")
QS_SIDE = re.compile(r"(?i)\b(System\.(?:IO|Net|Data|Diagnostics)\.[\w.]+|SendKeys|StartApp|WWExecute|"
                     r"SQL\w*|LogMessage|ShowGraphic|CloseGraphic)\b")


def _strip_strings(line):
    return re.sub(r'"(?:[^"]|"")*"', '""', line)


def _strip_brace_comments(text):
    """Remove { ... } comments (they may span lines), leaving string literals alone and keeping line breaks."""
    out, i, n, depth, in_str = [], 0, len(text), 0, False
    while i < n:
        c = text[i]
        if depth == 0 and c == '"':
            in_str = not in_str
            out.append(c)
        elif in_str:
            out.append(c)
        elif c == "{":
            depth += 1
        elif c == "}" and depth:
            depth -= 1
        elif depth:
            if c == "\n":
                out.append(c)
        else:
            out.append(c)
        i += 1
    return "".join(out)


QS_BASIS = ("QuickScript .NET read as text by pattern, not by a full parser: a statement ends at ';', '=' assigns "
            "and '==' compares, a line starting with ' and anything in { } is a comment (AVEVA: QuickScript .NET "
            "operators; Script editing styles and syntax; Relative references)")
QS_RELATIVE = ("mycontainer", "myarea", "myplatform", "myengine", "myhost")


def quickscript_summary(text, obj, container=None, area=None):
    """Reads, writes and side effects of a QuickScript .NET body, read as text. `Me` is the owning object;
    `MyContainer` and `MyArea` are resolved from the instance's own Container and Area columns when the
    file gives them; `MyPlatform`, `MyEngine` and `MyHost` are kept as written (the file does not say)."""
    reads, writes, side, rel = set(), set(), set(), set()
    ctx = {"me": obj, "mycontainer": container or None, "myarea": area or None}
    for raw in _strip_brace_comments(text).split("\n"):
        s = raw.strip()
        if not s or s.startswith(("'", "\u2019")):
            continue
        code = _strip_strings(s)
        for stmt in code.split(";"):
            body = stmt
            while True:
                m = QS_GUARD.match(body)
                if not m:
                    break
                body = m.group(1)
            m = QS_WRITE.match(body)
            lhs_at = None
            if m and m.group(1).split(".")[0].lower() not in QS_KEYWORDS - {"me"}:
                lhs_at = len(stmt) - len(body) + m.start(1)
                writes.add(_rel(m.group(1), ctx, rel))
            for r in QS_REF.finditer(stmt):
                if r.start() == lhs_at:
                    continue
                head = r.group(1).split(".")[0].lower()
                if head in QS_KEYWORDS - {"me"} or head == "system":
                    continue
                reads.add(_rel(r.group(1), ctx, rel))
            for se in QS_SIDE.finditer(stmt):
                side.add(se.group(1))
    return {"reads": sorted(reads), "writes": sorted(writes), "side_effects": sorted(side),
            "relative_refs": sorted(rel), "reading": QS_BASIS}


def _rel(ref, ctx, rel):
    head, _, rest = ref.partition(".")
    h = head.lower()
    if h in ctx and ctx[h]:
        return "%s.%s" % (ctx[h], rest)
    if h in QS_RELATIVE:
        rel.add(ref)
    return ref


# --------------------------------------------------------------------------------------------- common

def read(path, text):
    kind = detect(text)
    if kind == "intouch-dbdump":
        return read_intouch(path, text)
    if kind == "galaxy-dump":
        return read_galaxy(path, text)
    return None


def plc_refs(res):
    """Flat list of PLC references for cross-referencing: {device, path, access, label, hmi_name, where}.

    access is 'read' or 'may_write' (a read/write tag, or a Galaxy OutputDest). Galaxy script writes are
    resolved through the written attribute's OutputDest and reported as 'write'."""
    out = []
    base = os.path.basename(res["file"])
    for t in res["tags"]:
        r = t.get("plc_ref")
        if not r:
            continue
        out.append({"device": r.get("device"), "path": r["path"], "access": "may_write" if t.get("access") == "read/write"
                    else "read", "label": t.get("description"), "hmi_name": t["name"],
                    "where": "%s line %d (%s)" % (base, t["row"], t["name"])})
    for a in res["alarms"]:
        r = a.get("plc_ref")
        if r:
            out.append({"device": r.get("device"), "path": r["path"], "access": "read", "label": a.get("message"),
                        "hmi_name": a["name"], "where": "%s line %d (alarm %s)" % (base, a["row"], a["name"])})
    if res["format"] == "galaxy-dump":
        outs = {}
        for t in res["tags"]:
            if t.get("io") in ("output", "input and output"):
                outs["%s.%s" % (t["object"].lower(), t["attribute"].lower())] = t["plc_ref"]
        for s in res["scripts"]:
            for w in s.get("writes", []):
                r = outs.get(w.lower())
                if r:
                    out.append({"device": r.get("device"), "path": r["path"], "access": "write", "label": None,
                                "hmi_name": w, "where": "%s line %d (script %s writes %s)" % (base, s["line"], s["name"], w)})
    return out
