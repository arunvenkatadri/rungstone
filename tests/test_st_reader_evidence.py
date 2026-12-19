"""The ST/SCL evidence comes from the reader itself: a body the statement reader can read is never refused.

The review of PR #33 at 5b0d74e ran main and the branch over 1,576 real files and found properly written SCL
and ST refused, because a second, pattern-based check decided what counted as ST. Each sample below is
written for Rungstone in the shape of the files it found (Siemens LGF-style SCL with compound assignment and
REGION text, bit and byte slices and absolute addresses, CODESYS bare instance and action calls, quoted CASE
labels); no third-party file is copied. The refusals the review confirmed as right are kept as samples too.
The minors from the same review (a declarations-only file, the wording when every body was refused, coverage
in logic_trace, logic_trace on a folder, gates on the command line) are at the end.

python3 -m unittest discover -s tests -p 'test_st_reader_evidence.py'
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
OPS = os.path.join(ROOT, "skills", "rungstone-ops", "scripts")
sys.path.insert(0, ROOT)
sys.path.insert(0, PLC)

# ---------------------------------------------------------------- properly written ST and SCL

# The reviewer's minimal reproduction: compound assignment, a bit slice and an absolute target.
SCL_MINIMAL = """FUNCTION_BLOCK "FB_Minimal"
{ S7_Optimized_Access := 'TRUE' }
VERSION : 0.1
   VAR
      x : Int;
      y : Word;
   END_VAR

BEGIN
	#x += 1; #y := #x; #y.%X0 := TRUE; %QD42 := INT_TO_DWORD(#x);
END_FUNCTION_BLOCK
"""

# (a) and (c): a library-style function with REGION/END_REGION carrying text, += and -= in a loop.
SCL_COMPOUND_REGION = """FUNCTION "LIB_CountOnes" : USInt
{ S7_Optimized_Access := 'TRUE' }
VERSION : 1.0
   VAR_INPUT
      value : DWord;
   END_VAR
   VAR_TEMP
      tempValue : DWord;
      tempCount : USInt;
      tempIndex : Int;
   END_VAR

BEGIN
	REGION Initialisation
	    #tempValue := #value;
	    #tempCount := 0;
	END_REGION Initialisation

	REGION Count the set bits
	    FOR #tempIndex := 0 TO 31 DO
	        IF (#tempValue AND 16#0000_0001) = 1 THEN
	            #tempCount += 1;
	        END_IF;
	        #tempValue := SHR(IN := #tempValue, N := 1);
	    END_FOR;
	    #tempIndex -= 32;
	END_REGION Count the set bits

	#LIB_CountOnes := #tempCount;
END_FUNCTION
"""

# (b): slices %X / %B on reads and writes, absolute inputs and outputs, as message and mirror blocks use them.
SCL_SLICES = """FUNCTION "FC_Messages" : Void
{ S7_Optimized_Access := 'FALSE' }
VERSION : 0.1
   VAR_INPUT
      status : Word;
   END_VAR
   VAR_TEMP
      lowByte : Byte;
   END_VAR

BEGIN
	#lowByte := #status.%B0;
	"Alarms".word1.%X0 := #status.%X3;
	"Alarms".word1.%X1 := %I0.4 AND NOT %I0.5;
	IF #status.%X15 THEN
	    %Q4.0 := TRUE;
	    %QW10 := #status;
	END_IF;
	%MB20 := #lowByte;
END_FUNCTION
"""

# (d): CODESYS bare calls of a function block instance and an action, as utility libraries and tests write them.
ST_BARE_CALLS = """PROGRAM PLC_PRG
VAR
    CLOCK : BLINK;
    run : BOOL;
    pulses : INT;
END_VAR
CLOCK.ENABLE := run;
CLOCK.TIMELOW := T#500MS;
CLOCK.TIMEHIGH := T#500MS;
CLOCK;
IF CLOCK.OUT THEN
    pulses := pulses + 1;
END_IF
ACT_POST;
END_PROGRAM
"""

# (e): quoted-string CASE labels, as a TwinCAT service block dispatching on a command name.
ST_STRING_CASE = """FUNCTION_BLOCK FB_Service
VAR_INPUT
    sCommand : STRING;
END_VAR
VAR
    nState : INT;
END_VAR
CASE sCommand OF
    'idle':
        nState := 0;
    'start', 'restart':
        nState := 10;
    'stop':
        nState := 20;
ELSE
    nState := -1;
END_CASE
END_FUNCTION_BLOCK
"""

# Found by the corpus run of this change: a TIA documentation comment (/* ... */) in a REGION, chained
# assignment, quoted local names, typed string literals, a quoted named parameter, and a target that is a member
# of a function's result.
SCL_CORPUS_FORMS = """FUNCTION_BLOCK "LIB_Edges"
{ S7_Optimized_Access := 'TRUE' }
VERSION : 1.0
   VAR_INPUT
      trigger : Bool;
   END_VAR
   VAR
      instDelay {InstructionName := 'TON_TIME'; LibVersion := '1.0'} : TON_TIME;
      "statFilter_du/dt" : Real;
      statPrevious : Bool;
   END_VAR
   VAR_TEMP
      tempEdge : Bool;
      tempDouble : Bool;
      tempSeveral : Bool;
      "temp_du/dt" : Real;
      msg : WString;
   END_VAR

BEGIN
	REGION DESCRIPTION
	(/*
	Counts rising edges of `trigger`.
	:    Use it once per cycle.
	*/)
	END_REGION DESCRIPTION

	REGION Processing
	  #instDelay.TON(IN := FALSE,
	                 PT := T#1S);
	  #tempEdge := #trigger AND NOT #statPrevious;
	  #tempDouble := #tempSeveral := FALSE;
	  #"temp_du/dt" := #"statFilter_du/dt" * 2.0;
	  IF NOT #"temp_du/dt" > 0.0 THEN
	      #msg := WSTRING#'no rise';
	      "addMessage"(wstring#'edge seen');
	  END_IF;
	  "TimerStart"(Timer_Nr := 1, "Time" := T#2S);
	  WORD_TO_BLOCK_DB(16#0A).DB[4] := 16#FF;
	  #statPrevious := #trigger;
	END_REGION
END_FUNCTION_BLOCK
"""

# OpenPLC / Beremiz generated code: the AND, OR and NOT functions called by name
ST_GENERATED = """PROGRAM program0
VAR
    on_button : BOOL;
    level_high : BOOL;
    heater : BOOL;
    AND40_OUT : BOOL;
    OR12_OUT : BOOL;
END_VAR
AND40_OUT := AND(NOT(level_high), on_button);
OR12_OUT := OR(AND40_OUT, heater);
heater := OR12_OUT;
END_PROGRAM
"""

# A documentation comment above the header that names the block and shows a call (as one ST library writes
# them), and SCL GOTO with labels (STEP 7 SCL).
ST_DOC_HEADER = """(* --- Interface --- *)
(*
================================================================================
Function Block : FB_Hysteresis

Purpose:
    Turns the output on below the lower threshold and off above the upper one.

Example:
    fbHyst(
        xEnable := TRUE,
        rInput := rTemperature
    );
================================================================================
*)
FUNCTION_BLOCK FB_Hysteresis
VAR_INPUT
	/// Activates operation; FALSE resets the output.
	xEnable : BOOL;
	rInput : REAL;
END_VAR
VAR_OUTPUT
	xOut : BOOL;
END_VAR
IF NOT xEnable THEN
	xOut := FALSE;
ELSIF rInput < 18.0 THEN
	xOut := TRUE;
ELSIF rInput > 22.0 THEN
	xOut := FALSE;
END_IF;
END_FUNCTION_BLOCK
"""

SCL_GOTO = """FUNCTION_BLOCK LOGGER
VAR_INPUT
    REQ : BOOL;
END_VAR
VAR
    STEP : INT;
END_VAR
LABEL
    L_IN; L_END;
END_LABEL
BEGIN
    IF NOT REQ THEN GOTO L_END; END_IF;
L_IN:
    STEP := STEP + 1;
    IF STEP < 10 THEN GOTO L_IN; END_IF;
L_END:
    STEP := 0;
END_FUNCTION_BLOCK
"""

# A configuration-only file under a multi-line project pragma, as Beremiz writes config.st
ST_CONFIG_ONLY = """{TC6 PROJECT(companyName := 'Unknown',
    productName := 'Unnamed',
    fbdScaling := (8, 8),
    sfcScaling := (0, 0))}

CONFIGURATION config
  VAR_GLOBAL CONSTANT
    ResetValue : INT := 17;
  END_VAR
  RESOURCE resource1 ON PLC
    TASK plc_task(INTERVAL := T#100ms, PRIORITY := 1);
    PROGRAM main_instance WITH plc_task : main;
  END_RESOURCE
END_CONFIGURATION
"""

# Actions written as their own sections after a blank line, as Beremiz generates a program's actions
ST_ACTIONS = """PROGRAM traffic
VAR
  LIGHT : BOOL;
  TON1 : TON;
END_VAR

  ACTION STANDSTILL:
    LIGHT := 1;
  END_ACTION

  ACTION BLINK:
    TON1(IN := NOT(LIGHT), PT := T#500ms);
  END_ACTION

END_PROGRAM
"""

# A file of actions only, as B&R Automation Studio keeps a program's actions (actions.st)
ST_ACTIONS_FILE = """ACTION TEST_CASE_1_SETUP :
    IF vTestCases[0].state = ut_SETUP THEN
    	(*Setup the test case information*)
    	vTestCases[0].id := 1;
    	vTestCases[0].desc[0] := '';
    END_IF
END_ACTION
ACTION TEST_CASE_1_EXEC :
    IF vTestCases[0].state = ut_RUNNING THEN
    		vTestCases[0].state := ut_FAILED;
    END_IF
END_ACTION
"""

# Forms the old pattern check accepted that the reader reads too: pointers, references, set/reset assignment,
# a TwinCAT try block, a typed enumeration value and a time-of-day literal.
ST_TWINCAT_MORE = """FUNCTION_BLOCK FB_Buffer
VAR
    pData : POINTER TO INT;
    refItem : REFERENCE TO INT;
    nValue : INT;
    bDone : BOOL;
    eState : E_State;
    tStart : TOD;
END_VAR
pData := ADR(nValue);
pData^ := 5;
refItem REF= nValue;
bDone S= nValue > 3;
bDone R= nValue < 1;
eState := E_State.Idle;
eState := E_State#Running;
tStart := TOD#08:30:00;
__TRY
    nValue := nValue / 1;
__CATCH(exc)
    nValue := 0;
__ENDTRY
END_FUNCTION_BLOCK
"""

# ---------------------------------------------------------------- refusals the review confirmed as right

# STEP 7 STL statements inside a .st file
STL_IN_ST = """FUNCTION FC_Copy : VOID
VAR_INPUT
    src : INT;
END_VAR
VAR_OUTPUT
    dst : INT;
END_VAR
BEGIN
    L #src;
    T #dst;
    A I 0.0;
    = Q 4.0;
END_FUNCTION
"""

# A Pascal-like dialect: a UNIT with INTERFACE (forward declarations) and IMPLEMENTATION sections
UNIT_DIALECT = """UNIT U_Tools;

// helpers for the line
INTERFACE
	USES U_Base;

	FUNCTION ADD_ONE;

	TYPE
		// a point on the line
		POINT : STRUCT
			x : LREAL; // position
		END_STRUCT
	END_TYPE

	VAR_GLOBAL CONSTANT
		Pi : LREAL := 3.14159; // ratio of a circle's circumference to its diameter
	END_VAR
END_INTERFACE


IMPLEMENTATION
	FUNCTION ADD_ONE : INT
		VAR_INPUT
			x : INT;
		END_VAR
		ADD_ONE := x + 1;
	END_FUNCTION
END_IMPLEMENTATION
"""

# A class dialect with C preprocessor lines and caret calls
CLASS_DIALECT = """FUNCTION_BLOCK FB_Class
VAR
    a : INT;
END_VAR
#ifdef DEBUG
CLASS Axis : Base
#endif
  this^.Init();
  Axis::Move(a);
  a := Axis::Pos;
#endif
END_FUNCTION_BLOCK
"""

# OpenPLC build output: a function block whose body is C code inside {{ }}
C_BLOCK = """FUNCTION_BLOCK LOGGER
VAR_INPUT
    TRIG : BOOL;
    MSG : STRING;
END_VAR
VAR
    TRIG0 : BOOL;
END_VAR
IF TRIG AND NOT TRIG0 THEN
{{
    char buf[256];
    sprintf(buf, "%s", MSG.body);
    for (int i = 0; i < 3; i++) { log_msg(buf); }
    flush_log();
}}
END_IF;
TRIG0 := TRIG;
END_FUNCTION_BLOCK
"""

# A CODESYS V2.3 library reference: the library's POU names, no code and no declarations
LIBRARY_LIST = """LIBRARY
standard.lib 4.10.05 10:14:46
(* @LIBRARYSYMFILEINFO := '0' *)
NumOfPOUs: 3
CTU: 0
TOF: 0
TON: 0
NumOfGVLs: 0
END_LIBRARY
"""

# Round 2, major 2: a block whose header has other text before it on its line. Two byte-order marks (seen in
# a real file), and stray text before a non-empty first block.
TWO_BOMS = "\ufeff\ufeffFUNCTION \"Called\" : Void\nBEGIN\n\"Out\" := \"In\";\nEND_FUNCTION\n\n" \
           "FUNCTION_BLOCK \"Caller\"\nBEGIN\n\"Called\"();\nEND_FUNCTION_BLOCK\n"
TEXT_BEFORE = """x FUNCTION_BLOCK FB_First
VAR
    a : BOOL;
END_VAR
a := NOT a;
END_FUNCTION_BLOCK

FUNCTION_BLOCK FB_Second
VAR
    b : BOOL;
END_VAR
b := TRUE;
END_FUNCTION_BLOCK
"""

# ---------------------------------------------------------------- minors

# A declarations-only POU with no END_PROGRAM, as one CODESYS-based tool exports a program's variable part
DECL_ONLY = """PROGRAM PLC_PRG
VAR
	bStart AT %IX0.0: BOOL; (* start button (NO) *)
	bLamp AT %QX1.0: BOOL; (* lamp *)

	nCount: INT := 10; (* counter *)
	tBlink : TIME := T#500ms;
	TBlink: TON; (* blink timer *)
END_VAR"""


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, cwd=ROOT,
                       timeout=180)
    return p.returncode, p.stdout, p.stderr


# Siemens SCL's integer division operator, infix (the IEC function DIV(a, b) is read already)
SCL_DIV = """FUNCTION "FC_Div" : Int
VERSION : 0.1
   VAR_INPUT
      a : Int;
      b : Int;
   END_VAR
   VAR_TEMP
      y : Int;
   END_VAR

BEGIN
	y := ABS(a DIV b);
	#y := #a DIV #b;
	#FC_Div := #y MOD 3;
END_FUNCTION
"""


def cli(*argv):
    from rungstone import cli as c
    o, e = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        code = c.main(list(argv))
    return code, o.getvalue(), e.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-stread-")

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


class ReadByTheReader(Base):
    READ = [
        ("minimal.scl", SCL_MINIMAL, "FB_Minimal"),
        ("count_ones.scl", SCL_COMPOUND_REGION, "LIB_CountOnes"),
        ("messages.scl", SCL_SLICES, "FC_Messages"),
        ("plc_prg.st", ST_BARE_CALLS, "PLC_PRG"),
        ("fb_service.st", ST_STRING_CASE, "FB_Service"),
        ("fb_buffer.st", ST_TWINCAT_MORE, "FB_Buffer"),
        ("lib_edges.scl", SCL_CORPUS_FORMS, "LIB_Edges"),
        ("program0.st", ST_GENERATED, "program0"),
        ("fb_hysteresis.st", ST_DOC_HEADER, "FB_Hysteresis"),
        ("logger.scl", SCL_GOTO, "LOGGER"),
    ]

    def test_properly_written_bodies_are_read(self):
        for name, text, pou in self.READ:
            with self.subTest(name):
                pr = self.parse(self.write(name, text))
                self.assertNotIn("not_read", pr)
                r = dict((x["name"], x) for x in pr["routines"])
                self.assertTrue(r[pou].get("lines"), "the body must be analysed")
                self.assertEqual(r[pou]["language"], "SCL" if name.endswith(".scl") else "ST")

    def test_block_names_in_comments_are_not_blocks(self):
        pr = self.parse(self.write("fb_hysteresis.st", ST_DOC_HEADER))
        self.assertEqual([r["name"] for r in pr["routines"]], ["FB_Hysteresis"])

    def test_actions_after_a_blank_line_are_read(self):
        pr = self.parse(self.write("traffic.st", ST_ACTIONS))
        self.assertNotIn("not_read", pr)
        self.assertEqual([r["name"] for r in pr["routines"] if r.get("lines")], ["STANDSTILL", "BLINK"])

    def test_a_file_of_actions_is_read(self):
        pr = self.parse(self.write("actions.st", ST_ACTIONS_FILE))
        self.assertNotIn("not_read", pr)
        self.assertEqual([r["name"] for r in pr["routines"] if r.get("lines")],
                         ["TEST_CASE_1_SETUP", "TEST_CASE_1_EXEC"])

    def test_configuration_only_file_is_read(self):
        pr = self.parse(self.write("config.st", ST_CONFIG_ONLY))
        self.assertNotIn("not_read", pr)
        self.assertIn("ResetValue", [t["name"] for t in pr["tags"]])

    def test_minimal_reproduction_on_the_command_line(self):
        code, out, err = cli("parse", self.write("minimal.scl", SCL_MINIMAL), "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["coverage"]["status"], "complete")

    def test_the_reader_reads_each_form(self):
        import st_reader
        for text in ("#x += 1; #y := #x; #y.%X0 := TRUE; %QD42 := INT_TO_DWORD(#x);",
                     "REGION Some text\n a := 1;\nEND_REGION Some text\n",
                     "CLOCK;\nfb.Action;\n",
                     "CASE s OF 'a': x := 1; 'b', 'c': x := 2; END_CASE",
                     "p^ := 1; r REF= v; q S= a; q R= b;",
                     # the forms the merged PRs #34 and #38 rely on (main at ebd92de refused them): an output
                     # bound to nothing, a Logix enumerated operand written as words, a variable named Return
                     "pw(Axis := ax, Enable := bOn, Status =>, Error =>, ErrorID =>);",
                     "MAM(Ax, MAM_1, 0, 100.0, 10.0, Units per sec, 50.0, Units per sec2, Trapezoidal);",
                     "Return := Door; Exit[1] := a; b := Return; c := Continue.x;"):
            with self.subTest(text):
                known, unknown, samples = st_reader.read_statements(text)
                self.assertEqual(unknown, 0, samples)
                self.assertGreater(known, 0)

    def test_words_are_one_operand_only_inside_an_argument_list(self):
        import st_reader
        for text in ("Units per sec;", "a := Units per sec;", "f(x + Units per sec);",
                     "Exit := ;"):
            with self.subTest(text):
                self.assertEqual(st_reader.read_statements(text)[1], 1)

    def test_words_are_one_operand_only_in_the_logix_form(self):
        # Review of PR #44: the word rule took any run of words as one Logix operand, in every dialect. Prose,
        # typos and the SCL operator DIV (ABS(a DIV b)) were read as literals. Only the Logix unit operands are.
        import st_reader
        for text in ("start(pump number one); open(the main inlet valve);", "f(a b c, d);", "f(a DIV b c);",
                     "f(Units per hour);", "f(Units per sec MOD);"):
            with self.subTest(text):
                known, unknown, _ = st_reader.read_statements(text)
                self.assertEqual(unknown, known + unknown, text)
        for words in ("Units per sec", "Units per sec2", "Units per sec3", "units PER SEC"):
            with self.subTest(words):
                body = st_reader.parse_st("MAM(Ax, MAM_1, 0, 10.0, 5.0, %s, 1.0);" % words)
                self.assertIn(("pos", ("enumlit", words)), body[0][3])

    def test_div_is_the_integer_division_operator(self):
        import st_reader
        for text in ("y := ABS(a DIV b);", "y := a DIV b;", "#y := #a DIV #b + 1;", "y := a div (b MOD 3);",
                     "y := DIV(a, b);"):
            with self.subTest(text):
                self.assertEqual(st_reader.read_statements(text)[1], 0, text)
        body = st_reader.parse_st("y := ABS(a DIV b);")
        self.assertEqual(body[0][3][2][0][1], ("bin", "DIV", ("var", [("n", "a")], 0), ("var", [("n", "b")], 0)))
        self.assertEqual(st_reader.parse_st("y := a DIV b * c;")[0][3][0:2], ("bin", "*"))

    def test_the_simulator_runs_div_as_integer_division(self):
        import simulate as sim
        s = sim.Sim.__new__(sim.Sim)
        s.where, s.scope, s.store = None, None, {}
        for text, want in (("7 DIV 2", 3), ("-7 DIV 2", -3), ("7 MOD 2", 1)):
            with self.subTest(text):
                self.assertEqual(s.evaluate(sim.parse_expr(text, logix=False)), want)
        with self.assertRaises(sim.NotRun):
            s.evaluate(sim.parse_expr("7 DIV 0", logix=False))

    def test_scl_with_div_is_read_and_div_is_not_a_tag(self):
        p = self.write("fc_div.scl", SCL_DIV)
        pr = self.parse(p)
        self.assertNotIn("not_read", pr)
        code, out, err = cli("deps", "--plc", p, "--json")
        self.assertNotIn('"DIV"', out)

    def test_an_output_bound_to_nothing_writes_nothing(self):
        import st_reader
        body = st_reader.parse_st("pw(Axis := ax, Error =>, ErrorID => nErr);")
        outs = [a for a in body[0][3] if a[0] == "out"]
        self.assertEqual([(a[1], a[2] is None) for a in outs], [("error", True), ("errorid", False)])

    def test_the_simulator_says_not_run_for_forms_it_does_not_model(self):
        import simulate as sim
        for text, word in (("#y.%X0 := TRUE;", "slice"), ("%QD42 := 1;", "absolute"),
                           ("p^ := 1;", "pointer"), ("q S= a;", "S=")):
            with self.subTest(text):
                body = sim.parse_st(text)
                s = sim.Sim.__new__(sim.Sim)
                s.where, s.scope, s.store = None, None, {}
                with self.assertRaises(sim.NotRun) as e:
                    s.exec_stmts(body)
                self.assertIn(word, e.exception.reason)


class StillRefused(Base):
    REFUSED = [
        ("u_tools.st", UNIT_DIALECT, "U_Tools"),
        ("fb_class.st", CLASS_DIALECT, "FB_Class"),
        ("logger.st", C_BLOCK, "LOGGER"),
    ]

    def test_stl_in_an_st_file_is_read_as_stl_never_as_st(self):
        pr = self.parse(self.write("fc_copy.st", STL_IN_ST))
        self.assertEqual(pr["format"], "siemens-stl")
        self.assertEqual([(r["name"], r["language"]) for r in pr["routines"]], [("FC_Copy", "STL")])
        self.assertFalse(any(r.get("lines") for r in pr["routines"]), "STL must never be analysed as ST lines")

    def test_other_languages_in_st_files_are_not_read(self):
        for name, text, pou in self.REFUSED:
            with self.subTest(name):
                pr = self.parse(self.write(name, text))
                self.assertIn(pou if pr.get("routines") else name, [x["item"] for x in pr["not_read"]])
                read = sorted(set(r["name"] for r in pr.get("routines", []) if r.get("lines")))
                # the unit's IMPLEMENTATION holds a real ST function, which is read: that file is partial
                self.assertEqual(read, ["ADD_ONE"] if name == "u_tools.st" else [],
                                 "no body of another language may be analysed")


STL_TWO_BOMS = "\ufeff\ufeffFUNCTION \"Called\" : VOID\nBEGIN\nNETWORK\nTITLE =\n      A     \"In\";\n" \
               "      =     \"Out\";\nEND_FUNCTION\n\nFUNCTION_BLOCK \"Caller\"\nBEGIN\nNETWORK\nTITLE =\n" \
               "      CALL  \"Called\";\nEND_FUNCTION_BLOCK\n"
STL_TEXT_BEFORE = STL_TWO_BOMS.replace("\ufeff\ufeff", "x ")


class DroppedBlocks(Base):
    def test_stl_blocks_are_not_dropped_silently(self):
        p = os.path.join(self.tmp, "main.awl")
        with open(p, "w", encoding="utf-8") as f:
            f.write(STL_TWO_BOMS)
        pr = self.parse(p)
        self.assertEqual(sorted(r["name"] for r in pr["routines"]), ["Called", "Caller"])
        self.assertNotIn("not_read", pr)
        pr = self.parse(self.write("text.awl", STL_TEXT_BEFORE))
        self.assertEqual([r["name"] for r in pr["routines"]], ["Caller"])
        self.assertIn("no header", pr["not_read"][0]["reason"])

    def test_byte_order_marks_do_not_hide_a_block(self):
        for name in ("main.scl", "main.st"):
            with self.subTest(name):
                p = os.path.join(self.tmp, name)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(TWO_BOMS)
                pr = self.parse(p)
                self.assertEqual(sorted(r["name"] for r in pr["routines"]), ["Called", "Caller"])
                self.assertNotIn("not_read", pr)

    def test_a_block_whose_header_is_not_found_is_not_read(self):
        for name in ("blocks.st", "blocks.scl"):
            with self.subTest(name):
                pr = self.parse(self.write(name, TEXT_BEFORE))
                self.assertIn("FB_Second", [r["name"] for r in pr["routines"]])
                self.assertTrue(pr.get("not_read"), "a dropped block must never read as complete")
                self.assertIn("no header", pr["not_read"][0]["reason"])
        code, out, err = cli("parse", self.write("blocks.st", TEXT_BEFORE), "--json")
        self.assertEqual(json.loads(out)["coverage"]["status"], "partial")
        self.assertEqual(code, 1)


class Minors(Base):
    def test_declarations_only_file_reads_its_tags(self):
        pr = self.parse(self.write("PLC_PRG.st", DECL_ONLY))
        self.assertEqual(pr["format"], "iec-st")
        self.assertNotIn("not_read", pr)
        names = sorted(t["name"] for t in pr.get("tags", [])) + sorted(
            m["name"] for r in pr.get("routines", []) for s in r.get("interface", []) for m in s["members"])
        self.assertIn("bStart", names)
        self.assertIn("nCount", names)

    def test_globals_after_a_type_are_read(self):
        pr = self.parse(self.write("u_tools.st", UNIT_DIALECT))
        self.assertIn("Pi", [t["name"] for t in pr["tags"]])
        self.assertIn("POINT", [t["name"] for t in pr["data_types"]])

    def test_library_reference_is_not_called_a_mnemonic_list(self):
        pr = self.parse(self.write("STANDARD.LIB.EXP", LIBRARY_LIST))
        self.assertEqual(pr["format"], "codesys-library-list")
        self.assertNotIn("mnemonic", pr["not_read"][0]["reason"])
        self.assertIn("experimental", pr["not_read"][0]["reason"])

    def test_wording_when_files_were_read_but_every_body_was_refused(self):
        d = os.path.join(self.tmp, "refused")
        os.makedirs(d)
        self.write("refused/fb_class.st", CLASS_DIALECT)
        self.write("refused/logger.st", C_BLOCK)
        code, out, err = cli("check", d)
        self.assertEqual(code, 3)
        self.assertIn("Nothing was analysed", out)
        self.assertNotIn("0 of the 2 input file(s) could not be read", out)
        self.assertIn("2 input file(s) were read, but no block in them could be read", out)
        self.assertNotIn("no input given could be read", err)

    def test_logic_trace_has_coverage(self):
        p = self.write("logger.st", C_BLOCK)
        code, out, err = run(os.path.join(OPS, "logic_trace.py"), "--plc", p, "--tag", "TRIG0")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["coverage"]["status"], "none")

    def test_logic_trace_on_a_folder(self):
        self.write("plc/fb_service.st", ST_STRING_CASE)
        code, out, err = run(os.path.join(OPS, "logic_trace.py"), "--plc", os.path.join(self.tmp, "plc"),
                             "--tag", "nState")
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual(res["coverage"]["status"], "complete")
        self.assertTrue(res["traces"][0]["writers"])

    def test_docs_say_gates_use_the_command_line(self):
        for rel in ("docs/no-ai-mode.md", "README.md", os.path.join("skills", "rungstone-plc", "SKILL.md")):
            with self.subTest(rel):
                with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("pass or fail gate", text)
                self.assertIn("python3 -m rungstone", text)


if __name__ == "__main__":
    unittest.main()
