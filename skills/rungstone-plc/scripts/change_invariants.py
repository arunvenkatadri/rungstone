"""
change_invariants.py - a safety net under the element-by-element comparison (graph_diff.py, and the rung page's
own marks): facts read straight from the two rung texts or network bodies by separate, simple code, checked
against what the comparison says. A bug in the comparison can then give an extra or vague report, but never
silence a change.

For a pair of Logix rungs (the rung text):
  (a) the rung text differs (whitespace aside) -> the rung is reported as changed, with at least one sentence;
  (b) the instructions differ as a multiset of (instruction, operands) -> each instruction one side holds more
      often than the other is marked on that side (added, removed or changed);
  (c) the instructions both sides hold run in another order (text order is execution order in Logix) -> a
      sentence says that something moved or now runs in another order.
For a pair of other networks (PLCopen LD/FBD/SFC bodies and the like) the same with elements (every field
but ids and positions), connections (between elements, by what they are) and the export's execution order.

Nothing here imports graph_model or graph_diff: the rung text is tokenised here, a network is read from its
nodes and wires as given, and the comparison's output is read only through its fields (elements, wires,
moved, drives, legs) and marks (element ids per side).
"""

import re
from collections import Counter

UNEXPLAINED_RUNG = "this rung changed and Rungstone could not say exactly what: read the rung text"
UNEXPLAINED_NET = ("this %s changed and Rungstone could not say exactly what: compare it in the vendor software")


def unexplained_sentence(kind):
    return UNEXPLAINED_RUNG if (kind or "rung") == "rung" else UNEXPLAINED_NET % (kind or "network")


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


def check_marks(surplus, nodes, marked, describe):
    """The surplus items (Counter) not covered by the marked nodes of that side: [item]."""
    have = Counter(describe(nodes[i]) for i in marked if i in nodes)
    return [k for k, v in sorted(surplus.items(), key=str) if have.get(k, 0) < v]


# --------------------------------------------------------------------------
# Networks other than rung text
# --------------------------------------------------------------------------

IGNORED = ("id", "pos", "pins", "size", "width", "height", "order", "local_id", "localId", "refLocalId", "spelled")


def plain(v):
    """A value without the export's ids and positions, at any depth, text with its meaningless whitespace out."""
    if isinstance(v, dict):
        return tuple(sorted((k, plain(x)) for k, x in v.items() if k not in IGNORED))
    if isinstance(v, (list, tuple)):
        return tuple(plain(x) for x in v)
    if isinstance(v, str):
        return squeeze(v).strip()
    return v


def element_of(x):
    """A network element as a hashable description: every field but its id, position, size and order (also inside
    nested fields), text with its meaningless whitespace taken out (squeeze)."""
    return plain(x)


def body_facts(net):
    """(elements Counter, connections Counter, order sequence) of a network read as a graph."""
    nodes = dict((x["id"], x) for x in net.get("nodes", []))
    els = Counter(element_of(x) for x in nodes.values())
    con = Counter()
    for w in net.get("wires", []):
        f, t = w.get("from") or (None, None), w.get("to") or (None, None)
        if f[0] in nodes and t[0] in nodes:
            con[(element_of(nodes[f[0]]), f[1], element_of(nodes[t[0]]), t[1])] += 1
    ordered = sorted((x for x in nodes.values() if isinstance(x.get("order"), (int, float))),
                     key=lambda x: x["order"])
    if len(set(x["order"] for x in ordered)) < 2:
        ordered = []    # no order stored: none written, or the same id everywhere (Beremiz writes 0)
    return els, con, [element_of(x) for x in ordered]


# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

def check_pair(o, n, d, old_marks=None, new_marks=None):
    """The invariants a pair of networks (old o, new n, both present) fails against the comparison's entry d
    (None when the comparison found nothing to report): [short reason]. old_marks/new_marks: the element ids
    marked on each side (default: d's drawing marks)."""
    if o is None or n is None:
        return []
    fails = []
    if old_marks is None:
        old_marks = set(((d or {}).get("_draw") or {}).get("old_hl") or {})
    if new_marks is None:
        new_marks = set(((d or {}).get("_draw") or {}).get("new_hl") or {})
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
        for side, surplus, nodes, marks in (("before", ca - cb, nodes_a, old_marks), ("after", cb - ca, nodes_b,
                                                                                      new_marks)):
            for mn, ops in check_marks(surplus, nodes, marks, node_instruction):
                fails.append("%s(%s) %s is not marked" % (mn, ",".join(ops), "removed" if side == "before" else
                                                           "added"))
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
    for side, surplus, nodes, marks in (("before", ea - eb, nodes_a, old_marks), ("after", eb - ea, nodes_b,
                                                                                  new_marks)):
        for el in check_marks(surplus, nodes, marks, element_of):
            fails.append("%s %s is not marked" % (dict(el).get("kind", "element"),
                                                  "removed" if side == "before" else "added"))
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
