"""The safety net under the element-by-element comparison (change_invariants.py): its own reading of rung text
and network bodies, its checks, and that a comparison which says nothing about a real change still gives a
report, a page note, an attention item and the changes-found exit code."""

import contextlib
import io
import os
import sys
import tempfile
import shutil
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, ROOT)
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HERE)

import change_invariants as ci  # noqa: E402
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import rung_page as rp  # noqa: E402
from rungstone import cli  # noqa: E402
from test_rung_page import rll_l5x  # noqa: E402

SENTENCE = "this rung changed and Rungstone could not say exactly what: read the rung text"


def routine(*texts):
    return {"language": "RLL", "rungs": [{"number": k, "text": t} for k, t in enumerate(texts)]}


REAL_DIFF = gd.diff_network


def nothing(old, new, old_nets=None, new_nets=None, aliases=None):
    """A comparison with a bug: it never finds anything."""
    return REAL_DIFF(None, None)


class Reading(unittest.TestCase):
    def test_squeeze_drops_only_meaningless_spaces(self):
        self.assertEqual(ci.squeeze("CPT(X, A + B)"), ci.squeeze("CPT(X,A+B)"))
        self.assertEqual(ci.squeeze("XIC(A)   XIC(B)"), ci.squeeze("XIC(A) XIC(B)"))
        self.assertNotEqual(ci.squeeze("CPT(X,A MOD B)"), ci.squeeze("CPT(X,AMODB)"))
        self.assertNotEqual(ci.squeeze("MSG('a  b')"), ci.squeeze("MSG('a b')"))

    def test_instructions_in_text_order(self):
        got = ci.instructions("XIC(A)[MOV(1,I) ,XIO(B[I+1]) CPT(X, (A + B) * 2)]OTE(Y.Run);")
        self.assertEqual(got, [("XIC", ("A",)), ("MOV", ("1", "I")), ("XIO", ("B[I+1]",)),
                               ("CPT", ("X", "(A+B)*2")), ("OTE", ("Y.Run",))])
        self.assertEqual(ci.instructions("NOP();AFI();"), [("NOP", ()), ("AFI", ())])
        self.assertEqual(ci.instructions("MSG(M,'a,b')"), [("MSG", ("M", "'a,b'"))])

    def test_text_not_read_here(self):
        for t in ("XIC(A", "XIC(A)]", "[XIC(A)", "XIC A", "XIC('A)"):
            self.assertIsNone(ci.instructions(t), t)

    def test_node_reads_as_the_text(self):
        text = "XIC(A)[TON(T1,5000,0),MOV(1,X) ONS(S)]CPT(Y,A + B)OTE(Z);"
        nodes = [x for x in gm.rll_graph(text, 0)["nodes"] if x["kind"] != "left_rail"]
        self.assertEqual([ci.node_instruction(x) for x in nodes], ci.instructions(text))


class Checks(unittest.TestCase):
    def pair(self, a, b):
        return gm.rll_graph(a, 0), gm.rll_graph(b, 0)

    def test_text_changed_and_nothing_said(self):
        o, n = self.pair("XIC(A)OTE(Y);", "XIC(B)OTE(Y);")
        fails = ci.check_pair(o, n, None)
        self.assertIn("the rung text changed and no change was reported", fails)
        self.assertIn("XIC(A) was removed or changed and no sentence names it", fails)
        self.assertIn("XIC(B) was added or changed and no sentence names it", fails)

    def test_spacing_only_is_no_change(self):
        o, n = self.pair("XIC(A) OTE(Y);", "XIC(A)  OTE(Y);")
        self.assertEqual(ci.check_pair(o, n, None), [])

    def test_sentences_cover_the_surplus(self):
        o, n = self.pair("XIC(A)OTE(Y);", "XIC(B)OTE(Y);")
        d = {"elements": {"added": [1], "removed": [1], "changed": []}}
        self.assertEqual(ci.check_pair(o, n, d, ["i1"], ["i1"]), [])
        self.assertEqual(ci.check_pair(o, n, d, ["i2"], ["i1"]), ["XIC(A) was removed or changed and no sentence names it"])

    def test_twins_need_as_many_sentences(self):
        o, n = self.pair("XIC(A)XIC(A)OTE(Y);", "XIC(A)OTE(Y);")
        d = {"elements": {"removed": [1]}}
        self.assertEqual(ci.check_pair(o, n, d, ["i1"], []), [])
        o, n = self.pair("XIC(A)XIC(A)OTE(Y);", "OTE(Y);")
        self.assertEqual(ci.check_pair(o, n, d, ["i1"], []), ["XIC(A) was removed or changed and no sentence names it"])

    def test_per_change_not_per_rung(self):
        """Each surplus instruction needs a sentence of its own: a dropped "added" sentence is not covered by a mark
        that another sentence (a leg order, a twin note) put on the same element, nor by a sentence about another
        instruction (round 5 tester: 14 of 1,192 dropped entries went unnoticed when only marks were counted)."""
        o, n = self.pair("XIC(A)OTE(Y);", "[XIC(A),XIC(C)]XIC(D)OTE(Y);")
        d = gd.diff_network(o, n)
        self.assertEqual(ci.check_pair(o, n, d), [])
        lost = dict(d, elements=dict(d["elements"], added=d["elements"]["added"][1:]),
                    _said={"old": [], "new": d["_said"]["new"][1:]})
        fails = ci.check_pair(o, n, lost)
        self.assertEqual(len(fails), 1, fails)
        self.assertRegex(fails[0], r"^XIC\((C|D)\) was added or changed and no sentence names it$")
        o, n = self.pair("XIC(A)OTE(Y);", "XIC(A)XIC(A)OTE(Y);")
        self.assertEqual(ci.check_pair(o, n, {"wires": {"added": [1]}}, [], ["i1", "i2"]), [])
        self.assertTrue(ci.check_pair(o, n, {"wires": {"added": [1]}}, [], []))

    def test_pins_are_part_of_the_element(self):
        """A block input made negated or edge-triggered is a change of the element; the pin's place is not."""
        base = {"kind": "body", "language": "LD", "wires": [], "nodes": [
            {"id": "4", "kind": "block", "type": "TON", "instance": "T0",
             "pins": [{"name": "IN", "dir": "in", "rel": [0, 20]}, {"name": "Q", "dir": "out", "rel": [80, 20]}]}]}
        def edit(**pin):
            x = dict(base["nodes"][0], pins=[dict(base["nodes"][0]["pins"][0], **pin), base["nodes"][0]["pins"][1]])
            return dict(base, nodes=[x])
        self.assertEqual(ci.check_pair(base, edit(rel=[0, 30]), None), [])
        for pin in (dict(negated=True), dict(edge="rising")):
            fails = ci.check_pair(base, edit(**pin), None)
            self.assertIn("block T0 was added or changed and no sentence names it", fails, pin)

    def test_another_order_needs_an_order_sentence(self):
        o, n = self.pair("XIC(A)XIC(B)OTE(Y);", "XIC(B)XIC(A)OTE(Y);")
        wires = {"wires": {"added": ["x"]}}
        self.assertEqual(ci.check_pair(o, n, wires), ["instructions now run in another order and no sentence says so"])
        self.assertEqual(ci.check_pair(o, n, dict(wires, run_order={"moved": [1]})), [])
        o, n = self.pair("[XIC(A),XIO(B)]OTE(Y);", "[XIO(B),XIC(A)]OTE(Y);")
        self.assertEqual(ci.check_pair(o, n, {"legs": [1]}), [])

    def test_unexplained_is_a_sentence(self):
        o, n = self.pair("XIC(A)OTE(Y);", "XIC(B)OTE(Y);")
        self.assertEqual(ci.check_pair(o, n, {"unexplained": ["x"]}), [])

    def net(self, order_a=1, order_b=2, neg=False, wire=True):
        nodes = [{"id": "1", "kind": "in_var", "expr": "A", "order": None, "pos": (0, 0)},
                 {"id": "2", "kind": "block", "type": "AND", "instance": None, "order": order_a, "pos": (5, 0)},
                 {"id": "3", "kind": "block", "type": "OR", "instance": None, "order": order_b, "negated": neg},
                 {"id": "4", "kind": "out_var", "expr": "Y"}]
        wires = [{"from": ("1", "out"), "to": ("2", "IN1")}, {"from": ("3", "OUT"), "to": ("4", "in")}]
        if wire:
            wires.append({"from": ("2", "OUT"), "to": ("3", "IN1")})
        return {"kind": "network", "language": "FBD", "nodes": nodes, "wires": wires}

    def test_network_bodies(self):
        same = ci.check_pair(self.net(), dict(self.net(), nodes=[dict(x, id=x["id"] + "0", pos=(9, 9))
                                                               for x in self.net()["nodes"]],
                                            wires=[{"from": (w["from"][0] + "0", w["from"][1]),
                                                    "to": (w["to"][0] + "0", w["to"][1])}
                                                   for w in self.net()["wires"]]), None)
        self.assertEqual(same, [], "ids and positions are not a change")
        fails = ci.check_pair(self.net(), self.net(neg=True), None)
        self.assertIn("the network's elements, connections, execution order changed and no change was reported",
                      fails)
        self.assertEqual(len([f for f in fails if "no sentence names it" in f]), 2)
        self.assertIn("connections", ci.check_pair(self.net(), self.net(wire=False), None)[0])
        fails = ci.check_pair(self.net(), self.net(order_a=2, order_b=1), None)
        self.assertEqual(fails, ["the network's execution order changed and no change was reported",
                                 "elements now run in another order and no sentence says so"])
        self.assertEqual(ci.check_pair(self.net(), self.net(order_a=2, order_b=1),
                                       {"elements": {"changed": [{"changes": {"order": 1}}]}}), [])

    def test_ids_inside_nested_fields_are_not_a_change(self):
        def chart(base, body="FillCount := FillCount + 1;"):
            return {"kind": "chart", "language": "SFC", "wires": [], "nodes": [
                {"id": str(base), "kind": "action_block", "pos": [1, 2],
                 "actions": [{"localId": str(base + 1), "qualifier": "N", "name": "OpenValve"},
                             {"localId": str(base + 2), "qualifier": "P", "body": body}]}]}
        self.assertEqual(ci.check_pair(chart(44), chart(1044), None), [])
        self.assertTrue(ci.check_pair(chart(44), chart(1044, "FillCount := 0;"), None))

    def test_cover(self):
        a, b, c = {"n": 1}, {"n": 2}, {"n": 3}
        self.assertEqual(ci.check_cover([a, b], [c], [(a, c), (b, None)]), [])
        self.assertEqual(ci.check_cover([a, b], [c], [(a, c)]), [("old", b)])
        self.assertEqual(ci.check_cover([a], [c], [(a, c), (None, c)]), [("new", c)])


class Rescue(unittest.TestCase):
    """A comparison that finds nothing: the safety net still reports every changed rung."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-net-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_graph_diff_finds_nothing(self):
        real = gd.diff_network
        gd.diff_network = nothing
        try:
            ds = gd.diff_routine(routine("XIC(A)OTE(Y);", "XIC(C)OTE(Z);"), routine("XIC(B)OTE(Y);", "XIC(C)OTE(Z);"))
        finally:
            gd.diff_network = real
        self.assertEqual([(d["old"], d["status"]) for d in ds], [(0, "changed")])
        self.assertTrue(ds[0]["unexplained"])
        md = "\n".join(gd.markdown("R", ds))
        self.assertIn("rung 0: " + SENTENCE, md)
        self.assertIn("the safety net found: XIC(A) was removed or changed and no sentence names it", md)

    def test_reorders_are_said_by_the_comparison_itself(self):
        for a, b in (("XIC(A)XIC(B)OTE(Y);", "XIC(B)XIC(A)OTE(Y);"),
                     ("[XIC(A),XIO(B)]OTE(Y);", "[XIO(B),XIC(A)]OTE(Y);"),
                     ("XIC(A)OTE(X)OTE(Y);", "XIC(A)OTE(Y)OTE(X);"),
                     ("[XIC(A) MOV(1,X),XIC(B)][XIC(C),XIC(D)]OTE(Y);", "[XIC(A) MOV(1,X),XIC(B)][XIC(D),XIC(C)]OTE(Y);")):
            ds = gd.diff_routine(routine(a), routine(b))
            self.assertEqual(len(ds), 1, a)
            self.assertNotIn("unexplained", ds[0], a)
            self.assertIn("Rungstone does not work out whether the result changes", "\n".join(gd.markdown("R", ds)))

    def cli(self, before, after, *extra):
        for side, rungs in (("b", before), ("a", after)):
            os.makedirs(os.path.join(self.tmp, side), exist_ok=True)
            with open(os.path.join(self.tmp, side, "Cell.L5X"), "w", encoding="utf-8") as f:
                f.write(rll_l5x(rungs))
        out = os.path.join(self.tmp, "o", "page.html")
        md = os.path.join(self.tmp, "o", "page.md")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main(["what-changed", os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a"), "--html", out,
                           "-o", md] + list(extra))
        with open(out, encoding="utf-8") as f, open(md, encoding="utf-8") as g:
            return rc, f.read(), g.read()

    def test_report_page_attention_and_exit_code(self):
        before, after = [("XIC(A)OTE(Y);", None)], [("XIC(B)OTE(Y);", None)]
        rc_ok, _, _ = self.cli(before, after)
        real = gd.diff_network
        gd.diff_network = nothing
        try:
            rc, page, md = self.cli(before, after)
        finally:
            gd.diff_network = real
        self.assertEqual(rc, rc_ok)
        self.assertNotEqual(rc, 0)
        self.assertIn(SENTENCE, md)
        att = md.split("## Needs the engineer's attention", 1)[1].split("\n## ", 1)[0]
        self.assertIn("could not say exactly what", att)
        self.assertIn(SENTENCE, page)
        self.assertIn("Rung text before:", page)

    def test_page_matching_finds_nothing(self):
        real = rp.pair_elements

        def blind(o, n, ambiguous=None):
            ids = [x["id"] for x in n["nodes"]]
            return dict((x["id"], ids[k]) for k, x in enumerate(o["nodes"]) if k < len(ids)), set()
        rp.pair_elements = blind
        try:
            m = rp.exact_marks(gm.rll_graph("XIC(A)OTE(Y);", 0), gm.rll_graph("XIC(B)OTE(Y);", 0))
        finally:
            rp.pair_elements = real
        self.assertTrue(m["unexplained"])
        self.assertEqual(m["lines"][0], SENTENCE)
        self.assertTrue(m["items"][0]["rung"])


if __name__ == "__main__":
    unittest.main()
