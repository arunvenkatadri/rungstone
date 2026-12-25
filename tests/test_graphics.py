"""Exact graphical-logic reading: graph_model.py (L5X RLL/FBD/SFC, SimaticML LAD/FBD/GRAPH, PLCopen LD/FBD/SFC/CFC,
TwinCAT native gaps), graph_svg.py and graphics.py (redrawings), graph_diff.py through diff_exports.py and
review_change.py, and the graph rules in lint.py.

Every expected graph below was written by hand from the fixture files in fixtures/plc/graphical/ and is compared
exactly: the full set of elements and the full set of wires (source element.pin -> target element.pin)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
G = os.path.join(ROOT, "fixtures", "plc", "graphical")
sys.path.insert(0, SCRIPTS)

import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import graph_svg as gs  # noqa: E402
import parse_project as pp  # noqa: E402


def run(script, *args):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script)] + list(args), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if r.returncode:
        raise AssertionError("%s failed: %s" % (script, r.stderr.decode()))
    return r.stdout.decode("utf-8")


def parse(rel):
    return pp.parse_file(os.path.join(G, rel), pp.Ctx([]))


def label(n):
    k = n["kind"]
    name = n.get("operand") or n.get("expr") or n.get("name") or n.get("instance") or n.get("type") or \
        n.get("target") or (n.get("text") or "")[:15]
    t = n.get("type") if k == "block" else None
    return ("%s %s%s" % (k, name, " (%s)" % t if t and t != name else "")).strip()


def topology(net):
    names = {n["id"]: label(n) for n in net["nodes"]}
    nodes = sorted(names.values())
    wires = sorted("%s.%s -> %s.%s" % (names[w["from"][0]], w["from"][1], names[w["to"][0]], w["to"][1])
                   for w in net["wires"])
    return nodes, wires


def graphs(rel):
    out = {}
    for r in parse(rel)["routines"]:
        for net in gd.routine_graphs(r):
            out[(r["name"], str(net.get("number")))] = net
    return out


def texts(rel):
    return {(r["name"], str(n.get("number"))): n.get("text") for r in parse(rel)["routines"] for n in r.get("networks") or []}


class TopologyTests(unittest.TestCase):
    maxDiff = None

    def check(self, net, nodes, wires):
        got_nodes, got_wires = topology(net)
        self.assertEqual(got_nodes, sorted(nodes))
        self.assertEqual(got_wires, sorted(wires))
        self.assertFalse(net.get("gaps"), net.get("gaps"))

    # ---------------- PLCopen XML ----------------
    def test_plcopen_ld(self):
        net = graphs("plcopen/Batch_v1.xml")[("LD_Motor", "1")]
        self.assertEqual((net["kind"], net["language"]), ("body", "LD"))
        self.check(net, ["left_rail", "contact Start", "contact Motor", "contact Stop", "coil Motor", "right_rail"], [
            "left_rail.none -> contact Start.in", "left_rail.none -> contact Motor.in",
            "contact Start.out -> contact Stop.in", "contact Motor.out -> contact Stop.in",
            "contact Stop.out -> coil Motor.in", "coil Motor.out -> right_rail.in"])
        stop = [n for n in net["nodes"] if n.get("operand") == "Stop"][0]
        self.assertTrue(stop["negated"])
        self.assertTrue(net["coords"])

    def test_plcopen_fbd(self):
        net = graphs("plcopen/Batch_v1.xml")[("FBD_Heater", "1")]
        self.assertEqual(net["order"], "export")
        self.check(net, ["block LT", "block AND", "block tDelay (TON)", "comment Heat while belo", "connector HeatOn",
                         "continuation HeatOn", "in_var Fault", "in_var SetPoint", "in_var T#5S", "in_var Temp",
                         "out_var Heater", "out_var Lamp"], [
            "in_var Temp.out -> block LT.IN1", "in_var SetPoint.out -> block LT.IN2",
            "block LT.OUT -> block AND.IN1", "in_var Fault.out -> block AND.IN2",
            "block AND.OUT -> block tDelay (TON).IN", "in_var T#5S.out -> block tDelay (TON).PT",
            "block tDelay (TON).Q -> out_var Heater.in", "block tDelay (TON).Q -> connector HeatOn.in",
            "continuation HeatOn.out -> out_var Lamp.in"])
        and_ = [n for n in net["nodes"] if n.get("type") == "AND"][0]
        self.assertEqual([p["name"] for p in and_["pins"] if p.get("negated")], ["IN2"])

    def test_plcopen_sfc(self):
        net = graphs("plcopen/Batch_v1.xml")[("SFC_Fill", "1")]
        self.assertEqual(net["kind"], "chart")
        self.check(net, ["step Idle", "step Fill", "step Mix", "step Heat", "transition T_Start", "transition T_Full",
                         "transition T_Abort", "transition", "branch", "branch", "branch", "action_block",
                         "jump_step Idle", "jump_step Idle"], [
            "step Idle.out -> transition T_Start.in", "transition T_Start.out -> step Fill.in",
            "step Fill.action -> action_block.in", "step Fill.out -> branch.in",
            "branch.leg1 -> transition T_Full.in", "branch.leg2 -> transition T_Abort.in",
            "transition T_Full.out -> branch.in", "branch.leg1 -> step Mix.in", "branch.leg2 -> step Heat.in",
            "step Mix.out -> branch.leg1", "step Heat.out -> branch.leg2", "branch.out -> transition.in",
            "transition.out -> jump_step Idle.in", "transition T_Abort.out -> jump_step Idle.in"])
        byname = {n.get("name"): n for n in net["nodes"] if n["kind"] == "step"}
        self.assertTrue(byname["Idle"]["initial"])
        self.assertFalse(byname["Fill"].get("initial"))
        branches = sorted((n["branch"], n["flow"]) for n in net["nodes"] if n["kind"] == "branch")
        self.assertEqual(branches, [("selection", "diverge"), ("simultaneous", "converge"), ("simultaneous", "diverge")])

    def test_plcopen_cfc(self):
        net = graphs("plcopen/Batch_v1.xml")[("CFC_Mix", "1")]
        self.assertEqual((net["language"], net["order"]), ("CFC", "export"))
        self.check(net, ["block rtStart (R_TRIG)", "block srRun (SR)", "block tMix (TON)", "in_var Mixing",
                         "in_var StartPB", "in_var StopPB", "in_var T#30S", "out_var MixDone", "out_var Mixing"], [
            "in_var StartPB.out -> block rtStart (R_TRIG).CLK", "block rtStart (R_TRIG).Q -> block srRun (SR).SET1",
            "in_var StopPB.out -> block srRun (SR).RESET", "block srRun (SR).Q1 -> out_var Mixing.in",
            "in_var Mixing.out -> block tMix (TON).IN", "in_var T#30S.out -> block tMix (TON).PT",
            "block tMix (TON).Q -> out_var MixDone.in"])
        order = {label(n): n.get("order") for n in net["nodes"] if n.get("order") is not None}
        self.assertEqual(order, {"block rtStart (R_TRIG)": 0, "block srRun (SR)": 1, "block tMix (TON)": 2,
                                 "out_var Mixing": 3, "out_var MixDone": 4})

    def test_plcopen_texts_follow_export_order(self):
        t = texts("plcopen/Batch_v1.xml")
        self.assertIn("Motor := (Start OR Motor) AND NOT Stop", t[("LD_Motor", "1")])
        self.assertEqual(t[("CFC_Mix", "1")].splitlines()[1:], [
            "R_TRIG rtStart(CLK := StartPB)", "SR srRun(SET1 := rtStart.Q, RESET := StopPB)",
            "TON tMix(IN := Mixing, PT := T#30S)", "Mixing := srRun.Q1", "MixDone := tMix.Q"])
        self.assertIn("TON tDelay(IN := (LT#1.OUT AND NOT Fault), PT := T#5S)", t[("FBD_Heater", "1")])
        self.assertIn("as exported", t[("FBD_Heater", "1")].splitlines()[0])
        self.assertIn("TRANSITION T_Full: Fill [alternative leg1] -> all of (Mix, Heat) WHEN Level >= 80.0",
                      t[("SFC_Fill", "1")])
        self.assertIn("TRANSITION T_Abort: Fill [alternative leg2] -> Idle (jump) WHEN Abort", t[("SFC_Fill", "1")])

    def test_plcopen_ambiguous_divergence_is_a_gap_not_a_guess(self):
        body = """<SFC xmlns="http://www.plcopen.org/xml/tc6_0201">
          <step localId="1" name="A" initialStep="true"><connectionPointOut /></step>
          <selectionDivergence localId="2"><connectionPointIn><connection refLocalId="1" /></connectionPointIn>
            <connectionPointOut /><connectionPointOut /></selectionDivergence>
          <transition localId="3"><connectionPointIn><connection refLocalId="2" /></connectionPointIn>
            <condition><inline name="c1"><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">x</xhtml></ST></inline></condition></transition>
        </SFC>"""
        import xml.etree.ElementTree as ET
        net = gm.plcopen_graph(ET.fromstring(body), "SFC")
        self.assertTrue(net["gaps"])
        self.assertEqual(net["gaps"], ["a connection into 3.in names no output pin of 2 (branch has 2); it is left out"])
        self.assertFalse([w for w in net["wires"] if w["to"][0] == "3"])

    # ---------------- Rockwell L5X ----------------
    def test_l5x_rll(self):
        nets = graphs("rockwell/Mixer_v1.L5X")
        self.check(nets[("Interlocks", "0")], [
            "left_rail", "contact Start_PB", "contact Agitator", "contact Stop_PB", "contact Lid_Closed", "contact Jog",
            "coil Agitator"], [
            "left_rail.out -> contact Start_PB.in", "left_rail.out -> contact Agitator.in",
            "contact Start_PB.out -> contact Stop_PB.in", "contact Agitator.out -> contact Stop_PB.in",
            "contact Stop_PB.out -> contact Lid_Closed.in", "contact Stop_PB.out -> contact Jog.in",
            "contact Lid_Closed.out -> coil Agitator.in", "contact Jog.out -> coil Agitator.in"])
        stop = [n for n in nets[("Interlocks", "0")]["nodes"] if n.get("operand") == "Stop_PB"][0]
        self.assertEqual((stop["type"], stop["negated"]), ("XIO", True))
        self.check(nets[("Interlocks", "1")], ["left_rail", "contact Dose_Done", "block ONS", "block ADD"], [
            "left_rail.out -> contact Dose_Done.in", "contact Dose_Done.out -> block ONS.in", "block ONS.out -> block ADD.in"])

    def test_l5x_rll_bad_rung_is_a_gap(self):
        net = gm.rll_graph("XIC(A)[OTE(B);", 3)
        self.assertTrue(net["gaps"])
        self.assertEqual([n["kind"] for n in net["nodes"]], ["left_rail"])

    def test_l5x_fbd(self):
        nets = graphs("rockwell/Mixer_v1.L5X")
        self.check(nets[("Dosing", "1")], ["block Dose_Timer (TONR)", "comment Dose while the", "connector DoseDone",
                                           "in_var 5000", "in_var Agitator", "out_var Dose_Valve"], [
            "in_var Agitator.out -> block Dose_Timer (TONR).TimerEnable", "in_var 5000.out -> block Dose_Timer (TONR).PRE",
            "block Dose_Timer (TONR).EN -> out_var Dose_Valve.in", "block Dose_Timer (TONR).DN -> connector DoseDone.in"])
        self.check(nets[("Dosing", "2")], ["block Add_01 (ADD)", "continuation DoseDone", "in_var 1.0", "in_var Batch_Count",
                                           "out_var Batch_Count", "out_var Dose_Done"], [
            "continuation DoseDone.out -> out_var Dose_Done.in", "in_var Batch_Count.out -> block Add_01 (ADD).SourceA",
            "in_var 1.0.out -> block Add_01 (ADD).SourceB", "block Add_01 (ADD).Dest -> out_var Batch_Count.in"])
        self.assertIn("Dose_Done := Dose_Timer.DN", texts("rockwell/Mixer_v1.L5X")[("Dosing", "2")])

    def test_l5x_sfc(self):
        net = graphs("rockwell/Mixer_v1.L5X")[("Sequence", "1")]
        self.check(net, ["step Step_Idle", "step Step_Dose", "step Step_Mix", "transition Tran_Start", "transition Tran_Full",
                         "transition Tran_Stop", "transition Tran_MixDone", "branch", "action Action_OpenValve",
                         "stop Stop_Halted"], [
            "step Step_Idle.out -> transition Tran_Start.in", "transition Tran_Start.out -> step Step_Dose.in",
            "step Step_Dose.action -> action Action_OpenValve.in", "step Step_Dose.out -> branch.in",
            "branch.leg1 -> transition Tran_Full.in", "branch.leg2 -> transition Tran_Stop.in",
            "transition Tran_Full.out -> step Step_Mix.in", "transition Tran_Stop.out -> stop Stop_Halted.in",
            "step Step_Mix.out -> transition Tran_MixDone.in", "transition Tran_MixDone.out -> step Step_Idle.in"])
        tr = {n["name"]: n for n in net["nodes"] if n["kind"] == "transition"}
        self.assertEqual(tr["Tran_Full"]["condition"], "Level >= 80.0")

    def test_l5x_safety_sheet_withheld(self):
        pr = parse("rockwell/Mixer_v1.L5X")
        self.assertEqual([e["name"] for e in pr["excluded_safety"]], ["Mixer/Guarding sheet 1"])
        guard = [r for r in pr["routines"] if r["name"] == "Guarding"][0]
        self.assertFalse(any(n.get("graph") for n in guard["networks"]))
        self.assertNotIn("ESTOP_Relay", json.dumps(guard))

    # ---------------- Siemens SimaticML ----------------
    def test_simaticml_lad(self):
        nets = graphs("siemens/FB_Conveyor_LAD_v1.xml")
        self.check(nets[("FB_Conveyor", "1")], ["left_rail", "contact #Start", "contact #Motor", "block O", "contact #Stop",
                                                "contact #JamAlarm", "coil #Motor"], [
            "left_rail.out -> contact #Start.in", "left_rail.out -> contact #Motor.in",
            "contact #Start.out -> block O.in1", "contact #Motor.out -> block O.in2", "block O.out -> contact #Stop.in",
            "contact #Stop.out -> contact #JamAlarm.in", "contact #JamAlarm.out -> coil #Motor.in"])
        self.check(nets[("FB_Conveyor", "2")], ["left_rail", "contact #Jam", "block #JamTimer (TON)", "in_var T#3S",
                                                "coil #JamAlarm"], [
            "left_rail.out -> contact #Jam.in", "contact #Jam.out -> block #JamTimer (TON).IN",
            "in_var T#3S.out -> block #JamTimer (TON).PT", "block #JamTimer (TON).Q -> coil #JamAlarm.in"])
        self.assertFalse(nets[("FB_Conveyor", "1")].get("coords"))

    def test_simaticml_fbd(self):
        nets = graphs("siemens/FC_Pump_FBD.xml")
        self.check(nets[("FC_Pump", "1")], ['block A', 'block O', 'coil "Pump_Run"', 'in_var "Pump_Auto"',
                                            'in_var "Pump_Manual"', 'in_var "Tank_Low"'], [
            'in_var "Pump_Auto".out -> block A.in1', 'in_var "Tank_Low".out -> block A.in2', 'block A.out -> block O.in1',
            'in_var "Pump_Manual".out -> block O.in2', 'block O.out -> coil "Pump_Run".in'])
        f = 'block "FB_FlowScale_DB" (FB_FlowScale)'
        self.check(nets[("FC_Pump", "2")], [f, 'in_var "Flow_Raw"', 'in_var "Pump_Run"', 'in_var 0.25', 'out_var "Flow_Fault"',
                                            'out_var "Flow_Scaled"'], [
            'in_var "Pump_Run".out -> %s.Enable' % f, 'in_var "Flow_Raw".out -> %s.Raw' % f, 'in_var 0.25.out -> %s.Gain' % f,
            '%s.Scaled -> out_var "Flow_Scaled".in' % f, '%s.Fault -> out_var "Flow_Fault".in' % f])
        self.assertIn('"Pump_Run" := (("Pump_Auto" AND NOT "Tank_Low") OR "Pump_Manual")',
                      texts("siemens/FC_Pump_FBD.xml")[("FC_Pump", "1")])

    def test_simaticml_graph(self):
        nets = graphs("siemens/FB_Wash_GRAPH.xml")
        chart = nets[("FB_Wash", "1")]
        self.check(chart, ["step Idle", "step Fill", "step Drain", "transition T_Start", "transition T_Full",
                           "transition T_Empty", "action", "action"], [
            "step Idle.out -> transition T_Start.in", "transition T_Start.out -> step Fill.in",
            "step Fill.action -> action.in", "step Fill.out -> transition T_Full.in", "transition T_Full.out -> step Drain.in",
            "step Drain.action -> action.in", "step Drain.out -> transition T_Empty.in",
            "transition T_Empty.out -> step Idle.in"])
        jump = [w for w in chart["wires"] if w.get("jump")]
        self.assertEqual(len(jump), 1)
        for k, op in (("1.1", "#StartWash"), ("1.2", '"Tank_High"'), ("1.3", "#DrainEmpty")):
            self.check(nets[("FB_Wash", k)], ["left_rail", "contact " + op, "result TrCoil"], [
                "left_rail.out -> contact %s.in" % op, "contact %s.out -> result TrCoil.in" % op])
        t = texts("siemens/FB_Wash_GRAPH.xml")[("FB_Wash", "1")]
        self.assertIn('TRANSITION T_Full: Fill -> Drain WHEN "Tank_High" (network 1.2)', t)
        self.assertIn("TRANSITION T_Empty: Drain -> Idle (jump) WHEN #DrainEmpty (network 1.3)", t)

    # ---------------- TwinCAT native ----------------
    def test_twincat_native_graphical_is_reported_not_guessed(self):
        pr = parse("twincat/FB_Lamp_LD.TcPOU")
        r = pr["routines"][0]
        self.assertTrue(r["graph_gaps"])
        self.assertIn("PLCopen XML", r["graph_gaps"][0])
        self.assertFalse(any(n.get("graph") for n in r.get("networks") or []))
        self.assertTrue(any("serialized object archive" in w for w in pr["warnings"]))


class RefsTests(unittest.TestCase):
    def test_signal_flow_refs(self):
        r = [r for r in parse("plcopen/Batch_v1.xml")["routines"] if r["name"] == "FBD_Heater"][0]
        refs = r["networks"][0]["refs"]
        acc = {(x["tag"], x["access"]) for x in refs}
        for want in (("Temp", "read"), ("SetPoint", "read"), ("Fault", "read"), ("Heater", "write"), ("Lamp", "write"),
                     ("tDelay", "write")):
            self.assertIn(want, acc)
        self.assertNotIn(("T#5S", "read"), acc)

    def test_dependency_map_uses_graph(self):
        out = json.loads(run("dependency_map.py", "--plc", os.path.join(G, "siemens", "FC_Pump_FBD.xml")))
        tags = {t["tag"]: t for t in out["tags"]}
        self.assertTrue(tags['"Pump_Run"']["writers"])
        self.assertTrue(tags['"Pump_Run"']["readers"])
        self.assertTrue(tags['"Tank_Low"']["readers"])


class DiffTests(unittest.TestCase):
    def diff(self, a, b, *extra):
        return json.loads(run("diff_exports.py", os.path.join(G, a), os.path.join(G, b), *extra))

    def graph_of(self, res, routine):
        return [c for c in res["routines"]["changed"] if c["routine"].split("/")[-1] == routine][0]["graph"]

    def test_plcopen_graph_diff(self):
        res = self.diff("plcopen/Batch_v1.xml", "plcopen/Batch_v2.xml")
        ld = self.graph_of(res, "LD_Motor")[0]
        self.assertEqual([e["element"] for e in ld["elements"]["removed"]], ["contact Stop"])
        self.assertIn("contact Stop.out -> coil Motor.in", ld["wires"]["removed"])
        self.assertIn("contact Start.out -> coil Motor.in", ld["wires"]["added"])
        fbd = self.graph_of(res, "FBD_Heater")[0]
        ch = {e["element"]: e["changes"] for e in fbd["elements"]["changed"]}
        self.assertEqual(ch["block tDelay"]["parameter PT"], {"old": "T#5S", "new": "T#3S"})
        self.assertIn("output HeatTime", [e["element"] for e in fbd["elements"]["added"]])
        self.assertIn("block LT", fbd["moved"][0])
        sfc = self.graph_of(res, "SFC_Fill")[0]
        added = [e["element"] for e in sfc["elements"]["added"]]
        self.assertIn("step Drain", added)
        self.assertIn("transition T_Drained", added)
        cond = {e["element"]: e["changes"] for e in sfc["elements"]["changed"]}
        self.assertEqual(cond["transition T_Full"]["condition"], {"old": "Level >= 80.0", "new": "Level >= 85.0"})
        cfc = self.graph_of(res, "CFC_Mix")[0]
        # reported with the executionOrderId values the export stores (2 and 3 here), not Rungstone's positions
        orders = {e["element"]: e["changes"]["execution order"] for e in cfc["elements"]["changed"]}
        self.assertEqual(orders, {"block tMix": {"old": 2, "new": 3}, "output Mixing": {"old": 3, "new": 2}})
        self.assertFalse([e for e in cfc["elements"]["changed"] if "order" in e["changes"]])
        self.assertEqual(cfc["wires"], {"added": [], "removed": []})
        for c in res["routines"]["changed"]:
            self.assertNotIn("content_digest", c.get("meta") or {})

    def test_l5x_graph_diff(self):
        res = self.diff("rockwell/Mixer_v1.L5X", "rockwell/Mixer_v2.L5X")
        rll = self.graph_of(res, "Interlocks")[0]
        self.assertEqual([e["element"] for e in rll["elements"]["removed"]], ["contact Jog"])
        fbd = self.graph_of(res, "Dosing")[0]
        ch = {e["element"]: e["changes"] for e in fbd["elements"]["changed"]}
        self.assertEqual(ch["block Dose_Timer"]["parameter PRE"], {"old": "5000", "new": "3000"})
        self.assertIn("block Dose_Timer.DN -> output Dose_Valve.in", fbd["wires"]["added"])
        self.assertIn("block Dose_Timer.EN -> output Dose_Valve.in", fbd["wires"]["removed"])
        self.assertNotIn("Guarding", json.dumps(res["routines"]["changed"]))

    def test_simaticml_graph_diff_inserted_network(self):
        res = self.diff("siemens/FB_Conveyor_LAD_v1.xml", "siemens/FB_Conveyor_LAD_v2.xml")
        g = self.graph_of(res, "FB_Conveyor")
        status = [(d["status"], d.get("old"), d.get("new")) for d in g]
        self.assertIn(("added", None, 2), status)
        net1 = [d for d in g if d.get("old") == 1][0]
        self.assertEqual([e["element"] for e in net1["elements"]["removed"]], ["contact #JamAlarm"])
        timer = [d for d in g if d.get("old") == 2][0]
        self.assertEqual(timer["new"], 3)
        ch = {e["element"]: e["changes"] for e in timer["elements"]["changed"]}
        self.assertEqual(ch["block #JamTimer"]["parameter PT"], {"old": "T#3S", "new": "T#5S"})

    def test_side_by_side_svgs_only_in_svg_dir(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "svg")
            res = self.diff("plcopen/Batch_v1.xml", "plcopen/Batch_v2.xml", "--svg-dir", out)
            files = sorted(os.listdir(out))
            self.assertEqual(files, ["diff_CFC_Mix_1.svg", "diff_FBD_Heater_1.svg", "diff_LD_Motor_1.svg", "diff_SFC_Fill_1.svg"])
            self.assertEqual(sorted(os.listdir(d)), ["svg"])
            with open(os.path.join(out, "diff_LD_Motor_1.svg"), encoding="utf-8") as f:
                svg = f.read()
            self.assertIn("not the vendor editor view", svg)
            self.assertIn(gs.COLORS["removed"][0], svg)
            self.assertTrue(res["drawings"])

    def test_markdown_lists_graph_changes(self):
        with tempfile.TemporaryDirectory() as d:
            md = os.path.join(d, "d.md")
            run("diff_exports.py", os.path.join(G, "plcopen/Batch_v1.xml"), os.path.join(G, "plcopen/Batch_v2.xml"), "--md", md)
            with open(md, encoding="utf-8") as f:
                text = f.read()
        self.assertIn("Graph changes (element by element, wire by wire)", text)
        self.assertIn("parameter PT", text)


class ReviewTests(unittest.TestCase):
    def review(self, a, b):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.json")
            run("review_change.py", os.path.join(G, a), os.path.join(G, b), "-o", p)
            with open(p, encoding="utf-8") as f:
                return json.load(f)

    def test_review_questions_from_graph(self):
        rv = self.review("plcopen/Batch_v1.xml", "plcopen/Batch_v2.xml")
        qs = [(q["category"], q["question"]) for q in rv["questions"]]
        text = json.dumps(qs)
        self.assertIn("`Stop` was removed from this body", text)
        self.assertIn("Parameter `PT` of block tDelay changed (T#5S -> T#3S)", text)
        self.assertIn("The execution order the export stores for block tMix changed (2 -> 3)", text)
        self.assertIn("What drives coil Motor (input in) changed: `(Start OR Motor) AND NOT Stop` before, `(Start OR Motor)` now", text)
        self.assertIn("step Drain was added to the sequence", text)
        self.assertIn("The condition of transition T_Full changed", text)
        # the catch-all question stays: rules can miss a change, so a person compares in the vendor software
        graphical = [q for c, q in qs if c == "graphical"]
        self.assertEqual(len(graphical), 4)   # one per changed graphical POU
        self.assertTrue(all("compared both versions" in q for q in graphical))

    def test_review_l5x_preset(self):
        rv = self.review("rockwell/Mixer_v1.L5X", "rockwell/Mixer_v2.L5X")
        text = json.dumps(rv["questions"])
        self.assertIn("Parameter `PRE` of block Dose_Timer changed (5000 -> 3000)", text)
        self.assertIn("`Jog` was removed", text)


class LintTests(unittest.TestCase):
    def test_read_before_write_from_export_order(self):
        out = json.loads(run("lint.py", os.path.join(G, "plcopen", "Batch_v1.xml")))
        f = [x for x in out["findings"] if x["rule"] == "graph_read_before_write"]
        self.assertEqual([(x["where"], x["detail"]) for x in f],
                         [("CFC_Mix body 1", "Mixing is read at order 2 and written at order 3.")])
        out2 = json.loads(run("lint.py", os.path.join(G, "plcopen", "Batch_v2.xml")))
        self.assertFalse([x for x in out2["findings"] if x["rule"] == "graph_read_before_write"])

    def test_chart_rules(self):
        import lint
        net = {"kind": "chart", "nodes": [
            {"id": "1", "kind": "step", "name": "A"}, {"id": "2", "kind": "transition", "name": "T1"},
            {"id": "3", "kind": "step", "name": "B"}, {"id": "4", "kind": "step", "name": "Orphan"},
            {"id": "5", "kind": "transition", "name": "T2", "condition": "x"}],
            "wires": [{"from": ["1", "out"], "to": ["2", "in"]}, {"from": ["2", "out"], "to": ["3", "in"]},
                      {"from": ["4", "out"], "to": ["5", "in"]}]}
        rules = sorted((f["rule"], f["detail"]) for f in lint.lint_chart("X chart 1", net))
        self.assertEqual(rules, [("sfc_dead_end_step", "step B"), ("sfc_initial_step", "0 initial steps."),
                                 ("sfc_transition_no_condition", "transition T1")])
        net["nodes"][0]["initial"] = True
        rules = sorted((f["rule"], f["detail"]) for f in lint.lint_chart("X chart 1", net))
        self.assertIn(("sfc_unreachable_step", "step Orphan"), rules)
        self.assertNotIn("sfc_initial_step", [r for r, _ in rules])

    def test_fixture_charts_are_clean_and_gaps_not_assessed(self):
        out = json.loads(run("lint.py", os.path.join(G, "rockwell", "Mixer_v1.L5X"), os.path.join(G, "siemens", "FB_Wash_GRAPH.xml"),
                             os.path.join(G, "twincat", "FB_Lamp_LD.TcPOU")))
        self.assertFalse([x for x in out["findings"] if x["rule"].startswith("sfc_")])
        names = [x["name"] for x in out["not_assessed"]]
        self.assertIn("FB_Lamp_LD", names)
        self.assertIn("Mixer/Guarding sheet 1", names)


class DrawingTests(unittest.TestCase):
    def test_graphics_cli(self):
        with tempfile.TemporaryDirectory() as d:
            res = json.loads(run("graphics.py", G, "-o", d))
            files = os.listdir(d)
            self.assertIn("graph.json", files)
            self.assertIn("index.md", files)
            svgs = [f for f in files if f.endswith(".svg")]
            self.assertEqual(len(svgs), res["networks"])
            self.assertEqual(len(files), res["written"])
            self.assertIn("Batch_v1_LD_Motor_1.svg", svgs)
            self.assertIn("Batch_v2_LD_Motor_1.svg", svgs)
            self.assertEqual(res["excluded_safety"], ["Mixer/Guarding sheet 1"])
            for f in svgs:
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    s = fh.read()
                self.assertIn("Redrawing by Rungstone - not the vendor editor view", s)
                self.assertNotIn("<script", s)
                self.assertNotIn("ESTOP", s)
            with open(os.path.join(d, "graph.json"), encoding="utf-8") as fh:
                g = json.load(fh)
            self.assertEqual(g["schema"], "rungstone/graph@1")
            with open(os.path.join(d, "index.md"), encoding="utf-8") as fh:
                idx = fh.read()
            self.assertIn("serialized object archive", idx)

    def test_layout_label(self):
        nets = graphs("plcopen/Batch_v1.xml")
        self.assertIn("positions from the export", gs.render(nets[("LD_Motor", "1")], "LD_Motor", "Batch_v1.xml"))
        sml = graphs("siemens/FC_Pump_FBD.xml")[("FC_Pump", "1")]
        self.assertIn("layout computed by Rungstone", gs.render(sml, "FC_Pump", "FC_Pump_FBD.xml"))

    def test_render_is_deterministic(self):
        net = graphs("siemens/FB_Wash_GRAPH.xml")[("FB_Wash", "1")]
        self.assertEqual(gs.render(net, "FB_Wash", "x"), gs.render(net, "FB_Wash", "x"))


class WorkbenchTests(unittest.TestCase):
    def test_workbench_reads_graphics(self):
        sys.path.insert(0, os.path.join(SCRIPTS, "_shared", "workbench"))
        sys.path.insert(0, os.path.join(SCRIPTS, "_shared"))
        import server
        with tempfile.TemporaryDirectory() as d:
            gdir = os.path.join(d, "graphics")
            os.makedirs(gdir)
            with open(os.path.join(gdir, "LD_1.svg"), "w") as f:
                f.write("<svg/>")
            with open(os.path.join(gdir, "diff_LD_1.svg"), "w") as f:
                f.write("<svg/>")
            with open(os.path.join(gdir, "big.svg"), "w") as f:
                f.write("<svg>" + " " * (server.GRAPHIC_MAX + 1) + "</svg>")
            with open(os.path.join(gdir, "notes.txt"), "w") as f:
                f.write("x")
            out = {g["name"]: g for g in server.graphics(d)}
            self.assertEqual(sorted(out), ["LD_1.svg", "big.svg", "diff_LD_1.svg"])
            self.assertTrue(out["diff_LD_1.svg"]["diff"])
            self.assertFalse(out["LD_1.svg"]["diff"])
            self.assertIn("skipped", out["big.svg"])
            self.assertNotIn("svg", out["big.svg"])


# ----------------------------------------------------------------------------------------------------------------
# Regression tests from the independent review of this change: every adversarial input it used is rebuilt here.
# ----------------------------------------------------------------------------------------------------------------

from _shared import safe_xml  # noqa: E402
import lint  # noqa: E402
import re as _re  # noqa: E402
import time as _time  # noqa: E402


def X(text):
    return safe_xml.fromstring(text)


def text_of_net(net, nets=None):
    return gm.describe(nets or [net], net)[0]


def variant(rel, edit, d, name):
    with open(os.path.join(G, rel), encoding="utf-8") as f:
        src = f.read()
    out = edit(src)
    assert out != src, "the edit did not change the fixture"
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(out)
    return p


def review_q(a, b):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "r.json")
        run("review_change.py", a, b, "-o", p)
        with open(p, encoding="utf-8") as f:
            return json.load(f)["questions"]


REWIRE = ('<variable formalParameter="IN1"><connectionPointIn><connection refLocalId="12" formalParameter="OUT" /></connectionPointIn></variable>',
          '<variable formalParameter="IN1"><connectionPointIn><connection refLocalId="10" /></connectionPointIn></variable>')
RLL_A = "[XIC(Start_PB) ,XIC(Agitator) ]XIO(Stop_PB)XIC(Lid_Closed)OTE(Agitator);"
RLL_C = "[XIC(Start_PB) ,XIC(Agitator) ][XIO(Stop_PB),XIC(Jog)]XIC(Lid_Closed)OTE(Agitator);"
RLL_FIX = "[XIC(Start_PB) ,XIC(Agitator) ]XIO(Stop_PB)[XIC(Lid_Closed) ,XIC(Jog) ]OTE(Agitator);"


class ReviewRegressionTests(unittest.TestCase):
    """Blocker: a rewired pin or a parallel leg that bypasses an interlock must raise a question, and the review must
    never ask less than the content-digest path did."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_rewired_pin_asks_and_keeps_catch_all(self):
        b = variant("plcopen/Batch_v1.xml", lambda s: s.replace(*REWIRE), self.d, "rewire.xml")
        qs = review_q(os.path.join(G, "plcopen/Batch_v1.xml"), b)
        cats = [q["category"] for q in qs]
        self.assertIn("graphical", cats)
        drives = [q["question"] for q in qs if q["question"].startswith("What drives block tDelay (input IN)")]
        self.assertEqual(len(drives), 1)
        self.assertIn("`Temp`", drives[0])
        self.assertIn("no longer reads `LT#1.OUT`", drives[0])
        self.assertFalse([q for q in qs if q["question"].startswith("A time value changed")])

    def test_parallel_leg_bypassing_stop_asks(self):
        a = variant("rockwell/Mixer_v1.L5X", lambda s: s.replace(RLL_FIX, RLL_A), self.d, "rll_a.L5X")
        c = variant("rockwell/Mixer_v1.L5X", lambda s: s.replace(RLL_FIX, RLL_C), self.d, "rll_c.L5X")
        qs = [q["question"] for q in review_q(a, c)]
        self.assertTrue([q for q in qs if q.startswith("`Jog` was added") and "bypass" in q])
        self.assertTrue([q for q in qs if "What drives coil Agitator" in q and "(NOT Stop_PB OR Jog)" in q])

    def test_execution_order_renumbering_is_not_a_change(self):
        def shift(s):
            return _re.sub(r'executionOrderId="(\d+)"', lambda m: 'executionOrderId="%d"' % (int(m.group(1)) + 10), s)
        b = variant("plcopen/Batch_v1.xml", shift, self.d, "order.xml")
        res = json.loads(run("diff_exports.py", os.path.join(G, "plcopen/Batch_v1.xml"), b))
        self.assertEqual(res["routines"]["changed"], [])
        self.assertEqual(review_q(os.path.join(G, "plcopen/Batch_v1.xml"), b), [])

    def test_inserted_block_does_not_reorder_the_others(self):
        base = [fbd_iv(1, "A"), fbd_iv(2, "B"), fbd_blk(10, "AND", [("IN1", 1), ("IN2", 2)], 0), fbd_ov(20, "Q", 10, "OUT", 1)]
        ins = [fbd_iv(1, "A"), fbd_iv(2, "B"), fbd_iv(3, "C"), fbd_blk(9, "NOT", [("IN", 3)], 0),
               fbd_blk(10, "AND", [("IN1", 1), ("IN2", 2)], 1), fbd_ov(20, "Q", 10, "OUT", 2), fbd_ov(21, "R", 9, "OUT", 3)]
        d = gd.diff_network(fbd(base), fbd(ins))
        self.assertEqual(d["elements"]["changed"], [])

    def test_id_renumbering_changes_no_text_and_asks_nothing(self):
        def renum(s):
            return _re.sub(r'(localId|refLocalId)="(\d+)"', lambda m: '%s="%d"' % (m.group(1), int(m.group(2)) + 1000), s)
        b = variant("plcopen/Batch_v1.xml", renum, self.d, "renum.xml")
        res = json.loads(run("diff_exports.py", os.path.join(G, "plcopen/Batch_v1.xml"), b))
        self.assertEqual(res["routines"]["changed"], [])
        self.assertEqual(res["routines"]["added"], [])
        self.assertEqual(res["routines"]["removed"], [])
        self.assertEqual(review_q(os.path.join(G, "plcopen/Batch_v1.xml"), b), [])

    def test_jump_target_change_asks(self):
        a = fbd([fbd_iv(1, "Fault"), '<jump localId="5" label="M1"><position x="1" y="1"/><connectionPointIn><connection refLocalId="1"/></connectionPointIn></jump>'])
        b = fbd([fbd_iv(1, "Fault"), '<jump localId="5" label="M2"><position x="1" y="1"/><connectionPointIn><connection refLocalId="1"/></connectionPointIn></jump>'])
        d = gd.diff_network(a, b)
        self.assertEqual([e["element"] for e in d["elements"]["added"]], ["jump M2"])
        import review_change as rc
        rv = rc.Review()
        rc.review_graph(rv, "R", {"graph": [dict(d, status="changed", old=1, new=1, kind="body")]}, {})
        qs = [q["question"] for q in rv.items]
        self.assertTrue([q for q in qs if q.startswith("jump M2 was added")])
        self.assertTrue([q for q in qs if q.startswith("jump M1 was removed")])


def fbd(elems, lang="FBD"):
    return gm.plcopen_graph(X("<%s>%s</%s>" % (lang, "".join(elems), lang)), lang)


def fbd_iv(i, e):
    return '<inVariable localId="%s"><position x="0" y="0"/><connectionPointOut/><expression>%s</expression></inVariable>' % (i, e)


def fbd_blk(i, t, ins, order=None, outs=("OUT",)):
    s = '<block localId="%s" typeName="%s"%s><position x="5" y="5"/><inputVariables>' % (
        i, t, ' executionOrderId="%s"' % order if order is not None else "")
    for fp, src in ins:
        s += '<variable formalParameter="%s"><connectionPointIn><connection refLocalId="%s"/></connectionPointIn></variable>' % (fp, src)
    s += '</inputVariables><inOutVariables/><outputVariables>' + "".join(
        '<variable formalParameter="%s"><connectionPointOut/></variable>' % o for o in outs) + '</outputVariables></block>'
    return s


def fbd_ov(i, e, src, pin=None, order=None):
    return '<outVariable localId="%s"%s><position x="9" y="9"/><connectionPointIn><connection refLocalId="%s"%s/></connectionPointIn><expression>%s</expression></outVariable>' % (
        i, ' executionOrderId="%s"' % order if order is not None else "", src, ' formalParameter="%s"' % pin if pin else "", e)


P = '<position x="1" y="1"/>'


class ReaderRegressionTests(unittest.TestCase):
    """Nothing is dropped or misread silently: each construct is read, or listed as a gap."""

    def test_plcopen_order_only_when_fully_defined(self):
        zero = fbd([fbd_iv(1, "A"), fbd_iv(3, "G"), fbd_blk(10, "AND", [("IN1", 1), ("IN2", 3)], 0),
                    fbd_blk(11, "OR", [("IN1", 10)], 0), fbd_ov(20, "Q", 11, "OUT", 0)])
        self.assertEqual(zero["order"], "partial")
        self.assertNotIn("as exported", text_of_net(zero))
        some = fbd([fbd_iv(1, "A"), fbd_blk(10, "NOT", [("IN", 1)], 1), fbd_ov(20, "Q", 10, "OUT")])
        self.assertEqual(some["order"], "partial")
        full = fbd([fbd_iv(1, "A"), fbd_blk(10, "NOT", [("IN", 1)], 1), fbd_ov(20, "Q", 10, "OUT", 2)])
        self.assertEqual(full["order"], "export")
        none = fbd([fbd_iv(1, "A"), fbd_blk(10, "NOT", [("IN", 1)]), fbd_ov(20, "Q", 10, "OUT")])
        self.assertNotIn("order", none)

    def test_plcopen_negated_output_and_edge_input(self):
        blk = ('<block localId="10" typeName="AND"><position x="1" y="1"/><inputVariables><variable formalParameter="IN1" edge="rising">'
               '<connectionPointIn><connection refLocalId="1"/></connectionPointIn></variable></inputVariables><inOutVariables/>'
               '<outputVariables><variable formalParameter="OUT" negated="true"><connectionPointOut/></variable></outputVariables></block>')
        g = fbd([fbd_iv(1, "A"), blk, fbd_ov(20, "Q", 10, "OUT")])
        self.assertIn("Q := NOT (R_EDGE(A))", text_of_net(g))
        inst = ('<block localId="10" typeName="TON" instanceName="t1"><position x="1" y="1"/><inputVariables><variable formalParameter="IN">'
                '<connectionPointIn><connection refLocalId="1"/></connectionPointIn></variable></inputVariables><inOutVariables/>'
                '<outputVariables><variable formalParameter="Q" negated="true"><connectionPointOut/></variable></outputVariables></block>')
        g = fbd([fbd_iv(1, "A"), inst, fbd_ov(20, "Q", 10, "Q")])
        self.assertIn("Q := NOT t1.Q", text_of_net(g))

    def test_plcopen_inout_negations_kept_apart(self):
        io = ('<inOutVariable localId="5" negatedIn="true"><position x="1" y="1"/><connectionPointIn><connection refLocalId="1"/>'
              '</connectionPointIn><connectionPointOut/><expression>V</expression></inOutVariable>')
        g = fbd([fbd_iv(1, "A"), io, fbd_ov(20, "Q", 5)])
        t = text_of_net(g)
        self.assertIn("V := NOT A", t)
        self.assertIn("Q := V", t)

    def test_plcopen_sfc_macro_step_negated_and_graphical_conditions(self):
        body = X('''<SFC><step localId="1" name="Init" initialStep="true">%s<connectionPointOut/></step>
<transition localId="2">%s<connectionPointIn><connection refLocalId="1"/></connectionPointIn><connectionPointOut/><condition negated="true"><inline name="c"><FBD><inVariable localId="90"><position x="0" y="0"/><connectionPointOut/><expression>Ready</expression></inVariable></FBD></inline></condition></transition>
<macroStep localId="3" name="Sub">%s<connectionPointIn><connection refLocalId="2"/></connectionPointIn><connectionPointOut/><connectionPointOutAction/><body><SFC><step localId="100" name="Inner" initialStep="true"><position x="0" y="0"/></step></SFC></body></macroStep>
<actionBlock localId="5">%s<connectionPointIn><connection refLocalId="3"/></connectionPointIn><action localId="6" qualifier="L" duration="T#10S"><reference name="Fill"/></action></actionBlock>
<transition localId="8">%s<connectionPointIn><connection refLocalId="3"/></connectionPointIn><connectionPointOut/><condition negated="true"><inline name="d"><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">Done</xhtml></ST></inline></condition></transition>
<jumpStep localId="9" targetName="Init">%s<connectionPointIn><connection refLocalId="8"/></connectionPointIn></jumpStep></SFC>''' % (P, P, P, P, P, P))
        extra = []
        g = gm.plcopen_graph(body, "SFC", 1, extra)
        self.assertEqual(g["gaps"], ["transition 2 has an inline condition in FBD, which is not read"])
        self.assertEqual(len(extra), 1)
        self.assertEqual(extra[0]["number"], "1.1")
        self.assertEqual([n.get("name") for n in extra[0]["nodes"]], ["Inner"])
        t = text_of_net(g, [g] + extra)
        self.assertIn("MACRO STEP Sub (body: network 1.1)", t)
        self.assertIn("  ACTION L Fill T#10S", t)
        self.assertIn("WHEN NOT Done", t)
        self.assertIn("WHEN NOT (<condition not read from the export>)", t)
        self.assertEqual(lint.lint_chart("x", g), [])

    def test_plcopen_macro_step_body_through_parse(self):
        old = ('<step localId="37" name="Mix" height="30" width="80"><position x="20" y="260" /><connectionPointIn>'
               '<connection refLocalId="36" formalParameter="leg1" /></connectionPointIn><connectionPointOut /></step>')
        new = ('<macroStep localId="37" name="Mix" height="30" width="80"><position x="20" y="260" /><connectionPointIn>'
               '<connection refLocalId="36" formalParameter="leg1" /></connectionPointIn><connectionPointOut />'
               '<body><SFC><step localId="500" name="Stir" initialStep="true"><position x="0" y="0" /></step></SFC></body></macroStep>')
        with tempfile.TemporaryDirectory() as d:
            p = variant("plcopen/Batch_v1.xml", lambda s: s.replace(old, new), d, "macro.xml")
            r = [r for r in pp.parse_file(p, pp.Ctx([]))["routines"] if r["name"] == "SFC_Fill"][0]
            nums = [str(n.get("number")) for n in r["networks"]]
            self.assertEqual(nums, ["1", "1.1"])
            self.assertIn("MACRO STEP Mix (body: network 1.1)", r["networks"][0]["text"])
            self.assertIn("STEP Stir (initial)", r["networks"][1]["text"])

    def test_plcopen_unknown_children_are_gaps(self):
        blk = fbd_blk(10, "NOT", [("IN", 1)]).replace("<inputVariables>", "<vendorThing/><inputVariables>")
        g = fbd([fbd_iv(1, "A"), blk, fbd_ov(20, "Q", 10, "OUT")])
        self.assertEqual(g["gaps"], ["<block> 10 holds <vendorThing>, which is not read"])

    def test_plcopen_ambiguous_legs_do_not_fire_reachability(self):
        g = gm.plcopen_graph(X('''<SFC><step localId="1" name="S0" initialStep="true">%s<connectionPointOut/></step>
<selectionDivergence localId="2">%s<connectionPointIn><connection refLocalId="1"/></connectionPointIn><connectionPointOut/><connectionPointOut/></selectionDivergence>
<transition localId="3">%s<connectionPointIn><connection refLocalId="2"/></connectionPointIn><connectionPointOut/><condition><inline name="a"><ST>A</ST></inline></condition></transition>
<step localId="6" name="S1">%s<connectionPointIn><connection refLocalId="3"/></connectionPointIn><connectionPointOut/></step></SFC>''' % (P, P, P, P)), "SFC")
        self.assertTrue(g["gaps"])
        self.assertEqual(lint.lint_chart("x", g), [])

    def test_l5x_step_and_action_presets_and_bool_tag_transition(self):
        g = gm.l5x_sfc_graph(X('''<SFCContent>
<Step ID="0" X="1" Y="1" Operand="S0" InitialStep="true" PresetUsesExpr="true"><Preset><STContent><Line Number="0">T1_PRE*2</Line></STContent></Preset>
<Action ID="5" Operand="Act" Qualifier="L" PresetUsesExpr="true"><Preset><STContent><Line Number="0">Dur</Line></STContent></Preset><Body><STContent><Line Number="0">X:=1;</Line></STContent></Body></Action></Step>
<Transition ID="1" X="1" Y="2" Operand="T_Bool"/>
<Step ID="2" X="1" Y="3" Operand="S1"/>
<DirectedLink FromID="0" ToID="1"/><DirectedLink FromID="1" ToID="2"/><DirectedLink FromID="2" ToID="0"/>
</SFCContent>'''))
        self.assertNotIn("gaps", g)
        text, refs = gm.describe([g], g)
        self.assertIn("STEP S0 (initial) [Preset := T1_PRE*2]", text)
        self.assertIn("  ACTION L Act Dur: X:=1;", text)
        self.assertIn("WHEN T_Bool (its BOOL tag, set elsewhere)", text)
        acc = {(r["tag"], r["access"]) for r in refs}
        for want in (("T_Bool", "read"), ("T1_PRE", "read"), ("Dur", "read")):
            self.assertIn(want, acc)
        self.assertEqual(lint.lint_chart("x", g), [])

    def test_l5x_unknown_children_are_gaps(self):
        nets = gm.l5x_fbd_graphs(X('<FBDContent><Sheet Number="1"><Block ID="1" X="1" Y="1" Type="TONR" Operand="t"><Odd/></Block></Sheet></FBDContent>'))
        self.assertEqual(nets[0]["gaps"], ["<Block> 1 holds <Odd>, which is not read"])
        g = gm.l5x_sfc_graph(X('<SFCContent><Step ID="0" X="1" Y="1" Operand="S0" InitialStep="true"><Odd/></Step></SFCContent>'))
        self.assertEqual(g["gaps"], ["<Step> S0 holds <Odd>, which is not read"])

    def test_simaticml_jump_label_disabled_eno_and_open_input(self):
        A = lambda u, n: '<Access Scope="GlobalVariable" UId="%s"><Symbol><Component Name="%s"/></Symbol></Access>' % (u, n)
        fn = X('<FlgNet><Labels><LabelDeclaration UId="40"><Label Name="M1"/></LabelDeclaration></Labels><Parts>%s%s'
               '<Part Name="Contact" UId="22"/><Part Name="Jump" UId="23"><Label Name="M1"/></Part>'
               '<Part Name="Lt" UId="30" DisabledENO="true"><TemplateValue Name="SrcType" Type="Type">Int</TemplateValue></Part></Parts>'
               '<Wires><Wire UId="1"><Powerrail/><NameCon UId="22" Name="in"/><NameCon UId="30" Name="pre"/></Wire>'
               '<Wire UId="2"><IdentCon UId="21"/><NameCon UId="22" Name="operand"/></Wire>'
               '<Wire UId="3"><NameCon UId="22" Name="out"/><NameCon UId="23" Name="en"/></Wire>'
               '<Wire UId="4"><IdentCon UId="24"/><NameCon UId="30" Name="in1"/></Wire>'
               '<Wire UId="5"><OpenCon UId="99"/><NameCon UId="30" Name="in2"/></Wire></Wires></FlgNet>' % (A(21, "Fault"), A(24, "Level")))
        g = gm.flgnet_graph(fn, 1, "LAD", pp.sml_access)
        self.assertNotIn("gaps", g)
        t = text_of_net(g)
        self.assertIn("LABEL M1:", t)
        self.assertIn('JMP M1 IF "Fault"', t)
        self.assertIn("[ENO not evaluated]", t)

    def test_simaticml_unknown_part_child_is_a_gap(self):
        fn = X('<FlgNet><Parts><Part Name="Contact" UId="22"><Mystery/></Part></Parts><Wires/></FlgNet>')
        g = gm.flgnet_graph(fn, 1, "LAD", pp.sml_access)
        self.assertIn("<Part Contact> (UId 22) holds <Mystery>, which is not read", g["gaps"])

    def test_graph_unknown_elements_are_gaps(self):
        g = X('''<Graph><PermanentPreOperations><FlgNet><Parts/><Wires/></FlgNet></PermanentPreOperations><Sequence><Title/>
<Steps><Step Number="1" Init="true" Name="S1"><Actions><Action Qualifier="N"><Token Text="Valve"/></Action></Actions><Unknown1/></Step>
<Step Number="2" Name="S2"/></Steps>
<Transitions><Transition Number="1" Name="T1" ProgrammingLanguage="LAD"><FlgNet><Parts><Part Name="TrCoil" UId="1"/></Parts><Wires><Wire UId="2"><Powerrail/><NameCon UId="1" Name="in"/></Wire></Wires></FlgNet></Transition></Transitions>
<Branches><Branch Number="1" Type="AltBegin"/></Branches><Connections>
<Connection><NodeFrom><StepRef Number="1"/></NodeFrom><NodeTo><TransitionRef Number="1"/></NodeTo><LinkType>Direct</LinkType></Connection>
<Connection><NodeFrom><TransitionRef Number="1"/></NodeFrom><NodeTo><StepRef Number="2"/></NodeTo><LinkType>Weird</LinkType></Connection>
<Connection><NodeFrom><BranchRef Number="1" Out="x"/></NodeFrom><NodeTo><StepRef Number="2"/></NodeTo><LinkType>Direct</LinkType></Connection>
</Connections><AlarmsSettings/></Sequence></Graph>''')
        nets = gm.sml_graph_networks(g, 1, pp.sml_access, pp.sml_tokens_text)
        gaps = nets[0]["gaps"]
        for want in ("the GRAPH block holds <PermanentPreOperations>, which is not read",
                     "the GRAPH block holds <AlarmsSettings> inside <Sequence>, which is not read",
                     "the GRAPH block holds <Unknown1> inside <Sequence>/<Steps>/<Step S1>, which is not read",
                     "a connection has link type 'Weird', which is not read; it is left out"):
            self.assertIn(want, gaps)
        self.assertTrue([x for x in gaps if "leg number 'x'" in x])
        self.assertFalse([w for w in nets[0]["wires"] if w["from"][0] == "T1"])

    def test_bad_numbers_do_not_crash(self):
        for xv in ("inf", "nan", "1e300", "-inf"):
            nets = gm.l5x_fbd_graphs(X('<FBDContent><Sheet Number="1"><IRef ID="0" X="%s" Y="1" Operand="A"/>'
                                       '<ORef ID="1" X="5" Y="1" Operand="B"/><Wire FromID="0" ToID="1"/></Sheet></FBDContent>' % xv))
            self.assertTrue([x for x in nets[0]["gaps"] if "not a usable number" in x])
            svg = gs.render(nets[0], "r", "f")
            w = int(_re.search(r'width="(\d+)"', svg).group(1))
            self.assertLess(w, 100000)
        self.assertEqual(pp.sml_tokens_text(X('<Action><Blank Num="inf"/><Token Text="A"/></Action>')), "A")
        with tempfile.TemporaryDirectory() as d:
            p = variant("rockwell/Mixer_v1.L5X", lambda s: s.replace('<IRef ID="0" X="100" Y="140"', '<IRef ID="0" X="inf" Y="140"'), d, "inf.L5X")
            res = json.loads(run("graphics.py", p, "-o", os.path.join(d, "out")))
            self.assertGreaterEqual(res["gaps"], 1)


class TextBoundTests(unittest.TestCase):
    """Text generation stays linear: shared inputs are computed once, parallel legs factored, long inputs named."""

    def test_sequential_branches_fast_and_factored(self):
        rung = "".join("[XIC(a%d),XIC(b%d)]" % (i, i) for i in range(24)) + "OTE(o);"
        g = gm.rll_graph(rung, 0)
        t0 = _time.time()
        t = text_of_net(g)
        self.assertLess(_time.time() - t0, 2.0)
        self.assertTrue(t.startswith("o := (a0 OR b0) AND (a1 OR b1) AND"))

    def test_unfactorable_branches_bounded(self):
        rung = "".join("[XIC(a%d)XIC(b%d),XIC(c%d)XIC(d%d)]" % (i, i, i, i) for i in range(30)) + "OTE(o);"
        g = gm.rll_graph(rung, 0)
        t0 = _time.time()
        t = text_of_net(g)
        self.assertLess(_time.time() - t0, 2.0)
        self.assertLess(len(t), 20000)
        self.assertIn("not shown in full", t)

    def test_long_series_is_not_called_previous_scan(self):
        g = gm.rll_graph("".join("XIC(a%d)" % i for i in range(400)) + "OTE(o);", 0)
        self.assertNotIn("previous scan", text_of_net(g))
        g = gm.rll_graph("".join("XIC(a%d)" % i for i in range(100)) + "OTE(o);", 0)
        self.assertIn("a98 AND a99", text_of_net(g))

    def test_feedback_still_previous_scan(self):
        nets = gm.l5x_fbd_graphs(X('<FBDContent><Sheet Number="1"><IRef ID="0" X="1" Y="1" Operand="A"/>'
                                   '<Function ID="1" X="2" Y="1" Type="ADD"/><ORef ID="2" X="3" Y="1" Operand="B"/>'
                                   '<Wire FromID="0" ToID="1" ToParam="SourceA"/><Wire FromID="1" FromParam="Dest" ToID="1" ToParam="SourceB"/>'
                                   '<Wire FromID="1" FromParam="Dest" ToID="2"/></Sheet></FBDContent>'))
        self.assertIn("ADD#1.Dest (previous scan)", text_of_net(nets[0]))


class SafetyRegressionTests(unittest.TestCase):
    def test_safety_in_sfc_action_never_emitted(self):
        with tempfile.TemporaryDirectory() as d:
            p = variant("rockwell/Mixer_v1.L5X", lambda s: s.replace("Dose_Valve := 1;", "ESTOP(MyEstop,Reset,Ch1,Ch2);"), d, "sfcsafety.L5X")
            pr = pp.parse_file(p, pp.Ctx([]))
            self.assertNotIn("ESTOP(", json.dumps(pr))
            self.assertIn("Mixer/Sequence chart 1", [e["name"] for e in pr["excluded_safety"]])
            out = os.path.join(d, "g")
            run("graphics.py", p, "-o", out)
            for f in os.listdir(out):
                with open(os.path.join(out, f), encoding="utf-8") as fh:
                    self.assertNotIn("ESTOP(", fh.read(), f)
            for args in ((os.path.join(G, "rockwell/Mixer_v1.L5X"), p), (p, os.path.join(G, "rockwell/Mixer_v2.L5X"))):
                self.assertNotIn("ESTOP(", run("diff_exports.py", *args))
                self.assertNotIn("ESTOP(", json.dumps(review_q(*args)))


def po_gaps(body, lang="FBD"):
    g = gm.plcopen_graph(X("<%s>%s</%s>" % (lang, body, lang)), lang)
    return g.get("gaps") or [], gm.describe([g], g)[0]


def sml_net(body):
    g = gm.flgnet_graph(X("<FlgNet>%s</FlgNet>" % body), 1, "LAD", pp.sml_access)
    return g.get("gaps") or [], gm.describe([g], g)[0]


def sml_acc(xml):
    probs = []
    return pp.sml_access(X(xml), probs), probs


BYPASS_OR = ('<inVariable localId="90"><position x="140" y="160" /><connectionPointOut /><expression>Bypass</expression></inVariable>'
             '<block localId="91" typeName="OR" executionOrderId="9"><position x="200" y="20" /><inputVariables>'
             '<variable formalParameter="IN1"><connectionPointIn><connection refLocalId="12" formalParameter="OUT" /></connectionPointIn></variable>'
             '<variable formalParameter="IN2"><connectionPointIn><connection refLocalId="90" /></connectionPointIn></variable>'
             '</inputVariables><inOutVariables /><outputVariables><variable formalParameter="OUT"><connectionPointOut /></variable>'
             '</outputVariables></block></FBD>')


class DepthAndOperandTests(unittest.TestCase):
    """Second review: unknown content is a gap at any depth, SimaticML operands are read exactly (absolute addresses
    included), constants are named, FBD gets FBD wording, and a cut expression says what was cut."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def assertGap(self, gaps, *parts):
        self.assertTrue([g for g in gaps if all(p in g for p in parts)], "no gap with %s in %s" % (parts, gaps))

    def test_plcopen_unknown_content_at_any_depth(self):
        iv = '<inVariable localId="1">%s<connectionPointOut/><expression>A</expression></inVariable>' % P
        gaps, _ = po_gaps(iv + '<outVariable localId="2">%s<connectionPointIn><connection refLocalId="1"><weird/></connection>'
                          '</connectionPointIn><expression>Q</expression></outVariable>' % P)
        self.assertGap(gaps, "<outVariable> 2 holds <weird>", "<connectionPointIn>/<connection 1>")
        gaps, _ = po_gaps(iv + '<outVariable localId="2">%s<connectionPointIn><connection refLocalId="1"/><weird/>'
                          '</connectionPointIn><expression>Q</expression></outVariable>' % P)
        self.assertGap(gaps, "<outVariable> 2 holds <weird> inside <connectionPointIn>")
        gaps, _ = po_gaps('<block localId="1" typeName="AND">%s<inputVariables><variable formalParameter="IN1"><connectionPointIn/>'
                          '<weird/></variable></inputVariables><inOutVariables/><outputVariables/></block>' % P)
        self.assertGap(gaps, "<block> 1 holds <weird>", "<variable IN1>")
        gaps, _ = po_gaps(iv + '<outVariable localId="2">%s<connectionPointIn><expression>B</expression></connectionPointIn>'
                          '<expression>Q</expression></outVariable>' % P)
        self.assertGap(gaps, "holds <expression> inside <connectionPointIn>")

    def test_simaticml_unknown_content_at_any_depth(self):
        gaps, _ = sml_net('<Parts><Access Scope="GlobalVariable" UId="21"><Symbol><Component Name="A"><Weird/></Component>'
                          '</Symbol></Access></Parts><Wires/>')
        self.assertGap(gaps, "holds <Weird> inside <Symbol>/<Component A>")
        gaps, _ = sml_net('<Parts><Access Scope="GlobalVariable" UId="21"><Symbol><Component Name="A"/><Weird/></Symbol></Access>'
                          '</Parts><Wires/>')
        self.assertGap(gaps, "holds <Weird> inside <Symbol>")
        gaps, _ = sml_net('<Parts><Part Name="Coil" UId="23"/><Access Scope="Weird" UId="21"><Strange/></Access></Parts><Wires>'
                          '<Wire UId="4"><IdentCon UId="21"/><NameCon UId="23" Name="operand"><Odd/></NameCon></Wire></Wires>')
        self.assertGap(gaps, "an operand of scope 'Weird'")
        self.assertGap(gaps, "holds <Strange>")
        self.assertGap(gaps, "the <NameCon> of wire 4 holds <Odd>")

    def test_l5x_unknown_content_at_any_depth(self):
        nets = gm.l5x_fbd_graphs(X('<FBDContent><Sheet Number="1"><Block Type="TON" ID="1" X="1" Y="1" Operand="t">'
                                   '<InOutParameter Name="x"><Weird/></InOutParameter></Block></Sheet><Weird2/></FBDContent>'))
        self.assertGap(nets[0]["gaps"], "the FBD routine holds <Weird2>")
        self.assertGap(nets[0]["gaps"], "<Block> 1 holds <Weird> inside <InOutParameter x>")
        self.assertTrue(gm.l5x_fbd_graphs(X('<FBDContent><Weird2/></FBDContent>'))[0]["gaps"])
        s = gm.l5x_sfc_graph(X('<SFCContent><Transition ID="1" X="1" Y="1" Operand="T"><Condition><STContent><Line Number="0">A'
                               '</Line><Weird/></STContent><Weird2/></Condition></Transition></SFCContent>'))
        self.assertGap(s["gaps"], "holds <Weird> inside <Condition>/<STContent>")
        self.assertGap(s["gaps"], "holds <Weird2> inside <Condition>")

    def test_graph_action_unknown_element_is_not_joined(self):
        g = X('<Graph><Sequence><Steps><Step Number="1" Init="true" Name="S1"><Actions><Action Qualifier="N"><Token Text="Valve"/>'
              '<Weird><Token Text="Hidden"/></Weird></Action></Actions></Step></Steps><Transitions/><Branches><Branch Number="1" '
              'Type="AltBegin"><Weird/></Branch></Branches><Connections/></Sequence></Graph>')
        nets = gm.sml_graph_networks(g, 1, pp.sml_access, pp.sml_tokens_text)
        txt = gm.describe(nets, nets[0])[0]
        self.assertNotIn("ValveHidden", txt)
        self.assertNotIn("Hidden", txt)
        self.assertIn("<not read: Weird>", txt)
        self.assertGap(nets[0]["gaps"], "<Weird> inside <Sequence>/<Steps>/<Step S1>/<Actions>/<Action>")
        self.assertGap(nets[0]["gaps"], "<Weird> inside <Sequence>/<Branches>/<Branch 1>")

    def test_simaticml_operand_scopes(self):
        cases = [
            ('<Access Scope="Address"><Address Area="Input" Type="Bool" BitOffset="1"/></Access>', "%I0.1"),
            ('<Access Scope="Address"><Address Area="Input" Type="Bool" BitOffset="10"/></Access>', "%I1.2"),
            ('<Access Scope="Address"><Address Area="Output" Type="Word" BitOffset="512"/></Access>', "%QW64"),
            ('<Access Scope="Address"><Address Area="Memory" Type="DInt" BitOffset="80"/></Access>', "%MD10"),
            ('<Access Scope="Address"><Address Area="Memory" Type="Byte" BitOffset="16"/></Access>', "%MB2"),
            ('<Access Scope="Address"><Address Area="DB" Type="Bool" BlockNumber="1" BitOffset="3"/></Access>', "%DB1.DBX0.3"),
            ('<Access Scope="Address"><Address Area="DB" Type="Int" BlockNumber="7" BitOffset="16"/></Access>', "%DB7.DBW2"),
            ('<Access Scope="LiteralConstant"><Constant><ConstantType>Int</ConstantType><ConstantValue>5</ConstantValue></Constant></Access>', "5"),
            ('<Access Scope="TypedConstant"><Constant><ConstantValue>T#5s</ConstantValue></Constant></Access>', "T#5s"),
            ('<Access Scope="LocalConstant"><Constant Name="MAX"/></Access>', "#MAX"),
            ('<Access Scope="GlobalConstant"><Constant Name="MAX"/></Access>', '"MAX"'),
            ('<Access Scope="LocalVariable"><Symbol><Component Name="a"/><Component Name="b"/></Symbol></Access>', "#a.b"),
            ('<Access Scope="GlobalVariable"><Symbol><Component Name="DB"/><Component Name="v" AccessModifier="Array"><Access Scope="LiteralConstant">'
             '<Constant><ConstantValue>3</ConstantValue></Constant></Access></Component></Symbol></Access>', '"DB".v[3]'),
            ('<Access Scope="GlobalVariable"><Symbol><Component Name="W" SliceAccessModifier="x3"/></Symbol></Access>', '"W".%X3'),
            ('<Access Scope="LocalVariable"><Symbol><Component Name="p" AccessModifier="Reference"/></Symbol></Access>', "#p^"),
            ('<Access Scope="GlobalVariable"><Symbol><Component Name="Start"/><Address Area="Input" Type="Bool" BitOffset="1" '
             'Informative="true"/></Symbol></Access>', '"Start"'),
        ]
        for xml, want in cases:
            got, probs = sml_acc(xml)
            self.assertEqual((got, probs), (want, []), xml)
        # anything not read exactly is a problem and never a bare "?" (two such operands must not read the same)
        bad = ['<Access Scope="Address"><Address Area="Weird" Type="Bool" BitOffset="1"/></Access>',
               '<Access Scope="Address"><Address Area="Weird" Type="Bool" BitOffset="2"/></Access>',
               '<Access Scope="Weird"><Strange/></Access>',
               '<Access Scope="LiteralConstant"><Constant/></Access>',
               '<Access Scope="LocalVariable"/>',
               '<Access Scope="Address"><Address Area="Output" Type="Word" BitOffset="3"/></Access>',
               '<Access Scope="GlobalVariable"><Symbol><Component Name="W" SliceAccessModifier="q9"/></Symbol></Access>']
        seen = set()
        for xml in bad:
            got, probs = sml_acc(xml)
            self.assertTrue(probs, xml)
            self.assertNotEqual(got, "?")
            self.assertNotIn(got, seen)
            seen.add(got)
        # an unread operand in a network is a gap
        gaps, _ = sml_net('<Parts><Part Name="Coil" UId="23"/><Access Scope="Address" UId="21"><Address Area="Weird" Type="Bool" '
                          'BitOffset="1"/></Access></Parts><Wires><Wire UId="4"><IdentCon UId="21"/><NameCon UId="23" Name="operand"/>'
                          '</Wire></Wires>')
        self.assertGap(gaps, "operand UId 21", "absolute address")

    def test_changed_absolute_address_shows_in_diff_and_review(self):
        start = '<Access Scope="LocalVariable" UId="21"><Symbol><Component Name="Start" /></Symbol></Access>'
        addr = '<Access Scope="Address" UId="21"><Address Area="Input" Type="Bool" BitOffset="%d" /></Access>'
        a = variant("siemens/FB_Conveyor_LAD_v1.xml", lambda s: s.replace(start, addr % 1), self.d, "a1.xml")
        b = variant("siemens/FB_Conveyor_LAD_v1.xml", lambda s: s.replace(start, addr % 2), self.d, "a2.xml")
        qs = [q["question"] for q in review_q(a, b)]
        self.assertTrue([q for q in qs if "`%I0.1` was removed" in q], qs)
        self.assertTrue([q for q in qs if "`%I0.2` was added" in q], qs)

    def test_constant_driving_a_pin_is_named(self):
        old = fbd([fbd_iv(1, "Temp"), fbd_iv(2, "80.0"), fbd_blk(3, "LT", (("IN1", 1), ("IN2", 2))), fbd_ov(4, "Permit", 3, "OUT")])
        new = fbd([fbd_iv(1, "Temp"), fbd_iv(2, "80.0"), fbd_blk(3, "LT", (("IN1", 1), ("IN2", 2))), fbd_iv(5, "TRUE"),
                   fbd_ov(4, "Permit", 5)])
        d = gd.diff_network(old, new, [old], [new])
        drv = [x for x in d["drives"] if x["element"].endswith("Permit")]
        self.assertEqual(len(drv), 1)
        self.assertEqual(drv[0]["new"], "TRUE")
        self.assertIn("LT", drv[0]["old"])
        # constant to constant stays a parameter change, not a "what drives" question
        new2 = fbd([fbd_iv(1, "Temp"), fbd_iv(2, "800.0"), fbd_blk(3, "LT", (("IN1", 1), ("IN2", 2))), fbd_ov(4, "Permit", 3, "OUT")])
        d2 = gd.diff_network(old, new2, [old], [new2])
        self.assertFalse(d2["drives"])
        self.assertTrue(d2["elements"]["changed"])

    def test_fbd_bypass_question_uses_block_and_wire_wording(self):
        b = variant("plcopen/Batch_v1.xml", lambda s: s.replace(REWIRE[0], REWIRE[0].replace('"12" formalParameter', '"91" formalParameter'))
                    .replace("</FBD>", BYPASS_OR), self.d, "orpar.xml")
        qs = [q["question"] for q in review_q(os.path.join(G, "plcopen/Batch_v1.xml"), b)]
        added = [q for q in qs if q.startswith("`Bypass` was added")]
        self.assertEqual(len(added), 1)
        self.assertIn("block input", added[0])
        self.assertIn("OR", added[0])
        self.assertNotIn("contact", added[0])
        self.assertNotIn("parallel leg", added[0])

    def test_cut_expression_says_what_was_cut(self):
        legs = ",".join("XIC(Some_Long_Interlock_Tag_Name_%03d)XIC(Another_Guard_%03d)" % (i, i) for i in range(60))
        r1 = "XIC(Start)[" + legs + "]XIO(Stop)OTE(Motor);"
        r2 = r1.replace("XIC(Another_Guard_030)", "XIO(Another_Guard_030)")
        a, b = gm.rll_graph(r1, 0), gm.rll_graph(r2, 0)
        txt = gm.describe([a], a)[0]
        self.assertIn("<the expression feeding pin in of contact Stop:", txt)
        self.assertIn("it starts `(Start AND Some_Long_Interlock_Tag_Name_000", txt)
        self.assertIn("digest", txt)
        d = gd.diff_network(a, b, [a], [b])
        x = d["drives"][0]
        self.assertNotEqual(x["old"], x["new"])
        import review_change as rc
        self.assertNotEqual(rc.short(x["old"]), rc.short(x["new"]))
        # a same-length change still differs (digest)
        r3 = r1.replace("Another_Guard_030", "Another_Guard_031", 1)
        c = gm.rll_graph(r3, 0)
        ta, tc = gm.describe([a], a)[0], gm.describe([c], c)[0]
        self.assertNotEqual(ta, tc)
        self.assertNotEqual(rc.short(ta.splitlines()[0]), rc.short(tc.splitlines()[0]))


if __name__ == "__main__":
    unittest.main()
