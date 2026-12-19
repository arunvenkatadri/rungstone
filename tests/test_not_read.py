"""Files and bodies that no reader understands are reported as not read, never analysed as another language.

Reproduces the misreads found on main at a66a90f: a STEP 7 STL source (.awl) was parsed as SCL, a Rockwell .L5K
as IEC Structured Text, IEC Instruction List bodies as ST, and an instruction/mnemonic list as Rockwell ladder.
STL source and L5K now have their own readers (tests/test_stl_l5k.py); here they must never come out as SCL or
ST. The fixtures are written for Rungstone.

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
OPS = os.path.join(ROOT, "skills", "rungstone-ops", "scripts")
FIX = os.path.join(ROOT, "fixtures", "plc")
NR = os.path.join(FIX, "not_read")
AWL = os.path.join(FIX, "stl", "Conveyor_STL.awl")
L5K = os.path.join(FIX, "l5k", "Packer.L5K")       # read, except its AOI and its FBD routine
IL_ST = os.path.join(NR, "Dosing_IL.st")
IL_XML = os.path.join(NR, "Dosing_IL_PLCopen.xml")
MNEMONIC = os.path.join(NR, "Press_mnemonics.txt")
sys.path.insert(0, ROOT)


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, cwd=ROOT,
                       timeout=120)
    return p.returncode, p.stdout, p.stderr


def parse(*paths):
    code, out, err = run(os.path.join(PLC, "parse_project.py"), *paths)
    assert code == 0, err
    return json.loads(out)


def project(path):
    return parse(path)["projects"][0]


class MisreadTests(unittest.TestCase):
    """What each format used to be read as, and what it is now."""

    def assert_not_read(self, pr, fmt, words):
        self.assertEqual(pr["format"], fmt)
        self.assertEqual(pr.get("routines", []), [], "nothing in a file that is not read may be analysed")
        self.assertEqual(pr.get("tags", []), [])
        self.assertEqual(len(pr["not_read"]), 1)
        self.assertEqual(pr["not_read"][0]["item"], os.path.basename(pr["file"]))
        for w in words:
            self.assertIn(w, pr["not_read"][0]["reason"])

    def test_stl_source_is_not_read_as_scl(self):
        # was: format siemens-scl, routine FC "language": "SCL" with the STL statements as SCL lines
        pr = project(AWL)
        self.assertEqual(pr["format"], "siemens-stl")
        self.assertNotIn('"SCL"', json.dumps(pr))
        for r in pr["routines"]:
            self.assertEqual(r["language"], "STL")
            self.assertNotIn("lines", r)
            self.assertTrue(r["networks"])

    def test_l5k_is_not_read_as_st(self):
        # was: format iec-st, PROGRAM MainProgram read as a Structured Text program
        pr = project(L5K)
        self.assertEqual(pr["format"], "rockwell-l5k")
        r = dict((x["name"], x) for x in pr["routines"])
        self.assertEqual(r["Count_Products"]["language"], "RLL")
        self.assertNotIn("Packing", r)            # the program is not a routine
        self.assertEqual(r["Speed_Calc"]["language"], "ST")
        self.assertEqual(r["Speed_Calc"]["lines"][0]["text"], "IF Case.Full THEN")

    def test_l5k_found_by_content_and_extension(self):
        with tempfile.TemporaryDirectory() as d:
            with open(L5K, encoding="utf-8") as f:
                text = f.read()
            for name, body in (("line.txt", text), ("no_header.l5k", "CONTROLLER C (ProcessorType := \"x\")\nEND_CONTROLLER\n")):
                p = os.path.join(d, name)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(body)
                self.assertEqual(project(p)["format"], "rockwell-l5k", name)

    def test_stl_without_network_keyword(self):
        # NETWORK is optional in an STL source (Programming with STEP 7, 13.4); the statements alone decide
        src = ("FUNCTION FC 2 : VOID\nBEGIN\n      A     I 0.0;\n      =     Q 4.0;\nEND_FUNCTION\n")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "noNetwork.awl")
            with open(p, "w") as f:
                f.write(src)
            pr = project(p)
            self.assertEqual(pr["format"], "siemens-stl")
            self.assertEqual([(x["tag"], x["access"]) for x in pr["routines"][0]["networks"][0]["refs"]],
                             [("%I0.0", "read"), ("%Q4.0", "write")])

    def test_scl_st_and_ladder_text_still_read(self):
        scl = project(os.path.join(FIX, "two_tank", "sim", "FB_TwoTank.scl"))
        self.assertEqual(scl["format"], "siemens-scl")
        self.assertNotIn("not_read", scl)
        self.assertTrue(scl["routines"][0]["lines"])
        slc = project(os.path.join(FIX, "two_tank", "two_tank_slc.txt"))
        self.assertEqual(slc["format"], "ladder-text")
        self.assertNotIn("not_read", slc)
        st = project(os.path.join(FIX, "timers_hmi", "sim", "Fill_Station.st"))
        self.assertEqual(st["format"], "iec-st")
        self.assertNotIn("not_read", st)
        # an SCL source block with a DATA_BLOCK only, saved as .awl, is still read as SCL declarations
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "db.awl")
            with open(p, "w") as f:
                f.write("DATA_BLOCK DB 5\nSTRUCT\n  Level : INT ;\nEND_STRUCT ;\nBEGIN\n   Level := 0;\nEND_DATA_BLOCK\n")
            pr = project(p)
            self.assertEqual(pr["format"], "siemens-scl")
            self.assertNotIn("not_read", pr)

    def test_il_body_in_st_file_is_not_read_as_st(self):
        # was: FB_DoseIL "language": "ST" with "LD Request" ... as Structured Text lines
        pr = project(IL_ST)
        r = dict((x["name"], x) for x in pr["routines"])
        self.assertEqual(r["FB_DoseST"]["language"], "ST")
        self.assertTrue(r["FB_DoseST"]["lines"])
        self.assertEqual(r["FB_DoseIL"]["language"], "IL")
        self.assertNotIn("lines", r["FB_DoseIL"])
        self.assertTrue(r["FB_DoseIL"]["content_digest"])
        self.assertEqual([x["item"] for x in pr["not_read"]], ["FB_DoseIL"])
        self.assertIn("Instruction List", pr["not_read"][0]["reason"])

    def test_il_body_in_plcopen_is_not_read_as_st(self):
        # was: FB_DoseIL "language": "IL" but its lines analysed like ST by every command
        pr = project(IL_XML)
        r = dict((x["name"], x) for x in pr["routines"])
        self.assertNotIn("lines", r["FB_DoseIL"])
        self.assertTrue(r["FB_DoseIL"]["content_digest"])
        self.assertEqual([x["item"] for x in pr["not_read"]], ["FB_DoseIL"])
        self.assertTrue(r["PLC_PRG"]["lines"])

    def test_mnemonic_list_is_not_read_as_ladder(self):
        # was: format ladder-text, "MOV K10 D0" as a Rockwell rung
        pr = project(MNEMONIC)
        self.assert_not_read(pr, "instruction-list-text", ["mnemonic", "SOR", "experimental check"])

    def test_st_with_or_continuation_is_not_il(self):
        src = "PROGRAM P\nVAR\n a : BOOL; b : BOOL; q : BOOL;\nEND_VAR\nq := a\n   OR b\n   OR NOT q;\nEND_PROGRAM\n"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "p.st")
            with open(p, "w") as f:
                f.write(src)
            pr = project(p)
            self.assertEqual(pr["routines"][0]["language"], "ST")
            self.assertNotIn("not_read", pr)

    def test_codesys23_graphical_body_is_not_read_as_st(self):
        src = ("PROGRAM PLC_PRG\nVAR\n  a : BOOL;\n  q : BOOL;\nEND_VAR\n_LD_BODY\n_NETWORKS : 1\n_NETWORK\n"
               "_LD_CONTACT\na\n_LD_ASSIGN\nq\nEND_PROGRAM\n")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "plc_prg.exp")
            with open(p, "w") as f:
                f.write(src)
            pr = project(p)
            r = pr["routines"][0]
            self.assertEqual(r["language"], "LD")
            self.assertNotIn("lines", r)
            self.assertIn("CODESYS V2.3", pr["not_read"][0]["reason"])
            self.assertIn("experimental check", pr["not_read"][0]["reason"])

    def test_plcopen_unknown_vendor_body_is_listed(self):
        with open(IL_XML, encoding="utf-8") as f:
            x = f.read()
        x = x.replace('<IL>\n            <xhtml xmlns="http://www.w3.org/1999/xhtml">LD   Request\nANDN Full\nST   Valve</xhtml>\n          </IL>',
                      '<addData><data name="http://www.example.invalid/body" handleUnknown="discard"><Body/></data></addData>')
        self.assertIn("example.invalid", x)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "v.xml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(x)
            pr = project(p)
            nr = dict((n["item"], n["reason"]) for n in pr["not_read"])
            self.assertIn("FB_DoseIL", nr)
            self.assertIn("addData", nr["FB_DoseIL"])

    def test_parse_output_lists_not_read(self):
        out = parse(MNEMONIC, L5K, IL_ST)
        self.assertEqual(sorted(x["item"] for x in out["not_read"]),
                         ["AOI Valve_2Pos", "FB_DoseIL", "Packing/Trim", "Press_mnemonics.txt"])
        self.assertIn("not_read", out["note"])


class EveryCommandTests(unittest.TestCase):
    """Each command shows what was not read instead of leaving it out or reading it as something else."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-nr-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def read(self, name):
        with open(self.path(name), encoding="utf-8") as f:
            return f.read()

    def test_dependency_map(self):
        code, out, err = run(os.path.join(PLC, "dependency_map.py"), "--plc", MNEMONIC, L5K, IL_XML, "--md",
                             self.path("d.md"))
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual(sorted(x["item"] for x in res["not_read"]),
                         ["AOI Valve_2Pos", "FB_DoseIL", "Packing/Trim", "Press_mnemonics.txt"])
        self.assertEqual(res["summary"]["not_read"], 4)
        tags = set(t["tag"] for t in res["tags"])
        self.assertFalse({"X0", "Y0", "D0", "Valve"} & tags, tags)
        md = self.read("d.md")
        self.assertIn("## Not read", md)
        self.assertIn("Press_mnemonics.txt", md)
        self.assertIn("not read", err)

    def test_lint(self):
        code, out, err = run(os.path.join(PLC, "lint.py"), MNEMONIC, IL_ST, "--md", self.path("l.md"))
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual(sorted(x["item"] for x in res["not_read"]), ["FB_DoseIL", "Press_mnemonics.txt"])
        self.assertIn("## Not read", self.read("l.md"))

    def test_diff_and_review(self):
        old, new = self.path("old"), self.path("new")
        for d in (old, new):
            os.makedirs(d)
            shutil.copy(MNEMONIC, os.path.join(d, "Press.rll"))   # .txt is not searched in a folder; .rll is
            shutil.copy(IL_XML, d)
        with open(os.path.join(new, "Dosing_IL_PLCopen.xml"), encoding="utf-8") as f:
            x = f.read()
        with open(os.path.join(new, "Dosing_IL_PLCopen.xml"), "w", encoding="utf-8") as f:
            f.write(x.replace("ANDN Full", "AND  Full"))
        code, out, err = run(os.path.join(PLC, "diff_exports.py"), old, new, "--md", self.path("diff.md"))
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual([x["item"] for x in res["not_read"]["new"]], ["FB_DoseIL", "Press.rll"])
        md = self.read("diff.md")
        self.assertIn("Not read (old version) Press.rll", md)
        self.assertIn("IL body changed", md)
        self.assertNotIn("Graphical (IL)", md)
        code, out, err = run(os.path.join(PLC, "review_change.py"), old, new, "--md", self.path("r.md"))
        self.assertEqual(code, 0, err)
        md = self.read("r.md")
        self.assertIn("## Not read: changes in these are not shown", md)
        self.assertIn("Instruction List (IL) body of `FB_DoseIL` changed", md)

    def test_graphics_estimate_portability(self):
        code, out, err = run(os.path.join(PLC, "graphics.py"), L5K, IL_XML, "-o", self.path("g"))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(json.loads(out)["not_read"]), 3)
        self.assertIn("## Not read", self.read(os.path.join("g", "index.md")))
        code, out, err = run(os.path.join(PLC, "estimate.py"), MNEMONIC, "--tokens-only")
        self.assertEqual(code, 0, err)
        self.assertIn("Not read (not counted): Press_mnemonics.txt", out)
        code, out, err = run(os.path.join(PLC, "portability.py"), IL_XML, "--md", self.path("p.md"), "-o", self.path("p.json"))
        self.assertEqual(code, 0, err)
        self.assertIn("## Not read", self.read("p.md"))
        code, out, err = run(os.path.join(PLC, "portability.py"), L5K, "--md", self.path("p2.md"), "-o", self.path("p2.json"))
        self.assertEqual(code, 0, err)
        md = self.read("p2.md")
        self.assertIn("not available", md)
        self.assertIn("Packing/Trim", md)

    def test_simulate_and_tests_refuse(self):
        sc = self.path("sc.json")
        with open(sc, "w") as f:
            json.dump({"scenarios": [{"name": "s", "scan_ms": 10, "steps": [{"scans": 1}], "observe": ["Valve"]}]}, f)
        code, out, err = run(os.path.join(PLC, "simulate.py"), "run", "--program", IL_XML, "--scenarios", sc)
        self.assertIn("not simulated: part of this program was not read", out + err)
        code, out, err = run(os.path.join(PLC, "make_tests.py"), "--program", IL_XML, "--entry", "FB_DoseIL",
                             "--scenarios", sc, "--framework", "plain", "-o", self.path("t"))
        self.assertNotEqual(code, 0)
        self.assertIn("was not read", err)

    def test_logic_trace_and_pid_block(self):
        code, out, err = run(os.path.join(OPS, "logic_trace.py"), "--plc", L5K, MNEMONIC, "--tag", "Pusher")
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertIn("Press_mnemonics.txt", [x["item"] for x in res["not_read"]])
        self.assertTrue(any("Not read, so not traced" in n for n in res["notes"]))
        for f, words in ((L5K, "tag data values of an .L5X"), (AWL, "not read from STEP 7 STL source")):
            code, out, err = run(os.path.join(OPS, "pid_block.py"), f)
            self.assertNotEqual(code, 0)
            self.assertIn(words, err)

    def test_command_line(self):
        from rungstone import cli
        for f in (MNEMONIC,):
            o, e = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
                c = cli.main(["check", f])
            self.assertEqual(c, 3)  # nothing was analysed
            self.assertIn("nothing was analysed", e.getvalue())
            self.assertIn(os.path.basename(f), o.getvalue())
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            c = cli.main(["parse", MNEMONIC, IL_ST])
        self.assertEqual(c, 1, e.getvalue())  # part was not read
        self.assertIn("Not everything was analysed", o.getvalue())
        self.assertIn("## Not read", o.getvalue())
        self.assertIn("FB_DoseIL", o.getvalue())
        # a folder: the mnemonic list is picked up and listed, not skipped
        d = self.path("proj")
        os.makedirs(d)
        shutil.copy(MNEMONIC, d)
        with open(os.path.join(d, "Press_mnemonics.txt"), encoding="utf-8") as f:
            body = f.read()
        with open(os.path.join(d, "Press.rll"), "w", encoding="utf-8") as f:
            f.write(body)
        shutil.copy(os.path.join(FIX, "two_tank", "sim", "FB_TwoTank.scl"), d)
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            c = cli.main(["check", d])
        self.assertIn("Press.rll", o.getvalue())


if __name__ == "__main__":
    unittest.main()
