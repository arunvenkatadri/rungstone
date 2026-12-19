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

    def test_return_and_jump(self):
        for stmt in ("RETURN;", "JMP lbl;", "GOTO lbl;"):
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


class ControlFlowNotHidingRealOverwrites(unittest.TestCase):
    """Real overwrites of outputs and stops that a keyword match or a blanket "a call may read it" used to hide."""

    # one name per declaration: a list (Lamp, Halt : BOOL) is not read as a declaration yet, so its names count as
    # possibly global, and any user call between may read them
    VARS = ("  StartPB : BOOL;\n  StopOK : BOOL;\n  Door : BOOL;\n  Fill : BOOL;\n  Lamp : BOOL;\n  Halt : BOOL;\n"
            "  k : INT;\n  lim : INT;\n  buf : ARRAY[1..8] OF INT;\n")

    def found(self, body, extra=""):
        return overwritten(prog(body, self.VARS + extra))

    def test_timer_edge_and_counter_calls_do_not_read(self):
        for decl, call in (("  dly : TON;\n", "dly(IN := Door, PT := T#3S);"), ("  edge : R_TRIG;\n", "edge(CLK := Door);"),
                           ("  cnt : CTU;\n", "cnt(CU := Door, PV := 5);"), ("  dly : TOF;\n", "dly(IN := Door,\n    PT := T#1S);")):
            self.assertEqual(len(self.found("Lamp := StartPB;\n%s\nLamp := FALSE;" % call, decl)), 1, call)

    def test_instance_of_another_block_cannot_see_this_blocks_variables(self):
        self.assertEqual(len(self.found("Lamp := StartPB;\nlogger.Add(nCode := 3);\nLamp := Fill;", "  logger : FB_EventLog;\n")), 1)

    def test_action_of_this_block_may_read(self):
        self.assertEqual(self.found("Lamp := StartPB;\nCheckLamps();\nLamp := Fill;"), [])
        self.assertEqual(self.found("Lamp := StartPB;\nTHIS^.CheckLamps();\nLamp := Fill;"), [])

    def test_exit_or_continue_in_a_loop_between(self):
        for stmt in ("EXIT;", "CONTINUE;"):
            body = ("Halt := StopOK;\nFOR k := 1 TO 8 DO\n  IF buf[k] = 0 THEN %s END_IF;\nEND_FOR;\nHalt := Door;" % stmt)
            self.assertEqual(len(self.found(body)), 1, stmt)

    def test_names_that_look_like_statements(self):
        self.assertEqual(len(self.found("Halt := StopOK;\nlim := sensor.Exit;\nHalt := Door;", "  sensor : ST_Gate;\n")), 1)
        self.assertEqual(len(self.found("Halt := StopOK;\nReturn := Door;\nHalt := Door;", "  Return : BOOL;\n")), 1)

    def test_return_after_the_second_write(self):
        self.assertEqual(len(self.found("Halt := StopOK;\nHalt := Door; RETURN;")), 1)
        self.assertEqual(len(self.found("Halt := StopOK;\nHalt := Door;\nIF Door THEN RETURN; END_IF;")), 1)

    def test_keywords_and_standard_functions_before_a_parenthesis(self):
        for between in ("FOR k := 0 TO (lim - 1) DO\n  buf[1] := k;\nEND_FOR;", "CASE (lim) OF\n  1: k := 2;\nEND_CASE;",
                        "Fill := GT(k, lim);", "k := ADD(k, 1);", "k := UPPER_BOUND(buf, 1);"):
            self.assertEqual(len(self.found("Halt := StopOK;\n%s\nHalt := Door;" % between)), 1, between)

    def test_direct_addresses(self):
        self.assertEqual(len(self.found("%QX0.3 := StartPB;\n%QX0.3 := Door;")), 1)
        self.assertEqual(len(overwritten(
            'FUNCTION "FC_Out" : Void\nVAR_INPUT\n   x : Bool;\nEND_VAR\nBEGIN\n   %Q4.0 := #x;\n   %Q4.0 := NOT #x;\n'
            'END_FUNCTION\n', "fc_out.scl")), 1)

    def test_case_label_without_a_space(self):
        body = "CASE k OF\n2:Halt := StopOK;\nEND_CASE;\nHalt := StopOK;\nHalt := Door;"
        self.assertEqual(len(self.found(body)), 1)

    def test_kept_call_result_is_shown_at_medium(self):
        found = [f for f in lint_text(prog("Halt := GuardCheck(Door);\nHalt := StopOK;", self.VARS))
                 if f["rule"] == "overwritten_assignment"]
        self.assertEqual([f["severity"] for f in found], ["medium"])
        self.assertIn("result of a call", found[0]["detail"])

    def test_same_line_call_then_write(self):
        body = "dly(IN := Door, PT := T#1S); Lamp := Door;\nLamp := Fill; dly(IN := StartPB, PT := T#1S);"
        self.assertEqual(len(self.found(body, "  dly : TON;\n")), 1)


if __name__ == "__main__":
    unittest.main()
