"""Every text language Rungstone meets, in both directions: none misread, and no properly read file refused.

A file is analysed as a language only on positive evidence that it is that language (for ST and SCL: its
statements parse as ST/SCL statements). Everything else is reported as not read, and every command says so at
the top of its report and in its exit code (3 when nothing was analysed, at least 1 when part was not).

The samples below are written for Rungstone in the real forms of each language; no third-party file is copied.
Where a form was checked against documentation, the source is named next to the sample. The review of
PR #33 at 710ad58 found the misreads these tests cover (B1, M1-M4, m1-m3); each test fails on that revision.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
FIX = os.path.join(ROOT, "fixtures", "plc")
NR = os.path.join(FIX, "not_read")
sys.path.insert(0, ROOT)

# ---------------------------------------------------------------- samples, one per language and form

# IEC 61131-3 Structured Text, CODESYS V2.3 export layout ((* @...  *) pragmas around the declaration part)
ST_CODESYS23 = """(* @NESTEDCOMMENTS := 'Yes' *)
(* @PATH := '\\/Conveyor' *)
(* @OBJECTFLAGS := '0, 8' *)
(* @SYMFILEFLAGS := '2048' *)
PROGRAM PLC_PRG
VAR
    start : BOOL;
    stop : BOOL;
    run : BOOL;
    count : INT;
    state : INT;
    tDelay : TON;
    speeds : ARRAY[1..4] OF INT;
    i : INT;
END_VAR
(* @END_DECLARATION := '0' *)
run := (start OR run) AND NOT stop;
tDelay(IN := run, PT := T#2S);
IF tDelay.Q THEN
    count := count + 1;
ELSIF stop THEN
    count := 0;
ELSE
    ;
END_IF
CASE state OF
    0: IF run THEN state := 10; END_IF
    10, 11: state := 20;
    20..29: state := 0;
ELSE
    state := 0;
END_CASE
FOR i := 1 TO 4 BY 1 DO
    speeds[i] := i * 10;
END_FOR
WHILE count > 100 DO
    count := count - 100;
END_WHILE
REPEAT
    i := i - 1;
UNTIL i <= 0
END_REPEAT
END_PROGRAM
"""

# TwinCAT 3 / CODESYS V3 style function block with pragmas, a method call and a reference assignment
ST_TWINCAT = """FUNCTION_BLOCK FB_Valve
{attribute 'hide'}
VAR_INPUT
    bOpen : BOOL;
END_VAR
VAR_OUTPUT
    bIsOpen : BOOL;
END_VAR
VAR
    fbTrig : R_TRIG;
    nCount : UDINT;
    sMsg : STRING := 'closed; idle';
END_VAR
fbTrig(CLK := bOpen);
IF fbTrig.Q THEN
    nCount := nCount + 1;
    sMsg := 'opened; counting';
END_IF
bIsOpen S= bOpen;
bIsOpen R= NOT bOpen;
RETURN;
END_FUNCTION_BLOCK
"""

# Siemens SCL as TIA Portal writes a source: quoted names, #locals, REGION
SCL_TIA = """FUNCTION_BLOCK "FB_Pump"
{ S7_Optimized_Access := 'TRUE' }
VERSION : 0.1
   VAR_INPUT
      start : Bool;
      stop : Bool;
   END_VAR
   VAR_OUTPUT
      run : Bool;
   END_VAR
   VAR
      tRun {InstructionName := 'TON_TIME'; LibVersion := '1.0'} : TON_TIME;
   END_VAR

BEGIN
	REGION Start and stop
	    #run := (#start OR #run) AND NOT #stop;
	END_REGION
	#tRun(IN := #run,
	      PT := T#5S);
	IF #tRun.Q THEN
	    "Data".hours := "Data".hours + 1;
	END_IF;
END_FUNCTION_BLOCK

DATA_BLOCK "Data"
{ S7_Optimized_Access := 'TRUE' }
VERSION : 0.1
NON_RETAIN
   VAR
      hours : DInt;
   END_VAR
BEGIN
END_DATA_BLOCK
"""

# STEP 7 classic SCL source with a numbered block
SCL_CLASSIC = """FUNCTION_BLOCK FB10
VAR_INPUT
    Level : INT;
END_VAR
VAR_OUTPUT
    Alarm : BOOL;
END_VAR
BEGIN
    IF Level > 900 THEN
        Alarm := TRUE;
    ELSE
        Alarm := FALSE;
    END_IF;
END_FUNCTION_BLOCK
"""

# SCL function with no declarations: the code follows the block header directly
SCL_NO_DECL = """FUNCTION "FC1" : Void
{ S7_Optimized_Access := 'TRUE' }
VERSION : 0.1
"Motor" := "Start" AND "Ilk";
END_FUNCTION
"""

# IEC 61131-3 Instruction List in the form open-source IL tools and the CODESYS / TwinCAT help pages show:
# the body starts with a label on its own line, and a CAL puts its parameters on separate lines.
IL_LABEL_FIRST = """PROGRAM Blink
VAR
    t1 : TON;
    run : BOOL;
    q : BOOL;
END_VAR
START:
    LD run
    JMPCN DONE
    CAL t1(
        IN := TRUE,
        PT := T#500ms
    )
    LD t1.Q
    ST q
DONE:
    RET
END_PROGRAM
"""

IL_CAL_PARAMS = """FUNCTION_BLOCK Pulse
VAR_INPUT
    en : BOOL;
END_VAR
VAR_OUTPUT
    out : BOOL;
END_VAR
VAR
    tp1 : TP;
END_VAR
    CAL tp1(
        IN := en,
        PT := T#1s,
        Q => out
    )
    LD out
    ST out
END_FUNCTION_BLOCK
"""

# The same in lower case, with a configuration and task after the program, as open-source IL runtimes write it
IL_LOWER_CONFIG = """program test
var
    t0 : ton;
    trig : r_trig;
    q : bool;
end_var
    cal trig(
        clk := q
    )
    cal t0(
        in := true,
        pt := t#500ms
    )
    ld t0.q
    stn q
end_program

configuration config1
    resource res1 on plc
        task tsk1(interval := t#10ms, priority := 1);
        program prg1 with tsk1 : test;
    end_resource
end_configuration
"""

# IEC 61131-3 textual SFC (steps, transitions, an action) inside a program
SFC_TEXT = """PROGRAM Filler
VAR
    start : BOOL;
    full : BOOL;
    valve : BOOL;
END_VAR
INITIAL_STEP Idle:
END_STEP
TRANSITION FROM Idle TO Fill := start;
END_TRANSITION
STEP Fill:
    OpenValve(N);
END_STEP
TRANSITION FROM Fill TO Idle := full;
END_TRANSITION
END_PROGRAM
"""

# S7-200 (STEP 7-Micro/WIN) statement list. The statements follow the S7-200 System Manual, Edition 08/2008,
# A5E00307987-04: "Network n // comment" lines, one instruction per line, no ';', operands after a comma.
# The ORGANIZATION_BLOCK / SUBROUTINE_BLOCK framing of an exported .awl is not in that manual (unconfirmed),
# so both a framed and an unframed sample are used.
S7200_FRAMED = """ORGANIZATION_BLOCK MAIN:OB1
TITLE=Main program
BEGIN
Network 1 // Start and stop seal-in
LD     I0.0
O      Q0.0
AN     I0.1
=      Q0.0
Network 2 // Set output on a rising edge
LD     I0.2
EU
S      Q0.3, 1
Network 3
LD     SM0.1
MOVB   100, SMB34
CALL   SBR_0
END_ORGANIZATION_BLOCK
SUBROUTINE_BLOCK SBR_0:SBR0
TITLE=Init
BEGIN
Network 1
LD     SM0.0
MOVW   +0, VW100
END_SUBROUTINE_BLOCK
"""

S7200_BARE = """Network 1 // Motor
LD     I0.0
AN     I0.1
=      Q0.0
Network 2
LDN    Q0.0
TON    T37, +100
"""

# STEP 7 STL source for S7-300/400 (Programming with STEP 7, A5E00706944-01, chapter 13): ';' after each
NO_NETWORK_STL = "FUNCTION FC 2 : VOID\nBEGIN\n      A     I 0.0;\n      =     Q 4.0;\nEND_FUNCTION\n"

# Omron-style mnemonic list where one instruction carries its function code in parentheses
OMRON_MIXED = """LD 0.00
AND NOT 0.01
OUT 100.00
LD 0.02
MOV(021) #10 D0
END(001)
"""

# Rockwell ladder neutral text (as Studio 5000 copies rungs)
NEUTRAL = """XIC(Start)[XIO(Stop),XIC(Motor)]OTE(Motor);
XIC(Motor)TON(RunTimer,5000,0);
XIC(RunTimer.DN)CPT(Count,(Count+1)*1);
"""

# An alarm history exported as CSV: a tag appears once per event
ALARM_CSV = """Time,Tag,Address,State,Description
2025-06-12 08:00:01,LSH_101,I:1/3,Active,Tank high level
2025-06-12 08:02:40,LSH_101,I:1/3,Normal,Tank high level
"""

IO_CSV = """Tag,Address,Description
Start_PB,I:1/0,Start push button
Motor,O:2/0,Conveyor motor
"""

# Something written in a .st file that is not Structured Text
PSEUDO = """FUNCTION_BLOCK FB_Pseudo
VAR_INPUT
    start : BOOL;
END_VAR
IF start THEN motor ON
wait 5 seconds
switch motor OFF
END_IF
END_FUNCTION_BLOCK
"""


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, cwd=ROOT,
                       timeout=180)
    return p.returncode, p.stdout, p.stderr


def cli(*argv):
    from rungstone import cli as c
    o, e = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        code = c.main(list(argv))
    return code, o.getvalue(), e.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-lang-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def parse(self, path):
        code, out, err = run(os.path.join(PLC, "parse_project.py"), path)
        self.assertEqual(code, 0, err)
        return json.loads(out)["projects"][0]


class LanguageTable(Base):
    """(file name, text, expected format, expected read routines, expected not-read items)."""

    READ = [
        ("plc_prg.st", ST_CODESYS23, "iec-st", ["PLC_PRG"]),
        ("fb_valve.st", ST_TWINCAT, "iec-st", ["FB_Valve"]),
        ("pump.scl", SCL_TIA, "siemens-scl", ["FB_Pump"]),
        ("fb10.scl", SCL_CLASSIC, "siemens-scl", ["FB10"]),
        ("fc1.scl", SCL_NO_DECL, "siemens-scl", ["FC1"]),
        ("fc1.st", SCL_NO_DECL.replace("{ S7_Optimized_Access := 'TRUE' }\nVERSION : 0.1\n", ""), "iec-st", ["FC1"]),
        ("rungs.txt", NEUTRAL, "ladder-text", ["rungs"]),
        ("fc2.awl", NO_NETWORK_STL, "siemens-stl", ["FC2"]),
    ]
    READ_FILES = [
        os.path.join(FIX, "two_tank", "two_tank_slc.txt"),
        os.path.join(FIX, "two_tank", "sim", "FB_TwoTank.scl"),
        os.path.join(FIX, "timers_hmi", "sim", "Fill_Station.st"),
        os.path.join(FIX, "iec61499_fill", "Fill_61131.st"),
        os.path.join(FIX, "two_tank", "openplc", "two_tank_openplc.st"),
        os.path.join(FIX, "stl", "Conveyor_STL.awl"),
        os.path.join(FIX, "l5k", "Fill_Station.L5K"),
    ]
    WHOLE_NOT_READ = [
        ("main.awl", S7200_FRAMED, "siemens-s7200-stl", "S7-200"),
        ("bare.awl", S7200_BARE, "siemens-s7200-stl", "S7-200"),
        ("omron.txt", OMRON_MIXED, "instruction-list-text", "not a ladder rung"),
        ("alarms.csv", ALARM_CSV, "event-log-csv", "log"),
    ]
    BODY_NOT_READ = [
        ("blink.il", IL_LABEL_FIRST, "Blink", "Instruction List"),
        ("pulse.st", IL_CAL_PARAMS, "Pulse", "Instruction List"),
        ("lower.il", IL_LOWER_CONFIG, "test", "Instruction List"),
        ("filler.st", SFC_TEXT, "Filler", "Sequential Function Chart"),
        ("pseudo.st", PSEUDO, "FB_Pseudo", "not recognised as ST"),
    ]

    def test_read_languages_are_read_whole(self):
        for name, text, fmt, routines in self.READ:
            with self.subTest(name):
                pr = self.parse(self.write(name, text))
                self.assertEqual(pr["format"], fmt)
                self.assertNotIn("not_read", pr)
                got = [r["name"] for r in pr["routines"] if r.get("lines") or r.get("rungs") or r.get("networks")]
                self.assertEqual(got, routines)

    def test_repository_fixtures_still_read(self):
        for path in self.READ_FILES:
            with self.subTest(os.path.basename(path)):
                pr = self.parse(path)
                self.assertNotIn("not_read", pr)
                self.assertTrue(pr["routines"])

    def test_whole_files_not_read(self):
        for name, text, fmt, word in self.WHOLE_NOT_READ:
            with self.subTest(name):
                pr = self.parse(self.write(name, text))
                self.assertEqual(pr["format"], fmt)
                self.assertEqual(pr.get("routines", []), [])
                self.assertEqual(pr.get("tags", []), [])
                self.assertEqual([x["item"] for x in pr["not_read"]], [name])
                self.assertIn(word, pr["not_read"][0]["reason"])

    def test_bodies_not_read(self):
        for name, text, pou, word in self.BODY_NOT_READ:
            with self.subTest(name):
                pr = self.parse(self.write(name, text))
                r = dict((x["name"], x) for x in pr["routines"])
                self.assertNotIn("lines", r[pou], "a body that is not read must not be analysed")
                self.assertTrue(r[pou]["content_digest"])
                self.assertEqual([x["item"] for x in pr["not_read"]], [pou])
                self.assertIn(word, pr["not_read"][0]["reason"])

    def test_io_list_csv_still_read(self):
        pr = self.parse(self.write("io.csv", IO_CSV))
        self.assertEqual(pr["format"], "io-map-csv")
        self.assertEqual(len(pr["tags"]), 2)
        self.assertNotIn("not_read", pr)

    def test_st_reader_counts(self):
        sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
        sys.path.insert(0, PLC)
        import st_reader
        import textsniff
        self.assertEqual(st_reader.read_statements("a := 1;\nfb(IN := a);\nb := 2;")[:2], (3, 0))
        known, unknown, samples = st_reader.read_statements("LD a\nST b\n")
        self.assertEqual((known, unknown), (0, 1))
        self.assertTrue(textsniff.is_il_body(["START:", "  LD a", "  CAL t(", "    IN := a,", "  )", "  ST q"]))
        self.assertFalse(textsniff.is_il_body(["q := a;", "LD a"]))
        self.assertTrue(textsniff.is_ladder_rung("XIC(A)[XIO(B),XIC(C)]OTE(D);"))
        self.assertFalse(textsniff.is_ladder_rung("MOV(021) #10 D0"))


class WhatEachCommandSays(Base):
    """M3, M4, m1, m2: the output and the exit code say when nothing, or not everything, was analysed."""

    def folder_of_not_read(self):
        d = os.path.join(self.tmp, "only_not_read")
        os.makedirs(d)
        with open(os.path.join(d, "main.awl"), "w", encoding="utf-8") as f:
            f.write(S7200_FRAMED)
        with open(os.path.join(d, "omron.txt"), "w", encoding="utf-8") as f:
            f.write(OMRON_MIXED)
        return d

    def test_check_on_a_folder_of_not_read_files(self):
        code, out, err = cli("check", self.folder_of_not_read())
        self.assertEqual(code, 3)
        self.assertIn("Nothing was analysed", out)
        self.assertIn("nothing was analysed", err)

    def test_check_with_fail_on_none_still_says_partial(self):
        code, out, err = cli("check", os.path.join(NR, "Dosing_IL.st"), "--fail-on", "none")
        self.assertEqual(code, 1)
        self.assertIn("Not everything was analysed", out)

    def test_review_and_diff_on_not_read_files(self):
        awl = self.write("main.awl", S7200_FRAMED)
        for cmd in ("review", "diff"):
            with self.subTest(cmd):
                code, out, err = cli(cmd, awl, awl, "--exit-zero")
                self.assertEqual(code, 3)
                self.assertIn("Nothing was analysed", out)
                self.assertNotIn("No questions came up", out)

    def test_deps_lockin_parse_on_not_read_files(self):
        d = self.folder_of_not_read()
        for argv in (["deps", "--plc", d], ["lockin", d], ["parse", d]):
            with self.subTest(argv[0]):
                code, out, err = cli(*argv)
                self.assertEqual(code, 3)
                self.assertIn("Nothing was analysed", out)

    def test_fully_read_input_unchanged(self):
        code, out, err = cli("check", os.path.join(FIX, "timers_hmi", "sim", "Fill_Station.st"), "--fail-on", "none")
        self.assertEqual(code, 0, err)
        self.assertNotIn("analysed.**", out)

    def test_simulate_says_why_before_any_entry_error(self):
        sc = self.write("sc.json", json.dumps({"scenarios": [
            {"id": "S1", "name": "s", "scan_ms": 10, "duration_ms": 20, "observe": ["Motor_Run"]}]}))
        for f, why, code_cli in ((self.write("main.awl", S7200_FRAMED), "this file was not read", 3),
                                 (os.path.join(FIX, "stl", "Conveyor_STL.awl"), "does not run STEP 7 STL", 1)):
            with self.subTest(os.path.basename(f)):
                code, out, err = run(os.path.join(PLC, "simulate.py"), "run", "--program", f,
                                     "--scenarios", sc, "--entry", "NO_SUCH_BLOCK")
                self.assertIn(why, out + err)
                self.assertNotIn("not found", out + err)
                self.assertNotIn("ambiguous entry point", out + err)
                code, out, err = cli("simulate", "run", "--program", f, "--scenarios", sc)
                self.assertEqual(code, code_cli)
                self.assertIn(why, out)

    def test_migrate_lists_not_read_and_skips_the_harness(self):
        out_dir = os.path.join(self.tmp, "mig")
        code, out, err = cli("migrate", os.path.join(NR, "Dosing_IL_PLCopen.xml"), "--out", out_dir, "--exit-zero")
        self.assertEqual(code, 1, err)
        self.assertIn("Not everything was analysed", out)
        self.assertIn("## Not read", out)
        with open(os.path.join(out_dir, "migration.json"), encoding="utf-8") as f:
            res = json.load(f)
        self.assertEqual([x["item"] for x in res["not_read"]], ["FB_DoseIL"])
        h = dict((x["fb"], x) for x in res["harness"])
        self.assertNotEqual(h.get("FB_DoseIL", {}).get("status"), "generated")
        self.assertFalse(os.path.exists(os.path.join(out_dir, "harness", "FB_DoseIL", "FB_DoseIL_Tests_cfunit.st")))
        with open(os.path.join(out_dir, "PORTABILITY.md"), encoding="utf-8") as f:
            self.assertIn("## Not read", f.read())


if __name__ == "__main__":
    unittest.main()
