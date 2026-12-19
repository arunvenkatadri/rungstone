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
        # DoWork's body is in the file and reads the flag: it sees the first value
        gvl = "VAR_GLOBAL\n  gBusy : BOOL;\nEND_VAR\n"
        work = "FUNCTION DoWork : BOOL\nVAR_INPUT\n  x : INT;\nEND_VAR\nDoWork := gBusy;\nEND_FUNCTION\n"
        body = "gBusy := TRUE;\nDoWork(1);\ngBusy := FALSE;"
        self.assertEqual(overwritten(gvl + work + prog(body)), [])
        # with no body in the files, DoWork is a library or vendor function: it reads only what it is passed
        self.assertEqual(len(overwritten(gvl + prog(body))), 1)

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
        found = [f for f in lint_text(prog("n := WriteValue(1);\nn := WriteValue(2);")) if f["rule"] == "overwritten_assignment"]
        self.assertEqual([f["severity"] for f in found], ["medium"])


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
        # a member of this block that is not in the files: whether it reads Lamp is open, so high with a note
        found = self.found("Lamp := StartPB;\nTHIS^.CheckLamps();\nLamp := Fill;")
        self.assertEqual(len(found), 1)
        self.assertIn("could not be determined", found[0])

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
        found = [f for f in lint_text(prog("k := GuardCheck(Door);\nk := lim;", self.VARS))
                 if f["rule"] == "overwritten_assignment"]
        self.assertEqual([f["severity"] for f in found], ["medium"])
        self.assertIn("result of a call", found[0]["detail"])
        found = [f for f in lint_text(prog("k := GuardCheck(Door,\n    lim);\nk := lim;", self.VARS))
                 if f["rule"] == "overwritten_assignment"]
        self.assertEqual([f["severity"] for f in found], ["medium"])   # the call runs over two lines

    def test_bool_or_output_overwrite_stays_high_whatever_the_first_value(self):
        for body in ("Halt := GuardCheck(Door);\nHalt := StopOK;", "Halt := GuardCheck(k) AND Door;\nHalt := StopOK;",
                     "Halt := IsClosed();\nHalt := FALSE;"):
            found = [f for f in lint_text(prog(body, self.VARS)) if f["rule"] == "overwritten_assignment"]
            self.assertEqual([f["severity"] for f in found], ["high"], body)
        fb = ("FUNCTION_BLOCK FB_Count\nVAR_OUTPUT\n  nOut : INT;\nEND_VAR\nVAR\n  k : INT;\nEND_VAR\n"
              "nOut := ReadCount(k);\nnOut := 0;\nEND_FUNCTION_BLOCK\n")
        self.assertEqual([f["severity"] for f in lint_text(fb) if f["rule"] == "overwritten_assignment"], ["high"])

    def test_same_line_call_then_write(self):
        body = "dly(IN := Door, PT := T#1S); Lamp := Door;\nLamp := Fill; dly(IN := StartPB, PT := T#1S);"
        self.assertEqual(len(self.found(body, "  dly : TON;\n")), 1)


L5X = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<RSLogix5000Content SchemaRevision="1.0" '
       'SoftwareRevision="33.01" TargetType="Controller"><Controller Name="Cell"><DataTypes/>'
       '<AddOnInstructionDefinitions/><Tags><Tag Name="Pump_Run" TagType="Base" DataType="BOOL"/>'
       '<Tag Name="Start_PB" TagType="Base" DataType="BOOL"/><Tag Name="Level_OK" TagType="Base" DataType="BOOL"/>'
       '<Tag Name="Recipe" TagType="Base" DataType="DINT" Dimension="4"/><Tag Name="Copy" TagType="Base" DataType="DINT" '
       'Dimension="4"/><Tag Name="Status" TagType="Base" DataType="DINT"/></Tags><Programs><Program Name="Fill">'
       '<Tags/><Routines><Routine Name="Main" Type="ST"><STContent>%s</STContent></Routine></Routines></Program>'
       '</Programs></Controller></RSLogix5000Content>')


def l5x_st(lines):
    return L5X % "".join('<Line Number="%d"><![CDATA[%s]]></Line>' % (i, t) for i, t in enumerate(lines))


class InstructionsReadOnlyWhatIsPassed(unittest.TestCase):
    """A built-in instruction or a system / library function reads only its arguments: between two writes of an
    output it does not make the first value observable. A call that is passed the target, a subroutine or a
    block that can reach the target still does."""

    def test_logix_instructions_between(self):
        for call in ("COP(Recipe[0], Copy[0], 4);", "GSV(WallClockTime, , CurrentValue, Status);",
                     "SIZE(Recipe, 0, Status);", "FLL(0, Copy[0], 4);", "MyAoi(MyAoi_1, Level_OK);"):
            found = overwritten(l5x_st(["Pump_Run := Start_PB;", call, "Pump_Run := Level_OK;"]), "fill.L5X")
            self.assertEqual(len(found), 1, call)

    def test_logix_subroutine_or_target_passed_may_read(self):
        self.assertEqual(overwritten(l5x_st(["Pump_Run := Start_PB;", "COP(Pump_Run, Status, 1);",
                                             "Pump_Run := Level_OK;"]), "fill.L5X"), [])
        sub = '<Routine Name="Sub_Alarms" Type="ST"><STContent><Line Number="0"><![CDATA[%s]]></Line></STContent></Routine>'
        main = l5x_st(["Pump_Run := Start_PB;", "JSR(Sub_Alarms, 0);", "Pump_Run := Level_OK;"])
        reads = main.replace("</Routines>", sub % "Status := Pump_Run;" + "</Routines>")
        self.assertEqual(overwritten(reads, "fill.L5X"), [])
        other = main.replace("</Routines>", sub % "Status := 3;" + "</Routines>")
        self.assertEqual(len(overwritten(other, "fill.L5X")), 1)
        # a routine that is not in the file: open, reported high with a note
        found = overwritten(main, "fill.L5X")
        self.assertEqual(len(found), 1)
        self.assertIn("could not be determined", found[0])

    def test_siemens_system_functions_cannot_see_a_blocks_own_variables(self):
        scl = ('FUNCTION_BLOCK "FB_Pump"\nVAR_INPUT\n   a : Bool;\n   b : Bool;\nEND_VAR\nVAR_OUTPUT\n   Run : Bool;\n'
               'END_VAR\nVAR_TEMP\n   r : Int;\n   t : DTL;\n   src : Array[0..3] of Byte;\n   dst : Array[0..3] of Byte;\n'
               'END_VAR\nBEGIN\n   #Run := #a;\n   #r := RD_SYS_T(#t);\n   MOVE_BLK(IN := #src[0], COUNT := 2, OUT => #dst[0]);\n'
               '   #Run := #b;\nEND_FUNCTION_BLOCK\n')
        self.assertEqual(len(overwritten(scl, "fb_pump.scl")), 1)

    def test_library_functions_read_only_their_arguments(self):
        var = "  Halt : BOOL;\n  Door : BOOL;\n  n : INT;\n  t : DT;\n  buf : ARRAY[0..9] OF BYTE;\n"
        self.assertEqual(len(overwritten(prog("Halt := Door;\nMEMCPY(ADR(buf), ADR(n), 2);\nt := F_GetSystemTime();\n"
                                              "Halt := FALSE;", var))), 1)
        self.assertEqual(overwritten(prog("Halt := Door;\nMEMCPY(ADR(buf), ADR(Halt), 1);\nHalt := FALSE;", var)), [])



def one_line(text):
    """The same source with every VAR ... END_VAR block written on one line."""
    import re
    return re.sub(r"^(\s*VAR\w*[^\n]*)\n((?:(?!\s*END_VAR)[^\n]*\n)*?)\s*END_VAR",
                  lambda m: m.group(1).rstrip() + " " + " ".join(x.strip() for x in m.group(2).splitlines()) + " END_VAR",
                  text, flags=re.M)


class ReachFromBodies(unittest.TestCase):
    """Whether a call between two writes can see the first value is decided by what the callee can reach: a body
    that is not in the files reads only what it is passed; a body in the files reads it only if it (or what it
    calls) names it. Every case runs with the VAR blocks over several lines and on one line."""

    def both(self, text, name="prog.st"):
        out = []
        for t in (text, one_line(text)):
            self.assertNotEqual(t, one_line(t)) if t is text else None
            out.append([(f["severity"], "could not be determined" in f["detail"]) for f in lint_text(t, name)
                        if f["rule"] == "overwritten_assignment"])
        self.assertEqual(out[0], out[1])
        return out[0]

    def test_one_line_blocks_read_as_declarations(self):
        import parse_project as pp
        multi = "VAR_INPUT\n  bA : BOOL;\n  n : INT; (* count *)\nEND_VAR\nVAR\n  q AT %QX0.1 : BOOL;\n  fb : FB_X;\nEND_VAR\n"
        self.assertEqual(pp.parse_decls(multi), pp.parse_decls(one_line(multi)))
        self.assertEqual([s for s, _ in pp.parse_decls(one_line(multi))], ["VAR_INPUT", "VAR_INPUT", "VAR", "VAR"])
        # a word after VAR that is not a declaration stays part of the section name
        self.assertEqual(pp.parse_decls("VAR DB_SPECIFIC\n  fpub : Bool;\nEND_VAR\n"), [("VAR_DB_SPECIFIC", {"name": "fpub", "data_type": "Bool"})])

    def test_library_or_vendor_functions_read_only_their_arguments(self):
        var = "VAR\n  Halt : BOOL;\n  Door : BOOL;\n  t : UDINT;\n  sMsg : STRING;\nEND_VAR\n"
        for call in ("ADSLOGSTR(16#11, sMsg, '');", "t := SysTimeGetMs();", "t := VendorCalc(t, 3);"):
            src = "PROGRAM P\n%sHalt := Door;\n%s\nHalt := FALSE;\nEND_PROGRAM\n" % (var, call)
            self.assertEqual([s for s, _ in self.both(src)], ["high"], call)
        found = overwritten("PROGRAM P\n%sHalt := Door;\nt := VendorCalc(t, 3);\nHalt := FALSE;\nEND_PROGRAM\n" % var)
        self.assertIn("VendorCalc between them has no body in the files given, so it was taken to read only what it "
                      "is passed.", found[0])

    def test_function_in_the_files_reads_a_global_only_if_it_names_it(self):
        gvl = "VAR_GLOBAL\n  gStop : BOOL;\nEND_VAR\n"
        reads = "FUNCTION FC_Check : BOOL\nVAR_INPUT\n  x : INT;\nEND_VAR\nFC_Check := gStop AND x > 0;\nEND_FUNCTION\n"
        deep = "FUNCTION FC_Outer : BOOL\nVAR_INPUT\n  x : INT;\nEND_VAR\nFC_Outer := FC_Check(x);\nEND_FUNCTION\n"
        other = "FUNCTION FC_Other : BOOL\nVAR_INPUT\n  x : INT;\nEND_VAR\nFC_Other := x > 0;\nEND_FUNCTION\n"
        prg = "PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  ok : BOOL;\n  n : INT;\nEND_VAR\ngStop := a;\nok := %s(n);\ngStop := b;\nEND_PROGRAM\n"
        self.assertEqual(self.both(gvl + reads + prg % "FC_Check"), [])
        self.assertEqual(self.both(gvl + reads + deep + prg % "FC_Outer"), [])      # through another call
        self.assertEqual([s for s, _ in self.both(gvl + other + prg % "FC_Other")], ["high"])

    def test_instance_of_a_block_in_the_files_cannot_see_this_blocks_variables(self):
        fb = "FUNCTION_BLOCK FB_Other\nVAR_INPUT\n  x : INT;\nEND_VAR\nVAR_OUTPUT\n  q : BOOL;\nEND_VAR\nq := x > 3;\nEND_FUNCTION_BLOCK\n"
        prg = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  StopOut : BOOL;\n  n : INT;\n  fbO : FB_Other;\nEND_VAR\n"
               "StopOut := a;\nfbO(x := n);\nStopOut := b;\nEND_PROGRAM\n")
        self.assertEqual([s for s, _ in self.both(fb + prg)], ["high"])
        self.assertEqual(self.both(fb + prg.replace("fbO(x := n);", "fbO(x := n, b := StopOut);")), [])   # passed

    def test_callee_excluded_as_safety_is_open(self):
        fn = "FUNCTION Safety_Check : BOOL\nVAR_INPUT\n  x : INT;\nEND_VAR\nSafety_Check := x > 0;\nEND_FUNCTION\n"
        prg = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  ok : BOOL;\nEND_VAR\ngStop := a;\nok := Safety_Check(1);\n"
               "gStop := b;\nEND_PROGRAM\n")
        self.assertEqual(self.both(fn + prg), [("high", True)])

    def test_program_variable_named_from_elsewhere(self):
        fn = "FUNCTION FC_Peek : BOOL\nVAR_INPUT\n  x : INT;\nEND_VAR\nFC_Peek := P.StopOut;\nEND_FUNCTION\n"
        prg = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  ok : BOOL;\n  StopOut : BOOL;\nEND_VAR\n"
               "StopOut := a;\nok := FC_Peek(1);\nStopOut := b;\nEND_PROGRAM\n")
        self.assertEqual(self.both(fn + prg), [])

    def test_pointer_or_reference_passed(self):
        fb = ("FUNCTION_BLOCK FB_Ptr\nVAR_INPUT\n  pIn : POINTER TO BOOL;\nEND_VAR\nVAR_OUTPUT\n  q : BOOL;\nEND_VAR\n"
              "q := pIn^;\nEND_FUNCTION_BLOCK\n")
        prg = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  StopOut : BOOL;\n  pB : POINTER TO BOOL;\n  fbP : FB_Ptr;\n"
               "END_VAR\npB := ADR(StopOut);\nStopOut := a;\nfbP(pIn := pB);\nStopOut := b;\nEND_PROGRAM\n")
        self.assertEqual(self.both(fb + prg), [])
        self.assertEqual(self.both(fb + prg.replace("pB := ADR(StopOut);", "refB REF= StopOut;").replace("pIn := pB", "pIn := refB")), [])

    def test_located_output_stays_high(self):
        for decl in ("nCmd AT %Q* : INT;", "nCmd AT %QW10 : INT;"):
            src = ("FUNCTION_BLOCK FB_T\nVAR\n  %s\n  k : INT;\nEND_VAR\nnCmd := F_Calc(k);\nnCmd := 0;\n"
                   "END_FUNCTION_BLOCK\n" % decl)
            self.assertEqual([s for s, _ in self.both(src)], ["high"], decl)
        src = "FUNCTION_BLOCK FB_T\nVAR\n  nCmd : INT;\n  k : INT;\nEND_VAR\nnCmd := F_Calc(k);\nnCmd := 0;\nEND_FUNCTION_BLOCK\n"
        self.assertEqual([s for s, _ in self.both(src)], ["medium"])

    def test_scl_quoted_and_instance_calls(self):
        scl = ('FUNCTION_BLOCK "FB_A"\nVAR_INPUT\n   a : Bool;\n   b : Bool;\nEND_VAR\nVAR_OUTPUT\n   Q : Bool;\nEND_VAR\n'
               'VAR\n   inst : "FB_Sub";\nEND_VAR\nBEGIN\n   #Q := #a;\n   %s\n   #Q := #b;\nEND_FUNCTION_BLOCK\n')
        for call in ('#inst(x := #a);', '"FC_Log"();'):
            self.assertEqual([s for s, _ in self.both(scl % call, "fb.scl")], ["high"], call)
        self.assertEqual(self.both(scl % "#inst(io := #Q);", "fb.scl"), [])
        kept = ('FUNCTION_BLOCK "FB_A"\nVAR\n   Tmp : Int;\nEND_VAR\nBEGIN\n   #Tmp := "FC_Calc"();\n   #Tmp := 0;\n'
                'END_FUNCTION_BLOCK\n')
        self.assertEqual(self.both(kept, "fb.scl"), [("medium", False)])    # a quoted FC call is a call

    def test_member_of_this_block_in_the_file(self):
        src = ("FUNCTION_BLOCK FB_T\nVAR\n  Lamp : BOOL;\n  a : BOOL;\n  b : BOOL;\nEND_VAR\nLamp := a;\nShow();\nLamp := b;\n"
               "END_FUNCTION_BLOCK\nACTION FB_T.Show:\n%s\nEND_ACTION\n")
        self.assertEqual(self.both(src % "a := Lamp;"), [])
        self.assertEqual(self.both(src % "a := b;"), [("high", False)])

    def test_twincat_methods(self):
        pou = ('<?xml version="1.0" encoding="utf-8"?>\n<TcPlcObject Version="1.1.0.1">\n<POU Name="FB_T">\n'
               '<Declaration><![CDATA[FUNCTION_BLOCK FB_T\nVAR\n  bValve : BOOL;\n  bA : BOOL;\n  bB : BOOL;\nEND_VAR]]>'
               '</Declaration>\n<Implementation><ST><![CDATA[bValve := bA;\nTHIS^.Update();\nbValve := bB;]]></ST>'
               '</Implementation>\n<Method Name="Update"><Declaration><![CDATA[METHOD Update : BOOL\nVAR_INPUT\n  x : INT;\n'
               'END_VAR]]></Declaration><Implementation>%s</Implementation></Method>\n</POU>\n</TcPlcObject>\n')
        self.assertEqual(self.both(pou % "<ST><![CDATA[Update := bValve;]]></ST>", "FB_T.TcPOU"), [])
        self.assertEqual(self.both(pou % "<ST><![CDATA[Update := bA;]]></ST>", "FB_T.TcPOU"), [("high", False)])
        self.assertEqual(self.both(pou % "<LD><Network/></LD>", "FB_T.TcPOU"), [("high", True)])   # body not text

SUB = '<Routine Name="Sub" Type="%s">%s</Routine>'


def l5x_sub(main, sub, kind="ST"):
    """The L5X with a routine Sub in the same program (ST lines or RLL rungs)."""
    if kind == "ST":
        content = "<STContent>%s</STContent>" % "".join(
            '<Line Number="%d"><![CDATA[%s]]></Line>' % (i, t) for i, t in enumerate(sub))
    else:
        content = "<RLLContent>%s</RLLContent>" % "".join(
            '<Rung Number="%d" Type="N"><Text><![CDATA[%s]]></Text></Rung>' % (i, t) for i, t in enumerate(sub))
    return l5x_st(main).replace("</Routines>", SUB % (kind, content) + "</Routines>")


class ReadNotWriteByFullPath(unittest.TestCase):
    """A callee makes the first value observable only by reading the target, by its full path in the callee's
    scope, before any unconditional write of it. A callee that only writes it is another overwrite; a member of
    another structure with the same name is another variable."""

    GVL = "VAR_GLOBAL\n  gStop : BOOL;\n  cfg : ST_Cfg;\nEND_VAR\n"
    TYPE = "TYPE ST_Cfg :\nSTRUCT\n  gStop : BOOL;\nEND_STRUCT\nEND_TYPE\n"
    FN = "FUNCTION FC_W : INT\nVAR_INPUT\n  x : INT;\nEND_VAR\nVAR\n  t : BOOL;\nEND_VAR\n%s\nFC_W := 0;\nEND_FUNCTION\n"
    PRG = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  n : INT;\nEND_VAR\ngStop := a;\nn := FC_W(1);\n"
           "gStop := b;\nEND_PROGRAM\n")

    def st(self, callee, prg=None):
        return ReachFromBodies.both(self, self.TYPE + self.GVL + self.FN % callee + (prg or self.PRG))

    def test_callee_that_only_writes_is_another_overwrite(self):
        self.assertEqual([s for s, _ in self.st("gStop := x > 5;")], ["high"])
        self.assertEqual([s for s, _ in self.st("IF x > 5 THEN gStop := TRUE; END_IF")], ["high"])
        self.assertEqual([s for s, _ in self.st("gStop := x > 5;\nt := gStop;")], ["high"])   # its own value read

    def test_callee_that_reads_before_writing(self):
        self.assertEqual(self.st("gStop := gStop OR x > 5;"), [])
        self.assertEqual(self.st("t := gStop;\ngStop := FALSE;"), [])
        self.assertEqual(self.st("IF x > 5 THEN gStop := TRUE; END_IF\nt := gStop;"), [])   # write may not run
        self.assertEqual(self.st("IF x > 5 THEN RETURN; END_IF\ngStop := TRUE;\nt := gStop;"), [])

    def test_member_with_the_same_name_is_another_variable(self):
        self.assertEqual([s for s, _ in self.st("t := cfg.gStop;")], ["high"])
        self.assertEqual([s for s, _ in self.st("t := cfg . gStop;")], ["high"])
        self.assertEqual(self.st("t := cfg.gStop AND gStop;"), [])

    def test_a_write_in_one_callee_hides_nothing_from_a_later_reader(self):
        prg = self.PRG.replace("n := FC_W(1);", "n := FC_W(1);\nc := FC_R(1);").replace("n : INT;", "n : INT;\n  c : INT;")
        rd = "FUNCTION FC_R : INT\nVAR_INPUT\n  x : INT;\nEND_VAR\nIF gStop THEN FC_R := 1; END_IF\nEND_FUNCTION\n"
        self.assertEqual([s for s, _ in self.st("gStop := x > 5;", rd + prg)], ["high"])
        self.assertEqual(self.st("t := x > 5;", rd + prg), [])

    def test_action_that_only_writes_or_reads_another_structure(self):
        src = ("FUNCTION_BLOCK FB_T\nVAR\n  Lamp : BOOL;\n  a : BOOL;\n  b : BOOL;\n  st : ST_L;\nEND_VAR\nLamp := a;\n"
               "Show();\nLamp := b;\nEND_FUNCTION_BLOCK\nACTION FB_T.Show:\n%s\nEND_ACTION\n")
        typ = "TYPE ST_L :\nSTRUCT\n  Lamp : BOOL;\nEND_STRUCT\nEND_TYPE\n"
        self.assertEqual([s for s, _ in ReachFromBodies.both(self, typ + src % "Lamp := FALSE;")], ["high"])
        self.assertEqual([s for s, _ in ReachFromBodies.both(self, typ + src % "a := st.Lamp;")], ["high"])
        self.assertEqual(ReachFromBodies.both(self, typ + src % "a := THIS^.Lamp;"), [])
        self.assertEqual(ReachFromBodies.both(self, typ + src % "Lamp := Lamp AND a;"), [])

    def test_same_callee_reached_first_from_another_instance(self):
        # fbPeer.Show() reads the peer's Lamp; Show() reads this block's Lamp: the second must still be followed
        src = ("FUNCTION_BLOCK FB_T\nVAR\n  Lamp : BOOL;\n  a : BOOL;\n  b : BOOL;\n  fbPeer : FB_T;\nEND_VAR\nLamp := a;\n"
               "Both();\nLamp := b;\nEND_FUNCTION_BLOCK\nACTION FB_T.Both:\nfbPeer.Show();\nShow();\nEND_ACTION\n"
               "ACTION FB_T.Show:\na := Lamp;\nEND_ACTION\n")
        self.assertEqual(ReachFromBodies.both(self, src), [])

    def test_logix_routine_that_only_writes(self):
        main = ["Pump_Run := Start_PB;", "JSR(Sub, 0);", "Pump_Run := Level_OK;"]
        for sub in (["Pump_Run := 0;"], ["IF Level_OK THEN Pump_Run := 0; END_IF;"]):
            self.assertEqual(len(overwritten(l5x_sub(main, sub), "fill.L5X")), 1, sub)
        self.assertEqual(overwritten(l5x_sub(main, ["Status := Pump_Run;", "Pump_Run := 0;"]), "fill.L5X"), [])
        self.assertEqual(len(overwritten(l5x_sub(main, ["XIC(Level_OK)OTE(Pump_Run);"], "RLL"), "fill.L5X")), 1)
        self.assertEqual(overwritten(l5x_sub(main, ["XIC(Pump_Run)OTE(Level_OK);"], "RLL"), "fill.L5X"), [])

    def test_logix_member_with_the_tag_name(self):
        main = ["Pump_Run := Start_PB;", "JSR(Sub, 0);", "Pump_Run := Level_OK;"]
        self.assertEqual(len(overwritten(l5x_sub(main, ["Status := Conv.Pump_Run;"]), "fill.L5X")), 1)
        self.assertEqual(len(overwritten(l5x_sub(main, ["XIC(Conv.Pump_Run)OTE(Level_OK);"], "RLL"), "fill.L5X")), 1)

    def test_logix_sfr_runs_no_logic(self):
        main = ["Pump_Run := Start_PB;", "SFR(Sub, Step1);", "Pump_Run := Level_OK;"]
        self.assertEqual(len(overwritten(l5x_sub(main, ["Status := Pump_Run;"]), "fill.L5X")), 1)


class NotesSayWhatWasAssumed(unittest.TestCase):
    def test_shared_variable_names_the_assumption(self):
        fn = "FUNCTION FC_M : INT\nVAR_INPUT\n  x : INT;\nEND_VAR\nFC_M := x;\nEND_FUNCTION\n"
        prg = ("PROGRAM P\nVAR\n  vDone : BOOL;\n  n : INT;\nEND_VAR\nvDone := FALSE;\nn := FC_M(1);\nvDone := TRUE;\n"
               "END_PROGRAM\n")
        found = overwritten(fn + prg)
        self.assertEqual(len(found), 1)
        self.assertIn("assumes that nothing outside the code given reads vDone between the two assignments", found[0])
        tmp = "FUNCTION_BLOCK FB_T\nVAR_TEMP\n  k : INT;\nEND_VAR\nk := 1;\nk := 2;\nEND_FUNCTION_BLOCK\n"
        self.assertNotIn("assumes", overwritten(tmp)[0])

    def test_excluded_callee_says_why(self):
        fn = "FUNCTION Safety_Check : BOOL\nVAR_INPUT\n  x : INT;\nEND_VAR\nSafety_Check := x > 0;\nEND_FUNCTION\n"
        prg = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  ok : BOOL;\nEND_VAR\ngStop := a;\nok := Safety_Check(1);\n"
               "gStop := b;\nEND_PROGRAM\n")
        self.assertIn("Safety_Check is excluded as suspected safety logic: name suggests a safety function", overwritten(fn + prg)[0])

    def test_add_on_instruction_sees_only_its_operands(self):
        aoi = ('<AddOnInstructionDefinitions><AddOnInstructionDefinition Name="MotorCtl" Revision="1.0"><Parameters>'
               '<Parameter Name="Mtr" TagType="Base" DataType="BOOL" Usage="InOut" Required="true" Visible="true"/>'
               '</Parameters><LocalTags/><Routines><Routine Name="Logic" Type="ST"><STContent><Line Number="0">'
               '<![CDATA[Mtr := 1;]]></Line></STContent></Routine></Routines></AddOnInstructionDefinition>'
               '</AddOnInstructionDefinitions>')
        src = l5x_st(["Pump_Run := Start_PB;", "MotorCtl(MotorCtl_1, Status);", "Pump_Run := Level_OK;"])
        found = overwritten(src.replace("<AddOnInstructionDefinitions/>", aoi), "fill.L5X")
        self.assertEqual(len(found), 1)
        self.assertIn("MotorCtl between them is an Add-On Instruction, which sees only its operands.", found[0])
        self.assertNotIn("no body", found[0])

    def test_instance_of_a_type_with_no_body(self):
        prg = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  StopOut : BOOL;\n  fbAxis : FB_Axis;\nEND_VAR\n"
               "StopOut := a;\nfbAxis.Reset();\nfbO2(x := 1);\nStopOut := b;\nEND_PROGRAM\n")
        found = overwritten(prg.replace("fbO2(x := 1);\n", ""))
        self.assertIn("fbAxis.Reset between them has no body in the files given", found[0])

    def test_in_out_and_a_callee_that_reads_globals(self):
        fn = "FUNCTION FC_G : INT\nVAR_INPUT\n  x : INT;\nEND_VAR\nIF gStop THEN FC_G := 1; END_IF\nEND_FUNCTION\n"
        fb = ("FUNCTION_BLOCK FB_T\nVAR_INPUT\n  a : BOOL;\n  b : BOOL;\nEND_VAR\nVAR_IN_OUT\n  ioStop : BOOL;\nEND_VAR\n"
              "VAR\n  n : INT;\nEND_VAR\nioStop := a;\nn := FC_G(1);\nioStop := b;\nEND_FUNCTION_BLOCK\n")
        self.assertEqual(ReachFromBodies.both(self, "VAR_GLOBAL\n  gStop : BOOL;\nEND_VAR\n" + fn + fb), [("high", True)])
        scl = ('FUNCTION "FC_Log" : Void\nVAR_INPUT\n   x : Int;\nEND_VAR\nBEGIN\n   IF "Estop_Tag" THEN ; END_IF;\n'
               'END_FUNCTION\nFUNCTION_BLOCK "FB_A"\nVAR_INPUT\n   a : Bool;\n   b : Bool;\nEND_VAR\nVAR_IN_OUT\n'
               '   ioRun : Bool;\nEND_VAR\nBEGIN\n   #ioRun := #a;\n   "FC_Log"(x := 1);\n   #ioRun := #b;\n'
               'END_FUNCTION_BLOCK\n')
        self.assertEqual(ReachFromBodies.both(self, scl, "fb.scl"), [("high", True)])


class SourcePositionsOnly(unittest.TestCase):
    """An occurrence of the target is a read only where it is known to be a source: a right-hand side, a condition,
    an input operand by the instruction's signature, an input or in-out binding. A destination operand, an output
    binding (=>), an S= / R= target is a write; an operand of an instruction whose roles are not modelled leaves
    the answer open (reported, with the note)."""

    GVL = "VAR_GLOBAL\n  gStop : BOOL;\nEND_VAR\n"
    FN = ("FUNCTION FC_K : INT\nVAR_INPUT\n  x : INT;\nEND_VAR\nVAR\n  y : BOOL;\n  tp : TP;\nEND_VAR\n%s\nFC_K := 0;\n"
          "END_FUNCTION\n")
    PRG = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  n : INT;\nEND_VAR\ngStop := a;\nn := FC_K(1);\n"
           "gStop := b;\nEND_PROGRAM\n")

    def st(self, callee):
        return ReachFromBodies.both(self, self.GVL + self.FN % callee + self.PRG)

    def test_output_binding_is_a_write(self):
        self.assertEqual([s for s, _ in self.st("tp(IN := x > 0, PT := T#1S, Q => gStop);")], ["high"])
        self.assertEqual(self.st("tp(IN := gStop, PT := T#1S, Q => y);"), [])
        self.assertEqual(self.st("y := LibFn(gStop, x);"), [])

    def test_output_binding_between_the_writes_in_the_caller(self):
        prg = ("PROGRAM P\nVAR\n  a : BOOL;\n  b : BOOL;\n  c : BOOL;\n  q : BOOL;\n  tp : TP;\nEND_VAR\nq := a;\n"
               "tp(IN := c, PT := T#1S, Q => q);\nq := b;\nEND_PROGRAM\n")
        self.assertEqual([s for s, _ in ReachFromBodies.both(self, prg)], ["high"])
        self.assertEqual(ReachFromBodies.both(self, prg.replace("IN := c", "IN := q").replace("Q => q", "Q => c")), [])

    def test_set_and_reset_are_writes(self):
        self.assertEqual([s for s, _ in self.st("gStop S= x > 0;")], ["high"])
        self.assertEqual([s for s, _ in self.st("gStop R= x > 0;")], ["high"])
        self.assertEqual(self.st("y S= gStop;"), [])

    def test_write_before_read_inside_a_loop(self):
        self.assertEqual([s for s, _ in self.st("WHILE x > 0 DO\n  gStop := FALSE;\n  y := gStop;\n  x := x - 1;\nEND_WHILE;")],
                         ["high"])
        self.assertEqual([s for s, _ in self.st("REPEAT\n  gStop := FALSE;\n  x := x - 1;\nUNTIL gStop OR x <= 0\n"
                                                "END_REPEAT;")], ["high"])
        self.assertEqual(self.st("WHILE x > 0 DO\n  y := gStop;\n  gStop := FALSE;\n  x := x - 1;\nEND_WHILE;"), [])
        self.assertEqual(self.st("WHILE x > 0 DO\n  gStop := FALSE;\n  x := x - 1;\nEND_WHILE;\ny := gStop;"), [])
        self.assertEqual(self.st("IF x > 0 THEN\n  gStop := FALSE;\nELSE\n  y := gStop;\nEND_IF;"), [])
        self.assertEqual([s for s, _ in self.st("IF x > 0 THEN\n  gStop := FALSE;\n  y := gStop;\nEND_IF;")], ["high"])

    def test_var_external_is_the_global(self):
        fn = ("FUNCTION FC_K : INT\nVAR_INPUT\n  x : INT;\nEND_VAR\nVAR_EXTERNAL\n  gStop : BOOL;\nEND_VAR\nVAR\n  y : BOOL;\n"
              "END_VAR\n%s\nFC_K := 0;\nEND_FUNCTION\n")
        self.assertEqual(ReachFromBodies.both(self, self.GVL + fn % "y := gStop;" + self.PRG), [])
        self.assertEqual([s for s, _ in ReachFromBodies.both(self, self.GVL + fn % "y := x > 0;" + self.PRG)], ["high"])

    def test_calling_the_instance_reads_its_members(self):
        fb = ("FUNCTION_BLOCK FB_H\nVAR_INPUT\n  fSpeed : REAL;\n  fOther : REAL;\nEND_VAR\nVAR_OUTPUT\n  q : BOOL;\nEND_VAR\n"
              "q := %s > 0;\nEND_FUNCTION_BLOCK\n")
        prg = ("PROGRAM P\nVAR\n  fbH : FB_H;\n  tmr : TON;\nEND_VAR\nfbH.fSpeed := 1;\nfbH();\nfbH.fSpeed := 2;\n"
               "END_PROGRAM\n")
        self.assertEqual(ReachFromBodies.both(self, fb % "fSpeed" + prg), [])
        self.assertEqual([s for s, _ in ReachFromBodies.both(self, fb % "fOther" + prg)], ["high"])
        lib = "PROGRAM P\nVAR\n  tmr : TON;\nEND_VAR\ntmr.PT := T#1S;\ntmr();\ntmr.PT := T#2S;\nEND_PROGRAM\n"
        self.assertEqual(ReachFromBodies.both(self, lib), [])

    def test_property_set_then_instance_called(self):
        fb = ('<?xml version="1.0" encoding="utf-8"?>\n<TcPlcObject Version="1.1.0.1">\n<POU Name="FB_H">\n'
              '<Declaration><![CDATA[FUNCTION_BLOCK FB_H\nVAR_OUTPUT\n  bHigh : BOOL;\nEND_VAR\nVAR\n  _fValue : REAL;\n'
              'END_VAR]]></Declaration>\n<Implementation><ST><![CDATA[%s]]></ST></Implementation>\n'
              '<Property Name="fValue"><Declaration><![CDATA[PROPERTY fValue : REAL]]></Declaration>\n'
              '<Set Name="Set"><Declaration><![CDATA[VAR\nEND_VAR]]></Declaration><Implementation><ST><![CDATA['
              '_fValue := fValue;]]></ST></Implementation></Set>\n</Property>\n</POU>\n</TcPlcObject>\n')
        prg = ('<?xml version="1.0" encoding="utf-8"?>\n<TcPlcObject Version="1.1.0.1">\n<POU Name="P_Test">\n'
               '<Declaration><![CDATA[PROGRAM P_Test\nVAR\n  fbH : FB_H;\nEND_VAR]]></Declaration>\n<Implementation><ST>'
               '<![CDATA[fbH.fValue := 30;\nfbH();\nfbH.fValue := 20;]]></ST></Implementation>\n</POU>\n</TcPlcObject>\n')
        with tempfile.TemporaryDirectory() as d:
            res = []
            for body in ("bHigh := _fValue > 50;", "bHigh := FALSE;"):
                for name, text in (("FB_H.TcPOU", fb % body), ("P_Test.TcPOU", prg)):
                    with open(os.path.join(d, name), "w") as f:
                        f.write(text)
                r = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "lint.py"), os.path.join(d, "FB_H.TcPOU"),
                                    os.path.join(d, "P_Test.TcPOU")], capture_output=True, text=True, cwd=ROOT, timeout=120)
                res.append(len([f for f in json.loads(r.stdout)["findings"] if f["rule"] == "overwritten_assignment"]))
        self.assertEqual(res, [0, 1])

    MAIN = ["Status := 1;", "JSR(Sub, 0);", "Status := 2;"]

    def test_logix_st_destination_operands(self):
        for sub in (["IF Level_OK THEN MOV(0, Status); END_IF;"], ["COP(Recipe[0], Status, 1);"], ["CLR(Status);"]):
            self.assertEqual(len(overwritten(l5x_sub(self.MAIN, sub), "fill.L5X")), 1, sub)
        for sub in (["MOV(Status, Copy[0]);"], ["COP(Status, Copy[0], 1);"], ["IF Status > 0 THEN Copy[0] := 1; END_IF;"]):
            self.assertEqual(overwritten(l5x_sub(self.MAIN, sub), "fill.L5X"), [], sub)
        found = overwritten(l5x_sub(self.MAIN, ["XYZ_Unmodelled(Status);"]), "fill.L5X")
        self.assertEqual(len(found), 1)
        self.assertIn("could not be determined", found[0])
        self.assertIn("XYZ_Unmodelled", found[0])

    def test_logix_ladder_destination_operands(self):
        for sub in (["XIC(Level_OK)MOV(0,Status);"], ["XIC(Level_OK)CPT(Status,Copy[0] + (1 * 2));"],
                    ["XIC(Level_OK)ADD(Copy[0],1,Status);"]):
            self.assertEqual(len(overwritten(l5x_sub(self.MAIN, sub, "RLL"), "fill.L5X")), 1, sub)
        for sub in (["MOV(Status,Copy[0]);"], ["EQU(Status,3)OTE(Level_OK);"], ["CPT(Copy[0],Status + 1);"]):
            self.assertEqual(overwritten(l5x_sub(self.MAIN, sub, "RLL"), "fill.L5X"), [], sub)
        found = overwritten(l5x_sub(self.MAIN, ["XIC(Level_OK)XYZ_Unmodelled(Status);"], "RLL"), "fill.L5X")
        self.assertEqual(len(found), 1)
        self.assertIn("could not be determined", found[0])

    def test_logix_destination_between_the_writes(self):
        self.assertEqual(len(overwritten(l5x_st(["Status := 1;", "COP(Recipe[0], Status, 1);", "Status := 2;"]),
                                         "fill.L5X")), 1)
        self.assertEqual(overwritten(l5x_st(["Status := 1;", "COP(Status, Copy[0], 1);", "Status := 2;"]), "fill.L5X"), [])


if __name__ == "__main__":
    unittest.main()
