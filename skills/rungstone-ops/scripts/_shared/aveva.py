"""aveva.py - read AVEVA InTouch DBDump CSV files and System Platform Galaxy dump CSV files as text.

Both are the vendor's own CSV export formats. Everything here follows AVEVA's public documentation
(AVEVA's documentation site); where that documentation is silent, the reader reports a gap instead of guessing.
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
  Attribute names used: `<attr>.InputSource`, `<attr>.OutputDest` (also written `.Output.Dest` on AVEVA's
  pages), alarm `.Priority`, `.DescAttrName`, `.Category`, `.Alarmed`, `.Limit`, `.ActiveAlarmState`,
  `.AlarmSourceAttr`, `<attr>.LimitAlarmed`, `.LimitAlarm.ValueDeadband`, `.LimitAlarm.TimeDeadband`,
  `.BooleanAlarm.TimeDeadband`, script `<script>.ExecuteText` (and StartupText, OnScanText, OffScanText,
  ShutdownText, DeclarationsText), `.Expression`, `.TriggerType`, `.TriggerPeriod`.  Every other column is
  reported as not read.

Alarms are never reported more enabled than the file says: a disabled alarm keeps `disabled: true`, and a
value that is not documented makes the alarm "possibly disabled" (`disabled_state`).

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
            return None  # a Galaxy dump starts each template with :TEMPLATE= before its :Tagname row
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

# Attributes AVEVA documents for each keyword (InTouch HMI: ":<keyword> keyword attributes" pages, page number first).
IT_ATTRS = {
    "ioaccess": ("315615", "adviseactive application ddeprotocol dfoflag failbackdeadband failoverdeadband failoverexpression fbdflag secadviseactive secapplication secddeprotocol sectopic topic"),
    "alarmgroup": ("315616", "comment dscalarmdisable dscalarminhibitor eventlogged eventloggingpriority group hialarmdisable hialarminhibitor hihialarmdisable hihialarminhibitor loalarmdisable loalarminhibitor loloalarmdisable loloalarminhibititor majdevalarmdisable majdevalarminhibitor mindevalarmdisable mindevalarminhibitor rocalarmdisable rocalarminhibitor"),
    "memorydisc": ("315619", "alarmackmodel alarmcomment alarmpri alarmstate comment dscalarmdisable dscalarminhibitor eventlogged eventloggingpriority group initialdisc logged offmsg onmsg retentivevalue symbolicname"),
    "iodisc": ("315620", "accessname alarmackmodel alarmcomment alarmpri alarmstate comment conversion dscalarmdisable dscalarminhibitor eventlogged eventloggingpriority group initialdisc itemname itemusetagname logged offmsg onmsg readonly retentivevalue symbolicname"),
    "memoryint": ("315621", "alarmackmodel alarmcomment alarmdevdeadband alarmvaluedeadband comment deadband devtarget engunits eventlogged eventloggingpriority group hialarmdisable hialarminhibitor hialarmpri hialarmstate hialarmvalue hihialarmdisable hihialarminhibitor hihialarmpri hihialarmstate hihialarmvalue initialvalue loalarmdisable loalarminhibitor loalarmpri loalarmstate loalarmvalue logdeadband logged loloalarmdisable loloalarminhibitor loloalarmpri loloalarmstate loloalarmvalue majdevalarmdisable majdevalarminhibitor majordevalarmpri majordevalarmstate majordevalarmvalue maxvalue mindevalarmdisable mindevalarminhibitor minordevalarmpri minordevalarmstate minordevalarmvalue minvalue retentivealarmparameters retentivevalue rocalarmdisable rocalarminhibitor rocalarmpri rocalarmstate rocalarmvalue roctimebase symbolicname"),
    "ioint": ("315622", "accessname alarmackmodel alarmcomment alarmdevdeadband alarmvaluedeadband comment conversion deadband devtarget engunits eventlogged eventloggingpriority group hialarmdisable hialarminhibitor hialarmpri hialarmstate hialarmvalue hihialarmdisable hihialarminhibitor hihialarmpri hihialarmstate hihialarmvalue initialvalue itemname itemusetagname loalarmdisable loalarminhibitor loalarmpri loalarmstate loalarmvalue logdeadband logged loloalarmdisable loloalarminhibitor loloalarmpri loloalarmstate loloalarmvalue majdevalarmdisable majdevalarminhibitor majordevalarmpri majordevalarmstate majordevalarmvalue maxeu maxraw mindevalarmdisable mindevalarminhibitor mineu minordevalarmpri minordevalarmstate minordevalarmvalue minraw readonly retentivealarmparameters retentivevalue rocalarmdisable rocalarminhibitor rocalarmpri rocalarmstate rocalarmvalue roctimebase symbolicname"),
    "memoryreal": ("315623", "alarmackmodel alarmcomment alarmdevdeadband alarmvaluedeadband comment deadband devtarget engunits eventlogged eventloggingpriority group hialarmdisable hialarminhibitor hialarmpri hialarmstate hialarmvalue hihialarmdisable hihialarminhibitor hihialarmpri hihialarmstate hihialarmvalue initialvalue loalarmdisable loalarminhibitor loalarmpri loalarmstate loalarmvalue logdeadband logged loloalarmdisable loloalarminhibitor loloalarmpri loloalarmstate loloalarmvalue majdevalarmdisable majdevalarminhibitor majordevalarmpri majordevalarmstate majordevalarmvalue maxvalue mindevalarmdisable mindevalarminhibitor minordevalarmpri minordevalarmstate minordevalarmvalue minvalue retentivealarmparameters retentivevalue rocalarmdisable rocalarminhibitor rocalarmpri rocalarmstate rocalarmvalue roctimebase symbolicname"),
    "ioreal": ("315624", "accessname alarmackmodel alarmcomment alarmdevdeadband alarmvaluedeadband comment conversion deadband devtarget engunits eventlogged eventloggingpriority group hialarmdisable hialarminhibitor hialarmpri hialarmstate hialarmvalue hihialarmdisable hihialarminhibitor hihialarmpri hihialarmstate hihialarmvalue initialvalue itemname itemusetagname loalarmdisable loalarminhibitor loalarmpri loalarmstate loalarmvalue logdeadband logged loloalarmdisable loloalarminhibitor loloalarmpri loloalarmstate loloalarmvalue majdevalarmdisable majdevalarminhibitor majordevalarmpri majordevalarmstate majordevalarmvalue maxeu maxraw mindevalarmdisable mindevalarminhibitor mineu minordevalarmpri minordevalarmstate minordevalarmvalue minraw readonly retentivealarmparameters retentivevalue rocalarmdisable rocalarminhibitor rocalarmpri rocalarmstate rocalarmvalue roctimebase symbolicname"),
    "memorymsg": ("315625", "alarmcomment comment eventlogged eventloggingpriority group initialmessage logged maxlength retentivevalue symbolicname"),
    "iomsg": ("315626", "accessname alarmcomment comment eventlogged eventloggingpriority group initialmessage itemname itemusetagname logged maxlength readonly retentivevalue symbolicname"),
    "groupvar": ("315627", "comment group symbolicname"),
    "historytrend": ("315628", "comment group symbolicname"),
    "tagid": ("315629", "comment group"),
    "indirectdisc": ("315630", "comment eventlogging eventloggingpriority group retentivevalue symbolicname"),
    "indirectanalog": ("315631", "comment eventlogging eventloggingpriority group retentivevalue symbolicname"),
    "indirectmsg": ("315632", "comment eventlogging eventloggingpriority group retentivevalue symbolicname"),
}
# Spellings in AVEVA's own example rows (Tagname dictionary import file format, 315605/315617) and its attribute
# table (315618), read as the attribute they name.
IT_ALIASES = {"initialdis": "initialdisc", "dconversion": "conversion", "loloalarminhibititor": "loloalarminhibitor"}
# Documented attributes Rungstone does not use (logging, retention, initial values, display ranges, failover).
IT_UNUSED = set("logged eventlogged eventlogging eventloggingpriority retentivevalue retentivealarmparameters initialdisc "
                "initialvalue initialmessage deadband logdeadband maxlength symbolicname adviseactive secadviseactive "
                "failoverdeadband dfoflag fbdflag failbackdeadband alarmackmodel".split())
# Default values from the Tag keyword attributes table (315618), used when a field is empty and no :KEYWORD=value
# default is in force.
IT_DEFAULTS = {"alarmpri": 1, "devtarget": 0}
for _l in ("lolo", "lo", "hi", "hihi"):
    IT_DEFAULTS[_l + "alarmpri"] = 1
    IT_DEFAULTS[_l + "alarmvalue"] = 0
for _l in ("minordev", "majordev", "roc"):
    IT_DEFAULTS[_l + "alarmpri"] = 1
    IT_DEFAULTS[_l + "alarmvalue"] = 0
ON_OFF = ("yes", "on", "no", "off")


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
    unused = set()
    seen = {}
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
                    defaults[IT_ALIASES.get(name.strip().lower(), name.strip().lower())] = value.strip().strip('"')
                continue
            if low == "reset":
                defaults = {}
                continue
            if low in IT_SECTIONS:
                section = low
                attrs = [IT_ALIASES.get(v.strip().lower(), v.strip().lower()) for v, _ in cells[1:]]
                page, known = IT_ATTRS[low]
                known = set(IT_ALIASES.get(k, k) for k in known.split())
                bad = [cells[i + 1][0].strip() for i, a in enumerate(attrs) if a and a not in known]
                if bad:
                    res["gaps"].append({"where": "%s line %d" % (path, ln),
                                        "what": "the :%s keyword row names attribute(s) AVEVA does not document for "
                                                ":%s (InTouch page %s): %s; their values were not read"
                                                % (key, _section_label(low), page, ", ".join(bad))})
                unused.update(a for a in attrs if a in IT_UNUSED)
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
                if v.startswith(";") and not quoted:
                    res["gaps"].append({"where": "%s line %d" % (path, ln),
                                        "what": "value %r for %s of %s starts with ';'; AVEVA documents ';' comment "
                                                "lines but not comments after a record, so the value was read as "
                                                "written" % (v, a, first)})
            else:
                v = defaults.get(a, "")
            rec[a] = v
        if len(cells) - 1 > len(attrs) and any(v for v, _ in cells[len(attrs) + 1:]):
            res["gaps"].append({"where": "%s line %d" % (path, ln),
                                "what": "record %s has more values than its keyword row names; the extra "
                                        "values were not read" % first})
        res["sections"][":" + _section_label(section)] = res["sections"].get(":" + _section_label(section), 0) + 1
        kind = "access" if section == "ioaccess" else "group" if section == "alarmgroup" else "tag"
        k = (kind, first.lower())
        if k in seen:
            res["gaps"].append({"where": "%s line %d" % (path, ln),
                                "what": "%s %s is defined again (first at line %d); both records are kept and each "
                                        "alarm is linked to its own row; the import would keep only one"
                                        % ({"access": "access name", "group": "alarm group"}.get(kind, "tag"), first,
                                           seen[k])})
        else:
            seen[k] = ln
        if section == "ioaccess":
            res["access_names"].append(_it_access(rec, path, res))
        elif section == "alarmgroup":
            res["alarm_groups"].append(_it_group(rec, path, res))
        else:
            _it_tag(section, rec, path, res)
    for sec, n in sorted(skipped.items()):
        res["gaps"].append({"where": path, "what": "%d record(s) under :%s not read" % (n, sec[1:])})
    if unused:
        res["gaps"].append({"where": path, "what": "documented attributes Rungstone does not use were read but not "
                                                   "reported: %s (logging, retention, initial values, value deadbands, "
                                                   "failover tuning and acknowledgement model)" % ", ".join(sorted(unused))})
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


def _bad(res, rec, attr, value, allowed, effect):
    res["gaps"].append({"where": "%s line %d" % (res["file"], rec["_line"]),
                        "what": "%s of %s is %r, which is not a documented value (%s); %s"
                                % (attr, rec["_name"], value, allowed, effect)})


def _it_access(rec, path, res):
    def proto(attr):
        v = (rec.get(attr) or "").strip()
        if not v:
            return None
        if v.lower() not in DDE_PROTOCOL:
            _bad(res, rec, {"ddeprotocol": "DDEProtocol", "secddeprotocol": "SecDDEProtocol"}[attr], v,
                 "No, Yes or MX", "the protocol is reported as written")
            return v
        return DDE_PROTOCOL[v.lower()]
    p, sp = proto("ddeprotocol"), proto("secddeprotocol")
    return compact({"name": rec["_name"], "application": rec.get("application"), "topic": rec.get("topic"),
                    "protocol": p, "advise_active_only": rec.get("adviseactive"),
                    "secondary_application": rec.get("secapplication"), "secondary_topic": rec.get("sectopic"),
                    "secondary_protocol": sp if rec.get("secapplication") or rec.get("sectopic") else None,
                    "failover_expression": rec.get("failoverexpression"), "file": path, "line": rec["_line"]})


IT_LABELS = {"loloalarmdisable": "LoLoAlarmDisable", "loalarmdisable": "LoAlarmDisable", "hialarmdisable": "HiAlarmDisable",
             "hihialarmdisable": "HiHiAlarmDisable", "mindevalarmdisable": "MinDevAlarmDisable",
             "majdevalarmdisable": "MajDevAlarmDisable", "rocalarmdisable": "RocAlarmDisable",
             "dscalarmdisable": "DSCAlarmDisable"}
GROUP_DISABLES = (("loloalarmdisable", "LoLo"), ("loalarmdisable", "Lo"), ("hialarmdisable", "Hi"),
                  ("hihialarmdisable", "HiHi"), ("mindevalarmdisable", "MinorDev"), ("majdevalarmdisable", "MajorDev"),
                  ("rocalarmdisable", "ROC"), ("dscalarmdisable", "Discrete"))


def _flag01(res, rec, attr):
    """An ...AlarmDisable value: True (1), False (0 or empty: AVEVA default 0) or 'unknown' for anything else."""
    v = (rec.get(attr) or "").strip()
    if v in ("", "0"):
        return False
    if v == "1":
        return True
    _bad(res, rec, IT_LABELS.get(attr, attr), v, "0 enabled, 1 disabled", "the alarm is treated as possibly disabled")
    return "unknown"


def _it_group(rec, path, res):
    flags = dict((k, _flag01(res, rec, a)) for a, k in GROUP_DISABLES)
    return compact({"name": rec["_name"], "parent": rec.get("group"), "comment": rec.get("comment"),
                    "disabled": [k for k, v in flags.items() if v is True],
                    "disabled_unknown": [k for k, v in flags.items() if v == "unknown"], "file": path,
                    "line": rec["_line"]})


def _yes_no(res, rec, attr, allowed=("yes", "no", "true", "false", "on", "off"), default=False, label=None):
    v = (rec.get(attr) or "").strip()
    if not v:
        return default
    if v.lower() not in allowed:
        _bad(res, rec, label or attr, v, "/".join(a.capitalize() for a in allowed), "read as %s" % ("Yes" if default else "No"))
        return default
    return v.lower() in ("yes", "true", "on")


class _Notes(list):
    """The defaults_applied notes of one alarm, plus which alarm fields they filled (defaulted)."""

    def __init__(self):
        list.__init__(self)
        self.defaulted = {}


# alarm field filled by each defaulted attribute (label as used in the notes)
DEFAULTED_FIELD = {"limit": "setpoint", "deviation percent": "setpoint", "rate": "setpoint", "priority": "priority",
                   "target": "target"}


def _value(rec, attr, notes, label):
    """A numeric attribute; an empty field takes AVEVA's documented default and says so."""
    v = rec.get(attr)
    if v in (None, "") and attr in IT_DEFAULTS:
        notes.append("%s: empty, AVEVA default %s applied" % (label, IT_DEFAULTS[attr]))
        notes.defaulted[DEFAULTED_FIELD.get(label, label)] = IT_DEFAULTS[attr]
        return IT_DEFAULTS[attr]
    return _num(v)


def _it_tag(section, rec, path, res):
    name = rec["_name"]
    kind = IT_SECTIONS[section]
    io = section in IT_IO
    ro = _yes_no(res, rec, "readonly", ("yes", "no"), label="ReadOnly")
    tag = {"name": name, "platform": PLATFORM_IT, "file": path, "row": rec["_line"], "data_type": kind,
           "description": rec.get("comment"), "alarm_group": rec.get("group"),
           "eng_units": rec.get("engunits"), "min_eu": _num(rec.get("mineu")), "max_eu": _num(rec.get("maxeu")),
           "min_raw": _num(rec.get("minraw")), "max_raw": _num(rec.get("maxraw")),
           "min_value": _num(rec.get("minvalue")), "max_value": _num(rec.get("maxvalue")),
           "conversion": rec.get("conversion"), "on_msg": rec.get("onmsg"), "off_msg": rec.get("offmsg")}
    if io:
        acc = rec.get("accessname")
        item = rec.get("itemname")
        use_tag = _yes_no(res, rec, "itemusetagname", ("yes", "no", "true", "false"), label="ItemUseTagname")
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
    msg = rec.get("alarmcomment") or None
    base = {"tag": name, "platform": PLATFORM_IT, "file": path, "row": rec["_line"], "group": rec.get("group"),
            "priority_scale": PRIORITY_SCALE, "ack_model": rec.get("alarmackmodel")}

    def add(alarm_name, cond, setpoint, pri_attr, dis_attr, inhibitor, notes, **extra):
        dis = _flag01(res, rec, dis_attr)
        a = dict(base, name=alarm_name, condition=cond, setpoint=setpoint,
                 priority=_value(rec, pri_attr, notes, "priority"), message=msg,
                 disabled=True if dis is True else None,
                 disabled_state="unknown: %s is %r" % (IT_LABELS.get(dis_attr, dis_attr), rec.get(dis_attr))
                 if dis == "unknown" else None,
                 inhibitor=inhibitor, defaults_applied=list(notes) or None,
                 defaulted=dict(notes.defaulted) or None, **extra)
        res["alarms"].append(compact(a))

    if section in IT_DISCRETE:
        state = (rec.get("alarmstate") or "").strip()
        if state.lower() in ("on", "off"):
            add("%s.Discrete" % name, "discrete: alarm when %s" % state, 1 if state.lower() == "on" else 0,
                "alarmpri", "dscalarmdisable", rec.get("dscalarminhibitor"), _Notes())
        elif state and state.lower() != "none":
            _bad(res, rec, "AlarmState", state, "On, Off or None", "the discrete alarm was not read")
    if section in IT_ANALOG:
        for lim, cond, dis in IT_LIMITS:
            st_attr = lim.lower() + "alarmstate"
            st = (rec.get(st_attr) or "").strip()
            if st and st.lower() not in ON_OFF:
                _bad(res, rec, lim + "AlarmState", st, "Yes/On or No/Off", "the %s alarm was not read" % lim)
                continue
            if st.lower() in ("yes", "on"):
                notes = _Notes()
                add("%s.%s" % (name, lim), cond, _value(rec, lim.lower() + "alarmvalue", notes, "limit"),
                    lim.lower() + "alarmpri", dis.lower(), rec.get(lim.lower() + "alarminhibitor"), notes,
                    deadband=_num(rec.get("alarmvaluedeadband")))
        for lim, short in (("Minor", "MinDev"), ("Major", "MajDev")):
            st = (rec.get(lim.lower() + "devalarmstate") or "").strip()
            if st and st.lower() not in ON_OFF:
                _bad(res, rec, lim + "DevAlarmState", st, "Yes/On or No/Off", "the %s deviation alarm was not read" % lim)
                continue
            if st.lower() in ("yes", "on"):
                notes = _Notes()
                add("%s.%sDev" % (name, lim), "%s deviation (percent) from target" % lim.lower(),
                    _value(rec, lim.lower() + "devalarmvalue", notes, "deviation percent"),
                    lim.lower() + "devalarmpri", short.lower() + "alarmdisable",
                    rec.get(short.lower() + "alarminhibitor"), notes,
                    target=_value(rec, "devtarget", notes, "target"), deadband=_num(rec.get("alarmdevdeadband")))
        st = (rec.get("rocalarmstate") or "").strip()
        if st and st.lower() not in ON_OFF:
            _bad(res, rec, "ROCAlarmState", st, "Yes/On or No/Off", "the rate-of-change alarm was not read")
        elif st.lower() in ("yes", "on"):
            notes = _Notes()
            tb = rec.get("roctimebase") or ""
            if tb and tb.lower() not in ("sec", "min", "hr"):
                _bad(res, rec, "ROCTimeBase", tb, "Sec, Min or Hr", "the time base is reported as written")
            if not tb:
                notes.append("time base: empty, AVEVA default Min applied")
                notes.defaulted["time base"] = "Min"
            add("%s.ROC" % name, "rate of change (percent per %s)" % (tb or "Min"),
                _value(rec, "rocalarmvalue", notes, "rate"), "rocalarmpri", "rocalarmdisable",
                rec.get("rocalarminhibitor"), notes)


def _it_link(res):
    """Attach access-name details to PLC references, flag access names the file does not define, and note
    (as experimental) alarms whose group has its own disable flag set for that alarm kind."""
    # a row with an empty name cannot be listed, linked or bound
    unnamed = sorted(t["row"] for t in res["tags"] if not t.get("name"))
    if unnamed:
        res["tags"] = [t for t in res["tags"] if t.get("name")]
        res["alarms"] = [a for a in res["alarms"] if a.get("tag")]
        res["gaps"].append({"where": res["file"], "what": "%d tag(s) with no name were not read (row %s%s)" % (
            len(unnamed), ", ".join(str(n) for n in unnamed[:5]), ", ..." if len(unnamed) > 5 else "")})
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
    by_row = dict(((t["name"].lower(), t["row"]), t) for t in res["tags"])
    for a in res["alarms"]:
        t = by_row.get((a["tag"].lower(), a["row"]))
        if t and t.get("plc_ref"):
            a["plc_ref"] = dict(t["plc_ref"])
        g = groups.get((a.get("group") or "").lower())
        kind = a["name"].rsplit(".", 1)[-1]
        if g and (kind in (g.get("disabled") or []) or kind in (g.get("disabled_unknown") or [])):
            a["group_disable"] = {"group": g["name"], "status": "experimental",
                                  "note": "the alarm group's own %s disable flag is %s; AVEVA's documentation lists the "
                                          "flag but does not say how it applies to the tags in the group"
                                          % (kind, "set" if kind in (g.get("disabled") or []) else "not a documented value")}


# --------------------------------------------------------------------------------------------- Galaxy dump

GR_GENERAL = ("area", "securitygroup", "container", "containedname", "aliasname", "iodevice", "shortdesc", "host",
              "executionrelatedobject", "executionrelativeorder")
GR_SCRIPT_TEXT = ("ExecuteText", "StartupText", "OnScanText", "OffScanText", "ShutdownText", "DeclarationsText")
GR_SCRIPT_OTHER = ("Expression", "TriggerType", "TriggerPeriod")
GR_LIMITS = ("HiHi", "Hi", "Lo", "LoLo")
# Alarm field attributes (System Platform OMI: Limit Alarms 266783, State alarm attributes 264919, Alarm field
# attributes 267698). Two-part suffixes first.
GR_ALARM_SUFFIX2 = {"LimitAlarm.ValueDeadband": "value_deadband", "LimitAlarm.TimeDeadband": "time_deadband",
                    "BooleanAlarm.TimeDeadband": "time_deadband"}
GR_ALARM_FIELDS = ("Priority", "DescAttrName", "Category", "Alarmed", "Limit", "ActiveAlarmState", "AlarmSourceAttr",
                   "LimitAlarmed")
AUTO = "---auto---"
WIZARD_MARKS = ("∞", "¥")  # infinity sign; yen sign is how the same byte shows in some code pages
FALLBACK_MSG = ("AVEVA's pages differ on the message shown when no alarm message attribute is set: the object's "
                "ShortDesc (Alarm field attributes, 267698) or the attribute description (Limit Alarms, 266783)")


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


def _io_col(c):
    """(attribute, 'in'|'out', column spelling) for an I/O column, else None.

    AVEVA's pages write the output column both as <attribute>.OutputDest and <attribute>.Output.Dest (I/O auto
    assignment, 248991); both are read."""
    for suffix, d in ((".InputSource", "in"), (".Input.InputSource", "in"), (".OutputDest", "out"),
                      (".Output.OutputDest", "out"), (".Output.Dest", "out")):
        if c.endswith(suffix) and len(c) > len(suffix):
            return c[: -len(suffix)], d, suffix[1:]
    return None


def read_galaxy(path, text):
    """Read a System Platform Galaxy dump CSV. Returns objects, tags (one per attribute with an I/O
    reference), alarms, scripts, galaxy-internal references and gaps."""
    res = {"format": "galaxy-dump", "file": path, "platform": PLATFORM_GR, "galaxy": None, "objects": [],
           "tags": [], "alarms": [], "scripts": [], "galaxy_refs": [], "gaps": [], "templates": {}}
    template, cols = None, None
    blob_cols = set()
    unread = {}
    seen = {}
    rows = []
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
        if first.lower() in seen:
            res["gaps"].append({"where": "%s line %d" % (path, ln),
                                "what": "instance %s appears again (first at line %d); both rows are kept and each "
                                        "row's alarms are linked to that row's own I/O" % (first, seen[first.lower()])})
        else:
            seen[first.lower()] = ln
        rows.append((first, template, row, ln))
    devices = set()
    for _, _, row, _ in rows:
        for c, v in row.items():
            if _io_col(c):
                k, r = io_ref(v)
                if k == "plc":
                    devices.add(r["device"].lower())
    for first, template, row, ln in rows:
        _gr_instance(first, template, row, path, ln, res, blob_cols, unread)
    res["_devices"] = devices
    for c in sorted(blob_cols):
        res["gaps"].append({"where": path, "what": "column %s holds an XML description whose layout AVEVA does not "
                                                   "document publicly; not read (user-defined attributes, extensions "
                                                   "or commands defined there are known only through their own "
                                                   "columns)" % c})
    for tpl in sorted(unread, key=lambda t: t or ""):
        cs = sorted(unread[tpl]["cols"] - unread[tpl]["used"])
        if not cs:
            continue
        res["gaps"].append({"where": path, "what": "template %s: %d column(s) not read (Rungstone reads I/O, alarm "
                                                   "and script attributes and the general columns): %s"
                                                   % (tpl, len(cs), ", ".join(cs))})
    res["gaps"].append({"where": path, "what": "attributes locked in a template are not in a Galaxy dump (AVEVA: only "
                                               "unlocked, configuration-time-writeable attributes are exported); I/O, "
                                               "alarm and script settings locked in a template were not read"})
    _gr_link(res)
    return res


def _gr_instance(name, template, row, path, ln, res, blob_cols, unread):
    general = {}
    attrs = {}
    wizard = {}
    used = set()
    for c, v in row.items():
        key = c.lower().replace(" ", "")
        if c[:1] in WIZARD_MARKS:
            wizard[c[1:]] = v
            attrs[c[1:]] = v
            continue
        if key in GR_GENERAL:
            general[key] = v
            used.add(c)
            continue
        if v.lstrip().startswith("<") and v.rstrip().endswith(">") and not v.lower().startswith("<iodevice>"):
            blob_cols.add(c)
            used.add(c)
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
        ic = _io_col(c)
        if ic:
            attr, d, spelling = ic
            io.setdefault(attr, {})[d] = (c, v, spelling)
            used.add(c)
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
            t = dict(base, name=full, plc_ref=_plc(ir), access="read/write" if same else "read",
                     io="input and output" if same else "input")
            if not outs:
                t["output"] = ("no output column in the file; an OutputDest locked in the template is not exported, "
                               "so a PLC write, if any, is not known")
            res["tags"].append(compact(t))
        if ok == "plc" and not same:
            t = dict(base, name=full + " (output)", plc_ref=_plc(orf), access="read/write", io="output")
            if outs[2] != "OutputDest":
                t["column_basis"] = "read from a %s column; AVEVA's pages write both OutputDest and Output.Dest" % outs[2]
            res["tags"].append(compact(t))
    # alarms: group columns by the attribute prefix
    groups, limit_feature = {}, {}
    for c, v in attrs.items():
        if c in used or "." not in c:
            continue
        hit = None
        for suf, field in GR_ALARM_SUFFIX2.items():
            if c.endswith("." + suf):
                hit = (c[: -len(suf) - 1], field, suf)
                break
        if hit:
            pre, field, suf = hit
            if suf.startswith("LimitAlarm."):
                limit_feature.setdefault(pre, {})[field] = v
            else:
                groups.setdefault(pre, {})[field] = v
            used.add(c)
            continue
        pre, last = c.rsplit(".", 1)
        if last == "LimitAlarmed":
            limit_feature.setdefault(pre, {})["LimitAlarmed"] = v
            used.add(c)
        elif last in GR_ALARM_FIELDS:
            groups.setdefault(pre, {})[last] = v
            used.add(c)
    for pre in sorted(groups):
        g = groups[pre]
        if not any((g.get(k) or "").strip() for k in ("Priority", "Limit", "Alarmed", "ActiveAlarmState",
                                                       "AlarmSourceAttr", "DescAttrName")):
            continue
        segs = pre.split(".")
        rec = {"object": name, "platform": PLATFORM_GR, "file": path, "row": ln, "name": "%s.%s" % (name, pre),
               "priority_scale": PRIORITY_SCALE, "category": g.get("Category"), "priority": _num(g.get("Priority"))}
        disabled_by = []
        if segs[-1] in GR_LIMITS and len(segs) > 1:
            attr, cond = ".".join(segs[:-1]), segs[-1]
            rec["setpoint"] = _num(g.get("Limit"))
            lf = limit_feature.get(attr, {})
            la = (lf.get("LimitAlarmed") or "").strip()
            if la and no(la):
                disabled_by.append("%s.LimitAlarmed is %s" % (attr, la))
            elif la and not yes(la):
                rec["disabled_state"] = "unknown: %s.LimitAlarmed is %r" % (attr, la)
            if lf.get("value_deadband"):
                rec["deadband"] = _num(lf["value_deadband"])
            if lf.get("time_deadband"):
                rec["time_deadband_s"] = _num(lf["time_deadband"])
        else:
            attr = pre
            st = g.get("ActiveAlarmState")
            cond = "state alarm when %s" % st if st else "alarm condition of %s (type not stated in the file)" % pre
            rec["setpoint"] = _num(st) if st else None
            if st and st.strip().lower() in ("true", "false"):
                rec["setpoint"] = 1 if st.strip().lower() == "true" else 0
            if g.get("time_deadband"):
                rec["time_deadband_s"] = _num(g["time_deadband"])
            src = (g.get("AlarmSourceAttr") or "").strip()
            if src:
                rec["alarm_source"] = src
        alarmed = (g.get("Alarmed") or "").strip()
        if alarmed and no(alarmed):
            disabled_by.append("%s.Alarmed is %s" % (pre, alarmed))
        elif alarmed and not yes(alarmed):
            rec["disabled_state"] = "unknown: %s.Alarmed is %r" % (pre, alarmed)
        unstated = []
        if not alarmed:
            unstated.append("%s.Alarmed" % pre)
        if segs[-1] in GR_LIMITS and len(segs) > 1 and not la:
            # LimitAlarmed switches the whole Limit Alarms feature [266783]; a value locked in the template is
            # left out of the dump, so a missing column says nothing about whether the feature is on
            unstated.append("%s.LimitAlarmed" % attr)
        if disabled_by:
            rec["disabled"] = True
            rec["disabled_basis"] = "; ".join(disabled_by)
        elif unstated and "disabled_state" not in rec:
            rec["enabled"] = "not stated in the file: %s not in the dump (locked in the template or left at its " \
                             "default, value unknown)" % " and ".join(unstated)
        msg = g.get("DescAttrName") or None
        if msg and msg.lower().startswith("me."):
            target = msg[3:]
            if attrs.get(target):
                rec["message"], rec["message_basis"] = attrs[target], "from %s.%s" % (name, target)
                used.add(target)
            else:
                rec["message_basis"] = "reference %s; its text is not in the file" % msg
        elif msg:
            rec["message"] = msg
        if not rec.get("message") and desc:
            rec["runtime_message"] = "%s (the object's ShortDesc; %s)" % (desc, FALLBACK_MSG)
        rec.update({"tag": "%s.%s" % (name, attr), "condition": cond})
        res["alarms"].append(compact(rec))
    # scripts
    scripts = {}
    for c, v in attrs.items():
        if c in used or "." not in c:
            continue
        pre, last = c.rsplit(".", 1)
        if last in GR_SCRIPT_TEXT:
            used.add(c)
            if v.strip():
                scripts.setdefault(pre, {})[last] = unescape_script(v)
        elif last in GR_SCRIPT_OTHER:
            used.add(c)
            if v.strip():
                scripts.setdefault(pre, {})[last] = v
    for pre in sorted(scripts):
        sc = scripts[pre]
        for part in GR_SCRIPT_TEXT:
            if part in sc:
                res["scripts"].append(compact({"name": "%s.%s.%s" % (name, pre, part), "object": name, "script": pre,
                                               "part": part, "language": "quickscript", "text": sc[part],
                                               "trigger": sc.get("TriggerType"), "expression": sc.get("Expression"),
                                               "file": path, "line": ln}))
    u = unread.setdefault(template, {"cols": set(), "used": set()})
    u["cols"].update(c for c in row if c[:1] not in WIZARD_MARKS)
    u["used"].update(used)


def _plc(ref):
    return {"device": ref["device"], "path": ref["path"], "scan_group": ref["scan_group"]}


def _gr_link(res):
    by_attr, by_name = {}, {}
    for t in res["tags"]:
        key = ("%s.%s" % (t["object"], t["attribute"])).lower()
        by_attr.setdefault((key, t["row"]), []).append(t)
        by_name.setdefault(key, []).append(t)
    devices = res.pop("_devices", set())
    for a in res["alarms"]:
        ts = by_attr.get((a["tag"].lower(), a["row"])) or []
        inp = [t for t in ts if t.get("io") != "output"]
        if inp:
            a["plc_ref"] = dict(inp[0]["plc_ref"])
        src = a.get("alarm_source")
        if not src:
            continue
        if src.lower().startswith("me."):
            target = by_attr.get((("%s.%s" % (a["object"], src[3:])).lower(), a["row"])) or []
        else:
            target = by_name.get(src.lower()) or []
        tin = [t for t in target if t.get("io") != "output"]
        parts = src.split(".")
        if tin and len(set(t["plc_ref"]["path"] for t in tin)) == 1:
            a["plc_ref"] = dict(tin[0]["plc_ref"])
            a["alarm_source_basis"] = "AlarmSourceAttr names %s, whose InputSource is in this file" % src
        elif len(parts) >= 3 and parts[0].lower() in devices:
            a["plc_ref"] = {"device": parts[0], "scan_group": parts[1], "path": ".".join(parts[2:])}
            a["alarm_source_basis"] = ("AlarmSourceAttr %s read as DIObject.ScanGroup.Item because %s is a DI object "
                                       "used by I/O references in this file" % (src, parts[0]))
        else:
            a.pop("plc_ref", None)
            res["galaxy_refs"].append({"object": a["object"], "attribute": a["tag"].split(".", 1)[-1],
                                       "direction": "alarm source", "reference": src, "file": a["file"],
                                       "row": a["row"]})
            res["gaps"].append({"where": "%s line %d" % (a["file"], a["row"]),
                                "what": "alarm %s takes its state from AlarmSourceAttr %s, which this file does not "
                                        "resolve to a PLC address" % (a["name"], src)})
    objs = dict(((o["name"], o["row"]), o) for o in res["objects"])
    for s in res["scripts"]:
        o = objs.get((s["object"], s["line"]), {})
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

def read(path, text, encoding=None):
    """Read either format; `encoding` is how the caller decoded the bytes (reported, since AVEVA does not say)."""
    kind = detect(text)
    if kind == "intouch-dbdump":
        res = read_intouch(path, text)
    elif kind == "galaxy-dump":
        res = read_galaxy(path, text)
    else:
        return None
    if encoding:
        res["encoding"] = encoding
        if not encoding.startswith("utf-8"):
            res["gaps"].append({"where": path, "what": "decoded as %s; AVEVA does not state the encoding of this "
                                                       "export, so check names with accented or non-Latin characters"
                                                       % encoding})
    return res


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
