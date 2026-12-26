"""Tests for skills/rungstone-plc/scripts/simulate.py (stdlib unittest).

Run: python3 -m unittest discover -s tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import simulate as sim  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def prog(self, name, text, entry=None):
        p = os.path.join(self.tmp, name)
        with open(p, "w") as f:
            f.write(text)
        return sim.Program(p, entry)

    def run_sc(self, prog, events, observe, duration=1000, initial=None, scan=10, rename=None):
        sc = {"id": "T", "scan_ms": scan, "duration_ms": duration, "initial": initial or {}, "events": events,
              "observe": observe}
        trace, err = sim.run_scenario(prog, sc, rename)
        if err:
            raise AssertionError("not run: %s at %s" % (err.reason, err.where))
        return trace

    @staticmethod
    def at(trace, name, t, scan=10):
        return trace[name][int(t // scan)]


class Ladder(Base):
    def test_seal_in_slc(self):
        p = self.prog("seal.txt", "0 SOR BST XIC I:1/14 NXB XIC O:2/15 BND XIC I:1/15 OTE O:2/15 EOR\n")
        t = self.run_sc(p, [{"at_ms": 100, "set": {"I:1/14": 1}}, {"at_ms": 200, "set": {"I:1/14": 0}},
                            {"at_ms": 500, "set": {"I:1/15": 0}}], ["O:2/15"], initial={"I:1/15": 1})
        self.assertEqual(self.at(t, "O:2/15", 50), 0)
        self.assertEqual(self.at(t, "O:2/15", 300), 1)  # sealed in after start released
        self.assertEqual(self.at(t, "O:2/15", 600), 0)  # stop drops it

    def test_branch_or_logix_text(self):
        p = self.prog("br.txt", "[XIC(A) ,XIC(B) ]OTE(C);\n")
        t = self.run_sc(p, [{"at_ms": 100, "set": {"A": 1}}, {"at_ms": 200, "set": {"A": 0, "B": 1}},
                            {"at_ms": 300, "set": {"B": 0}}], ["C"], duration=400)
        self.assertEqual([self.at(t, "C", x) for x in (50, 150, 250, 350)], [0, 1, 1, 0])

    def test_ons_one_scan(self):
        p = self.prog("ons.txt", "XIC(A)ONS(S)OTE(P);\n")
        t = self.run_sc(p, [{"at_ms": 100, "set": {"A": 1}}], ["P"], duration=300)
        self.assertEqual(sum(t["P"]), 1)
        self.assertEqual(self.at(t, "P", 100), 1)

    def test_ton_tof_rto(self):
        p = self.prog("tmr.txt", "XIC(A)TON(T1,100,0);\nXIC(B)TOF(T2,100,0);\nXIC(C)RTO(T3,100,0);\n")
        t = self.run_sc(p, [{"at_ms": 0, "set": {"A": 1, "B": 1, "C": 1}}, {"at_ms": 50, "set": {"B": 0, "C": 0}},
                            {"at_ms": 100, "set": {"C": 1}}],
                        ["T1.DN", "T1.ACC", "T2.DN", "T3.DN", "T3.ACC"], duration=400)
        self.assertEqual(self.at(t, "T1.DN", 90), 0)
        self.assertEqual(self.at(t, "T1.DN", 100), 1)
        self.assertEqual(self.at(t, "T1.ACC", 300), 100)  # ACC clamps at PRE
        self.assertEqual(self.at(t, "T2.DN", 140), 1)     # TOF still timing after B fell at 50
        self.assertEqual(self.at(t, "T2.DN", 160), 0)
        self.assertEqual(self.at(t, "T3.ACC", 90), 40)    # retained while rung false
        self.assertEqual(self.at(t, "T3.DN", 150), 0)
        self.assertEqual(self.at(t, "T3.DN", 160), 1)

    def test_slc_timer_time_base(self):
        p = self.prog("tb.txt", "0 SOR XIC I:1/0 TON T4:0 0.01 50 0 EOR\n")
        t = self.run_sc(p, [{"at_ms": 0, "set": {"I:1/0": 1}}], ["T4:0.ACC", "T4:0/DN"], duration=600)
        self.assertEqual(self.at(t, "T4:0.ACC", 250), 25)  # 0.01 s base
        self.assertEqual(self.at(t, "T4:0/DN", 490), 0)
        self.assertEqual(self.at(t, "T4:0/DN", 500), 1)

    def test_ctu_counts_edges(self):
        p = self.prog("ctu.txt", "XIC(A)CTU(C1,3,0);\n")
        ev = []
        for i in range(4):
            ev += [{"at_ms": 100 * i + 10, "set": {"A": 1}}, {"at_ms": 100 * i + 60, "set": {"A": 0}}]
        t = self.run_sc(p, ev, ["C1.ACC", "C1.DN"], duration=500)
        self.assertEqual(t["C1.ACC"][-1], 4)
        self.assertEqual(self.at(t, "C1.DN", 150), 0)
        self.assertEqual(self.at(t, "C1.DN", 250), 1)

    def test_slc_int_overflow_wraps(self):
        p = self.prog("ovf.txt", "0 SOR ADD N7:0 1 N7:0 EOR\n")
        t = self.run_sc(p, [], ["N7:0"], duration=10, initial={"N7:0": 32766})
        self.assertEqual(t["N7:0"], [32767, -32768])

    def test_div_rounding_modes(self):
        p = self.prog("div.txt", "0 SOR DIV N7:0 N7:1 N7:2 EOR\n")
        t = self.run_sc(p, [], ["N7:2"], duration=0, initial={"N7:0": 7, "N7:1": 2})
        self.assertEqual(t["N7:2"][-1], 4)  # SLC rounds 3.5 -> 4
        q = self.prog("div.st", "PROGRAM P\nVAR\n a : INT := 7;\n b : INT := 2;\n c : INT;\n r : REAL := 7.0;\n d : DINT;\nEND_VAR\n"
                               "c := a / b;\nd := r / b;\nEND_PROGRAM\n")
        t = self.run_sc(q, [], ["c", "d"], duration=0)
        self.assertEqual(t["c"][-1], 3)  # IEC truncates
        self.assertEqual(t["d"][-1], 4)  # REAL 3.5 stored to DINT rounds (ties to even -> 4)
        p.div_mode = "logix"
        s = sim.Sim(p)
        self.assertEqual(s.divide(7, 2, "DINT"), 3)      # Logix INT/INT truncates
        self.assertEqual(s.divide(7.0, 2, "DINT"), 4)    # REAL operand with integer dest rounds

    def test_unsupported_is_not_run(self):
        p = self.prog("pid.txt", "XIC(A)PID(P1,PV,0,CV,0,0,0);\n")
        sc = {"id": "U", "scan_ms": 10, "duration_ms": 100, "initial": {}, "events": [], "observe": ["CV"]}
        trace, err = sim.run_scenario(p, sc)
        self.assertIsNone(trace)
        self.assertIn("PID", err.reason)

    def test_safety_jsr_not_run(self):
        p = sim.Program(os.path.join(FIX, "estop", "Conveyor_Cell.L5X"))
        sc = {"id": "S", "scan_ms": 10, "duration_ms": 50, "initial": {}, "events": [], "observe": ["Conv_Run"]}
        trace, err = sim.run_scenario(p, sc)
        self.assertIsNone(trace)
        self.assertIn("excluded as safety", err.reason)

    def test_unknown_preset_not_run(self):
        p = self.prog("q.txt", "XIC(A)TON(T1,?,?);\n")
        sc = {"id": "Q", "scan_ms": 10, "duration_ms": 50, "initial": {"A": 1}, "events": [], "observe": ["T1.DN"]}
        trace, err = sim.run_scenario(p, sc)
        self.assertIn("preset", err.reason)


class StructuredText(Base):
    def test_st_case_timer_scaling(self):
        p = self.prog("st.st", """PROGRAM P
VAR
    state : INT;
    out : INT;
    go : BOOL;
    t1 : TON;
    raw : INT;
    pct : INT;
END_VAR
CASE state OF
    0: IF go THEN state := 1; END_IF;
    1, 2: out := 10;
          IF t1.Q THEN state := 5; END_IF;
    3..9: out := 99;
ELSE
    out := -1;
END_CASE;
t1(IN := state = 1, PT := T#200MS);
pct := SCALE_X(MIN := 0, VALUE := NORM_X(MIN := 0, VALUE := raw, MAX := 27648), MAX := 1000);
END_PROGRAM
""")
        t = self.run_sc(p, [{"at_ms": 100, "set": {"go": 1}}], ["state", "out", "pct"], duration=500,
                        initial={"raw": 13824})
        self.assertEqual(self.at(t, "state", 150), 1)
        self.assertEqual(self.at(t, "out", 150), 10)
        self.assertEqual(self.at(t, "state", 330), 5)
        self.assertEqual(self.at(t, "out", 400), 99)
        self.assertEqual(t["pct"][-1], 500)

    def test_power_cycle_retain(self):
        p = self.prog("ret.st", "PROGRAM P\nVAR RETAIN\n kept : INT;\nEND_VAR\nVAR\n lost : INT;\n go : BOOL;\nEND_VAR\n"
                               "IF go THEN kept := 5; lost := 5; END_IF;\nEND_PROGRAM\n")
        t = self.run_sc(p, [{"at_ms": 0, "set": {"go": 1}}, {"at_ms": 50, "set": {"go": 0}}, {"at_ms": 100, "power_cycle": True}],
                        ["kept", "lost"], duration=200)
        self.assertEqual(t["kept"][-1], 5)
        self.assertEqual(t["lost"][-1], 0)
        q = self.prog("ret.txt", "XIC(A)OTL(L);\nXIC(A)OTE(E);\n")
        t = self.run_sc(q, [{"at_ms": 100, "power_cycle": True}], ["L", "E"], duration=200, initial={"A": 1})
        self.assertEqual(t["L"][-1], 1)  # Rockwell keeps latched bits
        t = self.run_sc(q, [{"at_ms": 0, "set": {"A": 1}}, {"at_ms": 50, "set": {"A": 0}}, {"at_ms": 100, "power_cycle": True}],
                        ["L", "E"], duration=200)
        self.assertEqual(t["L"][-1], 1)
        self.assertEqual(t["E"][-1], 0)


class Compare(Base):
    def compare(self, src, tgt, mapping, scen):
        class A(object):
            pass
        a = A()
        a.source, a.target, a.mapping, a.scenarios = src, tgt, mapping, scen
        a.tolerance, a.source_entry, a.target_entry, a.state_dir = 1, None, None, None
        return sim.cmd_compare(a)

    def test_two_tank_scaling_caught_and_fixed(self):
        d = os.path.join(FIX, "two_tank")
        naive = self.compare(os.path.join(d, "two_tank_slc.txt"), os.path.join(d, "sim", "FB_TwoTank.scl"),
                             os.path.join(d, "sim", "mapping.csv"), os.path.join(d, "sim", "scenarios.json"))
        self.assertEqual(naive["label"], sim.LABEL)
        v = dict((r["id"], r["verdict"]) for r in naive["runs"])
        self.assertEqual(v["S1"], "differs")
        self.assertEqual(naive["runs"][0]["first_divergence"]["signal"], "N7:0")
        fixed = self.compare(os.path.join(d, "two_tank_slc.txt"), os.path.join(d, "sim", "FB_TwoTank.scl"),
                             os.path.join(d, "sim", "mapping_scaled.csv"), os.path.join(d, "sim", "scenarios.json"))
        self.assertEqual(fixed["summary"], {"match": 4, "differs": 0, "not run": 0})
        self.assertTrue(all(r["label"] == sim.LABEL for r in fixed["runs"]))

    def test_fill_station_power_cycle_differs(self):
        d = os.path.join(FIX, "timers_hmi")
        res = self.compare(os.path.join(d, "Fill_Station.L5X"), os.path.join(d, "sim", "Fill_Station.st"),
                           os.path.join(d, "sim", "mapping.csv"), os.path.join(d, "sim", "scenarios.json"))
        v = dict((r["id"], r["verdict"]) for r in res["runs"])
        self.assertEqual(v, {"S1": "match", "S2": "match", "S3": "match", "S4": "differs", "S5": "match"})
        s4 = [r for r in res["runs"] if r["id"] == "S4"][0]
        self.assertEqual(s4["first_divergence"]["t_ms"], 8000)

    def test_unmapped_signal_not_run(self):
        d = os.path.join(FIX, "timers_hmi")
        sc = os.path.join(self.tmp, "s.json")
        with open(sc, "w") as f:
            json.dump({"scenarios": [{"id": "X", "observe": ["Nope"], "duration_ms": 10}]}, f)
        res = self.compare(os.path.join(d, "Fill_Station.L5X"), os.path.join(d, "sim", "Fill_Station.st"),
                           os.path.join(d, "sim", "mapping.csv"), sc)
        self.assertEqual(res["runs"][0]["verdict"], "not run")
        self.assertIn("no mapping", res["runs"][0]["reason"])

    def test_unknown_fb_member(self):
        prog = sim.Program(os.path.join(FIX, "timers_hmi", "sim", "Fill_Station.st"), None)
        self.assertTrue(sim.known_signal(prog, "fill_timer.et"))
        self.assertFalse(sim.known_signal(prog, "fill_timer.cv"))

    def test_idle_missing_signal_and_empty_trace(self):
        from pathlib import Path
        d = Path(FIX) / "iec61499_fill"
        target = Path(self.tmp) / "changed.st"
        target.write_text((d / "Fill_61499.st").read_text().replace("Fill_Valve", "OtherValve"))
        sc = Path(self.tmp) / "sc.json"
        for obs, src, tgt in [([], d / "Fill_61131.st", d / "Fill_61499.st"),
                              (["Fill_Valve"], d / "Fill_61131.st", target),
                              (["Fill_Valve"], target, d / "Fill_61131.st")]:
            sc.write_text(json.dumps([{"id": "idle", "observe": obs}]))
            result = self.compare(src, tgt, d / "mapping.csv", sc)
            self.assertEqual(result["runs"][0]["verdict"], "not run")

    def test_no_match_without_full_traces(self):
        from pathlib import Path
        from unittest.mock import patch
        d = Path(FIX) / "iec61499_fill"
        sc = Path(self.tmp) / "sc.json"
        sc.write_text(json.dumps([{"id": "idle", "observe": ["Fill_Valve"], "duration_ms": 10}]))
        for trace in ({}, {"Fill_Valve": []}, {"Fill_Valve": [False]}):
            with patch.object(sim, "run_scenario", return_value=(trace, None)):
                result = self.compare(d / "Fill_61131.st", d / "Fill_61499.st", d / "mapping.csv", sc)
                self.assertEqual(result["runs"][0]["verdict"], "not run")

    def test_subscan_events(self):
        import make_tests
        events = [{"at_ms": t, "set": {"Pulse": v}} for t, v in
                  [(1, True), (10, False), (150, True), (200, False)]]
        sc = dict(id="T1", events=events, scan_ms=10, duration_ms=300, observe=["Count"])
        path = os.path.join(self.tmp, "counter.st")
        with open(path, "w") as out:
            out.write("""FUNCTION_BLOCK Counter
VAR_INPUT
 Pulse : BOOL;
END_VAR
VAR_OUTPUT
 Count : INT;
END_VAR
VAR
 rt : R_TRIG;
END_VAR
rt(CLK := Pulse);
IF rt.Q THEN Count := Count + 1; END_IF;
END_FUNCTION_BLOCK
""")
        test = make_tests.build(path, "Counter", [sc], [])[-1][0]
        self.assertNotIn(0, test["events"])
        self.assertEqual(test["events"][1], [("Pulse", True), ("Pulse", False)])
        self.assertEqual(test["asserts"][0]["cycle"], 0)
        self.assertEqual(test["asserts"][-1]["value"], 1)



class SignalCoverage(Base):
    ST = """VAR_GLOBAL
 Shared : BOOL;
END_VAR
FUNCTION_BLOCK Cell
VAR_OUTPUT
 Value : BOOL;
END_VAR
Value := TRUE;
END_FUNCTION_BLOCK
FUNCTION_BLOCK Probe
VAR_INPUT
 Pulse : BOOL;
END_VAR
VAR_OUTPUT
 Out : BOOL;
 Count : INT;
END_VAR
VAR
 Bits : ARRAY[0..2] OF BOOL;
 Matrix : ARRAY[-2..1,1..2] OF INT;
 rt : R_TRIG;
 child : Cell;
END_VAR
Bits[1] := Pulse;
Out := Bits[1];
Shared := Out;
rt(CLK := Pulse);
child();
Count := Count + 1;
END_FUNCTION_BLOCK
FUNCTION_BLOCK Other
VAR
 Removed : BOOL;
END_VAR
Removed := TRUE;
END_FUNCTION_BLOCK
"""

    def setUp(self):
        super().setUp()
        self.program = self.prog("Probe.st", self.ST, "Probe")
        self.sc = dict(id="T1", observe=["Out"], scan_ms=10, duration_ms=10)

    def test_scoped_scalars(self):
        trace, err = sim.run_scenario(self.program, dict(self.sc, initial={"Pulse": True},
            observe=["Bits[1]", "Shared", "rt.Q", "child.Value"]))
        self.assertIsNone(err, err and err.reason)
        self.assertEqual(trace["Bits[1]"], [True, True])
        self.assertEqual(trace["Shared"], [True, True])
        self.assertEqual(trace["child.Value"], [True, True])
        for names in (["rt"], ["child"], ["Value"], ["Removed"], ["Bits"], ["Out", "out"]):
            self.assertIsNotNone(sim.run_scenario(self.program, dict(self.sc, observe=names))[1], names)
        self.assertEqual(self.program.type_of("matrix[-2,2]"), "INT")
        self.assertFalse(sim.known_signal(self.program, "matrix[-3,2]"))

    def test_array_writes_and_bounds(self):
        for signal in ("Bits[0]", "Bits[2]", "Bits[3]", "Bits[-1]", "Bits[0,1]"):
            for update in ({"initial": {signal: True}}, {"events": [{"at_ms": 0, "set": {signal: True}}]},
                           {"observe": [signal]}):
                sc = dict(self.sc, **update)
                if "observe" not in update:
                    sc["observe"] = [signal] if signal in ("Bits[0]", "Bits[2]") else ["Out"]
                trace, err = sim.run_scenario(self.program, sc)
                if signal in ("Bits[0]", "Bits[2]"):
                    self.assertIsNone(err)
                    self.assertIs(trace[signal][0], "observe" not in update)
                else:
                    self.assertIsNotNone(err)

    def test_entry_and_target_bounds(self):
        from pathlib import Path
        from types import SimpleNamespace
        root = Path(self.tmp)
        mapping, scenarios = root / "m.csv", root / "s.json"
        args = SimpleNamespace(source=self.program.path, target=self.program.path, mapping=mapping,
                               scenarios=scenarios, source_entry="Probe", target_entry="Probe",
                               state_dir=None, tolerance=0)
        for source, target, verdict in [("Bits[0]", "Bits[2]", "match"),
                                        ("Bits[0]", "Bits[3]", "not run"),
                                        ("Removed", "Removed", "not run")]:
            scenarios.write_text(json.dumps([dict(self.sc, observe=[source])]))
            mapping.write_text("old,new\n%s,%s\n" % (source, target))
            self.assertEqual(sim.cmd_compare(args)["runs"][0]["verdict"], verdict)

    def test_fractional_boundary_and_export(self):
        import make_tests
        sc = dict(self.sc, scan_ms=1.1, duration_ms=71.5, events=[{"at_ms": 64.9, "set": {"Pulse": True}}])
        trace, err = sim.run_scenario(self.program, sc)
        self.assertIsNone(err)
        self.assertEqual((len(trace["Out"]), trace["Out"].index(True)), (66, 59))
        fb, ins, _, tests = make_tests.build(self.program.path, "Probe", [sc], [])
        self.assertIn(59, tests[0]["events"])
        self.assertEqual(make_tests.checkpoints(sc), ([58, 65], 66))
        with self.assertRaisesRegex(SystemExit, "integral millisecond"):
            make_tests.render_plain(fb, ins, tests, self.program.path, True)

    def test_restart_export_refused(self):
        import make_tests
        sc = dict(self.sc, events=[dict(at_ms=10, power_cycle=True)])
        with self.assertRaisesRegex(SystemExit, "power_cycle"):
            make_tests.build(self.program.path, "Probe", [sc], [])

    def test_no_empty_or_partial_exports(self):
        import make_tests
        for names in (["rt.Q"], ["Out", "rt.Q"], ["Count"]):
            bad = dict(self.sc, id="T2", observe=names, duration_ms=100)
            with self.assertRaisesRegex(SystemExit, "T2"):
                make_tests.build(self.program.path, "Probe", [self.sc, bad], [])



class ScopeAndTime(Base):
    def station(self, tags, other="", controller=""):
        from pathlib import Path
        src = Path(FIX, "timers_hmi", "Fill_Station.L5X").read_text()
        src = src.replace("<Tags>", "<Tags>" + controller, 1).replace("<Tags/>", "<Tags>" + tags + "</Tags>")
        return self.prog("Station.L5X", src.replace("</Programs>", other + "</Programs>").replace(
            "XIC(Start_PB)", "XIC(Flags.3)" if 'Name="Flags"' in tags else "XIC(Start_PB)"), "MainRoutine")

    def test_word_bits(self):
        p = self.station('<Tag Name="Flags" DataType="DINT" TagType="Base"/>'
                         '<Tag Name="Temp" DataType="REAL" TagType="Base"/>')
        tr = self.run_sc(p, [dict(at_ms=10, set={"Flags": 0})],
                         ["Flags", "Flags.0", "Flags.3", "Flags.31", "Fill_Valve"], 10,
                         {"Flags.3": True, "Flags.31": True, "Flags.0": True, "Stop_PB": True})
        self.assertEqual(tr["Flags"], [-(2**31)+9, 0])
        self.assertTrue(tr["Fill_Valve"][0])
        for name in ("Flags.0", "Flags.3", "Flags.31"):
            self.assertIs(tr[name][0], True)
            self.assertIs(tr[name][1], False)
        sc = dict(observe=["Source"], initial={"Source": True}, duration_ms=10, scan_ms=10)
        for key in ("flags.32", "flags.-1", "temp.1", "missing.3", "fill_active.0", "flags.31"):
            trace, err = sim.run_scenario(p, sc, {"Source": (key, None)})
            if key == "flags.31":
                self.assertEqual(trace["Source"], [True, True])
            else:
                self.assertIn("unknown signal", err.reason)

    def test_l5k_word(self):
        p = self.prog("Word.L5K", """IE_VER := 2.6;
CONTROLLER Station (ProcessorType := 1769-L33ER, Major := 33)
 TAG
  Flags : DINT := 8;
  Active : BOOL := 0;
 END_TAG
 PROGRAM MainProgram (Main := MainRoutine, Mode := 0, DisableFlag := 0)
  ROUTINE MainRoutine
   N: XIC(Flags.3)OTE(Active);
  END_ROUTINE
 END_PROGRAM
END_CONTROLLER
""", "MainRoutine")
        t = self.run_sc(p, [dict(at_ms=10, set={"Flags.3": False})], ["Flags", "Active"], 10)
        self.assertEqual(t, {"Flags": [8, 0], "Active": [True, False]})

    def test_scope_and_shadowing(self):
        def tag(value):
            return ('<Tag Name="Ready" TagType="Base" DataType="BOOL"><Data Format="Decorated">'
                    '<DataValue DataType="BOOL" Value="%d"/></Data></Tag>' % value)
        other = '<Program Name="Other" Disabled="true"><Tags>' + tag(1) + '</Tags><Routines/></Program>'
        for local, expected in [(tag(0), False), ("", True)]:
            p = self.station(local, other, tag(1))
            self.assertEqual(self.run_sc(p, [], ["Ready"], 10)["Ready"], [expected, expected])
        self.assertIsNotNone(self.station(tag(0) + tag(1)).load_error)

    def test_plcopen_scope(self):
        def var(name, value):
            return ('<variable name="%s"><type><BOOL/></type><initialValue>'
                    '<simpleValue value="%s"/></initialValue></variable>' % (name, value))
        def pou(name, value):
            return ('<pou name="%s" pouType="program"><interface><localVars>%s</localVars></interface>'
                    '<body><ST><xhtml>Ready := Ready;</xhtml></ST></body></pou>' % (name, var("Ready", value)))
        xml = ('<project xmlns="http://www.plcopen.org/xml/tc6_0201"><types><pous>' +
               pou("First", "FALSE") + pou("Second", "TRUE") + '</pous></types><globalVars>' +
               var("Ready", "TRUE") + var("Enabled", "TRUE") + '</globalVars></project>')
        for name, expected in [("First", False), ("Second", True)]:
            p = self.prog("scope.xml", xml, name)
            tr = self.run_sc(p, [], ["Ready", "Enabled"], 10)
            self.assertEqual(tr, {"Ready": [expected, expected], "Enabled": [True, True]})
        self.assertIsNotNone(self.prog("ambiguous.xml", xml).load_error)

    def test_indexed_prescan_and_initial_values(self):
        from pathlib import Path
        src = Path(FIX, "timers_hmi", "Fill_Station.L5X").read_text()
        tags = """<Tag Name="Index" DataType="DINT" TagType="Base"/>
<Tag Name="Shots" DataType="BOOL" Dimensions="3" TagType="Base"/>
<Tag Name="Flags" DataType="DINT" Dimensions="3" TagType="Base">
<Data Format="Decorated"><Array DataType="DINT" Dimensions="3">
<Element Index="[2]" Value="1"/><Element Index="[1]" Value="8"/><Element Index="[0]" Value="0"/>
</Array></Data></Tag>"""
        src = src.replace("<Tags/>", "<Tags>" + tags + "</Tags>").replace("XIC(Start_PB)", "XIC(Flags[1].3)")
        src = src.replace("ONS(Start_OS)", "ONS(Shots[Index])").replace("OTE(Fill_Valve)", "OTE(Flags[Index].4)")
        src = src.replace("</Programs>", '<Program Name="Other" Disabled="true"><Tags>' +
                          tags.replace('Value="8"', 'Value="0"') + '</Tags><Routines/></Program></Programs>')
        p = self.prog("arrays.L5X", src, "MainRoutine")
        initial = {"Index": 1, "Stop_PB": True}
        sc = dict(observe=["Flags[1]", "Flags[1].3", "Shots[1]"], scan_ms=10, duration_ms=20,
                  initial=initial, events=[dict(at_ms=10, power_cycle=True)])
        tr, err = sim.run_scenario(p, sc)
        self.assertIsNone(err)
        self.assertEqual(tr, {"Flags[1]": [24]*3, "Flags[1].3": [True]*3, "Shots[1]": [True]*3})
        tr, err = sim.run_scenario(p, dict(sc, initial={**initial, "Flags[1]": 0}))
        self.assertEqual(tr["Flags[1]"], [0]*3)
        for index in (-1, 3):
            _, err = sim.run_scenario(p, dict(sc, initial=dict(initial, Index=index),
                                               events=[dict(at_ms=0, power_cycle=True)]))
            self.assertIn("invalid array element", err.reason)
        for bad in ('Index="[1]"', 'Index="[3]"', 'Index="[bad]"'):
            q = self.prog("bad.L5X", src.replace('Index="[2]"', bad), "MainRoutine")
            self.assertIn("initializer", q.load_error.reason)

    def test_l5k_array_initial_values(self):
        src = """IE_VER := 2.6;
CONTROLLER Station (ProcessorType := 1769-L33ER, Major := 33)
 TAG
  Flags : DINT[3] := [0,16#0000_0008,0];
  Active : BOOL := 0;
 END_TAG
 PROGRAM MainProgram (Main := MainRoutine, Mode := 0, DisableFlag := 0)
  ROUTINE MainRoutine
   N: XIC(Flags[1].3)OTE(Active);
  END_ROUTINE
 END_PROGRAM
END_CONTROLLER
"""
        p = self.prog("bits.L5K", src, "MainRoutine")
        tr = self.run_sc(p, [dict(at_ms=10, set={"Flags[1]": 0})], ["Flags[1]", "Active"], 10)
        self.assertEqual(tr, {"Flags[1]": [8, 0], "Active": [True, False]})
        for value in ("[0,0]", "[0,unknown,0]", "[[0,8,0]]"):
            q = self.prog("bad.L5K", src.replace("[0,16#0000_0008,0]", value), "MainRoutine")
            self.assertIsNotNone(q.load_error)

    def test_scaled_array_input_and_export_literals(self):
        import make_tests
        text = """FUNCTION_BLOCK Foo
VAR_INPUT
 Signal : DINT;
END_VAR
VAR_OUTPUT
 Value : DINT;
END_VAR
Value := Signal;
END_FUNCTION_BLOCK
"""
        p = self.prog("foo.st", text, "Foo")
        sc = dict(id="A", initial={"Signal": 1.6}, scan_ms=10, duration_ms=60,
                  events=[dict(at_ms=30, set={"Signal": -2.5})], observe=["Value"])
        fb, ins, _, tests = make_tests.build(p.path, "Foo", [sc], [])
        st = make_tests.render_plain(fb, ins, tests, p.path, False)
        self.assertIn("Signal := 2;", st)
        self.assertIn("Signal := -2;", st)
        for fw in ("cfunit", "tcunit"):
            self.assertIn("Signal := 2;", make_tests.method_body("Foo", tests[0], ins, fw))
        for typ, key in [("INT", "Signal"), ("ARRAY[0..1] OF INT", "Signal[0]")]:
            q = self.prog("wide.st", text.replace("Signal : DINT", "Signal : " + typ)
                          .replace(":= Signal;", ":= " + key + ";"), "Foo")
            trace = self.run_sc(q, [dict(at_ms=10, set={"Raw": -32769}), dict(at_ms=20, set={"Raw": 100})],
                                ["Value"], 20, {"Raw": 32768}, rename={"Raw": (key.lower(), (0, 32767, 0, 32767))})
            self.assertEqual(trace["Value"], [32767, -32768, 100])

    def test_elapsed_at_expiry(self):
        p = self.prog("Timer.st", """FUNCTION_BLOCK ClockTest
VAR_INPUT
 Run : BOOL;
 Drop : BOOL;
END_VAR
VAR
 OnDelay : TON;
 OffDelay : TOF;
 Pulse : TP;
END_VAR
OnDelay(IN := Run, PT := T#1ms);
OffDelay(IN := Drop, PT := T#1ms);
Pulse(IN := Run, PT := T#1ms);
END_FUNCTION_BLOCK
""", "ClockTest")
        q = self.prog("clock.txt", "XIC(Run)TON(T1,1,0);\nXIC(Drop)TOF(T2,1,0);\nXIC(Run)RTO(T3,1,0);\n")
        for prog, names in [(p, ["OnDelay.Q", "OffDelay.Q", "Pulse.Q"]), (q, ["T1.DN", "T2.DN", "T3.DN"])]:
            t = self.run_sc(prog, [dict(at_ms=1.3, set={"Run": True, "Drop": False})], names, 2.3,
                            {"Drop": True}, 0.1)
            self.assertEqual(t[names[0]][22:], [False, True])
            self.assertEqual(t[names[1]][22:], [True, False])
            self.assertEqual(t[names[2]][22:], [True, False] if prog is p else [False, True])

    def test_discrete_equality(self):
        for a, b, same in [(True, 1.5, False), (0.9, False, False), (True, 1, True), (0.0, False, True)]:
            first, _ = sim.compare_traces(dict(observe=["A"], scan_ms=10), {"A": [a]}, {"A": [b]}, 10)
            self.assertEqual(first is None, same)



class StartupAndPrecision(Base):
    ST = """VAR_GLOBAL
 Shared : BOOL := FALSE;
END_VAR
PROGRAM Startup
VAR_EXTERNAL
 Shared : BOOL;
END_VAR
VAR
 BootFlag : BOOL := TRUE;
END_VAR
Shared := BootFlag;
BootFlag := FALSE;
END_PROGRAM
PROGRAM Main
VAR_EXTERNAL
 Shared : BOOL;
END_VAR
VAR
 Enabled : BOOL := FALSE;
END_VAR
VAR_OUTPUT
 Result : BOOL;
END_VAR
Result := Shared;
END_PROGRAM
"""
    XML = """<project xmlns="http://www.plcopen.org/xml/tc6_0201"><types><pous>
<pou name="Startup" pouType="program"><interface>
<localVars><variable name="BootFlag"><type><BOOL/></type><initialValue><simpleValue value="TRUE"/></initialValue></variable></localVars>
<externalVars><variable name="Shared"><type><BOOL/></type></variable></externalVars>
</interface><body><ST><xhtml>Shared := BootFlag; BootFlag := FALSE;</xhtml></ST></body></pou>
<pou name="Main" pouType="program"><interface>
<outputVars><variable name="Result"><type><BOOL/></type></variable></outputVars>
<externalVars><variable name="Shared"><type><BOOL/></type></variable></externalVars>
<localVars><variable name="Enabled"><type><BOOL/></type><initialValue><simpleValue value="FALSE"/></initialValue></variable></localVars>
</interface><body><ST><xhtml>Result := Shared;</xhtml></ST></body></pou>
</pous></types><globalVars><variable name="Shared"><type><BOOL/></type>
<initialValue><simpleValue value="FALSE"/></initialValue></variable></globalVars></project>"""

    def test_startup_scope_and_restart(self):
        for path, source in (("boot.st", self.ST), ("boot.xml", self.XML)):
            for body in (source, source.replace("BootFlag", "Enabled"), source.replace("Startup", "Configure")):
                with self.subTest(path=path, body=body):
                    p = self.prog(path, body, "Main")
                    tr = self.run_sc(p, [dict(at_ms=10, power_cycle=True)], ["Result", "Shared", "Enabled"], 20)
                    expected = ["Startup" in body] * 3
                    self.assertEqual(tr, {"Result": expected, "Shared": expected, "Enabled": [False]*3})
                    self.assertFalse(sim.known_signal(p, "bootflag"))
                    self.assertFalse(sim.known_signal(p, "@startup0:bootflag"))
            for bad in (source.replace("Result := Shared", "Result := BootFlag"),
                        source.replace("Shared := BootFlag", "Shared := Enabled"),
                        source.replace("TRUE", "unknown_value")):
                p = self.prog(path, bad, "Main")
                _, err = sim.run_scenario(p, dict(observe=["Result"], scan_ms=10, duration_ms=10))
                self.assertIsNotNone(err)

    def test_startup_shadowed_global(self):
        main = self.ST.split("PROGRAM Main")[1].replace("VAR_EXTERNAL", "VAR")
        p = self.prog("shadow.st", self.ST.split("PROGRAM Main")[0] + "PROGRAM Main" + main, "Main")
        self.assertEqual(self.run_sc(p, [], ["Result"], 10)["Result"], [False, False])
        p = self.prog("external.st", self.ST.split("END_VAR", 1)[1], "Main")
        self.assertEqual(self.run_sc(p, [], ["Result"], 10)["Result"], [True, True])

    def test_initialized_array(self):
        text = """FUNCTION_BLOCK Sample
VAR_OUTPUT
 Out : DINT;
END_VAR
VAR
 Values : ARRAY[0..2] OF DINT := [1,8,3];
END_VAR
Out := Values[1];
END_FUNCTION_BLOCK
"""
        for dtype in ("DINT", "INT"):
            p = self.prog("values.st", text.replace("OF DINT", "OF " + dtype), "Sample")
            self.assertEqual(self.run_sc(p, [], ["Out", "Values[1]"], 10), {"Out": [8, 8], "Values[1]": [8, 8]})
        p = self.prog("bad.st", text.replace("[1,8,3]", "[1,8]"), "Sample")
        self.assertIsNotNone(p.load_error)

    def test_exact_mixed_absolute_distance(self):
        large = 2**53 + 1
        for a, b, tol, match in [(large, float(large-1), 0, False), (large, float(large-1), .5, False),
                                 (large, float(large-1), 1, True), (large, float(large+1), 1, True),
                                 (-large, -float(large-1), .5, False), (large, large, 0, True),
                                 (large-1, float(large-1), 0, True), (True, 1.5, 10, False),
                                 (False, 0, 0, True), (True, 1.0, 0, True)]:
            for x, y in ((a, b), (b, a)):
                first, _ = sim.compare_traces(dict(observe=["Total"], scan_ms=10),
                                              {"Total": [x]}, {"Total": [y]}, tol)
                self.assertEqual(first is None, match, (x, y, tol))


class DeclarationScope(Base):
    GLOBAL = """VAR_GLOBAL
 Shared : BOOL := TRUE;
END_VAR
"""
    START = """PROGRAM Startup
VAR_EXTERNAL
 Shared : BOOL;
END_VAR
Shared := TRUE;
END_PROGRAM
"""
    READER = """FUNCTION_BLOCK Reader
VAR_EXTERNAL
 Shared : BOOL;
END_VAR
VAR_OUTPUT
 Value : BOOL;
END_VAR
Value := Shared;
END_FUNCTION_BLOCK
"""
    MAIN = """PROGRAM Main
VAR
 Shared : BOOL;
 Child : Reader;
END_VAR
VAR_OUTPUT
 Result : BOOL;
END_VAR
Child();
Result := Child.Value;
END_PROGRAM
"""

    def trace(self, source, *names):
        p = self.prog("main.st", source, "Main")
        return self.run_sc(p, [dict(at_ms=10, power_cycle=True)], list(names), 20)

    def test_default_and_explicit_locals_never_import_global(self):
        main = self.MAIN.replace(" Child : Reader;", "").replace("Child();", "").replace("Child.Value", "Shared")
        for routine in ("", self.START, self.START.replace("Startup", "Configure")):
            prefix = self.GLOBAL + routine
            self.assertEqual(self.trace(prefix + main, "Result")["Result"], [False]*3)
            external = main.replace("VAR\n", "VAR_EXTERNAL\n", 1)
            self.assertEqual(self.trace(prefix + external, "Result")["Result"], [True]*3)
            for name in ("Shared", "Other"):
                for dtype, value in (("BOOL", False), ("DINT := 23", 23), ("BOOL := FALSE", False)):
                    local = self.MAIN.replace("Shared : BOOL", name + " : " + dtype)
                    pre = prefix.replace("TRUE;", "FALSE;", 1) if routine == self.START else prefix
                    tr = self.trace(pre + self.READER + local, name, "Child.Value", "Result")
                    self.assertEqual(tr, {name: [value]*3, "Child.Value": [True]*3, "Result": [True]*3})

    def test_nested_read_write_and_separate_instances(self):
        wrapper = """FUNCTION_BLOCK Wrapper
VAR
 Shared : INT := 17;
 Inner : Reader;
END_VAR
VAR_OUTPUT
 Seen : BOOL;
END_VAR
Inner();
Seen := Inner.Value;
Shared := Shared + 1;
END_FUNCTION_BLOCK
"""
        reader = self.READER.replace("Value := Shared;", "Value := Shared; Shared := NOT Shared;")
        main = self.MAIN.replace("Child : Reader;", "A : Wrapper;\n B : Wrapper;").replace(
            "Child();", "A(); B();").replace("Child.Value", "A.Seen AND NOT B.Seen")
        for boot in ("", self.START):
            tr = self.trace(self.GLOBAL + boot + reader + wrapper + main,
                            "Shared", "A.Shared", "B.Shared", "A.Inner.Value", "B.Inner.Value", "Result")
            self.assertEqual(tr, {"Shared": [False]*3, "A.Shared": [18, 18, 19], "B.Shared": [18, 18, 19],
                                  "A.Inner.Value": [True]*3, "B.Inner.Value": [False]*3, "Result": [True]*3})

    def test_conflicts_cannot_fall_through_to_caller(self):
        for source in (self.READER + self.MAIN, self.GLOBAL * 2 + self.READER + self.MAIN,
                       self.GLOBAL + self.READER.replace("Shared : BOOL", "Shared : DINT") + self.MAIN,
                       self.GLOBAL + self.READER.replace("Value := Shared", "Value := Result") + self.MAIN,
                       self.GLOBAL + self.READER.replace("Value : BOOL;", "Shared : BOOL;\n Value : BOOL;") + self.MAIN,
                       self.GLOBAL + self.READER * 2 + self.MAIN,
                       self.GLOBAL + self.READER + self.MAIN.replace("Child.Value", "Value"),
                       self.GLOBAL + self.READER + self.MAIN.replace("Child.Value", "Child.Shared"),
                       self.GLOBAL + self.READER.replace("Shared : BOOL;", "Shared : BOOL := FALSE;") + self.MAIN):
            p = self.prog("conflict.st", source, "Main")
            _, err = sim.run_scenario(p, dict(observe=["Result"], scan_ms=10, duration_ms=10))
            self.assertIsNotNone(err, source)

    def test_restart_qualifiers(self):
        for qualifier, samples in (("NON_RETAIN", [True]*3), ("RETAIN", [True, False, False])):
            for decl, expr in (("BOOL := TRUE", "BootFlag"), ("ARRAY[-1..1] OF BOOL := [FALSE,TRUE,FALSE]", "BootFlag[0]")):
                source = StartupAndPrecision.ST.replace("VAR\n BootFlag : BOOL := TRUE;",
                    "VAR " + qualifier + "\n BootFlag : " + decl + ";").replace(
                    "Shared := BootFlag;\nBootFlag := FALSE;", "Shared := " + expr + ";\n" + expr + " := FALSE;")
                self.assertEqual(self.trace(source, "Result")["Result"], samples)


class OutputAssociations(Base):
    TIMER = """FUNCTION_BLOCK Main
VAR
 Delay : TON;
END_VAR
VAR_OUTPUT
 Result : BOOL;
END_VAR
Delay(IN := TRUE, PT := T#10ms, Q => Result);
END_FUNCTION_BLOCK
"""

    def test_standard_outputs_direct_and_nested(self):
        cases = {
            "TON": ("IN := TRUE, PT := T#10ms", {"Q": [False, False, True], "ET": [0, 0, 10]}),
            "TOF": ("IN := TRUE, PT := T#10ms", {"Q": [True]*3, "ET": [0]*3}),
            "TP": ("IN := TRUE, PT := T#10ms", {"Q": [True, True, False], "ET": [0, 0, 10]}),
            "R_TRIG": ("CLK := TRUE", {"Q": [True, True, False]}),
            "F_TRIG": ("CLK := TRUE", {"Q": [False]*3}),
            "CTU": ("CU := TRUE, PV := 1", {"Q": [True]*3, "CV": [1]*3}),
            "CTD": ("LD := TRUE, PV := 3", {"Q": [False]*3, "CV": [3]*3}),
            "CTUD": ("CU := TRUE, PV := 1", {"QU": [True]*3, "QD": [False]*3, "CV": [1]*3}),
        }
        self.assertEqual(set(cases), set(sim.FB_OUTPUTS))
        for dtype in sorted(sim.IEC_FBS):
            kind = dtype if dtype in cases else dtype.split("_")[0]
            args, expected = cases[kind]
            for nested in (False, True):
                with self.subTest(dtype=dtype, nested=nested):
                    decl = "".join(" Out%s : %s;\n" % (n, {"ET": "TIME", "CV": "DINT"}.get(n, "BOOL"))
                                   for n in expected)
                    calls = ", ".join("%s => Out%s" % (n, n) for n in expected)
                    src = ("FUNCTION_BLOCK Unit\nVAR\n Delay : %s;\nEND_VAR\nVAR_OUTPUT\n%sEND_VAR\n"
                           "Delay(%s, %s);\nEND_FUNCTION_BLOCK\n") % (dtype, decl, args, calls)
                    if nested:
                        outer = ", ".join("Out%s => Out%s" % (n, n) for n in expected)
                        src += ("PROGRAM Main\nVAR\n Child : Unit;\nEND_VAR\nVAR_OUTPUT\n%sEND_VAR\n"
                                "Child(%s);\nEND_PROGRAM\n") % (decl, outer)
                    entry = "Main" if nested else "Unit"
                    p = self.prog("unit.st", src, entry)
                    base = "Child.Delay." if nested else "Delay."
                    want = {prefix+n: trace for prefix in (base, "Out") for n, trace in expected.items()}
                    self.assertEqual(self.run_sc(p, [dict(at_ms=10, power_cycle=True)], list(want), 20), want)
                    bad = "Q" if kind == "CTUD" else "QU"
                    self.assertFalse(sim.known_signal(p, (base + bad).lower()))
                    invalid = src.replace(calls, bad + " => Out" + next(iter(expected)))
                    _, err = sim.run_scenario(self.prog("bad.st", invalid, entry),
                                              dict(observe=list(want), scan_ms=10, duration_ms=20))
                    self.assertIn("has no output", err.reason)

    def test_run_compare_and_generation(self):
        import make_tests
        from pathlib import Path
        from types import SimpleNamespace
        root = Path(self.tmp)
        mapping, scenarios = root / "m.csv", root / "s.json"
        mapping.write_text("old,new\nResult,Result\n")
        sc = dict(id="timer", observe=["Result"], scan_ms=10, duration_ms=100)
        scenarios.write_text(json.dumps([sc]))
        for association in ("Q => Result", "IN => Result", "Unknown => Result", "Q => Result, Q => Result"):
            valid = association == "Q => Result"
            p = self.prog("timer.st", self.TIMER.replace("Q => Result", association), "Main")
            args = SimpleNamespace(program=p.path, entry="Main", scenarios=scenarios, source=p.path, target=p.path,
                                   source_entry="Main", target_entry="Main", mapping=mapping, state_dir=None, tolerance=0)
            run = sim.cmd_run(args)["scenarios"][0]
            self.assertEqual(run["verdict"], "ran" if valid else "not run")
            self.assertEqual(sim.cmd_compare(args)["runs"][0]["verdict"], "match" if valid else "not run")
            if valid:
                self.assertIs(run["final"]["Result"], True)
                self.assertIs(make_tests.build(p.path, "Main", [sc], [])[-1][0]["asserts"][-1]["value"], True)
            else:
                with self.assertRaisesRegex(SystemExit, "not generated"):
                    make_tests.build(p.path, "Main", [sc], [])


if __name__ == "__main__":
    unittest.main()
