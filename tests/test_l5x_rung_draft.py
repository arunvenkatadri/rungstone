"""Tests for the experimental rung-level .L5X writer (skills/rungstone-plc/scripts/l5x_rung_draft.py).

What these tests show: the written file is read back by Rungstone's own reader and every rung gives the same graph
as the one written. What they cannot show: that Studio 5000 Logix Designer imports the file. Nobody has tried that;
every output says so.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, SCRIPTS)
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import l5x_rung_draft as dr  # noqa: E402
import parse_project as pp  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
FILL = os.path.join(FIX, "timers_hmi", "Fill_Station.L5X")
MIXER = os.path.join(FIX, "graphical", "rockwell", "Mixer_v1.L5X")
ESTOP = os.path.join(FIX, "estop", "Conveyor_Cell.L5X")
MODEL = os.path.join(FIX, "graphical", "rockwell", "new_rungs_model.json")


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def graphs(path, routine_id):
    """The routine's rung graphs, read independently of the writer: parse_project + graph_diff, as every other
    Rungstone command reads an export."""
    pr = pp.parse_file(path, pp.Ctx())
    r = next(x for x in pr["routines"] if x["id"] == routine_id)
    return gd.routine_graphs(r)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def out(self, name="draft.L5X"):
        return os.path.join(self.tmp, name)


class RoundTripTests(Base):
    def check_roundtrip(self, src, routine_id):
        before = sha(src)
        res = dr.roundtrip(src, routine_id, self.out())
        self.assertEqual(sha(src), before, "the input file must not change")
        want, got = graphs(src, routine_id), graphs(self.out(), routine_id)
        self.assertTrue(want)
        self.assertEqual(want, got)   # number, comment, every node and every wire, in order
        self.assertEqual(res["rungs"], len(want))
        return res

    def test_fill_station_round_trip(self):
        res = self.check_roundtrip(FILL, "MainProgram/MainRoutine")
        self.assertEqual(res["text_identical_ignoring_spaces"], 7)

    def test_mixer_round_trip_with_branches(self):
        self.check_roundtrip(MIXER, "Mixer/Interlocks")

    def test_written_file_is_rung_level_l5x(self):
        dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        with open(self.out(), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('TargetType="Rung"', text)
        self.assertIn('<Rung Use="Target" Number="3" Type="N">', text)
        self.assertIn('<Routine Use="Context" Name="MainRoutine" Type="RLL">', text)
        pr = pp.parse_file(self.out(), pp.Ctx())
        self.assertEqual(pr["format"], "rockwell-l5x")

    def test_root_follows_the_manuals_partial_export_example(self):
        """1756-RM014E p.117: a partial export has ContainsContext="true", no TargetName, ExportOptions="Context",
        Use="Context" on the controller and collections, Use="Target" on the exported item."""
        dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        with open(self.out(), encoding="utf-8") as f:
            text = f.read()
        root = text[text.index("<RSLogix5000Content"):text.index(">", text.index("<RSLogix5000Content"))]
        self.assertIn('SchemaRevision="1.0"', root)
        self.assertIn('ContainsContext="true"', root)
        self.assertIn('ExportOptions="Context"', root)
        self.assertNotIn("TargetName", root)
        for el in ("Controller", "Programs", "Program", "Routines", "Routine"):
            self.assertIn('<%s Use="Context"' % el, text)
        self.assertEqual(text.count('Use="Target"'), 7)
        self.assertTrue(text.startswith('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'))

    def test_placeholder_operands_are_reported(self):
        res = dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        self.assertEqual(res["rungs_with_placeholder_operands"], [1, 5])

    def test_every_output_says_untested_draft(self):
        res = dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        with open(self.out(), encoding="utf-8") as f:
            head = f.read(2000)
        for text in (head, res["notice"]):
            self.assertIn("UNTESTED DRAFT", text)
            self.assertIn("has not been imported into Studio 5000", text)
            self.assertIn("engineer", text)


class RungTextTests(unittest.TestCase):
    SHAPES = [
        "XIC(a)OTE(b);",
        "XIC(a)[XIC(b) ,XIC(c) ]OTU(d)OTE(e);",
        "[XIC(a) ,XIC(b) ]XIO(c)[XIC(d) ,XIC(e) ]OTE(f);",
        "XIC(a)[OTE(b) ,XIC(c)[OTE(d) ,OTE(e) ] ];",
        "XIC(a)[XIC(b) , ]OTE(c);",
        "[ ,XIC(b) ]OTE(c);",
        "XIC(a)[[XIC(b) ,XIC(c) ]XIC(d) ,XIC(e) ]OTE(f);",
        "XIC(a)[XIC(b) ,XIC(c) ][OTE(d) ,OTE(e) ];",
        "NOP();",
        "XIC(a)ONS(o)ADD(n,1,n);",
        "XIC(a)TON(T1,?,?);",
        "[XIC(a)[XIC(b) ,XIC(c)XIC(d) ] ,XIC(e)[XIC(f) ,[XIC(g) ,XIC(h) ]XIC(i) ] ]XIC(j)"
        "[OTE(k) ,MOV(1,x) ,[XIC(l) ,XIO(m) ]OTE(n) ];",
    ]

    def test_text_reads_back_to_the_same_graph(self):
        for t in self.SHAPES:
            g = gm.rll_graph(t, 0)
            self.assertNotIn("gaps", g, t)
            text = dr.rung_text(g)
            back = gm.rll_graph(text, 0)
            self.assertEqual((back["nodes"], back["wires"]), (g["nodes"], g["wires"]), t)
            self.assertEqual(text.replace(" ", ""), t.replace(" ", ""), t)

    def test_nested_flat_branch_is_written_flat(self):
        g = gm.rll_graph("XIC(a)[XIC(b),[XIC(c),XIC(d)]];", 0)
        self.assertEqual(dr.rung_text(g), "XIC(a)[XIC(b) ,XIC(c) ,XIC(d) ];")

    def test_graph_with_no_ladder_text_is_refused(self):
        # i3 is fed by i1 only and i4 by i1 and i2: a bridge, which no series/branch text produces
        g = {"number": 0, "kind": "rung", "language": "RLL", "nodes": [{"id": "rail", "kind": "left_rail"}] + [
            {"id": "i%d" % k, "kind": "contact", "operand": "t%d" % k, "type": "XIC"} for k in (1, 2, 3, 4)],
            "wires": [{"from": ["rail", "out"], "to": ["i1", "in"]}, {"from": ["rail", "out"], "to": ["i2", "in"]},
                      {"from": ["i1", "out"], "to": ["i3", "in"]}, {"from": ["i1", "out"], "to": ["i4", "in"]},
                      {"from": ["i2", "out"], "to": ["i4", "in"]}]}
        with self.assertRaises(dr.DraftError):
            dr.rung_text(g)

    def test_unread_rung_is_refused(self):
        with self.assertRaises(dr.DraftError):
            dr.rung_text(gm.rll_graph("XIC(A)[OTE(B);", 0))


class NewRungTests(Base):
    def test_new_rungs_from_model(self):
        before = sha(MODEL)
        res = dr.new(MODEL, "MainProgram", "Conveyor", "33.01", self.out())
        self.assertEqual(sha(MODEL), before)
        self.assertEqual(res["rung_text"], ["[XIC(Start_PB) ,XIC(Conveyor_Run) ]XIC(Stop_PB)OTE(Conveyor_Run);",
                                            "XIC(Conveyor_Run)TON(Run_Timer,5000,0);"])
        with open(MODEL, encoding="utf-8") as f:
            model = json.load(f)["networks"]
        got = graphs(self.out(), "MainProgram/Conveyor")
        self.assertEqual(got, [dr.canonical(n, n["number"]) for n in model])
        self.assertEqual(got[0]["comment"], model[0]["comment"])
        with open(self.out(), encoding="utf-8") as f:
            self.assertIn("UNTESTED DRAFT", f.read())

    def test_placeholder_operand_in_a_model_is_refused(self):
        m = os.path.join(self.tmp, "ph.json")
        with open(m, "w", encoding="utf-8") as f:
            json.dump([{"nodes": [{"id": "rail", "kind": "left_rail"},
                                  {"id": "a", "kind": "contact", "operand": "Ready"},
                                  {"id": "t", "kind": "block", "type": "TON", "params": {"arg1": "T1", "arg2": "?", "arg3": "?"}}],
                        "wires": [{"from": ["rail", "out"], "to": ["a", "in"]},
                                  {"from": ["a", "out"], "to": ["t", "in"]}]}], f)
        with self.assertRaises(dr.DraftError) as cm:
            dr.new(m, "MainProgram", "Cell", "33.01", self.out())
        self.assertIn("?", str(cm.exception))
        self.assertFalse(os.path.exists(self.out()))

    def test_model_with_unknown_kind_is_refused(self):
        bad = os.path.join(self.tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            json.dump([{"nodes": [{"id": "rail", "kind": "left_rail"}, {"id": "x", "kind": "in_var", "expr": "a"}],
                        "wires": [{"from": ["rail", "out"], "to": ["x", "in"]}]}], f)
        with self.assertRaises(dr.DraftError):
            dr.new(bad, "P", "R", "33.01", self.out())
        self.assertFalse(os.path.exists(self.out()))


class RefusalTests(Base):
    def test_existing_output_is_never_overwritten(self):
        with open(self.out(), "w") as f:
            f.write("keep")
        with self.assertRaises(dr.DraftError):
            dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        with open(self.out(), encoding="utf-8") as f:
            self.assertEqual(f.read(), "keep")

    def test_output_cannot_be_the_input(self):
        src = os.path.join(self.tmp, "copy.L5X")
        shutil.copy(FILL, src)
        with self.assertRaises(dr.DraftError):
            dr.roundtrip(src, "MainProgram/MainRoutine", src)

    def test_safety_program_routine_and_operands_are_refused(self):
        for routine in ("SafetyProgram/SafetyMain", "MainProgram/R20_EStop_Chain", "MainProgram/Conveyor"):
            with self.assertRaises(dr.DraftError) as cm:
                dr.roundtrip(ESTOP, routine, self.out())
            self.assertIn("refused", str(cm.exception))
            self.assertFalse(os.path.exists(self.out()))

    def test_safety_instruction_in_a_model_is_refused(self):
        m = os.path.join(self.tmp, "m.json")
        with open(m, "w", encoding="utf-8") as f:
            json.dump([{"nodes": [{"id": "rail", "kind": "left_rail"},
                                  {"id": "a", "kind": "contact", "operand": "Ready"},
                                  {"id": "b", "kind": "block", "type": "ESTOP", "params": {"arg1": "x"}}],
                        "wires": [{"from": ["rail", "out"], "to": ["a", "in"]},
                                  {"from": ["a", "out"], "to": ["b", "in"]}]}], f)
        with self.assertRaises(dr.DraftError) as cm:
            dr.new(m, "MainProgram", "Cell", "33.01", self.out())
        self.assertIn("safety", str(cm.exception))
        self.assertFalse(os.path.exists(self.out()))

    def test_safety_routine_name_in_new_is_refused(self):
        with self.assertRaises(dr.DraftError):
            dr.new(MODEL, "MainProgram", "Guard_Door_Logic", "33.01", self.out())
        self.assertFalse(os.path.exists(self.out()))

    def test_rung_with_an_online_edit_in_progress_is_refused(self):
        src = os.path.join(self.tmp, "edit.L5X")
        with open(FILL, encoding="utf-8") as f:
            text = f.read().replace('<Rung Number="2" Type="N">', '<Rung Number="2" Type="I">')
        with open(src, "w", encoding="utf-8") as f:
            f.write(text)
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(src, "MainProgram/MainRoutine", self.out())
        self.assertIn("Type=I", str(cm.exception))
        self.assertFalse(os.path.exists(self.out()))

    def test_non_ladder_routine_is_refused(self):
        with self.assertRaises(dr.DraftError):
            dr.roundtrip(MIXER, "Mixer/Dosing", self.out())


if __name__ == "__main__":
    unittest.main()
