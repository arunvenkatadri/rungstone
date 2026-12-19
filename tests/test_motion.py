"""Motion review (motion_check.py): checks against the authored fixtures in fixtures/plc/motion/.

The fixtures are small made-up programs; each bad file is built for one check. These tests hold the checks to
what fixtures/plc/motion/README.md says, and to the rules every motion finding follows: read-only, safety logic
excluded, a thing to look at with its reasoning, unsure where vendors differ, and no all-clear.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
FIX = os.path.join(ROOT, "fixtures", "plc", "motion")
REF = os.path.join(ROOT, "skills", "rungstone-plc", "references", "motion-checks.md")
sys.path.insert(0, SCRIPTS)
import dependency_map as dm  # noqa: E402
import motion_check as mc  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


WORDING = _load("wording_for_motion", os.path.join(ROOT, "tests", "test_wording_lint.py"))


def review(*paths):
    return mc.analyse(dm.load_projects([os.path.join(FIX, *p) if isinstance(p, tuple) else p for p in paths], []))


def review_text(text, name="T.st"):
    d = tempfile.mkdtemp()
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return mc.analyse(dm.load_projects([p], []))


def checks(res):
    return sorted({f["check"] for f in res["findings"]})


def of(res, check):
    return [f for f in res["findings"] if f["check"] == check]


ST_HEAD = """(* test *)
PROGRAM T
  VAR_INPUT
    a : BOOL;
    b : BOOL;
    bStop : BOOL;
    bLim : BOOL;
    lrPos : LREAL;
    lrVel : LREAL;
    nMode : INT;
  END_VAR
  VAR
    Ax : AXIS_REF;
    fbPower : MC_Power;
    fbHome : MC_Home;
    fbHalt : MC_Halt;
    fbM1 : MC_MoveRelative;
    fbM2 : MC_MoveRelative;
    fbAbs : MC_MoveAbsolute;
    bAlarm : BOOL;
    bDone : BOOL;
  END_VAR
  fbPower(Axis := Ax, Enable := TRUE, Enable_Positive := bLim, Enable_Negative := bLim);
  fbHalt(Axis := Ax, Execute := bStop);
  bAlarm := fbPower.Error OR fbHalt.Error OR fbM1.Error OR fbM2.Error OR fbAbs.Error OR fbHome.Error;
  bDone := fbM1.Done OR fbM2.Done OR fbAbs.Done;
"""


class TableTests(unittest.TestCase):
    def setUp(self):
        self.t = mc.load_table()

    def test_rows_are_complete(self):
        kinds = {"power", "home", "move_abs", "move_rel", "move_vel", "move", "jog", "sync", "stop", "halt", "reset",
                 "disable", "status", "other"}
        for name, row in self.t["named"].items():
            self.assertIn(row["kind"], kinds, name)
            self.assertTrue(row["trigger"], name)
            self.assertTrue(row["error"], name)
            self.assert_basis(name, row)
        for name, row in self.t["positional"].items():
            self.assertIn(row["kind"], kinds, name)
            self.assertIn("MotionControl" if not row.get("control") else row["control"], row["operands"], name)
            self.assertIn("ER", row["error"], name)
            self.assert_basis(name, row)

    def assert_basis(self, name, row):
        """Every row says what documentation it was checked against, or is labelled experimental."""
        basis = row.get("basis") or {}
        self.assertTrue(bool(basis.get("checked_against")) != bool(basis.get("experimental")), name)
        for k in basis.get("checked_against") or []:
            self.assertIn(k, self.t["doc_sources"], name)

    def test_dn_rule_only_where_documented(self):
        """Only instructions whose DN is documented as 'initiated' are flagged for advancing on DN (MAH's DN is
        documented as completed-or-aborted in Logix Designer 38)."""
        dn = sorted(k for k, v in self.t["positional"].items() if v.get("dn_means_initiated"))
        self.assertEqual(dn, ["MAJ", "MAM"])
        self.assertIn("DN", self.t["positional"]["MAH"]["complete"])

    def test_required_blocks_present(self):
        for b in ("MC_POWER", "MC_HOME", "MC_MOVEABSOLUTE", "MC_MOVERELATIVE", "MC_MOVEVELOCITY", "MC_STOP",
                  "MC_HALT", "MC_RESET", "MC_MOVEJOG", "MC_JOG"):
            self.assertIn(b, self.t["named"])
        for b in ("MSO", "MSF", "MAH", "MAM", "MAJ", "MAS", "MAFR", "MASD", "MASR", "MGS", "MCS"):
            self.assertIn(b, self.t["positional"])

    def test_reference_names_every_row(self):
        """The reference page is what people read: every block in the data table appears in it, by its name."""
        with open(REF, encoding="utf-8") as f:
            text = f.read().upper()
        for name in list(self.t["named"]) + list(self.t["positional"]):
            self.assertIn(name, text.replace("_", "_"), name)

    def test_dn_is_never_completion_where_documented_as_initiated(self):
        for name, row in self.t["positional"].items():
            if row.get("dn_means_initiated"):
                self.assertNotIn("DN", row["complete"], name)
                self.assertIn("DN", row.get("accepted", []), name)


class GoodFixtureTests(unittest.TestCase):
    def test_st_good_has_no_findings(self):
        res = review(("st", "Axis_Good.st"))
        self.assertEqual(res["findings"], [])
        self.assertEqual(sorted(res["axes"]), ["AxisX"])
        self.assertEqual(len(res["axes"]["AxisX"]), 5)

    def test_rockwell_good_has_no_findings(self):
        res = review(("rockwell", "Lift_Good.L5X"))
        self.assertEqual(res["findings"], [])
        self.assertEqual(len(res["axes"]["Axis_Lift"]), 5)

    def test_no_findings_is_not_an_all_clear(self):
        res = review(("st", "Axis_Good.st"))
        md = mc.to_markdown(res, "Axis_Good.st")
        self.assertIn("No findings does not mean the code or the machine is free of motion problems", md)
        self.assertIn("Traced by reading, not simulated or hardware-tested", md)
        self.assertIn("safety motion functions", md)
        for bad in (r"\bsafe\b", r"\bready to run\b", r"\bno (?:problems|issues)\b(?! does not)", r"\bcorrect\b",
                    r"\bpassed\b"):
            self.assertFalse(re.search(bad, md, re.I), bad)


class BadFixtureTests(unittest.TestCase):
    def test_ready(self):
        res = review(("st", "Bad_Ready.st"))
        f = of(res, "move_before_ready")
        self.assertEqual(sorted(x["axis"] for x in f), ["AxisA", "AxisB"])
        a = next(x for x in f if x["axis"] == "AxisA")
        self.assertEqual(a["confidence"], "look")
        self.assertIn("no power-on", a["detail"])
        b = next(x for x in f if x["axis"] == "AxisB")
        self.assertEqual(b["confidence"], "unsure")
        self.assertEqual(b["severity"], "medium")   # a homing command exists, the move doesn't use it
        self.assertIn("encoder", b["unsure"])

    def test_errors(self):
        res = review(("st", "Bad_Errors.st"))
        self.assertEqual(checks(res), ["ignored_errors"])
        f = of(res, "ignored_errors")[0]
        self.assertEqual(f["instance"], "fbMove")
        self.assertEqual((f["severity"], f["confidence"]), ("low", "unsure"))   # fbPower.Error is read

    def test_errors_medium_without_axis_level(self):
        res = review_text(ST_HEAD.replace("fbPower.Error OR ", "") .replace("fbM1.Error OR ", "") +
                          "  fbM1(Axis := Ax, Execute := a AND fbPower.Status, Distance := lrPos, Velocity := lrVel);\nEND_PROGRAM\n")
        f = [x for x in of(res, "ignored_errors") if x["instance"] == "fbM1"]
        self.assertEqual((f[0]["severity"], f[0]["confidence"]), ("medium", "look"))
        self.assertIn("fbPower", {x["instance"] for x in of(res, "ignored_errors")})

    def test_wait(self):
        res = review(("st", "Bad_Wait.st"))
        self.assertEqual(checks(res), ["no_wait_for_done"])
        f = of(res, "no_wait_for_done")[0]
        self.assertEqual(f["instance"], "fbMove1")
        self.assertIn("step 10", f["detail"])
        self.assertIn("step 20", f["detail"])
        self.assertTrue(any("no condition" in r for r in f["reasoning"]))

    def test_stop(self):
        res = review(("st", "Bad_Stop.st"))
        self.assertEqual(checks(res), ["no_stop_path"])
        self.assertEqual(of(res, "no_stop_path")[0]["severity"], "high")

    def test_competing(self):
        res = review(("st", "Bad_Competing.st"))
        self.assertEqual(checks(res), ["competing_commands"])
        f = of(res, "competing_commands")[0]
        self.assertEqual({f["instance"]}, {"fbJog"})
        self.assertEqual(f["confidence"], "unsure")
        self.assertIn("fbMove", f["detail"])

    def test_values(self):
        res = review(("st", "Bad_Values.st"))
        self.assertEqual(checks(res), ["hardcoded_motion_values", "no_travel_limit_handling"])
        f = of(res, "hardcoded_motion_values")[0]
        self.assertIn("Distance", f["detail"])
        self.assertIn("Velocity", f["detail"])
        self.assertNotIn("Acceleration", f["detail"])     # 0 = the configured value on Beckhoff
        self.assertTrue(any("Acceleration := 0" in r for r in f["reasoning"]))

    def test_recovery(self):
        res = review(("st", "Bad_Recovery.st"))
        self.assertEqual(checks(res), ["fault_recovery"])
        f = of(res, "fault_recovery")[0]
        self.assertEqual((f["instance"], f["confidence"]), ("fbReset", "unsure"))

    def test_siemens_scl(self):
        res = review(("siemens", "FB_Feeder.scl"))
        self.assertEqual(checks(res), ["hardcoded_motion_values", "ignored_errors", "move_before_ready",
                                       "no_travel_limit_handling"])
        h = of(res, "hardcoded_motion_values")[0]
        self.assertNotIn("Acceleration", h["detail"])      # -1.0 = configured dynamics on Siemens
        self.assertTrue(any("MC_Halt_DB" in x["name"] for x in res["not_assessed"]))
        self.assertEqual(of(res, "move_before_ready")[0]["confidence"], "unsure")

    def test_graphical(self):
        res = review(("graphical", "Gantry_PLCopen.xml"))
        self.assertEqual(sorted(res["axes"]), ["AxisX", "AxisZ"])   # Axis := fbPower.Axis followed back
        self.assertEqual(checks(res), ["ignored_errors", "move_before_ready", "no_stop_path", "no_travel_limit_handling",
                                       "no_wait_for_done"])
        w = of(res, "no_wait_for_done")
        self.assertEqual([x["instance"] for x in w], ["fbOut"])      # fbBack's step waits on fbBack.Done
        self.assertEqual(w[0]["severity"], "medium")                 # step time is not a completion signal
        self.assertIn("step MoveOut", w[0]["where"])
        self.assertTrue(all(x["axis"] == "AxisX" for x in res["findings"] if x["check"] != "no_wait_for_done"))

    def test_rockwell_bad(self):
        res = review(("rockwell", "Lift_Bad.L5X"))
        self.assertEqual(checks(res), ["competing_commands", "hardcoded_motion_values", "ignored_errors",
                                       "move_before_ready", "no_stop_path", "no_travel_limit_handling",
                                       "no_wait_for_done"])
        dn = [f for f in of(res, "no_wait_for_done") if ".DN" in f["detail"]]
        self.assertEqual(len(dn), 1)
        self.assertEqual((dn[0]["instance"], dn[0]["confidence"]), ("MAM_Lift1", "look"))
        comp = of(res, "competing_commands")
        self.assertEqual(sorted(f["instance"] for f in comp), ["MAM_Lift1", "MAM_Lift2"])
        self.assertTrue(all("MAJ_Lift" in f["detail"] for f in comp))
        self.assertEqual(len(of(res, "ignored_errors")), 4)
        h = of(res, "hardcoded_motion_values")
        self.assertEqual([f["instance"] for f in h], ["MAM_Lift1"])

    def test_every_finding_shows_its_reasoning(self):
        for p in (("st", "Bad_Ready.st"), ("rockwell", "Lift_Bad.L5X"), ("graphical", "Gantry_PLCopen.xml"),
                  ("siemens", "FB_Feeder.scl")):
            res = review(p)
            for f in res["findings"]:
                for k in ("file", "where", "axis", "detail", "why", "look_at"):
                    self.assertTrue(f.get(k), (p, k, f))
                self.assertGreaterEqual(len(f["reasoning"]), 1)
                self.assertIn(f["confidence"], ("look", "unsure"))
                if f["confidence"] == "unsure":
                    self.assertTrue(f["unsure"])
            md = mc.to_markdown(res, "x")
            self.assertEqual(len(re.findall(r"Look at(?: \(experimental\))?: ", md)), len(res["findings"]))
            for f in res["findings"]:
                self.assertIsInstance(f["experimental"], bool)
                if f["check"] in mc.EXPERIMENTAL_CHECKS:
                    self.assertTrue(f["experimental"], f)
                if f["experimental"]:
                    self.assertIn("Experimental:", f["experimental_reason"])
            self.assertEqual(md.count("(experimental): "), sum(1 for f in res["findings"] if f["experimental"]))
            self.assertEqual(WORDING.wording_hits("motion.md", md), [])
            self.assertFalse(re.search(r"\b(?:safe|ready to run)\b", md, re.I), p)


class RuleTests(unittest.TestCase):
    """The stand-down rules: what keeps a check quiet."""

    def test_finding_on_an_unchecked_block_row_is_experimental(self):
        """MC_MoveAdditive's row was not checked against documentation, so its findings say experimental."""
        res = review_text("""(* test *)
PROGRAM T
  VAR
    Ax : AXIS_REF;
    fbPower : MC_Power;
    fbHalt : MC_Halt;
    fbAdd : MC_MoveAdditive;
    go : BOOL;
    bStop : BOOL;
  END_VAR
  fbPower(Axis := Ax, Enable := TRUE);
  fbHalt(Axis := Ax, Execute := bStop);
  fbAdd(Axis := Ax, Execute := go, Distance := 10.0, Velocity := 5.0);
END_PROGRAM
""")
        errs = [f for f in of(res, "ignored_errors") if f["block"] == "MC_MOVEADDITIVE"]
        self.assertTrue(errs)
        self.assertTrue(all(f["experimental"] for f in errs))
        self.assertIn("MC_MOVEADDITIVE row", errs[0]["experimental_reason"])
        self.assertGreaterEqual(res["summary"]["experimental"], len(errs))

    def test_case_branches_are_exclusive(self):
        res = review_text(ST_HEAD + """  CASE nMode OF
    1: fbM1(Axis := Ax, Execute := a, Distance := lrPos, Velocity := lrVel);
    2: fbM2(Axis := Ax, Execute := b, Distance := lrPos, Velocity := lrVel);
  END_CASE
END_PROGRAM
""")
        self.assertEqual(of(res, "competing_commands"), [])

    def test_if_else_and_complementary_conditions_are_exclusive(self):
        res = review_text(ST_HEAD + """  IF a THEN
    fbM1(Axis := Ax, Execute := b, Distance := lrPos, Velocity := lrVel);
  ELSE
    fbM2(Axis := Ax, Execute := b, Distance := lrPos, Velocity := lrVel);
  END_IF
END_PROGRAM
""")
        self.assertEqual(of(res, "competing_commands"), [])
        res = review_text(ST_HEAD + """  fbM1(Axis := Ax, Execute := a AND b, Distance := lrPos, Velocity := lrVel);
  fbM2(Axis := Ax, Execute := NOT a AND b, Distance := lrPos, Velocity := lrVel);
END_PROGRAM
""")
        self.assertEqual(of(res, "competing_commands"), [])

    def test_handshake_is_not_competing(self):
        res = review_text(ST_HEAD + """  fbM1(Axis := Ax, Execute := a, Distance := lrPos, Velocity := lrVel);
  fbM2(Axis := Ax, Execute := fbM1.Done, Distance := lrPos, Velocity := lrVel);
END_PROGRAM
""")
        self.assertEqual(of(res, "competing_commands"), [])

    def test_statement_without_semicolon_before_end_if(self):
        res = review_text(ST_HEAD + """  IF a THEN
    fbM1(Axis := Ax, Execute := b, Distance := lrPos, Velocity := lrVel)
  ELSE
    fbM2(Axis := Ax, Execute := b, Distance := lrPos, Velocity := lrVel)
  END_IF
END_PROGRAM
""")
        self.assertEqual(len(res["axes"]["Ax"]), 4)   # power, halt, fbM1, fbM2
        self.assertEqual(of(res, "competing_commands"), [])

    def test_error_read_through_a_qualified_path(self):
        res = review_text(ST_HEAD.replace("fbM1.Error OR ", "") + """  fbM1(Axis := Ax, Execute := a, Distance := lrPos, Velocity := lrVel);
  bAlarm := T.fbM1.Error;
END_PROGRAM
""")
        self.assertEqual([f for f in of(res, "ignored_errors") if f["instance"] == "fbM1"], [])

    def test_independent_triggers_compete(self):
        res = review_text(ST_HEAD + """  fbM1(Axis := Ax, Execute := a, Distance := lrPos, Velocity := lrVel);
  fbM2(Axis := Ax, Execute := b, Distance := lrPos, Velocity := lrVel);
END_PROGRAM
""")
        self.assertEqual(len(of(res, "competing_commands")), 1)

    def test_homing_through_a_flag(self):
        """A homed flag set from MC_Home.Done counts as homing evidence (data flow through the IF)."""
        body = """  fbHome(Axis := Ax, Execute := fbPower.Status AND NOT bHomed);
  IF fbHome.Done THEN
    bHomed := TRUE;
  END_IF
  IF bStop THEN bHomed := FALSE; END_IF
  fbAbs(Axis := Ax, Execute := a AND bHomed, Position := lrPos, Velocity := lrVel);
END_PROGRAM
"""
        res = review_text(ST_HEAD.replace("bDone : BOOL;", "bDone : BOOL;\n    bHomed : BOOL;") + body)
        self.assertEqual(of(res, "move_before_ready"), [])
        res = review_text(ST_HEAD.replace("bDone : BOOL;", "bDone : BOOL;\n    bHomed : BOOL;") +
                          body.replace("a AND bHomed", "a"))
        self.assertEqual(len(of(res, "move_before_ready")), 1)

    def test_unknown_axis_member_stands_down(self):
        res = review_text(ST_HEAD + """  fbAbs(Axis := Ax, Execute := a AND Ax.Status.SomethingVendorSpecific, Position := lrPos, Velocity := lrVel);
END_PROGRAM
""")
        self.assertEqual(of(res, "move_before_ready"), [])
        self.assertTrue(any("does not classify" in x["reason"] for x in res["not_assessed"]))

    def test_axis_homed_member_is_evidence(self):
        res = review_text(ST_HEAD + """  fbAbs(Axis := Ax, Execute := a AND Ax.Status.Homed, Position := lrPos, Velocity := lrVel);
END_PROGRAM
""")
        self.assertEqual(of(res, "move_before_ready"), [])

    def test_parameter_axis_is_not_assessed_for_power_and_stop(self):
        res = review_text("""(* test *)
FUNCTION_BLOCK FB_Ax
  VAR_IN_OUT
    Axis : AXIS_REF;
  END_VAR
  VAR_INPUT
    a : BOOL;
    lrPos : LREAL;
  END_VAR
  VAR
    fbM : MC_MoveRelative;
    bE : BOOL;
  END_VAR
  fbM(Axis := Axis, Execute := a, Distance := lrPos, Velocity := lrVel);
  bE := fbM.Error;
END_FUNCTION_BLOCK
""")
        self.assertEqual(of(res, "move_before_ready"), [])
        self.assertEqual(of(res, "no_stop_path"), [])
        self.assertTrue(any("parameter" in x["reason"] for x in res["not_assessed"]))

    def test_dead_power_on(self):
        res = review_text(ST_HEAD.replace("Enable := TRUE", "Enable := FALSE") +
                          "  fbM1(Axis := Ax, Execute := a, Distance := lrPos, Velocity := lrVel);\nEND_PROGRAM\n")
        f = of(res, "move_before_ready")
        self.assertEqual(len(f), 1)
        self.assertIn("FALSE", f[0]["detail"])

    def test_logix_structured_text_positional(self):
        res = review_text("""(* test *)
PROGRAM T
  VAR
    Ax1 : AXIS_CIP_DRIVE;
    MAM_1 : MOTION_INSTRUCTION;
    MSO_1 : MOTION_INSTRUCTION;
    MAS_1 : MOTION_INSTRUCTION;
  END_VAR
  IF a THEN MSO(Ax1, MSO_1); END_IF;
  IF a AND Ax1.AxisHomedStatus THEN
    MAM(Ax1, MAM_1, 0, Pos, Spd, Units per sec, Acc, Units per sec2, Acc, Units per sec2, Trapezoidal, 0, 0, Units per sec3, Disabled, Programmed, 0, None, 0, 0);
  END_IF;
  IF bStop OR Fault THEN MAS(Ax1, MAS_1, All, No, 0, Units per sec2, No, 0, Units per sec3); END_IF;
  Fault := MSO_1.ER OR MAM_1.ER OR MAS_1.ER;
END_PROGRAM
""")
        self.assertEqual(res["axes"], {"Ax1": ["MAM_1 (MAM)", "MAS_1 (MAS)", "MSO_1 (MSO)"]})
        self.assertEqual(checks(res), ["no_travel_limit_handling"])

    def test_non_literal_move_type_is_not_judged(self):
        res = review_text("""(* test *)
PROGRAM T
  VAR
    Ax1 : AXIS_CIP_DRIVE;
    MAM_1 : MOTION_INSTRUCTION;
    MSO_1 : MOTION_INSTRUCTION;
    MAS_1 : MOTION_INSTRUCTION;
    MType : DINT;
  END_VAR
  MSO(Ax1, MSO_1);
  IF a THEN MAM(Ax1, MAM_1, MType, Pos, Spd, Units per sec, Acc, Units per sec2, Acc, Units per sec2); END_IF;
  IF bStop THEN MAS(Ax1, MAS_1, All); END_IF;
  Fault := MSO_1.ER OR MAM_1.ER OR MAS_1.ER;
END_PROGRAM
""")
        self.assertEqual(of(res, "move_before_ready"), [])
        self.assertTrue(any("move type" in x["reason"] for x in res["not_assessed"]))


class SafetyTests(unittest.TestCase):
    def test_safety_named_pou_is_not_reviewed(self):
        res = review_text("""(* test *)
PROGRAM SafetyMotion
  VAR
    Ax : AXIS_REF;
    fbM : MC_MoveAbsolute;
  END_VAR
  fbM(Axis := Ax, Execute := a, Position := 10.0, Velocity := 5.0);
END_PROGRAM
""", "SafetyMotion.st")
        self.assertEqual(res["findings"], [])
        self.assertEqual(res["axes"], {})
        self.assertTrue(res["excluded_safety"])
        self.assertIn("Not reviewed (safety-related, excluded)", mc.to_markdown(res, "x"))

    def test_guardlogix_safety_program_excluded(self):
        res = mc.analyse(dm.load_projects([os.path.join(ROOT, "fixtures", "plc", "estop", "Conveyor_Cell.L5X")], []))
        self.assertTrue(any("Safety" in (x["name"] or "") for x in res["excluded_safety"]))
        self.assertEqual(res["findings"], [])

    def test_scope_note_everywhere(self):
        res = review(("rockwell", "Lift_Bad.L5X"))
        self.assertIn("Safety-rated logic and safety motion functions", res["scope"])
        self.assertIn(mc.SCOPE_NOTE, res["limits"])
        self.assertIn(mc.NO_ALL_CLEAR, res["limits"])


class CommandLineTests(unittest.TestCase):
    def run_cli(self, *args):
        p = subprocess.run([sys.executable, "-m", "rungstone"] + list(args), cwd=ROOT, capture_output=True,
                           text=True, timeout=120)
        return p.returncode, p.stdout, p.stderr

    def test_motion_subcommand(self):
        rc, out, _ = self.run_cli("motion", os.path.join(FIX, "rockwell", "Lift_Bad.L5X"))
        self.assertEqual(rc, 1)          # high findings
        self.assertIn("# Motion review", out)
        rc, out, _ = self.run_cli("motion", os.path.join(FIX, "st", "Axis_Good.st"), "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["findings"], [])
        rc, _, _ = self.run_cli("motion", os.path.join(FIX, "rockwell", "Lift_Bad.L5X"), "--fail-on", "none")
        self.assertEqual(rc, 0)

    def test_script_writes_md_and_json(self):
        d = tempfile.mkdtemp()
        p = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "motion_check.py"),
                            os.path.join(FIX, "graphical", "Gantry_PLCopen.xml"), "--md", os.path.join(d, "m.md"),
                            "-o", os.path.join(d, "m.json")], capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(d, "m.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["tool"], "rungstone/motion_check")


if __name__ == "__main__":
    unittest.main()
