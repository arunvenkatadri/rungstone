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

import graph_model as gm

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
    literal = set(n["id"] for n in net.get("nodes", []) if n["kind"] == "in_var" and n.get("literal"))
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
            ctx.setdefault(a, []).append("->%s.%s" % (base[b], w["to"][1]))
            ctx.setdefault(b, []).append("<-%s.%s" % (base[a], w["from"][1]))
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
        neg = sorted(x["name"] for x in n.get("pins", []) if x.get("negated"))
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
        views[key[n["id"]]] = v
        if n.get("pos"):
            pos[key[n["id"]]] = n["pos"]
    wire_keys = {}
    for i, w in wires:
        if w["from"][0] in key and w["to"][0] in key:
            wire_keys[i] = (key[w["from"][0]], w["from"][1], key[w["to"][0]], w["to"][1])
    if net.get("order") != "export":
        for v in views.values():
            v.pop("order", None)
    return {"key": key, "views": views, "pos": pos, "wires": wire_keys, "params_of": params}


def rank_orders(a, b):
    """Execution order compared as the relative order of the elements both versions have, not as raw ids: an
    export renumbers every id when one block is inserted, and that is not a change of the others' order."""
    common = set(a["views"]) & set(b["views"])
    for side in (a, b):
        ranked = sorted((side["views"][k]["order"], k) for k in common if side["views"][k].get("order") is not None)
        rank = dict((k, i) for i, (_, k) in enumerate(ranked))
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


def wire_text(t):
    return "%s.%s -> %s.%s" % t


def base_of(k):
    """An element key without what tells twins apart (their connections, their number)."""
    return re.sub(r" #\d+$", "", k).split(" [", 1)[0]



def control_of(d, key, args=None):
    """(instruction, what it does in plain words) when the element key of a Logix rung's diff names a control-flow
    instruction (AFI, JMP, JSR, MCR, ...), else None."""
    if (d.get("language") or "").upper() != "RLL":
        return None
    base = base_of(key)
    if not base.startswith("block "):
        return None
    mn = base.split(" ", 1)[1].split("(")[0].strip().upper()
    note = gm.control_note(mn, args)
    return (mn, note) if note else None

def rename(b, pairs):
    """Give the new side's elements the keys in pairs ({new key: old key}), all at once."""
    for i, k in list(b["key"].items()):
        b["key"][i] = pairs.get(k, k)
    b["views"] = dict((pairs.get(k, k), v) for k, v in b["views"].items())
    b["pos"] = dict((pairs.get(k, k), v) for k, v in b["pos"].items())
    b["wires"] = dict((i, (pairs.get(f, f), p, pairs.get(t, t), q)) for i, (f, p, t, q) in b["wires"].items())


def same_twins(a, b):
    """Twins with the same connections are numbered (#1, #2) in document order, so two such twins that changed
    places (the legs of a branch swapped) would be compared each with the other's old self and read as changed,
    an XIC "inverted" to XIO and back. Within one numbered group present on both sides, a new twin whose view is
    exactly an old twin's view takes that twin's key. Returns {new key: old key} for the renamed ones."""
    groups = {}
    for side, net in (("a", a), ("b", b)):
        for k in net["views"]:
            if re.search(r" #\d+$", k):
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
        for kn in rest:        # the others keep their key if it is free, else take a free one in order
            ko = kn if kn in free else (free[0] if free else None)
            if ko is not None:
                took[kn] = ko
                free.remove(ko)
        pairs.update((kn, ko) for kn, ko in took.items() if kn != ko)
    if len(set(pairs.values())) != len(pairs):
        return {}
    if pairs:
        rename(b, pairs)
    return pairs


def same_elements(a, b):
    """Twins (elements with the same kind and operand) are told apart by their connections, so a twin whose
    neighbour changed gets a new key and would read as removed and added although it is the same element, with
    the same instruction and operands. Such a pair is given one key: the new side takes the old key, so the
    element is compared as itself (unchanged, or changed in its own fields) and only its connections that
    changed are reported, as connections. Pairs are made within one base key: same view first, in document
    order, then the rest in order. Returns {new key: old key} for the renamed ones."""
    renamed = same_twins(a, b)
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


def diff_network(old, new, old_nets=None, new_nets=None):
    """Element and wire changes between two versions of one network, plus highlight maps for drawing.
    "drives": for each element present in both versions whose inputs now come from a different expression
    (a rewired pin, a contact added in parallel, a condition dropped), the old and new expression per pin."""
    a = normalize(old) if old else {"key": {}, "views": {}, "pos": {}, "wires": {}}
    b = normalize(new) if new else {"key": {}, "views": {}, "pos": {}, "wires": {}}
    renamed = same_elements(a, b)
    rank_orders(a, b)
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
                    for p in sorted(set(pa).union(pb)):
                        if pa.get(p) != pb.get(p):
                            ch["parameter %s" % p] = {"old": pa.get(p), "new": pb.get(p)}
                elif va.get(f) != vb.get(f):
                    ch[f] = {"old": va.get(f), "new": vb.get(f)}
            res["elements"]["changed"].append({"element": k, "kind": vb["kind"], "changes": ch})
        elif k in a["pos"] and k in b["pos"] and a["pos"][k] != b["pos"][k]:
            res["moved"].append(k)
    wa, wb = set(a["wires"].values()), set(b["wires"].values())
    res["wires"]["added"] = [wire_text(t) for t in sorted(wb - wa)]
    res["wires"]["removed"] = [wire_text(t) for t in sorted(wa - wb)]
    res["drives"] = []
    if old and new and (res["wires"]["added"] or res["wires"]["removed"] or any(res["elements"].values())):
        sa, sb = sink_inputs(old_nets, old), sink_inputs(new_nets, new)
        sb = dict((renamed.get(k, k), v) for k, v in sb.items())
        for k in sorted(set(sa) & set(sb)):
            if sa[k] != sb[k]:
                for pin in sorted(set(sa[k]).union(sb[k])):
                    o, w = sa[k].get(pin, (None, False)), sb[k].get(pin, (None, False))
                    # constant to constant is a parameter change, reported with the element
                    if o[0] != w[0] and not (o[1] and w[1]):
                        res["drives"].append({"element": k, "pin": pin, "old": o[0], "new": w[0]})
    # Logix runs a branch's legs top to bottom: legs that write, listed in another order, are a change
    res["legs"] = []
    if old and new and old.get("branches") and new.get("branches"):
        ida0 = dict((k, i) for i, k in a["key"].items())
        idb0 = dict((k, i) for i, k in b["key"].items())
        pairs = dict((ida0[k], idb0[k]) for k in ida0 if k in idb0)
        nodes_a = dict((x["id"], x) for x in old.get("nodes", []))
        nodes_b = dict((x["id"], x) for x in new.get("nodes", []))
        for c in gm.leg_order_changes(old, new, pairs):
            res["legs"].append({
                "old": [[gm.instruction_text(nodes_a[i]) for i in leg] for leg in c["old_legs"]],
                "new": [[gm.instruction_text(nodes_b[i]) for i in leg] for leg in c["new_legs"]],
                "elements": [a["key"][i] for leg in c["old"] for i in leg if i in a["key"]],
                "shared": c["shared"], "opaque": c["opaque"], "_ids": (c["old"], c["new"]),
                **({"exclusive": c["exclusive"]} if c.get("exclusive") else {})})
    counts = {"elements": 0, "steps": 0, "transitions": 0, "actions": 0, "parameters": 0, "wires": 0}
    for grp in ("added", "removed", "changed"):
        for e in res["elements"][grp]:
            counts[CATEGORY.get(e["kind"], "elements")] += 1
            if grp == "changed":
                counts["parameters"] += len([c for c in e["changes"] if c.startswith("parameter ")])
    counts["wires"] = len(res["wires"]["added"]) + len(res["wires"]["removed"])
    counts["leg orders"] = len(res["legs"])
    res["counts"] = dict((k, v) for k, v in counts.items() if v)
    # highlight maps (export ids) for graph_svg.side_by_side
    old_hl, new_hl, old_ws, new_ws = {}, {}, {}, {}
    ida = dict((v, k) for k, v in a["key"].items())
    idb = dict((v, k) for k, v in b["key"].items())
    for e in res["elements"]["removed"]:
        old_hl[ida[e["element"]]] = "removed"
    for e in res["elements"]["added"]:
        new_hl[idb[e["element"]]] = "added"
    for e in res["elements"]["changed"]:
        old_hl[ida[e["element"]]] = "changed"
        new_hl[idb[e["element"]]] = "changed"
    for i, t in a["wires"].items():
        if t not in wb:
            old_ws[i] = "removed"
    for i, t in b["wires"].items():
        if t not in wa:
            new_ws[i] = "added"
    # a literal parameter that changed: mark the constant's own element too
    for side, net, hl, norm in (("old", old, old_hl, a), ("new", new, new_hl, b)):
        if not net:
            continue
        for w in net.get("wires", []):
            if norm["key"].get(w["to"][0]) in [e["element"] for e in res["elements"]["changed"]] and \
                    w["from"][0] not in norm["key"]:
                hl.setdefault(w["from"][0], "changed")
    for leg_old, leg_new in (x["_ids"] for x in res["legs"]):   # the writing legs that run in another order
        for leg in leg_old:
            for i in leg:
                old_hl.setdefault(i, "changed")
        for leg in leg_new:
            for i in leg:
                new_hl.setdefault(i, "changed")
    for x in res["legs"]:
        del x["_ids"]
    res["_draw"] = {"old_hl": old_hl, "new_hl": new_hl, "old_ws": old_ws, "new_ws": new_ws}
    return res


def is_empty(d):
    return not (any(d["elements"].values()) or any(d["wires"].values()) or d["moved"] or d.get("drives") or
                d.get("legs"))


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


def diff_routine(old_r, new_r):
    """[{network old/new numbers, status, elements, wires, moved, counts}] for networks that differ, or []."""
    ga = routine_graphs(old_r, partial=True) if old_r else []
    gb = routine_graphs(new_r, partial=True) if new_r else []
    # a rung that was not read is matched by its rung text; its graph holds only the rail
    # a rung is matched by its rung text (two rungs that draw the same, such as a one-leg branch and the same
    # contact in series, are still different rungs); other networks by their text description
    ta = [norm_text("rung text: " + n["text"] if "text" in n else net_text(ga, n)) for n in ga]
    tb = [norm_text("rung text: " + n["text"] if "text" in n else net_text(gb, n)) for n in gb]
    pairs = []
    sm = difflib.SequenceMatcher(a=ta, b=tb, autojunk=False)
    for op, i1, i2, j1, j2 in merge_short_equal(sm.get_opcodes()):
        if op == "equal":
            pairs += [(ga[i1 + k], gb[j1 + k]) for k in range(i2 - i1)]
            continue
        # inside a changed stretch, pair old and new networks in order (a pairing never crosses another, so two
        # neighbours edited in place stay paired with themselves), keeping the pairing with the greatest total
        # similarity; a pair needs a similarity of at least 0.4 (of the network text, or of the rung text), or
        # the same number in a stretch of equal length. The rest are added or removed.
        m, k = i2 - i1, j2 - j1
        score = {}
        for i in range(i1, i2):
            for j in range(j1, j2):
                r = difflib.SequenceMatcher(a=ta[i], b=tb[j], autojunk=False).ratio()
                if "text" in ga[i] and "text" in gb[j]:
                    r = max(r, difflib.SequenceMatcher(a=norm_text(ga[i]["text"]), b=norm_text(gb[j]["text"]),
                                                       autojunk=False).ratio())
                same_no = str(ga[i].get("number")) == str(gb[j].get("number"))
                if r >= 0.4 or (same_no and m == k):
                    score[(i, j)] = r + (0.001 if same_no else 0)
        best = [[0.0] * (k + 1) for _ in range(m + 1)]
        for i in range(m - 1, -1, -1):
            for j in range(k - 1, -1, -1):
                best[i][j] = max(best[i + 1][j], best[i][j + 1],
                                 best[i + 1][j + 1] + score[(i1 + i, j1 + j)] if (i1 + i, j1 + j) in score else 0.0)
        used_a, used_b = set(), set()
        i = j = 0
        while i < m and j < k:
            sc = score.get((i1 + i, j1 + j))
            if sc is not None and abs(best[i][j] - (best[i + 1][j + 1] + sc)) < 1e-12:
                used_a.add(i1 + i)
                used_b.add(j1 + j)
                pairs.append((ga[i1 + i], gb[j1 + j]))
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
    pairs.sort(key=sort_key)
    out = []
    for o, n in pairs:
        unread = (o or {}).get("gaps") or (n or {}).get("gaps")
        if unread:
            # not read on one side at least: nothing of it is compared element by element (its gap says so)
            if o is not None and n is not None and o.get("text") == n.get("text"):
                continue
            if (o is None or o.get("gap_listed")) and (n is None or n.get("gap_listed")):
                continue   # too deep on every side it is on: the reader lists it, the text diff shows it
            d = diff_network(None, None)
        else:
            d = diff_network(o, n, ga, gb)
        if o is not None and n is not None and not unread and is_empty(d):
            continue
        d["status"] = "added" if o is None else "removed" if n is None else "changed"
        if unread:
            d["not_read"] = True
            if (o or {}).get("gap_listed") or (n or {}).get("gap_listed"):
                d["gap_listed"] = True
        d["old"] = o.get("number") if o else None
        d["new"] = n.get("number") if n else None
        d["kind"] = (n or o).get("kind")
        d["language"] = (n or o).get("language")
        d["layout_only"] = d["status"] == "changed" and not unread and not any(d["elements"].values()) and not any(d["wires"].values()) and not d.get("legs")
        if d["layout_only"] and position_order_changed(o, n):
            # the export stores no execution order, and the elements that run now stand in another order on the
            # page: a tool that runs the body by position (top to bottom, left to right) runs it in another order
            d["layout_only"] = False
            d["order_unknown"] = True
        d["gaps"] = sorted(set((o or {}).get("gaps", []) + (n or {}).get("gaps", [])))
        if not d["gaps"]:
            del d["gaps"]
        d["_nets"] = (o, n)
        out.append(d)
    return out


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
    """A branch whose writing legs run in another order, in words (the same sentence on the page)."""
    if x.get("exclusive"):
        g = ", ".join(x["exclusive"])
        return ("legs of this branch are listed in another order: %s before, %s now. The legs that moved start with "
                "XIC and XIO of %s, and nothing in the branch writes %s, so at most one of them runs in a scan and "
                "the order changes no result" % (legs_orders(x) + (g, "it" if len(x["exclusive"]) == 1 else "them")))
    return ("legs of this branch now run in a different order (Logix runs them top to bottom): %s before, %s now"
            % legs_orders(x))


def summary_line(d):
    c = d.get("counts") or {}
    parts = ["%d %s" % (v, k if v != 1 else k.rstrip("s")) for k, v in sorted(c.items())]
    if d.get("not_read"):
        return "not compared element by element: its rung text was not read (the text change is below)"
    if d.get("layout_only"):
        return "layout only (elements moved, nothing else changed)"
    if d.get("order_unknown"):
        return ("elements moved into another order on the page; the export stores no execution order, so a tool "
                "that runs the body by position (top to bottom, left to right) may now run it in another order")
    return ", ".join(parts) or "no element or wire changes"


def describe_change(e):
    ch = e.get("changes") or {}
    return "; ".join("%s %s -> %s" % (f, fmt(v["old"]), fmt(v["new"])) for f, v in ch.items())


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
        if d["status"] != "changed":
            out.append("- %s %s (%s)" % (where, d["status"], summary_line(d)))
            continue
        out.append("- %s: %s" % (where, summary_line(d)))
        for grp in ("added", "removed"):
            for e in d["elements"][grp]:
                flow = control_of(d, e["element"])
                out.append("  - %s %s%s" % (grp, e["element"], " (control-flow instruction: %s)" % flow[1] if flow
                                            else ""))
        for e in d["elements"]["changed"]:
            out.append("  - changed %s: %s" % (e["element"], describe_change(e)))
        for w in d["wires"]["added"]:
            out.append("  - wire added: %s" % w)
        for w in d["wires"]["removed"]:
            out.append("  - wire removed: %s" % w)
        for x in d.get("legs") or []:
            out.append("  - %s" % legs_sentence(x))
        for x in d.get("drives") or []:
            out.append("  - input %s.%s now comes from: %s (was: %s)" % (x["element"], x["pin"], x["new"] or "not connected", x["old"] or "not connected"))
        if d["moved"] and not d.get("layout_only"):
            out.append("  - moved only: %s" % ", ".join(d["moved"]))
        for g in d.get("gaps", []):
            out.append("  - not read from the export (not compared): %s" % g)
    return out
