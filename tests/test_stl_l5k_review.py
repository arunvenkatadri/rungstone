"""Fixes from the review of PR #35 at f2a3cba: each test fails on that revision.

L5K files here reproduce the patterns the reviewer found in real exports (an empty CHILD_PROGRAMS block in every
program of a v24+ file, several programs, GuardLogix catalog numbers, a v12 task rate) in files written for
Rungstone; no third-party file is copied.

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
GUARD = os.path.join(FIX, "l5k", "Guard_Cell.L5K")
sys.path.insert(0, ROOT)


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", os.path.join(PLC, script)] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=180)
    return p.returncode, p.stdout, p.stderr


def parse(path):
    code, out, err = run("parse_project.py", path)
    assert code == 0, err
    return json.loads(out)


def cli(*argv):
    from rungstone import cli as c
    o, e = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        code = c.main(list(argv))
    return code, o.getvalue(), e.getvalue()


# A v24+-style project: two programs, each with TAG, routines and an empty CHILD_PROGRAMS block.
V24 = """IE_VER := 2.24;

CONTROLLER Line4 (ProcessorType := "1756-L83E",
                  Major := 33)
	TAG
		Start_PB : BOOL := 0;
		Motor : BOOL := 0;
	END_TAG

	PROGRAM MainProgram (Class := Standard,
	                     MainRoutineName := MainRoutine,
	                     Disabled := No)
		TAG
			Step : DINT := 0;
		END_TAG

		ROUTINE MainRoutine
			N: XIC(Start_PB)OTE(Motor);
			N: JSR(Sequence,0);
		END_ROUTINE

		ST_ROUTINE Sequence
			'IF Step = 0 THEN
			'    Step := 10;
			'END_IF;
		END_ST_ROUTINE

		CHILD_PROGRAMS
		END_CHILD_PROGRAMS

	END_PROGRAM

	PROGRAM ControlProgram (Class := Standard,
	                        MainRoutineName := Control)
		CHILD_PROGRAMS
		END_CHILD_PROGRAMS

		ROUTINE Control
			N: XIC(Motor)OTE(Lamp);
		END_ROUTINE

		ROUTINE Alarms
			N: XIO(Motor)OTE(Alarm);
		END_ROUTINE

	END_PROGRAM

	TASK MainTask (Type := CONTINUOUS)
		MainProgram;
		ControlProgram;
	END_TASK
END_CONTROLLER
"""


class L5kStructureTests(unittest.TestCase):
    """B1: CHILD_PROGRAMS and the completeness check."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="rungstone-l5k-")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, name, text):
        p = os.path.join(self.d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_every_program_and_routine_after_child_programs_is_read(self):
        pr = parse(self.write("line4.L5K", V24))["projects"][0]
        self.assertEqual(pr["format"], "rockwell-l5k")
        self.assertEqual(sorted(r["id"] for r in pr["routines"]),
                         ["ControlProgram/Alarms", "ControlProgram/Control", "MainProgram/MainRoutine",
                          "MainProgram/Sequence"])
        self.assertNotIn("not_read", pr)

    def test_single_program_with_child_programs(self):
        one = V24[:V24.index("\tPROGRAM ControlProgram")] + "END_CONTROLLER\n"
        pr = parse(self.write("one.L5K", one))["projects"][0]
        self.assertEqual(pr["format"], "rockwell-l5k")
        self.assertEqual(len(pr["routines"]), 2)

    def test_child_programs_with_content_is_not_read_silently(self):
        nested = V24.replace("\t\tCHILD_PROGRAMS\n\t\tEND_CHILD_PROGRAMS\n\n\tEND_PROGRAM\n\n\tPROGRAM Control",
                             "\t\tCHILD_PROGRAMS\n\t\t\tPROGRAM Sub (MainRoutineName := S)\n\t\t\t\tROUTINE S\n"
                             "\t\t\t\t\tN: XIC(a)OTE(b);\n\t\t\t\tEND_ROUTINE\n\t\t\tEND_PROGRAM\n"
                             "\t\tEND_CHILD_PROGRAMS\n\n\tEND_PROGRAM\n\n\tPROGRAM Control", 1)
        self.assertNotEqual(nested, V24)
        pr = parse(self.write("nested.L5K", nested))["projects"][0]
        # never a partial model as if it were whole: the file is not read, and the shortfall is named
        self.assertEqual(pr["format"], "rockwell-l5k-unread")
        self.assertEqual(pr.get("routines", []), [])
        self.assertIn("declares", pr["not_read"][0]["reason"])

    def test_unknown_component_does_not_swallow_the_next_one(self):
        odd = V24.replace("\t\tCHILD_PROGRAMS\n\t\tEND_CHILD_PROGRAMS\n\n\tEND_PROGRAM\n\n\tPROGRAM Control",
                          "\t\tSOMETHING_NEW\n\t\tEND_SOMETHING_NEW\n\n\tEND_PROGRAM\n\n\tPROGRAM Control", 1)
        pr = parse(self.write("odd.L5K", odd))["projects"][0]
        self.assertEqual(len([r for r in pr["routines"] if r.get("rungs") or r.get("lines")]), 4)
        self.assertEqual([x["item"] for x in pr["not_read"]], ["MainProgram/SOMETHING_NEW"])


class GuardLogixTests(unittest.TestCase):
    """M2: safety controllers by every documented family, safety markings, and unknown controller types."""

    def setUp(self):
        with open(GUARD, encoding="utf-8") as f:
            self.text = f.read()
        self.d = tempfile.mkdtemp(prefix="rungstone-gl-")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def excluded(self, text):
        p = os.path.join(self.d, "g.L5K")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        out = parse(p)
        pr = out["projects"][0]
        return [e["name"] for e in out["excluded_safety"]], pr.get("routines", [])

    def test_safety_catalog_numbers(self):
        for ptype in ("1756-L73SXT", "1768-L43S", "1768-L45S", "1756-L61S", "1756-L7SP", "1756-L83ES",
                      "5069-L320ERS2", "1769-L36ERMS"):
            with self.subTest(ptype):
                ex, routines = self.excluded(self.text.replace("1756-L61S", ptype))
                self.assertEqual(ex, ["Cell", "Controller tags"])
                self.assertEqual(routines, [])

    def test_unknown_or_missing_controller_type_without_safety_marking_is_read(self):
        # Round 2 major 3: RM014E documents how safety is marked in L5K (Class := Safety on programs p.196,
        # tasks p.313, safety tags p.171, AOIs p.121; SafetySignature, SafetyLocked, SafetyTagMap p.61). A type
        # this reader does not know, with none of those in the file and no S in its suffix, is standard, and
        # the output says the type was not recognised.
        for label, text in (("1769-L24ER-QB1B", self.text.replace("1756-L61S", "1769-L24ER-QB1B")),
                            ("Emulate 5570", self.text.replace("1756-L61S", '"Emulate 5570"')),
                            ("1789-L60", self.text.replace("1756-L61S", "1789-L60")),
                            ("missing", self.text.replace("ProcessorType := 1756-L61S,\n", ""))):
            with self.subTest(label):
                p = os.path.join(self.d, "g.L5K")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
                out = parse(p)
                self.assertEqual(out["excluded_safety"], [])
                pr = out["projects"][0]
                self.assertEqual(len(pr["routines"]), 1)
                self.assertTrue(any("not recognised" in w for w in pr["warnings"]), pr["warnings"])

    def test_unknown_controller_type_with_a_safety_marking_is_excluded(self):
        for mark_from, mark_to in (("PROGRAM Cell (Main := Main)", "PROGRAM Cell (Main := Main, Class := Safety)"),
                                   ("ProcessorType := 1756-L61S,", "ProcessorType := 1756-L61S,\n\tSafetyTagMap := \"\",")):
            with self.subTest(mark_to):
                text = self.text.replace(mark_from, mark_to).replace("1756-L61S", "1789-L60")
                ex, routines = self.excluded(text)
                self.assertEqual(ex, ["Cell", "Controller tags"])
                self.assertEqual(routines, [])

    def test_an_s_in_an_unknown_type_suffix_is_safety(self):
        ex, routines = self.excluded(self.text.replace("1756-L61S", "1769-L30ERMS-X"))
        self.assertEqual(ex, ["Cell", "Controller tags"])

    def test_safety_marking_in_the_file(self):
        text = self.text.replace("1756-L61S", "1756-L73").replace("PROGRAM Cell (Main := Main)",
                                                                    "PROGRAM Cell (Main := Main, Class := Safety)")
        ex, routines = self.excluded(text)
        self.assertEqual(ex, ["Cell", "Controller tags"])

    def test_standard_controllers_still_read(self):
        for ptype in ("1756-L73", "1756-L73XT", "1769-L33ER", "1756-L83E", "5069-L320ER"):
            with self.subTest(ptype):
                ex, routines = self.excluded(self.text.replace("1756-L61S", ptype))
                self.assertEqual(ex, [])
                self.assertEqual(len(routines), 1)


class RateAndExperimentalTests(unittest.TestCase):
    """M3: the task rate is kept as written for every version; the L5K output says what the reader was checked against."""

    def test_rate_kept_as_written(self):
        with tempfile.TemporaryDirectory() as d:
            for ver, rate in (("2.3", "10.000"), ("2.6", "10000")):
                p = os.path.join(d, "t%s.L5K" % ver)
                with open(p, "w", encoding="utf-8") as f:
                    f.write("IE_VER := %s;\nCONTROLLER C (ProcessorType := 1756-L61)\nPROGRAM P (Main := R)\n"
                            "ROUTINE R\nN: XIC(a)OTE(b);\nEND_ROUTINE\nEND_PROGRAM\nTASK T (Type := PERIODIC, "
                            "Rate := %s, Watchdog := 500.000)\nP;\nEND_TASK\nEND_CONTROLLER\n" % (ver, rate))
                pr = parse(p)["projects"][0]
                self.assertEqual(pr["tasks"][0].get("rate_raw"), rate)
                self.assertNotIn("rate_ms", pr["tasks"][0])
                self.assertTrue(any("unit" in w and "not confirmed" in w and "p.313" in w and "p.315" in w
                                    for w in pr["warnings"]), pr["warnings"])

    def test_l5k_output_names_the_manual_and_the_real_file_check(self):
        """Round 2: the format was checked against 1756-RM014E and two real exports; the blanket label is gone."""
        pr = parse(os.path.join(FIX, "l5k", "Fill_Station.L5K"))["projects"][0]
        note = pr["warnings"][0]
        self.assertIn("1756-RM014E", note)
        self.assertIn("real", note)
        self.assertNotIn("xperimental", " ".join(pr["warnings"]))


STL_DBS = """FUNCTION FC 5 : VOID
BEGIN
NETWORK
TITLE = read a bit of DB10
      OPN   DB    10;
      A     DBX    0.0;
      =     M      1.0;
NETWORK
TITLE = write the same address in DB20
      OPN   DB    20;
      A     M      1.0;
      =     DBX    0.0;
NETWORK
TITLE = a DB that is not known from the file
      OPN   DB [#ParmDB];
      L     0;
      T     DBB    0;
NETWORK
TITLE = status word
      A     OV;
      O     OS;
      AN    BR;
      A     ==0;
      =     M      2.0;
END_FUNCTION
"""


class StlTests(unittest.TestCase):
    """M1 (DB register), M4 (check on STL), m1 (status bits), m2 and m3 (review and diff)."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="rungstone-stl-")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, name, text, sub=None):
        d = os.path.join(self.d, sub) if sub else self.d
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def nets(self):
        pr = parse(self.write("dbs.awl", STL_DBS))["projects"][0]
        return pr, pr["routines"][0]["networks"]

    def test_db_accesses_carry_their_db(self):
        pr, nets = self.nets()
        refs = [[(r["tag"], r["access"]) for r in n.get("refs", [])] for n in nets]
        self.assertIn(("%DB10.DBX0.0", "read"), refs[0])
        self.assertIn(("%DB20.DBX0.0", "write"), refs[1])
        self.assertFalse(any(t.startswith("%DBX") or t.startswith("%DBB") for n in refs for t, _ in n))
        # the DB is not known: no reference, a warning instead
        self.assertFalse(any("DBB" in t for t, _ in refs[2]))
        self.assertTrue(any("DBB 0" in w and "not known" in w for w in pr["warnings"]), pr["warnings"])

    def test_fully_qualified_access_leaves_the_open_db_not_determined(self):
        # Round 2 blocker: OPN DB 20; L DB11.DBD 0; T DBD 4 was reported as a write to DB20.DBD4. The STL
        # reference (A5E41492943-AA, 04/2017) documents OPN (5.2, p.72) but not what a fully qualified access
        # does to the DB register, so after one the open DB is not determined: a warning, never a wrong DB.
        for qualified in ("DB11.DBD 0", '"DB_Motor".Speed'):
            with self.subTest(qualified):
                src = ('FUNCTION FC 5 : VOID\nBEGIN\nNETWORK\nTITLE =\n      OPN   DB 20;\n'
                       '      L     %s;\n      T     DBD 4;\nEND_FUNCTION\n' % qualified)
                pr = parse(self.write("fc5.awl", src))["projects"][0]
                refs = [(r["tag"], r["access"]) for r in pr["routines"][0]["networks"][0].get("refs", [])]
                self.assertFalse(any("DB20.DBD4" in t for t, _ in refs), refs)
                self.assertTrue(any("DBD 4" in w and "not determined" in w for w in pr["warnings"]),
                                pr["warnings"])

    def test_cdb_swaps_the_shared_and_instance_db(self):
        # Round 3 blocker: a bare CDB returned before its branch, so OPN DB 32; OPN DI 5; CDB; T DBW 2 was a write
        # to DB32.DBW2. CDB "swaps the data block registers" (A5E41492943-AA, 5.3 p.73): the shared DB is DB5.
        src = ('FUNCTION FC 5 : VOID\nBEGIN\nNETWORK\nTITLE =\n      OPN   DB 32;\n      OPN   DI 5;\n'
               '      CDB   ;\n      T     DBW 2;\nNETWORK\nTITLE =\n      T     DBW 8;\n      CDB   ;\n'
               '      T     DBW 6;\nEND_FUNCTION\n')
        pr = parse(self.write("fc5.awl", src))["projects"][0]
        nets = pr["routines"][0]["networks"]
        refs = [(r["tag"], r["access"]) for n in nets for r in n.get("refs", []) if r["access"] == "write"]
        self.assertEqual(refs, [("%DB5.DBW2", "write"), ("%DB5.DBW8", "write"), ("%DB32.DBW6", "write")])

    def test_cdb_with_an_unknown_instance_db_leaves_the_db_not_determined(self):
        src = ('FUNCTION FC 5 : VOID\nBEGIN\nNETWORK\nTITLE =\n      OPN   DB 32;\n      CDB   ;\n'
               '      T     DBW 2;\nEND_FUNCTION\n')
        pr = parse(self.write("fc5.awl", src))["projects"][0]
        refs = [r["tag"] for r in pr["routines"][0]["networks"][0].get("refs", [])]
        self.assertFalse(any("DBW2" in t for t in refs), refs)
        self.assertTrue(any("DBW 2" in w and "not determined" in w for w in pr["warnings"]), pr["warnings"])

    def test_status_word_bits_are_not_tags(self):
        pr, nets = self.nets()
        tags = [r["tag"] for r in nets[3].get("refs", [])]
        self.assertEqual(tags, ["%M2.0"])

    def test_check_says_it_does_not_run_on_stl(self):
        p = self.write("dbs.awl", STL_DBS)
        code, out, err = cli("check", p, "--fail-on", "none")
        self.assertEqual(code, 3)
        head = out.split("| # |")[0]
        self.assertIn("check does not run on STEP 7 STL", head)
        self.assertNotIn("0 high, 0 medium, 0 low", out)

    def test_diff_is_per_statement_and_review_asks(self):
        old = self.write("Motor.awl", STL_DBS, "old")
        new = self.write("Motor.awl", STL_DBS.replace("      A     M      1.0;\n      =     DBX",
                                                      "      AN    M      1.0;\n      =     DBX"), "new")
        o = os.path.join(self.d, "d.json")
        code, out, err = run("diff_exports.py", old, new, "-o", o)
        self.assertEqual(code, 0, err)
        res = json.load(open(o))
        hunks = res["routines"]["changed"][0]["hunks"]
        texts = [x["text"] for h in hunks for x in (h.get("old") or []) + (h.get("new") or [])]
        self.assertIn("A M 1.0;", texts)
        self.assertIn("AN M 1.0;", texts)
        self.assertFalse(any("\n" in t for t in texts))
        r = os.path.join(self.d, "r.json")
        code, out, err = run("review_change.py", old, new, "-o", r)
        self.assertEqual(code, 0, err)
        qs = json.load(open(r))["questions"]
        self.assertTrue(qs, "an STL change must reach a person")
        self.assertTrue(any("FC5" in q["question"] and "statement by statement" in q["question"] for q in qs), qs)

    def test_lockin_names_step7_classic(self):
        p = self.write("dbs.awl", STL_DBS)
        code, out, err = run("portability.py", p, "--md", os.path.join(self.d, "p.md"), "-o", os.path.join(self.d, "p.json"))
        with open(os.path.join(self.d, "p.md"), encoding="utf-8") as f:
            md = f.read()
        self.assertNotIn("TIA Portal sources are not scored", md)
        self.assertIn("STEP 7", md)


MANUAL_MINORS = """IE_VER := 2.26;
CONTROLLER Cell (ProcessorType := "1756-L71", Major := 33)
REMARK, a record that starts with REMARK and a comma is a comment (RM014E p.50)
\tMODULE $NoName (Parent := "Local", CatalogNumber := "1769-IQ16/A", Slot := 2)
\tEND_MODULE
\tTAG
\t\tKonst : DINT (Constant := Yes) := 5;
\t\tTwoLines : BOOL (Description := "first$Nsecond$Lthird") := 0;
\t\tRun : BOOL (ExternalAccess := Read/Write) := 0;
\t\tSpeed : DINT (Description := "speed") := 0;
\t\tFast OF Speed : DINT (ExternalAccess := Read Only);
\t\tPlain OF Run (ExternalAccess := None);
\t\tDiverter OF Local:4:O.Data.5 (RADIX := Decimal);
\t\tSomething odd here;
\tEND_TAG
\tPROGRAM Live (Main := "R", UseAsFolder := 0)
REMARK, inside a program
\t\tROUTINE R
\t\t\tN: XIC(Run)OTE(Fast);
\t\tEND_ROUTINE
\tEND_PROGRAM
\tPROGRAM Folder (Main := "R2", UseAsFolder := 1)
\t\tTAG
\t\t\tLocal1 : BOOL := 0;
\t\tEND_TAG
\t\tROUTINE R2
\t\t\tN: XIC(Run)OTE(Plain);
\t\tEND_ROUTINE
\tEND_PROGRAM
\tTASK T (Type := CONTINUOUS, Rate := 10, Priority := 10)
\t\tLive;
\tEND_TASK
END_CONTROLLER
"""

FOLDER_L5X = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.00" TargetName="Cell" TargetType="Controller">
<Controller Use="Target" Name="Cell" ProcessorType="1756-L71">
<Tags><Tag Name="Run" TagType="Base" DataType="BOOL"/><Tag Name="Out" TagType="Base" DataType="BOOL"/></Tags>
<Programs>
<Program Name="Folder" MainRoutineName="R2" UseAsFolder="true"><Routines>
<Routine Name="R2" Type="RLL"><RLLContent><Rung Number="0" Type="N"><Text><![CDATA[XIC(Run)OTE(Out);]]></Text></Rung></RLLContent></Routine>
</Routines></Program>
</Programs>
</Controller>
</RSLogix5000Content>
"""


class ManualMinorTests(unittest.TestCase):
    """PR #35 round 2 minors, each checked against Rockwell 1756-RM014E (page numbers in the names)."""

    def parsed(self, text, name="m.L5K"):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            return parse(p)["projects"][0]

    def test_remark_record_is_a_comment_p50(self):
        pr = self.parsed(MANUAL_MINORS)
        self.assertEqual(pr["format"], "rockwell-l5k", pr.get("not_read"))
        self.assertIn("Live/R", [r["id"] for r in pr["routines"]])

    def test_typed_alias_is_read_p124(self):
        pr = self.parsed(MANUAL_MINORS)
        tags = {t["name"]: t for t in pr["tags"]}
        self.assertEqual(tags["Fast"].get("tag_type"), "Alias")
        self.assertEqual(tags["Fast"].get("alias_for"), "Speed")
        self.assertEqual(tags["Fast"].get("external_access"), "Read Only")
        self.assertEqual(tags["Diverter"].get("alias_for"), "Local:4:O.Data.5")

    def test_a_tag_statement_the_reader_cannot_match_is_listed_as_not_read(self):
        pr = self.parsed(MANUAL_MINORS)
        items = [n["item"] for n in pr.get("not_read") or []]
        self.assertTrue(any("Something odd here" in i for i in items), pr.get("not_read"))

    def test_external_access_kept_when_written_never_invented_p129(self):
        pr = self.parsed(MANUAL_MINORS)
        tags = {t["name"]: t for t in pr["tags"]}
        self.assertEqual(tags["Run"].get("external_access"), "Read/Write")
        self.assertEqual(tags["Plain"].get("external_access"), "None")
        self.assertIsNone(tags["Speed"].get("external_access"))

    def test_constant_yes_is_a_constant_p129(self):
        pr = self.parsed(MANUAL_MINORS)
        self.assertIs({t["name"]: t for t in pr["tags"]}["Konst"].get("constant"), True)

    def test_a_description_line_break_is_lf_as_in_the_l5x_model_p41(self):
        """$N is carriage return and line feed (p.41); an .L5X description reaches the model with LF only, because
        XML parsing turns CR LF into LF, so the L5K model does the same."""
        pr = self.parsed(MANUAL_MINORS)
        self.assertEqual({t["name"]: t for t in pr["tags"]}["TwoLines"].get("description"), "first\nsecond\nthird")

    def test_a_continuous_task_has_no_rate_p313(self):
        pr = self.parsed(MANUAL_MINORS)
        self.assertNotIn("rate_raw", pr["tasks"][0])
        self.assertFalse([w for w in pr["warnings"] if "Rate :=" in w], pr["warnings"])

    def test_an_unnamed_module_has_no_name(self):
        """Real exports write $NoName where the .L5X twin has no Name (not in RM014E; seen in a real export and its .L5X twin)."""
        pr = self.parsed(MANUAL_MINORS)
        mods = [m for m in pr.get("io_modules", []) if m.get("catalog") == "1769-IQ16/A"]
        self.assertEqual(len(mods), 1)
        self.assertNotIn("name", mods[0])

    def test_st_routine_lines_keep_their_text_and_count(self):
        """Round 3 major: the quote that starts each ST_ROUTINE line (p.285) was taken as a string delimiter by the
        comment stripper, so '(*' in one line dropped the next lines and comments vanished on alternate lines."""
        text = MANUAL_MINORS.replace('''\t\tROUTINE R
\t\t\tN: XIC(Run)OTE(Fast);
\t\tEND_ROUTINE''', '''\t\tROUTINE R
\t\t\tN: XIC(Run)OTE(Fast);
\t\tEND_ROUTINE
\t\tST_ROUTINE S
\t\t\t's := '(*';
\t\t\t'a := 1; (* first *)
\t\t\t'b := 2;
\t\t\t'c := 3; (* second
\t\t\t'   still the comment *)
\t\t\t'd := 4;
\t\tEND_ST_ROUTINE
REMARK, after an ST routine with an odd number of lines''')
        pr = self.parsed(text)
        self.assertEqual(pr["format"], "rockwell-l5k", pr.get("not_read"))
        st = [r for r in pr["routines"] if r["id"] == "Live/S"][0]
        self.assertEqual([l["text"] for l in st["lines"]],
                         ["s := '(*';", "a := 1; (* first *)", "b := 2;", "c := 3; (* second",
                          "   still the comment *)", "d := 4;"])

    def test_use_as_folder_program_is_not_analysed_as_live_p197(self):
        for text, name in ((MANUAL_MINORS, "m.L5K"), (FOLDER_L5X, "m.L5X")):
            with self.subTest(name):
                pr = self.parsed(text, name)
                ids = [r["id"] for r in pr.get("routines", [])]
                self.assertNotIn("Folder/R2", ids)
                nr = [n for n in pr.get("not_read") or [] if n["item"] == "Folder/R2"]
                self.assertTrue(nr and "folder" in nr[0]["reason"].lower(), pr.get("not_read"))
                if name.endswith("L5K"):
                    self.assertIn("Local1", [t["name"] for t in pr["tags"]])


if __name__ == "__main__":
    unittest.main()
