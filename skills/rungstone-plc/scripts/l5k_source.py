"""Rockwell Logix .L5K (ASCII import/export) read into the same element tree the L5X reader takes.

Read-only. parse_project.py calls to_l5x_tree() and gives the tree to parse_l5x(), so an L5K project produces the
same model as the same project exported as L5X (timer and counter presets stay as written in the rung text):
controller, data types, modules, tags (with aliases, descriptions and member comments), programs, ladder routines
(rung neutral text and rung comments), structured text routines and tasks. No XML is parsed here: the tree is
built from the text.

Source: Rockwell Automation, "Logix 5000 Controllers Import/Export Reference Manual", publication
1756-RM014E-EN-P, November 2026 (the owner's copy, read in place). Pages:
- CONTROLLER name (attributes) ... END_CONTROLLER (p.55), ProcessorType (p.57), with DATATYPE, MODULE, TAG,
  PROGRAM, TASK and CONFIG components; a record starting with "REMARK," is a comment (p.50);
- descriptions in double quotes with $ escapes $$, $', $Q, $L, $N (carriage return and line feed), $P, $R, $T
  and $hh (p.41, p.50);
- DATATYPE members and "BIT name host : bit", Hidden := 1 (p.76-77);
- MODULE with CatalogNumber and Parent (p.65 and following);
- TAG statements "name [OF alias] : type ..." (p.124), Comment<specifier> (p.125), ExternalAccess (p.129);
- PROGRAM with Main, Fault, Class (p.196), UseAsFolder (p.197), CHILD_PROGRAMS (p.195); ROUTINE, FBD_ROUTINE,
  ST_ROUTINE and SFC_ROUTINE components;
- ladder rungs "RC: "comment";" and "<RungType> : <neutral text>;" (p.208); TON(timer,preset,accum) (p.221);
- ST_ROUTINE lines that start with a quote (p.285); LOGIC blocks for online edits (p.289-290);
- ADD_ON_INSTRUCTION_DEFINITION (p.97), ENCODED_DATA source protection (p.112);
- TASK with Type, Class, Rate, Priority and "program;" lines (p.313, p.315).
Not in RM014E, so not relied on: IE_VER (recorded as written, never interpreted); '(* ... *)' comments (real
exports start with such a header; they are blanked); $" in a description (RM014E shows it only in the CSV
appendix, p.365; read as a double quote); the unit of Rate (p.313 says microseconds, the safety task example on
p.315 is in milliseconds; kept as written, never converted). MainRoutineName / FaultRoutineName are the L5X names
(p.196); they are accepted in an L5K too.

Nothing is dropped unseen: what the reader does not map (an attribute it does not use, a component or statement it
skips, a routine kind it does not decode) stays in the tree, as the attribute with its L5K name or as an element
holding the raw text (whitespace outside strings made one space, l5k_fold), so l5x_parts.py reports a change to it as
"changed, not read by Rungstone". Every component the reader skips is kept under <L5KComponents>.

Safeguards: an unknown component is skipped to its own END_ line and listed as not read (its END_ keyword is
never taken as a name); a tag statement in no documented form is listed as not read; a completeness check
compares the programs and routines the file declares with those the reader met, and on any shortfall the whole
file is not read (check_complete).

Not read, and reported as not read: FBD and SFC routines (their L5K text form is not decoded here), ST routines
exported with online edits (which edit runs is not known from the file), add-on instruction definitions, a
CHILD_PROGRAMS block with content, source-protected (ENCODED_DATA) content, the routines of a program used as a
folder (they are not executed, p.197), and every program of a safety controller (safety_controller): an S in the
catalog suffix or a safety marking in the file (Class := Safety on a program or task, p.196, p.313; safety tag and
signature attributes). A controller type the reader does not recognise, with no safety marking anywhere in the
file, is read as standard and the output says the type was not recognised.
"""

import re
import xml.etree.ElementTree as ET  # Element building only; nothing is parsed as XML here

from _shared import linear_re
from tag_data import l5k_fold

KNOWN_SKIP = {"CONFIG", "TREND", "CONNECTION", "COORDINATE_SYSTEM"}
WORD_RE = re.compile(r"[A-Za-z_][\w:]*")


class L5KError(Exception):
    pass


REMARK_RE = re.compile(r"[ \t]*REMARK[ \t]*,[^\n]*", re.I)
ST_START_RE = re.compile(r"[ \t]*ST_ROUTINE\b", re.I)
END_ST_RE = re.compile(r"[ \t]*END_ST_ROUTINE\b", re.I)
ST_LINE_RE = re.compile(r"[ \t]*['\u2018]")


def strip_comments(text):
    """Blank comments outside strings; newlines are kept so line numbers stay right.

    A record (line) that starts with REMARK and a comma is a comment (RM014E p.50). '(* ... *)' is not documented
    as a comment form in RM014E, but real exports start with such a header, so it is blanked too."""
    out, i, n, q, in_st = [], 0, len(text), None, False
    while i < n:
        ch = text[i]
        if not q and (i == 0 or text[i - 1] == "\n"):
            m = REMARK_RE.match(text, i)
            if m:
                out.append(" " * (m.end() - i))
                i = m.end()
                continue
            if in_st and END_ST_RE.match(text, i):
                in_st = False
            elif not in_st and ST_START_RE.match(text, i):
                in_st = True
            elif in_st and ST_LINE_RE.match(text, i):
                # an ST_ROUTINE line starts with a quote (p.285) that is not a string delimiter: the line is ST
                # text and is kept exactly as written, comments and quotes included
                e = text.find("\n", i)
                e = n if e < 0 else e
                out.append(text[i:e])
                i = e
                continue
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


QUOTED_RE = linear_re.SpanRegex("<<double>>|<<single>>", double=linear_re.DOUBLE_QUOTED, single=linear_re.SINGLE_QUOTED)


def unquote(value):
    """Text of one or more adjacent quoted strings ("a" "b"), with $ escapes resolved."""
    out = []
    for m in QUOTED_RE.finditer(value):
        s = m.group(0)[1:-1]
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
    # $N is CR LF (RM014E p.41). An .L5X description reaches the model with LF only (XML parsing turns CR LF into
    # LF), so line ends are made the same here.
    return ("".join(out) if out else value.strip()).replace("\r\n", "\n")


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

    def component_head(self, kw):
        """(name or None, attrs) of a component whose keyword kw was just read. An empty block ("CHILD_PROGRAMS"
        straight followed by "END_CHILD_PROGRAMS") has no name; the END_ keyword is never taken as one."""
        self.ws()
        if re.compile(r"END_%s\b" % re.escape(kw), re.I).match(self.t, self.i):
            return None, {}
        name = None
        if self.i < len(self.t) and self.t[self.i] != "(":
            m = re.compile(r"[^\s(;]+").match(self.t, self.i)
            if m and not m.group(0).upper().startswith("END_"):
                name = m.group(0)
                self.i = m.end()
        attrs = split_attrs(self.parens())
        return name or attr(attrs, "Name"), attrs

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


XML_NAME_RE = re.compile(r"^[A-Za-z_][\w.\-]*$")


def keep_rest(el, attrs, used):
    """The attributes the reader does not map, kept on el with their L5K names and values as written (an L5X
    reader does not read them; l5x_parts.py reports a change to one). A name that cannot be an XML name is kept
    as an <L5KAttribute Name=...> child."""
    used = set(u.lower() for u in used)
    for k, v in attrs.items():
        kl = k.lower()
        if kl in used or (kl.startswith("comment") and "comment" in used):
            continue
        if XML_NAME_RE.match(k) and k not in el.attrib:
            el.set(k, l5k_fold(v))
        else:
            ET.SubElement(el, "L5KAttribute", {"Name": k}).text = l5k_fold(v)


def raw_element(parent, kind, name, text):
    """An element holding the raw text of something the reader skips: kind is its L5K keyword."""
    el = ET.SubElement(parent, re.sub(r"[^\w]", "_", kind or "L5KText") or "L5KText", {"Name": name} if name else {})
    el.text = l5k_fold(text)
    return el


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
    keep_rest(dt, attrs, ("Description",))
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
            raw_element(members, "L5KStatement", None, st)
            continue
        if attr(mattrs, "Hidden") in ("1", "true", "Yes"):
            m.set("Hidden", "true")
        add_description(m, mattrs)
        keep_rest(m, mattrs, ("Hidden", "Description"))
    sc.expect_end("DATATYPE")


MODULE_DATA_RE = re.compile(r"\b(ConfigData|InputData|OutputData)\b\s*(?:\([^()]*\))?\s*:=\s*([^;]*);", re.I)
CONNECTION_RE = re.compile(r"\bCONNECTION\s+([^\s(;]+)", re.I)


def module_data(m, attrs, body):
    """A module's configuration and connection data, written in the tree as an .L5X writes them (ConfigTag, and
    InputTag / OutputTag under each Connection), each value as an L5K-form <Data>: tag_data.py fingerprints them.
    The rest of the module's body (connections and their attributes, extended properties ...) is kept, with those
    values taken out, as <L5KBody>: l5x_parts.py reports a change to it."""
    rest = MODULE_DATA_RE.sub(lambda d: "%s := <data>;" % d.group(1), body)
    if rest.strip():
        raw_element(m, "L5KBody", None, rest)
    found = []
    v = attr(attrs, "ConfigData")
    if v:
        found.append((None, "ConfigData", v))
    conns = [(c.start(), c.group(1)) for c in CONNECTION_RE.finditer(body)]
    for d in MODULE_DATA_RE.finditer(body):
        conn = [n for pos, n in conns if pos < d.start()]
        kind = d.group(1)
        found.append((conn[-1] if conn and kind.lower() != "configdata" else None, kind, d.group(2).strip()))
    if not found:
        return
    comm = ET.SubElement(m, "Communications")
    conn_els = {}
    for conn, kind, value in found:
        if kind.lower() == "configdata":
            holder = ET.SubElement(comm, "ConfigTag")
        else:
            if conn not in conn_els:
                cs = comm.find("Connections")
                if cs is None:
                    cs = ET.SubElement(comm, "Connections")
                conn_els[conn] = ET.SubElement(cs, "Connection", {"Name": conn or "?"})
            holder = ET.SubElement(conn_els[conn], "InputTag" if kind.lower() == "inputdata" else "OutputTag")
        ET.SubElement(holder, "Data", {"Format": "L5K"}).text = value


def build_module(sc, parent):
    name = sc.name()
    attrs = split_attrs(sc.parens())
    body = sc.skip_to_end("MODULE")
    # a module with no name is written "$NoName" (not in RM014E: seen in a real export whose .L5X twin has no Name)
    m = ET.SubElement(parent, "Module", {} if name == "$NoName" else {"Name": name})
    for k_l5k, k_l5x in (("CatalogNumber", "CatalogNumber"), ("Parent", "ParentModule")):
        v = attr(attrs, k_l5k)
        if v:
            m.set(k_l5x, v)
    add_description(m, attrs)
    keep_rest(m, attrs, ("CatalogNumber", "Parent", "Description", "Slot", "ConfigData"))
    slot = attr(attrs, "Slot")
    if slot:
        ports = ET.SubElement(m, "Ports")
        ET.SubElement(ports, "Port", {"Address": slot})
    module_data(m, attrs, body)


TAG_NOT_READ = ("this tag statement does not have a form the reader knows (RM014E p.124: \"name : type\" or "
                "\"name OF alias\"), so it was not read.")


def build_tags(sc, parent, unread=None):
    """The TAG component. unread(item, reason) is called for a statement that matches no documented form."""
    tags = ET.SubElement(parent, "Tags")
    while sc.peek_word() != "END_TAG":
        st = sc.statement().strip()
        if not st:
            continue
        # alias: "name OF alias (attributes)", optionally typed "name OF alias : TYPE (attributes)" (RM014E p.124)
        m = re.match(r"(\S+)\s+OF\s+(\S+?)(?:\s+:\s*([^\s(]+))?\s*(\((.*)\))?\s*$", st, re.S | re.I)
        if m:
            attrs = split_attrs(m.group(5))
            t = ET.SubElement(tags, "Tag", {"Name": m.group(1), "TagType": "Alias", "AliasFor": m.group(2)})
        else:
            m = re.match(r"(\S+)\s+:\s+(\S+)\s*(.*)$", st, re.S)
            if not m:
                if unread is not None:
                    unread("TAG statement \"%s\"" % re.sub(r"\s+", " ", st)[:60], TAG_NOT_READ)
                raw_element(tags, "L5KStatement", None, st)
                continue
            typ = m.group(2)
            rest = m.group(3)
            attrs = {}
            sub = Scanner(rest)
            if rest.startswith("("):
                attrs = split_attrs(sub.parens())
            t = ET.SubElement(tags, "Tag", {"Name": m.group(1), "TagType": "Base", "DataType": typ.split("[")[0]})
            d = dims_of(typ)
            if d:
                t.set("Dimensions", d)
            value = rest[sub.i:].strip()
            if value.startswith(":="):
                # the tag's data as written (RM014E: "name : type (attributes) := value"), kept as an .L5X keeps
                # it in <Data Format="L5K">: tag_data.py fingerprints it
                ET.SubElement(t, "Data", {"Format": "L5K"}).text = value[2:].strip()
        for k in ("Usage", "Class", "Constant", "ExternalAccess"):
            v = attr(attrs, k)
            if v and k == "Constant":
                # L5K writes yes or no where L5X writes true or false (RM014E p.129)
                v = {"yes": "true", "no": "false"}.get(v.strip().lower(), v)
            if v:
                t.set(k, v)
        add_description(t, attrs)
        # a MESSAGE, ALARM or axis tag holds its configuration here too (RM014E p.140: "In an .L5K file, message
        # attributes are in the tag statement"): kept, so a change to one is reported
        keep_rest(t, attrs, ("Usage", "Class", "Constant", "ExternalAccess", "Description", "Comment"))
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
    keep_rest(rt, attrs, ("Description",))
    content = ET.SubElement(rt, "RLLContent")
    pending = None
    n = 0
    while sc.peek_word() != "END_ROUTINE":
        st = sc.statement().strip()
        m = re.match(r"([A-Za-z]{1,2})\s*:\s*(.*)$", st, re.S)
        if not m:
            if st:
                raw_element(content, "L5KStatement", None, st)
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


def build_st(sc, routines, name, attrs, unread, program=None):
    body = sc.skip_to_end("ST_ROUTINE")
    if re.search(r"^[^\S\n]*LOGIC\b", body, re.I | re.M):
        unread.append((name, "ST", "has online edits (LOGIC blocks for the original, test and pending edits); "
                                   "which of them runs is not known from the file, so it was not read."))
        if program is not None:
            raw_element(l5k_components(program), "ST_ROUTINE", name, body)
        return
    rt = ET.SubElement(routines, "Routine", {"Name": name, "Type": "ST"})
    add_description(rt, attrs)
    keep_rest(rt, attrs, ("Description",))
    content = ET.SubElement(rt, "STContent")
    n = 0
    for raw in body.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s[0] not in "'‘":
            raw_element(content, "L5KStatement", None, s)
            continue
        ln = ET.SubElement(content, "Line", {"Number": str(n)})
        ln.text = s[1:]
        n += 1


ROUTINE_KINDS = ("ROUTINE", "ST_ROUTINE", "FBD_ROUTINE", "SFC_ROUTINE")


def l5k_components(parent):
    """The <L5KComponents> element of parent, where components the reader skips are kept as raw text."""
    c = parent.find("L5KComponents")
    return c if c is not None else ET.SubElement(parent, "L5KComponents")


def build_program(sc, parent, unread, read_logic, notes_seen):
    name = sc.name()
    attrs = split_attrs(sc.parens())
    p = ET.SubElement(parent, "Program", {"Name": name})
    for k_l5k, k_l5x in (("Main", "MainRoutineName"), ("MainRoutineName", "MainRoutineName"),
                         ("Fault", "FaultRoutineName"), ("FaultRoutineName", "FaultRoutineName"), ("Type", "Type"),
                         ("Class", "Class"), ("UseAsFolder", "UseAsFolder")):
        v = attr(attrs, k_l5k)
        if v:
            p.set(k_l5x, v)
    add_description(p, attrs)
    keep_rest(p, attrs, ("Main", "MainRoutineName", "Fault", "FaultRoutineName", "Type", "Class", "UseAsFolder",
                         "Description"))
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
            tags = build_tags(sc, p, lambda item, why: unread.append((item, None, why)))
            p.remove(tags)
            p.insert(0, tags)
            continue
        if w == "CHILD_PROGRAMS":
            body = sc.skip_to_end(w)
            if body.strip():
                raw_element(l5k_components(p), w, None, body)
                # program hierarchy (RM014E p.195). The reader does not follow it; any program declared in it is
                # caught by the completeness check in to_l5x_tree.
                unread.append(("CHILD_PROGRAMS", None, "the CHILD_PROGRAMS block of this program has content; "
                                                       "Rungstone does not read the program hierarchy from L5K, so "
                                                       "it was not read."))
            continue
        if w not in ROUTINE_KINDS:
            start = sc.i
            rname, _ = sc.component_head(w)
            body = sc.skip_to_end(w)
            raw_element(l5k_components(p), w, rname, sc.t[start:sc.i])
            label = w if not rname else "%s %s" % (w, rname)
            reason = ("%s: source-protected content, which cannot be read." % label if "ENCODED" in w else
                      "%s component inside a program is not one Rungstone reads from L5K, so it was not read." % w)
            unread.append((label, None, reason))
            continue
        notes_seen[0] += 1
        rname = sc.name()
        rattrs = split_attrs(sc.parens())
        if w == "ROUTINE":
            build_ladder(sc, routines, rname, rattrs)
        elif w == "ST_ROUTINE":
            build_st(sc, routines, rname, rattrs, unread, p)
        else:
            body = sc.skip_to_end(w)
            raw_element(l5k_components(p), w, rname, body)
            unread.append((rname, w.split("_")[0], "%s routine in an L5K file: Rungstone reads %s logic from "
                           ".L5X only, so it was not read." % (w.split("_")[0], w.split("_")[0])))
    if not read_logic:
        parent.remove(p)
    return name


# Logix controller catalog numbers: <family>-L<digits><suffix>. A safety (GuardLogix / Compact GuardLogix) controller
# has an S in the suffix (1756-L61S, 1756-L73SXT, 1756-L7SP, 1756-L83ES, 1768-L43S, 1768-L45S, 1769-L36ERMS,
# 5069-L320ERS2); a standard one has none (1756-L73, 1756-L73XT, 1769-L33ER, 5069-L320ER).
LOGIX_CPU_RE = re.compile(r"^(?:1756|1768|1769|5069)-L(\d+)([A-Z0-9]*)$", re.I)
# Any other catalog number with an S in the suffix after -L<digits> (1769-L30ERMS-X) is taken as safety too.
OTHER_SAFETY_CPU_RE = re.compile(r"-L\d+[A-Z0-9]*S", re.I)
# How the Logix 5000 Import/Export manual (1756-RM014E) says safety is marked in an L5K: Class := Safety on a
# program (p.196, example p.347), a task (p.313, example p.315), a safety tag (p.171) or an add-on instruction
# (p.121); SafetySignature, SafetyLocked and SafetyTagMap on the controller (p.61).
SAFETY_MARK_RE = re.compile(r"\bClass\s*:=\s*\"?Safety\b|\bSafety(?:Locked|Signature\w*|TagMap)\s*:=", re.I)


def safety_controller(ptype, text, extra_re=None):
    """None for a controller whose logic is read, else why every program is excluded as possible safety
    logic: a catalog number with an S in its suffix, or a safety marking anywhere in the file (RM014E, above).
    A controller type this reader does not know, or none, with neither of those is read as standard
    (type_note says so in the output)."""
    p = (ptype or "").strip().strip('"')
    m = LOGIX_CPU_RE.match(p)
    if m and ("S" in m.group(2).upper() or (extra_re is not None and extra_re.search(p))):
        return "%s is a GuardLogix (safety) controller" % p
    if not m and p and OTHER_SAFETY_CPU_RE.search(p):
        return "%s has an S in its catalog suffix, so it may be a safety controller" % p
    mark = SAFETY_MARK_RE.search(text)
    if mark:
        return "the file marks safety content (%s)" % mark.group(0).strip()
    return None


def type_note(ptype):
    """A line for the output when the controller type is not one this reader recognises (None otherwise)."""
    p = (ptype or "").strip().strip('"')
    if not p:
        return ("The controller type is not given, so it is not recognised. No safety marking (Class := Safety, SafetySignature, "
                "SafetyLocked, SafetyTagMap) is in the file, so its programs are read as standard logic.")
    if not LOGIX_CPU_RE.match(p):
        return ("Controller type %s is not recognised by this reader. It has no S in its catalog suffix and no "
                "safety marking (Class := Safety, SafetySignature, SafetyLocked, SafetyTagMap) is in the file, "
                "so its programs are read as standard logic." % p)
    return None


DECL_RE = re.compile(r"^[ \t]*(PROGRAM|ROUTINE|ST_ROUTINE|FBD_ROUTINE|SFC_ROUTINE)[ \t]+[^\s(;]+", re.M)
AOI_BLOCK_RE = linear_re.SpanRegex("<<aoi>>", re.M | re.S, aoi=linear_re.Span(
    r"^[ \t]*ADD_ON_INSTRUCTION_DEFINITION\b", r".*?^[ \t]*END_ADD_ON_INSTRUCTION_DEFINITION\b"))


def check_complete(text, programs, routines):
    """Completeness: every PROGRAM and routine declared in the file (outside add-on instruction definitions,
    which are listed as not read) must have been met by the reader. A shortfall means part of the structure
    was not understood: the whole file is then not read, never read in part as if it were whole."""
    body = AOI_BLOCK_RE.sub("", text)
    kinds = [m.group(1).upper() for m in DECL_RE.finditer(body)]
    want_p = kinds.count("PROGRAM")
    want_r = len(kinds) - want_p
    if want_p != len(programs) or want_r != routines:
        raise L5KError("completeness check failed: the file declares %d program(s) and %d routine(s), the reader "
                       "met %d and %d, so part of its structure was not understood"
                       % (want_p, want_r, len(programs), routines))


def to_l5x_tree(text, safety_re):
    """(root element shaped like an L5X RSLogix5000Content, notes) for an L5K text.

    notes: {"unread": [(program or None, item, language, reason)], "guardlogix": bool, "ie_ver": str|None,
    "programs": [names]}."""
    text = strip_comments(text)
    notes = {"unread": [], "guardlogix": False, "ie_ver": None, "programs": [], "program_text": {}, "tag_text": []}
    m = re.search(r"^[^\S\n]*IE_VER\s*:=\s*([\d.]+)\s*;", text, re.M)
    if m:
        notes["ie_ver"] = m.group(1)
    m = re.search(r"^[^\S\n]*CONTROLLER\b", text, re.M)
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
    keep_rest(ctrl, cattrs, ("ProcessorType", "Major", "Description"))
    notes["processor"] = ptype
    why = safety_controller(ptype, text, safety_re)
    read_logic = why is None
    notes["guardlogix"] = not read_logic
    notes["safety_reason"] = why
    notes["type_note"] = type_note(ptype) if read_logic else None
    dts = ET.SubElement(ctrl, "DataTypes")
    mods = ET.SubElement(ctrl, "Modules")
    aois = ET.SubElement(ctrl, "AddOnInstructionDefinitions")
    progs = ET.SubElement(ctrl, "Programs")
    tasks = ET.SubElement(ctrl, "Tasks")
    unread_progs = []
    seen_routines = [0]
    while True:
        w = sc.peek_word()
        if w == "END_CONTROLLER":
            rest = re.sub(r"^\s*END_CONTROLLER\b", "", sc.t[sc.i:])
            if rest.strip(" \t\r\n\f\v;\ufeff\x1a"):
                notes["unread"].append((None, "text after END_CONTROLLER", None,
                                        "Text after the end of the controller (from line %d): no reader takes it, so it "
                                        "was not read and a change in it is not found." % sc.line()))
            break
        if w is None:
            raise L5KError("line %d: END_CONTROLLER expected" % sc.line())
        sc.word()
        if w == "DATATYPE":
            build_datatype(sc, dts)
        elif w == "MODULE":
            build_module(sc, mods)
        elif w == "TAG":
            start = sc.i
            tags = build_tags(sc, ctrl, lambda item, why: notes["unread"].append((None, item, None, why)))
            if not read_logic:
                # a possible safety controller: its tags are not read, only the fingerprint of their text is kept
                ctrl.remove(tags)
                notes["tag_text"].append(l5k_fold(sc.t[start:sc.i]))
        elif w == "PROGRAM":
            unread = []
            start = sc.i
            pname = build_program(sc, progs, unread, read_logic, seen_routines)
            if not read_logic:
                notes["program_text"][pname] = l5k_fold(sc.t[start:sc.i])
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
            keep_rest(t, tattrs, ("Type", "Priority", "Class", "Rate", "Description"))
            rate = attr(tattrs, "Rate")
            # Rate is how often a periodic task runs (RM014E p.313); a continuous task's Rate is not used, and its
            # .L5X export has none
            if rate and (attr(tattrs, "Type") or "").strip().upper() != "CONTINUOUS":
                t.set("RateL5K", rate)
            add_description(t, tattrs)
            sp = ET.SubElement(t, "ScheduledPrograms")
            while sc.peek_word() != "END_TASK":
                pn = sc.statement().strip()
                if pn:
                    ET.SubElement(sp, "ScheduledProgram", {"Name": pn})
            sc.expect_end("TASK")
        elif w in KNOWN_SKIP:
            start = sc.i
            sc.skip_to_end(w)   # controller object settings and trends: no logic, kept as text (l5x_parts.py)
            raw = sc.t[start:sc.i]
            m2 = re.match(r"\s*([^\s(;]+)", raw)
            iname = m2.group(1) if m2 and not m2.group(1).upper().startswith("END_") else None
            raw_element(l5k_components(ctrl), w, iname, raw)
        else:
            start = sc.i
            iname, _ = sc.component_head(w)
            sc.skip_to_end(w)
            raw_element(l5k_components(ctrl), w, iname, sc.t[start:sc.i])
            if w == "ADD_ON_INSTRUCTION_DEFINITION":
                label = "AOI %s" % iname
            else:
                label = w if not iname else "%s %s" % (w, iname)
            reason = ("%s: source-protected content, which cannot be read." % label if "ENCODED" in w else
                      "%s is not one Rungstone reads from L5K (the .L5X export of the project is read in full), "
                      "so it was not read." % w)
            notes["unread"].append((None, label, None, reason))
    notes["guardlogix_programs"] = unread_progs
    check_complete(text, notes["programs"], seen_routines[0])
    for el in (dts, mods, aois, progs, tasks):
        if not len(el):
            ctrl.remove(el)
    return root, notes
