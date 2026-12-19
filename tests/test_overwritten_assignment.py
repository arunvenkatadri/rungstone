"""overwritten_assignment on the shapes that raised false alarms in public PLC projects (December 2026 corpus run).

Every snippet is original, written for this repository; each reproduces only the shape of the code that
triggered a false alarm, or of a true finding the rule must keep.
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

import lint  # noqa: E402


def lint_text(text, name="prog.st"):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write(text)
        r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "lint.py"), p], capture_output=True,
                           text=True, cwd=ROOT, timeout=120)
        assert r.returncode == 0, r.stderr + r.stdout
        return json.loads(r.stdout)["findings"]


def overwritten(text, name="prog.st"):
    return [f["detail"] for f in lint_text(text, name) if f["rule"] == "overwritten_assignment"]


def prog(body, var="  a, b, c : BOOL;\n  n : INT;\n  m : BOOL;\n"):
    return "PROGRAM P_Test\nVAR\n%sEND_VAR\n%s\nEND_PROGRAM\n" % (var, body)


class TrueFindingsKept(unittest.TestCase):
    def test_two_unconditional_writes(self):
        found = overwritten(prog("m := NOT(a);\nm := b OR c;"))
        self.assertEqual(len(found), 1, found)

    def test_duplicated_line(self):
        self.assertEqual(len(overwritten(prog("m := FALSE;\nm := FALSE;"))), 1)

    def test_if_between_without_read_or_call(self):
        # an IF between the writes cannot see the first value unless it reads it, calls something or leaves
        body = "n := 1;\nIF a THEN\n  m := b;\nELSE\n  m := c;\nEND_IF;\nn := 2;"
        self.assertEqual(len(overwritten(prog(body))), 1)


class CallParameters(unittest.TestCase):
    def test_parameters_of_calls_over_several_lines(self):
        body = ("t1(IN := a,\n   PT := T#1S);\nt2(IN := b,\n   PT := T#2S);")
        found = overwritten(prog(body, "  a, b : BOOL;\n  t1, t2 : TON;\n"))
        self.assertEqual(found, [])

    def test_template_value_in_braces(self):
        self.assertEqual(lint.line_assignments("{ptr_type := 'Variant'}"), [])
        self.assertEqual(lint.line_assignments("x := 1; {attr := 'y'}")[0][1], "x")


class LeavingTheBlock(unittest.TestCase):
    def test_early_return(self):
        body = "n := 1;\nIF a THEN RETURN; END_IF;\nn := 2;"
        self.assertEqual(overwritten(prog(body)), [])

    def test_exit_and_jump(self):
        for stmt in ("EXIT;", "JMP lbl;"):
            body = "n := 1;\nIF a THEN %s END_IF;\nn := 2;" % stmt
            self.assertEqual(overwritten(prog(body)), [], stmt)

    def test_try_and_catch(self):
        body = "__TRY\n  m := TRUE;\n  m := FALSE;\n__CATCH(e)\n  m := FALSE;\n__ENDTRY"
        found = overwritten(prog(body, "  m : BOOL;\n  e : UDINT;\n"))
        self.assertEqual(len(found), 1, found)  # the two writes inside the TRY still overwrite

    def test_preprocessor_branches(self):
        body = "#if defined(X)\n  n := 1;\n#else\n  n := 2;\n#endif"
        self.assertEqual(overwritten(prog(body)), [])


class CallsBetween(unittest.TestCase):
    def test_flag_around_a_call(self):
        # the action or a method may read the flag while it runs
        body = "m := TRUE;\nDoWork();\nm := FALSE;"
        self.assertEqual(overwritten(prog(body)), [])

    def test_standard_function_between_is_not_a_reader(self):
        body = "m := TRUE;\nn := ABS(n);\nm := FALSE;"
        self.assertEqual(len(overwritten(prog(body))), 1)

    def test_temp_is_not_seen_by_a_call(self):
        scl = ('FUNCTION_BLOCK "FB_Log"\nVAR\n   Alarm : Program_Alarm;\nEND_VAR\nVAR_TEMP\n   rd : UInt;\n'
               '   nr : Int;\nEND_VAR\nBEGIN\n   #rd := INT_TO_UINT(#nr);\n   #Alarm(SIG := TRUE);\n   #rd := 2;\n'
               'END_FUNCTION_BLOCK\n')
        self.assertEqual(len(overwritten(scl, "fb.scl")), 1)

    def test_function_result_is_not_seen_by_a_call(self):
        st = ("FUNCTION CheckLimits : BOOL\nVAR_INPUT\n  x : REAL;\nEND_VAR\nCheckLimits := FALSE;\n"
              "n_ok := IsValid(x);\nCheckLimits := TRUE;\nEND_FUNCTION\n")
        self.assertEqual(len(overwritten(st)), 1)

    def test_result_of_a_call_kept_for_its_effect(self):
        body = "n := WriteValue(1);\nn := WriteValue(2);"
        self.assertEqual(overwritten(prog(body)), [])


class TargetKeys(unittest.TestCase):
    def test_slices_of_different_words(self):
        scl = ('FUNCTION "FC_Pack" : Void\nVAR_IN_OUT\n   w1 : Word;\n   w2 : Word;\nEND_VAR\nVAR_INPUT\n'
               '   a : Bool;\n   b : Bool;\nEND_VAR\nBEGIN\n   #w1.%X4 := #a;\n   #w2.%X4 := #b;\nEND_FUNCTION\n')
        self.assertEqual(overwritten(scl, "fc.scl"), [])

    def test_same_slice_twice(self):
        scl = ('FUNCTION "FC_Pack" : Void\nVAR_IN_OUT\n   w1 : Word;\nEND_VAR\nVAR_INPUT\n   a : Bool;\n'
               '   b : Bool;\nEND_VAR\nBEGIN\n   #w1.%X4 := #a;\n   #w1.%X4 := #b;\nEND_FUNCTION\n')
        self.assertEqual(len(overwritten(scl, "fc.scl")), 1)

    def test_whole_word_read_between_slices(self):
        scl = ('FUNCTION "FC_Pack" : Void\nVAR_IN_OUT\n   w1 : Word;\n   w9 : Word;\nEND_VAR\nVAR_INPUT\n'
               '   a : Bool;\nEND_VAR\nBEGIN\n   #w1.%X4 := #a;\n   #w9 := #w1;\n   #w1.%X4 := FALSE;\nEND_FUNCTION\n')
        self.assertEqual(overwritten(scl, "fc.scl"), [])

    def test_rockwell_module_tags_stay_apart(self):
        keys = [t for _, t, _ in lint.line_assignments("Local:7:O.Ch0Data := x; Local:9:O.Ch0Data := y;")]
        self.assertEqual(keys, ["Local:7:O.Ch0Data", "Local:9:O.Ch0Data"])


if __name__ == "__main__":
    unittest.main()
