"""
tag_data.py - values held in Rockwell tag data (.L5X and .L5K exports), and what changed in them.

A Logix export keeps each tag's values next to its declaration: a timer's preset, a counter's preset, a setpoint, a
recipe array, a module's configuration. Changing one of them, and nothing else, changes what the machine does, so the
comparison must see it. Three layers, each safe on its own:

1. Fingerprint. Every form the export holds a tag's data in (<Data Format="L5K">, "Decorated", "String", "Message",
   "Alarm" ...; <DefaultData> of an AOI parameter or local tag; a module's configuration, input and output tags) gets a
   fingerprint of exactly what is written there (fingerprint(): only what the format itself defines as insignificant
   is left out, see FOLDED). When a form both versions hold differs, the tag's data changed. When nothing below
   explains that change, the report says "data changed, values not compared in detail": a change is never left out
   because its values could not be read.
2. Values. Decorated data (and the String form of a STRING tag) is read member by member: atomic values (BOOL, SINT,
   INT, DINT, LINT, REAL ...), TIMER, COUNTER and CONTROL members, strings, arrays, and members of UDT and AOI
   instances by path (Mixer_Timer.PRE 5000 -> 3000). Anything the reader does not know makes the whole tag fall back
   to layer 1: a value is never guessed.
3. Values that also change while the controller runs. An export taken from a running controller differs in
   accumulated values and status bits without anyone editing anything. Those changes are still reported, in their own
   group, and are not attention items unless a preset or configuration member of the same tag also changed. A value
   is put in that group only on exact evidence, never by the tag's name (running_reason):
   - a status or accumulator member of a built-in TIMER (ACC, EN, TT, DN), COUNTER (ACC, CU, CD, DN, OV, UN) or
     CONTROL (POS, EN, EU, DN, EM, ER, UL, IN, FD) structure, or of an FBD_TIMER or FBD_COUNTER, when logic that was
     read runs an instruction of that kind on exactly that structure (the same tag, member path and array index);
   - EnableIn and EnableOut of an AOI instance, its Output parameters, its required Input parameters (the call copies
     the argument in on every scan) and the parameters and local tags the AOI's own logic writes (the same member, and
     for a bit write only that bit), when logic that was read calls exactly that instance;
   - a value that logic which was read writes (an OTE/OTL/OTU coil, a MOV destination, an ST assignment ...): the same
     tag, member path and array index, and for a write to one bit of an integer only a change of that bit;
   - every value of a consumed tag (written by the producing controller) and of a module's input tag (written by the
     module).
   An array index the logic computes (Rcps[i]) matches no element, so a change there stays an edit; so does a value
   written by an HMI, another controller or logic that was not read.

Safety: the data of safety-related tags is never read, only its fingerprint is compared, to say that it changed: a
Class=Safety tag, a tag of an excluded safety program, the defaults of an excluded safety AOI, an instance of an AOI or
UDT excluded as safety-related (or a tag that holds one), and every tag of a possible GuardLogix .L5K.
"""

import hashlib
import os
import re

from _shared import mdtext as mt

DATA_ELEMENTS = ("Data", "DefaultData")
# elements a big export is streamed past (parse_project): each is summarised, by its fingerprint, before it is dropped
DROPPED = ("Data", "DefaultData", "DataValue", "Structure", "ArrayMember", "StartValue")
# forms whose values the reader takes apart; every other form is fingerprinted only
VALUE_FORMATS = ("Decorated", "String")
# what fingerprint() leaves out, as the formats define it (docs/no-ai-mode.md lists the same)
FOLDED = ("whitespace-only text between elements (the export's indentation; XML element content)",
          "in the L5K form of data, whitespace outside quoted strings (L5K separates its values with it)")

# built-in structures: which members change while the controller runs (the rest are presets and configuration)
RUNNING_MEMBERS = {
    "TIMER": {"ACC", "EN", "TT", "DN"},
    "COUNTER": {"ACC", "CU", "CD", "DN", "OV", "UN"},
    "CONTROL": {"POS", "EN", "EU", "DN", "EM", "ER", "UL", "IN", "FD"},
    # the ST/FBD timer and counter blocks (TONR, TOFR, RTOR, CTUD): status and accumulator outputs
    "FBD_TIMER": {"ENABLEIN", "ENABLEOUT", "ACC", "EN", "TT", "DN", "STATUS", "INSTRUCTFAULT", "PRESETINV"},
    "FBD_COUNTER": {"ENABLEIN", "ENABLEOUT", "ACC", "CU", "CD", "DN", "OV", "UN"},
}
GRAPHICAL = "(graphical logic)"
# the instructions that run each structure, operating on it as their operand
TIMER_INSTR = {"TON", "TOF", "RTO", "TONR", "TOFR", "RTOR"}
COUNTER_INSTR = {"CTU", "CTD", "CTUD"}
CONTROL_INSTR = {"FFL", "FFU", "LFL", "LFU", "BSL", "BSR", "SQI", "SQO", "SQL", "FAL", "FSC", "DDT", "FBC", "AVE", "SRT",
                 "STD", "RES"}
STRUCT_INSTR = {
    "TIMER": {"TON", "TOF", "RTO", "RES"},
    "COUNTER": {"CTU", "CTD", "RES"},
    "CONTROL": CONTROL_INSTR,
    # in ST a block is called by its instance name; in a graphical routine its instance is the block's operand
    "FBD_TIMER": {"TONR", "TOFR", "RTOR", GRAPHICAL},
    "FBD_COUNTER": {"CTUD", GRAPHICAL},
}
ST_CALLS = {"TONR", "TOFR", "RTOR", "CTUD"}
MEMBER_LABELS = {
    ("TIMER", "PRE"): "timer preset", ("TIMER", "ACC"): "timer accumulated time",
    ("COUNTER", "PRE"): "counter preset", ("COUNTER", "ACC"): "counter accumulated count",
    ("FBD_TIMER", "PRE"): "timer preset", ("FBD_TIMER", "ACC"): "timer accumulated time",
    ("FBD_COUNTER", "PRE"): "counter preset", ("FBD_COUNTER", "ACC"): "counter accumulated count",
    ("CONTROL", "LEN"): "control length", ("CONTROL", "POS"): "control position",
}
AOI_RUNNING = {"ENABLEIN", "ENABLEOUT"}

COMPARE_INSTR = {"EQU", "NEQ", "LES", "LEQ", "GRT", "GEQ", "LIM", "MEQ", "CMP"}
COIL_INSTR = {"OTE", "OTL", "OTU"}
ST_COMPARE_RE = re.compile(r"<>|<=|>=|(?<![:<>])=|<|>")
CALL_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
MEMBER_CAP = 200      # member changes kept per tag in the JSON (the count is always given)
MD_MEMBER_CAP = 12    # and listed per tag in the Markdown
USE_CAP = 12          # uses listed per tag


def lname(el):
    t = el.tag
    return t.split("}", 1)[1] if isinstance(t, str) and t.startswith("{") else t


# ------------------------------------------------------------------ showing values

def code(v):
    """v as a Markdown code span sized to hold it (for Rungstone's sentences in the JSON and the reports), in the one
    escaped form of _shared/mdtext.py (mt.code, never cut): None is "(none)" and "" is "(empty)", outside any span."""
    return mt.code(v, limit=None)


def fmt(v):
    return code(v)


def safe_name(s):
    """A name from the export, written so it cannot end a code span or a line in other Markdown (a renderer may
    wrap it in backticks): its escaped form from _shared/mdtext.py, with a backtick written \\x60."""
    return mt.shown(s)[0].replace("`", "\\x60")


CODE_SPAN_RE = re.compile(r"(`+)( ?)(.+?)\2\1(?!`)", re.S)


def plain(s):
    """Text written with code() spans, with the fences taken off (for a page that escapes text itself)."""
    return CODE_SPAN_RE.sub(lambda m: m.group(3), s or "")


# ------------------------------------------------------------------ fingerprint

L5K_TOKEN_RE = re.compile(r"""'(?:\$.|[^'$])*'?|"(?:\$.|[^"$])*"?|\s+""", re.S)


def l5k_fold(text):
    """L5K text with whitespace outside quoted strings made one space (none at the ends): L5K separates values and
    tokens with it, so it holds nothing. Inside '...' and "..." (with $ escapes) every character is kept."""
    text = text or ""
    out, last, end = [], 0, 0
    for m in L5K_TOKEN_RE.finditer(text):
        out.append(text[last:m.start()])
        tok = m.group(0)
        if tok[0] in "'\"":
            out.append(tok)
        elif m.start() > 0 and m.end() < len(text):
            out.append(" ")
        last = m.end()
    out.append(text[last:])
    return "".join(out)


def _field(h, tag, s):
    b = s.encode("utf-8", "surrogatepass")
    h.update(("%s%d:" % (tag, len(b))).encode("ascii"))
    h.update(b)


def fingerprint_text(s):
    """sha256 (16 hex) of a text exactly as written."""
    return hashlib.sha256((s or "").encode("utf-8", "surrogatepass")).hexdigest()[:16]


def fingerprint(el, summaries=None):
    """sha256 (16 hex) of exactly what an element holds: names, attributes, text and text after a child element, as
    written. Only what the format defines as insignificant is left out (FOLDED): whitespace-only text between
    elements, and whitespace outside quoted strings in L5K-form data. A child that a big export is streamed past
    (DROPPED) counts by its own fingerprint, so a file gives the same fingerprints streamed or not. summaries: elements
    already summarised while streaming (their content is gone)."""
    if summaries and el in summaries:
        return summaries[el]["fp"]
    h = hashlib.sha256()

    def walk(e):
        name = lname(e)
        _field(h, "<", name)
        for k in sorted(e.attrib):
            _field(h, "@", k.split("}", 1)[-1])
            _field(h, "=", e.attrib[k])
        kids = [c for c in e if isinstance(c.tag, str)]   # a comment or processing instruction is not data
        text = e.text or ""
        if kids and not text.strip():
            text = ""
        elif name in DATA_ELEMENTS and e.attrib.get("Format") == "L5K":
            text = l5k_fold(text)
        _field(h, ">", text)
        for c in kids:
            if lname(c) in DROPPED:
                _field(h, "#", fingerprint(c, summaries))
            else:
                walk(c)
            tail = c.tail or ""
            if tail.strip():
                _field(h, "~", tail)
        _field(h, "/", "")
    walk(el)
    return h.hexdigest()[:16]


# ------------------------------------------------------------------ values

class Unreadable(Exception):
    pass


def _quoted(text):
    """The inside of a '...' string as written (outside the quotes, the export's layout is left out), else None."""
    t = (text or "").strip()
    if len(t) >= 2 and t[0] == "'" and t[-1] == "'":
        return t[1:-1]
    return None


def _value(el):
    v = el.attrib.get("Value")
    if v is not None:
        return v
    text = el.text
    if text is not None and text.strip() != "" or (el.attrib.get("Radix") or "").upper() == "ASCII":
        inner = _quoted(text)
        return "'%s'" % inner if inner is not None else (text or "")
    raise Unreadable("%s with no value" % code('<%s Name="%s">' % (lname(el), el.attrib.get("Name") or "")))


STRING_CHAR_RE = re.compile(r"\$[0-9A-Fa-f]{2}|\$.|.", re.S)


def _string_value(members):
    """The text of a LEN + DATA structure (STRING and string types), else None. A LEN that does not match the
    text's length is kept with it, so a change to either is seen."""
    if len(members) == 2 and [lname(m) for m in members] == ["DataValueMember", "DataValueMember"]:
        by = dict((m.attrib.get("Name"), m) for m in members)
        if set(by) == {"LEN", "DATA"} and (by["DATA"].attrib.get("Radix") or "").upper() == "ASCII":
            raw = by["DATA"].text or ""
            text = _quoted(raw)
            if text is None:
                text = raw
            ln = by["LEN"].attrib.get("Value")
            if ln is None:
                raise Unreadable("a string with no LEN value")
            chars = len(STRING_CHAR_RE.findall(text))
            return "'%s'" % text if ln.strip() == str(chars) else "'%s' (LEN %s)" % (text, ln)
    return None


def _members(el, prefix, stype, out):
    kids = list(el)
    s = _string_value(kids)
    if s is not None:
        out[prefix] = (s, stype, None, None, None)
        return
    for c in kids:
        n, name = lname(c), c.attrib.get("Name")
        if not name:
            raise Unreadable("a member with no name in %s" % (code(stype) if stype else "a structure"))
        if (c.tail or "").strip():
            raise Unreadable("text after a member in %s" % (code(stype) if stype else "a structure"))
        path = "%s.%s" % (prefix, name)
        if n == "DataValueMember":
            out[path] = (_value(c), c.attrib.get("DataType"), stype, name, c.attrib.get("Radix"))
        elif n == "StructureMember":
            _members(c, path, c.attrib.get("DataType"), out)
        elif n == "ArrayMember":
            _elements(c, path, c.attrib.get("DataType"), out)
        else:
            raise Unreadable("%s in %s" % (code("<%s>" % n), code(stype) if stype else "a structure"))


def _elements(el, prefix, etype, out):
    for c in el:
        if lname(c) != "Element" or not c.attrib.get("Index"):
            raise Unreadable("%s in an array" % code("<%s>" % lname(c)))
        if (c.tail or "").strip():
            raise Unreadable("text after an array element")
        path = prefix + re.sub(r"\s+", "", c.attrib["Index"])   # [1, 2] and [1,2] are one index
        inner = list(c)
        if not inner:
            out[path] = (_value(c), etype, None, None, el.attrib.get("Radix"))
        elif len(inner) == 1 and lname(inner[0]) == "Structure":
            _members(inner[0], path, inner[0].attrib.get("DataType") or etype, out)
        else:
            raise Unreadable("an array element holding %s" % code("<%s>" % lname(inner[0])))


def read_values(data):
    """{member path: (value as written, data type, type of the structure it is a member of, member name, radix)} of
    one Decorated or String data element; raises Unreadable for anything the reader does not know."""
    fmt_ = data.attrib.get("Format")
    out = {}
    if fmt_ == "String":
        inner = _quoted(data.text)
        out[""] = ("'%s'" % inner if inner is not None else (data.text or ""), "STRING", None, None, "ASCII")
        return out
    kids = list(data)
    if len(kids) != 1:
        raise Unreadable("Decorated data with %d top elements" % len(kids))
    top = kids[0]
    if (top.tail or "").strip():
        raise Unreadable("text after the data")
    n = lname(top)
    if n == "DataValue":
        out[""] = (_value(top), top.attrib.get("DataType"), None, None, top.attrib.get("Radix"))
    elif n == "Structure":
        _members(top, "", top.attrib.get("DataType"), out)
    elif n == "Array":
        _elements(top, "", top.attrib.get("DataType"), out)
    else:
        raise Unreadable(code("<%s>" % n))
    return out


def summarize(data):
    """What one data element holds: its form, fingerprint and, for a form whose values are read, the values (or
    why they could not be read)."""
    fmt_ = data.attrib.get("Format") or "(no format)"
    s = {"format": fmt_, "fp": fingerprint(data)}
    if fmt_ in VALUE_FORMATS:
        try:
            s["values"] = read_values(data)
        except Unreadable as e:
            s["unread"] = "the %s data holds %s, which the reader does not take apart" % (code(fmt_), e)
    return s


def on_drop(summaries):
    """A safe_xml.parse_file on_drop callback: it keeps the summary of each tag data element it drops, and the
    fingerprint of any other element it drops (so l5x_parts.py still sees a change in one)."""
    def keep(el):
        summaries[el] = summarize(el) if lname(el) in DATA_ELEMENTS else {"fp": fingerprint(el)}
        if lname(el) == "StartValue":
            # a SimaticML start value (parse_project.sml_start_values): its text and whether it held elements,
            # which streaming removes (its attributes stay on the element)
            summaries[el]["text"] = el.text
            summaries[el]["kids"] = [lname(c) for c in el if isinstance(c.tag, str)]
    return keep


def record(holder, summaries, name, scope, where, data_type=None, safety=None, running=None, tag_type=None):
    """The tag data record of one tag (or AOI default, or module tag), from the data elements directly under holder;
    None when it holds none. summaries: elements already summarised while streaming (their content is gone)."""
    forms = [c for c in holder if lname(c) in DATA_ELEMENTS]
    if not forms and where != "tag":
        return None   # a tag with no data is kept (with no forms), so data that appears or goes is seen
    rec = {"name": name, "scope": scope, "where": where, "data_type": data_type, "formats": {}}
    if tag_type:
        rec["tag_type"] = tag_type
    for d in forms:
        s = (summaries or {}).get(d) or summarize(d)
        fmt_, n = s["format"], 1
        while fmt_ in rec["formats"]:   # the same form twice: each is compared, none hides the other
            n += 1
            fmt_ = "%s #%d" % (s["format"], n)
        rec["formats"][fmt_] = s["fp"]
        if n > 1:
            continue
        if safety:
            continue   # safety-rated data: the fingerprint only, values are never kept
        if "values" in s and "values" not in rec and "unread" not in rec:
            rec["values"], rec["values_format"] = s["values"], s["format"]
        elif "unread" in s and "values" not in rec:
            rec["unread"] = s["unread"]
    if safety:
        rec["safety"] = safety
    if running:
        rec["running"] = running
    return rec


def make_safety(rec, reason):
    """Turn a record into a safety-rated one: its values (and why they could not be read) are dropped."""
    for k in ("values", "values_format", "unread"):
        rec.pop(k, None)
    rec["safety"] = reason


def base_type(data_type):
    return re.split(r"[\[\s]", (data_type or "").strip(), 1)[0].upper()


# ------------------------------------------------------------------ comparison

def _key(r):
    return "%s::%s" % (r["scope"], r["name"])


def side_index(projects):
    """{key: record} of one side; a key defined in two files of the side gets the file added, as diff_exports does."""
    files_of = {}
    for pr in projects:
        for r in pr.get("_tag_data") or []:
            files_of.setdefault(_key(r), set()).add(id(pr))
    out = {}
    for pr in projects:
        seen = {}
        for r in pr.get("_tag_data") or []:
            k = _key(r)
            if len(files_of[k]) > 1:
                k = "%s [%s]" % (k, pr.get("rel") or os.path.basename(pr.get("file") or ""))
            seen[k] = seen.get(k, 0) + 1
            if seen[k] > 1:   # the same name twice in one file (modules with no name): kept apart, in file order
                k = "%s #%d" % (k, seen[k])
            out[k] = r
    return out


def op_path(p):
    """An operand or value path as compared: no '#', no whitespace, lower case. Indexes and bits are kept:
    Rcps[ 2 ].Speed -> rcps[2].speed."""
    return re.sub(r"\s+", "", (p or "").strip().lstrip("#")).lower()


BIT_RE = re.compile(r"^(.*)\.(\d+)$")


def calls_in(text, names):
    """[(NAME, first operand as written)] of each call NAME(...) in text whose name (upper case) is in names."""
    out = []
    for m in CALL_RE.finditer(text or ""):
        n = m.group(1).upper()
        if n not in names:
            continue
        i, depth, start = m.end(), 0, m.end()
        while i < len(text):
            ch = text[i]
            if ch in "[(":
                depth += 1
            elif ch in "])":
                if depth == 0:
                    break
                depth -= 1
            elif ch == "," and depth == 0:
                break
            i += 1
        out.append((n, text[start:i].strip()))
    return out


class Logic(object):
    """What the logic that was read does with tags (scan_logic)."""

    def __init__(self):
        self.uses = {}       # (scope, base) -> [(where, instruction or None, kinds)]
        self.ops = {}        # (scope, base) -> {operand path: {instruction: where}}
        self.writes = {}     # (scope, base) -> {operand path: where}
        self.bits = {}       # (scope, base) -> {operand path: {bit: where}}
        self.calls = {}      # (scope, base) -> {instance path: (AOI upper, where)}
        self.aoi_uses = {}   # (AOI upper, member lower) -> [(where, instruction or None, kinds)]
        self.aoi_writes = {}  # AOI upper -> {member path: where}
        self.aoi_bits = {}   # AOI upper -> {member path: {bit: where}}
        self.failed = []     # places of logic that was read but could not be taken apart (no use is taken from them)
        self.aoi_failed = set()  # AOIs (upper) with such a place, or with logic that was not read

    def merge(self, other):
        """Writes, operations and calls of both versions: a value either version's logic writes or runs."""
        for a in ("ops", "writes", "bits", "calls", "aoi_writes", "aoi_bits"):
            mine = getattr(self, a)
            for k, v in getattr(other, a).items():
                d = mine.setdefault(k, {})
                for p, w in v.items():
                    if isinstance(w, dict):
                        for x, y in w.items():
                            d.setdefault(p, {}).setdefault(x, y)
                    else:
                        d.setdefault(p, w)


def _local_tags(projects):
    """{program name lower: set of its tag names lower}, to resolve a name used in a program to its tag."""
    out = {}
    for pr in projects:
        for t in pr.get("tags") or []:
            sc = t.get("scope") or ""
            if sc.startswith("program:"):
                out.setdefault(sc[len("program:"):].lower(), set()).add((t.get("name") or "").lower())
    return out


def scan_logic(projects, dm, gm):
    """What the logic that was read in projects does with tags (a Logic)."""
    import plc_text   # comments and strings blanked before ST calls are looked for
    lg = Logic()
    local = _local_tags(projects)
    aoi_params = {}
    for pr in projects:
        for a in pr.get("aois") or []:
            if a.get("name"):
                aoi_params[a["name"]] = a.get("parameters") or []
    aoi_names = set(n.upper() for n in aoi_params)
    known_types = set(n.upper() for pr in projects for n in
                      [d.get("name") for d in pr.get("data_types") or []] + list(aoi_params) if n)

    def resolve(program, operand):
        p = op_path(operand)
        base = re.split(r"[.\[]", p, 1)[0]
        if not base:
            return None, None, p
        if program and base in local.get(program.lower(), ()):
            return ("program:%s" % program).lower(), base, p
        return "controller", base, p

    def wrote(writes, bits, p, where):
        writes.setdefault(p, where)
        m = BIT_RE.match(p)
        if m:
            bits.setdefault(m.group(1), {}).setdefault(int(m.group(2)), where)

    def note(program, where, refs, kinds_of, calls):
        if program and program.startswith("AOI:"):
            aoi = program[4:].upper()
            for t, acc, instr in refs:
                p = op_path(t)
                base = re.split(r"[.\[]", p, 1)[0]
                if not base:
                    continue
                lg.aoi_uses.setdefault((aoi, base), []).append((where, instr, kinds_of(t, acc, instr)))
                if acc == "write":
                    wrote(lg.aoi_writes.setdefault(aoi, {}), lg.aoi_bits.setdefault(aoi, {}), p, where)
            return
        for t, acc, instr in refs:
            scope, base, p = resolve(program, t)
            if not base:
                continue
            key = (scope, base)
            lg.uses.setdefault(key, []).append((where, instr, kinds_of(t, acc, instr)))
            lg.ops.setdefault(key, {}).setdefault(p, {}).setdefault((instr or "").upper(), where)
            if acc == "write":
                wrote(lg.writes.setdefault(key, {}), lg.bits.setdefault(key, {}), p, where)
        for name, operand in calls:
            scope, base, p = resolve(program, operand)
            if not base:
                continue
            key = (scope, base)
            if name in aoi_names:
                lg.calls.setdefault(key, {}).setdefault(p, (name, where))
            else:
                lg.ops.setdefault(key, {}).setdefault(p, {}).setdefault(name, where)

    for pr in projects:
        if not str(pr.get("format") or "").startswith("rockwell"):
            continue
        for n in pr.get("not_read") or []:
            item = str(n.get("item") or "")
            m = re.match(r"^(?:AOI:|AOI )([^/]+)", item)
            if m:
                lg.aoi_failed.add(m.group(1).strip().upper())
        for r in pr.get("routines") or []:
            program = r.get("program")
            rid = "%s/%s" % (program, r.get("name")) if program else r.get("name")
            aoi = program[4:].upper() if program and program.startswith("AOI:") else None
            if r.get("protected"):
                if aoi:
                    lg.aoi_failed.add(aoi)
                continue
            for x in r.get("rungs") or []:
                if x.get("withheld") or not (x.get("text") or "").strip():
                    if x.get("withheld") and aoi:
                        lg.aoi_failed.add(aoi)
                    continue
                where = "%s rung %s" % (rid, x.get("number"))
                try:
                    refs = dm.refs_from_ladder(x["text"], aoi_params)
                except Exception:   # a rung the reference reader cannot take apart: no use is taken from it
                    lg.failed.append(where)
                    if aoi:
                        lg.aoi_failed.add(aoi)
                    continue
                coil = any(i in COIL_INSTR for _, _, i in refs)

                def kinds(t, acc, instr, coil=coil):
                    k = set()
                    if instr in TIMER_INSTR:
                        k.add("timer")
                    if instr in COUNTER_INSTR:
                        k.add("counter")
                    if instr in COMPARE_INSTR:
                        k.add("comparison")
                    if instr in COIL_INSTR or (coil and acc == "read"):
                        k.add("output")
                    if (instr or "").upper() in aoi_names:
                        k.add("add-on instruction")
                    return k or {"other instruction"}
                note(program, where, refs, kinds, calls_in(x["text"], aoi_names))
            lines = r.get("lines") or []
            codes = plc_text.st_code_lines([x.get("text") or "" for x in lines])
            for x, code_line in zip(lines, codes):
                text = x.get("text") or ""
                if not text.strip():
                    continue
                where = "%s line %s" % (rid, x.get("number"))
                try:
                    refs = dm.refs_from_st(text, False, known_types)
                except Exception:
                    lg.failed.append(where)
                    if aoi:
                        lg.aoi_failed.add(aoi)
                    continue
                calls = calls_in(code_line, ST_CALLS | aoi_names)
                called = dict((op_path(o), n) for n, o in calls)
                compare = bool(ST_COMPARE_RE.search(code_line.replace(":=", "  ")))

                def kinds(t, acc, instr, called=called, compare=compare):
                    k = set()
                    c = called.get(op_path(t))
                    if c in TIMER_INSTR:
                        k.add("timer")
                    elif c in COUNTER_INSTR:
                        k.add("counter")
                    elif c in aoi_names:
                        k.add("add-on instruction")
                    if compare and acc == "read":
                        k.add("comparison")
                    if acc == "write":
                        k.add("output")
                    return k or {"expression"}
                refs = [(t, acc, called.get(op_path(t)) or instr) for t, acc, instr in refs
                        if not (instr == "call" and t.upper() in ST_CALLS | aoi_names)]
                note(program, where, refs, kinds, calls)
            graphs = [n["graph"] for n in r.get("networks") or [] if n.get("graph")]
            for n in r.get("networks") or []:
                where = "%s network %s" % (rid, n.get("number"))
                if n.get("withheld") or not n.get("graph"):
                    if aoi:
                        lg.aoi_failed.add(aoi)
                    if not n.get("withheld"):
                        lg.failed.append(where)
                    continue
                try:
                    lines_ = gm.describe_lines(graphs, n["graph"])
                except Exception:
                    lg.failed.append(where)
                    if aoi:
                        lg.aoi_failed.add(aoi)
                    continue
                refs = [(t["tag"], t["access"], GRAPHICAL) for _, rs in lines_ for t in rs]
                note(program, where, refs, lambda t, acc, instr: {"graphical logic"}, [])
    return lg


def aoi_running(projects):
    """{AOI name upper: member names upper the instruction sets on each call}: EnableIn, EnableOut, its Output
    parameters and its required Input parameters."""
    out = {}
    for pr in projects:
        for a in pr.get("aois") or []:
            n = (a.get("name") or "").upper()
            s = out.setdefault(n, set(AOI_RUNNING))
            for p in a.get("parameters") or []:
                if p.get("usage") == "Output" or (p.get("usage") == "Input" and p.get("required")):
                    s.add((p.get("name") or "").upper())
    return out


def as_int(v):
    """An integer value as an export writes it (5, -5, 2#0000_0101, 8#17, 16#00FF), else None."""
    s = (v or "").strip().replace("_", "")
    m = re.fullmatch(r"([+-]?)(2|8|16)#([0-9A-Fa-f]+)", s)
    if m:
        n = int(m.group(3), int(m.group(2)))
        return -n if m.group(1) == "-" else n
    if re.fullmatch(r"[+-]?\d+", s):
        return int(s)
    return None


def changed_bits(va, vb):
    """The bits that differ between two integer values, or None when either is not an integer."""
    a, b = as_int(va and va[0]), as_int(vb and vb[0])
    if a is None or b is None:
        return None
    x = (a ^ b) & ((1 << 64) - 1)
    return set(i for i in range(64) if x >> i & 1)


def running_reason(rec, key, path, leaf, va, vb, lg, aois):
    """Why the value at path changes while the controller runs, on exact evidence (see the module docstring), or
    None: then it is an edit (a preset, a setting, a start value, or a value written by something that was not
    read)."""
    if rec.get("running"):
        return rec["running"]
    full = op_path(rec["name"] + path)
    _, _, parent, member, _ = leaf
    p, m = (parent or "").upper(), (member or "").upper()
    if parent and member and full.endswith("." + member.lower()):
        struct = full[:-(len(member) + 1)]
        if p in RUNNING_MEMBERS and m in RUNNING_MEMBERS[p]:
            ops = lg.ops.get(key, {}).get(struct, {})
            hit = sorted(i for i in ops if i in STRUCT_INSTR[p])
            if hit:
                return "%s is a status or accumulated value of the %s structure %s, which logic that was read runs " \
                       "(%s, %s)" % (code(member), parent, code(struct), hit[0], code(ops[hit[0]]))
        if p in aois:
            call = lg.calls.get(key, {}).get(struct)
            if call and call[0] == p:
                if m in aois[p]:
                    return "%s of %s is set by the %s instruction on each call, and logic that was read calls this " \
                           "instance (%s)" % (code(member), code(struct), code(parent), code(call[1]))
                w = lg.aoi_writes.get(p, {}).get(member.lower())
                if w:
                    return "written by the logic of %s (%s), and logic that was read calls this instance (%s)" % (
                        code(parent), code(w), code(call[1]))
                bits = lg.aoi_bits.get(p, {}).get(member.lower())
                cb = changed_bits(va, vb)
                if bits and cb and cb <= set(bits):
                    return "bit %s written by the logic of %s (%s), and logic that was read calls this instance " \
                           "(%s)" % (", ".join(str(b) for b in sorted(cb)), code(parent),
                                     code(bits[min(cb)]), code(call[1]))
    w = lg.writes.get(key, {}).get(full)
    if w:
        return "written by logic that was read (%s)" % code(w)
    bits = lg.bits.get(key, {}).get(full)
    cb = changed_bits(va, vb)
    if bits and cb and cb <= set(bits):
        return "bit %s written by logic that was read (%s)" % (", ".join(str(b) for b in sorted(cb)),
                                                               code(bits[min(cb)]))
    return None


def describe(rec, path, leaf):
    _, dtype, parent, member, _ = leaf
    label = MEMBER_LABELS.get(((parent or "").upper(), (member or "").upper()))
    return label or (dtype or "")


def value_changes(a, b):
    out = []
    for p in list(a) + [p for p in b if p not in a]:
        va, vb = a.get(p), b.get(p)
        if (va and va[0]) != (vb and vb[0]):
            out.append((p, va, vb))
    return out


def natural(s):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", s)]


def use_text(u):
    where, instr, kinds = u
    return "%s (%s)" % (where, instr) if instr and instr not in ("expr", "assign", "call", GRAPHICAL) else where


def alias_index(projects):
    """{(scope, alias lower): (scope, base lower) of the tag it is an alias for}."""
    local = _local_tags(projects)
    out = {}
    for pr in projects:
        for t in pr.get("tags") or []:
            if not t.get("alias_for"):
                continue
            sc = (t.get("scope") or "").lower()
            base = re.split(r"[.\[]", op_path(t["alias_for"]), 1)[0]
            prog = sc[len("program:"):] if sc.startswith("program:") else None
            target = (sc, base) if prog and base in local.get(prog, ()) else ("controller", base)
            out[(sc, (t.get("name") or "").lower())] = target
    return out


def not_read_logic(projects, lg):
    """How many places of logic were not read or could not be taken apart: uses there are not known."""
    n = len(lg.failed)
    for pr in projects:
        if not str(pr.get("format") or "").startswith("rockwell"):
            continue
        n += sum(1 for e in pr.get("excluded_safety") or [] if e.get("kind") in
                 ("program", "routine", "rung", "network", "aoi"))
        n += sum(1 for x in pr.get("not_read") or [] if x.get("item") not in
                 (None, os.path.basename(pr.get("file") or "")))
        n += sum(1 for r in pr.get("routines") or [] if r.get("protected"))
    return n


def usage(entry, uses, determined, unknown_places):
    """Fill entry's used_by, use_kinds and usage (used / none found / not determined) from what was established."""
    entry["used_by"] = sorted(set(use_text(u) for u in uses), key=natural)
    entry["use_kinds"] = sorted(set(x for u in uses for x in u[2]))
    if len(entry["used_by"]) > USE_CAP:
        entry["uses_more"] = len(entry["used_by"]) - USE_CAP
        entry["used_by"] = entry["used_by"][:USE_CAP]
    if entry["used_by"]:
        entry["usage"] = "used"
    elif not determined:
        entry["usage"] = "not determined"
    else:
        entry["usage"] = "none found"
        if unknown_places:
            entry["usage_note"] = mt.Own("%d place(s) of logic were not read or could not be taken apart (excluded "
                                         "as safety-related, source-protected or unreadable), so a use there is not "
                                         "ruled out" % unknown_places)


def compare(old_projects, new_projects, dm, gm):
    """The tag data section of a comparison, and the safety items its safety-rated data adds."""
    a, b = side_index(old_projects), side_index(new_projects)
    sec = {"changed": [], "not_detailed": [], "running_only": [], "only_in_one": [], "not_compared": []}
    safety = []
    for side, projects in (("old", old_projects), ("new", new_projects)):
        for pr in projects:
            if str(pr.get("format") or "").startswith(("rockwell", "siemens-simaticml")) and "_tag_data" not in pr:
                what = "tag data was" if str(pr.get("format")).startswith("rockwell") else "start values were"
                sec["not_compared"].append(
                    "In the %s version, %s: %s not read (a parse_project JSON or an input without it), so a change to "
                    "a value there is not shown." % (side, os.path.basename(str(pr.get("file") or "?")), what))
    # tags added or removed are in the tag table; module tags and AOI defaults have no other place
    for side, here, there in (("old", a, b), ("new", b, a)):
        for k in sorted(here, key=str):
            r = here[k]
            if k not in there and r["where"] != "tag" and not r.get("safety"):
                sec["only_in_one"].append({"name": r["name"], "scope": r["scope"], "where": r["where"], "side": side})
    both = [k for k in a if k in b]
    if not any(a[k]["formats"] != b[k]["formats"] for k in both):
        return sec, safety
    lg = scan_logic(new_projects, dm, gm)
    lg.merge(scan_logic(old_projects, dm, gm))
    aois = aoi_running(list(old_projects) + list(new_projects))
    aliases = alias_index(new_projects)
    unknown_places = not_read_logic(new_projects, lg)
    safety_changed = {}
    for k in sorted(both, key=str):
        ra, rb = a[k], b[k]
        fa, fb = ra["formats"], rb["formats"]
        if fa == fb:
            continue
        common = [f for f in fa if f in fb]
        differ = [f for f in common if fa[f] != fb[f]]
        if common and not differ:
            continue   # every form both versions hold is the same: one only adds a form the other leaves out
        if ra.get("safety") or rb.get("safety"):
            safety_changed.setdefault(rb["scope"], []).append(rb["name"])
            continue
        uk = (rb["scope"].lower(), rb["name"].lower())
        entry = {"name": rb["name"], "scope": rb["scope"], "where": rb["where"], "data_type": rb.get("data_type")}
        if rb.get("start_values"):
            # a SimaticML start value: what reads it is not traced (scan_logic follows Rockwell tag scopes), so its
            # use is said as not determined, never as none found
            usage(entry, [], False, 0)
            entry["usage_note"] = mt.Own("uses of a block's or data type's start values are not traced in a TIA "
                                         "export")
        elif rb["scope"].startswith("aoi:"):
            # an AOI default: the AOI's own logic is what uses it
            aoi = rb["scope"][4:].upper()
            usage(entry, lg.aoi_uses.get((aoi, rb["name"].lower()), []), aoi not in lg.aoi_failed, 0)
            if entry["usage"] == "not determined":
                entry["usage_note"] = mt.Said("the logic of AOI %s was not read in full", rb["scope"][4:])
        else:
            uses = list(lg.uses.get(uk, []))
            for al, target in aliases.items():
                if target == uk and al != uk:
                    uses += [("%s (through alias %s)" % (u[0], al[1]), u[1], u[2]) for u in lg.uses.get(al, [])]
            usage(entry, uses, True, unknown_places)
        if rb.get("tag_type"):
            entry["tag_type"] = rb["tag_type"]
        if not fa or not fb:
            entry["why"] = ("only the %s version holds data for this tag (an export written without tag data, or a "
                            "tag that became or stopped being an alias, for example), so its values are not compared"
                            % ("after" if fb else "before"))
        elif not common:
            entry["why"] = ("the two versions hold this data in different forms (%s before, %s after), so it is not "
                            "compared value by value" % (", ".join(code(f) for f in sorted(fa)) or "none",
                                                         ", ".join(code(f) for f in sorted(fb)) or "none"))
        elif ra.get("values") is not None and rb.get("values") is not None and \
                ra.get("values_format") == rb.get("values_format") and ra["values_format"] in differ:
            changes = value_changes(ra["values"], rb["values"])
            if not changes:
                entry["why"] = ("the %s data differs but every value read is the same (a detail the reader does "
                                "not report changed, such as the radix a value is shown in)" % code(ra["values_format"]))
            else:
                edits, running = [], []
                for p, va, vb in changes:
                    leaf = vb or va
                    # a start value is what a block is set up with, never a value the controller wrote
                    why = None if rb.get("start_values") else running_reason(rb, uk, p, leaf, va, vb, lg, aois)
                    item = {"member": rb["name"] + p, "old": va[0] if va else None, "new": vb[0] if vb else None,
                            "what": describe(rb, p, leaf)}
                    if why:
                        item["why_running"] = why
                        running.append(item)
                    else:
                        edits.append(item)
                entry["edits"], entry["running"] = edits[:MEMBER_CAP], running[:MEMBER_CAP]
                entry["counts"] = {"edits": len(edits), "running": len(running)}
                (sec["changed"] if edits else sec["running_only"]).append(entry)
                continue
        else:
            unread = rb.get("unread") or ra.get("unread")
            entry["why"] = ("only the %s form of the data changed, and its values are not read" %
                            ", ".join(code(f) for f in differ) if not unread else unread)
            if rb.get("values_format") and rb["values_format"] not in differ:
                entry["why"] = ("the %s data differs while the %s values read are the same" % (
                    ", ".join(code(f) for f in differ), code(rb["values_format"])))
        entry["formats_changed"] = differ
        if rb.get("running"):
            entry["running_reason"] = rb["running"]
            sec["running_only"].append(entry)
        else:
            sec["not_detailed"].append(entry)
    for scope, names in sorted(safety_changed.items()):
        safety.append({"name": "Safety-rated tag data (%s)" % scope, "change": "changed (content not compared)",
                       "reason": "safety-rated tag data: %d tag(s) whose data differs; values are not read" % len(names)})
    return sec, safety


def uses_text(e, cap=None):
    """The uses of an entry as Markdown, each one a code span."""
    ub = e.get("used_by") or []
    shown = ub if cap is None else ub[:cap]
    more = len(ub) - len(shown) + (e.get("uses_more") or 0)
    return mt.joined(shown, "; ", " and %d more" % more if more > 0 else "")


def usage_text(e):
    """One sentence on where the tag is used, saying only what was established."""
    u = e.get("usage") or ("used" if e.get("used_by") else "none found")
    note = e.get("usage_note")
    if u == "used":
        return mt.Said("Used by: %s.", uses_text(e))
    if u == "not determined":
        return mt.Said("Usage not determined: %s.", note) if note else mt.Said("Usage not determined.")
    return mt.Said("No use found in the logic that was read; %s.", note) if note else \
        mt.Said("No use found in the logic that was read.")


def edits(xs):
    """Edited members ("member old -> new", each a code span), as one Said."""
    return mt.joined([mt.Said("%s %s -> %s", x["member"], x["old"], x["new"]) for x in xs])


def attention(sec):
    """Attention items for tag data: an edited value (or data changed but not compared in detail) of a tag that logic
    which was read uses, or whose use was not determined, and any change to a module's configuration. Values that
    also change while the controller runs are not attention items on their own."""
    out = []
    for e in sec.get("changed", []) + sec.get("not_detailed", []):
        if e.get("where") == "module configuration tag":
            out.append({"where": mt.Said("%s (module configuration)", e["name"]), "why": mt.Said(
                "The configuration data of module tag %s changed (%s): it sets how the module reads or drives its "
                "signals (ranges, filters, alarms).", e["name"], edits(e["edits"][:4]))
                if e.get("edits") else
                "The configuration data of module tag %s changed (%s): it sets how the module reads or drives its "
                "signals (ranges, filters, alarms)." % (code(e["name"]), e.get("why"))})
            continue
        if e.get("usage") == "not determined":
            ctx = mt.Said("Whether logic uses this value was not determined (%s), so it is listed here",
                          e.get("usage_note") or mt.Own("not all of the logic was read"))
        elif e.get("used_by"):
            ctx = mt.Said("Logic that was read uses this tag (%s: %s), so the new value can change what that logic does",
                          mt.Own(", ".join(e.get("use_kinds") or [])), uses_text(e, 4))
        else:
            continue
        if e.get("edits"):
            more = e["counts"]["edits"] - min(4, len(e["edits"]))
            why = mt.Said("%s: %s%s. %s.", mt.Own(changed_label(e)), edits(e["edits"][:4]),
                          mt.Own(" and %d more" % more if more > 0 else ""), ctx)
        else:
            why = ("The data of tag %s changed and its values were not compared in detail (%s). %s: compare its "
                   "values in the vendor tool." % (code(e["name"]), e["why"], ctx))
        out.append({"where": mt.Said("%s (tag data)", "%s %s" % (e["scope"], e["name"])), "why": why})
    return out


def changed_label(e):
    """How a changed entry is introduced: a SimaticML block's or type's start values, or tag data."""
    return "Start values changed" if e.get("where") == "start values" else "Tag data changed"


def counts(sec):
    return {"tag_data_changed": len(sec.get("changed", [])) + len(sec.get("not_detailed", []))
            + len(sec.get("only_in_one", [])),
            "tag_data_running_only": len(sec.get("running_only", []))}


ONLY_WHERE = ("tag", "module input tag", "module output tag", "module configuration tag", "AOI default",
              "AOI local tag default", "start values")


def usage_md(e):
    """usage_text for Markdown: the same sentence, every use as code, a note's words as text and its values as code
    (mt.text)."""
    C = mt.code
    u = e.get("usage") or ("used" if e.get("used_by") else "none found")
    if u == "used":
        ub = e.get("used_by") or []
        more = e.get("uses_more") or 0
        return "Used by: %s." % ("; ".join(C(x) for x in ub) + (" and %d more" % more if more > 0 else ""))
    if u == "not determined":
        return "Usage not determined%s." % (": %s" % mt.text(e["usage_note"]) if e.get("usage_note") else "")
    return "No use found in the logic that was read%s." % ("; %s" % mt.text(e["usage_note"]) if e.get("usage_note")
                                                           else "")


def markdown(sec, heading="##"):
    """Markdown lines of the tag data section (empty when nothing changed). Every name, value and sentence from the
    export is inserted through _shared/mdtext.py."""
    C = mt.code
    if not (sec.get("changed") or sec.get("not_detailed") or sec.get("running_only") or sec.get("only_in_one")):
        return []
    out = ["%s Tag data (values held in the export)" % heading, "",
           "Values written in the export's tag data, compared tag by tag. Values that also change while the "
           "controller runs are listed apart, below, so the edits stand out; how a value is put in that group is in "
           "docs/no-ai-mode.md.", ""]

    def head(e):
        return "%s (%s%s)" % (C(e["name"]), C(e["scope"]), ", " + C(e["data_type"]) if e.get("data_type") else "")

    def items(e, key, cap):
        lines = []
        for x in e[key][:cap]:
            lines.append("  - %s%s: %s -> %s%s" % (C(x["member"]), " (%s)" % C(x["what"]) if x.get("what") else "",
                                                  C(x["old"]), C(x["new"]),
                                                  "; %s" % C(x["why_running"]) if key == "running" else ""))
        more = e["counts"][key] - len(e[key][:cap])
        if more > 0:
            lines.append("  - and %d more" % more)
        return lines
    if sec.get("changed"):
        out += ["Values changed:", ""]
        for e in sec["changed"]:
            out.append("- %s. %s" % (head(e), usage_md(e)))
            out += items(e, "edits", MD_MEMBER_CAP)
            if e.get("running"):
                out.append("  - also changed, values that change while the controller runs:")
                out += ["  " + l for l in items(e, "running", MD_MEMBER_CAP)]
        out.append("")
    if sec.get("not_detailed"):
        out += ["Data changed, values not compared in detail:", ""]
        for e in sec["not_detailed"]:
            out.append("- %s: %s. %s" % (head(e), C(e["why"]), usage_md(e)))
        out.append("")
    if sec.get("running_only"):
        out += ["Values that also change while the controller runs (no preset or setting of these tags changed):", ""]
        for e in sec["running_only"]:
            if e.get("running"):
                out.append("- %s. %s" % (head(e), usage_md(e)))
                out += items(e, "running", MD_MEMBER_CAP)
            else:
                out.append("- %s: data changed, values not compared in detail (%s); %s. %s" % (
                    head(e), C(e["why"]), C(e.get("running_reason")) if e.get("running_reason") else "", usage_md(e)))
        out.append("")
    if sec.get("only_in_one"):
        out += ["Data in one version only (its values are not compared):", ""]
        out += ["- %s %s (%s): only in the %s version" % (x["where"].capitalize() if x["where"] in ONLY_WHERE
                                                          else C(x["where"]), C(x["name"]),
                                                          C(x["scope"]), "before" if x["side"] == "old" else "after")
                for x in sec["only_in_one"]] + [""]
    return out
