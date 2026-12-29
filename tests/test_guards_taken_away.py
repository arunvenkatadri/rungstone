"""review asks when a write loses the condition around it, however that is done: the IF and END_IF are deleted or
commented out in any form, the condition becomes TRUE, the write is moved out of the block, or a write without the
condition replaces it. In Structured Text, SCL with # names and a TwinCAT POU. Written here for Rungstone.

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
import review_change as rc  # noqa: E402
import st_guards  # noqa: E402

NAMES = ("Start", "Guard", "Door", "Motor", "Lamp", "Perm", "Tm")
VARS = "VAR\n Start : BOOL;\n Guard : BOOL;\n Door : BOOL;\n Motor : BOOL;\n Lamp : BOOL;\n Perm : BOOL;\n Tm : TON;\nEND_VAR\n"
OLD = ["Lamp := Start;", "IF Guard THEN", "  Motor := Start;", "END_IF;", "Lamp := Lamp;"]
COMMENTS = {"//": "// %s", "(* *)": "(* %s *)", "/* */": "/* %s */", "own lines": "(*\n%s\n*)", "title": "(* off\n%s\n*)"}


def body(lines, kind):
    text = "\n".join(lines)
    if kind == "u.scl":
        text = re.sub(r"\b(%s)\b" % "|".join(NAMES), r"#\1", text)
        return 'FUNCTION_BLOCK "P"\n%sBEGIN\n%s\nEND_FUNCTION_BLOCK\n' % (VARS, text)
    if kind == "u.TcPOU":
        return ('<?xml version="1.0"?>\n<TcPlcObject><POU Name="P"><Declaration><![CDATA[PROGRAM P\n%s]]></Declaration>'
                "<Implementation><ST><![CDATA[%s]]></ST></Implementation></POU></TcPlcObject>" % (VARS, text))
    return "PROGRAM P\n%s%s\nEND_PROGRAM\n" % (VARS, text)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def asked(self, old, new, kind="u.st"):
        files = []
        for side, lines in (("a", old), ("b", new)):
            d = os.path.join(self.tmp, side)
            os.makedirs(d, exist_ok=True)
            files.append(os.path.join(d, kind))
            with open(files[-1], "w", encoding="utf-8") as f:
                f.write(body(lines, kind))
        return [q["question"] for q in rc.review(de.run_inputs(files[0], files[1], [], 1))["questions"]]

    def check(self, old, new, name="Guard", kinds=("u.st", "u.scl", "u.TcPOU")):
        for kind in kinds:
            with self.subTest(kind=kind, new=new):
                got = self.asked(old, new, kind)
                self.assertEqual(len([q for q in got if " no longer appear" in q and "`%s`" % name in q.split(" no longer ")[0]]), 1, got)


class GuardTakenAway(Case):
    def test_the_guard_lines_deleted(self):
        self.check(OLD, [OLD[0], "  Motor := Start;", OLD[4]])
        self.check(OLD, [OLD[0], "Motor := Start;", OLD[4]])

    def test_the_guard_lines_commented_out(self):
        for form in COMMENTS.values():
            self.check(OLD, [OLD[0], form % OLD[1], OLD[2], form % OLD[3], OLD[4]])

    def test_the_guard_replaced_with_true(self):
        for new in ("IF TRUE THEN", "IF (* Guard *) TRUE THEN", "IF TRUE THEN // Guard"):
            self.check(OLD, [OLD[0], new] + OLD[2:])

    def test_the_write_moved_out_of_the_block(self):
        self.check(OLD, [OLD[0], OLD[1], OLD[3], "Motor := Start;", OLD[4]])
        self.check(OLD, ["Motor := Start;", OLD[0], OLD[1], "  Lamp := TRUE;", OLD[3], OLD[4]])

    def test_a_guarded_write_replaced_by_an_unguarded_one(self):
        self.check(OLD, [OLD[0], "Motor := TRUE;", OLD[4]])
        self.check(["Motor := Start AND NOT Guard;"], ["Motor := Start;"])
        self.check(["Motor := Start AND NOT Guard;"], ["Motor := Start;", ""])

    def test_a_guarded_write_replaced_by_a_write_of_something_else(self):
        for new in (["Lamp := Door;"], ["Lamp := Door;", ""], ["", "Lamp := FALSE;"]):
            self.check(["Motor := Start AND NOT Guard;"], new)
            self.assertTrue(any("Logic that wrote `Motor` was removed" in q for q in
                                self.asked(["Motor := Start AND NOT Guard;"], new)))
            # another write of the same output stays
            self.check(["Motor := Start AND NOT Guard;", "Perm := Door;", "Motor := Door;"], new + ["Perm := Door;", "Motor := Door;"])

    def test_a_write_of_one_bit(self):
        for bit in ("Motor.0", "Motor.%X1", "Motor[2].3"):
            self.check(["IF Guard THEN", "  %s := Start;" % bit, "END_IF;"], ["%s := Start;" % bit])
            self.check(["%s := Start AND Guard;" % bit, "Perm := Door;"], ["Lamp := Door;", "Perm := Door;"])

    def test_one_of_two_equal_writes_replaced(self):
        old = ["Motor := Start AND NOT Guard;", "Lamp := Door;", "Motor := Start AND NOT Guard;"]
        for i in (0, 2):
            self.check(old, old[:i] + ["Perm := Door;"] + old[i + 1:])

    def test_one_line_of_a_condition(self):
        for old in (["Motor := Start", "  AND NOT Guard", "  AND Door;"], ["IF Start", "  AND Guard", "  AND Door THEN",
                                                                         "  Motor := TRUE;", "END_IF;"]):
            self.check(old, old[:1] + old[2:])
            for form in list(COMMENTS.values())[:3]:
                self.check(old, old[:1] + [form % old[1]] + old[2:])

    def test_an_early_return(self):
        old = ["IF NOT Guard THEN", "  RETURN;", "END_IF;", "Motor := Start;"]
        self.check(old, old[3:])
        self.check(old, ["// " + x for x in old[:3]] + old[3:])
        self.check(["IF NOT Guard THEN RETURN; END_IF;"] + old[3:], old[3:])

    def test_one_of_two_writes_loses_it(self):
        old = OLD + ["IF NOT Guard THEN", "  Motor := FALSE;", "END_IF;"]
        self.check(old, [old[0], old[2]] + old[4:])

    def test_a_guard_of_a_call(self):
        old = ["IF Guard THEN", "  Tm(IN := Start, PT := T#5s);", "END_IF;"]
        self.check(old, old[1:2])

    def test_a_condition_line_with_nothing_under_it(self):
        old = ["Motor := Start;", "IF Guard THEN RETURN; END_IF;"]
        self.check(old, old[:1])
        self.check(old, [old[0], "// " + old[1]])
        # the name is also an output that lost another condition
        old = ["IF Door THEN", "  Guard := Start;", "END_IF;", "Lamp := Start;", "IF Guard THEN RETURN; END_IF;"]
        self.check(old, [old[1], old[3]])


class NothingTakenAway(Case):
    def test_no_question_about_a_condition_that_is_still_there(self):
        for new in ([OLD[0], "IF Guard THEN", "  // why", "  Motor := Start;", "END_IF;", OLD[4]],
                    [OLD[0], "IF Guard THEN Motor := Start; END_IF;", OLD[4]],
                    [OLD[0], "Perm := Guard;", "IF Perm THEN", "  Motor := Start;", "END_IF;", OLD[4]],
                    [OLD[0], "IF Door THEN", "IF Guard THEN", "  Motor := Start;", "END_IF;", "END_IF;", OLD[4]]):
            for kind in ("u.st", "u.scl", "u.TcPOU"):
                with self.subTest(kind=kind, new=new):
                    self.assertFalse([q for q in self.asked(OLD, new, kind) if "or in a condition around it" in q])

    def test_a_condition_asked_about_for_several_outputs_is_asked_about_once(self):
        old = ["Tm(IN := Lamp, PT := T#2s);", "Lamp := Start AND Door AND NOT Perm;"]
        self.check(old, ["Tm(IN := Lamp, PT := T#5s);", "Lamp := Start AND NOT Perm;"], "Door")

    def test_a_latch_does_not_name_itself(self):
        got = self.asked(["Door := Start OR Door;"], ["// Door := Start OR Door;"])
        self.assertTrue(any("`Start` no longer appears" in q for q in got), got)

    def test_the_writes_of_a_body(self):
        text = ["CASE State OF", " 1: a := b;", " Run: IF c THEN d[i] := e.f; ELSE g S= h; END_IF;", "END_CASE;",
                "FOR i := 1 TO n DO x := 16#FF; END_FOR;", "WHILE w DO fb(IN := p, Q => q); END_WHILE;", "END_IF;", "y := z"]
        got = [(w.target, sorted(w.guards), sorted(w.own)) for w in st_guards.writes_of(list(enumerate(text)))]
        self.assertEqual(got, [("a", ["State"], ["b"]), ("d[i]", ["State", "c"], ["e.f"]), ("g", ["State", "c"], ["h"]),
                               ("x", [], []), ("fb", ["w"], ["p", "q"]), ("y", [], ["z"])])


if __name__ == "__main__":
    unittest.main()
