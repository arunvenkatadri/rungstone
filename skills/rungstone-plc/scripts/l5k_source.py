"""Rockwell Logix .L5K (ASCII import/export) read into the same element tree the L5X reader takes.

Read-only. parse_project.py calls to_l5x_tree() and gives the tree to parse_l5x(), so an L5K project
produces the same model as the same project exported as L5X: controller, data types, modules, tags
(with aliases, descriptions and member comments), programs, ladder routines (rung neutral text and rung
comments), structured text routines and tasks. No XML is parsed here: the tree is built from the text.

Source the format was checked against: Rockwell Automation, "Logix5000 Controllers Import/Export
Reference Manual", publication 1756-RM084K-EN-P, May 2005 (RSLogix 5000 version 15, IE_VER 2.6),
chapters 2 to 6:
- header remarks, "IE_VER := 2.6;", CONTROLLER name (attributes) ... END_CONTROLLER, with DATATYPE,
  MODULE, TAG, PROGRAM, TASK and CONFIG components in that order;
- '(* ... *)' comments; descriptions in double quotes with $ escapes ($$, $', $Q, $L, $N, $P, $R, $T,
  $xxxx). The manual's own example also writes $" inside a description; that form is accepted too;
- DATATYPE members "TYPE Name[dim] (attributes);" and "BIT Name Host : bit (attributes);";
- TAG declarations "name : TYPE[dims] (attributes) := value;" and "name OF alias (attributes);", with
  Comment<specifier> attributes for member comments;
- PROGRAM name (Main := ..., Fault := ..., Description := ...) with TAG and ROUTINE, FBD_ROUTINE,
  ST_ROUTINE and SFC_ROUTINE components;
- ladder ROUTINE rungs "N: neutral text;" (other rung types for online edits), "RC: "comment";" before a
  rung; ST_ROUTINE lines that start with a single quote; LOGIC blocks for online edits;
- TASK name (Type := ..., Rate := ..., Priority := ...) followed by "program;" lines.

Not read, and reported as not read: FBD and SFC routines (their L5K text form is not decoded here),
ST routines exported with online edits (LOGIC blocks: which edit runs is not known from the file),
add-on instruction definitions and any other component that edition of the manual does not describe,
and every program of a GuardLogix (safety) controller, because that edition does not say how safety
programs and tasks are marked in an L5K file.
"""

import re
import xml.etree.ElementTree as ET  # Element building only; nothing is parsed as XML here

KNOWN_SKIP = {"CONFIG", "TREND", "CONNECTION", "COORDINATE_SYSTEM"}
WORD_RE = re.compile(r"[A-Za-z_][\w:]*")


class L5KError(Exception):
    pass


def strip_comments(text):
    """Blank '(* ... *)' comments outside strings; newlines are kept so line numbers stay right."""
    out, i, n, q = [], 0, len(text), None
    while i < n:
        ch = text[i]
        if q:
            out.append(ch)
            if ch == "$" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == q:
                q = None
            i += 1
            continue
        if ch in "\"'":
            q = ch
            out.append(ch)
            i += 1
            continue
        if text.startswith("(*", i):
            e = text.find("*)", i + 2)
            e = n if e < 0 else e + 2
            out.append(re.sub(r"[^\n]", " ", text[i:e]))
            i = e
            continue
        out.append(ch)
        i += 1
    return "".join(out)


ESC = {"$": "$", "'": "'", "Q": '"', "q": '"', '"': '"', "L": "\n", "l": "\n", "N": "\r\n", "n": "\r\n",
       "P": "\f", "p": "\f", "R": "\r", "r": "\r", "T": "\t", "t": "\t"}


def unquote(value):
    """Text of one or more adjacent quoted strings ("a" "b"), with $ escapes resolved."""
    out = []
    for m in re.finditer(r'"((?:\$.|[^"$])*)"|\'((?:\$.|[^\'$])*)\'', value, re.S):
        s = m.group(1) if m.group(1) is not None else m.group(2)
        i, buf = 0, []
        while i < len(s):
            if s[i] == "$" and i + 1 < len(s):
                h = s[i + 1:i + 5]
                if re.fullmatch(r"[0-9A-Fa-f]{4}", h):
                    buf.append(chr(int(h, 16)))
                    i += 5
                    continue
                buf.append(ESC.get(s[i + 1], s[i + 1]))
                i += 2
                continue
            buf.append(s[i])
            i += 1
        out.append("".join(buf))
    return "".join(out) if out else value.strip()


class Scanner(object):
    def __init__(self, text):
        self.t = text
        self.i = 0

    def line(self):
        return self.t.count("\n", 0, self.i) + 1

    def ws(self):
        while self.i < len(self.t) and self.t[self.i].isspace():
            self.i += 1

    def peek_word(self):
        self.ws()
        m = WORD_RE.match(self.t, self.i)
        return m.group(0).upper() if m else None

    def word(self):
        self.ws()
        m = WORD_RE.match(self.t, self.i)
        if not m:
            raise L5KError("line %d: a name was expected" % self.line())
        self.i = m.end()
        return m.group(0)

    def name(self):
        """A component name: a word, or a quoted/odd token up to whitespace or '('."""
        self.ws()
        m = re.compile(r"[^\s(;]+").match(self.t, self.i)
        if not m:
            raise L5KError("line %d: a name was expected" % self.line())
        self.i = m.end()
        return m.group(0)

    def parens(self):
        """Inner text of a balanced '( ... )' at the cursor (strings respected), or None."""
        self.ws()
        if self.i >= len(self.t) or self.t[self.i] != "(":
            return None
        depth, q, j = 0, None, self.i
        while j < len(self.t):
            ch = self.t[j]
            if q:
                if ch == "$":
                    j += 2
                    continue
                if ch == q:
                    q = None
            elif ch in "\"'":
                q = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    inner = self.t[self.i + 1:j]
                    self.i = j + 1
                    return inner
            j += 1
        raise L5KError("line %d: '(' is not closed" % self.line())

    def statement(self):
        """Text up to the next ';' outside strings (the ';' is consumed, not returned)."""
        self.ws()
        q, j, start = None, self.i, self.i
        while j < len(self.t):
            ch = self.t[j]
            if q:
                if ch == "$":
                    j += 2
                    continue
                if ch == q:
                    q = None
            elif ch in "\"'":
                q = ch
            elif ch == ";":
                self.i = j + 1
                return self.t[start:j]
            j += 1
        raise L5KError("line %d: ';' expected before the end of the file" % self.line())

    def skip_to_end(self, kw):
        """Move past END_<kw>; returns the text skipped."""
        m = re.compile(r"\bEND_%s\b" % re.escape(kw), re.I).search(self.t, self.i)
        if not m:
            raise L5KError("line %d: END_%s not found" % (self.line(), kw))
        body = self.t[self.i:m.start()]
        self.i = m.end()
        return body

    def expect_end(self, kw):
        w = self.peek_word()
        if w != "END_" + kw:
            raise L5KError("line %d: END_%s expected, found %s" % (self.line(), kw, w))
        self.word()


def split_attrs(inner):
    """{key: raw value} from 'Key := value, Key := "text" "more", ...'."""
    out = {}
    if not inner:
        return out
    parts, depth, q, cur = [], 0, None, []
    i = 0
    while i < len(inner):
        ch = inner[i]
        if q:
            cur.append(ch)
            if ch == "$" and i + 1 < len(inner):
                cur.append(inner[i + 1])
                i += 2
                continue
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            cur.append(ch)
        elif ch in "([":
            depth += 1
            cur.append(ch)
        elif ch in ")]":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    for p in parts:
        if ":=" in p:
            k, v = p.split(":=", 1)
            out[k.strip()] = v.strip()
    return out


def attr(attrs, key):
    """Value of an attribute (case-insensitive key); a quoted value is returned unquoted."""
    for k, v in attrs.items():
        if k.lower() == key.lower():
            return unquote(v) if v[:1] in "\"'" else v
    return None


def add_description(el, attrs):
    d = attr(attrs, "Description")
    if d is not None:
        sub = ET.SubElement(el, "Description")
        sub.text = d


def dims_of(spec):
    """'[5, 10, 2]' -> '5 10 2' (the L5X Dimensions form)."""
    m = re.search(r"\[([^\]]*)\]", spec or "")
    return " ".join(x.strip() for x in m.group(1).split(",")) if m else None


def build_datatype(sc, parent):
    name = sc.name()
    attrs = split_attrs(sc.parens())
    dt = ET.SubElement(parent, "DataType", {"Name": name})
    add_description(dt, attrs)
    members = ET.SubElement(dt, "Members")
    while sc.peek_word() != "END_DATATYPE":
        st = sc.statement().strip()
        if not st:
            continue
        mattrs = {}
        pm = re.search(r"\((.*)\)\s*$", st, re.S)
        if pm:
            mattrs = split_attrs(pm.group(1))
            st = st[:pm.start()].strip()
        toks = st.split()
        if toks and toks[0].upper() == "BIT" and len(toks) >= 2:
            m = ET.SubElement(members, "Member", {"Name": toks[1], "DataType": "BIT"})
            if len(toks) >= 5:
                m.set("Target", toks[2])
                m.set("BitNumber", toks[4])
        elif len(toks) >= 2:
            typ, mname = toks[0], toks[1]
            dim = dims_of(mname)
            m = ET.SubElement(members, "Member", {"Name": mname.split("[")[0], "DataType": typ})
            if dim:
                m.set("Dimension", dim)
        else:
            continue
        if attr(mattrs, "Hidden") in ("1", "true", "Yes"):
            m.set("Hidden", "true")
        add_description(m, mattrs)
    sc.expect_end("DATATYPE")


def build_module(sc, parent):
    name = sc.name()
    attrs = split_attrs(sc.parens())
    sc.skip_to_end("MODULE")
    m = ET.SubElement(parent, "Module", {"Name": name})
    for k_l5k, k_l5x in (("CatalogNumber", "CatalogNumber"), ("Parent", "ParentModule")):
        v = attr(attrs, k_l5k)
        if v:
            m.set(k_l5x, v)
    add_description(m, attrs)
    slot = attr(attrs, "Slot")
    if slot:
        ports = ET.SubElement(m, "Ports")
        ET.SubElement(ports, "Port", {"Address": slot})


def build_tags(sc, parent):
    tags = ET.SubElement(parent, "Tags")
    while sc.peek_word() != "END_TAG":
        st = sc.statement().strip()
        if not st:
            continue
        m = re.match(r"(\S+)\s+OF\s+(\S+)\s*(\((.*)\))?\s*$", st, re.S | re.I)
        if m:
            attrs = split_attrs(m.group(4))
            t = ET.SubElement(tags, "Tag", {"Name": m.group(1), "TagType": "Alias", "AliasFor": m.group(2)})
        else:
            m = re.match(r"(\S+)\s+:\s+(\S+)\s*(.*)$", st, re.S)
            if not m:
                continue
            typ = m.group(2)
            rest = m.group(3)
            attrs = {}
            if rest.startswith("("):
                sub = Scanner(rest)
                attrs = split_attrs(sub.parens())
            t = ET.SubElement(tags, "Tag", {"Name": m.group(1), "TagType": "Base", "DataType": typ.split("[")[0]})
            d = dims_of(typ)
            if d:
                t.set("Dimensions", d)
        for k in ("Usage", "Class", "Constant", "ExternalAccess"):
            v = attr(attrs, k)
            if v:
                t.set(k, v)
        add_description(t, attrs)
        comments = [(k[len("Comment"):], v) for k, v in attrs.items()
                    if k.lower().startswith("comment") and len(k) > len("Comment")]
        if comments:
            cs = ET.SubElement(t, "Comments")
            for spec, v in comments:
                c = ET.SubElement(cs, "Comment", {"Operand": spec.strip()})
                c.text = unquote(v)
    sc.expect_end("TAG")
    return tags


def build_ladder(sc, routines, name, attrs):
    rt = ET.SubElement(routines, "Routine", {"Name": name, "Type": "RLL"})
    add_description(rt, attrs)
    content = ET.SubElement(rt, "RLLContent")
    pending = None
    n = 0
    while sc.peek_word() != "END_ROUTINE":
        st = sc.statement().strip()
        m = re.match(r"([A-Za-z]{1,2})\s*:\s*(.*)$", st, re.S)
        if not m:
            continue
        kind, body = m.group(1), m.group(2).strip()
        if kind.upper() == "RC":
            pending = unquote(body)
            continue
        rung = ET.SubElement(content, "Rung", {"Number": str(n), "Type": kind})
        n += 1
        if pending is not None:
            c = ET.SubElement(rung, "Comment")
            c.text = pending
            pending = None
        tx = ET.SubElement(rung, "Text")
        tx.text = re.sub(r"\s*\n\s*", " ", body) + ";"
    sc.expect_end("ROUTINE")


def build_st(sc, routines, name, attrs, unread):
    body = sc.skip_to_end("ST_ROUTINE")
    if re.search(r"^\s*LOGIC\b", body, re.I | re.M):
        unread.append((name, "ST", "has online edits (LOGIC blocks for the original, test and pending edits); "
                                   "which of them runs is not known from the file, so it was not read."))
        return
    rt = ET.SubElement(routines, "Routine", {"Name": name, "Type": "ST"})
    add_description(rt, attrs)
    content = ET.SubElement(rt, "STContent")
    n = 0
    for raw in body.splitlines():
        s = raw.strip()
        if not s or s[0] not in "'‘":
            continue
        ln = ET.SubElement(content, "Line", {"Number": str(n)})
        ln.text = s[1:]
        n += 1


def build_program(sc, parent, unread, read_logic):
    name = sc.name()
    attrs = split_attrs(sc.parens())
    p = ET.SubElement(parent, "Program", {"Name": name})
    for k_l5k, k_l5x in (("Main", "MainRoutineName"), ("Fault", "FaultRoutineName"), ("Type", "Type"),
                         ("Class", "Class")):
        v = attr(attrs, k_l5k)
        if v:
            p.set(k_l5x, v)
    add_description(p, attrs)
    routines = ET.SubElement(p, "Routines")
    while True:
        w = sc.peek_word()
        if w == "END_PROGRAM":
            sc.word()
            break
        if w is None:
            raise L5KError("line %d: END_PROGRAM expected" % sc.line())
        sc.word()
        if w == "TAG":
            tags = build_tags(sc, p)
            p.remove(tags)
            p.insert(0, tags)
            continue
        rname = sc.name()
        rattrs = split_attrs(sc.parens())
        if w == "ROUTINE":
            build_ladder(sc, routines, rname, rattrs)
        elif w == "ST_ROUTINE":
            build_st(sc, routines, rname, rattrs, unread)
        elif w in ("FBD_ROUTINE", "SFC_ROUTINE"):
            sc.skip_to_end(w)
            unread.append((rname, w.split("_")[0], "%s routine in an L5K file: Rungstone reads %s logic from "
                           ".L5X only, so it was not read." % (w.split("_")[0], w.split("_")[0])))
        else:
            sc.skip_to_end(w)
            unread.append((rname, w, "%s component inside a program is not described in the L5K documentation "
                                     "this reader was checked against, so it was not read." % w))
    if not read_logic:
        parent.remove(p)
    return name


def to_l5x_tree(text, safety_re):
    """(root element shaped like an L5X RSLogix5000Content, notes) for an L5K text.

    notes: {"unread": [(program or None, item, language, reason)], "guardlogix": bool, "ie_ver": str|None,
    "programs": [names]}."""
    text = strip_comments(text)
    notes = {"unread": [], "guardlogix": False, "ie_ver": None, "programs": []}
    m = re.search(r"^\s*IE_VER\s*:=\s*([\d.]+)\s*;", text, re.M)
    if m:
        notes["ie_ver"] = m.group(1)
    m = re.search(r"^\s*CONTROLLER\b", text, re.M)
    if not m:
        raise L5KError("no CONTROLLER component found")
    sc = Scanner(text)
    sc.i = m.end()
    cname = sc.name()
    cattrs = split_attrs(sc.parens())
    root = ET.Element("RSLogix5000Content", {"TargetName": cname, "TargetType": "Controller"})
    ctrl = ET.SubElement(root, "Controller", {"Name": cname})
    ptype = attr(cattrs, "ProcessorType")
    if ptype:
        ctrl.set("ProcessorType", ptype)
    major = attr(cattrs, "Major")
    if major:
        ctrl.set("MajorRev", major)
    add_description(ctrl, cattrs)
    notes["processor"] = ptype
    read_logic = not (ptype and safety_re.search(ptype))
    notes["guardlogix"] = not read_logic
    dts = ET.SubElement(ctrl, "DataTypes")
    mods = ET.SubElement(ctrl, "Modules")
    aois = ET.SubElement(ctrl, "AddOnInstructionDefinitions")
    progs = ET.SubElement(ctrl, "Programs")
    tasks = ET.SubElement(ctrl, "Tasks")
    unread_progs = []
    while True:
        w = sc.peek_word()
        if w == "END_CONTROLLER":
            break
        if w is None:
            raise L5KError("line %d: END_CONTROLLER expected" % sc.line())
        sc.word()
        if w == "DATATYPE":
            build_datatype(sc, dts)
        elif w == "MODULE":
            build_module(sc, mods)
        elif w == "TAG":
            tags = build_tags(sc, ctrl)
            if not read_logic:
                ctrl.remove(tags)
        elif w == "PROGRAM":
            unread = []
            pname = build_program(sc, progs, unread, read_logic)
            notes["programs"].append(pname)
            notes["unread"].extend((pname,) + u for u in unread)
            if not read_logic:
                unread_progs.append(pname)
        elif w == "TASK":
            tname = sc.name()
            tattrs = split_attrs(sc.parens())
            t = ET.SubElement(tasks, "Task", {"Name": tname})
            for k in ("Type", "Priority", "Class"):
                v = attr(tattrs, k)
                if v:
                    t.set(k, v)
            rate = attr(tattrs, "Rate")
            if rate:
                t.set("RateL5K", rate)
            add_description(t, tattrs)
            sp = ET.SubElement(t, "ScheduledPrograms")
            while sc.peek_word() != "END_TASK":
                pn = sc.statement().strip()
                if pn:
                    ET.SubElement(sp, "ScheduledProgram", {"Name": pn})
            sc.expect_end("TASK")
        elif w in KNOWN_SKIP:
            sc.skip_to_end(w)   # controller object settings and trends: no logic
        else:
            iname = sc.name()
            sc.skip_to_end(w)
            label = "AOI " + iname if w == "ADD_ON_INSTRUCTION_DEFINITION" else "%s %s" % (w, iname)
            notes["unread"].append((None, label, None, "%s is not described in the L5K documentation this reader "
                                                       "was checked against (1756-RM084K, version 15), so it was "
                                                       "not read." % w))
    notes["guardlogix_programs"] = unread_progs
    for el in (dts, mods, aois, progs, tasks):
        if not len(el):
            ctrl.remove(el)
    return root, notes
