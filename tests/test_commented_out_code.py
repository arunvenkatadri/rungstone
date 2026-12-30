"""Code commented out over several lines is not code for deps, check, motion, diff and review, and commenting code
out is a removal. Each reader is given a program with prose in a comment and the same program with code in it."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import dependency_map as dm  # noqa: E402
import diff_exports as de  # noqa: E402
import motion_check  # noqa: E402
import parse_project as pp  # noqa: E402
import portability  # noqa: E402
from _shared import textsniff  # noqa: E402

TC = ('<?xml version="1.0" encoding="utf-8"?>\n<TcPlcObject Version="1.1.0.1"><POU Name="Main" Id="{1}" '
      'SpecialFunc="None"><Declaration><![CDATA[PROGRAM Main\nVAR\n Motor : BOOL;\n Start : BOOL;\n Guard : BOOL;\n '
      'n : INT;\n m : INT;\nEND_VAR]]></Declaration><Implementation><ST><![CDATA[%s]]></ST></Implementation></POU>'
      '</TcPlcObject>\n')
FORMATS = {
    "ST": ("Main.st", "PROGRAM Main\nVAR\n Motor : BOOL;\n Start : BOOL;\n Guard : BOOL;\n n : INT;\n m : INT;\n"
                      "END_VAR\n%s\nEND_PROGRAM\n"),
    "SCL": ("Main.scl", 'FUNCTION_BLOCK "Main"\nVAR\n Motor : Bool;\n Start : Bool;\n Guard : Bool;\n n : Int;\n '
                        'm : Int;\nEND_VAR\nBEGIN\n%s\nEND_FUNCTION_BLOCK\n'),
    "TwinCAT": ("Main.TcPOU", TC),
}
MARKS = (("(*", "*)"), ("/*", "*/"))
OLD_CODE = "n := 5;\nm := 7;\nn := 6;\nMC_Power(Enable := TRUE);"


def bodies(o, c):
    """{case: (a body whose comment holds prose, the same with code in the comment)}, line for line."""
    prose = "\n".join("not in use" for _ in OLD_CODE.split("\n"))
    out = {}
    for case, form in (("own lines", "Motor := Start;\n%s\n@\n%s\nm := 1;" % (o, c)),
                       ("opened after code", "Motor := Start; %s old\n@\n%s\nm := 1;" % (o, c)),
                       ("closed before code", "Motor := Start;\n%s\n@\n%s m := 1;" % (o, c)),
                       ("nested", "Motor := Start;\n%s\n%s was %s\n@\n%s\nm := 1;" % (o, o, c, c)),
                       ("mark of the other kind", "Motor := Start;\n%s\n%s\n@\n%s\nm := 1; %s x %s" % (
                           o, "/*" if o == "(*" else "(*", c, "/*" if o == "(*" else "(*", "*/" if o == "(*" else "*)"))):
        out[case] = (form.replace("@", prose), form.replace("@", OLD_CODE))
    return out


def parsed(name, text):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return pp.parse_file(path, pp.Ctx())


def routine(pr):
    return pr["routines"][0]


def hunks(old, new, fmt="ST"):
    name, text = FORMATS[fmt]
    changed = de.compare([parsed(name, text % old)], [parsed(name, text % new)])["routines"]["changed"]
    return changed[0]["hunks"] if changed else []


def questions(old, new, fmt="ST"):
    name, text = FORMATS[fmt]
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for side, body in (("old", old), ("new", new)):
            os.mkdir(os.path.join(d, side))
            paths.append(os.path.join(d, side, name))
            with open(paths[-1], "w", encoding="utf-8") as f:
                f.write(text % body)
        p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone"), "review"] + paths + ["--json"],
                           capture_output=True, text=True, cwd=ROOT, timeout=120)
        return [q["question"] for q in json.loads(p.stdout)["questions"]]


class CommentedOutCode(unittest.TestCase):
    def each(self):
        for fmt, (name, text) in FORMATS.items():
            for o, c in MARKS:
                for case, (prose, code) in bodies(o, c).items():
                    yield "%s %s %s" % (fmt, o, case), fmt, parsed(name, text % prose), parsed(name, text % code)

    def test_the_readers_see_the_same_code(self):
        for case, fmt, prose, code in self.each():
            a, b = ["\n".join(x["text"] for x in routine(p)["lines"]) for p in (prose, code)]
            with self.subTest(case, reader="deps"):
                self.assertEqual(dm.strip_st(a, fmt == "SCL").split(), dm.strip_st(b, fmt == "SCL").split())
                self.assertNotIn("7", dm.strip_st(b, fmt == "SCL"))
                self.assertIn("m := 1", dm.strip_st(b, fmt == "SCL"))
            with self.subTest(case, reader="motion"):
                self.assertNotIn("MC_Power", motion_check.strip_comments(b))
                self.assertIn("m := 1", motion_check.strip_comments(b))
            with self.subTest(case, reader="check"):
                code_lines = portability.strip_code(b.split("\n"))
                self.assertEqual(len(code_lines), len(b.split("\n")))
                self.assertEqual("".join(code_lines).replace(" ", ""), "Motor:=Start;m:=1;")

    def test_a_changed_comment_asks_nothing(self):
        for o, c in MARKS:
            for case, (prose, code) in bodies(o, c).items():
                with self.subTest(case, comment=o):
                    self.assertEqual([h["writes"] for h in hunks(prose, code)], [[]])
        prose, code = bodies("(*", "*)")["own lines"]
        self.assertEqual(questions(prose, code), [])
        self.assertEqual(questions(code, prose), [])

    def test_an_interlock_commented_out_is_asked_about(self):
        old = "Motor := Start;\nIF NOT Guard THEN\n Motor := FALSE;\nEND_IF;\nn := 1;"
        for fmt in FORMATS:
            for o, c in MARKS:
                new = old.replace("IF NOT", o + "\nIF NOT").replace("END_IF;", "END_IF;\n" + c)
                with self.subTest(fmt, comment=o):
                    asked = questions(old, new, fmt)
                    self.assertTrue(any("`Guard` no longer appears" in q for q in asked), asked)
                    self.assertTrue(any("Logic that wrote `Motor` was removed" in q for q in asked), asked)

    def test_a_term_commented_out_is_asked_about(self):
        asked = questions("Motor := Start AND\n Guard\n ;\nn := 1;", "Motor := Start (* AND\n Guard\n *) ;\nn := 1;")
        self.assertTrue(any("`Guard` no longer appears" in q for q in asked), asked)

    def test_a_line_carries_its_code_only_under_such_a_comment(self):
        h = hunks("n := 1; (* a *)\nm := 2;", "n := 2; (* a *)\nm := 3; // (* b")
        self.assertFalse([x for x in h[0]["old"] + h[0]["new"] if "code" in x])

    def test_begin_in_a_comment_does_not_make_st_scl(self):
        name, text = FORMATS["ST"]
        for o, c in MARKS:
            pr = parsed(name, text % ("Motor := Start;\n%s\nBEGIN\nn := 5;\n%s\nm := 1;" % (o, c)))
            self.assertEqual((pr["format"], routine(pr)["language"]), ("iec-st", "ST"))

    def test_statement_list_in_a_comment_does_not_make_scl_stl(self):
        name, text = FORMATS["SCL"]
        for body in ("/*\n A #n;\n = #n;\n*/\n#Motor := #Start;", "/*\n/* x */\n A #n;\n = #n;\n*/\n#Motor := #Start;",
                     "(*\n(* x *)\n A #n;\n = #n;\n*)\n#Motor := #Start;"):
            self.assertEqual(routine(parsed(name, text % body))["language"], "SCL")

    def test_settle_comments(self):
        keep = ("a := 1; (* x *) b := 2; /* y */ // z", "s := 'x'; (* don't *)", "(* open (* x *) a := 1;", '"(*" := 1;')
        for text in keep:
            self.assertEqual(textsniff.settle_comments(text), text)
        for text, want in (("(* a (* b *) c *) d", " " * 17 + " d"), ("(* a /* b *) c /* d */", " " * 12 + " c /* d */"),
                           ("// (* a\nb (* c *)", " " * 7 + "\nb (* c *)"), ("s := '(*'; (* x *)", "s := '  '; (* x *)")):
            self.assertEqual(textsniff.settle_comments(text), want)

    def test_large_texts_take_linear_time(self):
        for text in ("(*\n" * 60000, "(* (* x *) *)\n" * 20000, "(* x\n" * 30000 + "*)" * 30000, "// (*\n" * 40000,
                     "'(*'\n" * 40000, "/* (*\n" * 30000, "'$" * 60000):
            start = time.time()
            textsniff.settle_comments(text)
            self.assertLess(time.time() - start, 10, text[:12])


if __name__ == "__main__":
    unittest.main()
