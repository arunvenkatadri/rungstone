"""Changes in SCL, ST and STL text and in PLCopen XML that used to read as "no differences": a start value after a
VAR section written on one line, a renamed block that shows no variable, the type of a CODESYS property. The sources
are written here for Rungstone.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import diff_exports as de  # noqa: E402
import parse_project as pp  # noqa: E402
import plc_text  # noqa: E402

SORTER = os.path.join(ROOT, "fixtures", "plc", "codesys_sorter", "Sorter_PLCopen.xml")
GANTRY = os.path.join(ROOT, "fixtures", "plc", "motion", "graphical", "Gantry_PLCopen.xml")
CONVEYOR = os.path.join(ROOT, "fixtures", "plc", "stl", "Conveyor_STL.awl")
DB = 'DATA_BLOCK "DB1"\nVAR\n d2 : Real;\nEND_VAR\nBEGIN\n d2 := 1.0;\nEND_DATA_BLOCK\n'
FB = 'FUNCTION_BLOCK "P0"\n%s\nBEGIN\n#x := 1;\nEND_FUNCTION_BLOCK\n'
INST = 'DATA_BLOCK "D1"\n"P0"\nBEGIN\n x := 3;\nEND_DATA_BLOCK\n'


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def diff(self, ext, old, new):
        self.assertNotEqual(old, new)
        return de.run([self.write("old/x" + ext, old)], [self.write("new/x" + ext, new)], [], 1)

    def declarations(self, res):
        """{(kind, object): [(old lines, new lines)]} of the Declarations section."""
        return dict(((d["kind"], d["object"]), [([x["text"].strip() for x in h["old"]], [x["text"].strip() for x in h["new"]])
                                                for h in d["hunks"]]) for d in res["declarations"])


class OneLineSections(Case):
    ONE = ("VAR x : Int := 4; END_VAR", "VAR x : Int := 4;\n y : Int; END_VAR", "VAR_TEMP t : Int; END_VAR VAR x : Int; END_VAR",
           "VAR x : Int; END_VAR // END_VAR", "VAR\n x : Int; (* END_VAR *) END_VAR",
           "VAR x : Int; END_VAR VAR\n y : Int;\nEND_VAR")

    def test_a_start_value_after_a_section_that_ends_on_a_line_with_a_declaration(self):
        for sec in self.ONE:
            with self.subTest(sec):
                res = self.diff(".scl", FB % sec + DB, FB % sec + DB.replace("1.0", "2.0"))
                self.assertEqual(self.declarations(res), {("DB", "DB1"): [(["d2 := 1.0;"], ["d2 := 2.0;"])]})

    def test_the_objects_are_those_of_the_same_file_with_sections_over_lines(self):
        st = "FUNCTION_BLOCK F\n%s\nx := 1;\nEND_FUNCTION_BLOCK\nVAR_GLOBAL\n g : INT := 1;\nEND_VAR\n" \
             "PROGRAM Main\nVAR\n z : INT;\nEND_VAR\nz := 1;\nEND_PROGRAM\n"
        for sec in self.ONE:
            with self.subTest(sec):
                got = plc_text.text_objects(self.write("a.st", st % sec))
                self.assertEqual([(o["kind"], o["name"]) for o in got], [("POU", "F"), ("GVL", "a"), ("POU", "Main")])
                self.assertEqual(got[0]["body"], ["x := 1;"])
                self.assertEqual(len(got[0]["declaration"]), len(sec.split("\n")) + 2)

    def test_a_block_or_list_that_ends_on_a_line_with_other_text(self):
        main = "PROGRAM Main\nVAR\n z : INT := 1;\nEND_VAR\nz := 1;\nEND_PROGRAM\n"
        for first in ("VAR_GLOBAL g : INT; END_VAR\n", "TYPE T1 : INT; END_TYPE\n", "VAR_GLOBAL\n g : INT; END_VAR\n",
                      "FUNCTION_BLOCK F\nVAR\n x : INT;\nEND_VAR\nx := 1; END_FUNCTION_BLOCK\n",
                      "FUNCTION_BLOCK F VAR\n x : INT;\nEND_VAR\nx := 1;\nEND_FUNCTION_BLOCK\n"):
            with self.subTest(first):
                old = first + "VAR_GLOBAL\n h : INT := 1;\nEND_VAR\n" + main
                res = self.diff(".st", old, old.replace("z : INT := 1", "z : INT := 2"))
                self.assertEqual(self.declarations(res), {("POU", "Main"): [(["z : INT := 1;"], ["z : INT := 2;"])]})
                res = self.diff(".st", old, old.replace("h : INT := 1", "h : INT := 2"))
                self.assertEqual([(k[0], v) for k, v in self.declarations(res).items()],
                                 [("GVL", [(["h : INT := 1;"], ["h : INT := 2;"])])])


class BlocksWithNoVariables(Case):
    def only(self, res, *want):
        self.assertEqual(sorted((d["object"], h["op"]) for d in res["declarations"] for h in d["hunks"]), sorted(want))
        self.assertEqual(res["summary"]["declarations_changed"], len(want))

    def test_a_renamed_stl_data_block(self):
        text = read(CONVEYOR)
        self.only(self.diff(".awl", text, text.replace("DATA_BLOCK DB 10", "DATA_BLOCK DB 11")),
                  ("DB10", "removed"), ("DB11", "added"))

    def test_a_renamed_scl_instance_data_block(self):
        fb = FB % "VAR\n x : Int;\nEND_VAR"
        self.only(self.diff(".scl", fb + INST, fb + INST.replace("D1", "D2")), ("D1", "removed"), ("D2", "added"))
        self.only(self.diff(".scl", fb, fb + INST), ("D1", "added"))

    def test_a_renamed_configuration(self):
        text = "PROGRAM Main\nVAR\n z : INT;\nEND_VAR\nz := 1;\nEND_PROGRAM\nCONFIGURATION C1\nRESOURCE R ON PLC\n" \
               "END_RESOURCE\nEND_CONFIGURATION\n"
        self.only(self.diff(".st", text, text.replace("C1", "C2")), ("C1", "removed"), ("C2", "added"))

    def test_a_block_whose_variables_are_listed_is_not_listed_twice(self):
        fb = FB % "VAR\n x : Int;\nEND_VAR"
        res = self.diff(".scl", fb, fb + DB)
        self.assertEqual([t["name"] for t in res["tags"]["added"]], ['"DB1".d2'])
        self.only(res)

    def test_a_property_of_a_block_that_was_removed_is_not_listed_apart(self):
        old = read(SORTER)
        a, b = old.index('<pou name="FB_Actuator"'), old.index("</pou>", old.index('<pou name="FB_Actuator"')) + 6
        self.only(self.diff(".xml", old, old[:a] + old[b:]))

    def test_a_saved_parse_is_not_taken_for_a_version_without_the_block(self):
        text = read(CONVEYOR)
        a = self.write("old/x.awl", text)
        saved = self.write("saved.json", json.dumps({"tool": "rungstone/parse_project",
                                                     "projects": [de.dm.pp.parse_file(a, de.dm.pp.Ctx([]))]}))
        self.only(de.run([saved], [a], [], 1))


class TextThatDiffersWithNothingShown(Case):
    ST = "(* Mixer, line 1 *)\nPROGRAM Main\nVAR\n z : INT;\nEND_VAR\nz := 1;\nEND_PROGRAM\n"

    def said(self, res):
        return [x for x in res["not_compared"] if x.startswith("Comments outside")]

    def test_a_comment_above_the_first_block(self):
        res = self.diff(".st", self.ST, self.ST.replace("line 1", "line 2"))
        self.assertEqual((res["coverage"]["status"], res.get("not_read"), len(self.said(res))), ("complete", None, 1))

    def test_a_comment_in_stl_code(self):
        text = read(CONVEYOR).replace("      A     #Run;", "      A     #Run;  // held", 1)
        self.assertIn("// held", text)
        res = self.diff(".awl", text, text.replace("// held", "// kept"))
        self.assertEqual((res["coverage"]["status"], len(self.said(res))), ("complete", 1))

    def test_text_that_nothing_shows_is_named(self):
        # the reader lists the statement outside the block itself; without that, the comparison names the file
        for listed, want in ((pp.list_left_over, [0, 1]), (lambda *a: None, [1, 1])):
            with self.subTest(want), unittest.mock.patch.object(pp, "list_left_over", listed):
                res = self.diff(".st", self.ST, self.ST + "\nz := 2;\n")
                self.assertEqual(res["coverage"]["status"], "partial")
                self.assertEqual([len(res["not_read"][s]) for s in ("old", "new")], want)

    def test_no_words_when_the_text_is_the_same_or_the_change_is_shown(self):
        for new in (self.ST.replace("\n z", "\n   z"), self.ST.replace("z := 1", "z := 2").replace("line 1", "line 2")):
            res = self.diff(".st", self.ST, new)
            self.assertEqual((res["coverage"]["status"], self.said(res)), ("complete", []))


class PlcopenProperty(Case):
    def test_the_type_of_a_codesys_property(self):
        old = read(SORTER)
        a = 'name="IsBusy" ObjectId="2d3e4f5a-6b7c-4d8e-9f0a-1b2c3d4e5f6a">\n              <interface><returnType><BOOL />'
        self.assertIn(a, old)
        got = self.declarations(self.diff(".xml", old, old.replace(a, a.replace("BOOL", "INT"))))
        self.assertEqual(got, {("PROPERTY", "FB_Actuator.IsBusy"): [(["RETURN : BOOL"], ["RETURN : INT"])]})


class ExecutionOrder(Case):
    """An executionOrderId that changes the evaluation order is a change; a new number that keeps it is named."""

    def test_another_order_is_a_change(self):
        old = read(GANTRY)
        res = self.diff(".xml", old, old.replace('executionOrderId="1"', 'executionOrderId="7"'))
        self.assertEqual(res["summary"]["routines_changed"], 1)

    def test_other_numbers_in_the_same_order_are_named_and_no_change(self):
        old = read(GANTRY)
        res = self.diff(".xml", old, old.replace('executionOrderId="2"', 'executionOrderId="7"'))
        self.assertEqual((res["summary"]["routines_changed"], res["coverage"]["status"]), (0, "complete"))
        self.assertEqual(sum("same order" in x for x in res["not_compared"]), 1)
        self.assertEqual(sum("same order" in x for x in self.diff(".xml", old, old + "\n")["not_compared"]), 0)


if __name__ == "__main__":
    unittest.main()
