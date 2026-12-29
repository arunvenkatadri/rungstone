"""Every line of a source file is read or listed under not read. A block's body used to be dropped without a word when
a VAR_GLOBAL list followed the block, and text no reader takes was left out with the coverage still "complete"."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
FX = os.path.join(ROOT, "fixtures", "plc")
sys.path.insert(0, PLC)
import parse_project as pp  # noqa: E402
import st_to_61499  # noqa: E402
import st_to_plcopen  # noqa: E402

BLOCKS = {"PROGRAM A": "END_PROGRAM", "FUNCTION_BLOCK A": "END_FUNCTION_BLOCK", "FUNCTION A : INT": "END_FUNCTION",
          "METHOD A : INT": "END_METHOD", "ACTION A:": "END_ACTION", 'ORGANIZATION_BLOCK "A"': "END_ORGANIZATION_BLOCK"}
GLOBALS = "VAR_GLOBAL\n g : INT;\nEND_VAR\n"
CONFIG = "VAR_CONFIG\n Z.i AT %MW7 : INT;\nEND_VAR\n"
ACCESS = "VAR_ACCESS\n n : Z.i : INT READ_ONLY;\nEND_VAR\n"
TYPE = "TYPE T : (one, two);\nEND_TYPE\n"
CONF = ("CONFIGURATION C\nVAR_GLOBAL\n h : INT;\nEND_VAR\nRESOURCE R ON P\nTASK t(INTERVAL := T#1ms, PRIORITY := 1);\n"
        "PROGRAM p1 WITH t : Z;\nEND_RESOURCE\nEND_CONFIGURATION\n")
Z = "PROGRAM Z\nVAR\n i : INT;\nEND_VAR\ni := 1;\nEND_PROGRAM\n"
A = "PROGRAM A\nVAR\n q : INT;\nEND_VAR\nq := 1;\nEND_PROGRAM\n"


class ReadOrListed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, text, name):
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def parse(self, text, name="u.st"):
        pr = pp.parse_file(self.write(text, name), pp.Ctx())
        return pr, [n["item"] for n in pr.get("not_read") or []]

    def body(self, text, name="u.st", routine="A"):
        pr, gaps = self.parse(text, name)
        r = [r for r in pr["routines"] if r["id"] == routine][0]
        return [(x["number"], x["text"].strip()) for x in r.get("lines") or []], gaps

    def test_a_block_before_a_global_list_keeps_its_body(self):
        for head, end in BLOCKS.items():
            for ext in (".st", ".scl", ".exp"):
                if "ORG" in head and ext != ".scl":
                    continue
                for after in (GLOBALS, CONFIG, ACCESS, TYPE, CONF, GLOBALS + GLOBALS.replace("g", "k") + TYPE):
                    for tail in ("", Z):
                        text = head + "\nVAR\n q : INT;\nEND_VAR\nq := 1;\n" + end + "\n" + after + tail
                        with self.subTest(head=head, ext=ext, after=after.split("\n")[0], last=not tail):
                            body, gaps = self.body(text, "u" + ext)
                            self.assertEqual(body, [(5, "q := 1;")])
                            self.assertEqual(len(gaps), 1 if after in (CONFIG, ACCESS) else 0, gaps)

    def test_the_global_list_is_still_read(self):
        pr, gaps = self.parse(A + GLOBALS + Z)
        self.assertEqual([(t["name"], t["scope"]) for t in pr["tags"]], [("g", "global:A")])
        self.assertEqual(gaps, [])
        self.assertEqual([m["name"] for r in pr["routines"] for s in r["interface"] for m in s["members"]], ["q", "i"])

    def test_the_change_is_reported(self):
        old, new = self.write(A + GLOBALS + Z, "old/u.st"), self.write((A + GLOBALS + Z).replace("q := 1", "q := 2"), "new/u.st")
        r = subprocess.run([sys.executable, os.path.join(PLC, "diff_exports.py"), old, new], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
        res = json.loads(r.stdout)
        self.assertEqual([c["routine"] for c in res["routines"]["changed"]], ["A"])

    def test_code_beside_a_keyword_is_read(self):
        head = "PROGRAM A\nVAR\n q : INT;\n"
        self.assertEqual(self.body(head + "END_VAR q := 7;\nq := 8;\nEND_PROGRAM\n"), ([(4, "q := 7;"), (5, "q := 8;")], []))
        body, gaps = self.body(head + "END_VAR\nq := 7; END_PROGRAM\n" + GLOBALS)
        self.assertEqual((body[0][0], body[0][1][:7], len(body), gaps), (5, "q := 7;", 1, []))
        scl = 'FUNCTION "A" : Void\nVAR_TEMP\n q : INT;\nEND_VAR\nBEGIN #q := 7;\nEND_FUNCTION\n'
        self.assertEqual(self.body(scl, "u.scl"), ([(5, "#q := 7;")], []))
        pr, gaps = self.parse("PROGRAM A VAR q : INT; END_VAR\nq := 1;\nEND_PROGRAM\n")
        self.assertEqual([m["name"] for s in pr["routines"][0]["interface"] for m in s["members"]], ["q"])

    def test_a_keyword_in_a_comment_ends_nothing(self):
        text = A.replace("q := 1;", "q := 1;\n(* the old\nEND_PROGRAM\nwas here *)\nq := 2;")
        body, gaps = self.body(text)
        self.assertEqual(([x for x in body if ":=" in x[1]], gaps), ([(5, "q := 1;"), (9, "q := 2;")], []))

    def test_what_no_reader_takes_is_listed(self):
        fb = "FUNCTION_BLOCK F\nVAR\n q : INT;\nEND_VAR\nMETHOD m : INT\nm := 1;\nEND_METHOD\nq := 7;\nEND_FUNCTION_BLOCK\n"
        act = "PROGRAM A\nVAR\n q : INT;\nEND_VAR\nACTION b:\nq := 1;\nEND_ACTION\nq := 7;\nEND_PROGRAM\n"
        two = "PROGRAM A\nVAR\n q : INT;\nEND_VAR\nq := 7;\nVAR\n r : INT;\nEND_VAR\nr := 1;\nEND_PROGRAM\n"
        widget = "WIDGET w\nq := 7;\nEND_WIDGET\n"
        for what, text, where in (
                ("statement after the last block", A + "q := 7;\n", "line 7"), ("between blocks", A + "q := 7;\n" + Z, "line 7"),
                ("a body after the block's methods", fb, "line 8"), ("a body after an action", act, "line 8"),
                ("code between two sections", two, "line 5"), ("unknown block", A + widget, "lines 7-9"),
                ("unknown block between", A + widget + Z, "lines 7-9"),
                ("after a global list", GLOBALS + "q := 7;\n", "line 4"),
                ("VAR_CONFIG after a global list", GLOBALS + CONFIG, "lines 4-6"),
                ("unknown section in a block", A.replace("VAR\n q", CONFIG + "VAR\n q"), "lines 2-4"),
                ("VAR_ACCESS in a configuration", A + CONF.replace("RESOURCE R", ACCESS + "RESOURCE R"), "lines 11-13"),
                ("inputs of a program instance", A + CONF.replace(" : Z;", " : Z(x := 7);"), "line 13")):
            with self.subTest(what):
                pr, gaps = self.parse(text)
                self.assertEqual(gaps, ["u.st " + where], pr.get("not_read"))
                self.assertEqual(pp.coverage([pr])["status"], "partial")
                self.assertNotIn(":= 7", json.dumps(pr["not_read"]))   # not quoted: it may belong to a withheld block

    def test_data_blocks(self):
        db = "DATA_BLOCK DB1\nSTRUCT\n m : INT;\nEND_STRUCT\nBEGIN\nEND_DATA_BLOCK\n"
        pr, gaps = self.parse(db + GLOBALS, "u.scl")
        self.assertEqual(([t["name"] for t in pr["tags"]], gaps), (['"DB1".m', "g"], []))
        self.assertEqual(self.parse(db + "foo := 7;\n", "u.scl")[1], ["u.scl line 7"])

    def test_awl_block_before_a_global_list(self):
        with open(os.path.join(FX, "stl", "v1", "Mixer.awl"), encoding="utf-8") as f:
            text = f.read()
        old = self.parse(text, "u.awl")[0]
        new, gaps = self.parse(text.replace("DATA_BLOCK DB30", GLOBALS + "DATA_BLOCK DB30"), "u.awl")
        code = [[re.sub(r'"(first_line|number)": \d+', "", json.dumps(r.get("networks"))) for r in p["routines"]] for p in (old, new)]
        self.assertEqual(code[0], code[1])
        self.assertEqual(gaps, [])

    def test_scl_labels_and_constants(self):
        text = 'FUNCTION "A" : Void\nVAR_TEMP\n q : INT;\nEND_VAR\n%s\nBEGIN\n#q := 1;\nEND_FUNCTION\n'
        self.assertEqual(self.parse(text % "LABEL\n a; b;\nEND_LABEL", "u.scl")[1], [])
        self.assertEqual(self.parse(text % "CONST\n c := 7;\nEND_CONST", "u.scl")[1], ["u.scl line 6"])

    def test_a_no_break_space_is_blank(self):
        self.assertEqual(self.parse(A + "\u00a0\n \u2003\u00a0 \n" + Z)[1], [])

    def test_an_unclosed_comment_that_swallows_text(self):
        for text, name, where in (("TYPE T :\nSTRUCT\n a : INT; (* open\nEND_STRUCT\nEND_TYPE\n" + GLOBALS, "u.st", "u.st lines 3-8"),
                                  (A + "(* open\n" + Z, "u.st", "u.st lines 7-13"), (A + "/* open\n" + Z, "u.scl", "u.scl lines 7-13"),
                                  (A + "{open\n" + Z, "u.st", "u.st lines 7-13")):
            pr, gaps = self.parse(text, name)
            self.assertIn(where, gaps)
            self.assertEqual(pp.coverage([pr])["status"], "partial")
        for text in (A + "(* a (* b *)\n", A + "(* a (* b *) c *)\n" + Z):
            self.assertEqual(self.parse(text, "u.scl")[1], [])
        with open(os.path.join(FX, "twincat_diff", "v1", "MAIN.TcPOU"), encoding="utf-8") as f:
            pou = f.read()
        self.assertEqual(self.parse(pou.replace("VAR\n", "VAR (* open\n", 1), "M.TcPOU")[1], ["MAIN declaration lines 2-5"])

    def test_a_configuration_beside_an_interface(self):
        self.assertEqual(self.parse(CONF + "INTERFACE I\nMETHOD m : INT\nEND_METHOD\nEND_INTERFACE\n" + A)[1], [])

    def test_the_converters_keep_or_name_the_code(self):
        text = "PROGRAM A\nVAR\n q : INT;\nEND_VAR\n%sVAR\n r : INT;\nEND_VAR %s\nr := 2;\nEND_PROGRAM\n"
        for conv in (lambda t: st_to_plcopen.convert(t), lambda t: [w := [], st_to_61499.split_vars(t.split("PROGRAM A")[1].split("END_PROGRAM")[0], w, "A"), w]):
            out = json.dumps(conv(text % ("", "q := 77;")), default=str)
            self.assertIn("q := 77;", out)
            self.assertNotIn("between its declaration", out)
            self.assertIn("between its declaration", json.dumps(conv(text % ("q := 77;\n", "")), default=str))

    def test_well_formed_text_is_complete(self):
        for text in (A, A + Z, A + ";\n", "// a\n" + A + "(* note *)\n{attribute 'x'}\n" + Z, TYPE + A, CONF + A + Z, GLOBALS,
                     A + "{attribute 'x' := '{a}'}\n" + Z, A.replace("VAR", "{attribute 'x' := '{a;}'}\nVAR", 1),
                     "FUNCTION_BLOCK F EXTENDS B\nIMPLEMENTS I\n{attribute 'y'}\nVAR_INPUT\n i : INT;\nEND_VAR\n(* c *)\nVAR CONSTANT\n"
                     " c : INT := 1;\nEND_VAR\ni := c;\nEND_FUNCTION_BLOCK\nMETHOD PUBLIC m : INT\nm := 1;\nEND_METHOD\n"):
            with self.subTest(text[:40]):
                self.assertEqual(self.parse(text)[1], [])

    def test_twincat(self):
        with open(os.path.join(FX, "twincat_diff", "v1", "MAIN.TcPOU"), encoding="utf-8") as f:
            pou = f.read()
        with open(os.path.join(FX, "twincat_diff", "v1", "GVL_IO.TcGVL"), encoding="utf-8") as f:
            gvl = f.read()
        st = "<ST><![CDATA[a := 7;]]></ST>"
        for what, text, name in (
                ("VAR_CONFIG in a GVL", gvl.replace("]]></Declaration>", "\n" + CONFIG + "]]></Declaration>"), "G.TcGVL"),
                ("unknown section", pou.replace("END_VAR]]>", "END_VAR\nVAR_GENERIC CONSTANT\n n : INT := 7;\nEND_VAR]]>"), "M.TcPOU"),
                ("unknown part", pou.replace("</POU>", "<Widget>%s</Widget></POU>" % st), "M.TcPOU"),
                ("second implementation", pou.replace("</POU>", "<Implementation>%s</Implementation></POU>" % st), "M.TcPOU")):
            with self.subTest(what):
                self.assertEqual(len(self.parse(text, name)[1]), 1, self.parse(text, name)[0].get("not_read"))
        self.assertEqual((self.parse(pou, "M.TcPOU")[1], self.parse(gvl, "G.TcGVL")[1]), ([], []))

    def test_plcopen(self):
        with open(os.path.join(FX, "codesys_diff", "Dosing_v1_PLCopen.xml"), encoding="utf-8") as f:
            text = f.read()
        st = '<body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">a := 7;</xhtml></ST></body>'
        before = len(self.parse(text, "p.xml")[1])
        for what, end, extra in (
                ("second body", "</pou>", st), ("unknown part", "</pou>", "<widget>a</widget>"),
                ("accessVars", "</interface>", '<accessVars><accessVariable alias="z" instancePathAndName="a"/></accessVars>'),
                ("a body in vendor data", "</project>", '<addData><data name="http://x/y"><Foo>%s</Foo></data></addData>' % st),
                ("configVars", "</configuration>", '<configVars><configVariable instancePathAndName="z"/></configVars>')):
            with self.subTest(what):
                pr, gaps = self.parse(text.replace(end, extra + end, 1), "p.xml")
                self.assertEqual(len(gaps), before + 1, gaps)

    def test_l5k_and_ladder_text(self):
        for path, name, extra in ((("l5k", "Fill_Station.L5K"), "f.L5K", "\nfoo 7\n"),
                                  (("two_tank", "two_tank_slc.txt"), "s.txt", "\nWIDGET 7 here\n")):
            with open(os.path.join(FX, *path), encoding="utf-8") as f:
                text = f.read()
            with self.subTest(name):
                self.assertEqual(self.parse(text, name)[1], [])
                self.assertEqual(len(self.parse(text + extra, name)[1]), 1)
                self.assertEqual(self.parse(text + "\n(* end *)\n" if "L5K" in name else text + "\n// end\n(END)\n", name)[1], [])


if __name__ == "__main__":
    unittest.main()
