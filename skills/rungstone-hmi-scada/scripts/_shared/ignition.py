"""Ignition (Inductive Automation) text exports: tag JSON and the project export.

Read-only.  A project export (.zip) is read in memory with zipfile; nothing is extracted or written, and
nothing connects to a gateway.  Every file that is not read is returned as a gap with the reason.

What each part is based on (Ignition 8.1 and 8.3 user manual):
  * tag JSON: Tag Properties (valueSource codes, opcItemPath, sourceTagPath, eventScripts, typeId,
    parameters, readOnly), Exporting and Importing Tags (bound properties written as
    {"bindType": "parameter", "binding": ...}, the _types_ folder), UDT Parameters (InstanceName,
    PathToParentFolder), Tag Paths ([.], [~] and .. in relative paths);
  * project export: Project Export and Import (the resources a project export contains, tags not
    included), resource.json File (scope, version, restricted, overridable, files, attributes;
    project.json fields), Named Queries (stored as SQL and JSON files in the named-query folder,
    :paramName parameters), 8.3 upgrade notes (event scripts stored as .py files).
Anything read from a file whose layout the manual does not describe is marked experimental.
"""

import json
import os
import re
import zipfile
import zlib

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_FILES = 20000

ALARM_MODES = ("Equality", "Inequality", "AboveValue", "BelowValue", "BetweenValues", "OutsideValues", "OutOfEngRange",
               "BadQuality", "AnyChange", "Bit", "OnCondition")
TAG_KEYS_READ = {"name", "tagType", "valueSource", "dataType", "documentation", "tooltip", "readOnly", "expression",
                 "query", "datasource", "opcServer", "opcItemPath", "sourceTagPath", "eventScripts", "alarms", "tags",
                 "typeId", "parameters", "enabled", "alarmEvalEnabled"}
ALARM_KEYS_READ = {"name", "mode", "setpointA", "setpointB", "priority", "label", "displayPath", "notes", "deadband",
                   "timeOnDelaySeconds", "timeOffDelaySeconds", "enabled", "activePipeline"}
VALUE_SOURCES = {"opc": "OPC", "memory": "Memory", "expr": "Expression", "db": "Query", "derived": "Derived",
                 "reference": "Reference"}
EXPERIMENTAL_JSON = ("experimental: read by pattern from a JSON resource whose layout the Ignition manual "
                     "does not describe")
TAG_PATH_RE = re.compile(r"^\[[^\]\r\n]*\][^\r\n{}]+$")
PARAM_RE = re.compile(r"\{\{|\}\}|\{([^{}]+)\}")
SQL_PARAM_RE = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)")
SQL_VERB_RE = re.compile(r"(?im)^\s*(select|insert|update|delete|merge|with|exec|execute|call|create|drop|alter|truncate)\b")
SQL_TABLE_RE = re.compile(r"(?i)\b(?:from|join|into|update)\s+([A-Za-z_][\w.\[\]\"`]*)")
SQL_WRITE_VERBS = {"insert", "update", "delete", "merge", "create", "drop", "alter", "truncate"}


# --------------------------------------------------------------------------
# Tag JSON
# --------------------------------------------------------------------------

def _param_value(p):
    if isinstance(p, dict):
        if "bindType" in p:
            return None
        return p.get("value")
    return p


def _params(node):
    out = {}
    for k, v in (node.get("parameters") or {}).items():
        val = _param_value(v)
        if val is not None and not isinstance(val, (dict, list)):
            out[k] = str(val)
    return out


def _resolve(text, params):
    """Replace {Param} in a bound property.  Returns (text, [missing parameter names])."""
    missing = []

    def sub(m):
        if m.group(0) == "{{":
            return "{"
        if m.group(0) == "}}":
            return "}"
        name = m.group(1)
        if name in params:
            return params[name]
        missing.append(name)
        return m.group(0)

    return PARAM_RE.sub(sub, text), missing


def bound_value(v, params):
    """A tag property as stored in the export.

    Returns (value, note): value is the plain value, the parameter binding resolved where every parameter has a
    value in the export, or None; note says why a value is not plain (expression binding, missing parameter)."""
    if not isinstance(v, dict):
        return v, None
    bt = str(v.get("bindType", "")).lower()
    if bt == "parameter":
        text, missing = _resolve(str(v.get("binding", "")), params)
        if missing:
            return None, "bound to parameter(s) %s with no value in the export: %s" % (
                ", ".join("{%s}" % m for m in missing), v.get("binding"))
        return text, None
    if bt == "expression":
        return None, "expression binding: %s" % v.get("value")
    return None, "binding of type %s, not read" % v.get("bindType")


def relative_path(path, folder):
    """Resolve [.] and [~] tag paths against the folder of the tag that holds them (Ignition Tag Paths page)."""
    if not path:
        return None
    m = re.match(r"^\[([^\]]*)\](.*)$", path.strip())
    if not m:
        return path.strip()
    prov, rest = m.group(1), m.group(2)
    if prov == ".":
        parts = list(folder)
        for seg in rest.split("/"):
            if seg == "..":
                if not parts:
                    return None
                parts.pop()
            elif seg not in ("", "."):
                parts.append(seg)
        return "/".join(parts)
    return rest.strip("/")


class TagReader(object):
    def __init__(self, file):
        self.file = file
        self.tags, self.gaps, self.types = [], [], {}
        self.unread_tag, self.unread_alarm, self.paths = {}, {}, {}

    def gap(self, msg):
        self.gaps.append("%s: %s" % (self.file, msg))

    def collect_types(self, node, path, in_types):
        if isinstance(node, list):
            for c in node:
                self.collect_types(c, path, in_types)
            return
        if not isinstance(node, dict):
            return
        tt = node.get("tagType")
        name = node.get("name") or ""
        if tt == "UdtType" or (in_types and tt not in ("Folder", "Provider")):
            key = "/".join([p for p in path + [name] if p])
            self.types[key] = node
            self.types.setdefault(name, node)
            return
        sub = path
        now_types = in_types
        if tt == "Folder":
            if name == "_types_":
                now_types, sub = True, []
            elif in_types:
                sub = path + [name]
        for c in node.get("tags") or []:
            self.collect_types(c, sub, now_types)

    def type_members(self, type_id, depth=0):
        """Members and parameters of a UDT definition, with its parent definition's first (typeId on a definition)."""
        if not type_id or depth > 8:
            return {}, {}
        t = self.types.get(type_id) or self.types.get(type_id.split("/")[-1])
        if t is None:
            return None, None
        members, params = self.type_members(t.get("typeId"), depth + 1) if t.get("typeId") else ({}, {})
        members = dict(members or {})
        params = dict(params or {})
        params.update(_params(t))
        for m in t.get("tags") or []:
            if isinstance(m, dict) and m.get("name"):
                members[m["name"]] = _merge(members.get(m["name"]), m)
        return members, params

    def walk(self, node, folder, params, instance):
        if isinstance(node, list):
            for c in node:
                self.walk(c, folder, params, instance)
            return
        if not isinstance(node, dict):
            return
        tt = node.get("tagType")
        name = node.get("name") or ""
        if tt == "Folder" and name == "_types_" and not folder:
            return
        if tt in ("Provider", None) and "tags" in node and not name:
            self.walk(node.get("tags"), folder, params, instance)
            return
        if tt == "Folder":
            self.walk(node.get("tags") or [], folder + [name] if name else folder, params, instance)
            return
        if tt == "UdtType":
            return
        if tt == "UdtInstance":
            self.instance(node, folder, params)
            return
        if tt == "AtomicTag" or "valueSource" in node or "opcItemPath" in node:
            self.atomic(node, folder, params, instance)
            return
        for c in node.get("tags") or []:
            self.walk(c, folder, params, instance)

    def instance(self, node, folder, outer_params):
        name = node.get("name") or ""
        members, tparams = self.type_members(node.get("typeId"))
        if members is None:
            self.gap("UDT instance %s: its definition %s is not in this export, so members the instance does not "
                     "override are not read" % ("/".join(folder + [name]), node.get("typeId")))
            members, tparams = {}, {}
        params = dict(outer_params)
        params.update(tparams)
        params.update(_params(node))
        params["ParentInstanceName"] = outer_params.get("InstanceName", "")
        params["InstanceName"] = name
        params["PathToParentFolder"] = "/".join(folder)
        for m in node.get("tags") or []:
            if isinstance(m, dict) and m.get("name"):
                members[m["name"]] = _merge(members.get(m["name"]), m)
        path = folder + [name]
        tag = {"name": "/".join(path), "tag_type": "UdtInstance", "udt_type": node.get("typeId"),
               "parameters": dict((k, v) for k, v in _params(node).items())}
        self.tags.append(tag)
        for mname in members:
            self.walk(members[mname], path, params, "/".join(path))

    def atomic(self, node, folder, params, instance):
        name = node.get("name") or ""
        path = folder + [name]
        full = "/".join(path)
        tag = {"name": full, "tag_type": node.get("tagType") or "AtomicTag", "folder": "/".join(folder)}
        if full.lower() in self.paths:
            self.gap("tag path %s appears more than once; each is kept as written" % full)
        self.paths[full.lower()] = True
        for k in node:
            if k not in TAG_KEYS_READ:
                self.unread_tag[k] = self.unread_tag.get(k, 0) + 1
        off = []
        for key, what in (("enabled", "the tag's enabled property"), ("alarmEvalEnabled", "alarm evaluation on the tag")):
            if key in node:
                val, note = bound_value(node[key], params)
                if val is False or str(val).lower() == "false":
                    off.append(("off", "%s is false" % what))
                    if key == "enabled":
                        tag["tag_enabled"] = False
                elif val is None:
                    off.append(("unknown", "%s is %s" % (what, note)))
                elif val is not True and str(val).lower() != "true":
                    off.append(("unknown", "%s is %r" % (what, val)))
        vs = node.get("valueSource") or ("opc" if "opcItemPath" in node else "memory")
        tag["value_source"] = vs
        if vs not in VALUE_SOURCES:
            self.gap("tag %s: value source %r is not one of the documented codes" % (full, vs))
        if instance:
            tag["udt_instance"] = instance
        for key, out in (("dataType", "data_type"), ("documentation", "documentation"), ("tooltip", "tooltip"),
                         ("readOnly", "read_only"), ("expression", "expression"), ("query", "query"),
                         ("datasource", "datasource"), ("opcServer", "opc_server")):
            if key in node:
                val, note = bound_value(node[key], params)
                if val is not None:
                    tag[out] = val
                elif note:
                    tag.setdefault("notes", []).append("%s %s" % (key, note))
        if "opcItemPath" in node:
            val, note = bound_value(node["opcItemPath"], params)
            if val:
                tag["opc_item_path"] = val
                if isinstance(node["opcItemPath"], dict):
                    tag["opc_item_path_binding"] = node["opcItemPath"].get("binding")
            else:
                tag["opc_unresolved"] = note
                self.gap("tag %s: OPC item path %s" % (full, note))
        if "sourceTagPath" in node:
            val, note = bound_value(node["sourceTagPath"], params)
            if val:
                tag["source_tag_path"] = val
                tag["source_tag"] = relative_path(val, folder)
            else:
                self.gap("tag %s: source tag path %s" % (full, note))
        scripts = []
        for ev in node.get("eventScripts") or []:
            if isinstance(ev, dict) and ev.get("script"):
                scripts.append({"event": ev.get("eventid"), "script": ev["script"], "enabled": ev.get("enabled")})
        if scripts:
            tag["event_scripts"] = scripts
        alarms = []
        for a in node.get("alarms") or []:
            if not isinstance(a, dict):
                continue
            rec = {}
            for k in a:
                if k not in ALARM_KEYS_READ:
                    self.unread_alarm[k] = self.unread_alarm.get(k, 0) + 1
            for key, out in (("name", "name"), ("mode", "mode"), ("setpointA", "setpoint"), ("setpointB", "setpoint_b"),
                             ("priority", "priority"), ("label", "label"), ("displayPath", "display_path"),
                             ("notes", "notes"), ("deadband", "deadband"), ("timeOnDelaySeconds", "on_delay_s"),
                             ("timeOffDelaySeconds", "off_delay_s"), ("enabled", "enabled"),
                             ("activePipeline", "active_pipeline")):
                if key in a:
                    val, note = bound_value(a[key], params)
                    if val is not None:
                        rec[out] = val
                    elif note:
                        rec[out] = None
                        rec.setdefault("bound", {})[out] = note
            if rec.get("mode") is not None and rec["mode"] not in ALARM_MODES:
                self.gap("tag %s alarm %s: mode %r is not one of the documented modes" % (full, rec.get("name"), rec["mode"]))
            en = rec.pop("enabled", True) if "enabled" in rec else True
            why_off = [w for k, w in off if k == "off"]
            why_unknown = [w for k, w in off if k == "unknown"]
            if en is False or str(en).lower() == "false":
                why_off.append("the alarm's enabled property is false")
            elif "enabled" in rec.get("bound", {}):
                why_unknown.append("the alarm's enabled property is %s" % rec["bound"]["enabled"])
            elif en is not True and str(en).lower() != "true":
                why_unknown.append("the alarm's enabled property is %r" % en)
            if why_off:
                rec["disabled"] = True
                rec["disabled_basis"] = "; ".join(why_off)
            elif why_unknown:
                rec["disabled_state"] = "unknown: " + "; ".join(why_unknown)
            alarms.append(rec)
        if alarms:
            tag["alarms"] = alarms
        self.tags.append(tag)


def _merge(base, override):
    if base is None:
        return override
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override
    out = dict(base)
    for k, v in override.items():
        if k == "tags" and isinstance(v, list) and isinstance(base.get("tags"), list):
            by = dict((c.get("name"), c) for c in base["tags"] if isinstance(c, dict))
            for c in v:
                if isinstance(c, dict):
                    by[c.get("name")] = _merge(by.get(c.get("name")), c)
            out["tags"] = list(by.values())
        else:
            out[k] = v
    return out


def is_tag_export(data):
    return isinstance(data, (dict, list)) and "tagType" in json.dumps(data)[:400000]


def read_tags(file, data):
    """Tags of an Ignition tag JSON export.  Returns {"tags": [...], "gaps": [...]}."""
    r = TagReader(file)
    r.collect_types(data, [], False)
    r.walk(data, [], {}, None)
    for what, d in (("tag", r.unread_tag), ("alarm", r.unread_alarm)):
        if d:
            r.gap("%s properties not read (history, scaling, security, pipelines and the like): %s" % (
                what, ", ".join("%s (%d)" % (k, d[k]) for k in sorted(d))))
    return {"tags": r.tags, "gaps": r.gaps}


# --------------------------------------------------------------------------
# Project export (.zip) or project folder
# --------------------------------------------------------------------------

def is_project(path):
    if os.path.isdir(path):
        return os.path.isfile(os.path.join(path, "project.json"))
    if path.lower().endswith(".zip") and zipfile.is_zipfile(path):
        try:
            with zipfile.ZipFile(path) as z:
                return any(n.rsplit("/", 1)[-1] in ("project.json", "resource.json") for n in z.namelist())
        except (zipfile.BadZipFile, OSError):
            return False
    return False


def _entries(path, gaps):
    """(relative name, bytes) for every file of a project folder or export; nothing is written."""
    total = 0
    if os.path.isdir(path):
        names = []
        for dp, dns, fns in os.walk(path):
            dns.sort()
            for fn in sorted(fns):
                full = os.path.join(dp, fn)
                names.append((os.path.relpath(full, path).replace(os.sep, "/"), full))
        for rel, full in names[:MAX_FILES]:
            size = os.path.getsize(full)
            if size > MAX_FILE_BYTES or total + size > MAX_TOTAL_BYTES:
                gaps.append("%s: %s not read, larger than the size limit" % (path, rel))
                continue
            total += size
            with open(full, "rb") as fh:
                yield rel, fh.read()
        if len(names) > MAX_FILES:
            gaps.append("%s: only the first %d files read" % (path, MAX_FILES))
        return
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.filename.endswith("/")]
        for i in infos[:MAX_FILES]:
            if i.flag_bits & 0x1:
                gaps.append("%s: %s is encrypted, not read" % (path, i.filename))
                continue
            if i.file_size > MAX_FILE_BYTES or total + i.file_size > MAX_TOTAL_BYTES:
                gaps.append("%s: %s not read, larger than the size limit" % (path, i.filename))
                continue
            total += i.file_size
            try:
                data = z.read(i)
            except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, NotImplementedError) as e:
                gaps.append("%s: %s could not be read from the archive (%s)" % (path, i.filename, e))
                continue
            yield i.filename, data[:MAX_FILE_BYTES]
        if len(infos) > MAX_FILES:
            gaps.append("%s: only the first %d files read" % (path, MAX_FILES))


def _text(data):
    if b"\x00" in data[:65536]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def named_query(name, sql):
    verbs = [m.group(1).lower() for m in SQL_VERB_RE.finditer(sql)]
    code = re.sub(r"'(?:[^']|'')*'", "''", re.sub(r"(?s)/\*.*?\*/|--[^\n]*", " ", sql))
    params = sorted(set(SQL_PARAM_RE.findall(code)))
    tables = sorted(set(t.strip("\"`[]") for t in SQL_TABLE_RE.findall(code)))
    return {"name": name, "statements": verbs, "parameters": params, "tables": tables,
            "writes_database": any(v in SQL_WRITE_VERBS for v in verbs),
            "reading": "SQL text read by pattern: statement keywords, :name parameters, table names after "
                       "FROM/JOIN/INTO/UPDATE; not a SQL parser"}


def scan_json(obj, pointer=""):
    """Experimental: Ignition tag paths and script text inside a JSON resource whose layout is not documented."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = "%s/%s" % (pointer, k)
            if isinstance(v, str) and k.lower().endswith("script") and v.strip():
                out.append({"kind": "script", "pointer": p, "value": v})
            else:
                out.extend(scan_json(v, p))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(scan_json(v, "%s/%d" % (pointer, i)))
    elif isinstance(obj, str) and TAG_PATH_RE.match(obj.strip()):
        out.append({"kind": "tag-path", "pointer": pointer, "value": obj.strip()})
    return out


def read_project(path):
    """Read a project export or folder.

    Returns {"project": {...}, "resources": [...], "views": [(name, file, data)], "scripts": [...],
             "named_queries": [...], "experimental": [...], "gaps": [...]}"""
    gaps = []
    entries = []
    try:
        for e in _entries(path, gaps):
            entries.append(e)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, OSError, RuntimeError, NotImplementedError) as e:
        gaps.append("%s: stopped reading after %d files: %s" % (path, len(entries), e))
    roots = sorted((n[:-len("project.json")] for n, _ in entries if n == "project.json" or n.endswith("/project.json")),
                   key=len)
    root = roots[0] if roots else ""
    if not roots:
        gaps.append("%s: no project.json found; read as project resources without project metadata" % path)
    files = dict((n[len(root):], d) for n, d in entries if n.startswith(root))
    for n, _ in entries:
        if not n.startswith(root):
            gaps.append("%s: %s is outside the project folder, not read" % (path, n))
    out = {"file": path, "project": {}, "resources": [], "views": [], "scripts": [], "named_queries": [],
           "experimental": [], "gaps": gaps}
    if "project.json" in files:
        t = _text(files["project.json"])
        try:
            pj = json.loads(t) if t else {}
        except ValueError:
            pj = {}
            gaps.append("%s: project.json is not valid JSON" % path)
        out["project"] = dict((k, pj[k]) for k in ("title", "description", "parent", "enabled", "inheritable")
                              if k in pj)
    res_dirs = sorted(n[:-len("resource.json")] for n in files if n == "resource.json" or n.endswith("/resource.json"))
    owned = set()
    for d in res_dirs:
        meta_t = _text(files[d + "resource.json"])
        try:
            meta = json.loads(meta_t) if meta_t else {}
        except ValueError:
            meta = {}
            gaps.append("%s: %sresource.json is not valid JSON" % (path, d))
        parts = d.strip("/").split("/")
        res = {"path": d.strip("/"), "module": parts[0] if parts else "", "type": parts[1] if len(parts) > 1 else "",
               "name": "/".join(parts[2:])}
        for k in ("scope", "version", "restricted", "overridable", "files"):
            if k in meta:
                res[k] = meta[k]
        lm = (meta.get("attributes") or {}).get("lastModification")
        if isinstance(lm, dict):
            res["last_modification"] = dict((k, lm[k]) for k in ("actor", "timestamp") if k in lm)
        here = [n for n in files if n.startswith(d) and "/" not in n[len(d):] and n != d + "resource.json"]
        nested = [r for r in res_dirs if r != d and r.startswith(d)]
        here = [n for n in here if not any(n.startswith(r) for r in nested)]
        for f in meta.get("files") or []:
            if d + f not in files:
                gaps.append("%s: %s lists %s, which is not in the export" % (path, d + "resource.json", f))
        res["read"] = []
        for n in sorted(here):
            owned.add(n)
            kind = _read_file(out, path, n, files[n], res)
            res["read"].append({"file": n[len(d):], "as": kind})
        out["resources"].append(res)
    for n in sorted(files):
        if n in owned or n == "project.json" or n.endswith("/resource.json") or n == "resource.json":
            continue
        _read_file(out, path, n, files[n], {"module": n.split("/")[0] if "/" in n else "", "type": "", "name": n})
    return out


def _read_file(out, path, n, data, res):
    where = "%s!%s" % (path, n)
    base = n.rsplit("/", 1)[-1]
    ext = os.path.splitext(base)[1].lower()
    text = _text(data)
    if text is None:
        out["gaps"].append("%s: binary or serialized resource (%s), not read" % (where, _label(res)))
        return "gap: binary"
    if base == "view.json":
        try:
            data_ = json.loads(text)
        except ValueError as e:
            out["gaps"].append("%s: view.json is not valid JSON (%s)" % (where, e))
            return "gap: invalid JSON"
        out["views"].append((res.get("name") or n, where, data_))
        return "perspective view"
    if ext == ".py":
        out["scripts"].append({"file": where, "name": res.get("name") or n, "text": text, "status": "documented",
                               "resource": _label(res)})
        return "python script text"
    if ext == ".sql" and res.get("type") == "named-query":
        q = named_query(res.get("name") or n, text)
        q["file"] = where
        out["named_queries"].append(q)
        return "named query SQL"
    if ext == ".json":
        try:
            obj = json.loads(text)
        except ValueError:
            out["gaps"].append("%s: JSON resource is not valid JSON, not read" % where)
            return "gap: invalid JSON"
        found = scan_json(obj)
        for f in found:
            f.update({"file": where, "resource": _label(res), "status": EXPERIMENTAL_JSON})
            if f["kind"] == "script":
                out["scripts"].append({"file": where, "name": "%s%s" % (res.get("name") or n, f["pointer"]),
                                       "text": f["value"], "status": "experimental", "resource": _label(res)})
            else:
                out["experimental"].append(f)
        out["gaps"].append("%s: JSON resource (%s) layout is not documented; only tag paths and script text were "
                           "picked out, as experimental" % (where, _label(res)))
        return "experimental scan"
    out["gaps"].append("%s: text resource (%s) not interpreted" % (where, _label(res)))
    return "gap: not interpreted"


def _label(res):
    return "/".join(p for p in (res.get("module"), res.get("type")) if p) or "project file"
