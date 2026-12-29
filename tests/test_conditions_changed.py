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
    " Tm : TON;\n Out : ARRAY[0..9] OF BOOL;\nEND_VAR\n"
KINDS = ("u.st", "u.scl", "u.TcPOU")
ASKED = re.compile(r"The (condition under which|expression written|inputs of the call)")


def body(text, kind):
    if kind == "u.scl":
        text = re.sub(r"\b(%s|Tm|Out)\b" % "|".join(BOOLS + INTS), r"#\1", text)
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
        self.asks(text % (w, "", ""), text % ("", "", w), "`ELSE of CASE State`")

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

    def test_one_of_several_equal_writes(self):
        old = under("Guard") + "\n" + under("Door") + "\n" + under("Start")
        self.asks(old, old.replace("Door", "Door OR Bypass"), "`IF Door OR Bypass`")


    def test_the_evidence_is_the_line_that_changed(self):
        """The same jump stood in the body before: the lines shown are those of the one that was added."""
        jump = under("Fault", "RETURN;")
        old = "\n".join([jump, "Lamp := Door;", "Motor := TRUE;", "Perm := Door;"])
        new = "\n".join([jump, "Lamp := Door;", "Lamp := Start;", jump, "Motor := TRUE;", "Start := Door;", "Perm := Door;"])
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
