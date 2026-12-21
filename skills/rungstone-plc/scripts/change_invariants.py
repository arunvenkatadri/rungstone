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
is a fact of that wire, see pins_of; a comment with the element it is attached to, see anchors), connections
(between elements, by what they are, a wire's kind included) and the export's stored execution order (as positions,
see stored_orders: order 0 on several elements is the same as none, and nothing else is). When all of
these are the same as counts, the two must still be the same network under an exact one-to-one renaming of ids
(same_up_to_renumbering), or the net reports it: an input, a constant or a rail feed moved between two elements
that look alike changes no count. The only difference left unsaid is a pure renumbering of ids. A network with a part that was not read: the export's own XML of it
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
    return any(set(("order", "execution order")) & set(e.get("changes") or {})
               for e in (d.get("elements") or {}).get("changed", []))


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


def element_of(x):
    """A network element as a hashable description: every field but its id, position, size and order (also inside
    nested fields, such as a pin's place on its block; the pins' names, negation and edges are kept, see pins_of),
    text with its meaningless whitespace taken out (squeeze). A comment's anchor is not part of it: it names an
    element by its id, and is compared on its own (anchors)."""
    f = dict((k, v) for k, v in x.items() if k != "attached_to")
    if "pins" in f:
        f["pins"] = pins_of(x)
    return plain(f)


def element_name(el):
    """A network element described in a few words, from its description: kind and the first name it has."""
    f = dict(el)
    name = next((f[k] for k in ("operand", "expr", "instance", "type", "name", "target", "condition", "text")
                 if isinstance(f.get(k), str) and f.get(k)), "")
    return ("%s %s" % (str(f.get("kind", "element")).replace("_", " "), name[:60])).strip()


class Side(object):
    """One network read for the checks: each element's description (element_of), and its one-hop wiring: for each
    wire at it, which end it is, its pin, the description of the element at the other end and that end's pin. A
    wire's kind (a feedback wire, a jump) goes with its source pin."""

    def __init__(self, net):
        # the stored execution order as compared (stored_orders): a position, or None for an element with no order
        # of its own
        orders = stored_orders(net.get("nodes", []))
        self.nodes = dict((x["id"], dict(x, order=orders[x["id"]])) for x in net.get("nodes", []))
        self.base = dict((i, element_of(x)) for i, x in self.nodes.items())
        self.wires = []
        hop = dict((i, []) for i in self.nodes)
        for w in net.get("wires", []):
            f, t = w.get("from") or (None, None), w.get("to") or (None, None)
            if f[0] in self.nodes and t[0] in self.nodes:
                # what kind of wire it is (a feedback wire, a jump): every field but its ends and its route
                kind = plain(dict((k, v) for k, v in w.items() if k not in ("from", "to", "points")))
                self.wires.append((f[0], (f[1], kind), t[0], t[1]))
                hop[f[0]].append(("drives", (f[1], kind), self.base[t[0]], t[1]))
                hop[t[0]].append(("driven by", t[1], self.base[f[0]], (f[1], kind)))
        self.hop = dict((i, tuple(sorted(v, key=repr))) for i, v in hop.items())
        self.anchors = dict((i, x["attached_to"]) for i, x in self.nodes.items() if x.get("attached_to") is not None)
        self.order = net.get("order")


def anchors(a, b):
    """{(side, comment id): what its anchor is} for the two sides of a pair. The element a comment is attached to
    is named by its description when no other element on either side has that description, else by its description
    and its one-hop wiring when that is unique on both sides. When neither tells the element apart, the anchor is
    one that matches nothing on the other side ("cannot be told apart"): the comment counts as changed unless the
    whole network is the same up to renumbering (same_up_to_renumbering). An anchor to an element that is not in
    the network is said as such. Nothing here uses the comparison's pairing."""
    by_base = [Counter(s.base.values()) for s in (a, b)]
    by_hop = [Counter((s.base[i], s.hop[i]) for i in s.nodes) for s in (a, b)]
    out = {}
    for k, s in enumerate((a, b)):
        for c, t in s.anchors.items():
            if t not in s.nodes:
                out[(k, c)] = ("not in the network",)
            elif all(x[s.base[t]] == 1 for x in by_base):
                out[(k, c)] = ("element", s.base[t])
            elif all(x[(s.base[t], s.hop[t])] == 1 for x in by_hop):
                out[(k, c)] = ("element", s.base[t], s.hop[t])
            else:
                out[(k, c)] = ("cannot be told apart", k, c)
    return out


def described(s, k, anchor):
    """{id: description} of one side, a comment's anchor included."""
    out = dict(s.base)
    for c in s.anchors:
        out[c] = tuple(sorted(s.base[c] + (("attached_to", anchor[(k, c)]),), key=repr))
    return out


def stored_orders(nodes):
    """{id: execution order position, or None} for a network's elements. An element with no executionOrderId has
    no order of its own (None). Order 0 on more than one element is the same as none: Beremiz writes 0 on every
    element that has no order of its own, where other exports leave the attribute out. Every other stored value,
    a single 0 included (CODESYS counts from 0), is a position. Nothing else is treated as equal."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    zeros = sum(1 for x in nodes if num(x.get("order")) and x.get("order") == 0)
    return dict((x["id"], x["order"] if num(x.get("order")) and not (x["order"] == 0 and zeros > 1) else None)
                for x in nodes)


def body_facts(s, desc):
    """(elements Counter, connections Counter, order) of one side, from its descriptions. The order is the elements
    grouped by stored order position, lowest first (elements with the same value form one group, so their place in
    the export does not count); an element with no order of its own (stored_orders) is in no group, and a network
    where no element has an order stores none."""
    els = Counter(desc.values())
    # a comment's anchor is part of the comment (anchors); a change to the wiring of the element it is attached to
    # is a change of these connections
    con = Counter((desc[f], fp, desc[t], tp) for f, fp, t, tp in s.wires)
    values = sorted(set(x["order"] for x in s.nodes.values() if x["order"] is not None))
    if not values:
        return els, con, []   # no order stored
    return els, con, [tuple(sorted((desc[i] for i, x in s.nodes.items() if x["order"] == v), key=repr))
                      for v in values]


# the most work same_up_to_renumbering may do (steps of colour refinement and search); past it, the networks are
# taken as different, and the net reports them
RENUMBER_WORK_LIMIT = 200000


def same_ids(a, b):
    """True when the two sides are the same network under the same ids (nothing to rename)."""
    return (a.base == b.base and Counter(a.wires) == Counter(b.wires) and a.anchors == b.anchors and
            dict((i, x.get("order")) for i, x in a.nodes.items()) == dict((i, x.get("order")) for i, x in b.nodes.items()))


def same_up_to_renumbering(a, b, limit=RENUMBER_WORK_LIMIT):
    """True only when an exact one-to-one renaming of the element ids maps network a onto b: every element onto one
    with the same description and the same stored execution order rank, every wire onto a wire between the mapped
    elements with the same pins, and every comment's anchor onto the mapped element. Found by colour refinement
    and a bounded search; when the mapping cannot be established within the work limit, False."""
    sides = []
    for s in (a, b):
        # positions as ranks; an element with no order of its own has none (stored_orders)
        rank = dict((v, k) for k, v in enumerate(sorted(set(x["order"] for x in s.nodes.values()
                                                            if x["order"] is not None))))
        label = dict((i, (s.base[i], rank.get(x["order"]),
                          "anchor to %s" % ("an element" if s.anchors.get(i) in s.nodes else "nothing")
                          if i in s.anchors else None)) for i, x in s.nodes.items())
        edges = [(f, ("wire", fp, tp), t) for f, fp, t, tp in s.wires] + \
                [(c, ("attached to",), t) for c, t in s.anchors.items() if t in s.nodes]
        sides.append((label, edges))
    (la, ea), (lb, eb) = sides
    if Counter(la.values()) != Counter(lb.values()) or len(ea) != len(eb):
        return False
    adj = []
    for label, edges in sides:
        x = dict((i, []) for i in label)
        for f, lab, t in edges:
            x[f].append(("out", lab, t))
            x[t].append(("in", lab, f))
        adj.append(x)
    work = [0]
    names = {}

    def colour(v):
        if v not in names:
            names[v] = len(names)
        return names[v]

    def refine(ca, cb):
        while True:
            work[0] += len(ca) + len(cb) + 2 * len(ea)
            if work[0] > limit:
                return None
            na, nb = {}, {}
            for col, new, x in ((ca, na, adj[0]), (cb, nb, adj[1])):
                for i in col:
                    new[i] = colour((col[i], tuple(sorted((d, repr(lab), col[j]) for d, lab, j in x[i]))))
            if Counter(na.values()) != Counter(nb.values()):
                return False
            if len(set(na.values())) == len(set(ca.values())):
                return na, nb
            ca, cb = na, nb

    def search(ca, cb):
        r = refine(ca, cb)
        if not r:
            return r
        ca, cb = r
        groups = Counter(ca.values())
        multi = [c for c, k in groups.items() if k > 1]
        if not multi:
            m = dict((i, next(j for j in cb if cb[j] == ca[i])) for i in ca)
            return Counter((m[f], repr(lab), m[t]) for f, lab, t in ea) == \
                Counter((f, repr(lab), t) for f, lab, t in eb)
        c = min(multi, key=lambda c: (groups[c], c))
        i = min((i for i in ca if ca[i] == c), key=repr)
        for j in sorted((j for j in cb if cb[j] == c), key=repr):
            mark = colour(("chosen", len(names)))
            got = search(dict(ca, **{i: mark}), dict(cb, **{j: mark}))
            if got is None:
                return None
            if got:
                return True
        return False

    got = search(dict((i, colour(("label", repr(v)))) for i, v in la.items()),
                 dict((i, colour(("label", repr(v)))) for i, v in lb.items()))
    return bool(got)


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
    a, b = Side(o), Side(n)
    anchor = anchors(a, b)
    da, db = described(a, 0, anchor), described(b, 1, anchor)
    ea, wa, qa = body_facts(a, da)
    eb, wb, qb = body_facts(b, db)
    if (ea, wa, qa) == (eb, wb, qb):
        # the same elements, connections and order as counts: the same network only when the ids map one-to-one
        # onto each other with every wire, pin input, constant, rail feed, wire kind and anchor kept (an input moved
        # between two elements that look alike leaves every count as it was)
        if same_ids(a, b) or same_up_to_renumbering(a, b):
            return []
        return [] if says_something(d) else [
            "the network's connections or execution order changed between elements that look alike and no change was reported"]
    if any(v[0] == "cannot be told apart" for v in anchor.values()) and same_up_to_renumbering(a, b):
        return []   # the same network, its ids renumbered: shown by an exact renaming, anchors included
    if not says_something(d):
        fails.append("the network's %s changed and no change was reported" % ", ".join(
            w for w, x, y in (("elements", ea, eb), ("connections", wa, wb), ("execution order", qa, qb)) if x != y))
    if (d or {}).get("unexplained"):
        return fails
    nodes_a = dict((x["id"], x) for x in o.get("nodes", []))
    nodes_b = dict((x["id"], x) for x in n.get("nodes", []))
    for side, surplus, nodes, said in (("before", ea - eb, nodes_a, old_said), ("after", eb - ea, nodes_b,
                                                                                 new_said)):
        desc = da if side == "before" else db
        for el in check_marks(surplus, nodes, said, lambda x, desc=desc: desc[x["id"]]):
            fails.append("%s was %s and no sentence names it" % (
                element_name(el), "removed or changed" if side == "before" else "added or changed"))
    # the order of the elements both sides hold as often (an added or removed element is said as itself)
    keep = set(k for k in ea if ea[k] == eb.get(k))
    sa, sb = [[g for g in (tuple(x for x in grp if x in keep) for grp in q) if g] for q in (qa, qb)]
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
