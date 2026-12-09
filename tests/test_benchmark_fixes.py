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


if __name__ == "__main__":
    unittest.main()
