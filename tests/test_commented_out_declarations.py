"""A declaration commented out over several lines is not a declaration, in every format with text declarations.

The declaration reader goes line by line. A line inside a comment that began on an earlier line was read as code: a
variable commented out was still listed (so its removal was not reported), a changed comment was reported as changed
variables, and a declaration on the line a comment opens or closes on could be lost.
"""
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import diff_exports as de  # noqa: E402
import parse_project as pp  # noqa: E402

TC = '<?xml version="1.0" encoding="utf-8"?>\n<TcPlcObject Version="1.1.0.1">%s</TcPlcObject>\n'
# name: (file name, text with %s where the declarations go)
FORMATS = {
    "ST function block": ("F.st", "FUNCTION_BLOCK F\nVAR\n%sEND_VAR\na := 1;\nEND_FUNCTION_BLOCK\n"),
    "ST global list": ("G.st", "VAR_GLOBAL\n%sEND_VAR\n"),
    "ST structure": ("T.st", "TYPE T :\nSTRUCT\n%sEND_STRUCT\nEND_TYPE\n"),
    "CODESYS .exp": ("F.exp", "FUNCTION_BLOCK F\nVAR_INPUT\n%sEND_VAR\na := 1;\nEND_FUNCTION_BLOCK\n"),
    "SCL block": ("F.scl", 'FUNCTION_BLOCK "F"\nVAR\n%sEND_VAR\nBEGIN\n #a := 1;\nEND_FUNCTION_BLOCK\n'),
    "SCL data block": ("D.db", 'DATA_BLOCK "D"\nSTRUCT\n%sEND_STRUCT;\nBEGIN\nEND_DATA_BLOCK\n'),
    "SCL data type": ("T.udt", 'TYPE "T"\nSTRUCT\n%sEND_STRUCT;\nEND_TYPE\n'),
    "STL block": ("F.awl", "FUNCTION_BLOCK FB 1\nVAR\n%sEND_VAR\nBEGIN\nNETWORK\n      A     #a;\nEND_FUNCTION_BLOCK\n"),
    "TwinCAT block": ("F.TcPOU", TC % (
        '<POU Name="F" Id="{1}" SpecialFunc="None"><Declaration><![CDATA[FUNCTION_BLOCK F\nVAR\n%sEND_VAR]]>'
        "</Declaration><Implementation><ST><![CDATA[a := 1;]]></ST></Implementation></POU>")),
    "TwinCAT global list": ("G.TcGVL", TC % (
        '<GVL Name="G" Id="{1}"><Declaration><![CDATA[VAR_GLOBAL\n%sEND_VAR]]></Declaration></GVL>')),
    "TwinCAT structure": ("T.TcDUT", TC % (
        '<DUT Name="T" Id="{1}"><Declaration><![CDATA[TYPE T :\nSTRUCT\n%sEND_STRUCT\nEND_TYPE]]></Declaration></DUT>')),
}


def comments(o, c):
    """Declarations of a and b, with q (and r) commented out between the marks o and c."""
    return {
        "marks on their own lines": " a : INT;\n %s\n q : INT;\n r : BOOL := TRUE;\n %s\n b : INT;\n" % (o, c),
        "marks at the declarations": " a : INT;\n %sq : INT;\n r : INT;%s\n b : INT;\n" % (o, c),
        "opened after a declaration": " a : INT; %s old\n q : INT;\n %s\n b : INT;\n" % (o, c),
        "opened inside a declaration": " a : %s old\n q : INT;\n %s INT;\n b : INT;\n" % (o, c),
        "opened before a start value": " a : INT := %s old\n q : INT;\n %s 5;\n b : INT;\n" % (o, c),
        "closed before a declaration": " a : INT;\n %s\n q : INT;\n %s b : INT;\n" % (o, c),
        "nested": " a : INT;\n %s\n q : INT; %s was %s\n r : INT;\n %s\n b : INT;\n" % (o, o, c, c),
        "holds END_VAR": " a : INT;\n %s\n END_VAR\n VAR\n q : INT;\n %s\n b : INT;\n" % (o, c),
        "holds a structure": " a : INT;\n %s\n s : STRUCT\n q : INT;\n END_STRUCT;\n %s\n b : INT;\n" % (o, c),
        "holds an apostrophe": " a : INT;\n %s don't\n q : INT;\n %s\n b : INT;\n" % (o, c),
        "mark in a line comment": " a : INT;\n // %s\n b : INT;\n" % o,
    }


CASES = dict([("(* *) " + k, v) for k, v in comments("(*", "*)").items()] +
             [("/* */ " + k, v) for k, v in comments("/*", "*/").items()] +
             [("pragma", " a : INT;\n {attribute 'x'\n q : INT;\n }\n b : INT;\n"),
              ("mark in a string", " a : STRING := '(*';\n b : INT;\n")])


def project(name, text):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return pp.parse_file(path, pp.Ctx())


def names(pr):
    out = [m["name"] for r in pr.get("routines") or [] for s in r.get("interface") or [] for m in s["members"]]
    out += [t["name"] for t in pr.get("tags") or []]
    return out + [m["name"] for t in pr.get("data_types") or [] for m in t.get("members") or []]


def changes(old, new):
    """[(name, old, new)] of the interface changes between two texts of the ST function block."""
    name, text = FORMATS["ST function block"]
    res = de.compare([project(name, text % old)], [project(name, text % new)])
    return [(x["name"], x["old"], x["new"]) for c in res["routines"]["changed"] for x in c["interface"]]


class CommentedOut(unittest.TestCase):
    def test_every_comment_in_every_format(self):
        for fmt, (name, text) in FORMATS.items():
            for case, decls in CASES.items():
                with self.subTest(format=fmt, comment=case):
                    pr = project(name, text % decls)
                    self.assertEqual([n.split(".")[-1] for n in names(pr)], ["a", "b"])
                    self.assertFalse(pr.get("not_read"))

    def test_a_changed_comment_changes_no_variable(self):
        old = " a : INT;\n (*\n q : INT;\n *)\n b : INT;\n"
        new = " a : INT;\n (*\n q : REAL;\n r : BOOL;\n *)\n b : INT;\n"
        self.assertEqual(changes(old, new), [])

    def test_a_variable_commented_out_is_a_removal(self):
        old = " a : INT;\n q : INT;\n b : INT;\n"
        for o, c in (("(*", "*)"), ("/*", "*/")):
            with self.subTest(comment=o):
                self.assertEqual(changes(old, " a : INT;\n %s\n q : INT;\n %s\n b : INT;\n" % (o, c)),
                                 [("q", "VAR INT", None)])

    def test_a_description_over_several_lines_stays_with_its_variable(self):
        name, text = FORMATS["ST function block"]
        pr = project(name, text % " a : INT; (* the first\n   and second line *)\n b : INT; // of b\n")
        got = [(m["name"], m.get("description")) for m in pr["routines"][0]["interface"][0]["members"]]
        self.assertEqual(got, [("a", "the first and second line"), ("b", "of b")])

    def test_a_configuration(self):
        text = ("%s\nCONFIGURATION Old\nVAR_GLOBAL\n z : INT;\nEND_VAR\nEND_CONFIGURATION\n%s\n"
                "CONFIGURATION C\nVAR_GLOBAL\n a : INT; (* of a *)\n%s\n q : INT;\n%s\n b : INT;\nEND_VAR\n"
                "RESOURCE R ON PLC\n%s\nTASK T0(INTERVAL := T#10ms, PRIORITY := 1);\nPROGRAM P0 WITH T0 : Main;\n%s\n"
                "TASK T1(INTERVAL := T#20ms, PRIORITY := 2);\nPROGRAM P1 WITH T1 : Main;\nEND_RESOURCE\nEND_CONFIGURATION\n")
        for o, c in (("(*", "*)"), ("/*", "*/")):
            with self.subTest(comment=o):
                pr = project("C.st", text % ((o, c) * 3))
                self.assertEqual([(t["name"], t.get("description")) for t in pr["tags"]], [("a", "of a"), ("b", None)])
                self.assertEqual([(t["name"], t["programs"]) for t in pr["tasks"]], [("T1", ["Main"])])

    def test_the_number_of_lines_stays(self):
        for case, decls in CASES.items():
            with self.subTest(comment=case):
                self.assertEqual(pp.comments_on_one_line(decls).count("\n"), decls.count("\n"))

    def test_text_without_such_a_comment_is_unchanged(self):
        for text in (" a : INT; (* x *)\n b : INT; /* y */\n {p}\n c : STRING := 'a (* b';\n", " a : INT; (* open\n b : INT;\n"):
            self.assertEqual(pp.comments_on_one_line(text), text)

    def test_large_texts_take_linear_time(self):
        n = 40000
        for text in ("(*\n" * n, "/*\n" * n + "*/", "(*\n" * n + "*)\n" * n, "a : INT; (*\n*)\n" * n, "{\n" * n, "'(*\n" * n, "(* x *)\n" + "'$" * n, "(* x *)\n" + '"$' * n):
            start = time.time()
            pp.comments_on_one_line(text)
            self.assertLess(time.time() - start, 10, text[:12])


if __name__ == "__main__":
    unittest.main()
