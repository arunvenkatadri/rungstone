"""Regression tests for the bugs found by running Rungstone on a public PLC benchmark (December 2026).

Each class names the bug it covers. The ST snippets are original, written for this repository; they only
reproduce the shape of the code that triggered each bug.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, SCRIPTS)


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, script)] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=120)
    assert p.returncode == 0, p.stderr + p.stdout
    return p.stdout


def lint_text(text, name="prog.st"):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write(text)
        return json.loads(run("lint.py", p))["findings"]


def rules(findings):
    return [(f["rule"], f["detail"]) for f in findings]


class Bug1OneLineIfAssignment(unittest.TestCase):
    """lint: an assignment after THEN on the same line was invisible, so set_never_cleared fired."""

    ST = """FUNCTION_BLOCK FB_Merge
VAR_INPUT
  bReq : BOOL;
  bEye : BOOL;
END_VAR
VAR_OUTPUT
  bMerge : BOOL;
END_VAR
IF bMerge AND NOT bEye THEN bMerge := FALSE; END_IF;
IF bReq THEN
  bMerge := TRUE;
END_IF;
END_FUNCTION_BLOCK
"""

    def test_one_line_clear_is_seen(self):
        found = rules(lint_text(self.ST))
        self.assertNotIn("set_never_cleared", [r for r, _ in found], found)

    def test_one_line_set_only_still_flagged(self):
        st = self.ST.replace("bMerge := FALSE;", "bMerge := TRUE;")
        found = rules(lint_text(st))
        self.assertIn("set_never_cleared", [r for r, _ in found], found)

    def test_one_line_if_is_not_top_level(self):
        # the first assignment is inside a one-line IF, so the second does not overwrite it unconditionally
        st = """FUNCTION_BLOCK FB_X
VAR_INPUT
  a : BOOL;
END_VAR
VAR_OUTPUT
  n : INT;
END_VAR
IF a THEN n := 1; END_IF;
n := 2;
END_FUNCTION_BLOCK
"""
        found = rules(lint_text(st))
        self.assertNotIn("overwritten_assignment", [r for r, _ in found], found)


class Bug2TimerCalledInEveryBranch(unittest.TestCase):
    """lint: fb_call_conditional (high) fired when the timer is called in every branch, i.e. every scan."""

    ST = """FUNCTION_BLOCK FB_Jam
VAR_INPUT
  bBlocked : BOOL;
  bRun : BOOL;
END_VAR
VAR_OUTPUT
  bJam : BOOL;
END_VAR
VAR
  tJam : TON;
END_VAR
IF NOT bBlocked THEN
  tJam(IN := FALSE, PT := T#3S);
ELSIF bRun THEN
  tJam(IN := TRUE, PT := T#3S);
ELSE
  tJam(IN := FALSE, PT := T#3S);
END_IF;
bJam := tJam.Q;
END_FUNCTION_BLOCK
"""

    def test_every_branch_is_every_scan(self):
        found = [r for r, _ in rules(lint_text(self.ST))]
        self.assertNotIn("fb_call_conditional", found)
        self.assertNotIn("fb_called_twice", found)  # the three calls are mutually exclusive

    def test_missing_else_still_flagged(self):
        st = self.ST.replace("ELSE\n  tJam(IN := FALSE, PT := T#3S);\n", "")
        found = [r for r, _ in rules(lint_text(st))]
        self.assertIn("fb_call_conditional", found)

    def test_unconditional_call_plus_restart(self):
        # called every scan at top level; the extra calls in the IF restart it on purpose
        st = """FUNCTION_BLOCK FB_Clock
VAR_OUTPUT
  tNow : TIME;
END_VAR
VAR
  tClk : TON;
END_VAR
tClk(IN := TRUE, PT := T#20H);
IF tClk.ET > T#10H THEN
  tClk(IN := FALSE, PT := T#20H);
  tClk(IN := TRUE, PT := T#20H);
END_IF;
tNow := tClk.ET;
END_FUNCTION_BLOCK
"""
        found = [r for r, _ in rules(lint_text(st))]
        self.assertNotIn("fb_call_conditional", found)
        self.assertIn("fb_called_twice", found)  # still worth a look: three calls can run in one scan


class Bug3ConstantDivisor(unittest.TestCase):
    """lint: division_unguarded fired on a divisor with a non-zero initial value that is never written."""

    ST = """FUNCTION_BLOCK FB_Queue
VAR_INPUT
  bPush : BOOL;
END_VAR
VAR_OUTPUT
  iIdx : INT;
END_VAR
VAR
  QSIZE : INT := 16;
  iHead : INT;
END_VAR
IF bPush THEN
  iHead := (iHead + 1) MOD QSIZE;
END_IF;
iIdx := iHead;
END_FUNCTION_BLOCK
"""

    def test_constant_divisor_not_flagged(self):
        found = [r for r, _ in rules(lint_text(self.ST))]
        self.assertNotIn("division_unguarded", found)

    def test_var_constant_not_flagged(self):
        st = self.ST.replace("VAR\n  QSIZE : INT := 16;\n", "VAR CONSTANT\n  QSIZE : INT := 16;\nEND_VAR\nVAR\n")
        found = [r for r, _ in rules(lint_text(st))]
        self.assertNotIn("division_unguarded", found)

    def test_written_divisor_still_flagged(self):
        st = self.ST.replace("iIdx := iHead;", "iIdx := iHead;\nQSIZE := iIdx;")
        found = [r for r, _ in rules(lint_text(st))]
        self.assertIn("division_unguarded", found)

    def test_zero_initial_still_flagged(self):
        st = self.ST.replace("QSIZE : INT := 16;", "QSIZE : INT := 0;")
        found = [r for r, _ in rules(lint_text(st))]
        self.assertIn("division_unguarded", found)

    def test_no_initial_value_still_flagged(self):
        st = self.ST.replace("QSIZE : INT := 16;", "QSIZE : INT;")
        found = [r for r, _ in rules(lint_text(st))]
        self.assertIn("division_unguarded", found)

    def test_initial_value_not_in_parse_output(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "q.st")
            with open(p, "w") as f:
                f.write(self.ST)
            out = run("parse_project.py", p)
        self.assertNotIn("16", out.replace("2016", ""))


class Bug4FirstScanFlag(unittest.TestCase):
    """lint: set_never_cleared fired on the standard first-scan flag."""

    ST = """FUNCTION_BLOCK FB_Init
VAR_INPUT
  bStart : BOOL;
END_VAR
VAR_OUTPUT
  bRun : BOOL;
END_VAR
VAR
  bInit : BOOL;
  bPrev : BOOL;
END_VAR
IF NOT bInit THEN
  bInit := TRUE;
  bPrev := bStart;
END_IF;
bRun := bStart AND NOT bPrev;
bPrev := bStart;
END_FUNCTION_BLOCK
"""

    def test_first_scan_flag_not_flagged(self):
        found = [r for r, _ in rules(lint_text(self.ST))]
        self.assertNotIn("set_never_cleared", found)

    def test_fault_latch_still_flagged(self):
        st = self.ST.replace("IF NOT bInit THEN\n  bInit := TRUE;", "IF bStart THEN\n  bInit := TRUE;")
        found = [r for r, _ in rules(lint_text(st))]
        self.assertIn("set_never_cleared", found)


def depmap(*named_texts):
    """dependency_map.analyse on temp files given as (name, text) pairs."""
    import dependency_map as dm
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for name, text in named_texts:
            p = os.path.join(d, name)
            with open(p, "w") as f:
                f.write(text)
            paths.append(p)
        return dm.analyse(dm.load_projects(paths, []), [])


def tag_row(res, name):
    return next(t for t in res["tags"] if t["tag"].split(".")[-1].lower() == name.lower())


QUEUE_ST = """FUNCTION_BLOCK FB_Queue
VAR_INPUT
  bIn : BOOL;
  iDest : INT;
END_VAR
VAR_OUTPUT
  iOut : INT;
END_VAR
VAR
  aQ : ARRAY[0..7] OF INT;
  iHead : INT;
  iCnt : INT;
END_VAR
IF bIn THEN
  aQ[(iHead + iCnt) MOD 8] := iDest;
  iCnt := iCnt + 1;
END_IF;
IF iCnt > 0 THEN
  iOut := aQ[iHead];
  iHead := (iHead + 1) MOD 8;
  iCnt := iCnt - 1;
END_IF;
END_FUNCTION_BLOCK
"""


class Bug5ArraySubscript(unittest.TestCase):
    """dependency_map: each index expression became its own tag, so aQ[iHead] was 'read, never written'."""

    def test_no_false_read_never_written(self):
        res = depmap(("q.st", QUEUE_ST))
        self.assertEqual([c for c in res["conflicts"] if c["type"] == "read_never_written"], [])
        self.assertEqual(res["open_questions"], [])

    def test_array_is_one_tag_with_reader_and_writer(self):
        res = depmap(("q.st", QUEUE_ST))
        arrays = [t for t in res["tags"] if t["tag"].split(".")[-1].lower().startswith("aq")]
        self.assertEqual(len(arrays), 1, [t["tag"] for t in arrays])
        self.assertTrue(arrays[0]["readers"] and arrays[0]["writers"])

    def test_index_variables_are_read(self):
        res = depmap(("q.st", QUEUE_ST))
        self.assertEqual(tag_row(res, "iHead")["readers"], ["FB_Queue line 15", "FB_Queue line 19", "FB_Queue line 20"])

    def test_unwritten_array_still_reported(self):
        st = QUEUE_ST.replace("  aQ[(iHead + iCnt) MOD 8] := iDest;\n", "")
        res = depmap(("q.st", st))
        self.assertEqual([c["tag"].split(".")[-1].lower() for c in res["conflicts"] if c["type"] == "read_never_written"],
                         ["aq"])


class Bug6CompetingWritersInsideOnePou(unittest.TestCase):
    """dependency_map: competing_writers (low) on every ST variable assigned in more than one place in one POU."""

    def test_not_reported_inside_one_pou(self):
        res = depmap(("q.st", QUEUE_ST))
        self.assertEqual([c for c in res["conflicts"] if c["type"] == "competing_writers"], [])

    def test_still_reported_across_pous(self):
        st = """VAR_GLOBAL
  gMode : INT;
END_VAR
PROGRAM P_A
VAR_INPUT
  a : BOOL;
END_VAR
IF a THEN gMode := 1; END_IF;
END_PROGRAM
PROGRAM P_B
VAR_INPUT
  b : BOOL;
END_VAR
IF b THEN gMode := 2; END_IF;
END_PROGRAM
"""
        res = depmap(("g.st", st))
        self.assertIn("gmode", [c["tag"].lower() for c in res["conflicts"] if c["type"] == "competing_writers"])


CELL_ST = """FUNCTION_BLOCK CellCtl
VAR_INPUT
  PE_Pick : BOOL;     (* box at the robot pick position *)
  Lane_Full : BOOL;   (* lane chute full *)
  Start_PB : BOOL;    (* start push button *)
END_VAR
VAR_OUTPUT
  Belt_Run : BOOL;    (* belt motor contactor *)
END_VAR
Belt_Run := Start_PB AND NOT PE_Pick AND NOT Lane_Full;
END_FUNCTION_BLOCK
"""
IO_CSV = """Tag,Address,Description
PE_Pick,%IX3.0,"Pick position eye, output wired NC; beam clear: no box at the pick position"
Lane_Full,%IX3.1,"Lane chute level switch, wired NC; chute not full"
Start_PB,%IX0.0,"Start push button, NO contact; start push button pressed"
Belt_Run,%QX0.0,"Belt motor contactor"
"""


class Bug7IoListJoinedToFbInterface(unittest.TestCase):
    """dependency_map: I/O-list rows were never joined to an IEC FB's inputs and outputs."""

    def test_io_list_reaches_fb_inputs(self):
        res = depmap(("cell.st", CELL_ST), ("io.csv", IO_CSV))
        row = tag_row(res, "PE_Pick")
        self.assertEqual(row.get("address"), "%IX3.0")
        self.assertIn("io map", [d["source"] for d in row["descriptions"]])

    def test_agreeing_labels_not_flagged(self):
        res = depmap(("cell.st", CELL_ST), ("io.csv", IO_CSV))
        flagged = {c["tag"].split(".")[-1] for c in res["conflicts"] if c["type"] == "label_mismatch"}
        self.assertNotIn("Belt_Run", flagged)
        self.assertNotIn("Start_PB", flagged)

    def test_ambiguous_name_not_joined(self):
        # two FBs both have an input called PE_Pick: the I/O row can't say which one it is
        other = CELL_ST.replace("CellCtl", "OtherCtl")
        res = depmap(("cell.st", CELL_ST), ("other.st", other), ("io.csv", IO_CSV))
        rows = [t for t in res["tags"] if t["tag"].split(".")[-1] == "PE_Pick"]
        self.assertTrue(rows)
        for r in rows:
            self.assertNotIn("io map", [d["source"] for d in r.get("descriptions", [])])


class Bug8NegationAndWiring(unittest.TestCase):
    """dependency_map: 'box at ...' vs 'no box at ...' and 'full' vs 'not full' passed as agreeing."""

    def test_contradiction_helper(self):
        import dependency_map as dm
        self.assertTrue(dm.contradiction("box at the robot pick position", "beam clear: no box at the pick position"))
        self.assertTrue(dm.contradiction("lane chute full", "chute not full"))
        self.assertTrue(dm.contradiction("level switch, NO contact", "level switch, wired NC"))
        self.assertTrue(dm.contradiction("normally open contact", "normally closed contact"))
        self.assertIsNone(dm.contradiction("start push button", "Start push button, NO contact; start push button pressed"))
        self.assertIsNone(dm.contradiction("no box present", "no box at the eye"))
        self.assertIsNone(dm.contradiction("not ready", "drive not ready"))

    def test_polarity_flip_flagged_with_io_list(self):
        res = depmap(("cell.st", CELL_ST), ("io.csv", IO_CSV))
        high = {c["tag"].split(".")[-1] for c in res["conflicts"] if c["type"] == "label_mismatch" and c["severity"] == "high"}
        self.assertIn("PE_Pick", high)
        self.assertIn("Lane_Full", high)


class Bug10LineNumbersOfPrefixNames(unittest.TestCase):
    """dependency_map: Pusher_Extend matched inside Pusher_Extended, so lines and read/write were wrong."""

    ST = """FUNCTION_BLOCK FB_Push
VAR_INPUT
  Pusher_Extended : BOOL;
  bGo : BOOL;
END_VAR
VAR_OUTPUT
  Pusher_Extend : BOOL;
  Horn : BOOL;
END_VAR
IF Pusher_Extended THEN
  Horn := FALSE;
END_IF;
IF bGo AND NOT Pusher_Extended THEN
  Pusher_Extend := TRUE;
ELSIF Pusher_Extended THEN
  Pusher_Extend := FALSE;
END_IF;
IF bGo THEN Horn := TRUE; END_IF;
END_FUNCTION_BLOCK
"""

    def test_writer_lines(self):
        res = depmap(("p.st", self.ST))
        row = tag_row(res, "Pusher_Extend")
        self.assertEqual(row["writers"], ["FB_Push line 14 [assign]", "FB_Push line 16 [assign]"])
        self.assertNotIn("readers", {k for k, v in row.items() if v})
        ext = tag_row(res, "Pusher_Extended")
        self.assertEqual(ext["readers"], ["FB_Push line 10", "FB_Push line 13", "FB_Push line 15"])
        self.assertEqual(tag_row(res, "Horn")["writers"], ["FB_Push line 11 [assign]", "FB_Push line 18 [assign]"])


OPLC_CFG = ("\nCONFIGURATION Config0\n  RESOURCE Res0 ON PLC\n    TASK Main(INTERVAL := T#20ms,PRIORITY := 0);\n"
            "    PROGRAM Inst0 WITH Main : prog0;\n  END_RESOURCE\nEND_CONFIGURATION\n")


def oplc(body, decls):
    import openplc_check
    st = "PROGRAM prog0\n  VAR\n%s  END_VAR\n%sEND_PROGRAM%s" % (decls, body, OPLC_CFG)
    return openplc_check.check(st)


class Bug9OpenplcStrictTypesAndEmptyStatement(unittest.TestCase):
    """openplc_check: MatIEC rejects an INT expression assigned to a DINT and an empty statement; neither was checked."""

    DECLS = "    a : INT;\n    b : INT;\n    d : DINT;\n    r : REAL;\n    mode : INT;\n    x : BOOL;\n"

    def rules(self, body):
        return {e["rule"] for e in oplc(body, self.DECLS)["errors"]}

    def test_int_expression_into_dint(self):
        self.assertIn("type_mismatch", self.rules("  d := a + b;\n"))
        self.assertIn("type_mismatch", self.rules("  d := a;\n"))
        self.assertIn("type_mismatch", self.rules("  r := a * 2;\n"))
        self.assertIn("type_mismatch", self.rules("  a := d + a;\n"))

    def test_matching_types_pass(self):
        self.assertTrue(oplc("  a := a + b * 2;\n  d := INT_TO_DINT(a) + d;\n  d := 5;\n  x := a > b;\n",
                             self.DECLS)["ok"])

    def test_empty_statement(self):
        case = "  CASE mode OF\n    1: x := TRUE;\n  ELSE\n    ;\n  END_CASE;\n"
        self.assertIn("empty_statement", self.rules(case))
        self.assertIn("empty_statement", self.rules("  IF x THEN ; END_IF;\n"))
        self.assertIn("empty_statement", self.rules("  a := 1;;\n"))
        self.assertTrue(oplc("  IF x THEN\n    a := 1;\n  END_IF;\n", self.DECLS)["ok"])


USER_FB_ST = """FUNCTION_BLOCK FB_Debounce
VAR_INPUT
  bIn : BOOL;
  tDelay : TIME := T#50MS;
END_VAR
VAR_OUTPUT
  bOut : BOOL;
  iEdges : INT;
END_VAR
VAR
  tOn : TON;
  bPrev : BOOL;
  iStep : INT := 10;
END_VAR
tOn(IN := bIn, PT := tDelay);
IF tOn.Q AND NOT bPrev THEN
  iEdges := iEdges + iStep;
END_IF;
bPrev := tOn.Q;
bOut := tOn.Q;
END_FUNCTION_BLOCK

FUNCTION_BLOCK FB_Pair
VAR_INPUT
  a : BOOL;
  b : BOOL;
END_VAR
VAR_OUTPUT
  both : BOOL;
END_VAR
VAR
  dA : FB_Debounce;
  dB : FB_Debounce;
END_VAR
dA(bIn := a, tDelay := T#30MS);
dB(bIn := b);
both := dA.bOut AND dB.bOut;
END_FUNCTION_BLOCK

PROGRAM Main
VAR
  in1 : BOOL;
  in2 : BOOL;
  out1 : BOOL;
  out2 : BOOL;
  edges1 : INT;
  pairOut : BOOL;
  bOut : BOOL;
  first : FB_Debounce;
  second : FB_Debounce;
  pair : FB_Pair;
END_VAR
first(bIn := in1, bOut => out1, iEdges => edges1);
second(bIn := in2);
out2 := second.bOut;
pair(a := in1, b := in2);
pairOut := pair.both;
END_PROGRAM
"""


class UserFunctionBlocks(unittest.TestCase):
    """simulate: calls to user-written function blocks were 'not run'."""

    def run_main(self, events, observe, duration=400):
        import simulate as sim
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "fb.st")
            with open(p, "w") as f:
                f.write(USER_FB_ST)
            prog = sim.Program(p, "Main")
            trace, err = sim.run_scenario(prog, {"id": "T", "scan_ms": 10, "duration_ms": duration, "events": events,
                                                 "observe": observe})
        self.assertIsNone(err, err and (err.reason, err.where))
        return trace

    def test_instances_keep_separate_state(self):
        t = self.run_main([{"at_ms": 100, "set": {"in1": True}}, {"at_ms": 300, "set": {"in1": False}}],
                          ["out1", "out2", "edges1", "first.bOut", "second.bOut", "bOut"])
        self.assertFalse(t["out1"][14])   # 140 ms: debounce (50 ms, the declared default) still running
        self.assertTrue(t["out1"][16])    # 160 ms
        self.assertFalse(t["out1"][31])   # input dropped at 300 ms
        self.assertEqual(t["edges1"][-1], 10)  # iStep's initial value is per instance
        self.assertFalse(any(t["out2"]))  # second instance never saw an input
        self.assertFalse(any(t["second.bOut"]))
        self.assertFalse(any(t["bOut"]))  # the program's own bOut is not the FB's

    def test_nested_instances_and_input_defaults(self):
        t = self.run_main([{"at_ms": 0, "set": {"in1": True, "in2": True}}], ["pairOut", "pair.dA.bOut", "pair.dB.bOut"])
        self.assertTrue(t["pair.dA.bOut"][4])    # 40 ms: dA uses the 30 ms passed in
        self.assertFalse(t["pair.dB.bOut"][4])   # dB keeps its 50 ms default
        self.assertTrue(t["pair.dB.bOut"][6])
        self.assertEqual(t["pairOut"].index(True), 5)

    def test_user_function_still_not_run(self):
        import simulate as sim
        st = "FUNCTION F_Add : INT\nVAR_INPUT\n  a : INT;\nEND_VAR\nF_Add := a + 1;\nEND_FUNCTION\n" \
             "PROGRAM Main\nVAR\n  x : INT;\nEND_VAR\nx := F_Add(a := 1);\nEND_PROGRAM\n"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "f.st")
            with open(p, "w") as f:
                f.write(st)
            _, err = sim.run_scenario(sim.Program(p, "Main"), {"id": "T", "scan_ms": 10, "duration_ms": 20,
                                                               "events": [], "observe": ["x"]})
        self.assertIsNotNone(err)
        self.assertIn("F_ADD", err.reason.upper())


if __name__ == "__main__":
    unittest.main()
