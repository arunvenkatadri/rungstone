"""Declarations that name several variables (a, b : BOOL := TRUE;). Every name is a declared variable, so a change to
its type, its start value or the names themselves is found, and the file reads as the same file with one declaration
per name. A declaration line of a form that is not read is listed as not read. All text here is written for
Rungstone."""
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, SCRIPTS)

import diff_exports as de  # noqa: E402
import parse_project as pp  # noqa: E402
import review_change  # noqa: E402
import simulate as sim  # noqa: E402
import st_to_plcopen  # noqa: E402

TC = '<?xml version="1.0" encoding="utf-8"?>\n<TcPlcObject Version="1.1.0.1">%s</TcPlcObject>\n'


def fb(section):
    return "x.st", ("FUNCTION_BLOCK FB_X\n" + section + "\n%s\nEND_VAR\nVAR\n  z : BOOL;\nEND_VAR\nz := TRUE;\n"
                    "END_FUNCTION_BLOCK\n")


# each place a declaration can stand: file name, text around it
PLACES = {
    "ST VAR_INPUT": fb("VAR_INPUT"), "ST VAR_OUTPUT": fb("VAR_OUTPUT"), "ST VAR_IN_OUT": fb("VAR_IN_OUT"),
    "ST VAR": fb("VAR"), "ST VAR RETAIN": fb("VAR RETAIN"), "ST VAR CONSTANT": fb("VAR CONSTANT"),
    "ST global list": ("g.st", "VAR_GLOBAL\n%s\nEND_VAR\n"),
    "ST configuration": ("c.st", "CONFIGURATION C\nVAR_GLOBAL\n%s\nEND_VAR\nRESOURCE R ON PLC\n"
                                 "TASK T(INTERVAL := T#10ms, PRIORITY := 1);\nPROGRAM p WITH T : Main;\nEND_RESOURCE\n"
                                 "END_CONFIGURATION\nPROGRAM Main\nVAR\n z : BOOL;\nEND_VAR\nz := TRUE;\nEND_PROGRAM\n"),
    "ST struct": ("t.st", "TYPE ST_X :\nSTRUCT\n%s\n z : BOOL;\nEND_STRUCT\nEND_TYPE\n"),
    "SCL block": ("x.scl", 'FUNCTION_BLOCK "FB_X"\nVERSION : 0.1\nVAR_INPUT\n%s\nEND_VAR\nVAR\n z : Bool;\nEND_VAR\n'
                           'BEGIN\n #z := TRUE;\nEND_FUNCTION_BLOCK\n'),
    "SCL data type": ("t.udt", 'TYPE "U_X"\nVERSION : 0.1\n STRUCT\n%s\n z : Bool;\n END_STRUCT;\nEND_TYPE\n'),
    "SCL data block": ("d.db", 'DATA_BLOCK "D"\nVERSION : 0.1\n STRUCT\n%s\n z : Bool;\n END_STRUCT;\nBEGIN\n'
                               'END_DATA_BLOCK\n'),
    "STEP 7 STL block": ("s.awl", "FUNCTION_BLOCK FB 1\nTITLE =\nVERSION : 0.1\nVAR_INPUT\n%s\nEND_VAR\nVAR\n"
                                  " z : BOOL ;\nEND_VAR\nBEGIN\nNETWORK\nTITLE =\n      A     #z;\n      =     #z;\n"
                                  "END_FUNCTION_BLOCK\n"),
    "TwinCAT POU": ("FB_X.TcPOU", TC % ('<POU Name="FB_X" Id="{1}" SpecialFunc="None"><Declaration><![CDATA['
                                        'FUNCTION_BLOCK FB_X\nVAR_INPUT\n%s\nEND_VAR\nVAR\n z : BOOL;\nEND_VAR\n]]>'
                                        '</Declaration><Implementation><ST><![CDATA[z := TRUE;]]></ST>'
                                        '</Implementation></POU>')),
    "TwinCAT method": ("FB_Y.TcPOU", TC % ('<POU Name="FB_Y" Id="{1}" SpecialFunc="None"><Declaration><![CDATA['
                                           'FUNCTION_BLOCK FB_Y]]></Declaration><Implementation><ST><![CDATA[]]></ST>'
                                           '</Implementation><Method Name="M" Id="{2}"><Declaration><![CDATA['
                                           'METHOD M : BOOL\nVAR_INPUT\n%s\nEND_VAR]]></Declaration><Implementation>'
                                           '<ST><![CDATA[M := TRUE;]]></ST></Implementation></Method></POU>')),
    "TwinCAT interface": ("I_X.TcIO", TC % ('<Itf Name="I_X" Id="{1}"><Declaration><![CDATA[INTERFACE I_X]]>'
                                            '</Declaration><Method Name="M" Id="{2}"><Declaration><![CDATA['
                                            'METHOD M : BOOL\nVAR_INPUT\n%s\nEND_VAR]]></Declaration></Method></Itf>')),
    "TwinCAT global list": ("G.TcGVL", TC % ('<GVL Name="G" Id="{1}"><Declaration><![CDATA[VAR_GLOBAL\n%s\nEND_VAR\n'
                                             ']]></Declaration></GVL>')),
    "TwinCAT data type": ("D.TcDUT", TC % ('<DUT Name="D" Id="{1}"><Declaration><![CDATA[TYPE D :\nSTRUCT\n%s\n'
                                           ' z : BOOL;\nEND_STRUCT\nEND_TYPE\n]]></Declaration></DUT>')),
}


def questions(old, new):
    """The text of the questions review asks about two files (in this process)."""
    (po, oo), (pn, on) = de.load_side([old], [])[:2], de.load_side([new], [])[:2]
    return "\n".join(str(x["question"]) for x in review_change.review(de.compare(po, pn, 1, oo, on))["questions"])


def put(folder, side, place, decl):
    name, text = PLACES[place]
    d = os.path.join(folder, side)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text.replace("%s", decl))
    return p


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=300)
    return p.returncode, p.stdout


def named_changes(res):
    """{name: (old, new)} for every variable, tag and member the comparison says changed (None: not there)."""
    out = {}
    for t in res["tags"]["added"]:
        out[t["name"]] = (None, t["data_type"])
    for t in res["tags"]["removed"]:
        out[t["name"]] = (t["data_type"], None)
    for t in res["tags"]["changed"]:
        c = t["changes"].get("data_type")
        out[t["name"]] = (c["old"], c["new"]) if c else "other"
    for d in res["data_types"]["changed"]:
        for m in d["members"]:
            out[m["name"]] = (m["old"], m["new"])
    for r in res["routines"]["changed"]:
        for i in r["interface"]:
            word = [x.split(" ", 1)[1] if x and x.startswith("VAR") else x for x in (i["old"], i["new"])]
            out[i["name"]] = tuple(word)
    return {k.replace('"D".', ""): v for k, v in out.items()}


def decls(body, head="VAR_INPUT"):
    return [(s, d) for s, d in pp.parse_decls("%s\n%s\nEND_VAR\n" % (head, body), keep_text=True)]


class EveryNameIsDeclared(unittest.TestCase):
    """The declaration as a list reads as one declaration per name."""
    FORMS = [
        ("a, b : BOOL;", "a : BOOL;\nb : BOOL;"),
        ("a,b:BOOL;", "a:BOOL;\nb:BOOL;"),
        ("a, b, c : INT := 5; // shared", "a : INT := 5; // shared\nb : INT := 5; // shared\nc : INT := 5; // shared"),
        ("a, b : REAL := 1.5; (* shared *)", "a : REAL := 1.5; (* shared *)\nb : REAL := 1.5; (* shared *)"),
        ("a, b AT %IX0.0 : BOOL;", "a AT %IX0.0 : BOOL;\nb AT %IX0.0 : BOOL;"),
        ("a AT %IX0.0, b AT %IX0.1 : BOOL;", "a AT %IX0.0 : BOOL;\nb AT %IX0.1 : BOOL;"),
        ("a AT %I*, b : BOOL;", "a AT %I* : BOOL;\nb : BOOL;"),
        ("a, (* first, second : X; *) b : BOOL;", "a : BOOL;\nb : BOOL;"),
        ("a, // one\nb, // two\nc // three\n: BOOL;", "a : BOOL;\nb : BOOL;\nc : BOOL;"),
        ("a\n, b\n : BOOL;", "a : BOOL;\nb : BOOL;"),
        ("a, b :\n BOOL\n := TRUE;", "a :\n BOOL\n := TRUE;\nb :\n BOOL\n := TRUE;"),
        ("{attribute 'hide'}\na, b : BOOL;", "{attribute 'hide'}\na : BOOL;\nb : BOOL;"),
        ("{attribute 'hide'} a, b : BOOL;", "a : BOOL;\nb : BOOL;"),
        ("a {attribute 'x'}, b {attribute 'y'} : BOOL;", "a : BOOL;\nb : BOOL;"),
        ('"a", "b, c : D" : BOOL;', '"a" : BOOL;\n"b, c : D" : BOOL;'),
        ("a, b : STRING := 'x;y, z : INT';", "a : STRING := 'x;y, z : INT';\nb : STRING := 'x;y, z : INT';"),
        ("a, b : ARRAY[1..2, 0..1] OF INT := [1,\n 2];",
         "a : ARRAY[1..2, 0..1] OF INT := [1,\n 2];\nb : ARRAY[1..2, 0..1] OF INT := [1,\n 2];"),
        ("a, b : (Idle, Run) := Idle;", "a : (Idle, Run) := Idle;\nb : (Idle, Run) := Idle;"),
        ("a, b : TON;", "a : TON;\nb : TON;"),
        ("a, b : BOOL; c, d : INT;", "a : BOOL;\nb : BOOL;\nc : INT;\nd : INT;"),
        ("a, b : STRUCT\n m, n : INT;\n q : REAL;\nEND_STRUCT;",
         "a : STRUCT\n m : INT;\n n : INT;\n q : REAL;\nEND_STRUCT;\n"
         "b : STRUCT\n m : INT;\n n : INT;\n q : REAL;\nEND_STRUCT;"),
        ("a, b : ARRAY[0..1] OF STRUCT\n c, d : STRUCT\n  m : INT;\n END_STRUCT;\nEND_STRUCT;",
         "\n".join("%s : ARRAY[0..1] OF STRUCT\n c : STRUCT\n  m : INT;\n END_STRUCT;\n d : STRUCT\n  m : INT;\n"
                   " END_STRUCT;\nEND_STRUCT;" % n for n in "ab")),
    ]

    def test_reads_as_written_apart(self):
        for form, apart in self.FORMS:
            with self.subTest(form=form):
                got = decls(form + "\nlast : REAL;")
                self.assertEqual([d["name"] for _, d in got][-1], "last")
                self.assertGreater(len(got), 2)
                self.assertEqual(got, decls(apart + "\nlast : REAL;"))

    def test_block_on_one_line(self):
        self.assertEqual([(s, d["name"], d["data_type"]) for s, d in pp.parse_decls(
            "VAR_INPUT a, b : BOOL; END_VAR VAR c, d : INT := 2; END_VAR".replace("END_VAR ", "END_VAR\n"))],
            [("VAR_INPUT", "a", "BOOL"), ("VAR_INPUT", "b", "BOOL"), ("VAR", "c", "INT"), ("VAR", "d", "INT")])

    def test_qualifiers_belong_to_every_name(self):
        for head, key in (("VAR RETAIN", "retain"), ("VAR CONSTANT", "constant"), ("VAR PERSISTENT", "persistent")):
            self.assertEqual([d.get(key) for _, d in decls("a, b : INT := 1;", head)], [True, True], head)

    def test_other_text_with_commas_is_not_a_declaration(self):
        for text in ("x : INT := MAX(a, b);", "x : ST_P := (p := 1, q := 2);", "(* a, b : BOOL; *) x : INT;",
                     "x : STRING := 'a, b : BOOL;';", "x : (A,\n B,\n C);", "// a, b : BOOL;\nx : INT;",
                     "(*\n a, b : BOOL;\n*)\nx : INT;"):
            with self.subTest(text=text):
                self.assertEqual([d["name"] for _, d in decls(text)], ["x"])
        body = "FUNCTION_BLOCK F\nVAR\n s : INT;\nEND_VAR\nCASE s OF\n A, B : s := 1;\nEND_CASE\nEND_FUNCTION_BLOCK\n"
        self.assertEqual(pp.split_name_lists(body), body)

    def test_random_lists(self):
        """Lists written at random read as the same declarations written apart."""
        rnd = random.Random(20261229)
        types = ["BOOL", "INT := 3", "ARRAY[0..3] OF REAL", "STRING(20) := 'a, b : c;'", "TON", "ST_A := (p := 1, q := 2)"]
        gaps = ["", " ", "\n", " (* n, m : BOOL; *) ", " // k : INT;\n", " {attribute 'x'} ", "\t"]
        for _ in range(400):
            listed, apart, n = [], [], 0
            for _ in range(rnd.randint(1, 5)):
                names = ["v%d" % (n + i) for i in range(rnd.randint(1, 4))]
                n += len(names)
                t, note = rnd.choice(types), rnd.choice(["", " // note", " (* note *)"])
                if len(names) == 1:
                    listed.append("%s : %s;%s" % (names[0], t, note))
                else:
                    listed.append("".join(x + rnd.choice(gaps) + ("," + rnd.choice(gaps) if x != names[-1] else "")
                                          for x in names) + ": %s;%s" % (t, note))
                apart += ["%s : %s;%s" % (x, t, note) for x in names]
            keep = lambda ds: [(s, {k: v for k, v in d.items() if k != "_text"}) for s, d in ds]  # noqa: E731
            self.assertEqual(keep(decls("\n".join(listed))), keep(decls("\n".join(apart))), "\n".join(listed))


class EveryPlace(unittest.TestCase):
    """Changes to a list, in every place a declaration can stand."""
    CHANGES = {
        "type": ("a, b : BOOL;", "a, b : INT;", {"a": ("BOOL", "INT"), "b": ("BOOL", "INT")}),
        "name added": ("a, b : BOOL;", "a, b, c : BOOL;", {"c": (None, "BOOL")}),
        "name removed": ("a, b, c : BOOL;", "a, b : BOOL;", {"c": ("BOOL", None)}),
        "down to one name": ("a, b : BOOL;", "a : BOOL;", {"b": ("BOOL", None)}),
        "start value": ("a, b : INT := 1;", "a, b : INT := 2;", {}),
        "split": ("a, b : BOOL := TRUE;", "a : BOOL := TRUE;\n  b : BOOL := TRUE;", {}),
        "joined": ("a : BOOL;\n  b : BOOL;", "a, b : BOOL;", {}),
        "one name moved to another type": ("a, b : BOOL;", "a : BOOL;\n  b : INT;", {"b": ("BOOL", "INT")}),
    }

    def test_diff(self):
        with tempfile.TemporaryDirectory() as t, ThreadPoolExecutor(4) as pool:
            jobs = []
            for i, place in enumerate(PLACES):
                for j, (what, (x, y, want)) in enumerate(self.CHANGES.items()):
                    d = os.path.join(t, "%d_%d" % (i, j))
                    jobs.append((place, what, want, pool.submit(
                        cli, "diff", put(d, "v1", place, "  " + x), put(d, "v2", place, "  " + y), "--json")))
            for place, what, want, job in jobs:
                with self.subTest(place=place, change=what):
                    rc, out = job.result()
                    self.assertEqual(rc, 1)
                    res = json.loads(out)
                    self.assertEqual(res["coverage"]["status"], "complete", res["coverage"])
                    got = named_changes(res)
                    if place == "TwinCAT interface":   # a method's parameters are its one signature
                        self.assertEqual(set(got), {"METHOD M"} if want else set())
                        continue
                    self.assertEqual(got, want)
                    if what in ("start value", "split", "joined"):
                        self.assertEqual(len(res["declarations"]), 1)   # the lines themselves are shown

    def test_review_asks_as_for_declarations_apart(self):
        """review asks about each name's start value and type, and asks nothing about a split."""
        cases = [("ST VAR", "a, b : INT := 1;", "a, b : INT := 2;", {"a", "b"}, "Initial value of `%s` changed (1 -> 2)"),
                 ("ST VAR", "a, b : INT := 1;", "a : INT := 1;\n  b : INT := 2;", {"b"}, "Initial value of `%s` changed (1 -> 2)"),
                 ("TwinCAT global list", "a, b : BOOL;", "a, b : INT;", {"a", "b"}, "`%s` changed type from BOOL to INT"),
                 ("ST struct", "a, b : INT;", "a, b : SINT;", {"ST_X.a", "ST_X.b"}, "`%s` changed type from INT to SINT"),
                 ("ST VAR", "a, b : INT := 1;", "a : INT := 1;\n  b : INT := 1;", set(), ""),
                 ("TwinCAT global list", "a, b : INT := 1;", "a : INT := 1;\n  b : INT := 1;", set(), "")]
        for place, x, y, names, text in cases:
            with self.subTest(place=place, old=x, new=y), tempfile.TemporaryDirectory() as t:
                a, b = put(t, "v1", place, x), put(t, "v2", place, y)
                rc, out = cli("review", a, b)
                self.assertEqual(rc, 1 if names else 0)
                self.assertEqual(sorted(re.findall(r"Initial value of `([^`]*)`|`([^`]*)` changed type", out)) != [], bool(names))
                for n in names:
                    self.assertIn(text % n, out)
                self.assertEqual(cli("what-changed", a, b)[0], 1)


    def test_start_value_questions_in_every_place(self):
        """A list over several lines, and a declaration with a pragma, an attribute or a comment beside its name, get
        the question each name written plainly gets."""
        forms = [("a,\nb : INT := 1;", "ab"), ("a, // first\nb // second\n : INT := 1;", "ab"), ("a, b : INT\n := 1;", "ab"),
                 ("a,\nb,\nc : INT := 1; // three", "abc"), ("a (* x; y : INT := 1; *),\nb : INT := 1;", "ab"),
                 ("{attribute 'x' := '3'} a : INT := 1;", "a"), ("a { ExternalWritable := 'False'} : INT := 1;", "a"),
                 ("a (* note *) : INT := 1;", "a"), ("a :\n INT := 1;", "a")]
        with tempfile.TemporaryDirectory() as t:
            for i, place in enumerate(PLACES):
                for j, (x, names) in enumerate(forms):
                    d = os.path.join(t, "%d_%d" % (i, j))
                    y = x.replace("INT := 1;", "INT := 2;").replace("\n := 1;", "\n := 2;").replace("INT := 2; *", "INT := 1; *")
                    with self.subTest(place=place, form=x):
                        asked = questions(put(d, "v1", place, x), put(d, "v2", place, y))
                        self.assertEqual(sorted(re.findall(r"Initial value of `([^`]*)` changed \(1 -> 2\)", asked)), list(names))

    def test_attention_names_of_a_list_over_several_lines(self):
        x = "bEStop,\nbOther : BOOL := TRUE;\nbGuard : BOOL;"
        with tempfile.TemporaryDirectory() as t:
            out = cli("what-changed", put(t, "v1", "ST VAR", x), put(t, "v2", "ST VAR", x.replace("TRUE", "FALSE")))[1]
        attention = out[out.lower().index("attention"):]
        self.assertIn("bEStop", attention)
        self.assertNotIn("bGuard", attention)

    def test_no_question_about_a_neighbour(self):
        for x, y, want in (
                ("a : INT := 1; b : INT := 5;", "a : INT := 2; b : INT := 5;", ["a"]),
                ("a : INT := 1;\nb : INT := 5;", "a : INT := 1;\nc : INT := 7;\nb : INT := 5;", []),
                ("a,\nb : INT := 5;", "a,\nc,\nb : INT := 5;", []), ("a : INT\nb : INT := 1;", "a : INT\nb : INT := 2;", ["b"]),
                ("a : ARRAY[0..1] OF INT := [1,\n2];", "a : ARRAY[0..1] OF INT := [1,\n3];", ["a"]),
                ("a : TON(PT := T#1s);", "a : TON(PT := T#2s);", ["a"]),
                ("e : (r, s) := r;", "e : (r, s) := s;", ["e"]), ("e : (r := 1, s := 2);", "e : (r := 1, s := 3);", [])):
            with self.subTest(old=x, new=y), tempfile.TemporaryDirectory() as t:
                asked = questions(put(t, "v1", "ST VAR", x), put(t, "v2", "ST VAR", y))
                self.assertEqual(re.findall(r"Initial value of `([^`]*)`", asked), want)

    def test_lists_on_one_line(self):
        self.assertEqual(pp.split_name_lists("VAR\na, b : INT := 1; c, d : INT := 2; e, f : BOOL;\nEND_VAR").split(),
                         "VAR a : INT := 1; b : INT := 1; c : INT := 2; d : INT := 2; e : BOOL; f : BOOL; END_VAR".split())
        self.assertEqual(pp.split_name_lists("VAR\ns : STRUCT a, b : INT; END_STRUCT;\nEND_VAR").split(),
                         "VAR s : STRUCT a : INT; b : INT; END_STRUCT; END_VAR".split())
        self.assertEqual([d["name"] for _, d in pp.parse_decls("VAR\np, q : STRUCT a, b : INT; END_STRUCT;\nEND_VAR")],
                         ["p", "p.a", "p.b", "q", "q.a", "q.b"])

    def test_the_default_of_a_type(self):
        text = "TYPE\n E : (r := 1, s := 2) INT := %s;\n L : INT := 3;\nEND_TYPE\n"
        with tempfile.TemporaryDirectory() as t:
            ps = [os.path.join(t, n) for n in ("a.st", "b.st")]
            for p, v in zip(ps, "rs"):
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text % v)
            asked = questions(*ps)
        self.assertEqual(re.findall(r"Initial value of `([^`]*)` changed \((.*?)\)", asked), [("E", "r -> s")])

    def test_nonzero_start_value_beside_an_attribute(self):
        for x, want in (("a { ExternalWritable := False} : INT := 2;", True), ("a { X := 5} : INT := 0;", None),
                        ("a { X := 5} : INT;", None), ("a (* := 5 *) : INT := 0;", None)):
            self.assertEqual(pp.parse_decls("VAR\n" + x + "\nEND_VAR")[0][1].get("nonzero_init"), want, x)


class NestedComments(unittest.TestCase):
    """(* a (* b *) c *) is one comment, as CODESYS and TwinCAT read it."""

    def test_every_name_is_read_and_nothing_is_left(self):
        for text, names in (("(* doc (* nested *) *)\na : INT;", "a"), ("a : INT; (* doc (* nested *) *)\nb : INT;", "ab"),
                            ("(* old (* x *)\n text\n*)\na : INT;", "a"), ("a (* x (* y *) *), b : INT;", "ab"),
                            ("a : INT; (* 1 (* 2 (* 3 *) *)\n *)\nb : INT;", "ab"), ("a : STRING := '(* (*'; b : INT;", "ab"),
                            ("a : INT; // (* (* *)\nb : INT;", "ab"), ("a : INT; /* x /* y */ */\nb : INT;", "ab"),
                            ("a : INT; (* one (* two *)\nb : INT;", "ab")):   # not closed as nested: ends at the first *)
            with self.subTest(text):
                d = pp.parse_decls("VAR\n" + text + "\nEND_VAR")
                self.assertEqual(("".join(x["name"] for _, x in d), d.unread), (names, 0))
        d = pp.parse_decls("VAR\na : INT; (* doc (* nested *) *)\nEND_VAR")
        self.assertEqual(d[0][1]["description"], "doc (* nested *)")

    def test_coverage_in_every_place(self):
        for place in PLACES:
            with self.subTest(place=place), tempfile.TemporaryDirectory() as t:
                pr = pp.parse_file(put(t, "v1", place, "(* doc (* nested *) *)\na, b : INT; (* doc (* nested *) *)"), pp.Ctx())
                self.assertEqual(pr.get("not_read"), None)

    def test_large(self):
        for text in ("(* x (* y *) *)\na : INT;\n" * 8000, "(* " * 60000, "(* a *) *) " * 30000):
            t = time.process_time()
            pp.protect_nested(text)
            self.assertLess(time.process_time() - t, 1)


class SharedAddress(unittest.TestCase):
    def test_names_of_a_list_with_one_address(self):
        for x, warned in (("a, b AT %IX0.0 : BOOL;", True), ("a AT %IX0.0, b AT %IX0.1 : BOOL;", False),
                          ("a AT %IX0.0, b : BOOL;", False), ("a, b AT %I* : BOOL;", False), ("a, b : BOOL;", False),
                          ("a AT %IX0.0 : BOOL;\n b AT %IX0.0 : BOOL;", True), ("a AT %IX0.0 : BOOL;\n b AT %IX0.1 : BOOL;", False)):
            for place in ("ST VAR", "ST global list", "TwinCAT global list", "TwinCAT POU", "ST configuration"):
                with self.subTest(x, place=place), tempfile.TemporaryDirectory() as t:
                    pr = pp.parse_file(put(t, "v1", place, x), pp.Ctx())
                    said = [w for w in pr["warnings"] if "a, b" in w and "%IX0.0" in w]
                    self.assertEqual(len(said), int(warned), pr["warnings"])
                    self.assertEqual(pr.get("not_read"), None)


    def test_the_warning_is_no_gap(self):
        for x in ("a, b AT %MW10 : INT;", "a AT %MW10 : INT;\n b AT %MW10 : INT;"):
            for place in ("ST VAR", "ST global list", "TwinCAT POU"):
                with self.subTest(x, place=place), tempfile.TemporaryDirectory() as t:
                    old, new = put(t, "v1", place, x), put(t, "v2", place, x.replace("INT", "UINT"))
                    out = json.loads(cli("what-changed", old, new, "--json")[1])
                    self.assertNotIn("partly read", json.dumps(out))
                    self.assertEqual([g for g in out["gaps"] if g["kind"] in ("partly_read", "not_read")], [])


class MovedAddress(unittest.TestCase):
    def asked(self, place, old, new):
        with tempfile.TemporaryDirectory() as t:
            out = cli("review", put(t, "v1", place, old), put(t, "v2", place, new), "--json")[1]
            return [q["question"] for q in json.loads(out)["questions"] if "address" in q["question"]]

    def test_review_asks_once(self):
        for place in ("ST VAR", "ST global list", "TwinCAT global list", "TwinCAT POU"):
            for old, new, n in (("a AT %IX0.0 : BOOL;", "a AT %IX0.1 : BOOL;", 1), ("a AT %QX0.0 : BOOL;", "a : BOOL;", 1),
                                ("a, b AT %IX0.0 : BOOL;", "a, b AT %IX0.1 : BOOL;", 2),
                                ("a AT %IX0.0 : BOOL;", "a AT %IX0.0 : BYTE;", 0)):
                with self.subTest(new, place=place):
                    self.assertEqual(len(self.asked(place, old, new)), n)


class PlainTextCopy(unittest.TestCase):
    """A CODESYS PLCopen export can hold each interface twice, as elements and as plain text."""
    XML = ('<?xml version="1.0" encoding="utf-8"?>\n<project xmlns="http://www.plcopen.org/xml/tc6_0200"><types><dataTypes/>'
           '<pous><pou name="FB_X" pouType="functionBlock"><interface><inputVars><variable name="a"><type><INT/></type>'
           '<initialValue><simpleValue value="1"/></initialValue></variable><variable name="b"><type><BOOL/></type></variable>'
           '</inputVars><addData><data name="http://www.3s-software.com/plcopenxml/interfaceasplaintext" '
           'handleUnknown="implementation"><InterfaceAsPlainText><xhtml xmlns="http://www.w3.org/1999/xhtml">%s</xhtml>'
           '</InterfaceAsPlainText></data></addData></interface><body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">;'
           '</xhtml></ST></body></pou></pous></types></project>\n')
    PLAIN = "FUNCTION_BLOCK FB_X\nVAR_INPUT\n\ta : INT := 1; // speed\n\tb : BOOL;\nEND_VAR\n"

    def run_pair(self, old, new, command="diff", *more):
        with tempfile.TemporaryDirectory() as t:
            ps = []
            for side, text in (("v1", old), ("v2", new)):
                os.makedirs(os.path.join(t, side))
                ps.append(os.path.join(t, side, "p.xml"))
                with open(ps[-1], "w", encoding="utf-8") as f:
                    f.write(text)
            return cli(command, *(ps + list(more)))

    def test_a_change_only_in_the_copy(self):
        x = self.XML % self.PLAIN
        for old, new in ((":= 1", ":= 2"), ("speed", "level"), ("\tb :", "\t{attribute 'q'}\n\tb :"), ("VAR_INPUT", "VAR_INPUT RETAIN")):
            y = self.XML % self.PLAIN.replace(old, new)
            with self.subTest(new=new):
                rc, out = self.run_pair(x, y, "diff", "--json")
                res = json.loads(out)
                self.assertEqual((rc, len(res["declarations"])), (1, 1))
                self.assertIn("plain-text copy", res["declarations"][0]["object"])
                self.assertEqual(res["coverage"]["status"], "complete")
        self.assertIn("Initial value of `a` changed (1 -> 2)", self.run_pair(x, x.replace(":= 1", ":= 2"), "review")[1])

    def test_a_change_in_both_is_shown_once(self):
        x = self.XML % self.PLAIN
        for y in (x.replace(":= 1", ":= 2").replace('value="1"', 'value="2"'), x.replace("INT/", "DINT/").replace(": INT", ": DINT")):
            res = json.loads(self.run_pair(x, y, "diff", "--json")[1])
            self.assertEqual([d["object"] for d in res["declarations"]], ["FB_X"])
        y = y.replace("\tb : BOOL;", "\tb : BOOL; // new note")
        res = json.loads(self.run_pair(x, y, "diff", "--json")[1])
        self.assertEqual(len(res["declarations"]), 2)

    def test_copies_that_disagree(self):
        for plain, word in ((self.PLAIN.replace("b : BOOL", "b : INT"), "`b`"), (self.PLAIN.replace("\tb :", "\tc :"), "`c`"),
                            (self.PLAIN.replace("END_VAR", "\td, e : REAL;\nEND_VAR"), "`d`")):
            with tempfile.TemporaryDirectory() as t:
                p = os.path.join(t, "p.xml")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(self.XML % plain)
                pr = pp.parse_file(p, pp.Ctx())
                self.assertEqual(len(pr.get("not_read") or []), 1)
                self.assertIn(word, pr["not_read"][0]["reason"])
                self.assertEqual(pp.coverage([pr])["status"], "partial")

    # the forms TwinCAT 3.1 and CODESYS exports have: the copy beside the POU's interface, in a section of the
    # interface, or straight in a method; VAR_STAT written as globalVars, VAR_INST written in the copy only
    REAL = ('<?xml version="1.0" encoding="utf-8"?>\n<project xmlns="http://www.plcopen.org/xml/tc6_0200"><types><dataTypes/>'
            '<pous><pou name="FB_X" pouType="functionBlock"><interface><inputVars><variable name="a"><type><INT/></type>'
            '</variable>{section}</inputVars><localVars><variable name="UML_SC_FB_X"><type><derived name="UML_SC"/></type>'
            '</variable></localVars></interface><body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">;</xhtml></ST></body>'
            '<addData>{pou}<data name="http://www.3s-software.com/plcopenxml/method" handleUnknown="implementation"><Method '
            'name="Run"><interface><globalVars><variable name="nStat"><type><INT/></type></variable></globalVars></interface>'
            '<body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">;</xhtml></ST></body><InterfaceAsPlainText><xhtml '
            'xmlns="http://www.w3.org/1999/xhtml">{method}</xhtml></InterfaceAsPlainText></Method></data></addData></pou>'
            '</pous></types></project>\n')
    COPY = ('<data name="http://www.3s-software.com/plcopenxml/interfaceasplaintext" handleUnknown="implementation">'
            '<InterfaceAsPlainText><xhtml xmlns="http://www.w3.org/1999/xhtml">%s</xhtml></InterfaceAsPlainText></data>')
    METHOD = "METHOD Run\nVAR_INST\n\tnInst : INT;\nEND_VAR\nVAR_STAT\n\tnStat : INT;\nEND_VAR\n"

    def real(self, place, text, method=METHOD):
        copy = self.COPY % text
        return self.REAL.format(section="<addData>%s</addData>" % copy if place == "section" else "",
                                pou=copy if place == "pou" else "", method=method)

    def test_the_places_of_real_exports(self):
        good = "FUNCTION_BLOCK FB_X\nVAR_INPUT\n\ta : INT;\nEND_VAR\n"
        for place in ("section", "pou"):
            for text, method, said in ((good, self.METHOD, None), (good.replace("INT;", "REAL;"), self.METHOD, "`a`"),
                                       (good, self.METHOD.replace("nStat", "nOther"), "`nOther`")):
                with self.subTest(place=place, said=said), tempfile.TemporaryDirectory() as t:
                    p = os.path.join(t, "p.xml")
                    with open(p, "w", encoding="utf-8") as f:
                        f.write(self.real(place, text, method))
                    reasons = [n["reason"] for n in pp.parse_file(p, pp.Ctx()).get("not_read") or []]
                    self.assertEqual(len(reasons), 1 if said else 0, reasons)
                    if said:
                        self.assertIn(said, reasons[0])

    def test_a_var_inst_change_is_shown(self):
        good = "FUNCTION_BLOCK FB_X\nVAR_INPUT\n\ta : INT;\nEND_VAR\n"
        rc, out = self.run_pair(self.real("pou", good), self.real("pou", good, self.METHOD.replace("nInst : INT", "nInst : DINT")))
        self.assertEqual(rc, 1)
        self.assertIn("nInst : DINT", out)

    def test_a_withheld_block_shows_nothing_of_its_copy(self):
        x = (self.XML % self.PLAIN.replace("b : BOOL", "b : SAFEBOOL")).replace("<BOOL/>", '<derived name="SAFEBOOL"/>')
        rc, out = self.run_pair(x, x.replace("speed", "level"), "diff", "--json")
        self.assertEqual(rc, 3)   # nothing else in the file to analyse
        self.assertNotIn("level", out)


class OtherCommands(unittest.TestCase):
    """The commands that read declarations give the same for a list as for declarations apart."""
    BODY = ("tDelay(IN := bRun, PT := T#5s);\nbOut := bRun AND bGuard AND tDelay.Q;\n"
            "IF rA = rB THEN nCount := nCount + 1; END_IF\n")
    # the split file has its extra lines after END_VAR, as blank lines, in the list file: line numbers agree
    LIST = ("FUNCTION_BLOCK %s\nVAR_INPUT\n  bRun, bGuard : BOOL;\nEND_VAR\nVAR_OUTPUT\n  bOut, bSpare : BOOL;\nEND_VAR\n"
            "VAR\n  rA, rB : REAL := 1.5;\n  nCount, nOld : INT;\n  tDelay, tOther : TON;\nEND_VAR\n\n\n\n\n\n"
            + BODY + "END_FUNCTION_BLOCK\n")
    APART = ("FUNCTION_BLOCK %s\nVAR_INPUT\n  bRun : BOOL;\n  bGuard : BOOL;\nEND_VAR\nVAR_OUTPUT\n  bOut : BOOL;\n"
             "  bSpare : BOOL;\nEND_VAR\nVAR\n  rA : REAL := 1.5;\n  rB : REAL := 1.5;\n  nCount : INT;\n  nOld : INT;\n"
             "  tDelay : TON;\n  tOther : TON;\nEND_VAR\n" + BODY + "END_FUNCTION_BLOCK\n")

    def files(self, t, names=("FB_A",)):
        out = []
        for side, text in (("v1", self.LIST), ("v2", self.APART)):
            os.makedirs(os.path.join(t, side))
            out.append(os.path.join(t, side, "x.st"))
            with open(out[-1], "w", encoding="utf-8") as f:
                f.write("".join(text % n for n in names))
        return out

    def test_check_deps_and_trace(self):
        with tempfile.TemporaryDirectory() as t:
            pair = self.files(t, ("FB_A", "FB_B"))
            trace = os.path.join(ROOT, "skills", "rungstone-ops", "scripts", "logic_trace.py")
            runs = [lambda p: cli("check", p), lambda p: cli("deps", "--plc", p),
                    lambda p: subprocess.run([sys.executable, trace, "--plc", p, "--tag", "FB_A.nCount"], text=True,
                                             capture_output=True).stdout]
            for i, run in enumerate(runs):
                a, b = (str(run(p)).replace(os.path.dirname(p), "D") for p in pair)
                self.assertEqual(a, b, i)
            out = cli("check", pair[0])[1]
            self.assertIn("Exact comparison of REAL values", out)
            self.assertIn("nOld : INT", out)

    def test_two_blocks_own_their_names(self):
        """Two blocks that each declare rA, rB have four variables, not two shared ones."""
        with tempfile.TemporaryDirectory() as t:
            out = cli("deps", "--plc", self.files(t, ("FB_A", "FB_B"))[0])[1]
        self.assertIn("`FB_A.nCount`", out)
        self.assertIn("`FB_B.nCount`", out)

    def test_simulated_start_values(self):
        """The simulator starts every name of a list at the list's start value."""
        for place in ("ST VAR", "TwinCAT POU", "SCL block"):
            with self.subTest(place=place), tempfile.TemporaryDirectory() as t:
                prog = sim.Program(put(t, "v1", place, "  a, b : INT := 7;"), None)
                self.assertEqual({k: v for k, v in prog.init.items() if k in ("a", "b")}, {"a": 7, "b": 7})

    def test_plcopen_writer(self):
        """The writer keeps names over several lines, and says which declaration lines it does not read."""
        xml, info = st_to_plcopen.convert("PROGRAM P\nVAR\n a, (* one *)\n b : INT := 3;\n c AT d : WORD;\nEND_VAR\n"
                                          "a := b;\nEND_PROGRAM\n")
        self.assertEqual(re.findall(r'<variable name="(\w+)"', xml), ["a", "b"])
        self.assertEqual(xml.count('<simpleValue value="3"/>'), 2)
        self.assertIn("c AT d : WORD;", json.dumps(info["warnings"]))


class SafetyTypes(unittest.TestCase):
    def test_list_of_a_safety_type_withholds_the_type(self):
        """A struct whose only safety-typed members are a list is withheld like one with them written apart."""
        with tempfile.TemporaryDirectory() as t:
            for body in ("  a, b : SAFEBOOL;", "  a : SAFEBOOL;\n  b : SAFEBOOL;"):
                pr = pp.parse_file(put(t, "v1", "ST struct", body), pp.Ctx([]))
                self.assertEqual([sorted(d) for d in pr["data_types"]], [["name", "safety"]], body)


class NotReadIsSaid(unittest.TestCase):
    """A declaration line that is not read is listed, and the file does not read as complete."""

    def test_forms_not_read(self):
        for line in ("c AT d : WORD;", "a, b, : BOOL;", "a b : BOOL;", "AT %IX0.0 : BOOL;"):
            for place in PLACES:
                with self.subTest(line=line, place=place), tempfile.TemporaryDirectory() as t:
                    pr = pp.parse_file(put(t, "v1", place, line), pp.Ctx([]))
                    said = [n for n in pr.get("not_read") or [] if "declaration line" in n["reason"]]
                    self.assertEqual(len(said), 1, pr.get("not_read"))
                    self.assertIn("1 declaration line of a form", said[0]["reason"])
                    self.assertTrue(said[0]["item"].endswith("declarations"))
                    self.assertNotIn(line, json.dumps(pr.get("not_read")))

    def test_nothing_said_when_all_is_read(self):
        text = ("(* a\n c, d : INT\n*)\na : BOOL; (* over\n two lines : INT; *)\n{attribute 'x'}\n// note\nb : INT;;\n"
                "/* c */ c : INT;\nd (* c *) : INT;\n{attribute 'y'} e : INT; (* one *) // two\ns : STRUCT\n m : INT;\n"
                "END_STRUCT;")
        got = pp.parse_decls("VAR\n%s\nEND_VAR\n" % text)
        self.assertEqual(getattr(got, "unread", 0), 0)
        self.assertEqual([(d["name"], d.get("description")) for _, d in got],
                         [("a", "over two lines : INT;"), ("b", None), ("c", None), ("d", None), ("e", "one"), ("s", None), ("s.m", None)])

    def test_unclosed_list(self):
        """A list that is never closed keeps its names, with the gap said, and loses nothing after it."""
        for text in ("a, b : ARRAY[1..;\ny : INT;", "a, b : INT\ny : INT;"):
            got = decls(text)
            self.assertEqual([d["name"] for _, d in got], ["a", "b", "y"], text)
            self.assertTrue(got[0][1].get("gap") and got[1][1].get("gap"), text)


class LargeInput(unittest.TestCase):
    """Names, lists and nested lists in large numbers take time in proportion to the text."""

    def cpu(self, text):
        t = time.process_time()
        got = pp.parse_decls(text)
        return time.process_time() - t, got

    def test_many(self):
        n = 20000
        shapes = {
            "one long list": "VAR\n" + ", ".join("v%d" % i for i in range(n)) + " : BOOL;\nEND_VAR\n",
            "names on lines, no colon": "VAR\n" + ",\n".join("v%d" % i for i in range(n)) + "\nEND_VAR\n",
            "values on lines": "VAR\n x : ARRAY[1..9] OF INT := [\n" + ",\n".join("c%d" % i for i in range(n)) + "];\nEND_VAR\n",
            "many lists": "VAR\n" + "a, b : INT := 1;\n" * n + "END_VAR\n",
            "unclosed lists": "VAR\n" + "a, b : ARRAY[1..\n" * (n // 4) + "END_VAR\n",
            "nested lists of structs": "VAR\n" + "a, b : STRUCT\n" * 60 + "m : INT;\n" + "END_STRUCT;\n" * 60 + "END_VAR\n",
            "long list, long value": "VAR\n" + ", ".join("v%d" % i for i in range(n)) + " : STRING := '" + "x" * 200000 + "';\nEND_VAR\n",
        }
        for name, text in shapes.items():
            with self.subTest(shape=name):
                secs, got = self.cpu(text)
                self.assertLess(secs, 10)
                self.assertLess(len(got), 300000)
                if name in ("names on lines, no colon", "nested lists of structs", "long list, long value"):
                    self.assertTrue(got.unread)     # too large to write out, or no declaration: said, not dropped


if __name__ == "__main__":
    unittest.main()
