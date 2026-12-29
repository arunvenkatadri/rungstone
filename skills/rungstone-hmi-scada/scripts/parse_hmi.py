"""
parse_hmi.py - inventory HMI/SCADA exports into compact JSON.

Reads (format detected from content):
  * FactoryTalk View ME/SE display XML exports (<gfx> ...): objects, captions,
    connections, animations, button actions (momentary/maintained/latched,
    numeric input, goto display, ME press/release commands)
  * Ignition: tag exports (tags.json, or 7.x/8.x tag XML), alarm configs on
    tags, UDT instances with parameter-bound OPC paths, reference/derived
    source tags, tag event scripts, Perspective view.json (components,
    tag/expression bindings, event scripts, navigation), Vision window XML
    (generic scan), and the project export (.zip, or the project folder):
    project.json, resource.json, views, .py scripts, named-query SQL.  Binary
    or serialized resources (Vision windows, data.bin) are listed as gaps;
    other JSON resources are scanned for tag paths and scripts, marked
    experimental.
  * WinCC (Comfort/Advanced/Unified) tag and alarm exports as CSV or XLSX
    (HMI tags, discrete/analog alarms), generic WinCC/Openness XML (scan)
  * AVEVA InTouch DBDump CSV (access names, alarm groups, every tag type,
    I/O addresses, alarm limits and priorities) and System Platform Galaxy
    dump CSV (instances, I/O references, limit and state alarms, object
    scripts read as text); see _shared/aveva.py
  * generic tag database CSVs (FactoryTalk tag export, etc.)
  * scripts as TEXT ONLY: VBScript/VBA, Python/Jython, JavaScript.  Never run.

Output: {"screens": [...], "tags": [...], "alarms": [...], "scripts": [...],
         "refs": [...aggregated PLC references with readers/writers...],
         "aveva": [...access names, alarm groups, Galaxy objects per file...],
         "warnings": [...], "gaps": [...everything not read, with the reason...],
         "ignition_projects": [...], "experimental": [...]}

Every PLC reference is reported as {device, path, norm}.  Ignition tag paths
used by views/scripts are resolved through any tag export passed in the same
run (tag path -> OPC item path -> PLC tag).

Usage:
  python3 parse_hmi.py FILE_OR_DIR [...] [-o out.json] [--pretty]
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hmi_common as hc  # noqa: E402
from _shared import ignition, linear_re, safe_xml  # noqa: E402
from _shared import aveva  # noqa: E402
from _shared import textdecode  # noqa: E402

FT_WRITERS = {
    "momentarypushbutton": "momentary (1 while pressed, 0 on release)",
    "maintainedpushbutton": "toggle (maintained)",
    "latchedpushbutton": "set 1 (latched until PLC handshake resets it)",
    "interlockedpushbutton": "write button value",
    "multistatepushbutton": "write next state value",
    "numericinput": "write numeric entry",
    "numericinputenable": "write numeric entry",
    "numericinputcursorpoint": "write numeric entry",
    "stringinput": "write string entry",
    "stringinputenable": "write string entry",
    "rampbutton": "ramp value up/down",
    "slider": "write slider value",
}
FT_READERS = ("numericdisplay", "stringdisplay", "multistateindicator", "listindicator", "symbolindicator",
              "bargraph", "gauge", "trend", "alarmbanner", "alarmsummary", "indicator", "display")
FT_SKIP = {"displaysettings", "state", "states", "connection", "connections", "animations", "parameters"}
IGN_WRITE_COMPONENTS = ("input", "toggle", "slider", "checkbox", "dropdown", "numeric-entry", "text-field", "switch")
SIDE_EFFECT_RE = re.compile(r"(?i)(system\.db\.\w+|system\.net\.\w+|system\.util\.execute|system\.file\.write\w*|"
                            r"CreateObject\s*\(|Shell\s*\(|WScript\.Shell|system\.opc\.write\w*|ExecuteCommand|"
                            r"LogDiagnosticsMessage|MsgBox|system\.gui\.\w+|system\.nav\.\w+|ShowDisplay|Display\s+\w)")

ALARM_COL_HINTS = ("alarm text", "trigger tag", "alarm class", "alarmtext", "trigger", "alarm message")
HISTORY_TIME_HINTS = ("eventtime", "event time", "timestamp", "time", "date/time", "datetime", "activetime")
HISTORY_STATE_HINTS = ("state", "event", "eventtype", "transition", "status")


# FactoryTalk command verbs on button actions (word list, not a regex alternation)
ACTION_VERBS = ("set", "toggle", "display", "abort", "invoke")
ACTION_RE = re.compile(r"^\s*([A-Za-z]+)\s+(.*)$")

def ref_dicts(text, access):
    out = []
    for r in hc.find_refs(text or ""):
        out.append({"device": r["device"], "path": r["path"], "norm": hc.norm_path(r["path"]), "kind": r["kind"],
                    "access": access})
    return out


# --------------------------------------------------------------------------
# FactoryTalk View display XML
# --------------------------------------------------------------------------

def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def nearest_text(obj, texts):
    """Text object on the same row to the left (or directly above) - by position; else None."""
    ox, oy = _num(obj.attrib.get("left")), _num(obj.attrib.get("top"))
    if ox is None or oy is None:
        return None
    best, bestd = None, None
    for t in texts:
        tx, ty = _num(t.attrib.get("left")), _num(t.attrib.get("top"))
        if tx is None or ty is None:
            continue
        if abs(ty - oy) <= 12 and tx < ox:
            d = ox - tx
        elif 0 < oy - ty <= 40 and abs(tx - ox) <= 60:
            d = 1000 + (oy - ty)
        else:
            continue
        if bestd is None or d < bestd:
            best, bestd = t, d
    return best


def ft_display(path, root, warnings):
    settings = None
    for c in root.iter():
        if hc.lname(c).lower() == "displaysettings":
            settings = c
            break
    name = (settings.attrib.get("title") if settings is not None else None) or os.path.splitext(os.path.basename(path))[0]
    objects = []

    def visit(el, group, group_labels):
        for c in list(el):
            ln = hc.lname(c)
            low = ln.lower()
            if low in FT_SKIP:
                continue
            if low == "group":
                labels = [x for x in list(c) if hc.lname(x).lower() == "text" and x.attrib.get("caption")]
                visit(c, c.attrib.get("name"), labels)
                continue
            if "name" not in c.attrib:
                visit(c, group, group_labels)
                continue
            obj = {"name": c.attrib.get("name"), "type": ln, "group": group}
            for k in ("left", "top", "width", "height"):
                if c.attrib.get(k):
                    obj.setdefault("position", {})[k] = c.attrib[k]
            caption = c.attrib.get("caption")
            states = []
            for s in c.iter():
                if hc.lname(s).lower() == "state" and s.attrib.get("caption"):
                    states.append("%s=%s" % (s.attrib.get("stateId", len(states)), s.attrib["caption"]))
            if caption:
                obj["label"], obj["label_source"] = caption, "caption"
            elif states:
                obj["label"], obj["label_source"] = "; ".join(states), "state captions"
            elif low != "text":
                near = nearest_text(c, group_labels or [x for x in list(el) if hc.lname(x).lower() == "text" and x.attrib.get("caption")])
                if near is not None:
                    obj["label"], obj["label_source"] = near.attrib["caption"], "adjacent text (inferred association)"
            if states:
                obj["states"] = states
            bindings = []
            writer_action = FT_WRITERS.get(low)
            for conn in c.iter():
                cl = hc.lname(conn).lower()
                expr = conn.attrib.get("expression")
                if not expr:
                    continue
                if cl == "connection":
                    prop = conn.attrib.get("name", "Value")
                    access = "write" if writer_action and prop.lower() in ("value", "value1", "tag") else "read"
                    bindings.append({"property": prop, "expression": expr, "refs": ref_dicts(expr, access)})
                elif cl.startswith("animate") or cl.endswith("animation"):
                    bindings.append({"property": hc.lname(conn), "expression": expr, "refs": ref_dicts(expr, "read")})
            for k, v in c.attrib.items():
                if k in ("pressAction", "releaseAction", "repeatAction", "pressCommand", "releaseCommand"):
                    m = ACTION_RE.match(v)
                    if m and m.group(1).lower() not in ACTION_VERBS:
                        m = None
                    bindings.append({"property": k, "expression": v,
                                     "refs": ref_dicts(v, "write" if m and m.group(1).lower() in ("set", "toggle") else "read")})
            if bindings:
                obj["bindings"] = bindings
            actions = []
            if writer_action:
                tgt = [r for b in bindings for r in b["refs"] if r["access"] == "write"]
                actions.append({"kind": writer_action, "targets": sorted(set(r["path"] for r in tgt))})
                for lim in ("minimum", "maximum"):
                    if c.attrib.get(lim):
                        actions[-1][lim] = c.attrib[lim]
            if low == "gotodisplaybutton" or c.attrib.get("display"):
                actions.append({"kind": "navigate", "display": c.attrib.get("display")})
            if low == "closedisplaybutton":
                actions.append({"kind": "close display"})
            if actions:
                obj["actions"] = actions
            if low in FT_READERS or any(low.startswith(r) for r in FT_READERS):
                obj["role"] = "indicator"
            elif writer_action:
                obj["role"] = "operator input"
            elif low == "text":
                obj["role"] = "static text"
            else:
                obj["role"] = "graphic"
            objects.append(obj)
            visit(c, group, group_labels)

    visit(root, None, [])
    return {"name": name, "file": path, "platform": "FactoryTalk View", "objects": objects}


# --------------------------------------------------------------------------
# Ignition
# --------------------------------------------------------------------------

OPC_FULL_RE = re.compile(r"^\s*(?:ns=\d+;s=)?(?:\[([^\]]+)\])?(.+?)\s*$")


def ign_opc(item):
    """PLC reference of an OPC item path; the whole path after ns=N;s=[Device] is the address (it may hold spaces)."""
    m = OPC_FULL_RE.match(item or "")
    if not m or not m.group(2):
        return None
    if not item.strip().startswith("ns=") and not m.group(1):
        return {"device": None, "path": item.strip(), "norm": hc.norm_path(item.strip())}
    return {"device": m.group(1), "path": m.group(2), "norm": hc.norm_path(m.group(2))}


def add_relative_refs(sc, text, folder):
    """Tag event scripts may use [.] and [~] paths (Ignition Tag Paths page): resolve them against the tag's folder."""
    for line in text.splitlines():
        if line.strip().startswith("#"):
            continue
        write = bool(hc.WRITE_LINE_RE.search(line))
        for m in re.finditer(r"[\"']\[[.~]\]([^\"']*)[\"']", line):
            raw = m.group(0)[1:-1]
            res = ignition.relative_path(raw, folder.split("/") if folder else [])
            key = "writes" if write else "reads"
            if res is None:
                sc.setdefault("non_plc_or_unresolved", []).append(raw)
            elif "[~]" + res not in sc[key]:
                sc[key].append("[~]" + res)


def ign_tags_json(path, data, tag_map, warnings, types=None):
    """Ignition tag JSON export -> (tags, alarms, scripts, gaps, definitions) in the shared HMI record shape.
    types: UDT definitions from every tag export of the run (ignition.collect_types).
    definitions: UDT definitions and their members, which are not tags on the gateway: they are kept apart from
    the live tags, with their alarms and event scripts inside each record, and give no PLC reference."""
    got = ignition.read_tags(path, data, types)
    tags, alarms, scripts, defs = [], [], [], []
    for g in got["tags"]:
        full = g["name"]
        if g.get("tag_type") in ("UdtInstance", "UdtType"):
            rec = hc_compact({"name": full, "platform": "Ignition", "file": path, "tag_type": g["tag_type"],
                              "udt_type": g.get("udt_type"), "udt_definition": g.get("udt_definition"),
                              "parent_type": g.get("parent_type"), "parameters": g.get("parameters")})
            (defs if g.get("udt_definition") else tags).append(rec)
            continue
        if g.get("udt_definition"):
            defs.append(hc_compact({
                "name": full, "platform": "Ignition", "file": path, "udt_definition": g["udt_definition"],
                "data_type": g.get("data_type"), "value_source": g.get("value_source"),
                "description": g.get("documentation") or g.get("tooltip"), "read_only": g.get("read_only"),
                "opc_item_path": g.get("opc_item_path"), "definition_binding": g.get("definition_binding"),
                "source_tag_path": g.get("source_tag_path"), "expression": g.get("expression"), "notes": g.get("notes"),
                "alarms": g.get("alarms"),
                "event_scripts": [{"event": ev.get("event"), "lines": ev["script"].count("\n") + 1}
                                  for ev in g.get("event_scripts", [])] or None}))
            continue
        plc = ign_opc(g["opc_item_path"]) if g.get("opc_item_path") and not g.get("opc_unresolved") else None
        if plc:
            tag_map[full.lower()] = plc
        ro = bool(g.get("read_only"))
        t = {"name": full, "platform": "Ignition", "file": path, "data_type": g.get("data_type"),
             "value_source": g.get("value_source"), "description": g.get("documentation") or g.get("tooltip"),
             "access": "read" if ro else "read/write", "plc_ref": plc, "udt_instance": g.get("udt_instance"),
             "opc_item_path_binding": g.get("opc_item_path_binding"), "opc_unresolved": g.get("opc_unresolved"),
             "source_tag": g.get("source_tag"), "expression": g.get("expression"), "query": g.get("query"),
             "notes": g.get("notes"), "tag_enabled": g.get("tag_enabled"), "udt_definition": g.get("udt_definition"),
             "definition_binding": g.get("definition_binding")}
        tags.append(hc_compact(t))
        for a in g.get("alarms", []):
            alarms.append(hc_compact({
                "name": a.get("name"), "tag": full, "plc_ref": plc, "platform": "Ignition", "file": path,
                "condition": a.get("mode"), "setpoint": a.get("setpoint"), "setpoint_b": a.get("setpoint_b"),
                "priority": a.get("priority"), "message": a.get("label") or a.get("display_path") or a.get("name"),
                "notes": a.get("notes"), "deadband": a.get("deadband"), "on_delay_s": a.get("on_delay_s"),
                "off_delay_s": a.get("off_delay_s"), "bound": a.get("bound"), "disabled": a.get("disabled"),
                "disabled_basis": a.get("disabled_basis"), "disabled_state": a.get("disabled_state"),
                "status": a.get("status"), "reading": a.get("reading")}))
        for ev in g.get("event_scripts", []):
            sc = script_summary(ev["script"], "tag %s %s" % (full, ev.get("event")), "python")
            sc.update({"file": path, "lines": ev["script"].count("\n") + 1, "tag": full, "event": ev.get("event"),
                       "text": ev["script"]})  # embedded in the tag export: no file line of its own
            if g.get("udt_definition"):
                sc["udt_definition"] = g["udt_definition"]  # [.] paths are relative to each instance, not resolved
            else:
                add_relative_refs(sc, ev["script"], g.get("folder", ""))
            scripts.append(sc)
    return tags, alarms, scripts, got["gaps"], defs


def ign_tags_xml(path, root, tag_map):
    tags = []

    def walk(el, folder):
        for c in list(el):
            if hc.lname(c) == "Tag":
                name = c.attrib.get("name")
                props = dict((p.attrib.get("name", "").lower(), (p.text or "").strip()) for p in list(c)
                             if hc.lname(p) == "Property")
                ttype = (c.attrib.get("type") or props.get("tagtype") or "").lower()
                full = "/".join([f for f in folder + [name or ""] if f])
                if ttype in ("folder",):
                    walk(c, folder + [name])
                    continue
                opc = props.get("opcitempath")
                plc = None
                if opc:
                    r = hc.OPC_RE.search(opc)
                    plc = {"device": r.group(1), "path": r.group(2)} if r else {"device": None, "path": opc}
                    plc["norm"] = hc.norm_path(plc["path"])
                    tag_map[full.lower()] = plc
                tags.append(hc_compact({"name": full, "platform": "Ignition", "file": path, "plc_ref": plc,
                                        "data_type": props.get("datatype"), "description": props.get("documentation")}))
                walk(c, folder + [name])
            else:
                walk(c, folder)

    walk(root, [])
    return tags


def ign_view(path, data, warnings, name=None):
    name = name or os.path.splitext(os.path.basename(path))[0]
    if name == "view":
        name = os.path.basename(os.path.dirname(os.path.abspath(path))) or name
    objects = []

    def comp(c, parent):
        ctype = c.get("type", "")
        meta = c.get("meta", {}) or {}
        props = c.get("props", {}) or {}
        obj = {"name": meta.get("name"), "type": ctype, "group": parent}
        if c.get("position"):
            obj["position"] = c["position"]
        label = props.get("text") if isinstance(props.get("text"), str) else None
        if label:
            obj["label"], obj["label_source"] = label, "props.text"
        bindings = []
        writer = any(w in ctype for w in IGN_WRITE_COMPONENTS)
        for prop, cfg in (c.get("propConfig") or {}).items() if isinstance(c.get("propConfig"), dict) else []:
            b = cfg.get("binding") if isinstance(cfg, dict) else None
            if not isinstance(b, dict):
                continue
            btype = b.get("type")
            conf = b.get("config", {}) or {}
            if btype == "tag":
                tp = conf.get("tagPath", "")
                acc = "write" if conf.get("bidirectional") or (writer and prop.endswith(".value")) else "read"
                bindings.append({"property": prop, "binding": "tag", "ignition_path": tp, "access": acc})
            elif btype == "expression":
                ex = conf.get("expression", "")
                paths = [m.group(0) for m in re.finditer(r"\{(\[[^\]]*\][^}]+)\}", ex)]
                bindings.append({"property": prop, "binding": "expression", "expression": ex,
                                 "ignition_paths": [p.strip("{}") for p in paths], "access": "read"})
            else:
                bindings.append({"property": prop, "binding": btype, "config": conf, "access": "read"})
        actions = []
        for evgroup in (c.get("events") or {}).values() if isinstance(c.get("events"), dict) else []:
            for evname, h in (evgroup.items() if isinstance(evgroup, dict) else []):
                for hh in (h if isinstance(h, list) else [h]):
                    if not isinstance(hh, dict) or not isinstance(hh.get("type"), str) or not hh.get("type"):
                        # not the documented handler layout ({type, config}): named, not read
                        actions.append({"kind": "handler not read", "event": evname})
                        warnings.append("%s: %s event %s is not in the handler layout Rungstone reads (type and "
                                        "config); not read" % (path, obj["name"], evname))
                        continue
                    t = hh.get("type")
                    conf = hh.get("config", {}) if isinstance(hh.get("config"), dict) else {}
                    if t == "script":
                        sc = script_summary(conf.get("script", ""), "%s.%s" % (obj["name"], evname), "python")
                        actions.append({"kind": "script", "event": evname, "writes": sc["writes"], "reads": sc["reads"],
                                        "side_effects": sc["side_effects"]})
                    elif t == "nav":
                        actions.append({"kind": "navigate", "event": evname, "page": conf.get("page") or conf.get("view")})
                    elif t == "popup":
                        actions.append({"kind": "popup", "event": evname, "view": conf.get("viewPath")})
                    else:
                        actions.append({"kind": t, "event": evname})
        if bindings:
            obj["bindings"] = bindings
        if actions:
            obj["actions"] = actions
        obj["role"] = "operator input" if (writer or any(a["kind"] == "script" and a.get("writes") for a in actions)) \
            else "indicator" if bindings else "static text" if label else "container" if c.get("children") else "graphic"
        objects.append(hc_compact(obj))
        for ch in c.get("children", []) or []:
            if isinstance(ch, dict):
                comp(ch, obj["name"])

    comp(data.get("root", {}), None)
    return {"name": name, "file": path, "platform": "Ignition Perspective", "objects": objects,
            "_scripts": view_scripts(path, name, data)}


VIEW_SCRIPT_READING = ("experimental: the script kind (property change script, script transform, message handler, "
                       "custom method) is named in the Perspective manual, but the view.json keys it is read from are "
                       "not shown there")


def view_scripts(path, view, data):
    """Perspective scripts other than component event scripts (those are read as actions): property change
    scripts (propConfig.<prop>.onChange.script), script transforms (binding.transforms[].code), message handlers
    and custom methods (scripts.messageHandlers / scripts.customMethods), and any other string under a key named
    script or code. Read as Python text, marked experimental."""
    out = []

    def where(stack):
        return "/".join(str(x) for x in stack)

    def walk(o, stack, comp):
        if isinstance(o, dict):
            if isinstance(o.get("meta"), dict) and o["meta"].get("name"):
                comp = o["meta"]["name"]
            for k, v in o.items():
                st = stack + [k]
                if isinstance(v, str) and k in ("script", "code") and v.strip():
                    if "events" in stack:
                        continue  # component event scripts: read in ign_view as actions
                    if "onChange" in stack:
                        kind = "property change script on %s" % stack[stack.index("onChange") - 1]
                    elif "transforms" in stack:
                        kind = "script transform on %s" % stack[stack.index("binding") - 1] if "binding" in stack \
                            else "script transform"
                    elif "messageHandlers" in stack:
                        kind = "message handler %s" % o.get("messageType", "")
                    elif "customMethods" in stack:
                        kind = "custom method %s" % o.get("name", "")
                    else:
                        kind = "script at %s" % where(st)
                    sc = script_summary(v, "%s:%s %s" % (view, comp or "root", kind.strip()), "python")
                    sc.update({"file": path, "lines": v.count("\n") + 1, "status": "experimental", "text": v,
                               "reading": VIEW_SCRIPT_READING, "pointer": where(st),
                               "kind": next((k for k in ("property change script", "script transform",
                                                         "message handler", "custom method") if kind.startswith(k)),
                                            "other view script")})
                    out.append(sc)
                else:
                    walk(v, st, comp)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, stack + [i], comp)

    walk(data, [], None)
    return out


# --------------------------------------------------------------------------
# Scripts (text only)
# --------------------------------------------------------------------------

def script_summary(text, name, lang):
    reads, writes, side = [], [], []
    var_ref = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(("'", "#", "//")) or re.match(r"(?i)^rem\b", s):
            continue
        found = []
        for m in hc.FT_SCRIPT_ITEM_RE.finditer(s):
            found.append(m.group(1))
        for m in re.finditer(r"\"([^\"]+)\"|'([^']+)'", s):
            q = m.group(1) or m.group(2)
            if hc.IGN_PATH_RE.fullmatch(q.strip()) or hc.BRACED_RE.search(q) or hc.OPC_RE.search(q) or \
                    hc.SLC_RE.fullmatch(q.strip()):
                if q not in found:
                    found.append(q)
        vm = re.match(r"(?i)^(?:set\s+)?(\w+)\s*=\s*.*?(?:Item|Tags|SmartTags)\s*\(\s*\"([^\"]+)\"\s*\)\s*$", s)
        if vm:
            var_ref[vm.group(1).lower()] = vm.group(2)
            continue
        wm = re.match(r"(?i)^(\w+)\.value\s*=(?!=)", s)
        if wm and wm.group(1).lower() in var_ref:
            writes.append(var_ref[wm.group(1).lower()])
            continue
        rm = re.search(r"(?i)\b(\w+)\.value\b", s)
        if rm and rm.group(1).lower() in var_ref:
            reads.append(var_ref[rm.group(1).lower()])
        is_write = bool(hc.WRITE_LINE_RE.search(s))
        for f in found:
            (writes if is_write else reads).append(f)
        for m in SIDE_EFFECT_RE.finditer(s):
            side.append(m.group(1))
    uniq = lambda xs: sorted(set(xs))
    return {"name": name, "language": lang, "reads": uniq(reads), "writes": uniq(writes), "side_effects": uniq(side)}


def parse_script_file(path, text):
    ext = os.path.splitext(path)[1].lower()
    lang = {".vbs": "vbscript", ".vba": "vba", ".bas": "vba", ".vb": "vb", ".py": "python", ".jy": "python",
            ".js": "javascript"}.get(ext, "text")
    blocks = []
    if lang in ("vbscript", "vba", "vb"):
        rx = re.compile(r"(?im)^[^\S\n]*(?:private\s+|public\s+)?(sub|function)\s+(\w+)")
        ends = re.compile(r"(?im)^[^\S\n]*end\s+(sub|function)\b")
    elif lang == "python":
        rx = re.compile(r"(?m)^def\s+(\w+)()")
        ends = None
    else:
        rx = re.compile(r"(?m)^[^\S\n]*function\s+(\w+)()")
        ends = None
    starts = list(rx.finditer(text))
    if not starts:
        blocks.append(("(file)", text, 1))
    else:
        # a block's text starts at the blank lines above it, in Python at its def
        begins = [m.start() if lang == "python" else linear_re.first_blank_line(text, m.start()) for m in starts]
        head = text[:begins[0]]
        if head.strip() and re.search(r"[A-Za-z]", re.sub(r"(?m)^[^\S\n]*('|#|//).*$", "", head)):
            blocks.append(("(module level)", head, 1))
        for i, m in enumerate(starts):
            end = begins[i + 1] if i + 1 < len(starts) else len(text)
            body = text[begins[i]:end]
            if ends:
                e = ends.search(body)
                if e:
                    body = body[:e.end()]
            nm = m.group(2) if lang in ("vbscript", "vba", "vb") else m.group(1)
            blocks.append((nm, body, text.count("\n", 0, begins[i]) + 1))
    out = []
    for nm, body, line in blocks:
        s = script_summary(body, nm, lang)
        s.update({"file": path, "line": line, "lines": body.count("\n") + 1})
        out.append(s)
    return out


# --------------------------------------------------------------------------
# CSV / XLSX tag and alarm databases
# --------------------------------------------------------------------------

def header_index(rows):
    for i, row in enumerate(rows[:30]):
        low = [c.strip().strip(";").lower() for c in row]
        if len([c for c in low if c]) >= 2 and any(c in low for c in (
                "name", "tag name", "tagname", "tag", "address", "plc tag", "alarm text", "trigger tag", "alarmname",
                "alarm", "eventtime", "timestamp", "opcitempath", "connection")):
            return i, low
    return None, None


def table_kind(header):
    h = set(header)
    if any(x in h for x in HISTORY_TIME_HINTS) and any(x in h for x in HISTORY_STATE_HINTS):
        return "alarm-history"
    if any(any(hint in c for hint in ALARM_COL_HINTS) for c in header):
        return "alarms"
    return "tags"


def rows_to_records(path, rows, platform_hint, warnings):
    hi, header = header_index(rows)
    if hi is None:
        warnings.append("%s: no recognisable header row" % path)
        return "unknown", [], []
    kind = table_kind(header)

    def col(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    tags, alarms = [], []
    if kind == "alarm-history":
        return kind, [], []
    if kind == "alarms":
        ci = dict(name=col("name", "alarm name", "alarmname", "id"), text=col("alarm text", "alarmtext", "message", "alarm message", "text"),
                  cls=col("alarm class", "class", "priority", "severity"), trig=col("trigger tag", "trigger", "tag", "tag name"),
                  bit=col("trigger bit", "bit"), info=col("info text", "infotext", "notes", "help"),
                  lim=col("limit", "setpoint", "threshold"), cond=col("limit mode", "condition", "mode", "type"))
        for n, r in enumerate(rows[hi + 1:], start=hi + 2):
            g = lambda k: r[ci[k]].strip() if ci[k] is not None and ci[k] < len(r) and r[ci[k]].strip() else None
            if not any(x.strip() for x in r):
                continue
            trig = g("trig")
            refs = ref_dicts(trig or "", "read")
            alarms.append(hc_compact({"name": g("name"), "tag": trig, "trigger_bit": g("bit"), "condition": g("cond"),
                                      "setpoint": g("lim"), "priority": g("cls"), "message": g("text"),
                                      "notes": g("info"), "platform": platform_hint, "file": path, "row": n,
                                      "plc_ref": ({"device": refs[0]["device"], "path": refs[0]["path"], "norm": refs[0]["norm"]}
                                                  if refs else None)}))
        return kind, tags, alarms
    ci = dict(name=col("name", "tag name", "tagname", "tag"),
              plc=col("plc tag", "address", "opc item", "item", "opcitempath", "connection tag", "source", "data source"),
              addr=col("address", "plc address", "logical address"),
              conn=col("connection", "device", "shortcut"),
              dtype=col("datatype", "data type", "type", "tag type", "native type", "hmi datatype"),
              desc=col("comment", "description", "tag description", "documentation", "label"),
              ro=col("read only", "readonly"), acc=col("access", "access mode", "access method", "accessrights"),
              cyc=col("acquisition cycle"))
    if ci["name"] is None and ci["plc"] is None and ci["addr"] is None:
        # a historian export or a loop recording: a time column and one column of values per signal
        warnings.append("%s: not an HMI/SCADA export: its table has no tag name or address column (columns: %s)%s, so "
                        "nothing in it was read" % (path, ", ".join(c.strip() for c in rows[hi] if c.strip())[:120],
                                                    "; it looks like values recorded over time"
                                                    if any(x in header for x in HISTORY_TIME_HINTS) else ""))
        return "unknown", [], []
    unnamed = []
    for n, r in enumerate(rows[hi + 1:], start=hi + 2):
        if not any(x.strip() for x in r):
            continue
        g = lambda k: r[ci[k]].strip() if ci[k] is not None and ci[k] < len(r) and r[ci[k]].strip() else None
        if not (g("name") or g("plc") or g("addr")):
            unnamed.append(n)
            continue
        raw = g("plc") or g("addr") or ""
        refs = ref_dicts(raw, "read")
        if refs:
            plc = {"device": refs[0]["device"] or g("conn"), "path": refs[0]["path"], "norm": refs[0]["norm"]}
        elif raw:
            plc = {"device": g("conn"), "path": raw, "norm": hc.norm_path(raw)}
        else:
            plc = None
        ro = (g("ro") or "").lower()
        access = "read" if ro in ("t", "true", "yes", "1", "y") else "read/write" if ro in ("f", "false", "no", "0", "n") else None
        tags.append(hc_compact({"name": g("name") or raw, "plc_ref": plc, "data_type": g("dtype"), "description": g("desc"),
                                "access": access, "acquisition_cycle": g("cyc"), "platform": platform_hint,
                                "file": path, "row": n}))
    if unnamed:
        warnings.append("%s: %d row(s) with no tag name and no address were not read (row %s%s)" % (
            path, len(unnamed), ", ".join(str(n) for n in unnamed[:5]), ", ..." if len(unnamed) > 5 else ""))
    return kind, tags, alarms


def add_aveva(path, text, encoding=None, res=None):
    """AVEVA InTouch DBDump / System Platform Galaxy dump CSV -> the shared tag, alarm and script records."""
    av = aveva.read(path, text, encoding)

    def norm(r):
        return dict(r, norm=hc.norm_path(r["path"])) if r else None

    for t in av["tags"]:
        if t.get("plc_ref"):
            t["plc_ref"] = norm(t["plc_ref"])
        res["tags"].append(t)
    for a in av["alarms"]:
        if a.get("plc_ref"):
            a["plc_ref"] = norm(a["plc_ref"])
        res["alarms"].append(a)
    outs, ins = {}, {}
    for t in av["tags"]:
        if t.get("attribute"):
            key = ("%s.%s" % (t["object"], t["attribute"])).lower()
            (outs if t.get("io") in ("output", "input and output") else {})[key] = t["plc_ref"]
            if t.get("io") != "output":
                ins[key] = t["plc_ref"]
    for sc in av.get("scripts", []):
        text_ = sc.pop("text", "")
        sc["lines"] = text_.count("\n") + 1
        sc["plc_writes"] = [outs[w.lower()] for w in sc["writes"] if w.lower() in outs]
        sc["plc_reads"] = [ins[r.lower()] for r in sc["reads"] if r.lower() in ins]
        sc["non_plc_or_unresolved"] = [x for x in sc["reads"] + sc["writes"]
                                       if x.lower() not in outs and x.lower() not in ins]
        res["scripts"].append(hc_compact(sc))
    res["gaps"].extend(dict(g, platform=av["platform"]) for g in av["gaps"])
    res["aveva"].append(hc_compact({"file": path, "format": av["format"], "platform": av["platform"],
                                    "mode": av.get("mode"), "sections": av.get("sections"),
                                    "access_names": av.get("access_names"), "alarm_groups": av.get("alarm_groups"),
                                    "galaxy": av.get("galaxy"), "templates": av.get("templates"),
                                    "objects": av.get("objects"), "galaxy_refs": av.get("galaxy_refs")}))
    return av["format"]


def hc_compact(d):
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


# --------------------------------------------------------------------------
# Generic XML scan (WinCC/Openness screens, Vision windows, unknown)
# --------------------------------------------------------------------------

def generic_xml(path, root):
    objects = []
    for el in root.iter():
        attrs = el.attrib
        refs = []
        for k, v in attrs.items():
            refs.extend(ref_dicts(v, "read"))
        if el.text and el.text.strip():
            refs.extend(ref_dicts(el.text, "read"))
        if refs:
            low = (hc.lname(el) + " " + attrs.get("name", "") + " " + attrs.get("type", "")).lower()
            writer = bool(re.search(r"button|input|entry|toggle|slider|switch|setpoint|write", low))
            for r in refs:
                if writer:
                    r["access"] = "write"
            objects.append(hc_compact({"name": attrs.get("name") or attrs.get("Name") or hc.lname(el), "type": hc.lname(el),
                                       "label": attrs.get("caption") or attrs.get("text") or attrs.get("Text"),
                                       "bindings": [{"property": "(scan)", "refs": refs}],
                                       "role": "operator input" if writer else "indicator"}))
    return {"name": os.path.splitext(os.path.basename(path))[0], "file": path, "platform": "generic XML (scanned)",
            "objects": objects, "note": "structure not recognised; references found by scanning attributes - roles inferred"}


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------

SCRIPT_EXT = (".vbs", ".vba", ".bas", ".vb", ".py", ".jy", ".js")


def parse_paths(paths):
    textdecode.reset()  # encoding warnings are per run
    files, projects = [], []
    for p in paths:
        if ignition.is_project(p):
            projects.append(p)
        elif os.path.isdir(p):
            for dp, dns, fns in os.walk(p):
                dns[:] = sorted(d for d in dns if not d.startswith("."))
                if "project.json" in fns and dp != p and ignition.is_project(dp):
                    projects.append(dp)
                    dns[:] = []
                    continue
                for fn in sorted(fns):
                    full = os.path.join(dp, fn)
                    if fn.startswith("."):
                        continue
                    if fn.lower().endswith(".zip") and ignition.is_project(full):
                        projects.append(full)
                    else:
                        files.append(full)
        else:
            files.append(p)
    res = {"tool": "rungstone/parse_hmi", "files": [], "screens": [], "tags": [], "alarms": [], "scripts": [],
           "udt_definitions": [], "aveva": [], "warnings": [], "gaps": []}
    tag_map = {}
    deferred_views = []
    tag_exports = []  # (file, data): Ignition tag JSON, read after every UDT definition of the run is known
    json_cache = {}
    for p in projects:
        tag_exports.extend(add_ignition_project(res, p, deferred_views))
    for f in files:
        if f.lower().endswith(".json"):
            try:
                json_cache[f] = json.loads(hc.read_text(f))
            except ValueError as e:
                json_cache[f] = e
            if not isinstance(json_cache[f], Exception) and ignition.is_tag_export(json_cache[f]) and not (
                    isinstance(json_cache[f], dict) and isinstance(json_cache[f].get("root"), dict)):
                tag_exports.append((f, json_cache[f]))
    ign_types = {}
    for f, data in tag_exports:
        ignition.collect_types(data, ign_types)
    for f, data in tag_exports:
        if f in json_cache:
            continue
        t, a, sc, gaps, defs = ign_tags_json(f, data, tag_map, res["warnings"], ign_types)
        res["udt_definitions"].extend(defs)
        res["tags"].extend(t)
        res["alarms"].extend(a)
        res["scripts"].extend(sc)
        res["gaps"].extend(gaps)
        res["files"].append({"file": f, "kind": "ignition-tags"})
    for f in files:
        ext = os.path.splitext(f)[1].lower()
        kind = "unknown"
        try:
            if ext in (".xlsx", ".xlsm"):
                try:
                    kinds = set()
                    for sheet, rows in hc.xlsx_sheets(f):
                        k, t, a = rows_to_records("%s[%s]" % (f, sheet), rows, "WinCC" if "hmi" in sheet.lower() or "alarm" in sheet.lower() else None, res["warnings"])
                        kinds.add(k)
                        res["tags"].extend(t)
                        res["alarms"].extend(a)
                    kind = "unknown" if kinds == {"unknown"} else "workbook"
                except RuntimeError as e:
                    res["warnings"].append("%s: %s" % (f, e))
            elif ext == ".csv" and aveva.detect(hc.read_text(f)):
                kind = add_aveva(f, *hc.read_text_enc(f), res=res)
            elif ext == ".csv":
                text = hc.read_text(f)
                rows, _ = hc.sniff_rows(text[:2000000])
                plat = "WinCC" if ";" in text[:500] and ("PLC tag" in text[:500] or "Trigger tag" in text[:500]) else None
                kind, t, a = rows_to_records(f, rows, plat, res["warnings"])
                if kind == "alarm-history":
                    res["warnings"].append("%s looks like alarm HISTORY (events over time); analyse it with alarm_analysis.py" % f)
                res["tags"].extend(t)
                res["alarms"].extend(a)
            elif ext == ".json":
                data = json_cache[f]
                if isinstance(data, Exception):
                    raise data
                if isinstance(data, dict) and isinstance(data.get("root"), dict) and str(data["root"].get("type", "")).startswith("ia."):
                    deferred_views.append((f, data, None))
                    kind = "ignition-view"
                elif ignition.is_tag_export(data):
                    t, a, sc, gaps, defs = ign_tags_json(f, data, tag_map, res["warnings"], ign_types)
                    res["udt_definitions"].extend(defs)
                    res["tags"].extend(t)
                    res["alarms"].extend(a)
                    res["scripts"].extend(sc)
                    res["gaps"].extend(gaps)
                    kind = "ignition-tags"
                else:
                    res["warnings"].append("%s: JSON not recognised as Ignition tags or a Perspective view, not read" % f)
            elif ext in SCRIPT_EXT:
                res["scripts"].extend(parse_script_file(f, hc.read_text(f)))
                kind = "script"
            else:
                text = hc.read_text(f)
                if text.lstrip().startswith("<"):
                    try:
                        root = safe_xml.fromstring(text)
                    except (safe_xml.UnsafeXMLError, safe_xml.ParseError) as e:
                        res["warnings"].append("%s: %s" % (f, e))
                        res["files"].append({"file": f, "kind": "refused-or-invalid-xml"})
                        continue
                    rn = hc.lname(root).lower()
                    if rn in ("gfx", "display"):
                        res["screens"].append(ft_display(f, root, res["warnings"]))
                        kind = "factorytalk-display"
                    elif rn in ("tags",) or (rn == "tag" and root.find("Property") is not None):
                        res["tags"].extend(ign_tags_xml(f, root, tag_map))
                        kind = "ignition-tags-xml"
                    elif plc_export(root):
                        res["warnings"].append("%s: a PLC export (%s), not an HMI/SCADA export, so nothing in it was read; "
                                               "give it as the PLC side instead" % (f, plc_export(root)))
                        kind = "plc-export"
                    elif "inductiveautomation" in text[:5000]:
                        res["screens"].append(generic_xml(f, root))
                        kind = "ignition-vision-window (scanned)"
                    else:
                        res["screens"].append(generic_xml(f, root))
                        kind = "xml (scanned)"
                elif ext in (".txt",):
                    res["scripts"].extend(parse_script_file(f, text))
                    kind = "script"
                else:
                    res["warnings"].append("%s: format not recognised" % f)
        except ValueError as e:
            res["warnings"].append("%s: %s" % (f, e))
        res["files"].append({"file": f, "kind": kind})
    for f, data, name in deferred_views:
        try:
            sc = ign_view(f, data, res["warnings"], name)
        except (AttributeError, TypeError, KeyError) as e:
            res["gaps"].append("%s: Perspective view not read, its layout differs from the one Rungstone reads (%s: %s)"
                               % (f, type(e).__name__, e))
            continue
        res["scripts"].extend(sc.pop("_scripts"))
        res["screens"].append(sc)
    drop_unnamed_tags(res)
    resolve_reference_tags(res, tag_map)

    # resolve Ignition tag paths -> PLC refs
    def resolve_ign(tp):
        key = re.sub(r"^\[[^\]]*\]", "", tp or "").lower()
        r = tag_map.get(key)
        return dict(r) if r else None

    for sc in res["screens"]:
        for o in sc["objects"]:
            for b in o.get("bindings", []):
                if b.get("ignition_path"):
                    plc = resolve_ign(b["ignition_path"])
                    if plc:
                        b["refs"] = [dict(plc, access=b.get("access", "read"), kind="ignition->opc")]
                    else:
                        b["unresolved"] = "Ignition tag path not found in supplied tag exports"
                for p in b.get("ignition_paths", []):
                    plc = resolve_ign(p)
                    if plc:
                        b.setdefault("refs", []).append(dict(plc, access="read", kind="ignition->opc"))
            for a in o.get("actions", []):
                if a.get("kind") == "script":
                    a["plc_writes"] = [resolve_ign(x) for x in a.get("writes", []) if resolve_ign(x)]
    for s in res["scripts"]:
        if s.get("language") == "quickscript":
            continue  # resolved through the Galaxy's own I/O references in add_aveva()
        for key in ("reads", "writes"):
            plc = []
            for x in s[key]:
                ign = (hc.IGN_PATH_RE.fullmatch(x.strip()) and "/" in x) or x.startswith("[~]")
                r = resolve_ign(x) if ign else None
                if r:
                    plc.append(r)
                elif ign:
                    s.setdefault("non_plc_or_unresolved", []).append(x)
                else:
                    plc.extend({"device": d["device"], "path": d["path"], "norm": d["norm"]} for d in ref_dicts(x, key))
            s["plc_" + key] = plc

    for e in res.get("experimental", []):
        if e.get("kind") == "tag-path" and resolve_ign(e["value"]):
            e["plc_ref"] = resolve_ign(e["value"])
    for s in res["scripts"]:
        if s.get("status") == "experimental":
            for key in ("plc_reads", "plc_writes"):
                for r in s.get(key, []):
                    r["status"] = "experimental"
    res["warnings"] += [w for w in textdecode.not_utf8_warnings(set(files)) if w not in res["warnings"]]
    res["refs"] = aggregate(res)
    res["summary"] = {"files": len(res["files"]), "screens": len(res["screens"]),
                      "objects": sum(len(s["objects"]) for s in res["screens"]), "tags": len(res["tags"]),
                      "alarms": len(res["alarms"]), "scripts": len(res["scripts"]), "plc_refs": len(res["refs"]),
                      "gaps": len(res["gaps"]), "udt_definitions": len(res["udt_definitions"])}
    if res["udt_definitions"]:
        res["summary"]["note"] = ("tags counts live tags only (UDT instance records and their members); the %d "
                                  "UDT definition record(s) and definition member(s) are under udt_definitions and "
                                  "are not tags on the gateway" % len(res["udt_definitions"]))
    else:
        del res["udt_definitions"]
    return res


def plc_export(root):
    """What kind of PLC export an XML root is, or None."""
    name = hc.lname(root).lower()
    if name == "rslogix5000content":
        return "Rockwell L5X"
    if name in ("tcplcobject", "tcsmproject"):
        return "TwinCAT"
    if name == "project" and "plcopen.org" in str(root.tag):
        return "PLCopen XML"
    kinds = set(hc.lname(c).split(".")[0].lower() for c in root) if name == "document" else set()
    return "TIA Portal SimaticML" if "sw" in kinds and "hmi" not in kinds else None


def drop_unnamed_tags(res):
    """A tag record with no name (an Ignition <Tag> without one, an empty AVEVA name) cannot be listed or bound:
    leave it out and say so."""
    unnamed = {}
    for t in res["tags"]:
        if not t.get("name"):
            unnamed[t.get("file")] = unnamed.get(t.get("file"), 0) + 1
    if unnamed:
        res["tags"] = [t for t in res["tags"] if t.get("name")]
        res["warnings"] += ["%s: %d tag(s) with no name were not read" % x for x in sorted(unnamed.items(), key=str)]


NOT_READ_KINDS = ("unknown", "refused-or-invalid-xml", "plc-export")
NOTHING_READ = 3   # exit code: nothing was analysed (the code `rungstone` gives for it)


def nothing_read(res):
    """Why nothing was read (no input file, or none of them an HMI/SCADA export), or None: an empty result must not
    read as an HMI with nothing in it."""
    if not res["files"]:
        if any(res.get(k) for k in ("screens", "tags", "alarms", "scripts", "udt_definitions", "aveva", "gaps")):
            return None
        return "nothing was read: no file in the input(s)."
    if any(f["kind"] not in NOT_READ_KINDS for f in res["files"]):
        return None
    return "nothing was read: no HMI/SCADA export among the input(s).\n" + "".join("  %s\n" % w for w in res["warnings"][:20])


def exit_if_nothing_read(res, command, written="No file was written."):
    """End the command with a plain message and exit code 3 when nothing was read. written: what became of the
    files the command was asked to write."""
    why = nothing_read(res)
    if why:
        sys.stderr.write("%s: %s\n%s\n" % (command, why.rstrip("\n"), written))
        sys.exit(NOTHING_READ)


def resolve_reference_tags(res, tag_map):
    """Reference and derived tags read and write their source tag (Ignition Tag Properties, sourceTagPath)."""
    by_name = dict((t["name"].lower(), t) for t in res["tags"] if t.get("platform") == "Ignition" and t.get("name"))
    for _ in range(8):
        changed = False
        for t in res["tags"]:
            src = t.get("source_tag")
            if not src or t.get("plc_ref") or not t.get("name"):
                continue
            plc = tag_map.get(src.lower())
            if plc:
                t["plc_ref"] = dict(plc)
                t["plc_ref_via"] = src
                tag_map[t["name"].lower()] = plc
                for a in res["alarms"]:
                    if a.get("tag") == t["name"] and not a.get("plc_ref"):
                        a["plc_ref"] = dict(plc)
                changed = True
            elif src.lower() not in by_name and not t.get("source_unresolved"):
                t["source_unresolved"] = "source tag %s is not in the supplied tag exports" % src
                res["gaps"].append("%s: tag %s reads %s, which is not in the supplied tag exports" % (
                    t["file"], t["name"], src))
        if not changed:
            break


def add_ignition_project(res, path, deferred_views):
    proj = ignition.read_project(path)
    for name, where, data in proj["views"]:
        deferred_views.append((where, data, name))
    for sc in proj["scripts"]:
        lines = sc["text"].splitlines()
        for s in parse_script_file(sc["file"] + ".py" if not sc["file"].endswith(".py") else sc["file"], sc["text"]):
            s["file"] = sc["file"]
            # read from inside the project (zip entry or resource file): the text travels with the record
            s["text"] = "\n".join(lines[s["line"] - 1:s["line"] - 1 + s["lines"]])
            s["resource"] = sc["resource"]
            if sc["status"] == "experimental":
                s["name"] = sc["name"] if s["name"] == "(file)" else "%s %s" % (sc["name"], s["name"])
                s["status"] = "experimental"
                s["reading"] = ignition.EXPERIMENTAL_JSON
            res["scripts"].append(s)
    res["gaps"].extend(proj["gaps"])
    res.setdefault("experimental", []).extend(proj["experimental"])
    res.setdefault("ignition_projects", []).append({
        "file": path, "project": proj["project"], "named_queries": proj["named_queries"],
        "resources": [hc_compact(dict((k, r.get(k)) for k in ("path", "module", "type", "name", "scope", "files",
                                                               "last_modification", "read"))) for r in proj["resources"]],
        "note": "A project export holds no gateway tags; pass the tag export (JSON) in the same run to resolve "
                "tag paths to PLC addresses."})
    res["files"].append({"file": path, "kind": "ignition-project"})
    return proj["tag_exports"]


def aggregate(res):
    agg = {}

    def add(ref, who, access, label=None):
        if not ref or not ref.get("path"):
            return
        key = ref.get("norm") or hc.norm_path(ref["path"])
        a = agg.setdefault(key, {"norm": key, "path": ref["path"], "devices": set(), "readers": set(), "writers": set(),
                                 "labels": set()})
        if ref.get("device"):
            a["devices"].add(ref["device"])
        (a["writers"] if access == "write" else a["readers"]).add(who)
        if label:
            a["labels"].add(label)

    for sc in res["screens"]:
        for o in sc["objects"]:
            who = "%s:%s" % (sc["name"], o.get("name"))
            for b in o.get("bindings", []):
                for r in b.get("refs", []):
                    add(r, who, r.get("access"), o.get("label"))
            for a in o.get("actions", []):
                for r in a.get("plc_writes", []) or []:
                    add(r, who + " (script)", "write", o.get("label"))
    for t in res["tags"]:
        acc = "write" if t.get("access") == "read/write" else "read"
        add(t.get("plc_ref"), "tag %s" % t["name"], "may_write" if acc == "write" else "read", t.get("description"))
    for a in res["alarms"]:
        add(a.get("plc_ref"), "alarm %s" % a.get("name"), "read", a.get("message"))
    for s in res["scripts"]:
        for r in s.get("plc_reads", []):
            add(r, "script %s:%s" % (os.path.basename(s["file"]), s["name"]), "read")
        for r in s.get("plc_writes", []):
            add(r, "script %s:%s" % (os.path.basename(s["file"]), s["name"]), "write")
    out = []
    for k in sorted(agg):
        a = agg[k]
        out.append(hc_compact({"norm": a["norm"], "path": a["path"], "devices": sorted(a["devices"]),
                               "readers": sorted(a["readers"]), "writers": sorted(a["writers"]),
                               "labels": sorted(a["labels"])}))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("-o", "--output")
    ap.add_argument("--pretty", action="store_true")
    args = ap.parse_args(argv)
    res = parse_paths(args.paths)
    s = json.dumps(res, indent=2 if args.pretty else None, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(s)
        sm = res["summary"]
        sys.stderr.write("parse_hmi: %d files, %d screens/%d objects, %d tags, %d alarms, %d scripts, %d PLC refs%s\n" % (
            sm["files"], sm["screens"], sm["objects"], sm["tags"], sm["alarms"], sm["scripts"], sm["plc_refs"],
            ", %d UDT definition records (not tags)" % sm["udt_definitions"] if sm.get("udt_definitions") else ""))
    else:
        sys.stdout.write(s + "\n")
    exit_if_nothing_read(res, "parse_hmi", "The result%s holds no tags or screens, only the reasons." % (
        " in " + args.output if args.output else ""))


if __name__ == "__main__":
    main()
