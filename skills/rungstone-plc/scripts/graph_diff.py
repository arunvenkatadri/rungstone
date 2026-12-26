"""
graph_diff.py - what changed between two versions of a graphical routine, element by element and wire by wire.

Works on graph_model networks. Elements are matched by what they are, not by the export's ids (those are
renumbered on save): a contact or coil by its operand, a block by its instance (or its type), a variable by
its expression, a step, transition, connector or label by its name. Where two elements would get the same
key, the elements they are wired to tell them apart, then their order in the export. A constant wired into a
block input is compared as a parameter of that block (PT := T#5S -> T#3S), not as an element of its own.

Reported per network: elements added, removed and changed (type, negation, edge, storage, parameters,
execution order, step/transition/action details), wires added and removed, and elements that only moved.
Networks are aligned by their exact text first (graph_model.describe), so an inserted rung or network
shows as added instead of shifting every later one.

The result feeds diff_exports.py (JSON, Markdown, side-by-side SVG) and review_change.py (questions).
"""

import difflib
import re

import change_invariants as ci
import graph_model as gm
from _shared import mdtext as mt

VIEW_FIELDS = ("kind", "type", "instance", "operand", "expr", "negated", "edge", "storage", "name", "initial",
               "qualifier", "condition", "condition_ref", "body", "target", "branch", "flow", "order", "template",
               "priority", "duration", "element", "block_type", "version", "event", "cardinality", "condition_tag",
               "condition_negated", "condition_unread", "negated_in", "negated_out", "disabled_eno", "timer")
SINKS = ("coil", "out_var", "inout_var", "block", "jump", "return", "result", "connector")
CATEGORY = {"step": "steps", "macro_step": "steps", "jump_step": "steps", "stop": "steps", "transition": "transitions",
            "action": "actions", "action_block": "actions"}


def routine_graphs(r, partial=False):
    """The routine's networks as graphs: parse_project's graphs, or Logix/neutral rung text read as ladder.
    A rung whose text is not read makes the whole list empty, unless partial: then that rung is kept as a
    network that holds only its rail, its text and the gap, and the routine's other rungs are graphs as usual."""
    out = []
    for n in r.get("networks") or []:
        if n.get("graph"):
            out.append(n["graph"])
    if out:
        return out
    if (r.get("language") in (None, "RLL")) and r.get("rungs"):
        for x in r["rungs"]:
            if x.get("withheld"):
                continue
            if gm.rll_depth(x.get("text")) > gm.RLL_MAX_NESTING:
                if partial:   # kept as an unread rung, so its counterpart is not shown as removed or added
                    g = gm.rll_graph(x.get("text") or "", x.get("number"), comment=x.get("comment"))
                    g["gap_listed"] = True   # the reader already lists it under the routine's graph_gaps
                    out.append(g)
                continue    # listed in the routine's graph_gaps; the text diff covers the rung
            g = gm.rll_graph(x.get("text") or "", x.get("number"), comment=x.get("comment"))
            if g.get("gaps") and not partial:
                return []   # rung text not in the bracketed form: the text diff covers it
            out.append(g)
    return out


def has_graph(r):
    return bool(routine_graphs(r, partial=True))


def base_key(n):
    k = n["kind"]
    if k == "contact":
        return "contact %s" % n.get("operand")
    if k == "coil":
        return "coil %s%s" % (n.get("operand"), " (%s)" % n["storage"] if n.get("storage") else "")
    if k == "block":
        return "block %s" % (n["instance"] if n.get("instance") else n.get("type"))
    if k in ("in_var", "out_var", "inout_var"):
        return "%s %s" % ({"in_var": "input", "out_var": "output", "inout_var": "in/out"}[k], n.get("expr"))
    if k in ("connector", "continuation", "label", "step", "macro_step", "stop"):
        return "%s %s" % (k.replace("_", " "), n.get("name"))
    if k in ("jump", "jump_step"):
        return "%s %s" % (k.replace("_", " "), n.get("target"))
    if k == "transition":
        return "transition %s" % (n.get("name") or n.get("condition") or n.get("condition_ref") or "")
    if k == "action":
        return "action %s %s" % (n.get("step") or "", n.get("name") or n.get("body") or "")
    if k == "comment":
        return "comment %s" % " ".join((n.get("text") or "").split())[:40]
    if k == "branch":
        return "branch %s %s" % (n.get("branch"), n.get("flow"))
    return k.replace("_", " ")


def normalize(net):
    by_id = dict((n["id"], n) for n in net.get("nodes", []))
    # a constant is told as the parameter of what it feeds; one that feeds nothing stays an element of its own
    feeds = set(w["from"][0] for w in net.get("wires", []))
    literal = set(n["id"] for n in net.get("nodes", []) if n["kind"] == "in_var" and n.get("literal") and
                  n["id"] in feeds)
    params = {}
    wires = []
    for i, w in enumerate(net.get("wires", [])):
        if w["from"][0] in literal:
            params.setdefault(w["to"][0], {})[w["to"][1]] = by_id[w["from"][0]].get("expr")
            continue
        wires.append((i, w))
    nodes = [n for n in net.get("nodes", []) if n["id"] not in literal]
    base = dict((n["id"], base_key(n)) for n in nodes)
    # action blocks are named by their step
    for i, w in wires:
        if w["from"][1] == "action" and w["to"][0] in base and by_id[w["to"][0]]["kind"] == "action_block":
            base[w["to"][0]] = "actions of %s" % base.get(w["from"][0], "?")
    counts = {}
    for k in base.values():
        counts[k] = counts.get(k, 0) + 1
    ctx = {}
    for i, w in wires:
        a, b = w["from"][0], w["to"][0]
        if a in base and b in base:
            ctx.setdefault(a, []).append("->%s.%s" % (base[b], gm.pin_label(w["to"][1])))
            ctx.setdefault(b, []).append("<-%s.%s" % (base[a], gm.pin_label(w["from"][1])))
    key = {}
    for n in nodes:
        k = base[n["id"]]
        if counts[k] > 1:
            k = "%s [%s]" % (k, ", ".join(sorted(ctx.get(n["id"], []))))
        key[n["id"]] = k
    seen = {}
    for n in nodes:  # still the same: number them in document order
        k = key[n["id"]]
        seen[k] = seen.get(k, 0) + 1
    dup = dict((k, v) for k, v in seen.items() if v > 1)
    ordinal = {}
    for n in nodes:
        k = key[n["id"]]
        if k in dup:
            ordinal[k] = ordinal.get(k, 0) + 1
            key[n["id"]] = "%s #%d" % (k, ordinal[k])
    views, pos = {}, {}
    for n in nodes:
        v = dict((f, n[f]) for f in VIEW_FIELDS if f in n)
        p = dict(n.get("params") or {})
        p.update(params.get(n["id"], {}))
        if p:
            v["params"] = p
        neg = sorted((x["name"] for x in n.get("pins", []) if x.get("negated")), key=gm.tkey)
        if neg:
            v["negated_pins"] = neg
        edges = sorted("%s %s" % (x["name"], x["edge"]) for x in n.get("pins", []) if x.get("edge"))
        if edges:
            v["edge_pins"] = edges
        if n["kind"] == "action_block":
            v["actions"] = [dict((f, a.get(f)) for f in ("qualifier", "name", "body", "duration", "indicator") if a.get(f))
                            for a in n.get("actions", [])]
        if n["kind"] == "comment":
            v["text"] = " ".join((n.get("text") or "").split())
            if n.get("attached_to"):   # its anchor: the element it is attached to, by what that element is
                t = by_id.get(n["attached_to"])
                v["attached to"] = key.get(n["attached_to"]) or (base_key(t) if t is not None else
                                                                 "an element not in the network")
        pins = gm.pins_text(n)
        if pins and n["kind"] not in ("comment",):
            v["pins"] = pins   # as the export stores them with the element (a pin made from a wire is the wire's)
        views[key[n["id"]]] = v
        if n.get("pos"):
            pos[key[n["id"]]] = n["pos"]
    wire_keys = {}
    for i, w in wires:
        if w["from"][0] in key and w["to"][0] in key:
            wire_keys[i] = (key[w["from"][0]], w["from"][1], key[w["to"][0]], w["to"][1], wire_kind(w))
    stored = dict((key[n["id"]], n.get("order")) for n in nodes)   # as the export stores it (partial_order_changes)
    if net.get("order") != "export":
        for v in views.values():
            v.pop("order", None)
    # what each element is with its connections, whether or not it has a twin (aligned_twins)
    shape = dict((n["id"], "%s [%s]" % (base[n["id"]], ", ".join(sorted(ctx.get(n["id"], []))))) for n in nodes)
    return {"key": key, "views": views, "pos": pos, "wires": wire_keys, "params_of": params, "stored_order": stored,
            "shape": shape}


def stored_positions(stored):
    """{key: execution order position, or None} from {key: stored executionOrderId}: an element with none has no
    order of its own, and order 0 on more than one element is the same as none (Beremiz writes 0 on every element
    that has no order of its own); every other stored value, a single 0 included, is a position (the safety net
    reads the order the same way, change_invariants.stored_orders)."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    zeros = sum(1 for v in stored.values() if num(v) and v == 0)
    return dict((k, v if num(v) and not (v == 0 and zeros > 1) else None) for k, v in stored.items())


def partial_order_changes(a, b):
    """{element key: (old, new)} for a pair of networks that do not both store a full execution order: the elements
    both versions have whose stored order position (stored_positions; None for none) now stands elsewhere relative
    to the others. Nothing when neither side stores an order, or when the relative order of those elements is the
    same (every value renumbered alike)."""
    sa, sb = stored_positions(a.get("stored_order") or {}), stored_positions(b.get("stored_order") or {})
    if all(v is None for v in sa.values()) and all(v is None for v in sb.values()):
        return {}
    common = sorted(set(sa) & set(sb))

    def ranks(st):
        vals = sorted(set(st[k] for k in common if st[k] is not None))
        return dict((k, None if st[k] is None else vals.index(st[k])) for k in common)
    ra, rb = ranks(sa), ranks(sb)
    return dict((k, (sa[k], sb[k])) for k in common if ra[k] != rb[k])


def rank_orders(a, b):
    """Execution order compared as the relative order of the elements both versions have, not as raw ids: an
    export renumbers every id when one block is inserted, and that is not a change of the others' order."""
    common = set(a["views"]) & set(b["views"])
    for side in (a, b):
        ranked = sorted((side["views"][k]["order"], k) for k in common if side["views"][k].get("order") is not None)
        rank = dict((k, i) for i, (_, k) in enumerate(ranked, 1))   # positions from 1, as an engineer counts
        for k, v in side["views"].items():
            if "order" in v:
                if k in rank:
                    v["order"] = rank[k]
                else:
                    del v["order"]


def sink_inputs(nets, net):
    """{element key: {pin: (input expression, fed by a constant)}} for every element that consumes values (outputs,
    coils, blocks, jumps, results, connectors). A pin fed by a constant shows the constant itself."""
    if not net:
        return {}
    d = gm.Describer(nets or [net])
    if net.get("kind") == "chart":
        return {}
    d.statements(net)
    by_id, into = d.index(net)
    norm = normalize(net)
    out = {}
    for n in net.get("nodes", []):
        if n["kind"] not in SINKS or n["id"] not in norm["key"]:
            continue
        pins = {}
        for (nid, pin), ws in into.items():
            if nid != n["id"]:
                continue
            lit = all(by_id[w["from"][0]]["kind"] == "in_var" and by_id[w["from"][0]].get("literal") for w in ws)
            pins[pin] = (d.inp(net, n, pin), lit)
        out[norm["key"][n["id"]]] = pins
    return out


WIRE_KINDS = (("feedback", "feedback wire"), ("jump", "jump"))


def wire_kind(w):
    """What kind of wire it is, in words ("" for a plain wire): a Logix feedback wire, a GRAPH jump."""
    return ", ".join(words for f, words in WIRE_KINDS if w.get(f))


def wire_text(t):
    return "%s.%s -> %s.%s%s" % (t[0], gm.pin_label(t[1]), t[2], gm.pin_label(t[3]),
                                 " (%s)" % t[4] if len(t) > 4 and t[4] else "")


def base_of(k):
    """An element key without what tells twins apart (their connections, their number)."""
    return re.sub(r" #\d+$", "", k).split(" [", 1)[0]



def rll_net(net):
    return bool(net) and (net.get("language") or "").upper() == "RLL"


def control_of(d, key, args=None):
    """(instruction, what it does in plain words) when the element key of a Logix rung's diff names a control-flow
    instruction (AFI, JMP, JSR, MCR, ...), else None. Where the diff worked out what it does where it stands (an
    AFI in a branch leg, the rungs a JMP skips, an MCR zone), that is the note."""
    if (d.get("language") or "").upper() != "RLL":
        return None
    base = base_of(key)
    if not base.startswith("block "):
        return None
    mn = base.split(" ", 1)[1].split("(")[0].strip().upper()
    note = (d.get("control") or {}).get(key) or gm.control_note(mn, args)
    return (mn, note) if note else None

def rename(b, pairs):
    """Give the new side's elements the keys in pairs ({new key: old key}), all at once."""
    for i, k in list(b["key"].items()):
        b["key"][i] = pairs.get(k, k)
    b["views"] = dict((pairs.get(k, k), v) for k, v in b["views"].items())
    b["pos"] = dict((pairs.get(k, k), v) for k, v in b["pos"].items())
    if "stored_order" in b:
        b["stored_order"] = dict((pairs.get(k, k), v) for k, v in b["stored_order"].items())
    b["wires"] = dict((i, (pairs.get(w[0], w[0]), w[1], pairs.get(w[2], w[2])) + tuple(w[3:]))
                      for i, w in b["wires"].items())


def same_twins(a, b, fixed=()):
    """Twins with the same connections are numbered (#1, #2) in document order, so two such twins that changed
    places (the legs of a branch swapped) would be compared each with the other's old self and read as changed,
    an XIC "inverted" to XIO and back. Within one numbered group present on both sides, a new twin whose view is
    exactly an old twin's view takes that twin's key. Elements in fixed (matched by their stored id, same_ids) are
    left as they are. Returns {new key: old key} for the renamed ones."""
    groups = {}
    for side, net in (("a", a), ("b", b)):
        for k in net["views"]:
            if re.search(r" #\d+$", k) and k not in fixed:
                groups.setdefault(re.sub(r" #\d+$", "", k), {"a": [], "b": []})[side].append(k)
    pairs = {}
    for stem, g in groups.items():
        if len(g["a"]) < 2 or len(g["b"]) < 2:
            continue
        free = list(g["a"])
        took = {}
        for kn in g["b"]:      # its own key first when the view is the same, then any old twin with that view
            want = b["views"][kn]
            ko = kn if kn in free and a["views"][kn] == want else \
                next((x for x in free if a["views"][x] == want), None)
            if ko is not None:
                took[kn] = ko
                free.remove(ko)
        rest = [kn for kn in g["b"] if kn not in took]
        top = max(int(re.search(r"#(\d+)$", k).group(1)) for k in g["a"] + g["b"])
        for kn in rest:        # the others keep their key if it is free, else take a free one in order
            ko = kn if kn in free else (free[0] if free else None)
            if ko is None:
                # no old twin left for it: it is new. A key no old twin has (its own key may be another
                # new twin's now, and two elements with one key would hide one of them)
                top += 1
                ko = "%s #%d" % (stem, top)
            else:
                free.remove(ko)
            took[kn] = ko
        pairs.update((kn, ko) for kn, ko in took.items() if kn != ko)
    final = [pairs.get(k, k) for k in b["views"]]
    if len(set(final)) != len(final):
        return {}          # never let two elements share a key: keep the plain numbering instead
    if pairs:
        rename(b, pairs)
    return pairs


def same_ids(old, new, a, b):
    """Twins (elements with the same kind and operand, the same connections) are numbered in document order, so a
    network inserted in front of the others, holding twins of theirs, takes their numbers: each old element would
    be compared with the new one and read as rewired. Where both exports store their own element ids (net "ids")
    and every id the two versions share names the same kind of element with the same operand on both sides (ids
    kept, not renumbered), an element takes the key of the old element with its id; a new element whose key an old
    element took gets a number no old element has. Returns ({new key: final key} for the renamed ones, the keys
    of the elements matched by id)."""
    ka, kb = a["key"], b["key"]
    trusted = bool(old and new and old.get("ids") == "export" and new.get("ids") == "export")
    both = [i for i in kb if i in ka] if trusted else []
    if not both or any(base_of(ka[i]) != base_of(kb[i]) for i in both):
        final = aligned_twins(ka, kb, a.get("shape") or {}, b.get("shape") or {})
        if not final:
            return {}, set()
        both = list(final)
    else:
        final = dict((i, ka[i]) for i in both)
    fixed = set(final.values())
    if all(kb[i] == final[i] for i in both):
        return {}, fixed
    used = set(final.values())
    old_keys = set(ka.values())
    for i, k in kb.items():
        if i in final:
            continue
        if k in used:   # an old element's key, taken by the old element itself: this one is new
            stem, n = re.sub(r" #\d+$", "", k), 1
            while "%s #%d" % (stem, n) in used or "%s #%d" % (stem, n) in old_keys:
                n += 1
            k = "%s #%d" % (stem, n)
        final[i] = k
        used.add(k)
    if len(set(final.values())) != len(final):
        return {}, set()   # never let two elements share a key
    pairs = dict((kb[i], final[i]) for i in kb if kb[i] != final[i])
    if pairs:
        rename(b, pairs)
    return pairs, fixed


def aligned_twins(ka, kb, shape_a, shape_b):
    """{new id: old key} for twins paired by where they stand: the elements of each side in document order, each
    by what it is with its connections (its shape), aligned as two sequences, so a run of elements put in front
    of (or between) twins of theirs is what was added and the twins after it stay themselves. Only twins (keys
    with a number on either side) are paired; {} when the alignment pairs none differently from their numbers."""
    ia, ib = list(ka), list(kb)
    sa = [shape_a.get(i, ka[i]) for i in ia]
    sb = [shape_b.get(i, kb[i]) for i in ib]
    out = {}
    sm = difflib.SequenceMatcher(a=sa, b=sb, autojunk=False)
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            i, j = ia[blk.a + k], ib[blk.b + k]
            if re.search(r" #\d+$", ka[i]) or re.search(r" #\d+$", kb[j]):
                out[j] = ka[i]
    if all(kb[j] == k for j, k in out.items()):
        return {}
    return out


def chain(first, then):
    """{original key: final key} of two renamings done one after the other."""
    out = dict((k, then.get(v, v)) for k, v in first.items())
    done = set(first.values())
    out.update((k, v) for k, v in then.items() if k not in done and k not in out)
    return out


def same_elements(a, b, fixed=()):
    """Twins (elements with the same kind and operand) are told apart by their connections, so a twin whose
    neighbour changed gets a new key and would read as removed and added although it is the same element, with
    the same instruction and operands. Such a pair is given one key: the new side takes the old key, so the
    element is compared as itself (unchanged, or changed in its own fields) and only its connections that
    changed are reported, as connections. Pairs are made within one base key: same view first, in document
    order, then the rest in order. Returns {new key: old key} for the renamed ones."""
    renamed = same_twins(a, b, fixed)
    gone = [k for k in a["views"] if k not in b["views"]]
    new = [k for k in b["views"] if k not in a["views"]]
    if not gone or not new:
        return renamed
    order_a = dict((k, i) for i, k in enumerate(a["key"].values()))
    order_b = dict((k, i) for i, k in enumerate(b["key"].values()))
    gone.sort(key=lambda k: order_a.get(k, 0))
    new.sort(key=lambda k: order_b.get(k, 0))
    pairs = {}
    for same_view in (True, False):
        for ko in gone:
            if ko in pairs.values():
                continue
            for kn in new:
                if kn in pairs or base_of(kn) != base_of(ko):
                    continue
                if same_view and a["views"][ko] != b["views"][kn]:
                    continue
                pairs[kn] = ko
                break
    if not pairs:
        return renamed
    rename(b, pairs)
    back = dict((v, k) for k, v in renamed.items())
    out = dict(renamed)
    for kn, ko in pairs.items():   # chain: original new key -> final key
        out[back.get(kn, kn)] = ko
    return out


def swapped_views(a, b):
    """Elements of one kind kept on both sides whose fields changed, where a new one is exactly another one's old
    self (MOV(1,X) MOV(2,X) -> MOV(2,X) MOV(1,X), keyed by place): each takes the key of the old element it equals,
    so the swap reads as instructions that now run in another order, not as each one changed into the other.
    A permutation within each kind (no two elements share a key). Returns {new key: old key} for the renamed."""
    groups = {}
    for k in b["views"]:
        if k in a["views"] and a["views"][k] != b["views"][k]:
            groups.setdefault(base_of(k), []).append(k)
    perm = {}
    for ks in groups.values():
        if len(ks) < 2:
            continue
        free, took = list(ks), {}
        for kn in ks:
            ko = next((x for x in free if x != kn and a["views"][x] == b["views"][kn]), None)
            if ko is not None:
                took[kn] = ko
                free.remove(ko)
        if not took:
            continue
        for kn in ks:
            if kn not in took:
                ko = kn if kn in free else free[0]
                free.remove(ko)
                took[kn] = ko
        perm.update((kn, ko) for kn, ko in took.items() if kn != ko)
    if perm:
        rename(b, perm)
    return perm


def diff_network(old, new, old_nets=None, new_nets=None, aliases=None):
    """Element and wire changes between two versions of one network, plus highlight maps for drawing.
    "drives": for each element present in both versions whose inputs now come from a different expression
    (a rewired pin, a contact added in parallel, a condition dropped), the old and new expression per pin."""
    a = normalize(old) if old else {"key": {}, "views": {}, "pos": {}, "wires": {}}
    b = normalize(new) if new else {"key": {}, "views": {}, "pos": {}, "wires": {}}
    by_id, fixed = same_ids(old, new, a, b)
    renamed = chain(by_id, same_elements(a, b, fixed))
    if rll_net(old) and rll_net(new):
        perm = swapped_views(a, b)
        if perm:
            renamed = dict((k, perm.get(v, v)) for k, v in renamed.items())
            final = set(renamed.values())
            renamed.update((k, v) for k, v in perm.items() if k not in renamed and k not in final)
    rank_orders(a, b)
    partial = {} if (old and new and old.get("order") == "export" and new.get("order") == "export") else \
        partial_order_changes(a, b)
    ka, kb = set(a["views"]), set(b["views"])
    res = {"elements": {"added": [], "removed": [], "changed": []}, "wires": {"added": [], "removed": []}, "moved": []}
    for k in sorted(kb - ka):
        res["elements"]["added"].append({"element": k, "kind": b["views"][k]["kind"]})
    for k in sorted(ka - kb):
        res["elements"]["removed"].append({"element": k, "kind": a["views"][k]["kind"]})
    for k in sorted(ka & kb):
        va, vb = a["views"][k], b["views"][k]
        if va != vb:
            ch = {}
            for f in sorted(set(va).union(vb)):
                if f == "params":
                    pa, pb = va.get("params") or {}, vb.get("params") or {}
                    for p in sorted(set(pa).union(pb), key=gm.tkey):
                        if pa.get(p) != pb.get(p):
                            ch["parameter %s" % p] = {"old": pa.get(p), "new": pb.get(p)}
                elif va.get(f) != vb.get(f):
                    ch[f] = {"old": va.get(f), "new": vb.get(f)}
            res["elements"]["changed"].append({"element": k, "kind": vb["kind"], "changes": ch})
        elif k in partial:
            res["elements"]["changed"].append({"element": k, "kind": vb["kind"], "changes": {}})
        elif k in a["pos"] and k in b["pos"] and a["pos"][k] != b["pos"][k]:
            res["moved"].append(k)
    # an element that now runs at another place in the order (rank_orders compares positions, so renumbering alone is
    # no change) is reported with the executionOrderId values the export stores, not with Rungstone's positions.
    # When its own stored value is the same and others moved around it, its position is what changed: "order"
    # stays, said as a position
    sta, stb = a.get("stored_order") or {}, b.get("stored_order") or {}
    for e in res["elements"]["changed"]:
        x, y = sta.get(e["element"]), stb.get(e["element"])
        if "order" in e["changes"] and x is not None and y is not None and x != y:
            del e["changes"]["order"]
            e["changes"]["execution order"] = {"old": x, "new": y}
        elif "order" in e["changes"] and x is not None and x == y:
            e["stored_order"] = x
    for e in res["elements"]["changed"]:   # a stored execution order that now stands elsewhere (partial orders)
        if e["element"] in partial and "order" not in e["changes"]:
            x, y = partial[e["element"]]
            e["changes"]["execution order"] = {"old": x, "new": y}
    res["elements"]["changed"] = [e for e in res["elements"]["changed"] if e["changes"]]
    wa, wb = set(a["wires"].values()), set(b["wires"].values())
    res["wires"]["added"] = [wire_text(t) for t in sorted(wb - wa, key=gm.tkey)]
    res["wires"]["removed"] = [wire_text(t) for t in sorted(wa - wb, key=gm.tkey)]
    locate_networks(res, old, new, a, b, sorted(wb - wa, key=gm.tkey), sorted(wa - wb, key=gm.tkey))
    res["drives"] = []
    if old and new and (res["wires"]["added"] or res["wires"]["removed"] or any(res["elements"].values())):
        sa, sb = sink_inputs(old_nets, old), sink_inputs(new_nets, new)
        sb = dict((renamed.get(k, k), v) for k, v in sb.items())
        for k in sorted(set(sa) & set(sb)):
            if sa[k] != sb[k]:
                for pin in sorted(set(sa[k]).union(sb[k]), key=gm.tkey):
                    o, w = sa[k].get(pin, (None, False)), sb[k].get(pin, (None, False))
                    # constant to constant is a parameter change, reported with the element
                    if o[0] != w[0] and not (o[1] and w[1]):
                        res["drives"].append({"element": k, "pin": pin, "old": o[0], "new": w[0]})
    # Logix runs a rung left to right and a branch's legs top to bottom: legs listed in another order, and
    # instructions that now run in another order, are a change (Rungstone does not work out the result)
    res["legs"], skip = [], []
    rll = bool(old and new and old.get("language") == "RLL" and new.get("language") == "RLL")
    if rll:
        ida0 = dict((k, i) for i, k in a["key"].items())
        idb0 = dict((k, i) for i, k in b["key"].items())
        pairs = dict((ida0[k], idb0[k]) for k in ida0 if k in idb0)
        nodes_a = dict((x["id"], x) for x in old.get("nodes", []))
        nodes_b = dict((x["id"], x) for x in new.get("nodes", []))
    if rll and old.get("branches") and new.get("branches"):
        for c in gm.leg_order_changes(old, new, pairs, aliases):
            skip += c["moved_ids"]
            res["legs"].append({
                "old": [[gm.instruction_text(nodes_a[i]) for i in leg] for leg in c["old_legs"]],
                "new": [[gm.instruction_text(nodes_b[i]) for i in leg] for leg in c["new_legs"]],
                "elements": [a["key"][i] for leg in c["old"] for i in leg if i in a["key"]],
                "dependent": c["dependent"], "shared": c["shared"], "opaque": c["opaque"],
                "contacts_only": c["contacts_only"], "_ids": (c["old"], c["new"])})
    ro = gm.run_order_change(old, new, pairs, skip, aliases) if rll else None
    if ro:
        txt = lambda nodes, i: gm.instruction_text(nodes[i]) if i is not None else None
        res["run_order"] = {"moved": [{"element": a["key"].get(i), "text": txt(nodes_a, i),
                                       "after_old": txt(nodes_a, pa), "after_new": txt(nodes_b, pb)}
                                      for i, j, pa, pb in ro["moved"]],
                            "dependent": ro["dependent"], "shared": ro["shared"], "opaque": ro["opaque"],
                            "_ids": ([i for i, _, _, _ in ro["moved"]], [j for _, j, _, _ in ro["moved"]])}
    # control-flow instructions told where they stand (AFI in a leg, the rungs a JMP skips, an MCR zone)
    control, by_id = {}, {"old": {}, "new": {}}
    for side, net, nets, other, norm in (("new", new, new_nets, old_nets, b), ("old", old, old_nets, new_nets, a)):
        for x in (net or {}).get("nodes", []) if rll_net(net) else []:
            if (x.get("type") or "").upper() in ("AFI", "JMP", "LBL", "MCR") and x["id"] in norm["key"]:
                note = gm.control_in_context(x, net, nets, other)
                if note:
                    control.setdefault(norm["key"][x["id"]], note)
                    by_id[side][x["id"]] = note
    if control:
        res["control"] = control
        res["_control_ids"] = by_id   # the same notes by element id, for the drawings
    counts = {"elements": 0, "steps": 0, "transitions": 0, "actions": 0, "parameters": 0, "wires": 0}
    for grp in ("added", "removed", "changed"):
        for e in res["elements"][grp]:
            counts[CATEGORY.get(e["kind"], "elements")] += 1
            if grp == "changed":
                counts["parameters"] += len([c for c in e["changes"] if c.startswith("parameter ")])
    counts["wires"] = len(res["wires"]["added"]) + len(res["wires"]["removed"])
    counts["leg orders"] = len(res["legs"])
    counts["run orders"] = len(res["run_order"]["moved"]) if res.get("run_order") else 0
    res["counts"] = dict((k, v) for k, v in counts.items() if v)
    # highlight maps (export ids) for graph_svg.side_by_side
    old_hl, new_hl, old_ws, new_ws = {}, {}, {}, {}
    ida = dict((v, k) for k, v in a["key"].items())
    idb = dict((v, k) for k, v in b["key"].items())
    # the element each sentence is about, one per sentence and side (for the safety net: every instruction one
    # side holds more often must have a sentence of its own, not only a mark)
    said = {"old": [], "new": []}
    for e in res["elements"]["removed"]:
        old_hl[ida[e["element"]]] = "removed"
        said["old"].append(ida[e["element"]])
    for e in res["elements"]["added"]:
        new_hl[idb[e["element"]]] = "added"
        said["new"].append(idb[e["element"]])
    for e in res["elements"]["changed"]:
        old_hl[ida[e["element"]]] = "changed"
        new_hl[idb[e["element"]]] = "changed"
        said["old"].append(ida[e["element"]])
        said["new"].append(idb[e["element"]])
    for i, t in a["wires"].items():
        if t not in wb:
            old_ws[i] = "removed"
    for i, t in b["wires"].items():
        if t not in wa:
            new_ws[i] = "added"
    # a literal parameter that changed: mark the constant's own element too; the constants wired into an element
    # that was added or removed went with it
    for side, net, hl, norm, gone in (("old", old, old_hl, a, "removed"), ("new", new, new_hl, b, "added")):
        if not net:
            continue
        changed_keys = set(e["element"] for e in res["elements"]["changed"])
        went = set(e["element"] for e in res["elements"][gone])
        for w in net.get("wires", []):
            to = norm["key"].get(w["to"][0])
            if w["from"][0] not in norm["key"] and to in changed_keys:
                hl.setdefault(w["from"][0], "changed")
                said[side].append(w["from"][0])   # said as the element's parameter
            elif w["from"][0] not in norm["key"] and to in went:
                hl.setdefault(w["from"][0], gone)
                said[side].append(w["from"][0])   # went with the element it fed
    # an added or removed element with an identical twin beside it: which one it was cannot be told apart, so every
    # candidate is marked (an extra mark rather than a missing one)
    res["twins"] = []
    for side, net, hl, norm, other_hl, other_id, grp in (("new", new, new_hl, b, old_hl, ida, "added"),
                                                          ("old", old, old_hl, a, new_hl, idb, "removed")):
        if not rll_net(net):
            continue
        ids = dict((v, k) for k, v in norm["key"].items())
        went = set(e["element"] for e in res["elements"][grp])
        for e in res["elements"][grp]:
            # only a kept twin can be mistaken for it (one added or removed too is marked anyway)
            cands = [c for c in gm.twin_candidates(net, ids[e["element"]]) if norm["key"].get(c) not in went]
            if cands:
                res["twins"].append({"element": e["element"], "side": side, "count": len(cands) + 1})
                for c in cands:
                    hl.setdefault(c, "changed")
                    if norm["key"].get(c) in other_id:
                        other_hl.setdefault(other_id[norm["key"][c]], "changed")
    if not res["twins"]:
        del res["twins"]
    for leg_old, leg_new in (x["_ids"] for x in res["legs"]):   # the writing legs that run in another order
        for leg in leg_old:
            for i in leg:
                old_hl.setdefault(i, "changed")
        for leg in leg_new:
            for i in leg:
                new_hl.setdefault(i, "changed")
    if res.get("run_order"):
        for i in res["run_order"]["_ids"][0]:
            old_hl.setdefault(i, "changed")
        for i in res["run_order"]["_ids"][1]:
            new_hl.setdefault(i, "changed")
        del res["run_order"]["_ids"]
    for x in res["legs"]:
        del x["_ids"]
    res["_draw"] = {"old_hl": old_hl, "new_hl": new_hl, "old_ws": old_ws, "new_ws": new_ws}
    res["_said"] = said
    return res


WRITERS = ("coil", "out_var", "inout_var")


def locate_networks(res, old, new, a, b, wires_added, wires_removed):
    """In a ladder body that holds several networks (gm.ld_networks, a PLCopen LD body): the network each added,
    removed and changed element and each wire is in ("network", and "network_before" when a changed element is
    now in another one), the networks added or removed whole, and the export's localIds of every network a change
    touches. And for every element that writes a variable (a coil, an output variable), what it writes, so the
    readers of that variable are looked up even when no statement text changed (an execution order change)."""
    ida = dict((v, k) for k, v in a["key"].items())
    idb = dict((v, k) for k, v in b["key"].items())
    for grp, view in (("added", b), ("removed", a), ("changed", b)):
        for e in res["elements"][grp]:
            v = view["views"].get(e["element"]) or {}
            if e["kind"] in WRITERS and (v.get("operand") or v.get("expr")):
                e["writes"] = v.get("operand") or v.get("expr")
    na, nb = gm.ld_networks(old), gm.ld_networks(new)
    if not (na or nb):
        return
    touched = {"old": set(), "new": set()}

    def put(e, field, nets, ids, side):
        n = nets.get(ids.get(e["element"]))
        if n is not None:
            e[field] = n
            touched[side].add(n)
    for e in res["elements"]["added"]:
        put(e, "network", nb, idb, "new")
    for e in res["elements"]["removed"]:
        put(e, "network", na, ida, "old")
    for e in res["elements"]["changed"]:
        put(e, "network", nb, idb, "new")
        n = na.get(ida.get(e["element"]))
        if n is not None:
            touched["old"].add(n)
            if n != e.get("network"):
                e["network_before"] = n
    res["wire_networks"] = {"added": [nb.get(idb.get(t[0])) for t in wires_added],
                            "removed": [na.get(ida.get(t[0])) for t in wires_removed]}
    for n in res["wire_networks"]["added"]:
        if n is not None:
            touched["new"].add(n)
    for n in res["wire_networks"]["removed"]:
        if n is not None:
            touched["old"].add(n)
    # a network every element of which is added (or removed): said as a network added (removed) as well
    whole = {}
    for side, nets, norm, grp in (("new", nb, b, "added"), ("old", na, a, "removed")):
        went = set(e["element"] for e in res["elements"][grp])
        mine = {}
        for i, n in nets.items():
            if i in norm["key"]:
                mine.setdefault(n, []).append(norm["key"][i] in went)
        whole[grp] = sorted(n for n, flags in mine.items() if flags and all(flags))
    res["networks_added"], res["networks_removed"] = whole["added"], whole["removed"]
    res["network_ids"] = {}
    for side, nets in (("old", na), ("new", nb)):
        ids = {}
        for i, n in nets.items():
            if n in touched[side]:
                ids.setdefault(str(n), []).append(i)
        res["network_ids"][side] = ids


def net_note(e):
    """ (network 2), or (network 3, was network 2), for an element change located in a ladder body's network."""
    if e.get("network") is None:
        return ""
    if e.get("network_before") is not None:
        return " (network %s, was network %s)" % (e["network"], e["network_before"])
    return " (network %s)" % e["network"]


def wire_note(d, grp, i):
    n = ((d.get("wire_networks") or {}).get(grp) or [])
    return " (network %s)" % n[i] if i < len(n) and n[i] is not None else ""


def is_empty(d):
    return not (any(d["elements"].values()) or any(d["wires"].values()) or d["moved"] or d.get("drives") or
                d.get("legs") or d.get("run_order"))


def net_text(nets, n):
    return re.sub(r"\(\* order: [^*]*\*\)\n?", "", gm.describe(nets, n)[0]).strip()


def merge_short_equal(ops, short=3, limit=4000):
    """difflib's opcodes with a short equal stretch between two changed ones merged into one changed stretch.
    Two identical rungs next to each other (NOP(); NOP();) make the match ambiguous: difflib takes the first,
    so with the first of them edited, the old first was matched to the new second, and the edited rung read as
    added and its twin as removed. Merged, the pairing inside the stretch (by similarity, never crossing) pairs
    each with itself again."""
    ops = [list(o) for o in ops]
    out = []
    for k, o in enumerate(ops):
        if out and out[-1][0] != "equal" and o[0] != "equal":
            prev = out.pop()   # two changed stretches meet (after a merge): one stretch
            o = ["replace", prev[1], o[2], prev[3], o[4]]
        elif (o[0] == "equal" and o[2] - o[1] <= short and out and out[-1][0] != "equal" and k + 1 < len(ops)
              and ops[k + 1][0] != "equal"):
            nxt = ops[k + 1]
            if (nxt[2] - out[-1][1]) * (nxt[4] - out[-1][3]) <= limit:
                prev = out.pop()
                o = ["replace", prev[1], o[2], prev[3], o[4]]
        out.append(o)
    return [tuple(o) for o in out]


def diff_routine(old_r, new_r, aliases=None):
    """[{network old/new numbers, status, elements, wires, moved, counts}] for networks that differ, or [].
    aliases: {ALIAS: BASE} (upper case) of the project's alias tags, so that an alias and its base tag count as
    one tag where order matters."""
    ga = routine_graphs(old_r, partial=True) if old_r else []
    gb = routine_graphs(new_r, partial=True) if new_r else []
    # a rung that was not read is matched by its rung text; its graph holds only the rail
    # a rung is matched by its rung text (two rungs that draw the same, such as a one-leg branch and the same
    # contact in series, are still different rungs); other networks by their text description
    ta = [norm_text("rung text: " + n["text"] if "text" in n else net_text(ga, n)) for n in ga]
    tb = [norm_text("rung text: " + n["text"] if "text" in n else net_text(gb, n)) for n in gb]
    pairs, moves = [], set()
    sm = difflib.SequenceMatcher(a=ta, b=tb, autojunk=False)
    for op, i1, i2, j1, j2 in merge_short_equal(sm.get_opcodes()):
        if op == "equal":
            pairs += [(ga[i1 + k], gb[j1 + k]) for k in range(i2 - i1)]
            continue
        # inside a changed stretch, pair old and new networks in order (a pairing never crosses another, so two
        # neighbours edited in place stay paired with themselves), keeping the pairing with the greatest total
        # similarity; a pair needs a similarity of at least 0.4 (of the network text, or of the rung text), or
        # the same number in a stretch of equal length. The rest are added or removed.
        # the same text scores double: two rungs swapped pair with themselves (the one left over is a move, below),
        # while a far-away twin that would break many neighbouring pairs does not win
        used_a, used_b = set(), set()
        la = [i for i in range(i1, i2) if i not in used_a]
        lb = [j for j in range(j1, j2) if j not in used_b]
        m, k = len(la), len(lb)
        score = {}
        for i in la:
            for j in lb:
                if ta[i] == tb[j] and not ga[i].get("gaps") and not gb[j].get("gaps"):
                    score[(i, j)] = 2.0 + (0.001 if str(ga[i].get("number")) == str(gb[j].get("number")) else 0)
                    continue
                r = similarity(ta[i], tb[j])
                if "text" in ga[i] and "text" in gb[j]:
                    r = max(r, similarity(norm_text(ga[i]["text"]), norm_text(gb[j]["text"])))
                same_no = str(ga[i].get("number")) == str(gb[j].get("number"))
                if r >= 0.4 or (same_no and i2 - i1 == j2 - j1):
                    score[(i, j)] = r + (0.001 if same_no else 0)
        best = [[0.0] * (k + 1) for _ in range(m + 1)]
        for i in range(m - 1, -1, -1):
            for j in range(k - 1, -1, -1):
                best[i][j] = max(best[i + 1][j], best[i][j + 1],
                                 best[i + 1][j + 1] + score[(la[i], lb[j])] if (la[i], lb[j]) in score else 0.0)
        i = j = 0
        while i < m and j < k:
            sc = score.get((la[i], lb[j]))
            if sc is not None and abs(best[i][j] - (best[i + 1][j + 1] + sc)) < 1e-12:
                used_a.add(la[i])
                used_b.add(lb[j])
                pairs.append((ga[la[i]], gb[lb[j]]))
                i, j = i + 1, j + 1
            elif best[i][j] == best[i + 1][j]:
                i += 1
            else:
                j += 1
        pairs += [(ga[i], None) for i in range(i1, i2) if i not in used_a]
        pairs += [(None, gb[j]) for j in range(j1, j2) if j not in used_b]
    def sort_key(p):
        n = p[1] or p[0]
        return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", str(n.get("number")))]
    # a network removed in one place and added in another with the same text moved: one entry, not two
    text_of = dict([(id(x), t) for x, t in zip(ga, ta)] + [(id(x), t) for x, t in zip(gb, tb)])
    gone = [p for p in pairs if p[1] is None and not (p[0].get("gaps"))]
    came = [p for p in pairs if p[0] is None and not (p[1].get("gaps"))]
    for g in gone:
        hit = next((c for c in came if text_of[id(c[1])] == text_of[id(g[0])]), None)
        if hit is not None:
            came.remove(hit)
            pairs.remove(g)
            pairs.remove(hit)
            pairs.append((g[0], hit[1]))
            moves.add((id(g[0]), id(hit[1])))
    pairs.sort(key=sort_key)
    # the safety net: a network the pairing left out (or used twice) is listed on its own, unexplained
    lost = ci.check_cover(ga, gb, pairs)
    pairs += [(x, None) if side == "old" else (None, x) for side, x in lost]
    lost = set(id(x) for _, x in lost)
    out = []
    for o, n in pairs:
        gapped = (o or {}).get("gaps") or (n or {}).get("gaps")
        # a Logix rung whose text was not read holds only its rail: it is compared by its text alone. Any other
        # network with a part not read is compared element by element as far as it was read, and its export's
        # own XML (canonical, positions aside) tells whether anything changed in it at all
        unread = gapped and "text" in (o or n)
        d = None
        if unread:
            # not read on one side at least: nothing of it is compared element by element (its gap says so)
            if (o is not None and n is not None and o.get("text") == n.get("text")) or \
                    ((o is None or o.get("gap_listed")) and (n is None or n.get("gap_listed"))):
                pass   # same text; or too deep on every side it is on: the reader lists it, the text diff shows it
            else:
                d = diff_network(None, None)
        else:
            d = diff_network(o, n, ga, gb, aliases)
            if o is not None and n is not None and is_empty(d) and (id(o), id(n)) not in moves:
                d = None
        partly = bool(gapped and not unread and ci.source_changed(o, n))
        # the safety net: facts read from the two texts or bodies by change_invariants, not by this module
        fails = ci.check_pair(o, n, d) if not unread else []   # an unread rung is shown as its text
        if id(o) in lost or id(n) in lost:
            fails.append("the comparison did not pair this network")
        if (fails or partly) and d is None:
            d = diff_network(o, n, ga, gb, aliases) if not unread else diff_network(None, None)
        if partly:
            d["partly_read"] = True
        if fails:
            d["unexplained"] = fails
        if d is None:
            continue
        d["status"] = "added" if o is None else "removed" if n is None else "changed"
        if (id(o), id(n)) in moves:
            d["status"] = "moved"
            d["moved_rung"] = moved_rung(o, n, pairs, ga, gb, aliases)
        if unread:
            d["not_read"] = True
            if (o or {}).get("gap_listed") or (n or {}).get("gap_listed"):
                d["gap_listed"] = True
        d["old"] = o.get("number") if o else None
        d["new"] = n.get("number") if n else None
        d["kind"] = (n or o).get("kind")
        d["language"] = (n or o).get("language")
        d["layout_only"] = (d["status"] == "changed" and not unread and not any(d["elements"].values()) and
                            not any(d["wires"].values()) and not d.get("legs") and not d.get("run_order") and
                            not d.get("unexplained") and not d.get("partly_read"))
        if d["layout_only"] and position_order_changed(o, n):
            # the export stores no execution order, and the elements that run now stand in another order on the
            # page: a tool that runs the body by position (top to bottom, left to right) runs it in another order
            d["layout_only"] = False
            d["order_unknown"] = True
        d["gaps"] = sorted(set((o or {}).get("gaps", []) + (n or {}).get("gaps", [])))
        if not d["gaps"]:
            del d["gaps"]
        d["_nets"] = (o, n)
        d["_aliases"] = aliases
        out.append(d)
    return out


def moved_rung(o, n, pairs, ga, gb, aliases=None):
    """A network that moved: its old and new number, the networks it passed (now on its other side, new
    numbers), and whether one of them touches what it writes or writes what it reads (by base tag, as for
    branch legs; an instruction whose effect its operands do not tell counts as touching everything)."""
    ia = next(k for k, x in enumerate(ga) if x is o)
    ib = next(k for k, x in enumerate(gb) if x is n)
    pos_a = dict((id(x), k) for k, x in enumerate(ga))
    pos_b = dict((id(x), k) for k, x in enumerate(gb))

    def tags(net):
        w, r, op = set(), set(), False
        for x in net.get("nodes", []):
            a, b, c = gm.touched(x, aliases)
            w, r, op = w | a, r | b, op or c
        return w, r, op
    passed, shared, dependent, opaque = [], set(), False, False
    rll = (n.get("language") or "").upper() == "RLL"
    w, r, op = tags(n) if rll else (set(), set(), True)
    for p, q in pairs:
        if p is None or q is None or p is o:
            continue
        if (pos_a[id(p)] < ia) != (pos_b[id(q)] < ib):
            passed.append(q)
            w2, r2, op2 = tags(q) if rll else (set(), set(), True)
            common = (w & (w2 | r2)) | (w2 & r)
            if common or op or op2:
                dependent = True
                shared |= common
                opaque = opaque or op or op2
    passed.sort(key=lambda x: pos_b[id(x)])
    return {"from": o.get("number"), "to": n.get("number"), "passed": [x.get("number") for x in passed],
            "dependent": dependent, "shared": sorted(gm.spelled_tags(shared, n.get("nodes", []))), "opaque": opaque}


def moved_sentence(d):
    m = d["moved_rung"]
    word = d.get("kind") or "network"
    others = ", ".join(str(x) for x in m["passed"])
    return ("moved from %s %s to %s %s, its text unchanged; %s%s" % (
        word, m["from"], word, m["to"],
        "Logix runs a routine's rungs top to bottom, so " if word == "rung" else "",
        ("it and %s %s now run in the other order relative to each other (Rungstone does not work out whether the "
         "result changes)" % (word + ("s" if len(m["passed"]) > 1 else ""), others)) if m["passed"] else
        "no other %s changed places with it" % word))


def position_order_changed(o, n):
    """True when a ladder body whose export stores no full execution order has its executable elements (blocks, coils,
    outputs, jumps, returns) in another top-to-bottom, left-to-right order on the page than before."""
    if not o or not n or (o.get("order") == "export" and n.get("order") == "export"):
        return False
    if (o.get("language"), n.get("language")) != ("LD", "LD"):
        return False    # a Logix FBD sheet runs by data flow, a Logix rung by its text: position is layout there

    def seq(net):
        key = normalize(net)["key"]
        nodes = [x for x in net.get("nodes", []) if x["kind"] in gm.EXECUTABLE and x.get("pos") and x["id"] in key]
        return [key[x["id"]] for x in sorted(nodes, key=lambda x: (x["pos"][1], x["pos"][0]))]
    a, b = seq(o), seq(n)
    both = set(a) & set(b)
    return [k for k in a if k in both] != [k for k in b if k in both]


# the longest pair of texts whose similarity is worked out in full (the product of their lengths: the full measure
# takes time that grows with it); longer pairs are scored by difflib's quick_ratio, an upper bound that takes time
# in proportion to the lengths, so no pair of long rungs runs unbounded
SIMILARITY_WORK_LIMIT = 2000000


def similarity(a, b):
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    if len(a) * len(b) > SIMILARITY_WORK_LIMIT:
        return sm.quick_ratio()
    return sm.ratio()


def norm_text(t):
    return re.sub(r"\s+", " ", t or "").strip()


def public(diffs):
    """The diff without drawing internals, for JSON output."""
    return [dict((k, v) for k, v in d.items() if not k.startswith("_")) for d in diffs]


def legs_orders(x):
    """(before, after): a branch's legs in their old and new order, as rung text."""
    show = lambda legs: "; ".join("%d: %s" % (k + 1, " ".join(leg) or "(empty)") for k, leg in enumerate(legs))
    return show(x["old"]), show(x["new"])


def legs_sentence(x):
    """A branch whose legs run in another order, in words (the same sentence on the page). No conclusion about
    the result: Rungstone reads, it does not simulate."""
    return ("legs of this branch now run in a different order (Logix runs a branch's legs top to bottom; "
            "Rungstone does not work out whether the result changes): %s before, %s now" % legs_orders(x))


def run_order_sentence(r):
    """Instructions that now run in another order, in words (the same sentence on the page). No conclusion
    about the result."""
    said = "; ".join("%s ran %s and now runs %s" % (
        m["text"], "after %s" % m["after_old"] if m["after_old"] else "first",
        "after %s" % m["after_new"] if m["after_new"] else "first") for m in r["moved"])
    return ("instructions of this rung now run in a different order (Logix runs a rung's instructions left to right "
            "and a branch's legs top to bottom; Rungstone does not work out whether the result changes): %s"
            % said)


def summary_line(d):
    c = d.get("counts") or {}
    parts = ["%d %s" % (v, k if v != 1 else k.rstrip("s")) for k, v in sorted(c.items())]
    if d.get("moved_rung"):
        return moved_sentence(d)
    if d.get("unexplained") or d.get("partly_read"):
        return "; ".join(([ci.unexplained_sentence(d.get("kind"))] if d.get("unexplained") else []) +
                         ([ci.partly_read_sentence(d.get("kind"))] if d.get("partly_read") else []) +
                         ([", ".join(parts)] if parts else []))
    if d.get("not_read"):
        return "not compared element by element: its rung text was not read (the text change is below)"
    if d.get("layout_only"):
        return "layout only (elements moved, nothing else changed)"
    if d.get("order_unknown"):
        return ("elements moved into another order on the page; the export stores no execution order, so a tool "
                "that runs the body by position (top to bottom, left to right) may now run it in another order")
    return ", ".join(parts) or "no element or wire changes"


def anchor_twins(v):
    """For a comment's anchor change {"old", "new"}: the element both anchors are copies of when they are identical
    copies told apart only by their number ("block ADD #1" -> "block ADD #2"), else None."""
    o, n = v.get("old"), v.get("new")
    if not o or not n:
        return None
    bo, bn = re.sub(r" #\d+$", "", o), re.sub(r" #\d+$", "", n)
    return bo if bo == bn and (bo != o or bn != n) else None


def numbered_copies(d):
    """The elements a network's entry names by a copy number (" #2": identical copies, wiring included, told apart
    only by their order in the export) where a connection, a drive or the element itself changed. A comment's anchor
    is not counted here (anchor_twins), nor an added or removed copy (its connections went with it, and it is told
    as itself), nor a power rail, nor a Logix rung (its text, shown with it, tells which copy it is)."""
    if (d.get("language") or "").upper() == "RLL":
        return []
    went = set(e["element"] for k in ("added", "removed") for e in (d.get("elements") or {}).get(k, []))
    out = set()
    for w in (d.get("wires") or {}).get("added", []) + (d.get("wires") or {}).get("removed", []):
        for end in re.sub(r" \([^()]*\)$", "", w).split(" -> "):
            m = re.match(r"(.* #\d+)\.[^.]*$", end)
            if m:
                out.add(m.group(1))
    for x in d.get("drives") or []:
        if re.search(r" #\d+$", x["element"]):
            out.add(x["element"])
    for e in (d.get("elements") or {}).get("changed", []):
        if re.search(r" #\d+$", e["element"]) and set(e.get("changes") or {}) - set(["attached to"]):
            out.add(e["element"])
    # a power rail is one rail however many pieces the export draws it in: which piece a wire meets is no copy to
    # tell apart (the wire itself is still listed, and still asked about where it matters)
    rails = set(k for k in out if re.match(r"(left|right) rail\b", k))
    return sorted(out - went - rails, key=gm.tkey)


def anchor_words(comment, old, new, twin=None):
    """A comment attached to another element, in words (old, new: the elements as named; None for none)."""
    if old and new:
        text = "%s moved from %s to %s" % (comment, old, new)
    elif new:
        text = "%s is now attached to %s (it was attached to nothing)" % (comment, new)
    else:
        text = "%s is no longer attached to anything (it was attached to %s)" % (comment, old)
    if twin:
        text += ("; the two are identical copies of %s, their own connections included, so which one it is attached "
                 "to is told here only by their order in the export" % twin)
    return text


def anchor_sentence(e):
    """A comment now attached to another element, in words."""
    v = e["changes"]["attached to"]
    return anchor_words(e["element"], v["old"], v["new"], anchor_twins(v))


def describe_change(e):
    ch = e.get("changes") or {}

    def word(f):
        if f != "order":
            return f
        if e.get("stored_order") is not None:
            return "position in the execution order (its stored executionOrderId, %s, is the same in both)" % fmt(
                e["stored_order"])
        return "position in the execution order"
    return "; ".join("%s %s -> %s" % (word(f), fmt(v["old"]), fmt(v["new"])) for f, v in ch.items())


def fmt(v):
    if v is None:
        return "(none)"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (list, dict)):
        return str(v)
    return str(v)


def markdown(routine, diffs):
    out = []
    for d in diffs:
        where = "%s %s" % (d.get("kind") or "network", d["new"] if d["new"] is not None else d["old"])
        if d["status"] == "moved":
            out.append("- %s: %s" % (where, summary_line(d)))
            continue
        if d["status"] != "changed":
            out.append("- %s %s (%s)" % (where, d["status"], summary_line(d)))
            continue
        out.append("- %s: %s" % (where, summary_line(d)))
        for f in d.get("unexplained") or []:
            out.append("  - the safety net found: %s" % f)
        for n in d.get("networks_added") or []:
            out.append("  - network %s added: every element in it is new (listed below)" % n)
        for n in d.get("networks_removed") or []:
            out.append("  - network %s removed: every element in it is gone (listed below)" % n)
        for grp in ("added", "removed"):
            for e in d["elements"][grp]:
                flow = control_of(d, e["element"])
                out.append("  - %s %s%s%s" % (grp, e["element"], net_note(e), " (control-flow instruction: %s)" % flow[1]
                                              if flow else ""))
        for t in d.get("twins") or []:
            out.append("  - %s has %d identical copies side by side on the %s side: which of them was %s cannot be "
                       "told apart, so each is marked in the drawing" % (
                           t["element"], t["count"], "after" if t["side"] == "new" else "before",
                           "added" if t["side"] == "new" else "removed"))
        for e in d["elements"]["changed"]:
            if "attached to" in e["changes"]:
                out.append("  - %s" % anchor_sentence(e))
                rest = dict(e, changes=dict((f, v) for f, v in e["changes"].items() if f != "attached to"))
                if not rest["changes"]:
                    continue
                e = rest
            out.append("  - changed %s%s: %s" % (e["element"], net_note(e), describe_change(e)))
        for i, w in enumerate(d["wires"]["added"]):
            out.append("  - wire added%s: %s" % (wire_note(d, "added", i), w))
        for i, w in enumerate(d["wires"]["removed"]):
            out.append("  - wire removed%s: %s" % (wire_note(d, "removed", i), w))
        for x in d.get("legs") or []:
            out.append("  - %s" % legs_sentence(x))
        if d.get("run_order"):
            out.append("  - %s" % run_order_sentence(d["run_order"]))
        for x in d.get("drives") or []:
            out.append("  - input %s.%s now comes from: %s (was: %s)" % (x["element"], x["pin"], x["new"] or "not connected", x["old"] or "not connected"))
        if d["moved"] and not d.get("layout_only"):
            out.append("  - moved only: %s" % ", ".join(d["moved"]))
        for g in d.get("gaps", []):
            out.append("  - not read from the export (not compared): %s" % g)
    return out


NET_KINDS = ("network", "rung", "body", "step", "transition", "action")


def where_md(d):
    """A network's kind and number for Markdown: the number as code unless it is digits and dots."""
    return "%s %s" % (mt.word(d.get("kind") or "network", NET_KINDS),
                      mt.num(d["new"] if d.get("new") is not None else d.get("old")))


def legs_md(legs):
    """legs_orders() for Markdown: each leg's rung text as code."""
    return "; ".join("%d: %s" % (k + 1, mt.code(" ".join(leg)) if leg else "(empty)") for k, leg in enumerate(legs))


def markdown_md(diffs):
    """markdown() for a Markdown report: the same lines, every name and every sentence that names something from
    the export as a code span (_shared/mdtext.py). markdown() itself stays plain text: the review's evidence in the
    JSON is made from it."""
    C = mt.code
    out = []
    for d in diffs:
        where = where_md(d)
        if d["status"] == "moved":
            out.append("- %s: %s" % (where, C(summary_line(d))))
            continue
        if d["status"] != "changed":
            out.append("- %s %s (%s)" % (where, C(d["status"]), C(summary_line(d))))
            continue
        out.append("- %s: %s" % (where, C(summary_line(d))))
        for f in d.get("unexplained") or []:
            out.append("  - the safety net found: %s" % C(f))
        for n in d.get("networks_added") or []:
            out.append("  - network %d added: every element in it is new (listed below)" % n)
        for n in d.get("networks_removed") or []:
            out.append("  - network %d removed: every element in it is gone (listed below)" % n)
        for grp in ("added", "removed"):
            for e in d["elements"][grp]:
                flow = control_of(d, e["element"])
                out.append("  - %s %s%s%s" % (grp, C(e["element"]), net_note(e), (" (control-flow instruction: %s)" % C(flow[1])) if flow else ""))
        for t in d.get("twins") or []:
            out.append("  - %s has %d identical copies side by side on the %s side: which of them was %s cannot be "
                       "told apart, so each is marked in the drawing" % (
                           C(t["element"]), t["count"], "after" if t["side"] == "new" else "before",
                           "added" if t["side"] == "new" else "removed"))
        for e in d["elements"]["changed"]:
            if "attached to" in e["changes"]:
                v = e["changes"]["attached to"]
                tw = anchor_twins(v)
                out.append("  - %s" % anchor_words(C(e["element"]), C(v["old"]) if v.get("old") else None,
                                                   C(v["new"]) if v.get("new") else None, C(tw) if tw else None))
                rest = dict(e, changes=dict((f, v) for f, v in e["changes"].items() if f != "attached to"))
                if not rest["changes"]:
                    continue
                e = rest
            out.append("  - changed %s%s: %s" % (C(e["element"]), net_note(e), C(describe_change(e))))
        for i, w in enumerate(d["wires"]["added"]):
            out.append("  - wire added%s: %s" % (wire_note(d, "added", i), C(w)))
        for i, w in enumerate(d["wires"]["removed"]):
            out.append("  - wire removed%s: %s" % (wire_note(d, "removed", i), C(w)))
        for x in d.get("legs") or []:
            out.append("  - legs of this branch now run in a different order (Logix runs a branch's legs top to bottom; "
                       "Rungstone does not work out whether the result changes): %s before, %s now"
                       % (legs_md(x["old"]), legs_md(x["new"])))
        if d.get("run_order"):
            out.append("  - instructions of this rung now run in a different order (Logix runs a rung's instructions "
                       "left to right and a branch's legs top to bottom; Rungstone does not work out whether the "
                       "result changes): %s" % "; ".join("%s ran %s and now runs %s" % (
                           C(m["text"]), "after %s" % C(m["after_old"]) if m["after_old"] else "first",
                           "after %s" % C(m["after_new"]) if m["after_new"] else "first")
                           for m in d["run_order"]["moved"]))
        for x in d.get("drives") or []:
            out.append("  - input %s now comes from: %s (was: %s)" % (
                C("%s.%s" % (x["element"], x["pin"])), C(x["new"]) if x["new"] else "not connected",
                C(x["old"]) if x["old"] else "not connected"))
        if d["moved"] and not d.get("layout_only"):
            out.append("  - moved only: %s" % mt.codes(d["moved"]))
        for g in d.get("gaps", []):
            out.append("  - not read from the export (not compared): %s" % C(g))
    return out
