"""Inputs that repeat one thing thousands of times are read in time that grows with their size.

Long runs of blank lines, thousands of TYPE headers, thousands of equal lines in a routine that changed, thousands
of references, and blocks that never end each took time that grew with the square of the file (24 KB of blank lines:
29 s). The timed tests build such files, run the command in a child process, and give it a limit far above what it
now needs and far below what it took. The other tests compare each rewritten step with the plain one it replaced.
Statements nested thousands deep end in a message that says so, not in a traceback.

python3 -m unittest discover -s tests -p 'test_slow_inputs.py'
"""
import ast
import difflib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, PLC)

import dependency_map  # noqa: E402
import diff_exports  # noqa: E402
import lint  # noqa: E402
import line_match  # noqa: E402
import parse_project  # noqa: E402
import st_reader  # noqa: E402
import st_to_61499  # noqa: E402
import st_to_plcopen  # noqa: E402

LIMIT = 12      # seconds for one command, start of Python included
HEAD = "FUNCTION_BLOCK FB_A\nVAR\n  a : BOOL;\nEND_VAR\n"
TAIL = "\nEND_FUNCTION_BLOCK\n"


class Command(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def file(self, name, text):
        p = os.path.join(self.dir, name)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return p

    def run_script(self, script, *args, **kw):
        rc = kw.get("rc", 0)
        try:
            p = subprocess.run([sys.executable, os.path.join(PLC, script + ".py")] + list(args),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=LIMIT)
        except subprocess.TimeoutExpired:
            self.fail("%s did not finish in %d s" % (script, LIMIT))
        err = p.stderr.decode("utf-8", "replace")
        self.assertNotIn("Traceback", err, err[-600:])
        self.assertEqual(p.returncode, rc, err[-600:])
        return p.stdout.decode("utf-8")


class BlankLines(Command):
    """48 KB of blank lines, in each place a file can have them."""

    def texts(self, blank):
        return {
            "body.st": HEAD + "a := TRUE;" + blank + "a := FALSE;" + TAIL,
            "declarations.st": HEAD.replace("BOOL;", "BOOL;" + blank + "b : INT;") + "a := TRUE;" + TAIL,
            "between.st": blank + HEAD + "a := TRUE;" + TAIL + blank + HEAD.replace("FB_A", "FB_B") + TAIL,
            "no_end.st": "PROGRAM P\nVAR\n a : BOOL;\nEND_VAR\na := TRUE;\n" + blank + "PROGRAM Q\na := TRUE;\n",
            "configuration.st": "CONFIGURATION C\n" + blank + "RESOURCE R ON P\nTASK t(INTERVAL := T#1ms, PRIORITY := 1);"
                                + blank + "PROGRAM p1 WITH t : FB_A;\nEND_RESOURCE" + blank + "END_CONFIGURATION\n"
                                + HEAD + "a := TRUE;" + TAIL,
            "source.scl": 'FUNCTION_BLOCK "FB_A"' + blank + "VAR\n a : Bool;" + blank + "END_VAR" + blank + "BEGIN"
                          + blank + "#a := TRUE;" + blank + "END_FUNCTION_BLOCK\n",
            "source.awl": "FUNCTION_BLOCK FB 1\nVAR\n a : BOOL ;" + blank + "END_VAR" + blank + "BEGIN\nNETWORK" + blank
                          + "A I 0.0;\n= Q 0.0;" + blank + "END_FUNCTION_BLOCK\n",
        }

    def outline(self, out):
        """What was read, without file names and line numbers."""
        pr = json.loads(out)["projects"][0]
        return [(r["name"], r["language"], r.get("interface"), [l["text"] for l in r.get("lines") or [] if l["text"].strip()],
                 [n.get("refs") for n in r.get("networks") or []]) for r in pr["routines"]] + [
                     pr.get("tasks"), pr.get("tags"), pr.get("not_read"), pr["format"]]

    def test_parse(self):
        for unit in ("\n", " \t\n", "\r\n"):
            long, short = self.texts(unit * (48000 // len(unit))), self.texts(unit * 3)
            for name in long:
                if unit != "\n" and name not in ("body.st", "source.scl"):
                    continue
                with self.subTest(blank=unit, file=name):
                    got = self.outline(self.run_script("parse_project", self.file(name, long[name])))
                    self.assertEqual(got, self.outline(self.run_script("parse_project", self.file(name, short[name]))))

    def test_other_commands(self):
        p = self.file("a.st", self.texts("\n" * 48000)["body.st"])
        for script, args in (("st_to_plcopen", [p, "-o", os.path.join(self.dir, "a.xml")]), ("lint", [p]),
                             ("st_to_61499", [p, "-o", os.path.join(self.dir, "fbt")])):
            with self.subTest(script=script):
                self.run_script(script, *args)

    def test_same_statements_found(self):
        leave = re.compile(r"(?:^|[;:]|\b(?:THEN|ELSE|DO)\b)\s*(?:RETURN\s*;|(?:RET|TND)\s*\(|(?:JMP|GOTO)\s+[A-Za-z_]\w*\s*;)",
                           re.I | re.M)
        assign = re.compile(r"(?:^|(?<=[;\n])|(?<=\bTHEN)|(?<=\bELSE)|(?<=\bDO))\s*(#?[A-Za-z_][\w.]*)\s*(S=|R=|REF=)", re.I)
        rnd = random.Random(7)
        pieces = ["\n", "\n", " ", "\t", ";", ":", "THEN", "ELSE", "DO", "RETURN", "RET(", "JMP x", "x", "#y", "S=", "R="]
        for _ in range(8000):
            text = "".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 10)))
            self.assertEqual(bool(lint.LEAVE_RE.search(text)), bool(leave.search(text)), repr(text))
            self.assertEqual([(m.span(1), m.span(2)) for m in lint.SET_RESET_RE.finditer(text)],
                             [(m.span(1), m.span(2)) for m in assign.finditer(text)], repr(text))

    def test_script_blocks(self):
        code = ("import json, sys; sys.path.insert(0, %r); import parse_hmi; "
                "print(json.dumps([[s['line'], s['lines']] for n, t in json.load(sys.stdin) "
                "for s in parse_hmi.parse_script_file(n, t)]))") % os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts")
        # the lines of each block as main (f553612) gives them: from the first blank line above it, in Python from def
        for name, text, want in (
                ("a.py", "x = 1\n\n\ndef f():\n    pass\n\n\ndef g():\n    pass\n", [[1, 4], [4, 5], [8, 3]]),
                ("a.vbs", "Dim x\n\n\n  Sub A()\n x = 1\nEnd Sub\n\nSub B()\nEnd Sub\n", [[1, 2], [2, 5], [7, 3]]),
                ("a.js", "\n\nfunction a() {}\n\n function b() {}\n", [[1, 4], [4, 3]])):
            p = subprocess.run([sys.executable, "-c", code], input=json.dumps([[name, text]]).encode("utf-8"),
                               stdout=subprocess.PIPE, timeout=LIMIT)
            self.assertEqual(json.loads(p.stdout.decode("utf-8")), want, name)

    def test_no_multiline_pattern_starts_with_any_white_space(self):
        """^\\s* in a multi-line pattern reads a run of blank lines again from each of its lines. Such a pattern
        starts with ^[^\\S\\n]* instead: the white space of its own line only."""
        found = []
        folders = [os.path.join(ROOT, "skills", s, "scripts") for s in os.listdir(os.path.join(ROOT, "skills"))]
        for folder in folders + [os.path.join(ROOT, "shared", "py"), os.path.join(ROOT, "rungstone")]:
            for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
                if not name.endswith(".py"):
                    continue
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
                    names = [n.attr for a in call.args[1:] + [k.value for k in call.keywords]
                             for n in ast.walk(a) if isinstance(n, ast.Attribute)]
                    text = "".join(n.value for n in ast.walk(call) if isinstance(n, ast.Constant)
                                   and isinstance(n.value, str))
                    multi = "M" in names or "MULTILINE" in names or re.match(r"\(\?[a-z]*m[a-z]*\)", text)
                    if multi and re.search(r"\^(?:\(\?:|\()?\\s[*+]", text):
                        found.append("%s:%d" % (name, call.lineno))
        self.assertEqual(found, [])


class TypeHeaders(Command):
    def test_parse_and_compare(self):
        a = self.file("a.st", "TYPE T :\n" * 5300 + HEAD + "a := TRUE;" + TAIL)
        b = self.file("b.st", "TYPE T :\n" * 5300 + HEAD + "a := FALSE;" + TAIL)
        out = json.loads(self.run_script("parse_project", a))
        self.assertEqual(len(out["projects"][0]["data_types"]), 5300)
        self.run_script("diff_exports", a, b, "-o", os.path.join(self.dir, "o.json"))

    def test_gap_above_a_header(self):
        old = re.compile(r"(?:^[ \t]*(?:\{[^{}\n]*\}|//[^\n]*|\(\*(?:(?!\*\))[^\n])*\*\))?[ \t\r]*\n)+\Z", re.M)
        rnd = random.Random(3)
        pieces = ["\n", "\n", "\n", " ", "\t", "\r\n", "{p}", "{p", "}", "// c", "(* c *)", "(* c", "*)", "x", "TYPE T :"]
        for _ in range(8000):
            text = "".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 9)))
            text += "\n" if text else ""
            m = old.search(text)
            self.assertEqual(parse_project.lead_above(text, len(text)), len(m.group(0)) if m else 0, repr(text))

    def test_unique_key(self):
        d, numbers = {}, {}
        for k in ["x", "x", "y", "x", "y (2)", "y", "x (5)", "x", "x"]:
            d[diff_exports.unique_key(d, k, numbers)] = 1
        self.assertEqual(list(d), ["x", "x (2)", "y", "x (3)", "y (2)", "y (3)", "x (5)", "x (4)", "x (6)"])


class RepeatedLines(Command):
    def test_compare(self):
        same = "a := NOT a;\n" * 2000
        a = self.file("a.st", HEAD + same + "a := TRUE;\n" + same + TAIL)
        b = self.file("b.st", HEAD + same + "a := FALSE;\n" + same + TAIL)
        o = os.path.join(self.dir, "o.json")
        self.run_script("diff_exports", a, b, "-o", o)
        with open(o, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("a := FALSE;", text)

    def test_matching_30000_lines(self):
        code = ("import sys; sys.path.insert(0, %r); import line_match; s = ['x'] * 15000; "
                "m = line_match.LineMatcher(s + ['old'] + s, s + ['new'] + s); "
                "assert m.get_opcodes() == [('equal', 0, 15000, 0, 15000), ('replace', 15000, 15001, 15000, 15001), "
                "('equal', 15001, 30001, 15001, 30001)]") % PLC
        try:
            self.assertEqual(subprocess.run([sys.executable, "-c", code], timeout=LIMIT).returncode, 0)
        except subprocess.TimeoutExpired:
            self.fail("not finished in %d s" % LIMIT)

    def test_same_opcodes_as_difflib(self):
        rnd = random.Random(5)
        for n in range(3000):
            letters = "ab" if n % 2 else "abcdefgh"
            a = [rnd.choice(letters) for _ in range(rnd.randint(0, 30))]
            b = [rnd.choice(letters) for _ in range(rnd.randint(0, 30))]
            if n % 3 == 0:
                b = a[:len(a) // 2] + b[:3] + a[len(a) // 2 + 1:]
            want = difflib.SequenceMatcher(None, a, b, autojunk=False)
            for limit in (0, 2, line_match.SCAN_LIMIT):
                got = line_match.LineMatcher(a, b)
                got.scan_limit = limit
                self.assertEqual(got.get_opcodes(), want.get_opcodes())
                self.assertEqual(got.ratio(), want.ratio())


class References(Command):
    def test_dependency_map_and_lint(self):
        p = self.file("a.st", HEAD + "(* x\n" * 40000 + TAIL)
        self.run_script("dependency_map", "--plc", p)
        self.run_script("lint", p)

    def test_line_at(self):
        offsets = [(0, 7), (4, 8), (5, 9), (20, 12)]
        self.assertEqual([dependency_map.line_at(p, offsets) for p in (0, 3, 4, 5, 6, 19, 20, 99)],
                         [7, 7, 8, 9, 9, 9, 12, 12])
        self.assertEqual(dependency_map.line_at(3, []), 0)
        self.assertEqual(dependency_map.line_at(1, [(2, 5), (4, 6)]), 5)

    def test_what_is_next_to_an_operand(self):
        text = "t1 ( IN  :=\n a , Q\n =>  b ) ;\nc \n:= d;\ne : f(g);\nx S= y;"
        self.assertEqual(dependency_map.refs_from_st(text, True, set()), [
            ("t1", "write", "call"), ("a", "read", "expr"), ("b", "write", "output-param"), ("c", "write", "assign"),
            ("d", "read", "expr"), ("e", "read", "expr"), ("g", "read", "expr"), ("x", "write", "assign"),
            ("S", "read", "expr"), ("y", "read", "expr")])


OLD_POU = re.compile(r"^\s*(PROGRAM|FUNCTION_BLOCK|FUNCTION)\s+(\w+)\s*(?::\s*(\w+))?(.*?)^\s*END_\1\b", re.S | re.M | re.I)
OLD_FBT_POU = re.compile(r"^\s*(PROGRAM|FUNCTION_BLOCK)\s+(\w+)(.*?)^\s*END_\1\b", re.S | re.M | re.I)
OLD_TYPE = re.compile(r"^\s*TYPE\b(.*?)^\s*END_TYPE\b", re.S | re.M | re.I)
OLD_CONFIG = re.compile(r"^\s*CONFIGURATION\s+(\w+)(.*?)^\s*END_CONFIGURATION\b", re.S | re.M | re.I)


class Blocks(Command):
    def test_blocks_without_an_end(self):
        for script, words in (("st_to_plcopen", ("TYPE", "CONFIGURATION C", "PROGRAM P", "FUNCTION F : INT")),
                              ("st_to_61499", ("PROGRAM P", "FUNCTION_BLOCK P"))):
            for word in words:
                with self.subTest(script=script, word=word):
                    p = self.file("a.st", HEAD + "a := TRUE;" + TAIL + (word + "\n") * (96000 // len(word)))
                    self.run_script(script, p, "-o", os.path.join(self.dir, script + word.split()[0]))
        p = self.file("s.st", "TYPE\n" + "T : STRUCT\n" * 9000 + "END_TYPE\n" + HEAD + TAIL)
        self.run_script("st_to_plcopen", p, "-o", os.path.join(self.dir, "s.xml"))

    def test_simulate(self):
        block = 'FUNCTION_BLOCK "FB_A"\nVAR\n  a : Bool := TRUE;\nEND_VAR\nBEGIN\n  #a := FALSE;\nEND_FUNCTION_BLOCK\n'
        s = self.file("s.json", json.dumps({"scan_ms": 10, "scenarios": [
            {"name": "s", "steps": [{"at_ms": 0, "set": {}}], "duration_ms": 20, "record": ["a"]}]}))
        self.run_script("simulate", "run", "--program", self.file("a.scl", block + "PROGRAM P\n" * 9600),
                        "--entry", "FB_A", "--scenarios", s)

    def test_blank_lines_above_a_configuration_in_a_body(self):
        """The configuration goes with the blank lines above it, so they do not stay in the body."""
        text = "FUNCTION F.\n\nCONFIGURATION C\nEND_CONFIGURATION;\nEND_FUNCTION"
        xml = st_to_plcopen.convert(text)[0]
        self.assertIn("<xhtml:p><![CDATA[.\n;]]></xhtml:p>", xml)
        rnd = random.Random(10)
        pieces = ["CONFIGURATION C", "END_CONFIGURATION", "\n", "\n", "\n", " ", "\t", "\r\n", "\x0b", "x := 1;", "(* c *)"]
        for _ in range(8000):
            text = "".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 14)))
            m = OLD_CONFIG.search(text)
            self.assertEqual(st_to_plcopen.without_configuration(text, st_to_plcopen.CONFIG_RE.search(text)),
                             text[:m.start()] + text[m.end():] if m else text, repr(text))

    def test_same_blocks(self):
        rnd = random.Random(9)
        for kinds, old, new in (
                (("PROGRAM P", "END_PROGRAM", "FUNCTION F", "END_FUNCTION", "FUNCTION_BLOCK B", "END_FUNCTION_BLOCK",
                  " : INT", "program q"), OLD_POU, st_to_plcopen.pou_blocks),
                (("PROGRAM P", "END_PROGRAM", "FUNCTION_BLOCK B", "END_FUNCTION_BLOCK"), OLD_FBT_POU,
                 st_to_61499.pou_blocks),
                (("TYPE", "END_TYPE", "T : INT;"), OLD_TYPE, st_to_plcopen.type_blocks),
                (("CONFIGURATION C", "END_CONFIGURATION"), OLD_CONFIG, st_to_plcopen.configuration_blocks)):
            pieces = list(kinds) * 2 + ["\n"] * 6 + [" ", "  ", "\t", "x := 1;", "\r\n"]
            for _ in range(6000):
                text = "".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 14)))
                self.assertEqual([m.groups() for m in old.finditer(text)], list(new(text)), repr(text))


class Nesting(Command):
    """A statement nested thousands deep: the command finishes and says which routine was not read, and why."""

    N = 3000

    def texts(self):
        n = self.N
        return {"calls": "a := " + "f(" * n + "a" + ")" * n + ";", "open calls": "f(\n" * n,
                "indexes": "a := " + "a[" * n + "1" + "]" * n + ";", "NOT": "a := " + "NOT " * n + "a;",
                "brackets": "a := " + "(" * n + "a" + ")" * n + ";\n" + "a := TRUE;\n" * 30,
                "IF": "IF a THEN\n" * n + "a := TRUE;\n" + "END_IF;\n" * n}

    def test_parse(self):
        for name, body in self.texts().items():
            with self.subTest(nested=name):
                out = json.loads(self.run_script("parse_project", self.file("a.st", HEAD + body + TAIL)))
                text = json.dumps(out["projects"][0])
                self.assertIn("nested too deeply", text)
                self.assertIn("line ", text)
                self.assertNotIn('"lines"', text)
                self.assertNotEqual(out["coverage"]["status"], "complete")

    def test_other_commands(self):
        a = self.file("a.st", HEAD + self.texts()["brackets"] + TAIL)
        b = self.file("b.st", HEAD + "a := TRUE;" + TAIL)
        for args in (["diff_exports", a, b, "-o", os.path.join(self.dir, "o.json")], ["dependency_map", "--plc", a],
                     ["lint", a], ["motion_check", a]):
            with self.subTest(script=args[0]):
                self.run_script(*args)

    def test_reader(self):
        deep = "(" * self.N + "1" + ")" * self.N
        for read in (lambda: st_reader.parse_st("a := " + deep + ";"), lambda: st_reader.parse_expr(deep),
                     lambda: st_reader.read_statements("a := " + deep + ";")):
            with self.assertRaises(st_reader.NestedTooDeep) as c:
                read()
            self.assertIn("nested too deeply", str(c.exception))
        self.assertTrue(issubclass(st_reader.NestedTooDeep, st_reader.NotRun))

    def test_ordinary_nesting_is_read(self):
        self.assertTrue(st_reader.reads_as_st("a := " + "(" * 40 + "b" + ")" * 40 + ";"))


if __name__ == "__main__":
    unittest.main()
