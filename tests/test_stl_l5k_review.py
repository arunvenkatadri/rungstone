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
                self.assertEqual(ex, ["Cell"])
                self.assertEqual(routines, [])

    def test_unknown_or_missing_controller_type_is_treated_as_safety(self):
        for text in (self.text.replace("1756-L61S", "Emulate"),
                     self.text.replace("ProcessorType := 1756-L61S,\n", "")):
            ex, routines = self.excluded(text)
            self.assertEqual(ex, ["Cell"])
            self.assertEqual(routines, [])

    def test_safety_marking_in_the_file(self):
        text = self.text.replace("1756-L61S", "1756-L73").replace("PROGRAM Cell (Main := Main)",
                                                                    "PROGRAM Cell (Main := Main, Class := Safety)")
        ex, routines = self.excluded(text)
        self.assertEqual(ex, ["Cell"])

    def test_standard_controllers_still_read(self):
        for ptype in ("1756-L73", "1756-L73XT", "1769-L33ER", "1756-L83E", "5069-L320ER"):
            with self.subTest(ptype):
                ex, routines = self.excluded(self.text.replace("1756-L61S", ptype))
                self.assertEqual(ex, [])
                self.assertEqual(len(routines), 1)


class RateAndExperimentalTests(unittest.TestCase):
    """M3: the task rate is kept as written for every version; the L5K reader says it is experimental."""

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
                self.assertTrue(any("unit" in w and "not confirmed" in w for w in pr["warnings"]))

    def test_l5k_output_says_experimental(self):
        pr = parse(os.path.join(FIX, "l5k", "Fill_Station.L5K"))["projects"][0]
        self.assertTrue(any("experimental" in w.lower() and "not confirmed" in w for w in pr["warnings"]),
                        pr["warnings"])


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


if __name__ == "__main__":
    unittest.main()
