"""Where a change is placed: PLCopen LD networks, stored execution order values, globals with their
configuration and resource, and the part of an ST line that changed.

Found by running Rungstone on a benchmark of PLC changes (December 2026). The fixtures in
fixtures/plc/plcopen_locators/ were written for Rungstone (README there); they reproduce the causes, not the
benchmark's cases."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F = os.path.join(ROOT, "fixtures", "plc", "plcopen_locators")
BEFORE = os.path.join(F, "Line_before.xml")


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=120)
    return p.returncode, p.stdout + p.stderr


def diff(after, *more):
    rc, out = cli("diff", BEFORE, os.path.join(F, after), "--json", *more)
    return rc, json.loads(out[:out.rindex("}") + 1])


def graph(res, routine="Line"):
    (c,) = [c for c in res["routines"]["changed"] if c["routine"] == routine]
    (d,) = c["graph"]
    return c, d


class LadderNetworks(unittest.TestCase):
    def test_element_and_wires_name_their_network(self):
        rc, res = diff("Line_contact_added.xml")
        self.assertEqual(rc, 1)
        c, d = graph(res)
        self.assertEqual(d["elements"]["added"], [{"element": "contact Guard", "kind": "contact", "network": 2}])
        self.assertEqual(set(d["wire_networks"]["added"] + d["wire_networks"]["removed"]), {2})
        self.assertEqual(sorted(d["network_ids"]["new"]["2"], key=int), ["200", "201", "202", "203", "204", "299"])
        self.assertEqual([x["number"] for h in c["hunks"] for x in h["new"]], ["1.2"])
        rc, md = cli("diff", BEFORE, os.path.join(F, "Line_contact_added.xml"))
        self.assertIn("added `contact Guard` (network 2)", md)
        self.assertIn("wire added (network 2): `contact Level_OK.out -> contact Guard.in`", md)
        self.assertIn("**Changed network 1.2**", md)

    def test_network_added_whole(self):
        rc, res = diff("Line_network_added.xml")
        c, d = graph(res)
        self.assertEqual(d["networks_added"], [2])
        self.assertEqual(set(e["network"] for e in d["elements"]["added"]), {2})
        self.assertEqual([(h["op"], [x["number"] for x in h["new"]]) for h in c["hunks"]], [("added", ["1.2"])])
        rc, md = cli("what-changed", BEFORE, os.path.join(F, "Line_network_added.xml"))
        self.assertEqual(rc, 1)
        self.assertIn("network 2 added: every element in it is new", md)

    def test_two_outputs_in_one_network_are_numbered_apart(self):
        # the ai_change fixture's LD body: one network that writes two coils
        rc, out = cli("diff", "fixtures/plc/ai_change/before", "fixtures/plc/ai_change/after", "--json")
        res = json.loads(out[:out.rindex("}") + 1])
        (c,) = [c for c in res["routines"]["changed"] if c["routine"] == "LD_Infeed"]
        self.assertEqual([x["number"] for h in c["hunks"] for x in h["new"]], ["1.1.1", "1.1.2"])


class StoredExecutionOrder(unittest.TestCase):
    def test_values_as_stored_not_positions(self):
        rc, res = diff("Line_order.xml")
        self.assertEqual(rc, 1)
        c, d = graph(res)
        ch = dict((e["element"], e) for e in d["elements"]["changed"])
        self.assertEqual(ch["coil Pump (set)"]["changes"], {"execution order": {"old": 20, "new": 35}})
        self.assertEqual(ch["coil Pump (set)"]["network"], 2)
        # the reset coil's stored value is the same; it now runs earlier among the elements both versions have
        self.assertEqual(ch["coil Pump (reset)"]["changes"], {"order": {"old": 3, "new": 2}})
        self.assertEqual(ch["coil Pump (reset)"]["stored_order"], 30)
        # the coil is still a writer whose readers are looked up, with no text change of its own
        self.assertEqual([a["tag"] for a in res["affects"]], ["Pump"])
        rc, md = cli("review", BEFORE, os.path.join(F, "Line_order.xml"))
        self.assertIn("The execution order the export stores for coil Pump (set) changed (20 -> 35)", md)
        rc, md = cli("diff", BEFORE, os.path.join(F, "Line_order.xml"))
        self.assertIn("its stored executionOrderId, 30, is the same in both", md)

    def test_a_rewired_twin_keeps_its_stored_order(self):
        # coil X twice; the second is now fed by D instead of B and its executionOrderId goes 20 -> 35. It is
        # matched to its old self across the rewiring and reported with the stored values, not a position
        rc, out = cli("diff", os.path.join(F, "Twin_before.xml"), os.path.join(F, "Twin_rewired.xml"), "--json")
        self.assertEqual(rc, 1)
        res = json.loads(out[:out.rindex("}") + 1])
        (d,) = [c for c in res["routines"]["changed"] if c["routine"] == "P"][0]["graph"]
        self.assertEqual(sorted((e["element"], e["changes"]) for e in d["elements"]["changed"]),
                         [("coil X [<-contact B.out]", {"execution order": {"old": 20, "new": 35}}),
                          ("coil Y", {"execution order": {"old": 30, "new": 25}})])

    def test_renumbering_alone_is_no_change(self):
        with open(BEFORE) as f:
            t = f.read()
        for a, b in (("10", "100"), ("20", "200"), ("30", "300")):
            t = t.replace('executionOrderId="%s"' % a, 'executionOrderId="%s"' % b)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "Line_before.xml")
            with open(p, "w") as f:
                f.write(t)
            rc, out = cli("diff", BEFORE, p)
        self.assertEqual(rc, 0, out)


class GlobalsWithTheirPlace(unittest.TestCase):
    def test_configuration_and_resource(self):
        rc, res = diff("Line_global.xml")
        self.assertEqual(rc, 1)
        self.assertEqual(res["tags"]["changed"], [{"name": "Level_Sensor", "scope": "global:Plant/CPU1",
                                                   "changes": {"address": {"old": "%IW2", "new": "%IW4"}}}])
        self.assertEqual([d["object"] for d in res["declarations"]], ["Plant/CPU1"])
        rc, out = cli("parse", BEFORE, "--json")
        tags = dict((t["name"], t["scope"]) for pr in json.loads(out)["projects"] for t in pr["tags"])
        self.assertEqual((tags["Level_Sensor"], tags["Line_Speed"]), ("global:Plant/CPU1", "global:Plant"))

    def test_same_name_in_two_resources_is_two_variables(self):
        with open(BEFORE) as f:
            t = f.read()
        second = ('<resource name="CPU2"><globalVars><variable name="Level_Sensor" address="%IW8"><type><INT />'
                  '</type></variable></globalVars></resource>')
        a = t.replace("</resource>", "</resource>" + second, 1)
        b = a.replace('address="%IW8"', 'address="%IW9"')
        with tempfile.TemporaryDirectory() as d:
            pa, pb = os.path.join(d, "a.xml"), os.path.join(d, "b.xml")
            for p, x in ((pa, a), (pb, b)):
                with open(p, "w") as f:
                    f.write(x)
            rc, out = cli("diff", pa, pb, "--json")
        res = json.loads(out[:out.rindex("}") + 1])
        self.assertEqual([(x["scope"], x["changes"]) for x in res["tags"]["changed"]],
                         [("global:Plant/CPU2", {"address": {"old": "%IW8", "new": "%IW9"}})])

    def test_same_list_name_in_two_resources(self):
        # a list named GVL_Cell in resource West and in resource East: a change to either is reported, under its own
        # place, and the other list is not touched
        for side, where, old in (("west", "Cells/West/GVL_Cell", "4"), ("east", "Cells/East/GVL_Cell", "6")):
            for cmd in ("diff", "review", "what-changed"):
                rc, out = cli(cmd, os.path.join(F, "Shared_before.xml"), os.path.join(F, "Shared_%s.xml" % side))
                self.assertEqual(rc, 1, (side, cmd, out[:400]))
            rc, out = cli("diff", os.path.join(F, "Shared_before.xml"), os.path.join(F, "Shared_%s.xml" % side), "--json")
            res = json.loads(out[:out.rindex("}") + 1])
            self.assertEqual([(d["object"], [(h["old"][0]["text"].strip(), h["new"][0]["text"].strip())
                                             for h in d["hunks"]]) for d in res["declarations"]],
                             [(where, [("Jam_Limit : INT := %s;" % old, "Jam_Limit : INT := 9;")])])
        rc, out = cli("parse", os.path.join(F, "Shared_before.xml"), "--json")
        self.assertEqual(sorted(t["scope"] for pr in json.loads(out)["projects"] for t in pr["tags"]),
                         ["global:Cells/East/GVL_Cell", "global:Cells/West/GVL_Cell"])

    def changes(self, a, b):
        rc, out = cli("diff", os.path.join(F, a), os.path.join(F, b), "--json")
        res = json.loads(out[:out.rindex("}") + 1])
        tags = dict((k, sorted((t["name"], t["scope"]) for t in res["tags"][k])) for k in ("added", "removed", "changed"))
        decls = [(d["object"], [(h["old"][0]["text"].strip(), h["new"][0]["text"].strip()) for h in d["hunks"]])
                 for d in res["declarations"]]
        return rc, tags, decls

    def test_a_list_keeps_its_identity_when_one_of_its_name_is_added(self):
        # East's GVL_Cell is alone (scope global:GVL_Cell); the new version adds West's GVL_Cell, which names both
        # with their place, and changes East 6 -> 9. The change to East is reported, and East is not re-added
        for cmd in ("diff", "review", "what-changed"):
            rc, out = cli(cmd, os.path.join(F, "Single_east.xml"), os.path.join(F, "Single_east_west_added.xml"))
            self.assertEqual(rc, 1, cmd)
            self.assertIn("9", out)
        rc, tags, decls = self.changes("Single_east.xml", "Single_east_west_added.xml")
        self.assertEqual(tags, {"added": [("Jam_Limit", "global:Cells/West/GVL_Cell")], "removed": [], "changed": []})
        self.assertEqual(decls, [("Cells/East/GVL_Cell", [("Jam_Limit : INT := 6;", "Jam_Limit : INT := 9;")])])

    def test_a_list_keeps_its_identity_when_one_of_its_name_is_removed(self):
        # the mirror: both lists, then West removed while East changes 6 -> 9
        rc, tags, decls = self.changes("Shared_before.xml", "Single_east_changed.xml")
        self.assertEqual(rc, 1)
        self.assertEqual(tags, {"added": [], "removed": [("Jam_Limit", "global:Cells/West/GVL_Cell")], "changed": []})
        self.assertEqual(decls, [("Cells/East/GVL_Cell", [("Jam_Limit : INT := 6;", "Jam_Limit : INT := 9;")])])

    def test_adding_or_removing_the_other_list_alone(self):
        rc, tags, decls = self.changes("Single_east.xml", "Shared_before.xml")
        self.assertEqual((rc, tags, decls), (1, {"added": [("Jam_Limit", "global:Cells/West/GVL_Cell")], "removed": [],
                                                  "changed": []}, []))
        rc, tags, decls = self.changes("Shared_before.xml", "Single_east.xml")
        self.assertEqual((rc, tags, decls), (1, {"added": [], "removed": [("Jam_Limit", "global:Cells/West/GVL_Cell")],
                                                  "changed": []}, []))
        rc, out = cli("parse", os.path.join(F, "Single_east.xml"), "--json")
        (t,) = [t for pr in json.loads(out)["projects"] for t in pr["tags"]]
        self.assertEqual((t["scope"], t["place"]), ("global:GVL_Cell", "Cells/East/GVL_Cell"))

    def test_one_name_stated_twice_in_a_file_is_never_dropped(self):
        # two lists with one name in one resource: an export Rungstone cannot tell apart by place; each is still
        # compared, the second numbered after the first, so a change to either is reported
        with open(os.path.join(F, "Shared_before.xml")) as f:
            t = f.read()
        a = t.replace('<resource name="East">', '<resource name="West">')
        for b, n in ((a.replace('value="4"', 'value="5"'), ""), (a.replace('value="6"', 'value="5"'), " (2)")):
            with tempfile.TemporaryDirectory() as d:
                pa, pb = os.path.join(d, "a.xml"), os.path.join(d, "b.xml")
                for p, x in ((pa, a), (pb, b)):
                    with open(p, "w") as f:
                        f.write(x)
                rc, out = cli("diff", pa, pb, "--json")
            res = json.loads(out[:out.rindex("}") + 1])
            self.assertEqual(rc, 1, out[:400])
            self.assertEqual([d["object"] for d in res["declarations"]], ["GVL_Cell" + n])

    def test_named_gvl_keeps_its_name(self):
        # CODESYS exports a GVL inside a resource's addData: code names it GVL.x, so its name is its scope
        rc, out = cli("parse", "fixtures/plc/ai_change/before/Press_Cell_PLCopen.xml", "--json")
        scopes = set(t["scope"] for pr in json.loads(out)["projects"] for t in pr["tags"])
        self.assertIn("global:GVL", scopes)

    def test_iec_text_configuration(self):
        src = """CONFIGURATION Plant
  VAR_GLOBAL
    Line_Speed : INT := 40;
  END_VAR
  RESOURCE CPU1 ON PLC
    VAR_GLOBAL
      Level_Sensor AT %s : INT;
    END_VAR
    TASK Main(INTERVAL := T#10ms, PRIORITY := 1);
    PROGRAM LineInst WITH Main : Line;
  END_RESOURCE
END_CONFIGURATION
"""
        with tempfile.TemporaryDirectory() as d:
            for side, addr in (("a", "%IW2"), ("b", "%IW4")):
                os.makedirs(os.path.join(d, side))
                with open(os.path.join(d, side, "Plant.st"), "w") as f:
                    f.write(src % addr)
            rc, out = cli("diff", os.path.join(d, "a", "Plant.st"), os.path.join(d, "b", "Plant.st"), "--json")
        res = json.loads(out[:out.rindex("}") + 1])
        self.assertEqual([(x["name"], x["scope"]) for x in res["tags"]["changed"]],
                         [("Level_Sensor", "global:Plant/CPU1")])


class StLineParts(unittest.TestCase):
    def test_each_changed_part_is_named(self):
        rc, res = diff("Line_st.xml")
        (c,) = [c for c in res["routines"]["changed"] if c["routine"] == "Calc"]
        within = [(w["line_new"], ch["old"], ch["new"], ch.get("joined_by"), ch["names"])
                  for h in c["hunks"] for w in h.get("within") or [] for ch in w["changes"]]
        self.assertEqual(within, [(1, "NOT Stop", None, "AND", ["Stop"]),
                                  (2, "100.0", "105.0", None, []),
                                  (5, "NOT Run_Prev", "Run_Prev", None, ["Run_Prev"])])
        for cmd in ("diff", "what-changed"):
            rc, md = cli(cmd, BEFORE, os.path.join(F, "Line_st.xml"))
            self.assertIn("- line 1: `NOT Stop` removed (with the `AND` joining it)", md)
            self.assertIn("- line 2: `100.0` -> `105.0`", md)
            self.assertIn("- line 5: `NOT Run_Prev` -> `Run_Prev`", md)
            # the whole lines are still shown
            self.assertIn("Run_Latch := (Start OR Run_Latch) AND NOT Stop AND Guard;", md)

    def shapes(self, old, new):
        import diff_exports as de
        return de.line_detail([{"number": 1, "text": old}], [{"number": 1, "text": new}])

    def test_shapes(self):
        sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
        (w,) = self.shapes("x := a AND NOT b AND NOT c;", "x := a AND NOT c;")
        self.assertEqual([(c["old"], c["new"], c.get("joined_by")) for c in w["changes"]], [("NOT b", None, "AND")])
        (w,) = self.shapes("t(IN := a AND NOT b, PT := T#2s);", "t(IN := a AND (NOT b OR c), PT := T#2s);")
        self.assertEqual([(c["old"], c["new"]) for c in w["changes"]], [("NOT b", "(NOT b OR c)")])
        (w,) = self.shapes("t(IN := a, PT := T#2s);", "t(IN := a, PT := T#5s);")
        self.assertEqual([(c["old"], c["new"]) for c in w["changes"]], [("T#2s", "T#5s")])
        (w,) = self.shapes("x := (a OR x) AND NOT b AND NOT c AND d;", "x := TRUE;")
        self.assertTrue(w["rewritten"])
        self.assertEqual(self.shapes("x := a;", "x  :=  a;"), [])   # spacing only

    def test_unequal_line_counts_get_no_pairing(self):
        sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
        import diff_exports as de
        self.assertEqual(de.line_detail([{"number": 1, "text": "a := 1;"}],
                                        [{"number": 1, "text": "a := 2;"}, {"number": 2, "text": "b := 1;"}]), [])


if __name__ == "__main__":
    unittest.main()
