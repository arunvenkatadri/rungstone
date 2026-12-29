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

if __package__:
    from . import linear_re
else:   # imported from its own folder, as the tests of shared/py do
    import linear_re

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
ALARM_OVERRIDE_READING = ("experimental: an instance's alarm override merged onto the UDT definition's alarm of the same "
                          "name, property by property (Exporting and Importing Tags: alarm configurations are merged "
                          "with inherited definitions); not checked against a real export with alarm overrides")
EXPERIMENTAL_JSON = ("experimental: read by pattern from a JSON resource whose layout the Ignition manual "
                     "does not describe")
TAG_PATH_RE = re.compile(r"^\[[^\]\r\n]*\][^\r\n{}]+$")
PARAM_RE = re.compile(r"\{\{|\}\}|\{([^{}]+)\}")
SQL_PARAM_RE = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)")
SQL_VERB_RE = re.compile(r"(?im)^[^\S\n]*(select|insert|update|delete|merge|with|exec|execute|call|create|drop|alter|truncate)\b")
SQL_TABLE_RE = re.compile(r"(?i)\b(?:from|join|into|update)\s+([A-Za-z_][\w.\[\]\"`]*)")
SQL_WRITE_ANY_RE = re.compile(r"(?i)\b(insert(?=\s+into\b)|update(?=\s+[\w.\[\]\"`]+\s+set\b)|delete(?=\s+from\b)|"
                              r"merge(?=\s+into\b)|create|drop|alter|truncate)\b")
SQL_COMMENT_RE = linear_re.SpanRegex(r"<<slash>>|--[^\n]*", slash=linear_re.SLASH_COMMENT)
SQL_WRITE_VERBS = {"insert", "update", "delete", "merge", "create", "drop", "alter", "truncate"}


# --------------------------------------------------------------------------
# Tag JSON
# --------------------------------------------------------------------------

class Unresolved(object):
    """A parameter whose value the export does not give (or a binding that cannot be filled)."""

    def __init__(self, why):
        self.why = why

    def __repr__(self):
        return "Unresolved(%r)" % self.why


def _params(node, scope):
    """Parameters set on a definition or instance: {name: text or Unresolved}.

    A value bound to a parameter ({"bindType": "parameter", "binding": "{BaseOffset}"}) is filled from scope, the
    parameters of the enclosing instance (UDT Parameters page: a nested instance's parameters are passed from the
    parent). A null value is not filled (the manual: a reference to a null parameter stays as written)."""
    out = {}
    ps = node.get("parameters")
    for k, v in (ps.items() if isinstance(ps, dict) else []):
        val = v.get("value") if isinstance(v, dict) and "bindType" not in v else v
        if isinstance(val, dict) and "bindType" in val:
            got, note = bound_value(val, scope)
            out[k] = Unresolved(note) if got is None else str(got)
        elif val is None:
            out[k] = Unresolved("parameter %s has no value (null or not in the export)" % k)
        elif isinstance(val, (dict, list)):
            out[k] = Unresolved("parameter %s has a structured value, not read" % k)
        elif isinstance(val, bool):
            out[k] = "true" if val else "false"
        else:
            out[k] = str(val)
    return out


EXPR_TOKEN = re.compile(r'\s*(?:(\d+\.\d*|\.\d+|\d+)|"([^"]*)"|([A-Za-z_][\w ]*?(?=\s*[-+*/%^()|]|\s*$))|([-+*/%^()]))')


def _num(text):
    try:
        f = float(text)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) and re.match(r"^\s*-?\d+\s*$", str(text)) else f


def _eval(expr, params):
    """The UDT parameter expression language (UDT Parameters page: ( ) ^ unary - * / % + -).
    Returns (number, None) or (None, why)."""
    toks, pos = [], 0
    while pos < len(expr):
        if not expr[pos:].strip():
            break
        m = EXPR_TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            return None, "expression %r not read" % expr
        pos = m.end()
        if m.group(1) is not None:
            toks.append(("n", _num(m.group(1))))
        elif m.group(2) is not None or m.group(3) is not None:
            name = (m.group(2) if m.group(2) is not None else m.group(3)).strip()
            v = params.get(name)
            if isinstance(v, Unresolved):
                return None, v.why
            if v is None:
                return None, "parameter {%s} is not in the export" % name
            n = _num(v)
            if n is None:
                return None, "parameter {%s} is %r, not a number" % (name, v)
            toks.append(("n", n))
        else:
            toks.append(("o", m.group(4)))
    i = [0]

    def peek():
        return toks[i[0]] if i[0] < len(toks) else (None, None)

    def take():
        i[0] += 1
        return toks[i[0] - 1]

    def atom():
        k, v = peek()
        if k == "o" and v == "(":
            take()
            r = addsub()
            if peek() != ("o", ")"):
                raise ValueError("missing )")
            take()
            return r
        if k == "o" and v == "-":
            take()
            return -power()
        if k == "n":
            take()
            return v
        raise ValueError("unexpected %r" % (v,))

    def power():
        b = atom()
        if peek() == ("o", "^"):
            take()
            return b ** power()
        return b

    def muldiv():
        r = power()
        while peek()[0] == "o" and peek()[1] in "*/%":
            op = take()[1]
            x = power()
            r = r * x if op == "*" else (r / float(x) if op == "/" else r % x)
        return r

    def addsub():
        r = muldiv()
        while peek()[0] == "o" and peek()[1] in "+-":
            op = take()[1]
            x = muldiv()
            r = r + x if op == "+" else r - x
        return r

    try:
        r = addsub()
        if i[0] != len(toks):
            raise ValueError("trailing text")
    except (ValueError, ZeroDivisionError, OverflowError) as e:
        return None, "expression %r not read (%s)" % (expr, e)
    return r, None


def _format(n, pattern):
    """numberFormat-style pattern of 0 and # (UDT Parameters page): required and optional digits."""
    if not re.match(r"^[0#]*(\.[0#]*)?$", pattern):
        return None
    whole, _, frac = pattern.partition(".")
    req_frac, opt_frac = frac.count("0"), frac.count("#")
    text = ("%%.%df" % (req_frac + opt_frac)) % n
    if opt_frac:
        a, _, b = text.partition(".")
        b = b[:req_frac] + b[req_frac:].rstrip("0")
        text = a + ("." + b if b else "")
    neg = text.startswith("-")
    a, dot, b = text.lstrip("-").partition(".")
    a = a.zfill(whole.count("0")) if whole.count("0") else (a if a != "0" or not whole else a)
    return ("-" if neg else "") + a + (dot + b if dot else "")


def _resolve(text, params):
    """Fill {Param}, {Param+offset}, {expression|format} in a bound property (UDT Parameters page).
    Returns (text, [reasons a reference could not be filled])."""
    missing = []

    def sub(m):
        if m.group(0) == "{{":
            return "{"
        if m.group(0) == "}}":
            return "}"
        inner = m.group(1)
        v = params.get(inner)
        if isinstance(v, Unresolved):
            missing.append("{%s}: %s" % (inner, v.why))
            return m.group(0)
        if v is not None:
            return v
        expr, bar, fmt = inner.rpartition("|") if "|" in inner else (inner, "", "")
        if not re.search(r"[-+*/%^()|]", inner) and inner.strip() not in params:
            missing.append("{%s}: no value in the export" % inner)
            return m.group(0)
        n, why = _eval(expr, params)
        if why:
            missing.append("{%s}: %s" % (inner, why))
            return m.group(0)
        if bar:
            out = _format(n, fmt)
            if out is None:
                missing.append("{%s}: format %r not read" % (inner, fmt))
                return m.group(0)
            return out
        if isinstance(n, float) and n != int(n):
            missing.append("{%s}: gives %r, and how Ignition writes a fraction without a format is not documented"
                           % (inner, n))
            return m.group(0)
        return str(int(n))

    return PARAM_RE.sub(sub, text), missing


def bound_value(v, params):
    """A tag property as stored in the export.

    Returns (value, note): value is the plain value, the parameter binding filled where every reference can be
    filled from the export, or None; note says why a value is not plain (expression binding, a parameter the
    export does not give)."""
    if isinstance(v, list):
        return None, "a list, not read"
    if not isinstance(v, dict):
        return v, None
    bt = str(v.get("bindType", "")).lower()
    if bt == "parameter":
        text, missing = _resolve(str(v.get("binding", "")), params)
        if missing:
            return None, "not resolved: %s (binding %s)" % ("; ".join(missing), v.get("binding"))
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
    def __init__(self, file, types=None):
        self.file = file
        self.tags, self.gaps = [], []
        self.types = types if types is not None else {}
        self.own_types = []
        self.unread_tag, self.unread_alarm, self.paths = {}, {}, {}
        self.malformed = []

    def gap(self, msg):
        self.gaps.append("%s: %s" % (self.file, msg))

    def bad(self, where, key, val, want):
        """A property whose value is not of the type the export layout uses: not read, named in one gap."""
        self.malformed.append("%s %s (%s, %s expected)" % (where or "(top level)", key, type(val).__name__, want))

    def name_of(self, node, where):
        name = node.get("name")
        if name is None or name == "":
            return ""
        if not isinstance(name, str):
            self.bad(where, "name", name, "text")
            return ""
        return name

    def kind_of(self, node, where):
        tt = node.get("tagType")
        if tt is not None and not isinstance(tt, str):
            self.bad(where, "tagType", tt, "text")
            return None
        return tt

    def items(self, node, key, where):
        v = node.get(key)
        if v is None:
            return []
        if not isinstance(v, list):
            self.bad(where, key, v, "list")
            return []
        return v

    def nameless(self, node, folder, tt):
        n = len(node.get("tags")) if isinstance(node.get("tags"), list) else 0
        self.gap("a %s node with no name in %s is not read%s: a tag's path is built from its name, and no name "
                 "is made up" % (tt or "tag", "folder " + "/".join(folder) if folder else "the top level",
                                 " (with the %d node(s) under it)" % n if n else ""))

    def collect_types(self, node, path, in_types):
        if isinstance(node, list):
            for c in node:
                self.collect_types(c, path, in_types)
            return
        if not isinstance(node, dict):
            return
        tt = node.get("tagType") if isinstance(node.get("tagType"), str) else None
        name = node.get("name") if isinstance(node.get("name"), str) else ""
        if tt == "UdtType" or (in_types and tt not in ("Folder", "Provider")):
            if not name:
                self.nameless(node, ["_types_"] + path, "UDT definition")
                return
            key = "/".join([p for p in path + [name] if p])
            self.types[key] = node
            self.types.setdefault(name, node)
            self.own_types.append((key, node))
            return
        sub = path
        now_types = in_types
        if tt == "Folder":
            if name == "_types_":
                now_types, sub = True, []
            else:
                sub = path + [name]
        for c in node.get("tags") if isinstance(node.get("tags"), list) else []:
            self.collect_types(c, sub, now_types)

    def type_members(self, type_id, depth=0):
        """Members and parameters of a UDT definition, with its parent definition's first (typeId on a definition)."""
        if not type_id or not isinstance(type_id, str) or depth > 8:
            return {}, {}
        t = self.types.get(type_id)
        if t is None and "/" not in type_id:
            t = self.types.get(type_id.split("/")[-1])
        if t is None:
            return None, None
        members, params = self.type_members(t.get("typeId"), depth + 1) if t.get("typeId") else ({}, {})
        members = dict(members or {})
        params = dict(params or {})
        params.update(_params(t, {}))
        for m in t.get("tags") if isinstance(t.get("tags"), list) else []:
            if isinstance(m, dict) and isinstance(m.get("name"), str) and m.get("name"):
                members[m["name"]] = _merge(members.get(m["name"]), m)
        return members, params

    def walk(self, node, folder, params, instance, inherited=False):
        if isinstance(node, list):
            for c in node:
                self.walk(c, folder, params, instance, inherited)
            return
        if not isinstance(node, dict):
            return
        where = "/".join(folder)
        tt = self.kind_of(node, where)
        name = self.name_of(node, where)
        if tt == "Folder" and name == "_types_" and not folder:
            return
        if not name and (tt == "Provider" or (tt is None and not folder and "tags" in node
                                              and "valueSource" not in node and "opcItemPath" not in node)):
            self.walk(self.items(node, "tags", where), folder, params, instance)
            return
        if tt == "UdtType":
            return
        if not name:
            self.nameless(node, folder, tt)
            return
        stub = tt is None and isinstance(node.get("tags"), list) and "valueSource" not in node and \
            "opcItemPath" not in node
        if tt == "Folder" or stub:
            # a member written with only its name and members (its type is inherited) is a folder of members
            self.walk(self.items(node, "tags", where), folder + [name], params, instance, inherited)
            return
        if tt == "UdtInstance":
            self.instance(node, folder, params, inherited)
            return
        if tt == "AtomicTag" or "valueSource" in node or "opcItemPath" in node or inherited or tt is None:
            self.atomic(node, folder, params, instance, inherited)
            return
        self.gap("tag %s: tagType %r is not read" % ("/".join(folder + [name]), tt))

    def instance(self, node, folder, outer_params, inherited=False):
        """A UDT instance: the definition's members (with its parent definition's), the instance's overrides merged
        onto them property by property, alarms and event scripts merged by name (Exporting and Importing Tags:
        "complex structures like Event Scripts and Alarm configurations will be merged with inherited
        definitions"). Parameters: the definition's defaults, then the instance's own values, a value bound to a
        parameter being filled from the enclosing instance; outer parameters are not visible otherwise."""
        name = self.name_of(node, "/".join(folder))
        type_id = node.get("typeId")
        if type_id is not None and not isinstance(type_id, str):
            self.bad("/".join(folder + [name]), "typeId", type_id, "text")
            type_id = None
        members, tparams = self.type_members(type_id)
        missing_def = members is None or not type_id
        if members is None:
            self.gap("UDT instance %s: its definition %s is not in the supplied tag exports, so members the instance "
                     "does not override are not read, and the properties of the ones it does are only what the "
                     "instance changes" % ("/".join(folder + [name]), type_id))
        elif not type_id:
            self.gap("UDT instance %s: its type (typeId) is not in the export%s, so members it does not list are not "
                     "read, and the properties of the ones it lists are only what it states" % (
                         "/".join(folder + [name]),
                         " (inherited from a definition that is not in the supplied tag exports)" if inherited else ""))
        if missing_def:
            members, tparams = {}, {}
        params = dict(tparams)
        own = _params(node, outer_params)
        params.update(own)
        params["ParentInstanceName"] = outer_params.get("InstanceName", "")
        params["RootInstanceName"] = outer_params.get("RootInstanceName") or name
        params["InstanceName"] = name
        params["PathToParentFolder"] = "/".join(folder)
        for m in self.items(node, "tags", "/".join(folder + [name])):
            if isinstance(m, dict) and isinstance(m.get("name"), str) and m.get("name"):
                members[m["name"]] = _merge(members.get(m["name"]), m)
            elif isinstance(m, dict):
                self.nameless(m, folder + [name], m.get("tagType") if isinstance(m.get("tagType"), str) else None)
        path = folder + [name]
        tag = {"name": "/".join(path), "tag_type": "UdtInstance", "udt_type": type_id,
               "parameters": dict((k, v if not isinstance(v, Unresolved) else "not resolved: " + v.why)
                                  for k, v in own.items())}
        self.tags.append(tag)
        for mname in members:
            self.walk(members[mname], path, params, "/".join(path), missing_def)

    def definitions(self):
        """Every UDT definition in this file, as written: members with their bindings unfilled (a definition's
        parameters are filled per instance), alarms with their properties."""
        for key, node in self.own_types:
            folder = ["_types_"] + key.split("/")
            self.tags.append({"name": "/".join(folder), "tag_type": "UdtType", "udt_definition": key,
                              "parent_type": node.get("typeId") if isinstance(node.get("typeId"), str) else None,
                              "parameters": dict((k, v if not isinstance(v, Unresolved) else None)
                                                 for k, v in _params(node, {}).items())})
            self.def_walk(self.items(node, "tags", "/".join(folder)), folder, key)

    def def_walk(self, nodes, folder, key):
        for m in nodes if isinstance(nodes, list) else []:
            if not isinstance(m, dict):
                continue
            where = "/".join(folder)
            tt = self.kind_of(m, where)
            name = self.name_of(m, where)
            if not name:
                self.nameless(m, folder, tt)
            elif tt == "Folder" or (tt is None and isinstance(m.get("tags"), list)):
                self.def_walk(self.items(m, "tags", where), folder + [name], key)
            elif tt == "UdtInstance":
                self.tags.append({"name": "/".join(folder + [name]), "tag_type": "UdtInstance",
                                  "udt_type": m.get("typeId") if isinstance(m.get("typeId"), str) else None,
                                  "udt_definition": key})
            else:
                self.atomic(m, folder, None, None, definition=key)

    def atomic(self, node, folder, params, instance, inherited=False, definition=None):
        name = self.name_of(node, "/".join(folder))
        path = folder + [name]
        full = "/".join(path)
        tag = {"name": full, "tag_type": node.get("tagType") or "AtomicTag", "folder": "/".join(folder)}
        if definition is not None:
            tag["udt_definition"] = definition
            params = {}
        else:
            params = dict(params, TagName=name, PathToTag=full)
        if full.lower() in self.paths:
            self.gap("tag path %s appears more than once; each is kept as written" % full)
        self.paths[full.lower()] = True

        def bound(v, key=None, want=None):
            if definition is not None and isinstance(v, dict) and str(v.get("bindType", "")).lower() == "parameter":
                return None, "UDT definition member: bound to %s, filled per instance" % v.get("binding")
            val, note = bound_value(v, params)
            if want == "text" and val is not None and not isinstance(val, str):
                self.bad(full, key, val, "text")
                return None, "a %s, not read" % type(val).__name__
            if want == "value" and isinstance(val, dict):
                return None, note
            return val, note
        for k in node:
            if k not in TAG_KEYS_READ:
                self.unread_tag[k] = self.unread_tag.get(k, 0) + 1
        off = []
        for key, what in (("enabled", "the tag's enabled property"), ("alarmEvalEnabled", "alarm evaluation on the tag")):
            if key in node:
                val, note = bound(node[key])
                if val is False or str(val).lower() == "false":
                    off.append(("off", "%s is false" % what))
                    if key == "enabled":
                        tag["tag_enabled"] = False
                elif val is None:
                    off.append(("unknown", "%s is %s" % (what, note)))
                elif val is not True and str(val).lower() != "true":
                    off.append(("unknown", "%s is %r" % (what, val)))
        vs = node.get("valueSource") or ("opc" if node.get("opcItemPath") else None)
        if vs is not None and not isinstance(vs, str):
            self.bad(full, "valueSource", vs, "text")
            vs = "not stated"
        if vs is None and inherited:
            tag["value_source"] = "not stated"
            tag.setdefault("notes", []).append("value source not in the export: inherited from a UDT definition "
                                               "that is not in the supplied tag exports")
        else:
            vs = vs or "memory"
            tag["value_source"] = vs
            if vs not in VALUE_SOURCES and vs != "not stated":
                self.gap("tag %s: value source %r is not one of the documented codes" % (full, vs))
        if instance:
            tag["udt_instance"] = instance
        for key, out in (("dataType", "data_type"), ("documentation", "documentation"), ("tooltip", "tooltip"),
                         ("readOnly", "read_only"), ("expression", "expression"), ("query", "query"),
                         ("datasource", "datasource"), ("opcServer", "opc_server")):
            if key in node:
                val, note = bound(node[key], key, "value" if key == "readOnly" else "text")
                if val is not None:
                    tag[out] = val
                elif note:
                    tag.setdefault("notes", []).append("%s %s" % (key, note))
        if node.get("opcItemPath") not in (None, ""):
            raw = node["opcItemPath"]
            val, note = bound(raw, "opcItemPath", "text")
            if isinstance(raw, dict):
                tag["opc_item_path_binding"] = raw.get("binding")
            if val and not isinstance(raw, dict) and PARAM_RE.search(val) and (instance or definition):
                tag["opc_item_path"] = val
                tag["opc_unresolved"] = ("written as plain text containing %s, not as a parameter binding; Ignition "
                                         "reads such text as written (UDT Parameters page), so no address is taken "
                                         "from it" % ", ".join(sorted(set(m.group(0) for m in PARAM_RE.finditer(val)))))
                self.gap("tag %s: OPC item path %s" % (full, tag["opc_unresolved"]))
            elif val:
                tag["opc_item_path"] = val
            elif definition:
                tag["definition_binding"] = note
            else:
                tag["opc_unresolved"] = note
                self.gap("tag %s: OPC item path %s" % (full, note))
        if "sourceTagPath" in node:
            val, note = bound(node["sourceTagPath"], "sourceTagPath", "text")
            if val:
                tag["source_tag_path"] = val
                tag["source_tag"] = relative_path(val, folder)
            elif definition:
                tag["definition_binding"] = note
            else:
                self.gap("tag %s: source tag path %s" % (full, note))
        scripts = []
        for ev in self.items(node, "eventScripts", full):
            if isinstance(ev, dict) and isinstance(ev.get("script"), str) and ev["script"]:
                scripts.append({"event": ev.get("eventid") if isinstance(ev.get("eventid"), str) else None,
                                "script": ev["script"], "enabled": ev.get("enabled")})
            elif isinstance(ev, dict) and ev.get("script"):
                self.bad(full, "eventScripts script", ev.get("script"), "text")
        if scripts:
            tag["event_scripts"] = scripts
        alarms = []
        for a in self.items(node, "alarms", full):
            if not isinstance(a, dict):
                continue
            rec = {}
            if a.get("_override_merged"):
                rec["status"] = "experimental"
                rec["reading"] = ALARM_OVERRIDE_READING
            for k in a:
                if k not in ALARM_KEYS_READ and k != "_override_merged":
                    self.unread_alarm[k] = self.unread_alarm.get(k, 0) + 1
            for key, out in (("name", "name"), ("mode", "mode"), ("setpointA", "setpoint"), ("setpointB", "setpoint_b"),
                             ("priority", "priority"), ("label", "label"), ("displayPath", "display_path"),
                             ("notes", "notes"), ("deadband", "deadband"), ("timeOnDelaySeconds", "on_delay_s"),
                             ("timeOffDelaySeconds", "off_delay_s"), ("enabled", "enabled"),
                             ("activePipeline", "active_pipeline")):
                if key in a:
                    val, note = bound(a[key], key, "text" if key in ("name", "mode", "label", "displayPath", "notes",
                                                                     "activePipeline") else "value")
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


MERGE_BY = {"tags": "name", "alarms": "name", "eventScripts": "eventid"}


def _merge(base, override):
    """An instance's (or child definition's) member merged onto the definition's: each property the override
    states replaces the inherited one; members, alarms and event scripts are merged item by item by name (event
    scripts by event), and parameters value by value, so nothing the override does not restate is lost."""
    if base is None:
        return override
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override
    out = dict(base)
    for k, v in override.items():
        key = MERGE_BY.get(k)
        if key and isinstance(v, list) and isinstance(base.get(k), list):
            order, by = [], {}
            def ident(c):
                return c.get(key) if isinstance(c.get(key), str) else ("unnamed", id(c))
            for c in base[k]:
                if isinstance(c, dict):
                    order.append(ident(c))
                    by[ident(c)] = c
            for c in v:
                if isinstance(c, dict):
                    if ident(c) not in by:
                        order.append(ident(c))
                        by[ident(c)] = c
                    else:
                        by[ident(c)] = _merge(by[ident(c)], c)
                        if k == "alarms":
                            by[ident(c)]["_override_merged"] = True
            out[k] = [by[n] for n in order]
        elif k == "parameters" and isinstance(v, dict) and isinstance(base.get(k), dict):
            merged = dict(base[k])
            merged.update(v)
            out[k] = merged
        else:
            out[k] = v
    return out


def is_tag_export(data):
    return isinstance(data, (dict, list)) and "tagType" in json.dumps(data)[:400000]


def collect_types(data, types=None):
    """UDT definitions of a tag export, by path (and by bare name), for read_tags across several files."""
    r = TagReader("", types)
    r.collect_types(data, [], False)
    return r.types


def read_tags(file, data, types=None):
    """Tags of an Ignition tag JSON export.  Returns {"tags": [...], "gaps": [...]}.

    types: UDT definitions from every tag export of the run (collect_types), so an instance can use a definition
    exported in another file. The file's own definitions are also returned as tag_type UdtType records with their
    members, bindings unfilled."""
    r = TagReader(file, dict(types) if types else None)
    r.collect_types(data, [], False)
    r.walk(data, [], {}, None)
    r.definitions()
    if r.malformed:
        r.gap("%d propert%s with a value of an unexpected type, not read: %s%s" % (
            len(r.malformed), "y" if len(r.malformed) == 1 else "ies", "; ".join(r.malformed[:10]),
            "; ..." if len(r.malformed) > 10 else ""))
    for what, d in (("tag", r.unread_tag), ("alarm", r.unread_alarm)):
        if d:
            r.gap("%s properties not read (history, scaling, security, pipelines and the like): %s" % (
                what, ", ".join("%s (%d)" % (k, d[k]) for k in sorted(d))))
    return {"tags": r.tags, "gaps": r.gaps}


# --------------------------------------------------------------------------
# Project export (.zip) or project folder
# --------------------------------------------------------------------------

PROJECT_KEYS = ("title", "parent", "inheritable", "enabled", "description")


def _ignition_project_json(data):
    """project.json of an Ignition project: an object whose keys are the manual's project.json fields."""
    try:
        pj = json.loads(data.decode("utf-8-sig") if isinstance(data, bytes) else data)
    except (ValueError, UnicodeDecodeError):
        return False
    return isinstance(pj, dict) and bool(pj) and any(k in pj for k in ("title", "inheritable", "parent")) and \
        all(k in PROJECT_KEYS for k in pj)


def is_project(path):
    """An Ignition project folder or export, on positive evidence: a project.json with the manual's fields, or
    resource folders (resource.json) under a com.inductiveautomation.* or ignition module folder. A project.json of
    another tool (Nx, for example) is not enough."""
    if os.path.isdir(path):
        pj = os.path.join(path, "project.json")
        if os.path.isfile(pj):
            with open(pj, "rb") as f:
                if _ignition_project_json(f.read(MAX_FILE_BYTES)):
                    return True
        for d in os.listdir(path) if os.path.isfile(pj) else []:
            if (d.startswith("com.inductiveautomation.") or d == "ignition") and os.path.isdir(os.path.join(path, d)):
                for _, _, fns in os.walk(os.path.join(path, d)):
                    if "resource.json" in fns:
                        return True
        return False
    if path.lower().endswith(".zip") and zipfile.is_zipfile(path):
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                for n in names:
                    if n.rsplit("/", 1)[-1] == "project.json" and z.getinfo(n).file_size < MAX_FILE_BYTES and \
                            _ignition_project_json(z.read(n)):
                        return True
                return any(n.endswith("/resource.json") and re.match(r"^(?:[^/]+/)?(com\.inductiveautomation\.[^/]+|"
                                                                     r"ignition)/", n) for n in names)
        except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error):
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


NQ_META = ("experimental: read from the resource.json attributes; the names match the manual's Named Query "
           "settings (Query Type, Database Connection, Enabled, Parameters of type Value, QueryString or Database), "
           "the JSON layout is not shown in the manual")
NQ_QUERY_TYPES = {"Query": False, "ScalarQuery": False, "UpdateQuery": True}


def named_query(name, sql, attrs=None):
    """A named query: SQL text read by pattern, plus the resource.json attributes (experimental)."""
    sql = sql or ""
    verbs = [m.group(1).lower() for m in SQL_VERB_RE.finditer(sql)]
    uncommented = SQL_COMMENT_RE.sub(" ", sql)
    code = re.sub(r"'(?:[^']|'')*'", "''", uncommented)
    params = sorted(set(SQL_PARAM_RE.findall(code)))
    # QueryString parameters are written {name} (Named Query Parameters page), also inside quotes
    qs = sorted(set(re.findall(r"\{([A-Za-z_]\w*)\}", uncommented)))
    ctes = set(n.lower() for n in re.findall(r"(?i)(?:\bwith(?:\s+recursive)?|,)\s*([A-Za-z_]\w*)\s+as\s*\(", code))
    tables = sorted(set(t.strip("\"`[]") for t in SQL_TABLE_RE.findall(code)) - set(
        t for t in (x.strip("\"`[]") for x in SQL_TABLE_RE.findall(code)) if t.lower() in ctes))
    wr = sorted(set(m.group(1).lower() for m in SQL_WRITE_ANY_RE.finditer(code)))
    if wr:
        writes, basis = True, "a statement that writes (%s)" % ", ".join(wr)
    elif re.search(r"(?i)\b(exec|execute|call)\b", code):
        writes, basis = "unknown", "calls a stored procedure, whose effect is not in the export"
    else:
        writes, basis = False, "only reading statements" if verbs else "no statement found"
    q = {"name": name, "statements": verbs, "parameters": params, "querystring_parameters": qs, "tables": tables,
         "writes_database": writes, "writes_basis": basis,
         "reading": "SQL text read by pattern: statement keywords, :name and {name} parameters, table names after "
                    "FROM/JOIN/INTO/UPDATE (WITH names left out); not a SQL parser"}
    if attrs:
        meta = {"status": NQ_META}
        for k in ("type", "database", "enabled"):
            if k in attrs:
                meta[k] = attrs[k]
        decl = [p for p in attrs.get("parameters") or [] if isinstance(p, dict)]
        if decl:
            meta["parameters"] = [{"name": p.get("identifier"), "type": p.get("type"), "sql_type": p.get("sqlType")}
                                  for p in decl]
        q["metadata"] = meta
        if NQ_QUERY_TYPES.get(attrs.get("type")) is True and writes is not True:
            q["writes_database"], q["writes_basis"] = True, "query type UpdateQuery (experimental metadata)"
        named = set(p.get("identifier") for p in decl)
        used = set(params).union(qs)
        if decl and sql:
            q["declared_not_used"] = sorted(n for n in named - used if n and not any(
                p.get("identifier") == n and p.get("type") == "Database" for p in decl))
            q["used_not_declared"] = sorted(used - named)
    return q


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
           "experimental": [], "gaps": gaps, "tag_exports": []}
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
        res["_attrs"] = meta.get("attributes") if isinstance(meta.get("attributes"), dict) else {}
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
        if res["type"] == "named-query" and not any(r["as"] == "named query SQL" for r in res["read"]):
            q = named_query(res["name"], None, res["_attrs"])
            q.update({"file": "%s!%s" % (path, d + "resource.json"), "sql": "not in the export"})
            out["named_queries"].append(q)
        res.pop("_attrs", None)
        out["resources"].append(res)
    outside = {}
    for n in sorted(files):
        if n in owned or n == "project.json" or n.endswith("/resource.json") or n == "resource.json":
            continue
        # not a project resource (no resource.json): a tag export is read as one, anything else is counted per folder
        if n.lower().endswith(".json") and not any(seg.startswith(".") for seg in n.split("/")):
            t = _text(files[n])
            try:
                obj = json.loads(t) if t else None
            except ValueError:
                obj = None
            if obj is not None and is_tag_export(obj) and not (isinstance(obj, dict) and isinstance(obj.get("root"), dict)):
                out["tag_exports"].append(("%s!%s" % (path, n), obj))
                continue
        top = n.split("/")[0] + "/" if "/" in n else "(project folder)"
        outside.setdefault(top, []).append(n)
    for top, names in sorted(outside.items()):
        gaps.append("%s: %d file(s) in %s are not project resources (no resource.json), not read%s" % (
            path, len(names), top, ": " + ", ".join(names[:5]) + (", ..." if len(names) > 5 else "")))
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
        q = named_query(res.get("name") or n, text, res.get("_attrs"))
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
