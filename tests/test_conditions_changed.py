"""review asks when the condition a write depends on changes in any way: a term added or removed, another operator, a
NOT, another branch, a jump before the write, a condition added to a stop. In Structured Text, SCL with # names, a
TwinCAT POU and Logix ladder rungs. A condition written in another way that means the same is not asked about.
Written here for Rungstone.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import os
import re
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import diff_exports as de  # noqa: E402
import review_change as rc  # noqa: E402
import st_guards  # noqa: E402

BOOLS = ("Start", "Guard", "Bypass", "Door", "Fault", "Stop", "Manual", "Motor", "Lamp", "Perm")
INTS = ("Level", "High", "State", "i")
VARS = "VAR\n" + "".join(" %s : BOOL;\n" % n for n in BOOLS) + "".join(" %s : INT;\n" % n for n in INTS) + \
    " sMode : STRING;\n fbM : FB_Motor;\n Tm : TON;\n Out : ARRAY[0..9] OF BOOL;\nEND_VAR\n"
KINDS = ("u.st", "u.scl", "u.TcPOU")
ASKED = re.compile(r"The (condition under which|expression written|inputs of the call|condition of a block)|.* now also written")


def body(text, kind):
    if kind == "u.scl":
        text = re.sub(r"(?<!')\b(%s|Tm|Out|sMode|fbM)\b" % "|".join(BOOLS + INTS), r"#\1", text)
        return 'FUNCTION_BLOCK "P"\n%sBEGIN\n%s\nEND_FUNCTION_BLOCK\n' % (VARS, text)
    if kind == "u.TcPOU":
        return ('<?xml version="1.0"?>\n<TcPlcObject><POU Name="P"><Declaration><![CDATA[PROGRAM P\n%s]]></Declaration>'
                "<Implementation><ST><![CDATA[%s]]></ST></Implementation></POU></TcPlcObject>" % (VARS, text))
    return "PROGRAM P\n%s%s\nEND_PROGRAM\n" % (VARS, text)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def review(self, old, new, name):
        files = []
        for side, text in (("a", old), ("b", new)):
            d = os.path.join(self.tmp, side)
            os.makedirs(d, exist_ok=True)
            files.append(os.path.join(d, name))
            with open(files[-1], "w", encoding="utf-8") as f:
                f.write(text)
        return [q["question"] for q in rc.review(de.run_inputs(files[0], files[1], [], 1))["questions"]]

    def asks(self, old, new, *words, **kw):
        """One question about the changed condition, that holds all of the words."""
        for kind in kw.get("kinds", KINDS):
            with self.subTest(kind=kind, new=new):
                got = self.review(body(old, kind), body(new, kind), kind)
                hits = [q for q in got if ASKED.match(q)]
                self.assertEqual(len(hits), 1, got)
                for w in words:
                    self.assertIn(w, hits[0])

    def silent(self, old, new):
        for a, b in ((old, new), (new, old)):
            for kind in KINDS:
                with self.subTest(kind=kind, new=b):
                    got = self.review(body(a, kind), body(b, kind), kind)
                    self.assertFalse([q for q in got if ASKED.match(q)], got)


def under(cond, write="Motor := TRUE;"):
    return "IF %s THEN\n  %s\nEND_IF;" % (cond, write)


class CompiledOnlySometimes(Case):
    """A pragma that decides whether code is compiled ({IF defined (SIM)}) is a condition of what stands in it."""
    IF, END = "{IF defined (SIM)}", "{END_IF}"
    SHOWN = "`{IF defined(SIM)}`"

    def both(self, old, new, *words):
        self.asks(old, new, *words)
        self.asks(new, old, *words)

    def test_a_pragma_added_removed_or_changed(self):
        for code in ("Motor := Bypass;", "Motor := TRUE;", "Level := 5;", "sMode := 'A';", under("Guard"), "fbM(Run := Start);",
                     "CASE State OF\n 1: Motor := TRUE;\nEND_CASE;", "FOR i := 1 TO 5 DO\n Out[i] := Door;\nEND_FOR;"):
            inside = "%s\n" + code + "\n{END_IF}"
            self.both(inside % self.IF, code, self.SHOWN)
            self.both("%s %s %s" % (self.IF, code, self.END), code, self.SHOWN)
            for other in ("{IF defined (REAL)}", "{IF NOT defined (SIM)}", "{IF defined (SIM) OR defined (REAL)}", "{IF defined (type: SIM)}",
                          "{IF hasvalue (SIM, '1')}"):
                self.both(inside % self.IF, inside % other, self.SHOWN)
        self.asks("%s\nMotor := Bypass;\n{END_IF}" % self.IF, "Motor := Bypass;", "`Motor`", "no condition now", "more cases")

    def test_its_branches(self):
        two = "%s\n%s\n{ELSE}\n%s\n{END_IF}"
        self.asks(two % (self.IF, "Motor := Bypass;", "Level := 1;"), two % (self.IF, "High := 1;", "Motor := Bypass;"), "`Motor`", "`ELSE of {IF defined(SIM)}`")
        self.both("%s\nLamp := Door;\n{ELSE}\nMotor := Guard;\n{END_IF}" % self.IF, "%s\nLamp := Door;\n{END_IF}\nMotor := Guard;" % self.IF,
                  "`ELSE of {IF defined(SIM)}`")
        three = "%s\nLamp := Door;\n{ELSIF defined (%s)}\nMotor := Guard;\n{END_IF}"
        self.both(three % (self.IF, "A1"), three % (self.IF, "A2"), "`{ELSIF defined(A1)}`", "`{ELSIF defined(A2)}`")
        self.both("{IF defined (X)}\n%s\nMotor := Guard;\n{END_IF}\n{END_IF}" % self.IF, "{IF defined (X)}\nMotor := Guard;\n{END_IF}", self.SHOWN)

    def test_other_ways_to_write_it(self):
        code = "Motor := Bypass;"
        for a, b in (("{if defined (SIM)}", "{end_if}"), ("{ IF  defined( SIM ) }", "{ END_IF }"), ("{IF defined\n (SIM)}", "{END_IF}"),
                     ("{$IFDEF SIM}", "{$ENDIF}")):
            self.both("%s\n%s\n%s" % (a, code, b), code, "`Motor`", "defined(SIM)}`")
            self.silent("%s\n%s\n%s" % (a, code, b), "%s\n%s\n%s" % (self.IF, code, self.END))
        self.silent("%s\n%s\n{END_IF}" % (self.IF, code), "{IF NOT defined (SIM)}\n{ELSE}\n%s\n{END_IF}" % code)
        self.silent("%s\n%s\nLamp := Door;\n{END_IF}" % (self.IF, code), "%s\n%s\n{END_IF}\n%s\nLamp := Door;\n{END_IF}" % (self.IF, code, self.IF))

    def test_around_a_part_of_a_block(self):
        head = "%s\nIF Guard THEN\n%s\nMotor := TRUE;\n%s\nEND_IF;\n%s"
        with_, without = head % (self.IF, self.END, self.IF, self.END), head % ("", "", "", "")
        self.both(with_, without, "`Motor`", "{IF defined(SIM)}")
        self.assertNotIn("cases than before", " ".join(self.review(body(with_, "u.st"), body(without, "u.st"), "u.st")))
        for text in ("IF Guard THEN\n Lamp := Door;\n%s\nELSIF Bypass THEN\n Motor := TRUE;\n%s\nEND_IF;",
                     "CASE State OF\n1: Lamp := Door;\n%s\n2: Motor := TRUE;\n%s\nEND_CASE;",
                     "Motor := Guard\n%s\n OR Bypass\n%s;", "IF Guard\n%s\n OR Bypass\n%s\nTHEN Motor := TRUE; END_IF;",
                     "Level := High\n%s\n + 5\n%s;", "fbM(Run := Start\n%s\n, Force := Bypass\n%s);"):
            self.both(text % (self.IF, self.END), text % ("", ""), "SIM")
        case = "CASE State OF\n%s\n1: Lamp := Door;\n%s\n2: Motor := TRUE;\nEND_CASE;"
        for kind in KINDS:      # the other label does not depend on it
            got = self.review(body(case % (self.IF, self.END), kind), body(case % ("", ""), kind), kind)
            self.assertFalse([q for q in got if "`Motor`" in q], got)

    def test_around_a_jump_or_nothing(self):
        for code in ("RETURN;", under("Fault", "RETURN;")):
            self.both("%s\n%s\n%s\nMotor := TRUE;" % (self.IF, code, self.END), code + "\nMotor := TRUE;", "`Motor`", "SIM")
            self.both("Motor := TRUE;\n%s\n%s\n%s" % (self.IF, code, self.END), "Motor := TRUE;\n" + code, "SIM")
            self.both("%s\n%s\n%s" % (self.IF, code, self.END), "{IF defined (REAL)}\n%s\n%s" % (code, self.END), "SIM", "REAL")
        self.both("Motor := TRUE;\n%s\n{error 'no'}\n{END_IF}" % self.IF, "Motor := TRUE;", "The condition of a block", self.SHOWN)

    def test_what_a_define_changes(self):
        code = "%s\nLamp := Door;\n{IF defined (SIM)}\nMotor := Bypass;\n{END_IF}"
        self.both(code % "{define SIM}", code % "", "`Motor`", "{define SIM}")
        self.both(code % "{define SIM}", code % "{undefine SIM}", "`Motor`", "{define SIM}")
        self.silent(code % "{define Other}", code % "")

    def test_the_evidence_shows_the_pragma(self):
        files = []
        for side, text in (("a", "%s\nMotor := Bypass;\n%s" % (self.IF, self.END)), ("b", "Motor := Bypass;")):
            files.append(os.path.join(self.tmp, side + ".st"))
            with open(files[-1], "w", encoding="utf-8") as f:
                f.write(body(text, "u.st"))
        got = rc.review(de.run_inputs(files[0], files[1], [], 1))["questions"]
        self.assertIn("{IF defined (SIM)}", str([q["evidence"] for q in got if ASKED.match(q["question"])]))

    def test_other_pragmas_are_no_condition(self):
        self.silent("{attribute 'hide'}\nMotor := Bypass;", "Motor := Bypass;")
        self.silent("{region 'A'}\nMotor := Bypass;\n{endregion}", "Motor := Bypass;")


class ConditionChanged(Case):
    def test_a_term_added_with_or(self):
        self.asks(under("Guard"), under("Guard OR Bypass"), "`Motor`", "`IF Guard`", "`IF Guard OR Bypass`", "more cases")
        self.asks("Motor := Start AND Guard;", "Motor := Start AND Guard OR Bypass;", "`Motor`", "more cases")
        self.asks("Motor := Start;", "Motor := Start OR Bypass;", "`Motor`")

    def test_a_guard_made_always_true_with_its_name_kept(self):
        for new in ("Guard OR TRUE", "Guard = Guard", "Guard OR NOT Guard"):
            self.asks(under("Guard"), under(new), "`Motor`", "more cases")

    def test_a_bypass_of_a_condition_that_an_outer_one_repeats(self):
        self.asks("IF Guard AND Door THEN\n Guard := Start;\n %s\nEND_IF;" % under("Guard"),
                  "IF Guard AND Door THEN\n Guard := Start;\n %s\nEND_IF;" % under("Guard OR Bypass"), "`Motor`", "`IF Guard OR Bypass`")

    def test_a_guard_made_true_through_a_variable(self):
        self.asks("Perm := Guard;\n" + under("Perm"), "Perm := Guard OR TRUE;\n" + under("Perm"), "`Perm`")

    def test_a_term_added_with_and(self):
        self.asks(under("Guard"), under("Guard AND Manual"), "`Motor`", "fewer cases")

    def test_a_condition_added_to_a_stop(self):
        stop = under("Stop", "Motor := FALSE;")
        self.asks(stop, under("Stop AND Manual", "Motor := FALSE;"), "`IF Stop AND Manual`", "fewer cases")
        self.asks(stop, under("Manual", stop), "`IF Manual`", "fewer cases")
        self.asks("Motor := FALSE;", under("Manual", "Motor := FALSE;"), "no condition", "`IF Manual`")

    def test_a_jump_added_before_a_stop(self):
        stop = under("Stop", "Motor := FALSE;")
        self.asks(stop, under("Manual", "RETURN;") + "\n" + stop, "`RETURN` when `Manual`", "fewer cases")
        self.asks("FOR i := 0 TO 9 DO\n Out[i] := FALSE;\nEND_FOR;",
                  "FOR i := 0 TO 9 DO\n IF Manual THEN EXIT; END_IF;\n Out[i] := FALSE;\nEND_FOR;", "`EXIT` when `Manual`")
        self.asks(stop, "IF Stop THEN\n RETURN;\n Motor := FALSE;\nEND_IF;", "`RETURN` when `Stop`")

    def test_another_operator(self):
        for a, b in (("Level < High", "Level <= High"), ("Level < High", "Level > High"), ("Level = High", "Level <> High"),
                     ("Level + High > 5", "Level - High > 5")):
            self.asks(under(a), under(b), "`IF %s`" % a, "`IF %s`" % b)
            self.asks("Motor := %s;" % a, "Motor := %s;" % b, "`%s`" % a)
        self.asks(under("Guard AND Door OR Start"), under("Guard AND (Door OR Start)"), "`Motor`", "fewer cases")

    def test_a_not_or_another_joining_word_alone_is_asked_about_once(self):
        for a, b, word in (("Guard XOR Door", "Guard OR Door", " now joined with OR"), ("Guard AND Door", "Guard OR Door", " now joined with OR"),
                           ("Guard", "NOT Guard", " now read inverted")):
            for kind in KINDS:
                got = self.review(body(under(a), kind), body(under(b), kind), kind)
                self.assertEqual(len([q for q in got if word in q]), 1, got)
                self.assertFalse([q for q in got if ASKED.match(q)], got)
        self.asks(under("Guard AND Door"), under("Guard OR Door OR Bypass"), "`IF Guard OR Door OR Bypass`")

    def test_a_changed_number(self):
        self.asks(under("Level < 80"), under("Level < 180"), "`IF Level < 180`")
        self.asks("Motor := Level < 80;", "Motor := Level < 180;", "`Level < 180`")

    def test_a_write_moved_to_another_branch(self):
        self.asks(under("Guard"), "IF Guard THEN\n  ;\nELSE\n  Motor := TRUE;\nEND_IF;", "`IF Guard`", "`ELSE of IF Guard`")
        text = "IF Guard THEN\n%s;\nELSIF Door THEN\n%s;\nELSE\n%s;\nEND_IF;"
        w = "Motor := TRUE"
        self.asks(text % (w, "", ""), text % ("", w, ""), "`Motor`")
        self.asks(text % ("", w, ""), text % ("", "", w), "`Motor`")

    def test_a_write_moved_to_another_case_branch(self):
        text = "CASE State OF\n 1: %s;\n 2, 3: %s;\nELSE\n %s;\nEND_CASE;"
        w = "Motor := TRUE"
        self.asks(text % (w, "", ""), text % ("", w, ""), "`CASE State OF 1`", "`CASE State OF 2, 3`")
        self.asks(text % (w, "", ""), text % ("", "", w), "`ELSE of CASE State after 1, 2, 3`")

    def test_a_changed_case_label(self):
        for a, b in (("1", "2"), ("1, 2", "1, 3"), ("1..4", "1..5"), ("1", "1, 2")):
            self.asks("CASE State OF\n %s: Motor := TRUE;\nEND_CASE;" % a, "CASE State OF\n %s: Motor := TRUE;\nEND_CASE;" % b,
                      "`CASE State OF %s`" % b)

    def test_a_jump_removed_in_an_if_that_stays(self):
        for word in ("EXIT", "CONTINUE"):
            text = "FOR i := 0 TO 9 DO\n IF Fault THEN\n  Lamp := TRUE;\n%s END_IF;\n Out[i] := TRUE;\nEND_FOR;"
            self.asks(text % ("  %s;\n" % word), text % "", "`Out[i]`", "`%s` when `Fault`" % word)
            self.asks(text % ("  %s;\n" % word), text % ("//  %s;\n" % word), "`Out[i]`")
        text = "IF Fault THEN\n Lamp := TRUE;\n%sEND_IF;\nMotor := TRUE;\nDone:\nDoor := FALSE;"
        self.asks(text % " JMP Done;\n", text % "", "`Motor`", "`JMP Done` when `Fault`", kinds=("u.st", "u.TcPOU"))
        self.asks(text % " GOTO Done;\n", text % "", "`Motor`", "`GOTO Done` when `Fault`", kinds=("u.scl",))
        for kind in KINDS:       # the name is lost: that question was there
            got = self.review(body(text % " RETURN;\n", kind), body(text % "", kind), kind)
            self.assertEqual(len([q for q in got if q.startswith("`Fault` no longer appears") and "`Motor`" in q]), 1, got)

    def test_an_exit_after_the_write(self):
        text = "FOR i := 0 TO 9 DO\n Out[i] := TRUE;\n IF Fault THEN\n  Lamp := TRUE;\n%s END_IF;\nEND_FOR;"
        self.asks(text % "  EXIT;\n", text % "", "`Out[i]`", "`EXIT` when `Fault`")

    def test_the_condition_of_a_jump(self):
        for a, b in (("Fault", "Fault AND Manual"), ("Fault OR Stop", "Fault AND Stop"), ("Level > 5", "Level > 9")):
            self.asks(under(a, "RETURN;") + "\nMotor := TRUE;", under(b, "RETURN;") + "\nMotor := TRUE;", "`Motor`",
                      kinds=("u.st", "u.TcPOU") if "Stop" in a else KINDS)

    def test_the_condition_of_a_loop(self):
        text = "REPEAT\n Out[i] := TRUE;\n i := i;\nUNTIL %s\nEND_REPEAT;"
        self.asks(text % "Start", text % "Start OR Fault", "`UNTIL Start OR Fault`")
        text = "WHILE %s DO\n Out[i] := TRUE;\nEND_WHILE;"
        self.asks(text % "Start", text % "Start OR Fault", "`WHILE Start OR Fault`")

    def test_a_guard_kept_in_another_role(self):
        self.asks(under("Guard", "Motor := Start;"), "Motor := Start OR Guard;", "`IF Guard`", "`Start OR Guard`")

    def test_a_guarded_call_and_its_inputs(self):
        call = "Tm(IN := %s, PT := T#5s);"
        self.asks(under("Guard", call % "Start"), under("Guard OR Bypass", call % "Start"), "`Tm`", "called")
        self.asks(call % "Start AND Guard", call % "Start AND Guard OR Bypass", "`Tm`", "`IN := Start AND Guard`")

    def test_writes_under_one_changed_condition_are_asked_about_once(self):
        old = "IF Guard THEN\n Motor := TRUE;\n Lamp := TRUE;\nELSIF Door THEN\n Perm := TRUE;\nEND_IF;"
        self.asks(old, old.replace("Guard", "Guard OR Bypass"), "`Motor`", "`Lamp`", "`Perm`")

    def test_a_changed_text_constant(self):
        for a, b in (("'AUTO'", "'MAN'"), ("'AUTO'", "'auto'"), ("'AUTO'", "''"), ("'it$'s'", "'its'"),
                     ("'// a'", "'// b'"), ("'x) OR (y'", "'x) AND (y'")):
            self.asks(under("sMode = " + a), under("sMode = " + b), "`IF sMode = %s`" % a, "`IF sMode = %s`" % b)
            self.asks("Motor := sMode = %s;" % a, "Motor := sMode = %s;" % b, "`Motor`")
        self.asks(under('sMode = "AUTO"'), under('sMode = "MAN"'), "`Motor`", kinds=("u.st", "u.TcPOU"))
        self.asks("WHILE sMode = 'A' DO\n Out[i] := TRUE;\nEND_WHILE;", "WHILE sMode = 'B' DO\n Out[i] := TRUE;\nEND_WHILE;", "'B'")
        self.asks(under("Guard AND sMode = 'A'", "RETURN;") + "\nMotor := TRUE;", under("Guard AND sMode = 'B'", "RETURN;") +
                  "\nMotor := TRUE;", "`Motor`", "'B'")

    def test_a_text_constant_that_is_only_written(self):
        for a, b in (("'AUTO'", "'MAN'"), ("'Guard open'", "'Door open'"), ("'Guard open now'", "'Guard now'"), ("'AUTO'", "''"),
                     ("'AUTO'", "'auto'"), ("'12'", "'13'"), ("CONCAT('AUTO', sMode)", "CONCAT('MAN', sMode)"),
                     ("CONCAT('A', 'B')", "CONCAT('B', 'A')")):
            for x, y in ((a, b), (b, a)):
                self.asks("sMode := %s;" % x, "sMode := %s;" % y, "The expression written to `sMode` changed", "`%s`" % x, "`%s`" % y,
                          kinds=("u.st",))
            self.asks(under("Guard", "sMode := %s;" % a), under("Guard", "sMode := %s;" % b), "`sMode`", "`%s`" % b)
        self.asks("sMode := 'AUTO';", "sMode := sName;", "`'AUTO'`", "`sName`")
        self.asks("sMode := STRING#'AUTO';", "sMode := STRING#'MAN';", "'AUTO'", "'MAN'")
        self.asks('sMode := "AUTO";', 'sMode := "MAN";', "`sMode`", kinds=("u.st", "u.TcPOU"))
        self.silent("sMode := CONCAT('A', sMode);", "sMode := CONCAT( 'A',\n sMode );")

    def test_inputs_of_a_call_swapped_or_changed(self):
        for a, b in (("Enable := Guard, Run := Start", "Enable := Start, Run := Guard"),
                     ("A := Guard, B := Start, C := Door", "A := Start, B := Door, C := Guard"),
                     ("Guard, Start", "Start, Guard"), ("Limit := 80", "Limit := 800"), ("Mode := 'A'", "Mode := 'B'"),
                     ("Run := Start", "Run := Start, Force := Bypass"), ("Limit := Level + 5", "Limit := Level + 6"),
                     ("Enable := Guard, Q => Lamp", "Enable := Guard AND Lamp, Q => Lamp")):
            self.asks("fbM(%s);" % a, "fbM(%s);" % b, "The inputs of the call of `fbM` changed")
        self.asks("fbM(Enable := Guard, Run := Start);", "fbM(Enable := Start, Run := Guard);", "`Enable := Guard`", "`Enable := Start`",
                  "`Run := Start`", "`Run := Guard`")

    def test_a_changed_preset_is_asked_about_once(self):
        for kind in KINDS:
            got = self.review(body("Tm(IN := Start, PT := T#5s);", kind), body("Tm(IN := Start, PT := T#9s);", kind), kind)
            self.assertEqual(len([q for q in got if "T#9s" in q or ASKED.match(q)]), 1, got)

    def test_a_second_write_under_another_condition(self):
        old = under("Guard")
        for more in (under("Bypass"), under("Bypass", "Motor := Start;"), "Lamp := Door;\n" + under("Bypass OR Manual"),
                     under("Level > 5", under("Bypass"))):
            self.asks(old, old + "\n" + more, "`Motor`", "Can that bypass an interlock or a stop?", "Bypass")
            self.asks(old, more + "\n" + old, "`Motor`", "Bypass")
        self.asks(old, old.replace("END_IF;", "ELSE\n  Motor := Door;\nEND_IF;"), "`Motor` is now also written", "`ELSE of IF Guard`")
        stop = old + "\n" + under("Stop", "Motor := FALSE;")
        self.asks(stop, stop + "\n" + under("Bypass"), "`IF Bypass`")
        self.asks("CASE State OF\n 1: Motor := TRUE;\nEND_CASE;", "CASE State OF\n 1: Motor := TRUE;\n 5: Motor := TRUE;\nEND_CASE;",
                  "`CASE State OF 5`")

    def test_writes_added_in_one_block_are_asked_about_once(self):
        old = under("Guard") + "\n" + under("Guard", "Lamp := TRUE;")
        self.asks(old, old + "\n" + under("Bypass", "Motor := TRUE;\n  Lamp := TRUE;"), "`Motor`, `Lamp` are now also written")

    def test_a_second_write_another_question_names_is_asked_about_once(self):
        for old, more in ((under("Guard"), "Motor := TRUE;"), ("Motor := Start;", under("Bypass")), ("Motor := Start;", "Motor := Door;")):
            for kind in KINDS:
                got = self.review(body(old, kind), body(old + "\n" + more, kind), kind)
                self.assertEqual(len([q for q in got if "Motor`" in q]), 1, got)

    def test_a_typed_case_label(self):
        text = "CASE State OF\n %s: Motor := TRUE;\nEND_CASE;"
        self.asks(text % "eMode#Auto", text % "eMode#Man", "`CASE State OF eMode#Man`", kinds=("u.st", "u.TcPOU"))
        self.asks(under("Tm.ET > TOD#10:00:00"), under("Tm.ET > TOD#11:00:00"), "TOD#11:00:00")

    def test_a_write_through_a_pointer_or_a_nested_index(self):
        for w, name in (("pOut^ := TRUE;", "pOut^"), ("Out[Tab[1]] := TRUE;", "Out[Tab[1]]"), ("pOut^.bRun := TRUE;", "bRun")):
            self.asks(under("Guard", w), under("Guard OR Bypass", w), "`%s`" % name, kinds=("u.st", "u.TcPOU"))

    def test_a_block_with_nothing_read_under_it(self):
        for a, b in (("sMode = 'A'", "sMode = 'B'"), ("Guard", "Guard OR Bypass")):
            self.asks(under(a, ";"), under(b, ";"), "The condition of a block", "`IF %s` before, `IF %s` now" % (a, b))
            self.asks(under(a, "// later"), under(b, "// later"), "The condition of a block")
        self.silent(under("Guard AND Door", ";"), under("Door AND (Guard)", ";"))
        old = "IF Guard THEN\n Motor := TRUE;\nELSE\n ;\nEND_IF;"
        self.asks(old, old.replace("Guard", "Guard OR Bypass"), "`Motor`")
        for kind in KINDS:       # a lost name was asked about before
            got = self.review(body(under("Guard AND Door", ";"), kind), body(under("Door", ";"), kind), kind)
            self.assertEqual(len(got), 1, got)

    def test_exit_and_continue_are_told_apart(self):
        text = "FOR i := 0 TO 9 DO\n IF Fault THEN\n  %s;\n END_IF;\n Out[i] := TRUE;\nEND_FOR;"
        self.asks(text % "EXIT", text % "CONTINUE", "`EXIT` when `Fault` before", "`CONTINUE` when `Fault` now")

    def test_the_else_of_a_case_shows_its_labels(self):
        text = "CASE State OF\n %s: Lamp := TRUE;\nELSE\n Motor := TRUE;\nEND_CASE;"
        got = self.review(body(text % "1", "u.st"), body(text % "2", "u.st"), "u.st")
        self.assertTrue([q for q in got if "`ELSE of CASE State after 1` before, `ELSE of CASE State after 2` now" in q], got)

    def test_one_of_several_equal_writes(self):
        old = under("Guard") + "\n" + under("Door") + "\n" + under("Start")
        self.asks(old, old.replace("Door", "Door OR Bypass"), "`IF Door OR Bypass`")


    def test_the_evidence_is_the_line_that_changed(self):
        """The same jump stood in the body before: the lines shown are those of the one that was added."""
        jump = under("Fault", "RETURN;")
        old = "\n".join([jump, "Lamp := Door;", "Motor := TRUE;", "Perm := Door;"])
        new = "\n".join([jump, "Lamp := Door;", "Stop := Start;", jump, "Motor := TRUE;", "Start := Door;", "Perm := Door;"])
        c = st_guards.compare(list(enumerate(old.split("\n"), 1)), list(enumerate(new.split("\n"), 1)), False, (set(), {5, 6, 7, 8, 10}))
        self.assertEqual([g["lines"] for g in c["conditions"]], [[[], [7]]])


class NothingChanged(Case):
    def test_the_same_condition_written_in_another_way(self):
        for a, b in (("Guard", "(Guard)"), ("Guard AND Door", "Door AND (Guard)"), ("Level > High", "High < Level"),
                     ("NOT Guard", "Guard = FALSE"), ("NOT (Guard OR Door)", "NOT Guard AND NOT Door"),
                     ("Level >= High", "NOT (Level < High)"), ("Guard", "Guard AND TRUE"),
                     ("Guard & Door", "Guard AND Door"), ("Guard", "guard")):
            self.silent(under(a), under(b))
            self.silent("Motor := %s;" % a, "Motor := %s;" % b)

    def test_layout(self):
        for a, b in (("Out[3]", "Out[ 3 ]"), ("Out[3]", "Out [3]"), ("Out[3]", "Out[\n 3\n]"), ("Out[i + 1]", "Out[i+1]"),
                     ("Out[i]", "OUT[ I ]"), ("Out[i MOD 2]", "Out[ i  MOD  2 ]"), ("Out[(i)]", "Out[i]"),
                     ("Tm.Q", "Tm . Q"), ("Tm.Q", "tm.q"), ("Level.3", "Level . 3"), ("Level>5", "Level > 5"),
                     ("Level > -5", "Level>- 5"), ("Level >= 5", "Level>=5"), ("Level <> 5", "Level<>5"),
                     ("Level > 16#FF", "Level > 16#ff"), ("Tm.ET > T#5s", "Tm.ET > t#5S"), ("Level > 1.5E3", "Level > 1.5e3"),
                     ("sMode = 'A  b'", "sMode='A  b'"), ("sMode = 'A'", "SMODE = 'A'"),
                     ("MAX(Level, High) > 5", "max( Level ,High )>5"), ("MAX(Level, High) > 5", "MAX(\n Level,\n High)\n > 5"),
                     ("Guard AND Door", "guard\n\n AND\n\tDoor"), ("Guard AND NOT Door", "Guard and not(Door)")):
            for w in ("Motor := TRUE;", "Out[ 3 ] := TRUE;", "fbM(Enable := Guard);", "RETURN;"):
                tail = "\nLamp := TRUE;"
                self.silent(under(a, w) + tail, under(b, w) + tail)
            self.silent("Motor := %s;" % a, "Motor := %s;" % b)
            self.silent("fbM(Enable := %s, Run := Start);" % a, "fbM( Run:=Start,\n Enable:=%s );" % b)
            self.silent("WHILE %s DO\n Lamp := TRUE;\nEND_WHILE;" % a, "while %s do Lamp := TRUE; end_while;" % b)

    def test_a_text_constant_without_its_end_gives_no_names(self):
        for line in ("Msg := 'a$", "Msg := 'a$$", "Msg := 'a", 'Msg := "it\'s a"'):
            got = st_guards.writes_of([(1, line), (2, ";")])
            self.assertEqual([(w.target, sorted(w.own)) for w in got], [("Msg", [])], line)

    def test_layout_of_blocks(self):
        case = "CASE State OF\n %s: Motor := TRUE;\n ELSE Lamp := TRUE;\nEND_CASE;"
        for a, b in (("3..5", "3 .. 5"), ("3..5", "3..\n5"), ("1,3..5", "1 , 3 .. 5"), ("1, 2", "2,\n 1"), ("16#A", "16#a"), ("-1", "- 1"),
                     ("'A'", " 'A' ")):
            self.silent(case % a, case % b)
        loop = "FOR %s DO\n Out[i] := TRUE;\nEND_FOR;"
        self.silent(loop % "i := 0 TO 9", loop % "i:=0  to\n 9")
        self.silent("REPEAT\n i := i + 1;\nUNTIL i > 5\nEND_REPEAT;", "REPEAT i := i + 1; UNTIL i>5 END_REPEAT;")
        self.silent("Out[3] := Guard AND Door;", "Out[ 3 ]:=Guard AND\n Door;")
        self.silent("Out[3] := Guard;\nOut[4] := Door;", "Out [3] := Guard;\nOut[ 4] := Door;")

    def test_brackets_that_change_nothing(self):
        for a, b in (("Level < High", "(Level) < (High)"), ("Level < High", "((Level < High))"), ("Level + 5 < High", "(Level + 5) < High"),
                     ("Level * 2 + 5 < High", "(Level * 2) + 5 < High"), ("Level + High + 5 > i", "(Level + High) + 5 > i"),
                     ("Level + High * 2 > i", "Level + (High * 2) > i"), ("Level > -5", "Level > (-5)"),
                     ("MAX(Level, High) > 5", "MAX((Level), (High)) > 5"), ("sMode = 'A'", "(sMode) = ('A')"),
                     ("Guard AND Level < High", "(Guard) AND (Level < High)"), ("Guard OR Door AND Start", "Guard OR (Door AND Start)")):
            self.silent(under(a), under(b))
            self.silent("Motor := %s;" % a, "Motor := (%s);" % b)
            self.silent("fbM(Enable := %s);" % a, "fbM(Enable := (%s));" % b)

    def test_brackets_that_change_something(self):
        for a, b in (("Level + High * 2 > 5", "(Level + High) * 2 > 5"), ("Level - High - 2 > 5", "Level - (High - 2) > 5"),
                     ("Level - High + 2 > 5", "Level - (High + 2) > 5"), ("Level / High * 2 > 5", "Level / (High * 2) > 5"),
                     ("-Level + High > 5", "-(Level + High) > 5")):
            for x, y in ((a, b), (b, a)):
                self.assertTrue([q for q in self.review(body(under(x), "u.st"), body(under(y), "u.st"), "u.st") if ASKED.match(q)], (x, y))

    def test_a_write_split_joined_or_copied(self):
        """The same value under conditions that come to the same."""
        self.silent_one(under("Guard OR Door"), under("Guard") + "\n" + under("Door"))
        self.silent_one(under("Guard"), under("Guard") + "\n" + under("Guard"))
        self.silent_one(under("Guard"), "IF Guard THEN\n Lamp := Door;\n IF Start THEN\n Motor := TRUE;\n ELSE\n Motor := TRUE;\n END_IF;\nEND_IF;")
        self.silent_one("CASE State OF\n 1, 2: Motor := TRUE;\nEND_CASE;", "CASE State OF\n 1: Motor := TRUE;\n 2: Motor := TRUE;\nEND_CASE;")

    def silent_one(self, a, b):
        for kind in KINDS:
            got = self.review(body(a, kind), body(b, kind), kind)
            self.assertFalse([q for q in got if ASKED.match(q)], got)

    def test_a_write_of_something_new(self):
        self.silent_one(under("Guard"), under("Guard") + "\n" + under("Bypass", "Lamp := TRUE;"))

    def test_the_same_condition_in_other_blocks(self):
        both = under("Guard AND Door")
        self.silent(both, under("Guard", under("Door")))
        self.silent(both, "IF Guard\n  AND Door // why\nTHEN Motor := TRUE; END_IF;")
        self.silent(under("Guard"), under("NOT Guard", "RETURN;") + "\nMotor := TRUE;")
        self.silent(under("Guard"), "IF NOT Guard THEN\n ;\nELSE\n Motor := TRUE;\nEND_IF;")
        self.silent("CASE State OF\n 1, 2: Motor := TRUE;\nEND_CASE;", "CASE State OF\n 2, 1: Motor := TRUE;\nEND_CASE;")

    def test_a_condition_put_into_a_variable_of_its_own(self):
        self.silent(under("Guard AND Door"), "Perm := Guard AND Door;\n" + under("Perm"))

    def test_a_value_is_no_condition(self):
        self.silent("Level := High + 5;", "Level := High + 6;")
        self.silent("Level := 5;", "Level := 6;")

    def test_a_jump_past_its_label_does_not_count(self):
        self.silent("Motor := TRUE;", "IF Fault THEN\n JMP Done;\nEND_IF;\nDone:\nMotor := TRUE;")

    def test_a_write_added_or_a_block_moved(self):
        self.silent(under("Guard"), under("Guard") + "\nLamp := Door;")
        self.silent(under("Guard") + "\n" + under("Door", "Lamp := TRUE;"), under("Door", "Lamp := TRUE;") + "\n" + under("Guard"))

    def test_a_lost_name_is_asked_about_once(self):
        for kind in KINDS:
            got = self.review(body(under("Guard AND Door"), kind), body(under("Door"), kind), kind)
            self.assertEqual(len([q for q in got if "`Guard`" in q or ASKED.match(q)]), 1, got)


class Size(Case):
    def test_many_changed_conditions(self):
        """Time that grows with their number, not with its square."""
        def asked_in(n):
            old = "\n".join("IF Level = %d AND Out[%d] THEN\n Out[%d] := TRUE;\nEND_IF;\nLamp := Door;" % (i, i, i) for i in range(n))
            new = old.replace("] THEN", "] OR Bypass THEN")
            files = []
            for side, text in (("a", old), ("b", new)):
                files.append(os.path.join(self.tmp, side + ".st"))
                with open(files[-1], "w", encoding="utf-8") as f:
                    f.write(body(text, "u.st"))
            res = de.run_inputs(files[0], files[1], [], 1)
            t0 = time.process_time()
            got = [q["question"] for q in rc.review(res)["questions"]]
            self.assertEqual(len([q for q in got if ASKED.match(q)]), n)
            return time.process_time() - t0
        self.assertLess(asked_in(2400), 7 * asked_in(600) + 1)

    def test_long_bodies(self):
        """Thousands of early returns, branches and terms: compared in time that grows with the length."""
        n = 3000
        texts = ["\n".join("IF Level = %d THEN RETURN; END_IF;\nOut[%d] := Guard;" % (i, i) for i in range(n)),
                 "IF Level = 0 THEN ;\n" + "\n".join("ELSIF Level = %d THEN Out[%d] := TRUE;" % (i, i) for i in range(1, n)) + "\nEND_IF;",
                 "Motor := " + " AND ".join("Out[%d]" % i for i in range(n)) + ";",
                 "Motor := " + "(" * n + "Guard" + ")" * n + ";\n" + under("Door")]
        for t in texts:
            new = t.replace("Level = 0 ", "Level = 0 OR Bypass ").replace("Out[7] AND", "Out[7] OR").replace(
                "IF Door", "IF Door OR Bypass")
            self.assertNotEqual(t, new)
            t0 = time.time()
            got = self.review(body(t, "u.st"), body(new, "u.st"), "u.st")
            self.assertLess(time.time() - t0, 20)
            self.assertTrue(got)


def l5x(rungs):
    tags = "".join('<Tag Name="%s" TagType="Base" DataType="%s"/>' % (n, "BOOL") for n in BOOLS) + \
        "".join('<Tag Name="%s" TagType="Base" DataType="DINT"/>' % n for n in INTS)
    return ('<?xml version="1.0"?><RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.00"><Controller Name="C">'
            '<Tags>%s</Tags><Programs><Program Name="Main" MainRoutineName="R"><Routines><Routine Name="R" Type="RLL">'
            "<RLLContent>%s</RLLContent></Routine></Routines></Program></Programs></Controller></RSLogix5000Content>"
            % (tags, "".join('<Rung Number="%d" Type="N"><Text><![CDATA[%s]]></Text></Rung>' % x for x in enumerate(rungs))))


class Ladder(Case):
    def test_every_change_of_a_rung_condition_is_asked_about(self):
        stop = "XIC(Stop)OTU(Motor);"
        for a, b, word in (
                (["XIC(Guard)OTE(Motor);"], ["[XIC(Guard),XIC(Bypass)]OTE(Motor);"], "Bypass"),
                (["XIC(Guard)OTE(Motor);"], ["XIC(Guard)XIC(Manual)OTE(Motor);"], "Manual"),
                (["XIC(Guard)XIC(Door)OTE(Motor);"], ["XIC(Door)OTE(Motor);"], "Guard"),
                (["XIC(Guard)XIC(Door)OTE(Motor);"], ["[XIC(Guard),XIC(Door)]OTE(Motor);"], "Motor"),
                (["XIC(Guard)OTE(Motor);"], ["XIO(Guard)OTE(Motor);"], "inverted"),
                (["LES(Level,High)OTE(Motor);"], ["LEQ(Level,High)OTE(Motor);"], "Motor"),
                (["LES(Level,80)OTE(Motor);"], ["LES(Level,180)OTE(Motor);"], "180"),
                (["CMP(Level < High)OTE(Motor);"], ["CMP(Level <= High)OTE(Motor);"], "Level <= High"),
                (["XIC(Guard)[XIC(Door)OTE(Motor),OTE(Lamp)];"], ["XIC(Guard)[XIC(Door),OTE(Motor)OTE(Lamp)];"], "Motor"),
                ([stop], ["XIC(Stop)XIC(Manual)OTU(Motor);"], "Manual"),
                ([stop], ["XIC(Manual)RET();", stop], "RET"),
                (["XIC(Manual)RET();", stop], [stop], "RET"),
                (["XIC(Manual)JMP(a);", stop, "LBL(a)NOP();"], ["XIC(Manual)OTE(Lamp);", stop, "LBL(a)NOP();"], "JMP"),
                (["XIC(Manual)JMP(a);", stop, "LBL(a)NOP();"], ["XIC(Manual)XIC(Guard)JMP(a);", stop, "LBL(a)NOP();"], "Guard"),
                (["XIC(Guard)MCR();", stop, "MCR();"], ["XIC(Guard)XIC(Manual)MCR();", stop, "MCR();"], "Manual")):
            with self.subTest(new=b):
                got = self.review(l5x(a), l5x(b), "u.L5X")
                self.assertTrue([q for q in got if word in q], got)


if __name__ == "__main__":
    unittest.main()
