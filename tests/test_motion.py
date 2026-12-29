"""Motion review (motion_check.py): checks against the authored fixtures in fixtures/plc/motion/.

The fixtures are small made-up programs. Some reproduce patterns an independent review found in real
open-licence projects (arrays of axes and of motion blocks, axes held by reference, Beckhoff's JogBackwards);
none copies third-party code. These tests hold the two checks (ignored_errors, hardcoded_motion_values) to what
fixtures/plc/motion/README.md says, and to the rules every motion finding follows: read-only, safety logic
excluded, a thing to look at with its reasoning, unsure where vendors differ, experimental and unsure where
the block's documentation was not confirmed (every Rockwell instruction), and no all-clear.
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

    def assert_basis(self, name, row):
        """Every row says what documentation it was checked against, or is labelled experimental."""
        basis = row.get("basis") or {}
        self.assertTrue(bool(basis.get("checked_against")) != bool(basis.get("experimental")), name)
        for k in basis.get("checked_against") or []:
            self.assertIn(k, self.t["doc_sources"], name)

    def test_rows_are_complete(self):
        kinds = {"power", "home", "move_abs", "move_rel", "move_vel", "move", "jog", "sync", "stop", "halt", "reset",
                 "disable", "status", "other"}
        for name, row in list(self.t["named"].items()) + list(self.t["positional"].items()):
            self.assertIn(row["kind"], kinds, name)
            self.assertTrue(row["error"], name)
            self.assert_basis(name, row)
        for name, row in self.t["named"].items():
            self.assertTrue(row["trigger"], name)
        for name, row in self.t["positional"].items():
            self.assertIn("MotionControl" if not row.get("control") else row["control"], row["operands"], name)

    def test_only_used_fields(self):
        """The table keeps only what the two checks read."""
        allowed = {"kind", "axis", "trigger", "error", "literals", "basis", "axis_error_outputs", "operands",
                   "control", "group"}
        for name, row in list(self.t["named"].items()) + list(self.t["positional"].items()):
            self.assertLessEqual(set(row), allowed, name)

    def test_every_rockwell_row_is_experimental(self):
        for name, row in self.t["positional"].items():
            self.assertIn("could not be opened by an independent reader", row["basis"]["experimental"], name)

    def test_plcopen_rows_cite_the_specification(self):
        for name in ("MC_POWER", "MC_HOME", "MC_MOVEABSOLUTE", "MC_MOVERELATIVE", "MC_MOVEADDITIVE",
                     "MC_MOVESUPERIMPOSED", "MC_MOVECONTINUOUSABSOLUTE", "MC_MOVECONTINUOUSRELATIVE", "MC_MOVEVELOCITY",
                     "MC_STOP", "MC_HALT", "MC_RESET", "MC_READSTATUS", "MC_READAXISERROR", "MC_READACTUALPOSITION",
                     "MC_READPARAMETER", "MC_READBOOLPARAMETER", "MC_WRITEPARAMETER", "MC_WRITEBOOLPARAMETER",
                     "MC_GEARIN", "MC_GEARINPOS", "MC_CAMIN"):
            b = self.t["named"][name]["basis"]
            self.assertEqual(b["checked_against"], ["plcopen_v2"], name)
            self.assertTrue(b["section"], name)
        self.assertIn("experimental", self.t["named"]["MC_MOVEMODULO"]["basis"])

    def test_mc_jog_inputs_follow_the_vendor_pages(self):
        jog = self.t["named"]["MC_JOG"]
        self.assertIn("JogBackwards", jog["trigger"])      # Beckhoff Tc2_MC2
        self.assertIn("JogBackward", jog["trigger"])       # CODESYS SM3_Basic
        self.assertNotIn("JogBackw", jog["trigger"])
        self.assertNotIn("JogForw", jog["trigger"])

    def test_reference_names_every_row(self):
        """The reference page is what people read: every block in the data table appears in it, by its name."""
        with open(REF, encoding="utf-8") as f:
            text = f.read().upper()
        for name in list(self.t["named"]) + list(self.t["positional"]):
            self.assertIn(name, text, name)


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


class FixtureTests(unittest.TestCase):
    def test_errors(self):
        res = review(("st", "Bad_Errors.st"))
        self.assertEqual(checks(res), ["ignored_errors"])
        f = of(res, "ignored_errors")[0]
        self.assertEqual(f["instance"], "fbMove")
        self.assertEqual((f["severity"], f["confidence"]), ("low", "unsure"))   # fbPower.Error is read

    def test_errors_medium_without_axis_level(self):
        res = review_text(ST_HEAD.replace("fbPower.Error OR ", "").replace("fbM1.Error OR ", "") +
                          "  fbM1(Axis := Ax, Execute := a AND fbPower.Status, Distance := lrPos, Velocity := lrVel);\nEND_PROGRAM\n")
        f = [x for x in of(res, "ignored_errors") if x["instance"] == "fbM1"]
        self.assertEqual((f[0]["severity"], f[0]["confidence"]), ("medium", "look"))
        self.assertIn("fbPower", {x["instance"] for x in of(res, "ignored_errors")})
        # The reasoning says what was searched for, not that the axis error is not read anywhere.
        self.assertTrue(any("not recognised" in r for r in f[0]["reasoning"]))
        self.assertFalse(any("is read for this axis either" in r for r in f[0]["reasoning"]))

    def test_values(self):
        res = review(("st", "Bad_Values.st"))
        self.assertEqual(checks(res), ["hardcoded_motion_values"])
        f = of(res, "hardcoded_motion_values")[0]
        self.assertIn("Distance", f["detail"])
        self.assertIn("Velocity", f["detail"])
        self.assertNotIn("Acceleration", f["detail"])     # 0 = the configured value on Beckhoff
        self.assertTrue(any("Acceleration := 0" in r for r in f["reasoning"]))

    def test_siemens_scl(self):
        res = review(("siemens", "FB_Feeder.scl"))
        self.assertEqual(checks(res), ["hardcoded_motion_values", "ignored_errors"])
        h = of(res, "hardcoded_motion_values")[0]
        self.assertNotIn("Acceleration", h["detail"])      # -1.0 = configured dynamics on Siemens
        self.assertTrue(any("MC_Halt_DB" in x["name"] for x in res["not_assessed"]))

    def test_graphical(self):
        res = review(("graphical", "Gantry_PLCopen.xml"))
        self.assertEqual(sorted(res["axes"]), ["AxisX", "AxisZ"])   # Axis := fbPower.Axis followed back
        self.assertEqual(checks(res), ["ignored_errors"])
        self.assertEqual([(f["instance"], f["axis"]) for f in res["findings"]], [("fbMove", "AxisX")])

    def test_rockwell_findings_are_experimental_and_unsure(self):
        res = review(("rockwell", "Lift_Bad.L5X"))
        self.assertEqual(checks(res), ["hardcoded_motion_values", "ignored_errors"])
        self.assertEqual(len(of(res, "ignored_errors")), 4)
        self.assertEqual([f["instance"] for f in of(res, "hardcoded_motion_values")], ["MAM_Lift1"])
        for f in res["findings"]:
            self.assertTrue(f["experimental"], f)
            self.assertEqual(f["confidence"], "unsure", f)
            self.assertIn("Unconfirmed", f["unsure"])
            self.assertIn("independent reader", f["experimental_reason"])
        self.assertEqual(res["summary"]["experimental"], len(res["findings"]))
        md = mc.to_markdown(res, "x")
        self.assertEqual(md.count("Look at (experimental): "), len(res["findings"]))

    def test_every_finding_shows_its_reasoning(self):
        for p in (("rockwell", "Lift_Bad.L5X"), ("graphical", "Gantry_PLCopen.xml"), ("siemens", "FB_Feeder.scl"),
                  ("st", "Bad_Errors.st"), ("st", "Bad_Values.st"), ("st", "Array_Axes.st"), ("st", "Array_Blocks.st"),
                  ("st", "Ref_Axis.st"), ("st", "Jog_Backwards.st")):
            res = review(p)
            for f in res["findings"]:
                for k in ("file", "where", "axis", "detail", "why", "look_at"):
                    self.assertTrue(f.get(k), (p, k, f))
                self.assertGreaterEqual(len(f["reasoning"]), 1)
                self.assertIn(f["confidence"], ("look", "unsure"))
                if f["confidence"] == "unsure":
                    self.assertTrue(f["unsure"])
                self.assertIsInstance(f["experimental"], bool)
            md = mc.to_markdown(res, "x")
            self.assertEqual(len(re.findall(r"Look at(?: \(experimental\))?: ", md)), len(res["findings"]))
            self.assertEqual(WORDING.wording_hits("motion.md", md), [])
            self.assertFalse(re.search(r"\b(?:safe|ready to run)\b", md, re.I), p)


class RealPatternTests(unittest.TestCase):
    """Patterns an independent review found in real open-licence TwinCAT and CODESYS projects, rebuilt as authored
    fixtures (no third-party code)."""

    def test_array_indices_keep_axes_apart(self):
        res = review(("st", "Array_Axes.st"))
        self.assertEqual(sorted(res["axes"]), ["ax[1]", "ax[2]", "ax[i]"])
        self.assertEqual(res["axes"]["ax[1]"], ["mvA (MC_MOVEABSOLUTE)"])
        self.assertEqual(res["axes"]["ax[2]"], ["mvB (MC_MOVEABSOLUTE)"])
        f = of(res, "ignored_errors")
        self.assertEqual([(x["instance"], x["axis"]) for x in f], [("mvB", "ax[2]")])
        # pw[i].Error is read and pw[i] may drive ax[2]; that is not established, so the finding stays medium, unsure.
        self.assertEqual((f[0]["severity"], f[0]["confidence"]), ("medium", "unsure"))

    def test_literal_indices_are_different_axes(self):
        res = review_text("""(* test *)
PROGRAM T
  VAR
    ax : ARRAY[1..2] OF AXIS_REF;
    pw1 : MC_Power;
    mv2 : MC_MoveRelative;
    go : BOOL;
    bAlarm : BOOL;
    d : LREAL;
  END_VAR
  pw1(Axis := ax[1], Enable := TRUE);
  mv2(Axis := ax[2], Execute := go, Distance := d, Velocity := d);
  bAlarm := pw1.Error;
END_PROGRAM
""")
        f = [x for x in of(res, "ignored_errors") if x["instance"] == "mv2"]
        self.assertEqual(f[0]["severity"], "medium")    # ax[1]'s power error says nothing about ax[2]

    def test_arrays_of_blocks_are_recognised(self):
        res = review(("st", "Array_Blocks.st"))
        self.assertIn("Move[MASTER] (MC_MOVEABSOLUTE)", res["axes"]["Axes[MASTER]"])
        self.assertIn("Power[SLAVE] (MC_POWER)", res["axes"]["Axes[SLAVE]"])
        f = of(res, "ignored_errors")
        self.assertEqual([x["instance"] for x in f], ["Move[MASTER]"])   # its Error is never read
        self.assertEqual(f[0]["axis"], "Axes[MASTER]")

    def test_error_read_on_any_element_counts(self):
        res = review_text("""(* test *)
PROGRAM T
  VAR
    ax : ARRAY[1..3] OF AXIS_REF;
    mv : ARRAY[1..3] OF MC_MoveRelative;
    i : INT;
    go : BOOL;
    bAlarm : BOOL;
    d : LREAL;
  END_VAR
  FOR i := 1 TO 3 DO
    mv[i](Axis := ax[i], Execute := go, Distance := d, Velocity := d);
    IF mv[i].Error THEN
      bAlarm := TRUE;
    END_IF
  END_FOR
END_PROGRAM
""")
        self.assertEqual(of(res, "ignored_errors"), [])

    def test_reference_axis_belongs_to_the_caller(self):
        res = review(("st", "Ref_Axis.st"))
        f = of(res, "ignored_errors")
        self.assertEqual([x["instance"] for x in f], ["fbVel"])
        self.assertEqual(f[0]["confidence"], "unsure")
        self.assertIn("caller", f[0]["unsure"])

    def test_output_bound_to_nothing_is_not_a_read(self):
        # Error =>, binds the output to nothing: not a read. It must not hide a finding or soften another one.
        res = review(("st", "Empty_Binding.st"))
        f = of(res, "ignored_errors")
        self.assertEqual(sorted(x["instance"] for x in f), ["McPower[MASTER]", "McPower[SLAVE]"])
        for x in f:
            self.assertEqual(x["severity"], "medium")
            self.assertFalse(any("used elsewhere" in r for r in x["reasoning"]), x["reasoning"])

    def test_reviewer_minimal_empty_binding(self):
        res = review_text("(* t *)\nPROGRAM E\nVAR\nax : AXIS_REF;\npw : MC_Power;\nmv : MC_MoveAbsolute;\n"
                          "bOn, bGo : BOOL;\np, v : LREAL;\nEND_VAR\npw(Axis:=ax, Enable:=bOn, Status=>, Error=>, ErrorID=>);\n"
                          "mv(Axis:=ax, Execute:=bGo, Position:=p, Velocity:=v);\nEND_PROGRAM\n")
        f = of(res, "ignored_errors")
        self.assertEqual(sorted(x["instance"] for x in f), ["mv", "pw"])
        self.assertTrue(all(x["severity"] == "medium" for x in f))

    def test_error_read_on_another_literal_element_does_not_count(self):
        res = review_text("(* t *)\nPROGRAM L\nVAR\nax : ARRAY[1..2] OF AXIS_REF;\npw : ARRAY[1..2] OF MC_Power;\n"
                          "bOn, bA : BOOL;\nEND_VAR\npw[1](Axis:=ax[1], Enable:=bOn);\npw[2](Axis:=ax[2], Enable:=bOn);\n"
                          "bA := pw[1].Error;\nEND_PROGRAM\n")
        f = of(res, "ignored_errors")
        self.assertEqual([x["instance"] for x in f], ["pw[2]"])

    def test_softening_names_only_blocks_on_the_same_axis(self):
        f = of(review(("st", "Array_Blocks.st")), "ignored_errors")
        line = [r for x in f for r in x["reasoning"] if "used elsewhere" in r]
        self.assertTrue(line)
        self.assertNotIn("Power[SLAVE]", " ".join(line))

    def test_axis_that_may_be_the_same_does_not_soften(self):
        # pw[i] may drive ax[2], but that was not established: say so, keep medium, mark unsure.
        f = of(review(("st", "Array_Axes.st")), "ignored_errors")
        self.assertEqual([(x["instance"], x["severity"], x["confidence"]) for x in f], [("mvB", "medium", "unsure")])
        self.assertFalse(any("used elsewhere" in r for r in f[0]["reasoning"]))
        self.assertTrue(any("may be this axis" in r for r in f[0]["reasoning"]), f[0]["reasoning"])

    def test_same_name_in_another_block_is_not_the_same_axis(self):
        # stStage is VAR_IN_OUT in both blocks; the read in FB_StageStatus does not establish FB_StageEnable's axis.
        f = of(review(("st", "InOut_Same_Name.st")), "ignored_errors")
        self.assertEqual([(x["instance"], x["severity"], x["confidence"]) for x in f], [("mcPower", "medium", "unsure")])
        self.assertFalse(any("used elsewhere" in r for r in f[0]["reasoning"]), f[0]["reasoning"])
        self.assertTrue(any("may be this axis" in r for r in f[0]["reasoning"]), f[0]["reasoning"])
        self.assertIn("caller", f[0]["unsure"])

    def test_name_list_declarations_are_read_and_reviewed(self):
        # The shared parser used to skip a declaration naming several variables, and this was listed under Not
        # assessed. Each name is now typed and reviewed like any other block.
        res = review_text("(* t *)\nPROGRAM P\nVAR\n  axA, axB : AXIS_REF;\n  mvA, mvB : MC_MoveAbsolute;\n"
                          "  bGo : BOOL;\nEND_VAR\nmvA(Axis:=axA, Execute:=bGo);\nmvB(Axis:=axB, Execute:=bGo);\n"
                          "END_PROGRAM\n")
        self.assertEqual([x for x in res["not_assessed"] if "declaration" in x["reason"]], [])
        self.assertEqual(sorted(x["instance"] for x in of(res, "ignored_errors")), ["mvA", "mvB"])

    def test_declarations_not_read_are_reported(self):
        res = review_text("(* t *)\nPROGRAM P\nVAR\n  axA : AXIS_REF;\n  mvA mvB : MC_MoveAbsolute;\n"
                          "  bGo : BOOL;\nEND_VAR\nmvB(Axis:=axA, Execute:=bGo);\nEND_PROGRAM\n")
        na = [x for x in res["not_assessed"] if "mvB" in x["name"]]
        self.assertEqual(len(na), 1, res["not_assessed"])
        self.assertIn("line 5", na[0]["name"])
        self.assertIn("not read", na[0]["reason"])

    def test_one_line_var_declaration_is_read_and_reviewed(self):
        # Until PR #38 the shared parser skipped a declaration on the VAR line, and this was listed under Not
        # assessed. It now reads one-line declaration blocks, so the block is typed and reviewed like any other.
        for decl in ("VAR pw : MC_Power; END_VAR\n", "VAR\nbOn : BOOL; pw : MC_Power;\nEND_VAR\n"):
            res = review_text("(* t *)\nPROGRAM P\n" + decl + "pw(Axis:=ax, Enable:=TRUE);\nEND_PROGRAM\n")
            self.assertEqual([x for x in res["not_assessed"] if "pw : MC_Power" in x["name"]], [], decl)
            self.assertEqual([x["instance"] for x in of(res, "ignored_errors")], ["pw"], decl)

    def test_declarations_that_were_read_are_not_reported(self):
        for p in ("Array_Axes.st", "Array_Blocks.st", "Empty_Binding.st", "Bad_Errors.st"):
            res = review(("st", p))
            self.assertFalse([x for x in res["not_assessed"] if "declaration" in x["reason"]], p)

    def test_axis_member_that_is_only_written_is_not_a_read(self):
        res = review_text("(* t *)\nPROGRAM W\nVAR\nax : AXIS_REF;\nmv : MC_MoveAbsolute;\nbGo : BOOL;\np, v : LREAL;\n"
                          "END_VAR\n"
                          "mv(Axis:=ax, Execute:=bGo, Position:=p, Velocity:=v);\nax.Status.Error := FALSE;\n"
                          "END_PROGRAM\n")
        f = of(res, "ignored_errors")
        self.assertEqual([x["severity"] for x in f], ["medium"])
        self.assertFalse(any("used elsewhere" in r for r in f[0]["reasoning"]))

    def test_unrecognised_axis_error_member_is_unsure(self):
        res = review(("st", "Has_Error.st"))
        f = of(res, "ignored_errors")
        self.assertEqual(sorted(x["instance"] for x in f), ["fbMove", "fbPower"])
        for x in f:
            self.assertEqual((x["severity"], x["confidence"]), ("medium", "unsure"))
            self.assertTrue(any("axis1.mctoplc.std.haserror" in r.lower() for r in x["reasoning"]), x["reasoning"])
            self.assertIn("does not recognise", x["unsure"])

    def test_beckhoff_jog_backwards_is_a_trigger(self):
        res = review(("st", "Jog_Backwards.st"))
        h = of(res, "hardcoded_motion_values")
        self.assertEqual([x["instance"] for x in h], ["jogA"])   # jogB's jog inputs are both FALSE

    def test_several_projects_in_one_run_are_flagged(self):
        d = tempfile.mkdtemp()
        paths = []
        for k in ("a", "b"):
            os.makedirs(os.path.join(d, k))
            p = os.path.join(d, k, "MAIN.st")
            with open(p, "w", encoding="utf-8") as f:
                f.write("(* test *)\nPROGRAM MAIN\n  VAR\n    x : BOOL;\n  END_VAR\n  x := TRUE;\nEND_PROGRAM\n")
            paths.append(p)
        res = mc.analyse(dm.load_projects(paths, []))
        na = [x for x in res["not_assessed"] if x["name"] == "POU main"]
        self.assertEqual(len(na), 1)
        self.assertIn("separate projects", na[0]["reason"])

    def test_file_with_no_program_code_is_not_called_reviewed(self):
        res = review_text("(* nothing *)\nTYPE E_Mode : (Idle, Run); END_TYPE\n")
        self.assertTrue(res["unread_files"])
        md = mc.to_markdown(res, "x")
        self.assertIn("No program code was read from 1 of the files", md)
        self.assertNotIn("No motion commands were found in the files read", md)


class RuleTests(unittest.TestCase):
    def test_runs_on_every_plc_fixture(self):
        """Every export Rungstone reads goes through the motion review without an error (this covers paths no
        motion fixture uses, such as inline SFC action bodies)."""
        import glob
        n = 0
        for f in sorted(glob.glob(os.path.join(ROOT, "fixtures", "plc", "**", "*"), recursive=True)):
            if os.path.isdir(f) or f.endswith((".md", ".json", ".csv", ".txt", ".png", ".svg")):
                continue
            try:
                projects = dm.load_projects([f], [])
            except Exception:   # not a PLC export (the parser's own tests cover these)
                continue
            mc.analyse(projects)
            n += 1
        self.assertGreater(n, 30)

    def test_statement_without_semicolon_before_end_if(self):
        res = review_text(ST_HEAD + """  IF a THEN
    fbM1(Axis := Ax, Execute := b, Distance := lrPos, Velocity := lrVel)
  ELSE
    fbM2(Axis := Ax, Execute := b, Distance := lrPos, Velocity := lrVel)
  END_IF
END_PROGRAM
""")
        self.assertEqual(len(res["axes"]["Ax"]), 4)   # power, halt, fbM1, fbM2

    def test_error_read_through_a_qualified_path(self):
        res = review_text(ST_HEAD.replace("fbM1.Error OR ", "") + """  fbM1(Axis := Ax, Execute := a, Distance := lrPos, Velocity := lrVel);
  bAlarm := T.fbM1.Error;
END_PROGRAM
""")
        self.assertEqual([f for f in of(res, "ignored_errors") if f["instance"] == "fbM1"], [])

    def test_dead_move_has_no_value_finding(self):
        res = review_text(ST_HEAD + """  fbM1(Axis := Ax, Execute := FALSE, Distance := 10.0, Velocity := 5.0);
END_PROGRAM
""")
        self.assertEqual(of(res, "hardcoded_motion_values"), [])

    def test_logix_structured_text_positional(self):
        res = review_text("""(* test *)
PROGRAM T
  VAR
    Ax : AXIS_CIP_DRIVE;
    MAM_1 : MOTION_INSTRUCTION;
    go : BOOL;
  END_VAR
  IF go THEN
    MAM(Ax, MAM_1, 0, 100.0, 10.0, Units per sec, 50.0, Units per sec2, 50.0, Units per sec2, Trapezoidal, 100, 100, 0, Disabled, Programmed, 0, None, 0, 0);
  END_IF
END_PROGRAM
""")
        self.assertEqual(sorted(checks(res)), ["hardcoded_motion_values", "ignored_errors"])
        self.assertTrue(all(f["experimental"] for f in res["findings"]))


REMOVED_CHECKS = ("competing_commands", "move_before_ready", "no_stop_path", "no_wait_for_done",
                  "no_travel_limit_handling", "fault_recovery")
REMOVED_PHRASES = ("competing command", "stop path", "wait for done", "before power-on", "re-homing",
                   "travel-limit handling", "motion sequencing")


class RemovedChecksTests(unittest.TestCase):
    """The six checks removed after the real-file review must not come back through help, docs or skill text.
    The only place allowed to name them is a line that says they were removed (the results table)."""

    def text_files(self):
        roots = ["skills", "editions", "commands", "docs", "evals", "fixtures/plc/motion", "rungstone", "README.md"]
        for r in roots:
            p = os.path.join(ROOT, r)
            if os.path.isfile(p):
                yield p
                continue
            for d, _, fs in os.walk(p):
                for f in fs:
                    if f.endswith((".md", ".json", ".py", ".st", ".scl", ".L5X", ".txt")):
                        yield os.path.join(d, f)

    def test_removed_check_names_appear_nowhere(self):
        hits = []
        for p in self.text_files():
            with open(p, encoding="utf-8", errors="replace") as f:
                for n, line in enumerate(f, 1):
                    if any(c in line for c in REMOVED_CHECKS) and "removed" not in line.lower():
                        hits.append("%s:%d" % (os.path.relpath(p, ROOT), n))
        self.assertEqual(hits, [])

    def test_help_and_skill_description_do_not_offer_removed_checks(self):
        out = subprocess.run([sys.executable, "-m", "rungstone", "motion", "--help"], cwd=ROOT,
                             capture_output=True, text=True).stdout
        self.assertIn("hard-coded motion values", out)
        texts = {"motion --help": out}
        for p in ("skills/rungstone-plc/SKILL.md", "editions/directory/skills/rungstone-plc/SKILL.md"):
            with open(os.path.join(ROOT, p), encoding="utf-8") as f:
                texts[p + " description"] = f.read().split("\n---", 1)[0]
        for name, t in texts.items():
            low = " ".join(t.lower().split())
            for w in REMOVED_CHECKS + REMOVED_PHRASES:
                self.assertNotIn(w, low, "%s offers a removed check: %s" % (name, w))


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

    def test_unread_declaration_in_a_safety_pou_is_not_named(self):
        res = review_text("""(* test *)
PROGRAM SafetyMotion
  VAR
    fbA fbB : MC_MoveAbsolute;
  END_VAR
  fbA(Axis := Ax, Execute := a);
END_PROGRAM

PROGRAM Main
  VAR
    mvA mvB : MC_MoveAbsolute;
  END_VAR
  mvB(Axis := Ax, Execute := a);
END_PROGRAM
""", "Mixed.st")
        names = " ".join(x["name"] for x in res["not_assessed"])
        self.assertIn("mvB", names)
        self.assertNotIn("fbB", names)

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
        rc, out, _ = self.run_cli("motion", os.path.join(FIX, "rockwell", "Lift_Bad.L5X"), "--fail-on", "medium")
        self.assertEqual(rc, 1)          # medium findings
        self.assertIn("# Motion review", out)
        rc, out, _ = self.run_cli("motion", os.path.join(FIX, "st", "Axis_Good.st"), "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["findings"], [])
        rc, _, _ = self.run_cli("motion", os.path.join(FIX, "rockwell", "Lift_Bad.L5X"), "--fail-on", "none")
        self.assertEqual(rc, 0)

    def test_default_fail_on_is_medium(self):
        # A CI gate that can never fail is a trap: the default must fail on a medium finding, not on a low one.
        rc, _, _ = self.run_cli("motion", os.path.join(FIX, "rockwell", "Lift_Bad.L5X"))
        self.assertEqual(rc, 1)
        rc, _, _ = self.run_cli("motion", os.path.join(FIX, "st", "Bad_Values.st"))
        self.assertEqual(rc, 0)          # low findings only
        rc, out, _ = self.run_cli("motion", "--help")
        self.assertIn("default: medium", " ".join(out.split()))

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
