"""
graph_model.py - one vendor-neutral graph for graphical PLC logic, read exactly from the export.

The readers below turn ladder, FBD, CFC and SFC/GRAPH content into the same structure:

  network  {"number", "kind" (rung|sheet|network|body|chart|condition|operation), "language",
            "title"?, "comment"?, "coords" (True when the export holds element positions),
            "order" ("export" when the export defines execution order, else absent),
            "ids" ("export" when each node id is the id the export stores with the element: a PLCopen
            localId, an L5X FBD ID; else absent),
            "nodes": [...], "wires": [...], "gaps": [...]}
  node     {"id" (the export's own id), "kind", ...}  kinds: left_rail, right_rail, contact, coil,
            block, in_var, out_var, inout_var, connector, continuation, label, jump, return,
            comment, step, macro_step, transition, branch, jump_step, action, action_block, stop,
            result (the output of a GRAPH transition condition network)
  wire     {"from": [node id, pin], "to": [node id, pin]}  (+ "points" when the export routes it,
            "feedback" for a Logix feedback wire, "jump" for a GRAPH jump)

Every wire comes from an explicit reference in the export (an ID, a localId, a UId, a Name) or,
for Logix rung text, from the language's own series/branch grammar. Nothing is inferred from
positions or names. When a reference can't be resolved, or an element isn't understood, the
network says so in "gaps" and the wire is left out: a connection is never guessed.

Readers: Logix rung text (RLL), L5X FBD sheets and SFC, SimaticML FlgNet (LAD/FBD) and GRAPH,
PLCopen XML LD/FBD/SFC and the CODESYS CFC body. TwinCAT's native graphical implementations are
not read (see twincat_gap). Safety exclusion stays in parse_project.py, before these readers run.

describe() turns a network into exact text (one statement per sink, in execution order when the
export defines it) and the tag references with read/write access, for the understand, check,
dependency-map and diff paths.
"""

import difflib
import math
import hashlib
import re

from _shared import linear_re

SCHEMA = "rungstone/graph@1"


# --------------------------------------------------------------------------
# XML helpers (local copies: parse_project imports this module)
# --------------------------------------------------------------------------

def lname(el):
    tag = el.tag
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[1] if tag.startswith("{") else tag


def kids(el, name=None):
    return [c for c in list(el) if isinstance(c.tag, str) and (name is None or lname(c) == name)] if el is not None else []


def kid(el, name):
    for c in kids(el):
        if lname(c) == name:
            return c
    return None


def text_of(el):
    if el is None:
        return None
    t = "".join(el.itertext()).strip()
    return t or None


COORD_MAX = 1e7


def num(v):
    """A finite number within +-COORD_MAX, or None (inf, nan, 1e300 and text are not numbers here)."""
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(f) or abs(f) > COORD_MAX:
        return None
    return int(f) if f == int(f) else f


def tkey(v):
    """A sort key that orders any mix of None, numbers, text and tuples of them (a PLCopen pin without a
    formalParameter is None beside named pins), so sorting ids and wires never raises."""
    if v is None:
        return (0,)
    if isinstance(v, bool):
        return (1, int(v))
    if isinstance(v, (int, float)):
        return (1, v)
    if isinstance(v, str):
        return (2, v)
    if isinstance(v, (tuple, list)):
        return (3, tuple(tkey(x) for x in v))
    return (4, str(v))


NO_PIN_NAME = "(pin with no name)"


def pin_label(pin):
    """A pin's name as printed: a pin the export gives no name (a PLCopen variable without formalParameter) is said
    to have none, never printed as "None"."""
    return NO_PIN_NAME if pin in (None, "") else str(pin)


def stored_pins(n):
    """An element's pins as the export stores them with the element: a pin the reader made from a wire or an
    attached element is left out (its wire says it), and a direction read from a wire is "?". Drawing places
    ("rel") are left out too."""
    out = []
    for p in n.get("pins", []):
        q = dict((k, v) for k, v in p.items() if k not in ("rel", "derived"))
        if p.get("derived") == "pin":
            if not set(q) - set(("name", "dir")):
                continue
            q["dir"] = "?"   # kept for what else it says (negated, left open), not for its direction
        elif p.get("derived") == "dir":
            q["dir"] = "?"
        out.append(q)
    return out


PIN_GROUPS = (("in", "inputs"), ("inout", "in/outs"), ("out", "outputs"))


def pins_text(n):
    """An element's stored pins in a few words, in the export's order within each group: "inputs IN1, IN2;
    outputs OUT", "pins In, Out" where the export stores no direction. A pin's negation and edge are told
    elsewhere; one left open on purpose says so. None for an element with no stored pins."""
    pins = stored_pins(n)
    if not pins:
        return None
    name = lambda p: pin_label(p.get("name")) + (" (left open)" if p.get("open") else "")  # noqa: E731
    known = dict(PIN_GROUPS)
    parts = ["%s %s" % (label, ", ".join(name(p) for p in pins if p.get("dir") == d)) for d, label in PIN_GROUPS
             if any(p.get("dir") == d for p in pins)]
    rest = [p for p in pins if p.get("dir") not in known]
    if rest:   # the export stores no direction for these: named only (an L5X block lists its visible pins)
        parts.append(("other pins %s" if parts else "%s") % ", ".join(name(p) for p in rest))
    return "; ".join(parts)


def pin_differences(x, y):
    """What differs between the stored pins of two versions of an element, pin by pin, in words: ["pin IN1 negated:
    no -> yes", "pin STOP removed", "pins now in another order: ..."]. Empty when they are the same."""
    def fmt(v):
        return "(none)" if v is None else ("yes" if v else "no") if isinstance(v, bool) else str(v)
    a, b = stored_pins(x), stored_pins(y)
    if a == b:
        return []
    an, bn = [pin_label(p.get("name")) for p in a], [pin_label(p.get("name")) for p in b]
    out = ["pin %s removed" % k for k in an if k not in bn] + ["pin %s added" % k for k in bn if k not in an]
    pa, pb = dict((pin_label(p.get("name")), p) for p in a), dict((pin_label(p.get("name")), p) for p in b)
    for k in an:
        if k in pb and pa[k] != pb[k]:
            for f in sorted(set(pa[k]).union(pb[k])):
                if f != "name" and pa[k].get(f) != pb[k].get(f):
                    out.append("pin %s %s: %s -> %s" % (k, f.replace("dir", "direction"), fmt(pa[k].get(f)),
                                                         fmt(pb[k].get(f))))
    common_a, common_b = [k for k in an if k in bn], [k for k in bn if k in an]
    if common_a != common_b:
        out.append("pins now in another order: %s -> %s" % (", ".join(common_a), ", ".join(common_b)))
    if not out:   # the same names twice on one side, say: the whole list, as stored
        out.append("pins %r -> %r" % (a, b))
    return out




def to_int(v, default=None):
    f = num(v)
    return int(f) if f is not None and f == int(f) else default


LITERAL_RE = re.compile(
    r"^(?:[+-]?\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?|TRUE|FALSE"
    r"|(?:[A-Za-z_]+#)?(?:L?T|L?TIME|D|DATE|TOD|LTOD|TIME_OF_DAY|DT|LDT|DATE_AND_TIME|S5T|S5TIME|C)#\S+"
    r"|(?:[A-Za-z_]+#)?\d+#[0-9A-Fa-f_]+|[A-Za-z_]+#[+-]?[\w.]+|'[^']*')$", re.I)


def is_literal(text):
    return bool(text) and bool(LITERAL_RE.match(text.strip()))


# --------------------------------------------------------------------------
# Network builder
# --------------------------------------------------------------------------

class Net(object):
    def __init__(self, number, kind, language, **meta):
        self.d = {"number": number, "kind": kind, "language": language}
        self.d.update(dict((k, v) for k, v in meta.items() if keep(v)))
        self.d["nodes"], self.d["wires"], self.d["gaps"] = [], [], []
        self.by_id = {}

    def node(self, nid, kind, **attrs):
        n = {"id": str(nid), "kind": kind}
        n.update(dict((k, v) for k, v in attrs.items() if keep(v)))
        if n["id"] in self.by_id:
            self.gap("two elements share the id %s; the second (%s) is left out" % (n["id"], kind))
            return n
        self.d["nodes"].append(n)
        self.by_id[n["id"]] = n
        return n

    def pin(self, node, name, direction, derived=False, **attrs):
        """A pin of an element. derived: the export does not store this pin with the element; the reader made it
        (or its direction) from a wire or an attached element. The pin is then marked "derived": "pin" (made by the
        reader) or "dir" (stored, its direction read from a wire), so that what the element is (stored_pins) is not
        mixed up with how it is wired (its wires)."""
        pins = node.setdefault("pins", [])
        for p in pins:
            if p["name"] == name:
                if p.get("dir") in (None, "?") and direction not in (None, "?"):
                    p["dir"] = direction
                    if derived and not p.get("derived"):
                        p["derived"] = "dir"
                if not derived and p.get("derived"):
                    # the export states the pin: only its direction may still be the reader's
                    if p["derived"] == "pin" and direction in (None, "?") and p.get("dir") not in (None, "?"):
                        p["derived"] = "dir"
                    elif p["derived"] == "pin" or direction == p.get("dir"):
                        del p["derived"]
                p.update(dict((k, v) for k, v in attrs.items() if v))
                return p
        p = {"name": name, "dir": direction}
        if derived:
            p["derived"] = "pin"
        p.update(dict((k, v) for k, v in attrs.items() if v))
        pins.append(p)
        return p

    def wire(self, src, spin, dst, dpin, **extra):
        src, dst = str(src), str(dst)
        if src not in self.by_id or dst not in self.by_id:
            missing = src if src not in self.by_id else dst
            self.gap("a wire refers to element %s, which is not in the export; that wire is left out" % missing)
            return None
        w = {"from": [src, spin], "to": [dst, dpin]}
        w.update(dict((k, v) for k, v in extra.items() if v not in (None, False, [], "")))
        self.d["wires"].append(w)
        return w

    def gap(self, msg):
        if msg not in self.d["gaps"]:
            self.d["gaps"].append(msg)

    def pos(self, x, y, what):
        """[x, y] from the export, or None; a position given but not a usable number is a gap."""
        p = pos_of(x, y)
        if p is None and (x is not None or y is not None) and (num(x) is None or num(y) is None) \
                and not (x is None or y is None):
            self.gap("%s has a position that is not a usable number (%s, %s); it is drawn by computed layout"
                     % (what, str(x)[:20], str(y)[:20]))
        return p

    def children(self, el, allowed, what):
        """Every child element of a known element must be one the reader understands; any other is a gap,
        so nothing in the export is dropped without saying so."""
        for c in kids(el):
            n = lname(c)
            if n not in allowed:
                self.gap("%s holds <%s>, which is not read" % (what, n))

    def tree(self, el, schema, what, path="", depth=0, parent=None):
        """The whole subtree of a known element, checked against schema: schema[name] lists the child elements
        the reader understands under <name> (FREE: free text such as documentation; a name not in schema
        holds no child elements; "parent>name" overrides name under that parent). Anything else, at any depth,
        is a gap: nothing is dropped without saying so."""
        if el is None:
            return
        allowed = schema.get("%s>%s" % (parent, lname(el)), schema.get(lname(el), ()))
        if allowed is FREE:
            return
        if depth > MAX_XML_DEPTH:
            self.gap("%s is nested more than %d levels deep; the rest is not read" % (what, MAX_XML_DEPTH))
            return
        for c in kids(el):
            n = lname(c)
            if n not in allowed:
                self.gap("%s holds <%s>%s, which is not read" % (what, n, " inside %s" % path if path else ""))
            else:
                tag = next((c.attrib[k] for k in ("Name", "Number", "Operand", "ID", "UId", "formalParameter",
                                                  "refLocalId", "localId", "name") if c.attrib.get(k)), None)
                self.tree(c, schema, what, "%s<%s%s>" % (path + "/" if path else "", n, " " + tag[:40] if tag else ""),
                          depth + 1, lname(el))

    def source(self, *els):
        """The export's own elements this network is read from: a network with a part not read keeps a digest of
        them, so a change in that part is still seen (as "changed", never as what changed)."""
        self.src = [e for e in els if e is not None]

    def done(self):
        d = self.d
        if not d["gaps"]:
            del d["gaps"]
        elif getattr(self, "src", None):
            d["source_digest"] = source_digest(self.src)
        if d.get("coords") and not all(n.get("pos") for n in d["nodes"] if n["kind"] not in ("left_rail", "right_rail")):
            d["coords"] = "partial"
        return d


# where an element stands and how big it is drawn: not part of what a network does
PLACE_ATTRS = ("x", "y", "X", "Y", "width", "height", "Width", "Height")
PLACE_ELEMENTS = ("position", "relPosition")


def canonical(el, out, depth=0):
    """The export's XML of a network in a fixed form: names, attributes (sorted) and text with runs of whitespace as
    one space, without positions and sizes, in document order."""
    if depth > 200:
        out.append("...")
        return
    attrs = sorted((k.split("}", 1)[-1], " ".join(str(v).split())) for k, v in el.attrib.items())
    out.append("<%s %s>%s" % (lname(el), " ".join("%s=%s" % kv for kv in attrs if kv[0] not in PLACE_ATTRS),
                              " ".join((el.text or "").split())))
    for c in kids(el):
        if lname(c) in PLACE_ELEMENTS:
            continue
        canonical(c, out, depth + 1)
        if (c.tail or "").strip():
            out.append(" ".join(c.tail.split()))
    out.append("</>")


def source_digest(els):
    out = []
    for e in els:
        canonical(e, out)
    return hashlib.sha256("\n".join(out).encode("utf-8", "replace")).hexdigest()


FREE = "free"  # a schema entry for free content (documentation, comments, vendor data)
MAX_XML_DEPTH = 60


def keep(v):
    return not (v is None or v is False or (isinstance(v, (str, list, dict)) and not v))


def pos_of(x, y):
    x, y = num(x), num(y)
    return [x, y] if x is not None and y is not None else None


# --------------------------------------------------------------------------
# Logix rung text (RLL): XIC(a)[XIO(b),XIC(c)]OTE(d);
# --------------------------------------------------------------------------

RLL_CONTACTS = {"XIC": False, "XIO": True}
RLL_COILS = {"OTE": None, "OTL": "set", "OTU": "reset"}


def split_args(s):
    return [s[a:b].strip() for a, b in arg_spans(s)]


def arg_spans(s):
    """[(start, end)] of each top-level operand of an operand list (the text between an instruction's
    parentheses), commas excluded; split_args gives the same operands, stripped."""
    out, depth, start, quote = [], 0, 0, False
    for i, ch in enumerate(s):
        if ch == "'" or ch == '"':
            quote = not quote
        if not quote and ch in "([":
            depth += 1
        elif not quote and ch in ")]":
            depth -= 1
        if ch == "," and depth == 0 and not quote:
            out.append((start, i))
            start = i + 1
    if s[start:].strip() or out:
        out.append((start, len(s)))
    return out


# Rung text words without operands. BST, NXB and BND are the keyword form of a branch (start, next leg, end), as
# RSLogix 5/500 and some tools write it; they are read as the branch they are, everywhere rung text is read. Any
# other bare word that is not a known instruction without operands stops the rung from being read.
RLL_KEYWORD_BRANCH = {"BST": "[", "NXB": ",", "BND": "]"}
RLL_BARE = ("NOP", "AFI", "TND", "MCR", "UID", "UIE", "EOT", "SBR", "RET")


def rll_tokens(text, keep_case=False):
    """[("ins", mnemonic, args) | ("[",) | (",",) | ("]",)] or raises ValueError. Mnemonics are upper-cased
    for comparison unless keep_case (a drawing names them as the export spells them)."""
    return [t for t, _, _ in rll_scan(text, keep_case)]


def rll_scan(text, keep_case=False):
    """rll_tokens with where each token stands: [(token, start, end)], start and end indexes into text itself.
    Only whitespace lies between two tokens; after the last one only whitespace and ";"."""
    up = (lambda x: x) if keep_case else (lambda x: x.upper())
    toks, i, s = [], 0, text.strip().rstrip(";").strip()
    lead = len(text) - len(text.lstrip())   # where s starts in text
    while i < len(s):
        c = s[i]
        if c.isspace():
            i += 1
        elif c in "[,]":
            toks.append(((c,), lead + i, lead + i + 1))
            i += 1
        else:
            m = re.match(r"([A-Za-z_][\w.:]*)\s*\(", s[i:])
            if not m:
                m2 = re.match(r"([A-Za-z_]\w*)(?=\s*[\[\],;]|\s*$|\s+[A-Za-z_])", s[i:])
                if m2:
                    word = m2.group(1).upper()
                    if word in RLL_KEYWORD_BRANCH:   # BST a NXB b BND: the keyword form of [a ,b ]
                        toks.append(((RLL_KEYWORD_BRANCH[word],), lead + i, lead + i + m2.end()))
                    elif word in RLL_BARE:           # an instruction without operands (NOP, AFI, TND...)
                        toks.append((("ins", up(m2.group(1)), []), lead + i, lead + i + m2.end()))
                    else:
                        # a bare word Rungstone does not know could be rung structure in some dialect; reading it
                        # as a box could hide that structure, so the rung is not read
                        raise ValueError("%s without operands is not an instruction Rungstone reads" % m2.group(1))
                    i += m2.end()
                    continue
                raise ValueError("unexpected text at %r" % s[i:i + 20])
            j, depth, quote = i + m.end(), 1, False
            while j < len(s) and depth:
                if s[j] in "'\"":
                    quote = not quote
                elif not quote and s[j] == "(":
                    depth += 1
                elif not quote and s[j] == ")":
                    depth -= 1
                j += 1
            if depth:
                raise ValueError("unbalanced parentheses")
            toks.append((("ins", up(m.group(1)), split_args(s[i + m.end():j - 1])), lead + i, lead + j))
            i = j
    return toks


# Branches nested deeper than this are not read (the rung stays as text, with a gap). Real rungs nest a few
# levels (at most 3 in 1,555 rungs from public projects); a damaged or hostile file can nest thousands, which
# would exhaust Python's call stack.
RLL_MAX_NESTING = 64


def rll_depth(text):
    """How deeply the branches of a rung's text are nested (0 for a rung with no branch)."""
    depth = most = 0
    for c in text or "":
        if c == "[":
            depth += 1
            most = max(most, depth)
        elif c == "]":
            depth -= 1
    return most


def rll_graph(text, number, comment=None):
    """A Logix rung as a graph: a left rail, one node per instruction, a wire for each series step,
    branch start (fan-out) and branch end (fan-in). An empty branch leg is a wire straight across."""
    net = Net(number, "rung", "RLL", comment=comment, text=(text or "").strip())
    rail = net.node("rail", "left_rail")
    net.pin(rail, "out", "out")
    try:
        toks = rll_tokens(text or "", keep_case=True)   # mnemonics compared upper-case, spelled as exported
    except ValueError as e:
        net.gap("rung text not read (%s); the rung is shown as text only" % e)
        return net.done()
    pos = [0]
    count = [0]
    branches = []   # each branch: its legs top to bottom, each the ids of every instruction in it (nested too)

    def seq(sources, stop, depth=0):
        cur = list(sources)
        while pos[0] < len(toks) and toks[pos[0]][0] not in stop:
            t = toks[pos[0]]
            if t[0] == "[":
                if depth >= RLL_MAX_NESTING:
                    raise ValueError("branches nested more than %d deep" % RLL_MAX_NESTING)
                pos[0] += 1
                outs = []
                legs = []
                branches.append(legs)
                while True:
                    first = count[0]
                    leg = seq(cur, (",", "]"), depth + 1)
                    legs.append(["i%d" % k for k in range(first + 1, count[0] + 1)])
                    outs += [x for x in leg if x not in outs]
                    if pos[0] >= len(toks):
                        raise ValueError("branch not closed")
                    sep = toks[pos[0]][0]
                    pos[0] += 1
                    if sep == "]":
                        break
                cur = outs
                continue
            if t[0] in (",", "]"):
                raise ValueError("unexpected %s" % t[0])
            pos[0] += 1
            count[0] += 1
            _, spelled, args = t
            mn = spelled.upper()
            nid = "i%d" % count[0]
            if mn in RLL_CONTACTS:
                n = net.node(nid, "contact", operand=args[0] if args else None, negated=RLL_CONTACTS[mn], type=mn)
            elif mn in RLL_COILS:
                n = net.node(nid, "coil", operand=args[0] if args else None, storage=RLL_COILS[mn], type=mn)
            else:
                n = net.node(nid, "block", type=mn, params=dict(("arg%d" % (k + 1), a) for k, a in enumerate(args)))
            if spelled != mn:   # an add-on instruction written My_Aoi: named so on the page, compared as MY_AOI
                n["spelled"] = spelled
            net.pin(n, "in", "in")
            net.pin(n, "out", "out")
            for s_ in cur:
                net.wire(s_[0], s_[1], nid, "in")
            cur = [(nid, "out")]
        return cur
    try:
        seq([("rail", "out")], ())
        if pos[0] < len(toks):
            raise ValueError("unexpected %s" % toks[pos[0]][0])
    except ValueError as e:
        net.gap("rung text not read (%s); the rung is shown as text only" % e)
        net.d["nodes"], net.d["wires"] = [rail], []
        return net.done()
    net.d["order"] = "export"
    # Logix runs a branch's legs top to bottom: the order of legs that write is part of the logic
    net.d["branches"] = [legs for legs in branches if len(legs) > 1]
    return net.done()


def effect(n):
    """An instruction that writes or does something when it runs (a coil, any box: MOV, a timer, ONS, JSR...),
    as opposed to a contact, which only reads."""
    return n.get("kind") not in ("contact", "left_rail", "right_rail")


def tag_base(name):
    return re.split(r"[.\[]", str(name or "").strip(), 1)[0].upper()


NOT_NAMES = re.compile(r"(?i)^(AND|OR|XOR|NOT|MOD|SQR|SQRT|ABS|SIN|COS|TAN|ASN|ACS|ATN|LN|LOG|DEG|RAD|TRN|FRD|TOD|"
                       r"ALL|INC|EQU|NEQ|LES|LEQ|GRT|GEQ)$")


def operand_tags(operand):
    """(the tag an operand names, every tag it reads to find it) by base name, upper case: A[I].B -> ("A",
    {"I"}). Conservative on purpose: members and elements of one tag are the same tag (Motor.Run and Motor.Stop,
    A[1] and A[2]), since aliases, indexes and whole-array copies make them hard to tell apart by reading."""
    t = str(operand or "").strip()
    m = re.match(r"[A-Za-z_][\w:]*", t)
    if not m or not re.match(r"[A-Za-z_][\w:]*(?:\[[^\]]*\]|\.\w+)*$", t):
        return None, expression_tags(t)
    inner = set()
    for idx in re.findall(r"\[([^\]]*)\]", t):
        inner |= expression_tags(idx)
    return m.group(0).upper(), inner


def expression_tags(text):
    """Every tag an expression (CPT's, CMP's, an index) reads, by base name."""
    out = set()
    for x in re.findall(r"(?<![\w.])[A-Za-z_][\w:]*", str(text or "")):
        if not NOT_NAMES.match(x):
            out.add(x.upper())
    return out


# the operands a Logix box writes, by position (0-based)
RLL_WRITES = {"MOV": (1,), "ADD": (2,), "SUB": (2,), "MUL": (2,), "DIV": (2,), "MOD": (2,), "SQR": (1,), "NEG": (1,),
              "ABS": (1,), "CPT": (0,), "COP": (1,), "CPS": (1,), "FLL": (1,), "CLR": (0,), "TON": (0,), "TOF": (0,),
              "RTO": (0,), "CTU": (0,), "CTD": (0,), "RES": (0,), "ONS": (0,), "OSR": (0, 1), "OSF": (0, 1),
              "BTD": (3,), "AND": (2,), "OR": (2,), "XOR": (2,), "NOT": (1,), "TOD": (1,), "FRD": (1,),
              "MVM": (2,), "SWPB": (2,), "TRN": (1,), "SIN": (1,), "COS": (1,), "TAN": (1,), "LN": (1,), "LOG": (1,),
              "XPY": (2,)}
# boxes that only read their operands
RLL_READ_ONLY = ("EQU", "NEQ", "GRT", "GEQ", "LES", "LEQ", "LIM", "MEQ", "CMP", "NOP")


def alias_root(t, aliases):
    """The base tag an alias stands for, through aliases of aliases ({ALIAS: BASE}, upper case)."""
    seen = set()
    while aliases and t in aliases and t not in seen:
        seen.add(t)
        t = aliases[t]
    return t


def touched(n, aliases=None):
    """(tags written, tags read, opaque) for one Logix instruction, by base tag name (operand_tags), an alias
    counted as the tag it stands for (aliases: {ALIAS: BASE}). opaque: what it does is not told by its operands
    (JSR, an add-on instruction, MSG...), so it may read or write anything."""
    if aliases:
        w, r, o = touched(n)
        return (set(alias_root(t, aliases) for t in w), set(alias_root(t, aliases) for t in r), o)
    k = n.get("kind")
    if k in ("contact", "coil"):
        t, idx = operand_tags(n.get("operand"))
        tags = {t} if t else set()
        return (tags, idx, False) if k == "coil" else (set(), tags | idx, False)
    if k != "block":
        return set(), set(), False
    args = param_values(n)
    mn = (n.get("type") or "").upper()
    wpos = RLL_WRITES.get(mn, ())
    w, r = set(), set()
    for i, a in enumerate(args):
        t, idx = operand_tags(a)
        r |= idx
        if t:
            (w if i in wpos else r).add(t)
    if mn in RLL_READ_ONLY or mn in RLL_WRITES:
        return w, r, False
    return w | r, w | r, True


# Logix instructions that act on what runs (the rung, the scan, other routines, tasks or charts) rather than on
# data; drawn and worded apart from function blocks. What each does, in plain words (%s: its first operand).
RLL_CONTROL = {
    "AFI": "AFI (always false) makes the rung condition false from that point, so every instruction after it in the "
           "rung always sees a false rung (an OTE after it is written off, a timer after it is reset)",
    "NOP": "NOP does nothing; the rung condition passes through it unchanged",
    "JMP": "JMP jumps, when its rung condition is true, to the rung with label %s; the rungs in between do not run "
           "in that scan",
    "LBL": "LBL marks label %s, where a JMP with the same label goes; it does nothing itself",
    "TND": "TND ends the scan of this routine, when its rung condition is true; the rungs after it do not run in that "
           "scan",
    "MCR": "MCR marks the start or end of a master control zone; when the zone's first MCR rung is false, the "
           "non-retentive outputs inside the zone are turned off",
    "JSR": "JSR runs routine %s when its rung condition is true",
    "SBR": "SBR receives the input parameters a JSR passes to this subroutine",
    "RET": "RET ends the subroutine, when its rung condition is true, and returns to the JSR that called it",
    "FOR": "FOR runs routine %s repeatedly, in a loop, when its rung condition is true",
    "BRK": "BRK ends the FOR loop it runs in, when its rung condition is true",
    "EVENT": "EVENT starts event task %s when its rung condition is true",
    "SFP": "SFP pauses or resumes SFC routine %s",
    "SFR": "SFR resets SFC routine %s to a step",
    "EOT": "EOT hands the rung condition to the SFC transition that called this routine, as its result",
    "UID": "UID stops higher-priority tasks from interrupting this one",
    "UIE": "UIE lets higher-priority tasks interrupt this one again",
}
# control-flow instructions whose effect Rungstone does not describe
RLL_CONTROL_OTHER = ("JXR", "NXT")


def control_note(mn, args=None):
    """What a Logix control-flow instruction does, in plain words, or None when mn is not one."""
    mn = (mn or "").upper()
    if mn in RLL_CONTROL:
        t = RLL_CONTROL[mn]
        if "%s" not in t:
            return t
        if args:
            return t % args[0]
        for k in ("SFC routine", "event task", "routine", "label"):
            t = t.replace(k + " %s", "the %s it names" % k)
        return t
    if mn in RLL_CONTROL_OTHER:
        return "%s is a control-flow instruction: check its effect in the vendor documentation" % mn
    return None


def rung_span(nets):
    """Rung numbers of a run of rungs, in words: "rung 4", "rungs 4 to 9"."""
    nums = [str(x.get("number")) for x in nets]
    if not nums:
        return ""
    return "rung %s" % nums[0] if len(nums) == 1 else "rungs %s to %s" % (nums[0], nums[-1])


def holding(nets, mn, label=None):
    """Indexes of the rungs that hold instruction mn (with first operand label, when given)."""
    out = []
    for k, x in enumerate(nets or []):
        for y in x.get("nodes", []):
            if (y.get("type") or "").upper() == mn and (label is None or str((y.get("params") or {}).get(
                    "arg1", "")).strip().upper() == str(label).strip().upper()):
                out.append(k)
                break
    return out


def control_in_context(node, net, nets, other_nets=None):
    """What a Logix control-flow instruction does where it stands, in plain words: AFI in a branch leg acts on
    that leg only; JMP names its label's rung and the rungs it skips or repeats; LBL the rungs that jump to it;
    MCR the rungs of its zone. nets: the routine's rungs in this version (net among them); other_nets: the other
    version's, to tell when the MCR pairing changed. None when the plain note says all there is to say."""
    mn = (node.get("type") or "").upper()
    label = str((node.get("params") or {}).get("arg1", "")).strip()
    if mn == "AFI":
        if any(node["id"] in leg for legs in net.get("branches") or [] for leg in legs):
            return ("AFI (always false) makes the condition of the branch leg it sits in false from that point, so "
                    "the instructions after it in that leg always see a false condition; the other legs of the "
                    "branch, and what follows the branch, still follow their own conditions")
        return None
    k = next((i for i, x in enumerate(nets or []) if x is net), None)
    if k is None:
        return None
    if mn == "JMP" and label:
        at = holding(nets, "LBL", label)
        if not at:
            return ("JMP jumps, when its rung condition is true, to the rung with label %s; no rung of this routine "
                    "holds LBL(%s) in this version, so which rungs it skips could not be worked out" % (label, label))
        if len(at) > 1:
            return ("JMP jumps, when its rung condition is true, to the rung with label %s; more than one rung holds "
                    "LBL(%s) (%s), so where it goes could not be worked out" % (
                        label, label, ", ".join(str(nets[i].get("number")) for i in at)))
        j = at[0]
        if j > k:
            skipped = nets[k + 1:j]
            return ("JMP jumps, when its rung condition is true, to rung %s (LBL(%s)); %s" % (
                nets[j].get("number"), label,
                "%s in between do%s not run in that scan, and %s outputs keep their last state" % (
                    rung_span(skipped), "es" if len(skipped) == 1 else "", "its" if len(skipped) == 1 else "their")
                if skipped else "no rung lies in between"))
        return ("JMP jumps back, when its rung condition is true, to rung %s (LBL(%s)): %s run again in the same "
                "scan, as a loop" % (nets[j].get("number"), label, rung_span(nets[j:k + 1])))
    if mn == "LBL" and label:
        at = holding(nets, "JMP", label)
        return ("LBL marks label %s; %s" % (label, "JMP(%s) in %s jumps here" % (
            label, ", ".join("rung %s" % nets[i].get("number") for i in at)) if at else
            "no rung of this routine jumps to it in this version"))
    if mn == "MCR":
        at = holding(nets, "MCR")
        pos = at.index(k) if k in at else None
        if pos is None:
            return None
        mate = pos + 1 if pos % 2 == 0 else pos - 1
        changed = other_nets is not None and len(holding(other_nets, "MCR")) != len(at)
        tail = ("; MCR rungs pair up in order, and the number of them changed, so the zones after this one may now "
                "cover other rungs" if changed else "")
        if mate >= len(at):
            return ("MCR marks the start of a master control zone, but no later MCR rung ends it in this version, so "
                    "which rungs the zone covers could not be worked out%s" % tail)
        a, b = sorted((k, at[mate]))
        inside = rung_span(nets[a + 1:b]) or "no rung"
        return ("MCR %s a master control zone (from rung %s to rung %s; inside it: %s); when the zone's first MCR "
                "rung is false, the non-retentive outputs inside the zone are turned off%s" % (
                    "starts" if k == a else "ends", nets[a].get("number"), nets[b].get("number"), inside, tail))
    return None


def twin_candidates(net, i):
    """Other elements of a Logix rung that cannot be told apart from element i: the same instruction with the same
    operands, and wired to it directly (XIC(A) XIC(A)) or fed by the same elements and feeding the same ones (two
    legs of one branch). When one of them was added or removed, any of them may be the one."""
    nodes = dict((x["id"], x) for x in net.get("nodes", []))
    if i not in nodes:
        return []
    ident = lambda x: (x.get("kind"), instruction_text(x).upper())  # noqa: E731
    pred, succ = {}, {}
    for w in net.get("wires", []):
        succ.setdefault(w["from"][0], set()).add(w["to"][0])
        pred.setdefault(w["to"][0], set()).add(w["from"][0])
    me = ident(nodes[i])
    return [x["id"] for x in net.get("nodes", []) if x["id"] != i and ident(x) == me and (
        x["id"] in succ.get(i, ()) or i in succ.get(x["id"], ()) or
        (pred.get(x["id"]) == pred.get(i) and succ.get(x["id"]) == succ.get(i)))]


def param_values(n):
    """An element's parameter values in operand order: a Logix rung instruction's arg1, arg2, ... by number; the named
    parameters of any other block (an FBD ADD's SourceA, SourceB) as the export lists them."""
    params = n.get("params") or {}
    if params and all(re.match(r"arg\d+$", k) for k in params):
        return [v for _, v in sorted(params.items(), key=lambda kv: int(kv[0][3:]))]
    return list(params.values())


def instruction_text(n):
    """A Logix instruction as rung text: XIC(A), MOV(1,X)."""
    mn = n.get("spelled") or n.get("type") or n.get("kind")
    if n.get("kind") in ("contact", "coil"):
        return "%s(%s)" % (mn, n.get("operand") or "")
    args = param_values(n)
    return "%s(%s)" % (mn, ",".join(str(a) for a in args))


def leg_order_changes(old, new, pairs, aliases=None):
    """Branches of a Logix rung, at any depth, whose legs now run in another order. Logix runs a branch's legs top
    to bottom, so legs that hold anything but plain contacts (XIC, XIO) may give another result in another order;
    Rungstone reads, it does not simulate, so it reports every such reorder and never concludes that one changes
    nothing. pairs: {old id: new id} for the instructions both sides hold; a leg is matched to the new leg of the
    same branch holding most of its instructions (what writes weighs more). Returns [{"old": [[ids]], "new":
    [[ids]], "old_legs": [[ids]], "new_legs": [[ids]], "dependent": bool, "shared": [tags], "opaque": bool}]:
    the instructions that act (not contacts) in the legs that moved (old and new side), the branch's legs in their
    old and new order, whether two legs that moved touch the same tag (by base name, an index read counted, so
    A[I] and A[J] and members of one structure count as the same), the tags they share, and whether one holds an
    instruction whose effect its operands do not tell (it is then taken to touch every tag)."""
    out = []
    ob = dict((x["id"], x) for x in old.get("nodes", []))
    nb = dict((x["id"], x) for x in new.get("nodes", []))
    sig = lambda leg, nodes: tuple(instruction_text(nodes[i]).upper() for i in leg)
    used = set()
    for legs in old.get("branches") or []:
        choice = None
        # first without the element pairing: a branch of the new side holding exactly the same legs (by their
        # instructions and operands) is this branch, its legs matched by their text (twins in order)
        so = [sig(l, ob) for l in legs]
        for bi, nlegs in enumerate(new.get("branches") or []):
            sn = [sig(l, nb) for l in nlegs]
            if bi in used or sorted(sn) != sorted(so):
                continue
            free, match = list(range(len(nlegs))), []
            for x in so:
                j = next(k for k in free if sn[k] == x)
                free.remove(j)
                match.append(j)
            choice = (bi, nlegs, match)
            if match != sorted(match):
                break
        if choice is None:   # else through the pairing: the branch whose legs hold most of these instructions
            best = (0, False)
            for bi, nlegs in enumerate(new.get("branches") or []):
                match = []
                for leg in legs:
                    got = dict((pairs[i], 2 if effect(ob[i]) else 1) for i in leg if i in pairs)
                    score = [sum(v for k, v in got.items() if k in set(nl)) for nl in nlegs]
                    j = max(range(len(nlegs)), key=lambda k: score[k])
                    match.append(j if score[j] else None)
                total = sum(1 for leg in legs for i in leg if i in pairs and any(pairs[i] in nl for nl in nlegs))
                key = (total, len(nlegs) == len(legs) and len(set(m for m in match if m is not None)) == len(legs))
                if total and key > best:
                    best, choice = key, (bi, nlegs, match)
        if choice is None:
            continue
        bi, nlegs, match = choice
        used.add(bi)
        info = []
        for leg in legs:
            w, r, opaque = set(), set(), False
            for i in leg:
                a, b, c = touched(ob[i], aliases)
                w, r, opaque = w | a, r | b, opaque or c
            info.append((w, r, opaque, any(effect(ob[i]) for i in leg)))
        moved, shared, opaque, dependent = set(), set(), False, False
        for x in range(len(legs)):
            for y in range(x + 1, len(legs)):
                if match[x] is None or match[y] is None or match[x] <= match[y]:
                    continue        # same order (or merged, split, gone: those show as element and wire changes)
                (wx, rx, ox, ex), (wy, ry, oy, ey) = info[x], info[y]
                moved |= {x, y}     # plain contacts too: said, with no question (no write, so nothing shared)
                common = (wx & (wy | ry)) | (wy & rx)
                if common or ox or oy:     # when unsure, ask
                    dependent = True
                    shared |= common
                    opaque = opaque or ox or oy
        if not moved:
            continue
        shared = spelled_tags(shared, [ob[i] for leg in legs for i in leg])   # as the export spells them
        order = sorted((k for k in range(len(legs)) if match[k] is not None), key=lambda k: match[k])
        out.append({"old": [[i for i in legs[k] if effect(ob[i])] for k in sorted(moved)],
                    "new": [[i for i in nlegs[match[k]] if effect(nb[i])] for k in sorted(moved)],
                    "old_legs": legs, "new_legs": [nlegs[match[k]] for k in order],
                    "moved_ids": [i for k in sorted(moved) for i in legs[k]],
                    "contacts_only": not any(info[k][3] for k in moved),
                    "dependent": dependent, "shared": sorted(shared), "opaque": opaque})
    return out


def run_order_change(old, new, pairs, skip=(), aliases=None):
    """Instructions of a Logix rung that both versions hold and that now run in another order relative to the
    others (text order is execution order: left to right, a branch's legs top to bottom), leaving out those in
    skip (old ids, such as the legs leg_order_changes reports). pairs: {old id: new id}. Returns None, or
    {"moved": [(old id, new id, old predecessor id or None, new predecessor id or None)], "dependent": bool,
    "shared": [tags], "opaque": bool}: the predecessors are among the instructions both versions hold (new ones as
    new ids). dependent: a moved instruction writes a tag another instruction of the rung reads or writes, or reads
    one another writes, or its effect is not told by its operands."""
    ob = [x for x in old.get("nodes", []) if x["kind"] not in ("left_rail", "right_rail")]
    nb = [x for x in new.get("nodes", []) if x["kind"] not in ("left_rail", "right_rail")]
    back = dict((v, k) for k, v in pairs.items())
    sa = [x["id"] for x in ob if x["id"] in pairs]
    sb = [back[x["id"]] for x in nb if x["id"] in back]
    if sa == sb:
        return None
    keep = set()
    for blk in difflib.SequenceMatcher(a=sa, b=sb, autojunk=False).get_matching_blocks():
        keep |= set(sa[blk.a:blk.a + blk.size])
    skip = set(skip)
    moved_ids = [i for i in sa if i not in keep and i not in skip]
    if not moved_ids:
        return None
    nodes = dict((x["id"], x) for x in ob)
    moved, dependent, shared, opaque = [], False, set(), False
    for i in moved_ids:
        ka, kb = sa.index(i), sb.index(i)
        moved.append((i, pairs[i], sa[ka - 1] if ka else None, pairs[sb[kb - 1]] if kb else None))
        w, r, o = touched(nodes[i], aliases)
        for x in ob:
            if x["id"] == i:
                continue
            w2, r2, o2 = touched(x, aliases)
            common = (w & (w2 | r2)) | (w2 & r)
            if common or (o and (w2 or r2 or o2)) or (o2 and (w or r)):
                dependent = True
                shared |= common
                opaque = opaque or o or o2
    return {"moved": moved, "dependent": dependent, "shared": sorted(spelled_tags(shared, ob)), "opaque": opaque}


def spelled_tags(tags, nodes):
    """Base tag names (upper case) as the rung text spells them."""
    spell = {}
    for x in nodes:
        for t in re.findall(r"(?<![\w.])[A-Za-z_][\w:]*", instruction_text(x)):
            spell.setdefault(t.upper(), t)
    return set(spell.get(t, t) for t in tags)


# --------------------------------------------------------------------------
# Rockwell L5X FBD sheets
# --------------------------------------------------------------------------

L5X_FBD_SCHEMA = {"Block": ("InOutParameter",), "Function": ("InOutParameter",), "AddOnInstruction": ("InOutParameter",),
                  "TextBox": ("Text",)}


def l5x_fbd_graphs(content):
    """One network per FBD sheet. Wires: <Wire FromID FromParam ToID ToParam>. ICon/OCon connectors join
    sheets by Name (describe() resolves them across the routine)."""
    nets = []
    if content is None:
        return nets
    stray = ["the FBD routine holds <%s>, which is not read" % lname(c) for c in kids(content) if lname(c) != "Sheet"]
    for k, sheet in enumerate(kids(content, "Sheet")):
        net = Net(to_int(sheet.attrib.get("Number")) or k + 1, "sheet", "FBD", coords=True, ids="export")
        net.source(sheet, *([c for c in kids(content) if lname(c) != "Sheet"] if k == 0 else []))
        for msg in stray if k == 0 else ():
            net.gap(msg)
        wires, attach = [], []
        for el in kids(sheet):
            n, a = lname(el), el.attrib
            nid = a.get("ID")
            p = net.pos(a.get("X"), a.get("Y"), "<%s> %s" % (n, nid))
            net.tree(el, L5X_FBD_SCHEMA, "<%s> %s" % (n, nid))
            if n in ("Wire", "FeedbackWire"):
                wires.append((el, n == "FeedbackWire" or a.get("Feedback") == "true"))
                continue
            if n == "Attachment":
                attach.append(el)
                continue
            if nid is None:
                net.gap("<%s> without an ID is left out" % n)
                continue
            if n == "IRef":
                op = a.get("Operand")
                x = net.node(nid, "in_var", expr=op, literal=is_literal(op), pos=p)
                net.pin(x, "out", "out")
            elif n == "ORef":
                x = net.node(nid, "out_var", expr=a.get("Operand"), pos=p)
                net.pin(x, "in", "in")
            elif n == "ICon":
                x = net.node(nid, "continuation", name=a.get("Name"), pos=p)
                net.pin(x, "out", "out")
            elif n == "OCon":
                x = net.node(nid, "connector", name=a.get("Name"), pos=p)
                net.pin(x, "in", "in")
            elif n in ("Block", "Function", "AddOnInstruction", "JSR", "SBR", "RET"):
                btype = a.get("Type") or a.get("Name") or n
                params = dict((c.attrib.get("Name"), c.attrib.get("Argument")) for c in kids(el, "InOutParameter")
                              if c.attrib.get("Name"))
                if n in ("JSR", "SBR", "RET"):
                    params.update(dict((k2, v) for k2, v in a.items() if k2 not in ("ID", "X", "Y", "HideDesc")))
                x = net.node(nid, "block", type=btype, instance=a.get("Operand"), pos=p, params=params,
                             element=n if n != "Block" else None)
                for pn in (a.get("VisiblePins") or "").split():
                    net.pin(x, pn, "?")
            elif n == "TextBox":
                net.node(nid, "comment", text=text_of(kid(el, "Text")), pos=p)
            else:
                net.gap("sheet element <%s> (ID %s) is not read" % (n, nid))
        for el, fb in wires:
            a = el.attrib
            src, dst = net.by_id.get(a.get("FromID")), net.by_id.get(a.get("ToID"))
            spin = a.get("FromParam") or ("out" if src is not None and src["kind"] != "block" else None)
            dpin = a.get("ToParam") or ("in" if dst is not None and dst["kind"] != "block" else None)
            if src is not None and src["kind"] == "block" and spin is None:
                net.gap("a wire from block %s names no output pin; it is left out" % a.get("FromID"))
                continue
            if dst is not None and dst["kind"] == "block" and dpin is None:
                net.gap("a wire into block %s names no input pin; it is left out" % a.get("ToID"))
                continue
            if src is not None and spin:
                net.pin(src, spin, "out", derived=True)   # an L5X block stores no pin direction
            if dst is not None and dpin:
                net.pin(dst, dpin, "in", derived=True)
            net.wire(a.get("FromID"), spin, a.get("ToID"), dpin, feedback=fb)
        for el in attach:
            c = net.by_id.get(el.attrib.get("FromID"))
            if c is not None and c["kind"] == "comment":
                c["attached_to"] = el.attrib.get("ToID")
        nets.append(net.done())
    if stray and not nets:
        net = Net(1, "sheet", "FBD")
        net.source(content)
        for msg in stray:
            net.gap(msg)
        nets.append(net.done())
    return nets


# --------------------------------------------------------------------------
# Rockwell L5X SFC
# --------------------------------------------------------------------------

def st_lines_text(el):
    if el is None:
        return None
    st = kid(el, "STContent")
    if st is None:
        return None
    return "\n".join((ln.text or "").strip("\r\n").rstrip() for ln in kids(st, "Line"))


L5X_SFC_SCHEMA = {"Step": ("Action", "Preset", "LimitHigh", "LimitLow"), "Transition": ("Condition",),
                  "Branch": ("Leg",), "TextBox": ("Text",), "Action": ("Preset", "Body"),
                  "Preset": ("STContent",), "LimitHigh": ("STContent",), "LimitLow": ("STContent",),
                  "Body": ("STContent",), "Condition": ("STContent",), "STContent": ("Line",)}


def l5x_exprs(net, el, names, what):
    """Step/action preset and limit expressions (used when the export says PresetUsesExpr etc.). A value that is
    not an ST expression is a gap; a plain preset lives in tag data, which is not read."""
    out = {}
    for nm in names:
        c = kid(el, nm)
        if c is None:
            continue
        t = st_lines_text(c)
        if t is None:
            net.gap("%s has a %s that is not ST; it is not read" % (what, nm))
        else:
            out[nm] = " ".join(t.split())
    return out


def l5x_sfc_graph(content):
    """The chart as one network. Steps, transitions, branches (legs are pins), stops, actions (as nodes
    attached to their step) and DirectedLink wires. Action bodies and transition conditions are kept as
    text; parse_project also lists them as ST routines so references and checks see them."""
    net = Net(1, "chart", "SFC", coords=True)
    if content is None:
        return net.done()
    net.source(content)
    legs = {}
    links, attach = [], []
    for el in kids(content):
        n, a = lname(el), el.attrib
        nid = a.get("ID")
        p = net.pos(a.get("X"), a.get("Y"), "<%s> %s" % (n, nid))
        net.tree(el, L5X_SFC_SCHEMA, "<%s> %s" % (n, a.get("Operand") or nid))
        if n == "DirectedLink":
            links.append(el)
            continue
        if n == "Attachment":
            attach.append(el)
            continue
        if n == "Step":
            s = net.node(nid, "step", name=a.get("Operand"), initial=a.get("InitialStep") == "true", pos=p,
                         params=l5x_exprs(net, el, ("Preset", "LimitHigh", "LimitLow"), "step %s" % a.get("Operand")),
                         timer=a.get("TimerEnabled") == "true")
            net.pin(s, "in", "in")
            net.pin(s, "out", "out")
            for act in kids(el, "Action"):
                aid = act.attrib.get("ID")
                body = st_lines_text(kid(act, "Body"))
                if body is None and kid(act, "Body") is not None:
                    net.gap("action %s of step %s has a body that is not ST; it is not read" % (act.attrib.get("Operand"), a.get("Operand")))
                pre = l5x_exprs(net, act, ("Preset",), "action %s" % act.attrib.get("Operand"))
                an = net.node(aid, "action", name=act.attrib.get("Operand"), qualifier=act.attrib.get("Qualifier"),
                              body=body, step=a.get("Operand"), duration=pre.get("Preset"),
                              boolean=act.attrib.get("IsBoolean") == "true")
                net.pin(an, "in", "in")
                net.pin(s, "action", "out", derived=True)   # the step's actions are elements of their own
                net.wire(nid, "action", aid, "in")
        elif n == "Transition":
            cond_el = kid(el, "Condition")
            cond = st_lines_text(cond_el)
            if cond_el is not None and cond is None:
                net.gap("transition %s has a condition that is not ST; it is not read" % a.get("Operand"))
            # no embedded condition: the transition's own BOOL tag (its Operand), set elsewhere, drives it
            t = net.node(nid, "transition", name=a.get("Operand"), condition=cond, pos=p,
                         condition_tag=a.get("Operand") if cond_el is None else None)
            net.pin(t, "in", "in")
            net.pin(t, "out", "out")
        elif n == "Branch":
            kind = (a.get("BranchType") or "").lower()
            flow = (a.get("BranchFlow") or "").lower()
            b = net.node(nid, "branch", branch="simultaneous" if kind.startswith("simul") else "selection" if kind else None,
                         flow="diverge" if flow.startswith("diverge") else "converge" if flow else None,
                         priority=a.get("Priority") if a.get("Priority") not in (None, "Default") else None,
                         pos=net.pos(a.get("X", 0), a.get("Y"), "branch %s" % nid))
            if b.get("flow") is None or b.get("branch") is None:
                net.gap("branch %s has no BranchType/BranchFlow; its kind is not known" % nid)
            for i, leg in enumerate(kids(el, "Leg")):
                pin = "leg%d" % (i + 1)
                legs[leg.attrib.get("ID")] = (nid, pin)
                net.pin(b, pin, "out" if b.get("flow") == "diverge" else "in")
            net.pin(b, "in" if b.get("flow") == "diverge" else "out", "in" if b.get("flow") == "diverge" else "out")
        elif n == "Stop":
            s = net.node(nid, "stop", name=a.get("Operand"), pos=p)
            net.pin(s, "in", "in")
        elif n == "TextBox":
            net.node(nid, "comment", text=text_of(kid(el, "Text")), pos=p)
        else:
            net.gap("chart element <%s> (ID %s) is not read" % (n, nid))
    for el in links:
        fa, ta = el.attrib.get("FromID"), el.attrib.get("ToID")
        src = legs.get(fa, (fa, "out"))
        dst = legs.get(ta, (ta, "in"))
        net.wire(src[0], src[1], dst[0], dst[1])
    for el in attach:
        c = net.by_id.get(el.attrib.get("FromID"))
        if c is not None and c["kind"] == "comment":
            c["attached_to"] = el.attrib.get("ToID")
    return net.done()


# --------------------------------------------------------------------------
# Siemens SimaticML FlgNet (LAD/FBD) and GRAPH
# --------------------------------------------------------------------------

SML_CONTACTS = {"Contact": None, "PContact": "rising", "NContact": "falling"}
SML_COILS = {"Coil": (None, None), "SCoil": ("set", None), "RCoil": ("reset", None),
             "PCoil": (None, "rising"), "NCoil": (None, "falling")}
OPERAND_PINS = ("operand", "bit")
SML_JUMPS = ("Jump", "JumpN", "Ret")
SML_SCHEMA = {
    "LabelDeclaration": ("Label", "Comment"), "Comment": FREE, "Title": FREE,
    "Part": ("Negated", "TemplateValue", "AutomaticTyped", "Instance", "Label", "Comment"),
    "Call": ("CallInfo", "Negated", "Instance", "Comment"),
    "CallInfo": ("Instance", "Parameter"), "Parameter": ("StringAttribute",),
    "Instance": ("Component", "Address"),
    "Access": ("Symbol", "Constant", "Address", "CallInfo"),
    "Symbol": ("Component", "Token", "Address"), "Component": ("Access",),
    "Constant": ("ConstantType", "ConstantValue", "StringAttribute"),
    "Wire": ("Powerrail", "IdentCon", "NameCon", "OpenCon"),
}


GRAPH_SCHEMA = dict(SML_SCHEMA)
GRAPH_SCHEMA.update({
    "PreOperations": ("FlgNet", "PermanentOperation"), "PostOperations": ("FlgNet", "PermanentOperation"),
    "FlgNet": FREE,  # flgnet_graph checks each network
    # real TIA exports wrap each condition network: <Interlocks><Interlock ProgrammingLanguage><FlgNet>
    "PermanentOperation": ("FlgNet", "Title", "Comment"),
    "Interlock": ("FlgNet", "Title", "Comment"), "Supervision": ("FlgNet", "AlarmText", "Title", "Comment"),
    "AlarmText": FREE,
    "Sequences": ("Sequence",), "Sequence": ("Title", "Comment", "Steps", "Transitions", "Branches", "Connections"),
    "Steps": ("Step",), "Transitions": ("Transition",), "Branches": ("Branch",), "Connections": ("Connection",),
    "Step": ("Actions", "Supervisions", "Interlocks", "Title", "Comment"), "Actions": ("Action", "Title", "Comment"),
    "Supervisions": ("FlgNet", "Supervision", "Title", "Comment"),
    "Interlocks": ("FlgNet", "Interlock", "Title", "Comment"),
    "Action": ("Token", "Blank", "NewLine", "Access", "FlgNet", "Comment", "Title", "Qualifier", "LineComment"),
    "LineComment": FREE,
    "Transition": ("FlgNet", "Title", "Comment"), "Connection": ("NodeFrom", "NodeTo", "LinkType"),
    "NodeFrom": ("StepRef", "TransitionRef", "BranchRef", "EndConnection"),
    "NodeTo": ("StepRef", "TransitionRef", "BranchRef", "EndConnection"),
})


def sml_instance(el, access_text):
    inst = kid(el, "Instance")
    if inst is None and kid(el, "CallInfo") is not None:
        inst = kid(kid(el, "CallInfo"), "Instance")
    if inst is None:
        return None
    comps = [c.attrib.get("Name") for c in inst.iter() if lname(c) == "Component"]
    local = inst.attrib.get("Scope") == "LocalVariable"
    return ("#" if local else '"') + ".".join(comps) + ("" if local else '"')


def flgnet_graph(fn, number, language, access_text, kind="network", **meta):
    """A LAD/FBD network. Each <Wire> lists its source first and its targets after it. An Access used as a
    contact's or coil's operand becomes that element's operand; other Accesses become variables."""
    net = Net(number, kind, language, **meta)
    net.source(fn)
    net.children(fn, ("Labels", "Parts", "Wires"), "the network")
    for ld in kids(kid(fn, "Labels")):
        if lname(ld) != "LabelDeclaration":
            net.gap("label list holds <%s>, which is not read" % lname(ld))
            continue
        net.tree(ld, SML_SCHEMA, "label declaration %s" % ld.attrib.get("UId"))
        lab = kid(ld, "Label")
        net.node("L" + str(ld.attrib.get("UId")), "label", name=lab.attrib.get("Name") if lab is not None else None)
    parts_el = kid(fn, "Parts")
    access, parts = {}, {}
    for el in kids(parts_el):
        n, uid = lname(el), el.attrib.get("UId")
        if n == "Access":
            scope = el.attrib.get("Scope", "")
            probs = []
            access[uid] = {"text": access_text(el, probs), "literal": scope in ("LiteralConstant", "TypedConstant"), "scope": scope}
            net.tree(el, SML_SCHEMA, "operand %s (UId %s)" % (access[uid]["text"], uid))
            for pr in probs:
                net.gap("operand UId %s: %s is not read exactly; it is shown as %s" % (uid, pr, access[uid]["text"]))
        elif n in ("Part", "Call"):
            parts[uid] = el
            net.tree(el, SML_SCHEMA, "<%s %s> (UId %s)" % (n, el.attrib.get("Name") or "", uid))
        else:
            net.gap("network element <%s> (UId %s) is not read" % (n, uid))
    net.children(kid(fn, "Wires"), ("Wire",), "the wire list")
    wires = []
    for w in kids(kid(fn, "Wires"), "Wire"):
        for c in kids(w):
            if lname(c) in SML_SCHEMA["Wire"]:
                net.tree(c, SML_SCHEMA, "the <%s> of wire %s" % (lname(c), w.attrib.get("UId")))
        wires.append([(lname(c), c.attrib.get("UId"), c.attrib.get("Name")) for c in kids(w)])
    # operands: an Access wired straight into a contact's/coil's operand pin
    operand_of = {}
    for items in wires:
        if len(items) == 2 and items[0][0] == "IdentCon" and items[1][0] == "NameCon" and items[1][2] in OPERAND_PINS:
            operand_of.setdefault(items[1][1], {})[items[1][2]] = items[0][1]
    folded = set()
    negated_pins = {}
    for uid, el in parts.items():
        n = lname(el)
        name = el.attrib.get("Name") if n == "Part" else (kid(el, "CallInfo").attrib.get("Name") if kid(el, "CallInfo") is not None else "?")
        negated = set(x.attrib.get("Name") for x in kids(el, "Negated"))
        tmpl = dict((t.attrib.get("Name"), text_of(t)) for t in kids(el, "TemplateValue") if t.attrib.get("Name"))
        for t in kids(el, "AutomaticTyped"):  # the type is chosen by TIA from the wired operands
            if t.attrib.get("Name"):
                tmpl.setdefault(t.attrib["Name"], "automatic")
        ops = operand_of.get(uid, {})
        op_text = access[ops["operand"]]["text"] if ops.get("operand") in access else None
        if n == "Part" and name in SML_CONTACTS and op_text is not None:
            node = net.node(uid, "contact", operand=op_text, negated="operand" in negated, edge=SML_CONTACTS[name], type=name)
            folded.add((ops["operand"], uid, "operand"))
            if ops.get("bit") in access:
                node["params"] = {"bit": access[ops["bit"]]["text"]}
                folded.add((ops["bit"], uid, "bit"))
        elif n == "Part" and name in SML_COILS and op_text is not None:
            st, edge = SML_COILS[name]
            node = net.node(uid, "coil", operand=op_text, negated="operand" in negated, storage=st, edge=edge, type=name)
            folded.add((ops["operand"], uid, "operand"))
            if ops.get("bit") in access:
                node["params"] = {"bit": access[ops["bit"]]["text"]}
                folded.add((ops["bit"], uid, "bit"))
        elif n == "Part" and name in ("TrCoil", "IlCoil", "SvCoil"):
            node = net.node(uid, "result", type=name)  # a GRAPH transition's, interlock's or supervision's result
        elif n == "Part" and name in SML_JUMPS:
            lab = kid(el, "Label")
            node = net.node(uid, "jump" if name != "Ret" else "return", type=name,
                            target=lab.attrib.get("Name") if lab is not None else None, negated=name == "JumpN")
            if name != "Ret" and lab is None:
                net.gap("jump %s names no label; its target is not known" % uid)
        else:
            node = net.node(uid, "block", type=name, instance=sml_instance(el, access_text), template=tmpl,
                            version=el.attrib.get("Version"), element="Call" if n == "Call" else None,
                            disabled_eno=el.attrib.get("DisabledENO") == "true")
            ci = kid(el, "CallInfo")
            if ci is not None:
                node["block_type"] = ci.attrib.get("BlockType")
                for p in kids(ci, "Parameter"):
                    sec = (p.attrib.get("Section") or "").lower()
                    net.pin(node, p.attrib.get("Name"), "in" if sec == "input" else "out" if sec in ("output", "return") else
                            "inout" if sec == "inout" else "?", negated=p.attrib.get("Name") in negated)
        if negated - {"operand"}:
            negated_pins[uid] = negated - {"operand"}
    var_nodes = {}

    def var(uid, kind):
        key = (uid, kind)
        if key not in var_nodes:
            a = access[uid]
            nid = "%s%s" % (uid, "" if kind == "in_var" else "w")
            x = net.node(nid, kind, expr=a["text"], literal=a["literal"] if kind == "in_var" else None)
            net.pin(x, "out" if kind == "in_var" else "in", "out" if kind == "in_var" else "in")
            var_nodes[key] = nid
        return var_nodes[key]
    rail = None
    for items in wires:
        if not items:
            continue
        src, targets = items[0], items[1:]
        if src[0] == "IdentCon" and len(targets) == 1 and (src[1], targets[0][1], targets[0][2]) in folded:
            continue
        if src[0] == "OpenCon":
            # an input left unconnected on purpose in the editor: not a read failure
            for t in targets:
                if t[0] == "NameCon" and t[1] in net.by_id:
                    net.pin(net.by_id[t[1]], t[2], "in", derived=True, open=True)
            continue
        if src[0] == "Powerrail":
            if rail is None:
                rail = net.node("rail", "left_rail")
                net.pin(rail, "out", "out")
            s = ("rail", "out")
        elif src[0] == "IdentCon":
            if src[1] not in access:
                net.gap("a wire starts at operand %s, which is not in the network; it is left out" % src[1])
                continue
            s = (var(src[1], "in_var"), "out")
        elif src[0] == "NameCon":
            if src[1] not in net.by_id:
                net.gap("a wire starts at element %s, which is not in the network; it is left out" % src[1])
                continue
            net.pin(net.by_id[src[1]], src[2], "out", derived=True)
            s = (src[1], src[2])
        else:
            net.gap("a wire starts with <%s>, which is not read" % src[0])
            continue
        for t in targets:
            if t[0] == "NameCon":
                if t[1] not in net.by_id:
                    net.gap("a wire ends at element %s, which is not in the network; it is left out" % t[1])
                    continue
                net.pin(net.by_id[t[1]], t[2], "in", derived=True)
                net.wire(s[0], s[1], t[1], t[2])
            elif t[0] == "IdentCon":
                if t[1] not in access:
                    net.gap("a wire ends at operand %s, which is not in the network; it is left out" % t[1])
                    continue
                net.wire(s[0], s[1], var(t[1], "out_var"), "in")
            elif t[0] == "OpenCon":
                if s[0] in net.by_id:
                    net.pin(net.by_id[s[0]], s[1], "out", derived=True, open=True)
            else:
                net.gap("a wire ends at <%s>, which is not read" % t[0])
    for uid, pins in negated_pins.items():
        for pn in sorted(pins):
            net.pin(net.by_id[uid], pn, "?", negated=True)
    return net.done()


def sml_graph_networks(g, start_number, access_text, flg_text):
    """A GRAPH sequence: one chart network plus one network per transition condition, interlock,
    supervision and pre/post operation (each a LAD/FBD FlgNet). flg_text(fn) renders tokens of actions."""
    nets = []
    chart = Net(start_number, "chart", "GRAPH")
    chart.source(g)
    nets.append(chart)
    extra_no = [start_number]

    def sub(fn, kind, title, lang):
        extra_no[0] += 1
        number = "%s.%d" % (start_number, extra_no[0] - start_number)
        nets.append(flgnet_graph(fn, number, lang or "LAD", access_text, kind=kind, title=title))
        return number
    schema = dict(GRAPH_SCHEMA)
    schema[lname(g)] = ("PreOperations", "PostOperations", "Sequence", "Sequences", "Title", "Comment")
    chart.tree(g, schema, "the GRAPH block")
    for op_name in ("PreOperations", "PostOperations"):
        for op in kids(g, op_name):
            # authored form: FlgNet directly; real exports: <PermanentOperation ProgrammingLanguage><FlgNet>
            fns = [(f, None) for f in kids(op, "FlgNet")] + \
                  [(f, w.attrib.get("ProgrammingLanguage")) for w in kids(op, "PermanentOperation") for f in kids(w, "FlgNet")]
            for i, (fn, lang) in enumerate(fns):
                sub(fn, "operation", "%s %d" % ("pre-operation" if op_name.startswith("Pre") else "post-operation", i + 1), lang)
    seqs = kids(g, "Sequence") + [x for ss in kids(g, "Sequences") for x in kids(ss, "Sequence")]
    if not seqs:
        chart.gap("no <Sequence> in the GRAPH source")
    for si, seq in enumerate(seqs):
        pre = "s%d." % (si + 1) if len(seqs) > 1 else ""
        for st in kids(kid(seq, "Steps"), "Step"):
            a = st.attrib
            sid = pre + "S%s" % a.get("Number")
            params = dict((k, v) for k, v in a.items() if k not in ("Number", "Name", "Init"))
            s = chart.node(sid, "step", name=a.get("Name") or "Step%s" % a.get("Number"), number=a.get("Number"),
                           initial=a.get("Init") == "true", params=params)
            chart.pin(s, "in", "in")
            chart.pin(s, "out", "out")
            for k, act in enumerate(kids(kid(st, "Actions"), "Action")):
                q = act.attrib.get("Qualifier") or text_of(kid(act, "Qualifier"))
                probs = []
                body = flg_text(act, probs).strip()
                for pr in probs:
                    chart.gap("action %d of step %s: %s is not read exactly" % (k + 1, s["name"], pr))
                an = chart.node("%s.A%d" % (sid, k + 1), "action", qualifier=q, body=body or None, step=s["name"],
                                event=act.attrib.get("Event") or None)
                chart.pin(an, "in", "in")
                chart.pin(s, "action", "out", derived=True)
                chart.wire(sid, "action", an["id"], "in")
            for part in ("Interlocks", "Supervisions"):
                fns = [(f, None) for h in kids(st, part) for f in kids(h, "FlgNet")] + \
                      [(f, w.attrib.get("ProgrammingLanguage")) for h in kids(st, part) for w in kids(h, part[:-1])
                       for f in kids(w, "FlgNet")]
                for fn, lang in fns:
                    s.setdefault(part.lower(), []).append(sub(fn, "condition", "%s of step %s" % (part[:-1].lower(), s["name"]), lang))
            # the message TIA shows when a supervision trips: part of the step, so a changed text is a change
            alarms = ["%s: %s" % (t.attrib.get("Lang") or "?", " ".join((t.text or "").split()))
                      for h in kids(st, "Supervisions") for w in kids(h, "Supervision")
                      for at in kids(w, "AlarmText") for t in kids(at, "MultiLanguageText")]
            if alarms:
                s["params"] = dict(s.get("params") or {}, **{"supervision alarm text": " | ".join(alarms)})
        for tr in kids(kid(seq, "Transitions"), "Transition"):
            a = tr.attrib
            tid = pre + "T%s" % a.get("Number")
            t = chart.node(tid, "transition", name=a.get("Name") or "Trans%s" % a.get("Number"), number=a.get("Number"))
            chart.pin(t, "in", "in")
            chart.pin(t, "out", "out")
            fns = kids(tr, "FlgNet")
            if fns:
                t["condition_ref"] = sub(fns[0], "condition", "condition of transition %s" % t["name"],
                                         a.get("ProgrammingLanguage"))
            elif a.get("IsMissing") != "true":
                chart.gap("transition %s has no condition network in the export" % t["name"])
        for br in kids(kid(seq, "Branches"), "Branch"):
            a = br.attrib
            typ = a.get("Type") or ""
            b = chart.node(pre + "B%s" % a.get("Number"), "branch",
                           branch="simultaneous" if "sim" in typ.lower() else "selection" if "alt" in typ.lower() else None,
                           flow="diverge" if "begin" in typ.lower() else "converge" if "end" in typ.lower() else None,
                           cardinality=a.get("Cardinality"), type=typ)
            if b.get("branch") is None or b.get("flow") is None:
                chart.gap("branch %s has type %r, which is not read" % (a.get("Number"), typ))
        for c in kids(kid(seq, "Connections"), "Connection"):
            nf, nt = kid(c, "NodeFrom"), kid(c, "NodeTo")
            link = text_of(kid(c, "LinkType")) or ""
            if link.lower() not in ("direct", "jump", ""):
                chart.gap("a connection has link type %r, which is not read; it is left out" % link[:30])
                continue
            ends = []
            for side, holder in (("from", nf), ("to", nt)):
                ref = kids(holder)[0] if kids(holder) else None
                if len(kids(holder)) > 1:
                    chart.gap("a connection end holds %d elements; only the first (<%s>) is read" % (len(kids(holder)), lname(ref)))
                if ref is None:
                    ends.append(None)
                    continue
                rn, ra = lname(ref), ref.attrib
                if rn == "EndConnection":
                    ends.append(("end", None))
                    continue
                prefix = {"StepRef": "S", "TransitionRef": "T", "BranchRef": "B"}.get(rn)
                if prefix is None:
                    ends.append(None)
                    chart.gap("connection end <%s> is not read" % rn)
                    continue
                nid = pre + prefix + (ra.get("Number") or "")
                if prefix == "B":
                    leg = ra.get("Out") if side == "from" else ra.get("In")
                    node = chart.by_id.get(nid)
                    if leg is not None and to_int(leg) is None:
                        ends.append(None)
                        chart.gap("branch %s has a leg number %r that is not a number" % (ra.get("Number"), str(leg)[:20]))
                        continue
                    if node is not None and leg is not None:
                        pin = "leg%d" % (to_int(leg) + 1)
                        chart.pin(node, pin, "out" if side == "from" else "in", derived=True)
                    else:
                        pin = "out" if side == "from" else "in"
                        if node is not None:
                            chart.pin(node, pin, "out" if side == "from" else "in", derived=True)
                    ends.append((nid, pin))
                else:
                    ends.append((nid, "out" if side == "from" else "in"))
            if None in ends or ends[0][0] == "end":
                if None in ends:
                    chart.gap("a connection with an end that is not read is left out")
                continue
            if ends[1][0] == "end":
                n_ = chart.by_id.get(ends[0][0])
                if n_ is not None:
                    n_["sequence_end"] = True
                continue
            chart.wire(ends[0][0], ends[0][1], ends[1][0], ends[1][1], jump=link.lower() == "jump")
    nets[0] = chart.done()
    return nets


# --------------------------------------------------------------------------
# PLCopen XML (LD, FBD, SFC) and the CODESYS CFC body
# --------------------------------------------------------------------------

_PO_META = ("position", "addData", "documentation")
PO_CHILDREN = {
    "inVariable": _PO_META + ("connectionPointOut", "expression"),
    "outVariable": _PO_META + ("connectionPointIn", "expression"),
    "inOutVariable": _PO_META + ("connectionPointIn", "connectionPointOut", "expression"),
    "block": _PO_META + ("inputVariables", "inOutVariables", "outputVariables"),
    "contact": _PO_META + ("connectionPointIn", "connectionPointOut", "variable"),
    "coil": _PO_META + ("connectionPointIn", "connectionPointOut", "variable"),
    "leftPowerRail": _PO_META + ("connectionPointOut",),
    "rightPowerRail": _PO_META + ("connectionPointIn",),
    "connector": _PO_META + ("connectionPointIn",),
    "continuation": _PO_META + ("connectionPointOut",),
    "label": _PO_META, "jump": _PO_META + ("connectionPointIn",), "return": _PO_META + ("connectionPointIn",),
    "comment": _PO_META + ("content",),
    "step": _PO_META + ("connectionPointIn", "connectionPointOut", "connectionPointOutAction"),
    "macroStep": _PO_META + ("connectionPointIn", "connectionPointOut", "connectionPointOutAction", "body"),
    "transition": _PO_META + ("connectionPointIn", "connectionPointOut", "condition"),
    "selectionDivergence": _PO_META + ("connectionPointIn", "connectionPointOut"),
    "selectionConvergence": _PO_META + ("connectionPointIn", "connectionPointOut"),
    "simultaneousDivergence": _PO_META + ("connectionPointIn", "connectionPointOut"),
    "simultaneousConvergence": _PO_META + ("connectionPointIn", "connectionPointOut"),
    "jumpStep": _PO_META + ("connectionPointIn",),
    "actionBlock": _PO_META + ("connectionPointIn", "action"),
}
PO_SCHEMA = dict(PO_CHILDREN)
PO_SCHEMA.update({
    "addData": FREE, "documentation": FREE, "content": FREE, "body": FREE,  # a macro step body is read as its own network
    "connectionPointIn": ("relPosition", "connection", "addData"), "connection": ("position", "addData"),
    "connectionPointOut": ("relPosition", "addData"), "connectionPointOutAction": ("relPosition", "addData"),
    "inputVariables": ("variable",), "inOutVariables": ("variable",), "outputVariables": ("variable",),
    "variable": ("connectionPointIn", "connectionPointOut", "documentation", "addData"),
    "contact>variable": (), "coil>variable": (),
    "condition": ("reference", "inline", "connectionPointIn", "documentation", "addData"),
    "inline": ("ST", "IL", "FBD", "LD", "SFC", "xhtml", "documentation", "addData"),
    "ST": FREE, "IL": FREE, "FBD": FREE, "LD": FREE, "SFC": FREE, "xhtml": FREE,  # a body in another language is a gap of its own
    "action": ("relPosition", "reference", "inline", "connectionPointOut", "documentation", "addData"),
})
# elements that run in a body's execution order (the ones an executionOrderId must cover to define it)
EXECUTABLE = ("block", "out_var", "inout_var", "coil", "jump", "return")


def po_rel(cp):
    """A connection point's relPosition (offset from its element's position), or None."""
    r = kid(cp, "relPosition") if cp is not None else None
    return pos_of(r.attrib.get("x"), r.attrib.get("y")) if r is not None else None


def po_points(conn):
    pts = [pos_of(p.attrib.get("x"), p.attrib.get("y")) for p in kids(conn, "position")]
    return [p for p in pts if p]


def po_text(el):
    """Text of an inline body / condition when it is ST (or bare text); None for any other language."""
    if el is None:
        return None
    langs = kids(el)
    if not langs:
        return text_of(el)
    if len(langs) == 1 and lname(langs[0]) in ("ST", "xhtml"):
        return text_of(langs[0])
    return None


def po_lang(el):
    return ", ".join(lname(c) for c in kids(el)) or "?"


def plcopen_graph(body, language, number=1, extra=None, depth=0):
    """A PLCopen body (FBD, LD, SFC, or a CFC element) as one network. Wires come from each
    connectionPointIn's <connection refLocalId formalParameter>. A macro step's own body (a nested SFC) is read
    as a network of its own, appended to `extra` and numbered "<number>.<k>"."""
    net = Net(number, "chart" if language == "SFC" else "body", language, coords=True)
    net.source(body)
    extra = extra if extra is not None else []
    ins = []   # (consumer id, pin, connectionPointIn element)
    outs_named = {}
    for el in kids(body):
        n, a = lname(el), el.attrib
        lid = a.get("localId")
        if n in ("addData", "documentation"):
            continue
        if lid is None:
            net.gap("<%s> without a localId is left out" % n)
            continue
        if n in PO_CHILDREN:
            net.tree(el, PO_SCHEMA, "<%s> %s" % (n, lid))
        p = net.pos(path_attr(el, "position", "x"), path_attr(el, "position", "y"), "<%s> %s" % (n, lid))
        size = [num(a.get("width")), num(a.get("height"))] if num(a.get("width")) and num(a.get("height")) else None
        order = to_int(a.get("executionOrderId"))
        common = dict(pos=p, size=size, order=order)
        if n in ("inVariable", "outVariable", "inOutVariable"):
            kind = {"inVariable": "in_var", "outVariable": "out_var", "inOutVariable": "inout_var"}[n]
            expr = text_of(kid(el, "expression"))
            if kind == "inout_var":
                # negatedIn applies to the value written, negatedOut to the value read out
                x = net.node(lid, kind, expr=expr, negated_in=a.get("negatedIn") == "true",
                             negated_out=a.get("negatedOut") == "true",
                             edge=a.get("edge") if a.get("edge") not in (None, "none") else None, **common)
            else:
                x = net.node(lid, kind, expr=expr, literal=kind == "in_var" and is_literal(expr),
                             negated=a.get("negated") == "true" or a.get("negatedOut") == "true" or a.get("negatedIn") == "true",
                             edge=a.get("edge") if a.get("edge") not in (None, "none") else None, **common)
            if kind != "in_var":
                net.pin(x, "in", "in")
                ins.append((lid, "in", kid(el, "connectionPointIn")))
            if kind != "out_var":
                net.pin(x, "out", "out")
        elif n == "block":
            x = net.node(lid, "block", type=a.get("typeName"), instance=a.get("instanceName"), **common)
            for sec, direction in (("inputVariables", "in"), ("inOutVariables", "inout"), ("outputVariables", "out")):
                for v in kids(kid(el, sec), "variable"):
                    fp = v.attrib.get("formalParameter")
                    edge = v.attrib.get("edge") if v.attrib.get("edge") not in (None, "none") else None
                    cp = kid(v, "connectionPointOut" if direction == "out" else "connectionPointIn")
                    net.pin(x, fp, direction, negated=v.attrib.get("negated") == "true", edge=edge, rel=po_rel(cp))
                    if direction in ("in", "inout"):
                        ins.append((lid, fp, kid(v, "connectionPointIn")))
            outs_named[lid] = [pp["name"] for pp in x.get("pins", []) if pp["dir"] in ("out", "inout")]
        elif n in ("contact", "coil"):
            x = net.node(lid, n, operand=text_of(kid(el, "variable")), negated=a.get("negated") == "true",
                         edge=a.get("edge") if a.get("edge") not in (None, "none") else None,
                         storage=a.get("storage") if a.get("storage") not in (None, "none") else None, **common)
            net.pin(x, "in", "in", rel=po_rel(kid(el, "connectionPointIn")))
            net.pin(x, "out", "out", rel=po_rel(kid(el, "connectionPointOut")))
            ins.append((lid, "in", kid(el, "connectionPointIn")))
        elif n == "leftPowerRail":
            x = net.node(lid, "left_rail", **common)
            # OpenPLC Editor and Beremiz give a rail one unnamed connection point per rung: all are the pin "out"
            cps = kids(el, "connectionPointOut")
            names = list(dict.fromkeys(c.attrib.get("formalParameter") or "out" for c in cps)) or ["out"]
            for nm in names:
                first = next((c for c in cps if (c.attrib.get("formalParameter") or "out") == nm), None)
                net.pin(x, nm, "out", rel=po_rel(first))
            outs_named[lid] = names
        elif n == "rightPowerRail":
            x = net.node(lid, "right_rail", **common)
            net.pin(x, "in", "in")
            for cp in kids(el, "connectionPointIn"):
                ins.append((lid, "in", cp))
        elif n in ("connector", "continuation"):
            x = net.node(lid, n, name=a.get("name"), **common)
            if n == "connector":
                net.pin(x, "in", "in")
                ins.append((lid, "in", kid(el, "connectionPointIn")))
            else:
                net.pin(x, "out", "out")
        elif n == "label":
            net.node(lid, "label", name=a.get("label"), **common)
        elif n == "jump":
            x = net.node(lid, "jump", target=a.get("label"), **common)
            net.pin(x, "in", "in")
            ins.append((lid, "in", kid(el, "connectionPointIn")))
        elif n == "return":
            x = net.node(lid, "return", **common)
            net.pin(x, "in", "in")
            ins.append((lid, "in", kid(el, "connectionPointIn")))
        elif n == "comment":
            net.node(lid, "comment", text=text_of(kid(el, "content")), **common)
        elif n in ("step", "macroStep"):
            x = net.node(lid, "step" if n == "step" else "macro_step", name=a.get("name"),
                         initial=a.get("initialStep") == "true", **common)
            net.pin(x, "in", "in")
            net.pin(x, "out", "out")
            if kid(el, "connectionPointOutAction") is not None:
                net.pin(x, "action", "out")
            for cp in kids(el, "connectionPointIn"):
                ins.append((lid, "in", cp))
            mb = kid(el, "body")
            if mb is not None:
                inner = kids(mb)
                if len(inner) == 1 and lname(inner[0]) == "SFC" and depth < 8:
                    sub_no = "%s.%d" % (number, len(extra) + 1)
                    extra.append(None)  # reserve the number before nested macro steps take theirs
                    k = len(extra) - 1
                    sub = plcopen_graph(inner[0], "SFC", sub_no, extra, depth + 1)
                    sub["title"] = "body of macro step %s" % a.get("name")
                    extra[k] = sub
                    x["body_ref"] = sub_no
                else:
                    net.gap("macro step %s has a body in %s, which is not read" % (a.get("name"), po_lang(mb)))
        elif n == "transition":
            cond = kid(el, "condition")
            x = net.node(lid, "transition", priority=a.get("priority"), **common)
            net.pin(x, "in", "in")
            net.pin(x, "out", "out")
            ins.append((lid, "in", kid(el, "connectionPointIn")))
            if cond is not None:
                if cond.attrib.get("negated") == "true":
                    x["condition_negated"] = True
                ref, inline, cpi = kid(cond, "reference"), kid(cond, "inline"), kid(cond, "connectionPointIn")
                if ref is not None:
                    x["condition_ref"] = ref.attrib.get("name")
                elif inline is not None:
                    if inline.attrib.get("name"):
                        x["name"] = inline.attrib.get("name")
                    txt = po_text(inline)
                    if txt is None:
                        net.gap("transition %s has an inline condition in %s, which is not read" % (lid, po_lang(inline)))
                        x["condition_unread"] = True
                    else:
                        x["condition"] = txt
                elif cpi is not None:
                    net.pin(x, "condition", "in")
                    ins.append((lid, "condition", cpi))
                else:
                    net.gap("transition %s has a condition form that is not read" % lid)
                    x["condition_unread"] = True
        elif n in ("selectionDivergence", "selectionConvergence", "simultaneousDivergence", "simultaneousConvergence"):
            div = n.endswith("Divergence")
            x = net.node(lid, "branch", branch="selection" if n.startswith("selection") else "simultaneous",
                         flow="diverge" if div else "converge", **common)
            if div:
                net.pin(x, "in", "in")
                ins.append((lid, "in", kid(el, "connectionPointIn")))
                names = []
                for i, c in enumerate(kids(el, "connectionPointOut")):
                    nm = c.attrib.get("formalParameter") or "leg%d" % (i + 1)
                    names.append(nm)
                    net.pin(x, nm, "out")
                outs_named[lid] = names
            else:
                net.pin(x, "out", "out")
                for i, c in enumerate(kids(el, "connectionPointIn")):
                    net.pin(x, "leg%d" % (i + 1), "in")
                    ins.append((lid, "leg%d" % (i + 1), c))
        elif n == "jumpStep":
            x = net.node(lid, "jump_step", target=a.get("targetName"), **common)
            net.pin(x, "in", "in")
            ins.append((lid, "in", kid(el, "connectionPointIn")))
        elif n == "actionBlock":
            acts = []
            for act in kids(el, "action"):
                ref, inline = kid(act, "reference"), kid(act, "inline")
                if inline is not None and po_text(inline) is None:
                    net.gap("an action of action block %s has an inline body in %s, which is not read" % (lid, po_lang(inline)))
                acts.append(dict((k, v) for k, v in (
                    ("localId", act.attrib.get("localId")), ("qualifier", act.attrib.get("qualifier")),
                    ("duration", act.attrib.get("duration")), ("indicator", act.attrib.get("indicator")),
                    ("name", ref.attrib.get("name") if ref is not None else None),
                    ("body", po_text(inline) if inline is not None else None)) if v))
            x = net.node(lid, "action_block", actions=acts, **common)
            net.pin(x, "in", "in")
            ins.append((lid, "in", kid(el, "connectionPointIn")))
        else:
            net.gap("element <%s> (localId %s) is not read" % (n, lid))
    for lid, pin, cp in ins:
        for c in kids(cp, "connection"):
            ref = c.attrib.get("refLocalId")
            src = net.by_id.get(ref)
            if src is None:
                net.gap("a connection into %s.%s refers to localId %s, which is not in the body; it is left out" % (lid, pin, ref))
                continue
            spin = c.attrib.get("formalParameter")
            if not spin:
                consumer = net.by_id.get(lid)
                if src["kind"] in ("step", "macro_step") and consumer is not None and consumer["kind"] == "action_block":
                    spin = "action"
                elif src["kind"] in ("block", "left_rail") or (src["kind"] == "branch" and src.get("flow") == "diverge"):
                    named = outs_named.get(ref, [])
                    # a left rail whose connection points all carry the same name (OpenPLC and Beremiz write
                    # formalParameter="" on each) has one output pin: any connection to it is that pin
                    if len(named) == 1 or (src["kind"] == "left_rail" and named and len(set(named)) == 1):
                        spin = named[0]
                    else:
                        net.gap("a connection into %s.%s names no output pin of %s (%s has %d); it is left out"
                                % (lid, pin, ref, src["kind"], len(named)))
                        continue
                else:
                    spin = "out"
            net.pin(src, spin, "out", derived=True)
            net.wire(ref, spin, lid, pin, points=po_points(c))
    net.d["ids"] = "export"   # localIds, as the export stores them
    net.d["order"] = order_status(net.d["nodes"])
    if net.d["order"] is None:
        del net.d["order"]
    return net.done()


def order_status(nodes):
    """"export" only when the export fully defines the execution order: every executable element carries an
    executionOrderId, the ids are distinct and not all zero (Beremiz writes 0 everywhere). "partial" when
    some do. None when none do."""
    ex = [n for n in nodes if n["kind"] in EXECUTABLE]
    have = [n.get("order") for n in ex if n.get("order") is not None]
    if not have:
        return None
    if len(have) == len(ex) and len(set(have)) == len(have) and (any(have) or len(have) == 1):
        return "export"
    return "partial"


def path_attr(el, child, attr):
    c = kid(el, child)
    return c.attrib.get(attr) if c is not None else None


# --------------------------------------------------------------------------
# TwinCAT native graphical implementations
# --------------------------------------------------------------------------

TWINCAT_NAMES = {"NWL": "LD/FBD/IL network", "SFC": "SFC", "CFC": "CFC", "UML": "UML"}


def twincat_gap(language):
    what = {"SFC": "no steps, transitions between steps, branches or action qualifiers are read from the chart "
                   "(step actions and transitions kept as their own objects are read separately when written in ST)",
            "CFC": "no boxes, inputs, outputs or connections are read from it",
            "UML": "nothing in the diagram is read"}.get(language, "no contacts, coils, boxes or wires are read from it")
    return ("TwinCAT stores this %s implementation as a serialized object archive (XmlArchive) whose element "
            "meaning is not published; %s, so reads and writes in it are missing from this analysis. Export the "
            "POU as PLCopen XML from TwinCAT to get its graph." % (TWINCAT_NAMES.get(language, language), what))


# --------------------------------------------------------------------------
# Text and references
# --------------------------------------------------------------------------

BOOL_GATES = {"AND": "AND", "OR": "OR", "XOR": "XOR", "A": "AND", "O": "OR", "X": "XOR"}
ST_WORDS = {"AND", "OR", "XOR", "NOT", "MOD", "TRUE", "FALSE", "IF", "THEN", "ELSE", "ELSIF", "END_IF", "AND_THEN",
            "OR_ELSE", "CASE", "OF", "END_CASE"}
IDENT_RE = re.compile(r'"[^"]+"(?:\.[A-Za-z_]\w*)*|#?[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*(?:\[[^\]]*\])?')


CONDITION_COMMENT_RE = linear_re.SpanRegex(r"//.*$|<<paren>>", re.S | re.M, paren=linear_re.PAREN_COMMENT)


def condition_reads(text):
    """Identifiers read by a transition condition (an expression: everything in it is read)."""
    text = CONDITION_COMMENT_RE.sub(" ", text or "")
    text = re.sub(r"'[^']*'", " ", text)
    text = re.sub(r"\b(?:L?T|L?TIME|TOD|DT|D|DATE|S5T)#\S+", " ", text, flags=re.I)
    out = []
    for m in IDENT_RE.finditer(text):
        w = m.group(0)
        if w.upper() in ST_WORDS or re.match(r"^\d", w):
            continue
        if text[m.end():m.end() + 1] == "(":
            continue  # a function name
        if w not in out:
            out.append(w)
    return out


MAX_EXPR = 4000      # longer input expressions are named, not spelled out (see Describer.inp)
MAX_DEPTH = 250      # nesting beyond this is named, not spelled out


def anon_names(net):
    """Stable names for blocks without an instance (functions such as LT or ADD): TYPE#k, k counted per type in
    execution or data-flow order. The export's own ids are renumbered on save, so they are never used in text."""
    out, cnt = {}, {}
    for n in ordered(net):
        if n["kind"] == "block" and not n.get("instance"):
            t = n.get("type") or "?"
            cnt[t] = cnt.get(t, 0) + 1
            out[n["id"]] = "%s#%d" % (t, cnt[t])
    return out


def edge_of(e, edge):
    return "%s(%s)" % ("R_EDGE" if edge == "rising" else "F_EDGE", e) if edge else e


def pin_attr(n, pin, attr):
    return next((p.get(attr) for p in n.get("pins", []) if p["name"] == pin), None)


class Describer(object):
    """Exact text of a network: one statement per sink. Sources are rendered as expressions; power flow in
    ladder follows IEC 61131-3 left-to-right semantics (a node's input is the OR of the wires into it).
    Connectors (L5X OCon/ICon, PLCopen connector/continuation) are resolved by name across the routine.

    Each input is computed once (memoized) in data-flow order, parallel ladder legs that share their input are
    factored (P AND (a OR b), not (P AND a) OR (P AND b)), and an expression longer than MAX_EXPR is named
    instead of spelled out, so the text stays linear in the size of the network."""

    def __init__(self, nets, st=False):
        self.nets = nets
        self.st = st   # ST draft mode: functions inlined as calls, statements end with ";"
        self.idx = {}
        self.memo = {}
        self.names = {}
        self.truncated = []
        self.connectors = {}
        for net in nets:
            for n in net.get("nodes", []):
                if n["kind"] == "connector" and n.get("name"):
                    self.connectors.setdefault(n["name"], []).append((net, n))

    def index(self, net):
        key = id(net)
        if key not in self.idx:
            into = {}
            for w in net.get("wires", []):
                into.setdefault((w["to"][0], w["to"][1]), []).append(w)
            self.idx[key] = (dict((n["id"], n) for n in net.get("nodes", [])), into)
        return self.idx[key]

    def name(self, net, n):
        if n.get("instance"):
            return n["instance"]
        key = id(net)
        if key not in self.names:
            self.names[key] = anon_names(net)
        return self.names[key].get(n["id"]) or "%s#?" % (n.get("type") or "?")

    def warm(self, net):
        """Fill the memo in data-flow order, so no expression is built by deep recursion."""
        by_id, into = self.index(net)
        pins = {}
        for (nid, pin) in into:
            pins.setdefault(nid, []).append(pin)
        for n in ordered(net):
            for pin in pins.get(n["id"], []):
                self.inp(net, n, pin)

    def contact_value(self, n):
        v = edge_of(n.get("operand") or "?", n.get("edge"))
        return "NOT " + v if n.get("negated") else v

    def ref(self, net, nid, pin, stack):
        by_id, into = self.index(net)
        n = by_id[nid]
        k = n["kind"]
        if k == "left_rail":
            return "TRUE"
        if k == "in_var":
            e = edge_of(n.get("expr") or "?", n.get("edge"))
            return ("NOT " + paren(e)) if n.get("negated") else e
        if k == "inout_var":
            e = n.get("expr") or "?"
            return ("NOT " + paren(e)) if n.get("negated_out") else e
        if k == "out_var":
            return n.get("expr") or "?"   # an output variable read back (its value as last written)
        if k == "continuation":
            srcs = []
            for cn, c in self.connectors.get(n.get("name"), []):
                s = self.inp(cn, c, "in", stack)
                if s:
                    srcs.append(s)
            if not srcs:
                return "<connector %s not found>" % n.get("name")
            return srcs[0] if len(srcs) == 1 else "(" + " OR ".join(srcs) + ")"
        if k == "contact":
            return conj(self.inp(net, n, "in", stack), self.contact_value(n))
        if k == "coil":
            return self.inp(net, n, "in", stack) or "<unconnected>"
        if k == "block" and "pos" not in n and (n.get("type") or "").upper() in RLL_CONTROL and pin == "out":
            # a Logix rung: AFI makes the rung condition false; every other control-flow instruction (NOP, LBL,
            # JSR, JMP, MCR, ...) acts on the scan or on what runs and passes the rung condition on unchanged
            if n["type"].upper() == "AFI":
                return "FALSE"
            return self.inp(net, n, "in", stack) or "TRUE"
        if k == "block":
            neg_out = pin_attr(n, pin, "negated")
            gate = gate_of(n)
            if gate:
                args = [self.inp(net, n, p["name"], stack) for p in n.get("pins", [])
                        if p["dir"] in ("in", "?") and into.get((n["id"], p["name"]))]
                e = "(" + (" %s " % gate).join(a for a in args if a) + ")"
            elif self.st and not n.get("instance"):
                args = [self.inp(net, n, p["name"], stack) or "?" for p in n.get("pins", []) if p["dir"] in ("in", "?")]
                e = "%s(%s)" % (n.get("type") or "?", ", ".join(args))
            else:
                e = "%s.%s" % (self.name(net, n), pin_label(pin))
            return ("NOT " + paren(e)) if neg_out else e
        return "<%s %s>" % (k, nid)

    def pin_ref(self, net, n, pin):
        """Which pin a cut expression feeds, e.g. "pin in of contact Stop" or "pin IN1 of block TON_1"."""
        if n["kind"] == "block":
            return "pin %s of block %s" % (pin, self.name(net, n))
        return "pin %s of %s %s" % (pin, n["kind"].replace("_", " "), ref_short(n, pin))

    def inp(self, net, n, pin, stack=None):
        key = (id(net), n["id"], pin)
        if key in self.memo:
            return self.memo[key]
        stack = stack if stack is not None else []
        by_id, into = self.index(net)
        ws = into.get((n["id"], pin), [])
        if not ws:
            return None
        if len(stack) > MAX_DEPTH:
            self.truncated.append("%s.%s" % (n.get("operand") or n.get("expr") or n["id"], pin))
            return "<the expression feeding %s: nested more than %d levels deep, not shown>" % (
                self.pin_ref(net, n, pin), MAX_DEPTH)
        stack.append(key)
        try:
            e = self.combine(net, ws, stack)
        finally:
            stack.pop()
        e = edge_of(e, pin_attr(n, pin, "edge"))
        if pin_attr(n, pin, "negated"):
            e = "NOT " + paren(e)
        if len(e) > MAX_EXPR:
            self.truncated.append("%s.%s" % (n.get("operand") or n.get("expr") or n["id"], pin))
            e = "<the expression feeding %s: %d characters, not shown in full; it starts `%s`, ends `%s`, digest %s>" % (
                self.pin_ref(net, n, pin), len(e), e[:60], e[-60:], hashlib.sha1(e.encode("utf-8")).hexdigest()[:10])
        self.memo[key] = e
        return e

    def combine(self, net, ws, stack):
        """The value carried by the wires into one pin: one source, or the OR of several."""
        by_id, into = self.index(net)
        parts = []
        srcs = [by_id[w["from"][0]] for w in ws]
        # parallel ladder legs of one contact each, all fed from the same place: P AND (a OR b OR ...)
        if len(ws) > 1 and all(s["kind"] == "contact" for s in srcs):
            feeds = [sorted((w2["from"][0], w2["from"][1]) for w2 in into.get((s["id"], "in"), [])) for s in srcs]
            if all(f == feeds[0] for f in feeds) and not any(w.get("feedback") for w in ws) and \
                    not any(k[0] == id(net) and k[1] == s["id"] for k in stack for s in srcs):
                common = self.inp(net, srcs[0], "in", stack)
                return conj(common, "(" + " OR ".join(self.contact_value(s) for s in srcs) + ")")
        for w in ws:
            src = by_id[w["from"][0]]
            if w.get("feedback") or any(k[0] == id(net) and k[1] == w["from"][0] for k in stack):
                parts.append("%s (previous scan)" % ref_short(src, w["from"][1], self.name(net, src) if src["kind"] == "block" else None))
                continue
            parts.append(self.ref(net, w["from"][0], w["from"][1], stack))
        return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"

    def first_input(self, net, n, pins=("in", "en")):
        by_id, into = self.index(net)
        for p in pins:
            if into.get((n["id"], p)):
                return self.inp(net, n, p)
        return None

    def statements(self, net):
        by_id, into = self.index(net)
        self.warm(net)
        out = []
        for n in ordered(net):
            k = n["kind"]
            if k == "coil":
                e = self.inp(net, n, "in") or "<unconnected>"
                tgt = n.get("operand") or "?"
                e = edge_of(e, n.get("edge"))
                if n.get("storage") in ("set", "reset"):
                    out.append((n, "IF %s THEN %s := %s; END_IF" % (e, tgt, "TRUE" if n["storage"] == "set" else "FALSE")))
                else:
                    out.append((n, "%s := %s" % (tgt, ("NOT " + paren(e)) if n.get("negated") else e)))
            elif k in ("out_var", "inout_var") and into.get((n["id"], "in")):
                e = self.inp(net, n, "in")
                neg = n.get("negated") if k == "out_var" else n.get("negated_in")
                out.append((n, "%s := %s" % (n.get("expr") or "?", ("NOT " + paren(e)) if neg else e)))
            elif k == "out_var":
                out.append((n, "%s := <unconnected>" % (n.get("expr") or "?")))
            elif k == "block" and not gate_of(n):
                args = []
                for p in n.get("pins", []):
                    if p["dir"] in ("in", "inout", "?") and into.get((n["id"], p["name"])):
                        args.append("%s := %s" % (p["name"], self.inp(net, n, p["name"])))
                for pk, pv in sorted((n.get("params") or {}).items()):
                    args.append("%s := %s" % (pk, pv))
                for tk, tv in sorted((n.get("template") or {}).items()):
                    args.append("<%s> %s" % (tk, tv))
                head = ((n.get("type") or "?") + " " + n["instance"]) if n.get("instance") else self.name(net, n)
                out.append((n, "%s(%s)%s" % (head, ", ".join(args), " [ENO not evaluated]" if n.get("disabled_eno") else "")))
            elif k == "connector":
                out.append((n, "connector %s := %s" % (n.get("name"), self.inp(net, n, "in") or "<unconnected>")))
            elif k == "result":
                out.append((n, "RESULT := %s" % (self.inp(net, n, "in") or "<unconnected>")))
            elif k == "jump":
                e = self.first_input(net, n) or "<unconnected>"
                out.append((n, "JMP %s IF %s" % (n.get("target") or "<label not given>", ("NOT " + paren(e)) if n.get("negated") else e)))
            elif k == "return":
                out.append((n, "RETURN IF %s" % (self.first_input(net, n) or "<unconnected>")))
            elif k == "label":
                out.append((n, "LABEL %s:" % n.get("name")))
            elif k == "comment" and n.get("text"):
                out.append((n, "(* %s *)" % " ".join(n["text"].split())))
        return out

    def chart(self, net):
        by_id, into = self.index(net)
        outof, back = {}, {}
        for w in net.get("wires", []):
            outof.setdefault(w["from"][0], []).append(w)
            back.setdefault(w["to"][0], []).append(w)

        def walk(nid, forward, seen, start):
            if nid in seen:
                return []
            seen.add(nid)
            n = by_id.get(nid)
            if n is None:
                return []
            if nid != start:
                if n["kind"] in ("step", "macro_step", "stop", "transition"):
                    return [n.get("name") or nid]
                if n["kind"] == "jump_step":
                    return ["%s (jump)" % n.get("target")]
                if n["kind"] in ("action", "action_block"):
                    return []
            res = []
            for w in (outof.get(nid, []) if forward else back.get(nid, [])):
                if w["from"][1] == "action":
                    continue
                nxt = w["to"][0] if forward else w["from"][0]
                for x in walk(nxt, forward, seen, start):
                    x = "%s (jump)" % x if w.get("jump") and not x.endswith("(jump)") else x
                    if x not in res:
                        res.append(x)
            return res
        lines = []
        for n in ordered(net):
            k = n["kind"]
            if k in ("step", "macro_step"):
                extra = ""
                lim = [(pk, (n.get("params") or {}).get(pk)) for pk in ("Preset", "LimitHigh", "LimitLow")]
                lim = [(pk, pv) for pk, pv in lim if pv]
                if lim and net.get("language") == "SFC":
                    extra = " [%s]" % ", ".join("%s := %s" % x for x in lim)
                if n.get("body_ref"):
                    extra += " (body: network %s)" % n["body_ref"]
                lines.append((n, "%s %s%s%s" % ("STEP" if k == "step" else "MACRO STEP", n.get("name"),
                                                " (initial)" if n.get("initial") else "", extra)))
                for w in outof.get(n["id"], []):
                    a = by_id.get(w["to"][0])
                    if w["from"][1] != "action" or a is None:
                        continue
                    acts = [a] if a["kind"] == "action" else a.get("actions", [])
                    for x in acts:
                        lines.append((a, Indented("  ", "ACTION %s %s%s%s" % (
                            x.get("qualifier") or "N", x.get("name") or "",
                            " " + x["duration"] if x.get("duration") else "",
                            (": " + " ".join(x["body"].split())) if x.get("body") else ""))))
            elif k == "transition":
                frm = walk(n["id"], False, set(), n["id"])
                to = walk(n["id"], True, set(), n["id"])
                if n.get("condition") is not None:
                    cond = " ".join(n["condition"].split())
                elif n.get("condition_ref") is not None:
                    cond = "<condition %s>" % n["condition_ref"]
                    for cn in self.nets:
                        if cn is not net and str(cn.get("number")) == str(n["condition_ref"]):
                            res = [x for x in cn.get("nodes", []) if x["kind"] == "result"]
                            if res:
                                self.warm(cn)
                                cond = "%s (network %s)" % (self.inp(cn, res[0], "in") or "<unconnected>", cn["number"])
                elif into.get((n["id"], "condition")):
                    cond = self.inp(net, n, "condition")
                elif n.get("condition_tag"):
                    cond = "%s (its BOOL tag, set elsewhere)" % n["condition_tag"]
                elif n.get("condition_unread"):
                    cond = "<condition not read from the export>"
                else:
                    cond = "<no condition>"
                if n.get("condition_negated"):
                    cond = "NOT " + paren(cond)
                pre = [w for w in back.get(n["id"], []) if w["to"][1] == "in"]
                post = outof.get(n["id"], [])
                frm_s, to_s = ", ".join(frm) or "?", ", ".join(to) or "?"
                for w in pre:
                    b = by_id.get(w["from"][0], {})
                    if b.get("kind") == "branch" and b.get("branch") == "simultaneous" and b.get("flow") == "converge":
                        frm_s = "all of (%s)" % frm_s
                    elif b.get("kind") == "branch" and b.get("branch") == "selection" and b.get("flow") == "diverge":
                        frm_s += " [alternative %s]" % w["from"][1]
                for w in post:
                    b = by_id.get(w["to"][0], {})
                    if b.get("kind") == "branch" and b.get("branch") == "simultaneous" and b.get("flow") == "diverge":
                        to_s = "all of (%s)" % to_s
                lines.append((n, "TRANSITION %s: %s -> %s WHEN %s" % (n.get("name") or transition_label(net, n), frm_s, to_s, cond)))
            elif k == "stop":
                lines.append((n, "STOP %s" % (n.get("name") or n["id"])))
        return lines


def transition_label(net, n):
    """A transition without a name: numbered by its place among the unnamed ones (not by the export's id)."""
    unnamed = [x["id"] for x in ordered(net) if x["kind"] == "transition" and not x.get("name")]
    return "#%d" % (unnamed.index(n["id"]) + 1) if n["id"] in unnamed else "?"


def gate_of(n):
    return BOOL_GATES.get((n.get("type") or "").upper()) if n["kind"] == "block" and not n.get("instance") else None


def ref_short(n, pin, name=None):
    if n["kind"] == "block":
        return "%s.%s" % (name or block_name(n), pin_label(pin))
    return n.get("operand") or n.get("expr") or n.get("name") or n["id"]


def block_name(n, names=None):
    if n.get("instance"):
        return n["instance"]
    if names and n["id"] in names:
        return names[n["id"]]
    return "%s#?" % (n.get("type") or "?")


def paren(e):
    return e if re.match(r"^[\w.#\"\[\]]+$", e or "") or (e.startswith("(") and e.endswith(")") and balanced(e[1:-1])) else "(%s)" % e


def balanced(e):
    d = 0
    for ch in e:
        d += ch == "("
        d -= ch == ")"
        if d < 0:
            return False
    return d == 0


def conj(a, b):
    if a is None:
        return "<unconnected> AND " + b
    if a == "TRUE":
        return b
    if a == "FALSE":
        return "FALSE"      # a rung made false (AFI) stays false whatever comes after
    return "%s AND %s" % (a, b)


def ordered(net):
    """Nodes in execution order when the export fully defines it (then by document order), otherwise in a
    data-flow order (sources before the nodes they feed, ties in document order)."""
    nodes = net.get("nodes", [])
    pos = dict((n["id"], i) for i, n in enumerate(nodes))
    if net.get("order") == "export" and net.get("language") != "RLL":
        return sorted(nodes, key=lambda n: (n.get("order") is None, n.get("order") or 0, pos[n["id"]]))
    deps = dict((n["id"], set()) for n in nodes)
    users = dict((n["id"], []) for n in nodes)
    for w in net.get("wires", []):
        a, b = w["from"][0], w["to"][0]
        if b in deps and a in deps and not w.get("feedback") and a != b and a not in deps[b]:
            deps[b].add(a)
            users[a].append(b)
    # Kahn's algorithm, always taking the ready node earliest in document order (a heap keeps it linear-ish)
    import heapq
    left = dict((k, len(v)) for k, v in deps.items())
    ready = [pos[k] for k, v in left.items() if v == 0]
    heapq.heapify(ready)
    out, done = [], set()
    while len(out) < len(nodes):
        if not ready:  # a cycle: break it at the first remaining element in document order
            x = min((pos[k] for k in deps if k not in done))
        else:
            x = heapq.heappop(ready)
        nid = nodes[x]["id"]
        if nid in done:
            continue
        done.add(nid)
        out.append(nodes[x])
        for u in users[nid]:
            left[u] -= 1
            if left[u] == 0 and u not in done:
                heapq.heappush(ready, pos[u])
    return out


ORDER_HEADER = {
    "export": "as exported (execution order defined by the export)",
    "partial": "data flow (the export numbers only some elements, or not distinctly, so it does not define an execution order)",
    None: "data flow (the export does not store an execution order)",
}


class Indented(str):
    """A statement line that Rungstone indents: PREFIX is its own indentation, REST the statement."""
    def __new__(cls, prefix, rest):
        o = str.__new__(cls, prefix + rest)
        o.prefix, o.rest = prefix, rest
        return o


def describe_rows(nets, net):
    """(rows, refs) for one network: rows are (Rungstone's own indentation, statement text), one per line of the
    text describe() gives."""
    d = Describer(nets)
    if net.get("kind") == "chart":
        lines = d.chart(net)
    else:
        lines = d.statements(net)
    header = []
    if net.get("kind") != "chart" and net.get("language") not in ("RLL",):
        header.append("(* order: %s *)" % ORDER_HEADER.get(net.get("order"), ORDER_HEADER[None]))
    footer = []
    if d.truncated:
        footer.append("(* not shown in full: %d input expression(s) too long or too deeply nested to spell out; "
                      "see the drawing *)" % len(set(d.truncated)))
    rows = [(x.prefix, x.rest) if isinstance(x, Indented) else ("", x) for x in header + [s for _, s in lines] + footer]
    return rows, refs_of(net)


def describe(nets, net):
    """(text, refs) for one network. refs: [{"tag", "access" (read|write|unknown), "instr", "via"}]."""
    rows, refs = describe_rows(nets, net)
    return "\n".join(p + t for p, t in rows), refs


def ld_networks(net):
    """{element id: network number} for a ladder (LD) body that holds several networks, as a PLCopen LD body does:
    a network is a connected group of elements and wires (a connector and the continuations of the same name join
    theirs), numbered from 1 in the export's document order of its first element. A comment belongs to the
    network of the element it is attached to, and to none when it is attached to nothing. {} for anything that
    is not an LD body."""
    if not net or net.get("language") != "LD" or net.get("kind") not in (None, "body"):
        return {}
    nodes = net.get("nodes", [])
    up = dict((n["id"], n["id"]) for n in nodes)

    def find(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i

    def join(i, j):
        if i in up and j in up:
            up[find(i)] = find(j)
    for w in net.get("wires", []):
        join(w["from"][0], w["to"][0])
    named = {}
    for n in nodes:
        if n["kind"] in ("connector", "continuation") and n.get("name"):
            named.setdefault(n["name"].lower(), []).append(n["id"])
    for ids in named.values():
        for i in ids[1:]:
            join(ids[0], i)
    out, num = {}, {}
    for n in nodes:
        if n["kind"] == "comment":
            continue
        r = find(n["id"])
        num.setdefault(r, len(num) + 1)
        out[n["id"]] = num[r]
    for n in nodes:
        if n["kind"] == "comment" and n.get("attached_to") in out:
            out[n["id"]] = out[n["attached_to"]]
    return out


def describe_lines(nets, net, with_node=False):
    """[(statement text, refs)] for one network: each statement with the references of the elements that feed
    it (its input cone up to the next block that is a statement of its own) and of the element itself.
    with_node: [(statement text, refs, id of the element the statement is about)]."""
    d = Describer(nets)
    lines = d.chart(net) if net.get("kind") == "chart" else d.statements(net)
    by_id = dict((n["id"], n) for n in net.get("nodes", []))
    into = {}
    for w in net.get("wires", []):
        into.setdefault(w["to"][0], []).append(w)
    names = anon_names(net)
    all_refs = refs_of(net, names)
    out = []
    for n, text in lines:
        if n["kind"] == "transition" or n["kind"] in ("step", "macro_step", "action", "action_block", "stop"):
            cone = [n["id"]]
            if n["kind"] == "transition":
                cone += cone_of(n["id"], into, by_id, "condition")
            sub = {"nodes": [by_id[x] for x in cone], "wires": [w for w in net.get("wires", []) if w["to"][0] in cone],
                   "language": net.get("language")}
            out.append((text, refs_of(sub, names) if n["kind"] != "step" else []) + ((n["id"],) if with_node else ()))
            continue
        cone = [n["id"]] + cone_of(n["id"], into, by_id)
        sub = {"nodes": [by_id[x] for x in cone], "language": net.get("language"),
               "wires": [w for w in net.get("wires", []) if w["to"][0] in cone or w["from"][0] in cone]}
        mine = [r for r in refs_of(sub, names) if r in all_refs]
        out.append((text, mine) + ((n["id"],) if with_node else ()))
    return out


def cone_of(nid, into, by_id, pin=None):
    seen, todo = [], [w["from"][0] for w in into.get(nid, []) if pin is None or w["to"][1] == pin]
    seen_set = set()
    while todo:
        x = todo.pop()
        if x in seen_set or x not in by_id:
            continue
        n = by_id[x]
        if n["kind"] == "block" and not gate_of(n):
            continue  # another statement: referenced as instance.PIN, its inputs belong to it
        seen_set.add(x)
        seen.append(x)
        todo += [w["from"][0] for w in into.get(x, [])]
    return seen


def refs_of(net, names=None):
    """Tag references of a network's elements. Instruction operands of ladder blocks are listed with access
    "unknown" (which operand an instruction writes depends on the instruction)."""
    names = names if names is not None else anon_names(net) if net.get("wires") is not None else {}
    by_id = dict((n["id"], n) for n in net.get("nodes", []))
    feeds = {}
    for w in net.get("wires", []):
        feeds.setdefault(w["from"][0], []).append(w)
    out = []
    seen = set()

    def add(tag, access, instr, via=None):
        if not tag:
            return
        r = {"tag": tag, "access": access}
        if instr:
            r["instr"] = instr
        if via:
            r["via"] = via
        key = tuple(sorted(r.items()))
        if key not in seen:
            seen.add(key)
            out.append(r)
    for n in net.get("nodes", []):
        k = n["kind"]
        if k == "contact":
            add(n.get("operand"), "read", "contact" + (" (negated)" if n.get("negated") else ""))
            for pv in (n.get("params") or {}).values():
                add(pv, "write", "edge memory")
        elif k == "coil":
            add(n.get("operand"), "write", "coil" + (" " + n["storage"] if n.get("storage") else ""))
            for pv in (n.get("params") or {}).values():
                add(pv, "write", "edge memory")
        elif k == "in_var" and not n.get("literal"):
            for w in feeds.get(n["id"], []) or [None]:
                tgt = by_id.get(w["to"][0]) if w else None
                is_block = tgt is not None and tgt["kind"] == "block"
                via = "%s.%s" % (block_name(tgt, names), w["to"][1]) if is_block else None
                add(n.get("expr"), "read", (tgt.get("type") if is_block else None), via)
                pin = [p for p in (tgt.get("pins") or []) if p.get("name") == w["to"][1]] if is_block else []
                if pin and pin[0].get("dir") == "inout":
                    add(n.get("expr"), "write", tgt.get("type"), via)  # an InOut parameter is read and written
        elif k == "out_var":
            srcs = [w for w in net.get("wires", []) if w["to"][0] == n["id"]]
            src = by_id.get(srcs[0]["from"][0]) if srcs else None
            via = "%s.%s" % (block_name(src, names), srcs[0]["from"][1]) if src is not None and src["kind"] == "block" else None
            add(n.get("expr"), "write", src.get("type") if src is not None and src["kind"] == "block" else None, via)
        elif k == "inout_var":
            add(n.get("expr"), "unknown", None)
        elif k == "block":
            if n.get("instance"):
                add(n["instance"], "write", n.get("type"))
            for pk, pv in sorted((n.get("params") or {}).items()):
                if n.get("element") in (None, "AddOnInstruction") and pv and not is_literal(pv) and pv != "?":
                    add(pv, "unknown", n.get("type"), "%s.%s" % (block_name(n, names), pk))
        if k == "action" and n.get("body") and net.get("language") == "GRAPH":
            ids = condition_reads(n["body"])
            if len(ids) == 1 and ids[0].strip("#\"") == re.sub(r"[\s#\"]", "", n["body"]).strip():
                add(ids[0], "write", "action %s" % (n.get("qualifier") or "N"), n.get("step"))
            else:
                for t in ids:
                    add(t, "unknown", "action %s" % (n.get("qualifier") or "N"), n.get("step"))
        if k == "transition" and n.get("condition"):
            for t in condition_reads(n["condition"]):
                add(t, "read", "transition condition", n.get("name"))
        if k == "transition" and n.get("condition_tag"):
            add(n["condition_tag"], "read", "transition (BOOL tag)", n.get("name"))
        if k in ("step", "macro_step"):
            for pk, pv in sorted((n.get("params") or {}).items()):
                if pk in ("Preset", "LimitHigh", "LimitLow"):
                    for t in condition_reads(pv):
                        add(t, "read", "step %s" % pk.lower(), n.get("name"))
        if k == "action" and n.get("duration") and not is_literal(n["duration"]):
            for t in condition_reads(n["duration"]):
                add(t, "read", "action preset", n.get("name"))
    return out


def st_draft(nets, net):
    """ST statements drafted from an FBD/CFC network in its execution order (instances called with formal
    arguments, functions inlined, outputs assigned). A draft for review, used by the CODESYS migration."""
    d = Describer(nets, st=True)
    out = []
    for n, stmt in d.statements(net):
        if n["kind"] == "block" and not n.get("instance"):
            continue
        if n["kind"] == "block":
            stmt = stmt.replace("%s %s(" % (n.get("type") or "?", n["instance"]), "%s(" % n["instance"], 1)
        if n["kind"] in ("comment", "label", "connector"):
            continue
        out.append(stmt.rstrip(";") + ";")
    return out


def network_text_and_refs(nets):
    """[(text, refs)] for a routine's networks, in order (connectors resolve across them)."""
    return [describe(nets, n) for n in nets]
