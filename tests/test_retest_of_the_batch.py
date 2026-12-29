"""Text that was dropped, listed as not read without need, or asked about wrongly in sources of odd but real shapes:
an empty TYPE block, global lists with addresses, blocks in another order, comments that do not nest, a body that a
comment hides, unknown parts of an IEC 61499 file, and code commented out line by line. Written here for Rungstone.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import diff_exports as de  # noqa: E402
import parse_project as pp  # noqa: E402
import review_change as rc  # noqa: E402

PROG = "PROGRAM P\nVAR\n a : INT;\nEND_VAR\na := 1;\nEND_PROGRAM\n"
GVL = "VAR_GLOBAL\n  r : REAL := 1.5;\nEND_VAR\n"
FORMS = {
    "//": lambda ls: ["// " + x for x in ls], "(* *) per line": lambda ls: ["(* %s *)" % x for x in ls],
    "/* */ per line": lambda ls: ["/* %s */" % x for x in ls], "own lines": lambda ls: ["(*"] + ls + ["*)"],
    "title": lambda ls: ["(* off for a test"] + ls + ["*)"], "nested": lambda ls: ["(* (* why *)"] + ls + ["*)"],
}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.n = 0

    def file(self, text, name):
        self.n += 1
        d = os.path.join(self.tmp, str(self.n))
        os.makedirs(d)
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(text)
        return os.path.join(d, name)

    def parse(self, text, name="u.st"):
        return pp.parse_file(self.file(text, name), pp.Ctx([]))

    def compare(self, a, b, name="u.st"):
        res = de.run_inputs(self.file(a, name), self.file(b, name), [], 1)
        return res, sorted(re.sub(r" (line|network) [\d.-]+", "", q["where"]) + q["question"] for q in rc.review(res)["questions"])


class EmptyType(Case):
    def test_a_global_list_after_an_empty_type_block_is_read(self):
        for inner in ("", "\n\n", "(* none yet *)\n", "// none\n"):
            for text in ("TYPE\n%sEND_TYPE\n" % inner + GVL + PROG, PROG + GVL + "TYPE\n%sEND_TYPE\n" % inner,
                         "TYPE\n T2 : INT;\nEND_TYPE\nTYPE\n%sEND_TYPE\n" % inner + GVL + PROG):
                with self.subTest(text=text):
                    pr = self.parse(text)
                    self.assertEqual([t["name"] for t in pr["tags"]], ["r"])
                    self.assertNotIn("END_TYPE", [d["name"] for d in pr["data_types"]])
                    self.assertEqual(pp.coverage([pr])["status"], "complete")

    def test_a_change_in_it_is_reported(self):
        a = "TYPE\nEND_TYPE\n" + GVL + PROG
        res, asked = self.compare(a, a.replace("REAL", "LREAL"))
        self.assertEqual((res["summary"]["tags_changed"], len(asked)), (1, 1))


class LeadingGlobalList(Case):
    def test_a_list_before_the_first_block_that_is_read_is_not_listed(self):
        for decl in ("Flags AT %MW10 : WORD;", "a, b AT %MW10 : WORD;", "In AT %I* : BOOL;", "s : STRING := 'x;y';",
                     "f : ARRAY[0..2] OF INT := [1, 2, 3];", "t : TON := (PT := T#1s);"):
            for head in ("VAR_GLOBAL", "VAR_GLOBAL CONSTANT", "{attribute 'qualified_only'}\nVAR_GLOBAL"):
                with self.subTest(decl=decl, head=head):
                    pr = self.parse("%s\n %s\nEND_VAR\n" % (head, decl) + PROG)
                    self.assertTrue(pr["tags"])
                    self.assertEqual(pp.coverage([pr])["status"], "complete")

    def test_other_text_there_is_still_listed(self):
        for text in (GVL + "foo := 1;\n", "VAR_GLOBAL\n a : INT;\n b c;\nEND_VAR\n", "words\n" + GVL):
            with self.subTest(text):
                self.assertEqual(pp.coverage([self.parse(text + PROG)])["status"], "partial")


class BlockOrder(Case):
    B = "FUNCTION_BLOCK B\nMETHOD M : BOOL\nM := TRUE;\nEND_METHOD\nEND_FUNCTION_BLOCK\n"

    def test_blocks_in_another_order(self):
        parts = [PROG, PROG.replace("PROGRAM P", "PROGRAM Q"), "TYPE T : INT; END_TYPE\n"]
        res, asked = self.compare("\n".join([GVL] + parts), "\n".join([GVL] + parts[::-1]))
        self.assertEqual((res["coverage"]["status"], asked), ("complete", []))
        self.assertIn("order of the blocks", " ".join(res["not_compared"]))

    def test_a_method_moved_to_another_block_is_no_reordering(self):
        a, b = self.B, self.B.replace("BLOCK B", "BLOCK A").replace("METHOD M : BOOL\nM := TRUE;\nEND_METHOD\n", "")
        moved = a.replace("BLOCK B", "BLOCK A") + b.replace("BLOCK A", "BLOCK B")
        self.assertNotEqual(sorted(de.top_level_pieces(a + b)), sorted(de.top_level_pieces(moved)))
        self.assertIsNone(de.top_level_pieces("PROGRAM P\na := 1;\n"))


class Comments(Case):
    def test_a_comment_that_opens_twice_ends_at_its_first_end_in_scl(self):
        pr = self.parse('FUNCTION_BLOCK "A"\nVAR\n x : INT;\nEND_VAR\nBEGIN\n(* see (* here *)\n#x := 1;\nEND_FUNCTION_BLOCK\n'
                        'FUNCTION_BLOCK "B"\nVAR\n y : INT;\nEND_VAR\nBEGIN\n#y := 1;\nEND_FUNCTION_BLOCK\n', "u.scl")
        self.assertEqual([r["name"] for r in pr["routines"]], ["A", "B"])
        self.assertEqual(pp.coverage([pr])["status"], "complete")

    def test_a_twincat_or_plcopen_body_that_a_comment_hides_is_listed(self):
        tc = ('<?xml version="1.0"?>\n<TcPlcObject><POU Name="P"><Declaration><![CDATA[PROGRAM P\nVAR\n a : INT;\nEND_VAR]]>'
              "</Declaration><Implementation><ST><![CDATA[a := 1;\n%s\na := 2;]]></ST></Implementation></POU></TcPlcObject>")
        po = ('<?xml version="1.0"?>\n<project xmlns="http://www.plcopen.org/xml/tc6_0200"><types><pous><pou name="P" '
              'pouType="program"><interface/><body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">a := 1;\n%s\na := 2;'
              "</xhtml></ST></body></pou></pous></types></project>")
        for form, name in ((tc, "P.TcPOU"), (po, "P.xml")):
            for opener, status in (("(* off", "partial"), ("/* off", "partial"), ("(* off *)", "complete")):
                with self.subTest(name=name, opener=opener):
                    self.assertEqual(pp.coverage([self.parse(form % opener, name)])["status"], status)

    def test_a_start_value_in_a_commented_out_declaration_raises_no_question(self):
        for a, b in (("(*\n", "\n*)"), ("/*\n", "\n*/"), ("(* old\n", "\n*)"), ("(* (* x *)\n", "\n*)")):
            for decl in ("Extra : INT := 5;", "Extra, More : INT := 5;", "Extra AT %MW1 : INT := 5;"):
                with self.subTest(open=a, decl=decl):
                    text = PROG.replace("END_VAR", a + decl + b + "\nEND_VAR")
                    res, asked = self.compare(text, text.replace("5", "6"))
                    self.assertEqual(asked, [])
                    self.assertTrue(res["declarations"])


class Iec61499(Case):
    TEXT = ('<?xml version="1.0"?>\n<FBType Name="F"><InterfaceList><EventInputs><Event Name="REQ"/></EventInputs>%s'
            '</InterfaceList><BasicFB><ECC><ECState Name="S"/>%s</ECC></BasicFB>%s</FBType>\n')

    def test_an_unknown_element_is_listed(self):
        new = '<Odd Name="x"/>'
        self.assertEqual(pp.coverage([self.parse(self.TEXT % ("", "", ""), "F.fbt")])["status"], "complete")
        for where in ((new, "", ""), ("", new, ""), ("", "", new)):
            with self.subTest(where):
                pr = self.parse(self.TEXT % where, "F.fbt")
                self.assertEqual(pp.coverage([pr])["status"], "partial")
                self.assertIn("Odd", str(pr["not_read"]))


class CommentedOut(Case):
    """Code commented out, in any form, raises what deleting it raises."""
    ST_BODY = ["Motor := Start;", "IF NOT Guard THEN", "  Motor := FALSE;", "END_IF;", "Lamp := Motor AND Guard;"]
    VARS = "VAR\n Start : BOOL;\n Guard : BOOL;\n Motor : BOOL;\n Lamp : BOOL;\nEND_VAR\n"

    def source(self, lines, kind):
        body = "\n".join(lines)
        if kind == "u.scl":
            for v in ("Start", "Guard", "Motor", "Lamp"):
                body = re.sub(r"\b%s\b" % v, "#" + v, body)
            return 'FUNCTION_BLOCK "F"\n%sBEGIN\n%s\nEND_FUNCTION_BLOCK\n' % (self.VARS, body)
        if kind == "u.TcPOU":
            return ('<?xml version="1.0"?>\n<TcPlcObject><POU Name="P"><Declaration><![CDATA[PROGRAM P\n%s]]></Declaration>'
                    "<Implementation><ST><![CDATA[%s]]></ST></Implementation></POU></TcPlcObject>" % (self.VARS, body))
        return "PROGRAM P\n%s%s\nEND_PROGRAM\n" % (self.VARS, body)

    def test_the_same_questions_as_deleting(self):
        for kind in ("u.st", "u.scl", "u.TcPOU"):
            for a, b in ((0, 1), (1, 4), (2, 3), (4, 5)):
                old = self.source(self.ST_BODY, kind)
                want = self.compare(old, self.source(self.ST_BODY[:a] + self.ST_BODY[b:], kind), kind)[1]
                self.assertTrue(any("was removed" in q for q in want), want)
                for form, wrap in FORMS.items():
                    with self.subTest(kind=kind, lines=(a, b), form=form):
                        new = self.source(self.ST_BODY[:a] + wrap(self.ST_BODY[a:b]) + self.ST_BODY[b:], kind)
                        self.assertEqual(self.compare(old, new, kind)[1], want)

    def test_a_condition_with_a_scl_local_name(self):
        old = self.source(self.ST_BODY, "u.scl")
        asked = self.compare(old, old.replace(" AND #Guard", ""), "u.scl")[1]
        self.assertTrue(any("`Guard` no longer appears" in q for q in asked), asked)

    def test_names_after_a_hash(self):
        found = rc.idents([{"text": '#Guard AND "DB".x OR INT#Five OR 16#FF OR T#5S'}])
        self.assertTrue({"Guard", "DB"} <= found, found)
        self.assertFalse({"Five", "FF", "5S", "S"} & found, found)


if __name__ == "__main__":
    unittest.main()
