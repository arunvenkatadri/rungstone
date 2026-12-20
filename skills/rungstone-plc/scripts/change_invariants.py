"""
change_invariants.py - a safety net under the element-by-element comparison (graph_diff.py, and the rung page's
own marks): facts read straight from the two rung texts or network bodies by separate, simple code, checked
against what the comparison says. Within what it compares (below), a bug in the comparison gives an extra or
vague report rather than silence; outside it, it is no guarantee.

For a pair of Logix rungs (the rung text):
  (a) the rung text differs (whitespace aside) -> the rung is reported as changed, with at least one sentence;
  (b) the instructions differ as a multiset of (instruction, operands) -> each instruction one side holds more
      often than the other is named by an added, removed or changed sentence of its own on that side (one
      sentence per surplus instruction; a mark that another sentence put on it does not count);
  (c) the instructions both sides hold run in another order (text order is execution order in Logix) -> a
      sentence says that something moved or now runs in another order.
For a pair of other networks (PLCopen LD/FBD/SFC bodies and the like) the same with elements (every field but ids,
positions and sizes, block pins' negation and edges included; a pin or pin direction the reader made from a wire
is a fact of that wire, see pins_of), connections (between elements, by what they are; a comment's anchor too) and
the export's stored execution order. A network with a part that was not read: the export's own XML of it
(graph_model keeps its digest) is compared, and a difference is said ("could not read all of it").

Not compared here: a rung whose text is not in the bracketed form read here (only (a)), textual languages (the
line text diff covers them), and what a sentence says beyond the element it names.

Nothing here imports graph_model or graph_diff: the rung text is tokenised here, a network is read from its
nodes and wires as given, and the comparison's output is read only through its fields (elements, wires,
moved, drives, legs) and the element each sentence is about (per side).
"""

import re
from collections import Counter

UNEXPLAINED_RUNG = "this rung changed and Rungstone could not say exactly what: read the rung text"
UNEXPLAINED_NET = ("this %s changed and Rungstone could not say exactly what: compare it in the vendor software")


PARTLY_READ_NET = "this %s changed and Rungstone could not read all of it: review it in its own tool"


def unexplained_sentence(kind):
    return UNEXPLAINED_RUNG if (kind or "rung") == "rung" else UNEXPLAINED_NET % (kind or "network")


def partly_read_sentence(kind):
    return PARTLY_READ_NET % (kind or "network")


def source_changed(o, n):
    """For a network with a part that was not read (on either side): True when the export's own XML of it
    (canonical, positions and sizes aside; graph_model keeps its digest) differs, or when only one side has it."""
    if o is None or n is None:
        return False
    if not (o.get("gaps") or n.get("gaps")):
        return False
    return o.get("source_digest") != n.get("source_digest")


# --------------------------------------------------------------------------
# Rung text
# --------------------------------------------------------------------------

def squeeze(text):
    """Whitespace taken out where it means nothing: runs of it become one space, and a space next to anything
    but a letter, digit or underscore goes (A + B and A+B are the same text; A MOD B and AMODB are not). Text in
    quotes is kept as written."""
    out, k, text = [], 0, text or ""
    while k < len(text):
        ch = text[k]
        if ch in "'\"":
            j = text.find(ch, k + 1)
            j = len(text) - 1 if j < 0 else j
            out.append(text[k:j + 1])
            k = j + 1
            continue
        if ch.isspace():
            j = k
            while j < len(text) and text[j].isspace():
                j += 1
            prev = out[-1][-1:] if out else ""
            nxt = text[j:j + 1]
            if prev and nxt and (prev.isalnum() or prev == "_") and (nxt.isalnum() or nxt == "_"):
                out.append(" ")
            k = j
            continue
        out.append(ch)
        k += 1
    return "".join(out)


def instructions(text):
    """[(MNEMONIC, (operand, ...))] of a Logix rung text, in text order (the order Logix runs them), or None
    when the text is not in the bracketed form read here."""
    out, k, text = [], 0, text or ""
    depth = 0
    while k < len(text):
        ch = text[k]
        if ch.isspace() or ch in ",;":
            k += 1
            continue
        if ch == "[":
            depth += 1
            k += 1
            continue
        if ch == "]":
            depth -= 1
            if depth < 0:
                return None
            k += 1
            continue
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text[k:])
        if not m:
            return None
        mn = m.group(0).upper()
        k += len(m.group(0))
        while k < len(text) and text[k].isspace():
            k += 1
        if k >= len(text) or text[k] != "(":
            return None
        k += 1
        ops, cur, level = [], [], 0
        while True:
            if k >= len(text):
                return None
            ch = text[k]
            if ch in "'\"":
                j = text.find(ch, k + 1)
                if j < 0:
                    return None
                cur.append(text[k:j + 1])
                k = j + 1
                continue
            if ch in "([":
                level += 1
            elif ch in ")]":
                if level == 0:
                    if ch != ")":
                        return None
                    k += 1
                    break
                level -= 1
            elif ch == "," and level == 0:
                ops.append(squeeze("".join(cur)).strip())
                cur = []
                k += 1
                continue
            cur.append(ch)
            k += 1
        last = squeeze("".join(cur)).strip()
        if ops or last:
            ops.append(last)
        out.append((mn, tuple(ops)))
    return out if depth == 0 else None


def node_instruction(x):
    """(MNEMONIC, operands) of a node of a rung read as a graph, as the comparison holds it."""
    mn = (x.get("spelled") or x.get("type") or x.get("kind") or "").upper()
    if x.get("kind") in ("contact", "coil"):
        ops = (x.get("operand") or "",)
        return mn, tuple(squeeze(str(o)).strip() for o in ops) if ops != ("",) else ()
    params = x.get("params") or {}
    args = [v for kk, v in sorted(params.items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]) or 0))]
    return mn, tuple(squeeze(str(a)).strip() for a in args)


def common_sequence(a, b):
    """The two sequences with every item that the two sides hold a different number of times taken out."""
    ca, cb = Counter(a), Counter(b)
    keep = set(k for k in ca if ca[k] == cb.get(k))
    return [x for x in a if x in keep], [x for x in b if x in keep]


# --------------------------------------------------------------------------
# What the comparison said
# --------------------------------------------------------------------------

def says_something(d):
    """True when the comparison's entry for a pair holds at least one sentence."""
    if not d:
        return False
    if d.get("not_read") or d.get("order_unknown") or d.get("gaps") or d.get("unexplained"):
        return True
    return bool(any((d.get("elements") or {}).values()) or any((d.get("wires") or {}).values()) or
                d.get("moved") or d.get("drives") or d.get("legs") or d.get("run_order"))


def says_order(d):
    """True when the comparison says that something now stands or runs in another order."""
    if not d:
        return False
    if (d.get("legs") or d.get("run_order") or d.get("moved") or d.get("order_unknown") or d.get("not_read") or
            d.get("unexplained")):
        return True
    return any("order" in (e.get("changes") or {}) for e in (d.get("elements") or {}).get("changed", []))


def check_marks(surplus, nodes, said, describe):
    """The surplus items (Counter) not each named by a sentence of their own on that side: [item]. said lists the
    element each sentence is about, once per sentence (a multiset): an instruction one side holds twice more often
    needs two sentences about such an instruction, and a mark from another sentence (a leg order, a twin note)
    does not stand in for one."""
    have = Counter(describe(nodes[i]) for i in said if i in nodes)
    return [k for k, v in sorted(surplus.items(), key=str) for _ in range(v - min(v, have.get(k, 0)))]


# --------------------------------------------------------------------------
# Networks other than rung text
# --------------------------------------------------------------------------

# a block pin is part of its element (its name, direction, negation and edge), all but its place on the block
IGNORED = ("id", "pos", "rel", "size", "width", "height", "order", "local_id", "localId", "refLocalId", "spelled")


def plain(v):
    """A value without the export's ids and positions, at any depth, text with its meaningless whitespace out."""
    if isinstance(v, dict):
        return tuple(sorted((k, plain(x)) for k, x in v.items() if k not in IGNORED))
    if isinstance(v, (list, tuple)):
        return tuple(plain(x) for x in v)
    if isinstance(v, str):
        return squeeze(v).strip()
    return v


def pins_of(x):
    """An element's pins as the export stores them with the element. The reader marks a pin it made from a wire or
    an attached element ("derived": "pin") and a direction it read from a wire ("derived": "dir"): those are facts
    about the wiring, which the connections hold, so the pin (or its direction) is left out here. A made pin that
    says more (negated, left open) is kept, its direction unknown."""
    out = []
    for p in x.get("pins") or []:
        q = dict((k, v) for k, v in p.items() if k != "derived")
        if p.get("derived") == "pin":
            if not set(q) - set(("name", "dir", "rel")):
                continue
            q["dir"] = "?"
        elif p.get("derived") == "dir":
            q["dir"] = "?"
        out.append(q)
    return out


def element_of(x, nodes=None):
    """A network element as a hashable description: every field but its id, position, size and order (also inside
    nested fields, such as a pin's place on its block; the pins' names, negation and edges are kept, see pins_of),
    text with its meaningless whitespace taken out (squeeze). A comment's anchor is the kind and name of the
    element it is attached to (nodes: the network's elements by id), not that element's id."""
    f = dict(x)
    if "pins" in f:
        f["pins"] = pins_of(x)
    if "attached_to" in f:
        t = (nodes or {}).get(f["attached_to"])
        f["attached_to"] = ("element", element_name(plain(dict((k, v) for k, v in t.items() if k != "attached_to")))
                            if t is not None else ("not in the network", f["attached_to"]))
    return plain(f)


def element_name(el):
    """A network element described in a few words, from its description: kind and the first name it has."""
    f = dict(el)
    name = next((f[k] for k in ("operand", "expr", "instance", "type", "name", "target", "condition", "text")
                 if isinstance(f.get(k), str) and f.get(k)), "")
    return ("%s %s" % (str(f.get("kind", "element")).replace("_", " "), name[:60])).strip()


def body_facts(net):
    """(elements Counter, connections Counter, order sequence) of a network read as a graph."""
    nodes = dict((x["id"], x) for x in net.get("nodes", []))
    desc = dict((i, element_of(x, nodes)) for i, x in nodes.items())
    els = Counter(desc.values())
    con = Counter()
    for w in net.get("wires", []):
        f, t = w.get("from") or (None, None), w.get("to") or (None, None)
        if f[0] in nodes and t[0] in nodes:
            con[(desc[f[0]], f[1], desc[t[0]], t[1])] += 1
    for i, x in nodes.items():   # a comment's anchor, also as a connection between the two whole elements
        if x.get("attached_to") in nodes:
            con[(desc[i], "attached to", desc[x["attached_to"]], None)] += 1
    ordered = sorted((x for x in nodes.values() if isinstance(x.get("order"), (int, float))),
                     key=lambda x: x["order"])
    if len(set(x["order"] for x in ordered)) < 2:
        ordered = []    # no order stored: none written, or the same id everywhere (Beremiz writes 0)
    return els, con, [desc[x["id"]] for x in ordered]


# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

def check_pair(o, n, d, old_said=None, new_said=None):
    """The invariants a pair of networks (old o, new n, both present) fails against the comparison's entry d
    (None when the comparison found nothing to report): [short reason]. old_said/new_said: the element each
    added, removed or changed sentence is about, once per sentence, per side (default: d's "_said")."""
    if o is None or n is None:
        return []
    fails = []
    if old_said is None:
        old_said = list(((d or {}).get("_said") or {}).get("old") or [])
    if new_said is None:
        new_said = list(((d or {}).get("_said") or {}).get("new") or [])
    if "text" in o or "text" in n:
        ta, tb = o.get("text") or "", n.get("text") or ""
        if ta == tb:
            return []
        if squeeze(ta).strip() == squeeze(tb).strip():
            return []
        if not says_something(d):
            fails.append("the rung text changed and no change was reported")
        if (d or {}).get("not_read") or (d or {}).get("unexplained"):
            return fails
        ia, ib = instructions(ta), instructions(tb)
        if ia is None or ib is None:
            return fails
        ca, cb = Counter(ia), Counter(ib)
        nodes_a = dict((x["id"], x) for x in o.get("nodes", []))
        nodes_b = dict((x["id"], x) for x in n.get("nodes", []))
        for side, surplus, nodes, said in (("before", ca - cb, nodes_a, old_said), ("after", cb - ca, nodes_b,
                                                                                     new_said)):
            for mn, ops in check_marks(surplus, nodes, said, node_instruction):
                fails.append("%s(%s) was %s and no sentence names it" % (
                    mn, ",".join(ops), "removed or changed" if side == "before" else "added or changed"))
        sa, sb = common_sequence(ia, ib)
        if sa != sb and not says_order(d):
            fails.append("instructions now run in another order and no sentence says so")
        return fails
    ea, wa, qa = body_facts(o)
    eb, wb, qb = body_facts(n)
    if (ea, wa, qa) == (eb, wb, qb):
        return []
    if not says_something(d):
        fails.append("the network's %s changed and no change was reported" % ", ".join(
            w for w, x, y in (("elements", ea, eb), ("connections", wa, wb), ("execution order", qa, qb)) if x != y))
    if (d or {}).get("unexplained"):
        return fails
    nodes_a = dict((x["id"], x) for x in o.get("nodes", []))
    nodes_b = dict((x["id"], x) for x in n.get("nodes", []))
    for side, surplus, nodes, said in (("before", ea - eb, nodes_a, old_said), ("after", eb - ea, nodes_b,
                                                                                 new_said)):
        for el in check_marks(surplus, nodes, said, lambda x, nodes=nodes: element_of(x, nodes)):
            fails.append("%s was %s and no sentence names it" % (
                element_name(el), "removed or changed" if side == "before" else "added or changed"))
    sa, sb = common_sequence(qa, qb)
    if sa != sb and not says_order(d):
        fails.append("elements now run in another order and no sentence says so")
    return fails


def check_cover(old_nets, new_nets, pairs):
    """Networks of either side that the pairing left out or used twice: [(side, network)]."""
    out = []
    for side, nets, k in (("old", old_nets, 0), ("new", new_nets, 1)):
        seen = Counter(id(p[k]) for p in pairs if p[k] is not None)
        for x in nets:
            if seen.get(id(x), 0) != 1:
                out.append((side, x))
    return out
