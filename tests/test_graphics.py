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
        self.assertIn("TON tDelay(IN := (LT#12.OUT AND NOT Fault), PT := T#5S)", t[("FBD_Heater", "1")])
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
        orders = {e["element"]: e["changes"]["order"] for e in cfc["elements"]["changed"]}
        self.assertEqual(orders, {"block tMix": {"old": 2, "new": 3}, "output Mixing": {"old": 3, "new": 2}})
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
        self.assertIn("The execution order of block tMix changed (2 -> 3)", text)
        self.assertIn("step Drain was added to the sequence", text)
        self.assertIn("The condition of transition T_Full changed", text)
        self.assertFalse([q for c, q in qs if c == "graphical"])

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


if __name__ == "__main__":
    unittest.main()
