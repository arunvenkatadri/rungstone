"""Tests for the experimental rung-level .L5X writer (rungstone/experimental/l5x_rungs.py and l5x_rungs_new.py).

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
sys.path.insert(0, ROOT)
from rungstone.experimental import l5x_rungs as dr  # noqa: E402
from rungstone.experimental import l5x_rungs_new as dn  # noqa: E402
import parse_project as pp  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
FILL = os.path.join(FIX, "timers_hmi", "Fill_Station.L5X")
MIXER = os.path.join(FIX, "graphical", "rockwell", "Mixer_v1.L5X")
ESTOP = os.path.join(FIX, "estop", "Conveyor_Cell.L5X")
MODEL = os.path.join(FIX, "graphical", "rockwell", "new_rungs_model.json")


# An original export-shaped source with user data types, an add-on instruction and tags, for the definition copy.
DEPS_EXPORT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.01" TargetName="C" TargetType="Controller" ContainsContext="false">
<Controller Use="Target" Name="C">
<DataTypes>
<DataType Name="Outer" Family="NoFamily" Class="User"><Members><Member Name="In" DataType="Inner" Dimension="0"/></Members></DataType>
<DataType Name="Inner" Family="NoFamily" Class="User"><Members><Member Name="V" DataType="DINT" Dimension="0"/></Members></DataType>
<DataType Name="Unused" Family="NoFamily" Class="User"><Members><Member Name="V" DataType="DINT" Dimension="0"/></Members></DataType>
</DataTypes>
<AddOnInstructionDefinitions>
<AddOnInstructionDefinition Name="Ramp" Revision="1.0"><Parameters><Parameter Name="EnableIn" DataType="BOOL" Usage="Input"/></Parameters>
<Routines><Routine Name="Logic" Type="RLL"><RLLContent><Rung Number="0" Type="N"><Text><![CDATA[NOP();]]></Text></Rung></RLLContent></Routine></Routines>
</AddOnInstructionDefinition>
</AddOnInstructionDefinitions>
<Tags>
<Tag Name="Cfg" TagType="Base" DataType="Outer" ExternalAccess="Read/Write"/>
<Tag Name="Other" TagType="Base" DataType="DINT" ExternalAccess="Read/Write"/>
</Tags>
<Programs>
<Program Name="P" MainRoutineName="R">
<Tags><Tag Name="Ramp1" TagType="Base" DataType="Ramp" ExternalAccess="Read/Write"/></Tags>
<Routines><Routine Name="R" Type="RLL"><RLLContent>
<Rung Number="0" Type="N"><Text><![CDATA[XIC(Cfg.In.V.0)Ramp(Ramp1);]]></Text></Rung>
</RLLContent></Routine></Routines>
</Program>
</Programs>
</Controller>
</RSLogix5000Content>
"""


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def graphs(path, routine_id, written=False):
    """The routine's rung graphs, read independently of the writer: parse_project + graph_diff, as every other
    Rungstone command reads an export. written=True: every rung comment must open with the draft marker line, which
    is removed (exactly that line, nothing else) before the graphs are built."""
    pr = pp.parse_file(path, pp.Ctx())
    r = next(x for x in pr["routines"] if x["id"] == routine_id)
    if written:
        for x in r["rungs"]:
            c = x.pop("comment", None)
            assert c is not None and c.split("\n", 1)[0] == dr.DRAFT_MARKER, c
            if "\n" in c:
                x["comment"] = c.split("\n", 1)[1]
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
        want, got = graphs(src, routine_id), graphs(self.out(), routine_id, written=True)
        self.assertTrue(want)
        self.assertEqual(want, got)   # number, comment, every node and every wire, in order
        self.assertEqual(res["rungs"], len(want))
        return res

    def test_fill_station_round_trip(self):
        res = self.check_roundtrip(FILL, "MainProgram/MainRoutine")
        self.assertEqual(res["text_identical_ignoring_spaces"], 7)

    def test_mixer_round_trip_with_branches(self):
        # Mixer_v1.L5X holds an ESTOP sheet, so the safety gate refuses the whole export; the branch test runs on a
        # copy without that routine
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(MIXER, "Mixer/Interlocks", self.out("gated.L5X"))
        self.assertIn("does not write drafts from projects that contain safety content", str(cm.exception))
        with open(MIXER, encoding="utf-8-sig") as f:
            text = f.read()
        i, j = text.index('<Routine Name="Guarding"'), text.index("</Routine>", text.index('<Routine Name="Guarding"'))
        src = os.path.join(self.tmp, "Mixer_no_guarding.L5X")
        with open(src, "w", encoding="utf-8") as f:
            f.write(text[:i] + text[j + len("</Routine>"):])
        self.check_roundtrip(src, "Mixer/Interlocks")

    def test_written_file_is_rung_level_l5x(self):
        dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        with open(self.out(), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('TargetType="Rung"', text)
        self.assertIn('<Rung Use="Target" Number="3" Type="N">', text)
        # as in real Studio 5000 rung exports: no Type on the context routine, RLLContent is context too
        self.assertIn('<Routine Use="Context" Name="MainRoutine">', text)
        self.assertIn('<RLLContent Use="Context">', text)
        pr = pp.parse_file(self.out(), pp.Ctx())
        self.assertEqual(pr["format"], "rockwell-l5x")

    def test_root_and_layout_follow_real_rung_exports(self):
        """Real Studio 5000 rung exports (links in reports/importable-output.md): TargetType="Rung" TargetCount
        ContainsContext="true", no TargetName, their ExportOptions; DataTypes, Tags, Programs, Program, Routines,
        Routine and RLLContent all Use="Context", each rung Use="Target"."""
        dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        with open(self.out(), encoding="utf-8") as f:
            text = f.read()
        root = text[text.index("<RSLogix5000Content"):text.index(">", text.index("<RSLogix5000Content"))]
        self.assertIn('SchemaRevision="1.0"', root)
        self.assertIn('TargetType="Rung" TargetCount="7" ContainsContext="true"', root)
        self.assertIn('ExportOptions="%s"' % dr.EXPORT_OPTIONS, root)
        self.assertNotIn("TargetName", root)
        for el in ("Controller", "DataTypes", "Tags", "Programs", "Program", "Routines", "Routine", "RLLContent"):
            self.assertIn('<%s Use="Context"' % el, text)
        self.assertEqual(text.count('Use="Target"'), 7)
        self.assertTrue(text.startswith('\ufeff<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'))

    def test_referenced_tags_are_copied_unchanged(self):
        res = dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        self.assertEqual(sorted(res["context"]["controller_tags"]),
                         ["Batch_Count", "Cycle_Done", "Fill_Active", "Fill_Timer", "Fill_Valve", "HMI_Reset_Count",
                          "Start_OS", "Start_PB", "Stop_PB", "Tank_Full"])
        with open(FILL, encoding="utf-8") as f:
            src = f.read()
        with open(self.out(), encoding="utf-8") as f:
            out = f.read()
        for name, raw in dr.raw_elements(src[:src.index("<Programs")], "Tag").items():
            self.assertIn(raw, out, name)   # byte for byte, CDATA kept
        pr = pp.parse_file(self.out(), pp.Ctx())
        self.assertEqual(len(pr["tags"]), 10)
        self.assertIn("copied unchanged", res["notice"])

    def test_dependencies_come_before_their_users(self):
        """A UDT used by another UDT, and an AOI used by a tag, come first (1756-RM014E pp.78 and 101)."""
        src = os.path.join(self.tmp, "deps.L5X")
        with open(src, "w", encoding="utf-8") as f:
            f.write(DEPS_EXPORT)
        res = dr.roundtrip(src, "P/R", self.out())
        self.assertEqual(res["context"], {"datatypes": ["Inner", "Outer"], "aois": ["Ramp"],
                                          "controller_tags": ["Cfg"], "program_tags": ["Ramp1"]})
        with open(self.out(), encoding="utf-8") as f:
            out = f.read()
        self.assertLess(out.index('<DataType Name="Inner"'), out.index('<DataType Name="Outer"'))
        self.assertNotIn("Unused", out)

    def test_aoi_call_keeps_the_definition_spelling(self):
        """Real rung exports write an AOI call with the definition's own case (e.g. aoi_Test(...)), not upper case."""
        src = os.path.join(self.tmp, "deps.L5X")
        with open(src, "w", encoding="utf-8") as f:
            f.write(DEPS_EXPORT)
        dr.roundtrip(src, "P/R", self.out())
        with open(self.out(), encoding="utf-8") as f:
            out = f.read()
        self.assertIn("Ramp(Ramp1);", out)
        self.assertNotIn("RAMP(", out)

    def test_module_io_tag_is_copied_when_present_and_listed_when_not(self):
        """Rung exports carry referenced module I/O tags (names like Rack:5:I) as controller tags."""
        io_tag = '<Tag Name="Rack:5:I" TagType="Base" DataType="AB:Fake:I:0" ExternalAccess="Read/Write" IO="true"></Tag>\n'
        text = DEPS_EXPORT.replace("XIC(Cfg.In.V.0)", "XIC(Rack:5:I.Data.0)XIC(Cfg.In.V.0)")
        src = os.path.join(self.tmp, "io_missing.L5X")
        with open(src, "w", encoding="utf-8") as f:
            f.write(text)
        res = dr.roundtrip(src, "P/R", self.out())
        self.assertEqual(res["tags_not_in_source"], [])   # a module reference is listed apart, as not established
        self.assertEqual([x["reference"] for x in res["not_established"]], ["Rack:5:I"])
        src2 = os.path.join(self.tmp, "io_present.L5X")
        with open(src2, "w", encoding="utf-8") as f:
            f.write(text.replace('<Tag Name="Cfg"', io_tag + '<Tag Name="Cfg"', 1))
        out2 = os.path.join(self.tmp, "io_out.L5X")
        res2 = dr.roundtrip(src2, "P/R", out2)
        self.assertEqual(res2["tags_not_in_source"], [])
        # the export holds the module's tag but not the module: still not established
        self.assertEqual([x["reference"] for x in res2["not_established"]], ["Rack:5:I"])
        self.assertIn("Rack:5:I", res2["context"]["controller_tags"])

    def test_safety_class_definition_is_refused(self):
        src = os.path.join(self.tmp, "deps.L5X")
        with open(src, "w", encoding="utf-8") as f:
            f.write(DEPS_EXPORT.replace('<Tag Name="Cfg" TagType="Base"', '<Tag Name="Cfg" TagType="Base" Class="Safety"'))
        with self.assertRaises(dr.DraftError):
            dr.roundtrip(src, "P/R", self.out())
        self.assertFalse(os.path.exists(self.out()))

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
        res = dn.new(MODEL, "MainProgram", "Conveyor", "33.01", self.out())
        self.assertEqual(sha(MODEL), before)
        self.assertEqual(res["rung_text"], ["[XIC(Start_PB) ,XIC(Conveyor_Run) ]XIC(Stop_PB)OTE(Conveyor_Run);",
                                            "XIC(Conveyor_Run)TON(Run_Timer,5000,0);"])
        with open(MODEL, encoding="utf-8") as f:
            model = json.load(f)["networks"]
        got = graphs(self.out(), "MainProgram/Conveyor", written=True)
        self.assertEqual(got, [dn.canonical(n, n["number"]) for n in model])
        self.assertEqual(got[0]["comment"], model[0]["comment"])
        with open(self.out(), encoding="utf-8") as f:
            self.assertIn("UNTESTED DRAFT", f.read())

    def test_placeholder_operand_in_a_model_is_written_and_listed(self):
        m = os.path.join(self.tmp, "ph.json")
        with open(m, "w", encoding="utf-8") as f:
            json.dump([{"nodes": [{"id": "rail", "kind": "left_rail"},
                                  {"id": "a", "kind": "contact", "operand": "Ready"},
                                  {"id": "t", "kind": "block", "type": "TON", "params": {"arg1": "T1", "arg2": "?", "arg3": "?"}}],
                        "wires": [{"from": ["rail", "out"], "to": ["a", "in"]},
                                  {"from": ["a", "out"], "to": ["t", "in"]}]}], f)
        res = dn.new(m, "MainProgram", "Cell", "33.01", self.out())
        self.assertEqual(res["rungs_with_placeholder_operands"], [0])
        self.assertEqual(res["rung_text"], ["XIC(Ready)TON(T1,?,?);"])

    def test_model_with_unknown_kind_is_refused(self):
        bad = os.path.join(self.tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            json.dump([{"nodes": [{"id": "rail", "kind": "left_rail"}, {"id": "x", "kind": "in_var", "expr": "a"}],
                        "wires": [{"from": ["rail", "out"], "to": ["x", "in"]}]}], f)
        with self.assertRaises(dr.DraftError):
            dn.new(bad, "P", "R", "33.01", self.out())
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
            dn.new(m, "MainProgram", "Cell", "33.01", self.out())
        self.assertIn("safety", str(cm.exception))
        self.assertFalse(os.path.exists(self.out()))

    def test_safety_routine_name_in_new_is_refused(self):
        with self.assertRaises(dr.DraftError):
            dn.new(MODEL, "MainProgram", "Guard_Door_Logic", "33.01", self.out())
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


class ReviewFindingTests(Base):
    """Findings of the independent review of PR #29 (cd5cf3b). Each test failed before its fix."""

    def src(self, text, name="src.L5X"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def refused(self, fn, *args):
        with self.assertRaises(dr.DraftError) as cm:
            fn(*args)
        self.assertFalse(os.path.exists(args[-1] if isinstance(args[-1], str) and args[-1].endswith(".L5X")
                                        else self.out()))
        return str(cm.exception)

    # M1: an instruction whose name suggests a safety function
    def test_m1_safety_named_instruction_in_a_model_is_refused(self):
        model = {"networks": [{"nodes": [
            {"id": "rail", "kind": "left_rail"},
            {"id": "a", "kind": "contact", "operand": "Start"},
            {"id": "b", "kind": "block", "type": "EStop_Latch", "params": {"arg1": "Inst", "arg2": "X"}}],
            "wires": [{"from": ["rail", "out"], "to": ["a", "in"]}, {"from": ["a", "out"], "to": ["b", "in"]}]}]}
        path = os.path.join(self.tmp, "m.json")
        with open(path, "w") as f:
            json.dump(model, f)
        msg = self.refused(dn.new, path, "P", "R", "33.01", self.out())
        self.assertIn("safety", msg)

    def test_m1_safety_named_instruction_in_an_export_is_refused(self):
        src = self.src(DEPS_EXPORT.replace("XIC(Cfg.In.V.0)Ramp(Ramp1);", "Guard_Door_Monitor(g1,a)OTE(b);"))
        msg = self.refused(dr.roundtrip, src, "P/R", self.out())
        self.assertIn("safety", msg)

    # B1 audit: nothing safety-related may be copied as a dependency
    def test_b1_aoi_whose_logic_holds_a_safety_instruction_is_not_copied(self):
        src = self.src(DEPS_EXPORT.replace("<![CDATA[NOP();]]>", "<![CDATA[DCS(Gate1,x);]]>"))
        pr = pp.parse_file(src, pp.Ctx())
        self.assertTrue(pr["excluded_safety"])   # the reader excludes it ...
        msg = self.refused(dr.roundtrip, src, "P/R", self.out())   # ... so the writer may not copy it
        self.assertIn("safety", msg)

    def test_b1_data_type_with_a_safety_name_is_not_copied(self):
        src = self.src(DEPS_EXPORT.replace('"Inner"', '"SafetyGate_T"'))
        msg = self.refused(dr.roundtrip, src, "P/R", self.out())
        self.assertIn("safety", msg)

    def test_b1_safety_module_io_tag_is_not_copied(self):
        io_tag = ('<Tag Name="Rack:3:I" TagType="Base" DataType="AB:1734_IB8S:I:0" ExternalAccess="Read/Write" '
                  'IO="true"></Tag>\n')
        text = DEPS_EXPORT.replace("XIC(Cfg.In.V.0)", "XIC(Rack:3:I.Pt00Data)XIC(Cfg.In.V.0)")
        src = self.src(text.replace('<Tag Name="Cfg"', io_tag + '<Tag Name="Cfg"', 1))
        msg = self.refused(dr.roundtrip, src, "P/R", self.out())
        self.assertIn("safety", msg)

    # m1: Logix names are case-insensitive; every name not found is listed
    def test_m1_minor_tag_lookup_ignores_case_and_missing_names_are_listed(self):
        src = self.src(DEPS_EXPORT.replace("XIC(Cfg.In.V.0)", "XIC(CFG.In.V.0)XIC(Not_There)"))
        res = dr.roundtrip(src, "P/R", self.out())
        self.assertIn("Cfg", res["context"]["controller_tags"])
        self.assertEqual(res["tags_not_in_source"], ["Not_There"])

    # m4: a dangling symlink as the output is refused as an existing name, with a clear message
    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks here")
    def test_m4_dangling_symlink_output_is_refused_clearly(self):
        link = self.out("link.L5X")
        os.symlink(os.path.join(self.tmp, "nowhere.L5X"), link)
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(FILL, "MainProgram/MainRoutine", link)
        self.assertIn("already exists", str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nowhere.L5X")))

    # m7: the result names the output as the user gave it, not as an absolute path under their home folder
    def test_m7_written_path_is_reported_as_given(self):
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            res = dr.roundtrip(FILL, "MainProgram/MainRoutine", "rel.L5X")
        finally:
            os.chdir(cwd)
        self.assertEqual(res["written"], "rel.L5X")


# Modules section of an original export-shaped source (inserted before the add-on instructions, as exports order them)
def with_modules(text, modules, rung=None, tags=""):
    text = text.replace("<AddOnInstructionDefinitions>", "<Modules>\n%s\n</Modules>\n<AddOnInstructionDefinitions>"
                        % modules, 1)
    if rung:
        text = text.replace("XIC(Cfg.In.V.0)Ramp(Ramp1);", rung)
    if tags:
        text = text.replace('<Tag Name="Cfg"', tags + '<Tag Name="Cfg"', 1)
    return text


LOCAL = ('<Module Name="Local" CatalogNumber="1756-L83E" ParentModule="Local" ParentModPortId="1">'
         '<Ports><Port Id="1" Address="0" Type="ICP" Upstream="false"/></Ports></Module>')


def module(name, catalog, parent="Local", slot="3", extra=""):
    return ('<Module Name="%s" CatalogNumber="%s" ParentModule="%s" ParentModPortId="1"%s>'
            '<Ports><Port Id="1" Address="%s" Type="ICP" Upstream="true"/></Ports></Module>'
            % (name, catalog, parent, extra, slot))


class RereviewFindingTests(Base):
    """Findings of the re-review of PR #29 (80849b9). Each test failed before its fix."""

    def src(self, text, name="src.L5X"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def refused(self, text, *words):
        """Refused twice over: by the round trip (the whole-export gate sees the safety module), and by the tracing
        behind the gate, called directly, which must name the path (words)."""
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(self.src(text), "P/R", self.out())
        self.assertFalse(os.path.exists(self.out()))
        self.assertIn("safety", str(cm.exception))
        with self.assertRaises(dr.DraftError) as cm2:
            self.second_line(text)
        for w in ("safety",) + words:
            self.assertIn(w, str(cm2.exception))
        return str(cm2.exception)

    def second_line(self, text):
        path = self.src(text, "trace.L5X")
        r = next(x for x in pp.parse_file(path, pp.Ctx())["routines"] if x["id"] == "P/R")
        return dr.refuse_safety_io(text, [gm.rll_graph(x.get("text") or "", x["number"]) for x in r["rungs"]], "P")

    # N1: a rung that reads or writes a safety I/O module's tags is refused, whether or not the tag is in the export
    def test_n1_write_to_a_safety_output_module_named_in_modules_is_refused(self):
        self.refused(with_modules(DEPS_EXPORT, LOCAL + module("SafeOut", "1734-OB8S", "Local", "2"),
                                  "XIC(a)OTE(SafeOut:O.Pt00Data);"), "SafeOut")

    def test_n1_read_of_a_safety_input_module_is_refused(self):
        self.refused(with_modules(DEPS_EXPORT, LOCAL + module("SafeIn", "1734-IB8S", "Local", "2"),
                                  "XIC(SafeIn:I.Pt00Data)OTE(b);"), "SafeIn")

    def test_n1_local_slot_reference_to_a_safety_module_is_refused(self):
        self.refused(with_modules(DEPS_EXPORT, LOCAL + module("Card3", "1756-IB16S", "Local", "3"),
                                  "XIC(Local:3:I.Pt00Data)OTE(b);"), "Local:3")

    def test_n1_rack_slot_under_an_adapter_is_refused(self):
        mods = LOCAL + module("Rack", "1734-AENTR", "Local", "1") + module("In2", "1734-IB8S", "Rack", "2")
        self.refused(with_modules(DEPS_EXPORT, mods, "XIC(Rack:2:I.Data.0)OTE(b);"), "Rack:2")

    def test_n1_module_marked_safety_enabled_is_refused_whatever_its_catalog(self):
        mods = LOCAL + module("Odd", "1734-XX99", "Local", "2", ' SafetyEnabled="true"')
        self.refused(with_modules(DEPS_EXPORT, mods, "XIC(Odd:I.Pt00Data)OTE(b);"), "Odd")

    def test_n1_alias_to_a_safety_module_is_refused(self):
        tag = '<Tag Name="Door" TagType="Alias" AliasFor="SafeIn:I.Pt00Data" ExternalAccess="Read/Write"/>\n'
        self.refused(with_modules(DEPS_EXPORT, LOCAL + module("SafeIn", "1734-IB8S", "Local", "2"),
                                  "XIC(Door)OTE(b);", tag), "SafeIn")

    def test_n1_standard_module_is_written_with_no_uncertainty(self):
        src = self.src(with_modules(DEPS_EXPORT, LOCAL + module("Std", "1734-IB8", "Local", "2"),
                                    "XIC(Std:I.Data.0)OTE(b);"))
        res = dr.roundtrip(src, "P/R", self.out())
        self.assertNotIn("Std:I", [x["reference"] for x in res["not_established"]])   # 1734-IB8: known standard
        self.assertNotIn("Std:I", res["tags_not_in_source"])

    def test_n1_module_reference_the_export_cannot_settle_is_a_named_uncertainty(self):
        # a rung export carries no Modules section: whether Rack:5 is a safety module cannot be told from it
        src = self.src(DEPS_EXPORT.replace("XIC(Cfg.In.V.0)", "XIC(Rack:5:I.Data.0)XIC(Cfg.In.V.0)"))
        res = dr.roundtrip(src, "P/R", self.out())
        self.assertEqual([x["reference"] for x in res["not_established"]], ["Rack:5:I"])
        self.assertIn("no Modules section", res["not_established"][0]["why"])
        self.assertNotIn("Rack:5:I", res["tags_not_in_source"])
        # and a module the Modules section does not hold
        src = self.src(with_modules(DEPS_EXPORT, LOCAL, "XIC(Gone:I.Data.0)OTE(b);"), "s2.L5X")
        res = dr.roundtrip(src, "P/R", self.out("d2.L5X"))
        self.assertIn("Gone:I", [x["reference"] for x in res["not_established"]])

    # N2: instruction keywords, expression operators and routine names are not reported as missing tags
    def test_n2_keywords_operators_and_routines_are_not_listed_as_missing(self):
        text = DEPS_EXPORT.replace("XIC(Cfg.In.V.0)Ramp(Ramp1);", "XIC(Cfg.In.V.0)CPT(Res,ATAN(Val) MOD 2)JSR(R,0);")
        res = dr.roundtrip(self.src(text), "P/R", self.out())
        self.assertEqual(res["tags_not_in_source"], ["Res", "Val"])

    # m3: a draft marker in every rung comment, stripped by the identity check exactly and nothing else
    def written_rungs(self, path):
        pr = pp.parse_file(path, pp.Ctx())
        return next(x for x in pr["routines"] if x["id"] == "P/R")["rungs"]

    def test_m3_every_rung_comment_carries_the_marker_and_logic_is_unchanged(self):
        text = DEPS_EXPORT.replace('<Rung Number="0" Type="N">', '<Rung Number="0" Type="N"><Comment><![CDATA[Fill valve]]></Comment>')
        text = text.replace("</RLLContent></Routine></Routines>\n</Program>",
                            '<Rung Number="1" Type="N"><Text><![CDATA[XIC(Other)OTE(x);]]></Text></Rung>\n'
                            "</RLLContent></Routine></Routines>\n</Program>")
        src = self.src(text)
        dr.roundtrip(src, "P/R", self.out())
        before, after = self.written_rungs(src), self.written_rungs(self.out())
        self.assertEqual(len(after), 2)
        self.assertEqual(after[0]["comment"], dr.DRAFT_MARKER + "\nFill valve")
        self.assertEqual(after[1]["comment"], dr.DRAFT_MARKER)
        self.assertEqual([x["text"] for x in before], [x["text"] for x in after])
        for w in ("UNTESTED DRAFT", "Rungstone", "not been imported", "tested", "engineer to review"):
            self.assertIn(w, dr.DRAFT_MARKER)

    def test_m3_strip_removes_exactly_the_marker_line(self):
        M = dr.DRAFT_MARKER
        self.assertEqual(dr.strip_marker(M), None)
        self.assertEqual(dr.strip_marker(M + "\nabc"), "abc")
        for c in (None, "abc", M + "abc", "x" + M, M.lower(), M[:-1], "abc\n" + M):
            self.assertEqual(dr.strip_marker(c), c)

    def test_m3_user_comment_resembling_the_marker_is_kept_whole(self):
        lookalike = "UNTESTED DRAFT produced by Rungstone? No: written by hand, keep"
        text = DEPS_EXPORT.replace('<Rung Number="0" Type="N">',
                                   '<Rung Number="0" Type="N"><Comment><![CDATA[%s]]></Comment>' % lookalike)
        dr.roundtrip(self.src(text), "P/R", self.out())
        self.assertEqual(self.written_rungs(self.out())[0]["comment"], dr.DRAFT_MARKER + "\n" + lookalike)

    def test_m3_source_comment_already_holding_the_marker_is_refused(self):
        text = DEPS_EXPORT.replace('<Rung Number="0" Type="N">',
                                   '<Rung Number="0" Type="N"><Comment><![CDATA[%s\nold]]></Comment>' % dr.DRAFT_MARKER)
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(self.src(text), "P/R", self.out())
        self.assertIn("marker", str(cm.exception))
        self.assertFalse(os.path.exists(self.out()))

    def test_m3_new_rungs_carry_the_marker(self):
        dn.new(MODEL, "P", "R", "33.01", self.out())
        pr = pp.parse_file(self.out(), pp.Ctx())
        rungs = next(x for x in pr["routines"] if x["id"] == "P/R")["rungs"]
        self.assertTrue(rungs)
        for r in rungs:
            self.assertTrue(r["comment"] == dr.DRAFT_MARKER or r["comment"].startswith(dr.DRAFT_MARKER + "\n"))


PARAM_PROGRAMS = """<Program Name="P" MainRoutineName="R">
<Tags><Tag Name="pin" TagType="Base" DataType="BOOL" Usage="Input" ExternalAccess="Read/Write"/>
<Tag Name="b" TagType="Base" DataType="BOOL" ExternalAccess="Read/Write"/></Tags>
<Routines><Routine Name="R" Type="RLL"><RLLContent>
<Rung Number="0" Type="N"><Text><![CDATA[%s]]></Text></Rung>
</RLLContent></Routine></Routines>
%s
</Program>
<Program Name="Q" MainRoutineName="M">
<Tags><Tag Name="pub" TagType="Base" DataType="BOOL" Usage="Public" ExternalAccess="Read/Write"/>
<Tag Name="qout" TagType="Base" DataType="BOOL" Usage="Output" ExternalAccess="Read/Write"/></Tags>
<Routines><Routine Name="M" Type="RLL"><RLLContent><Rung Number="0" Type="N"><Text><![CDATA[NOP();]]></Text></Rung></RLLContent></Routine></Routines>
%s
</Program>"""


def param_export(rung, p_conns="", q_conns="", modules=None, ctrl_tags="", target="Controller"):
    """DEPS_EXPORT with programs P (rung under test, input parameter pin) and Q (public tag pub, output qout)."""
    text = DEPS_EXPORT.replace('TargetType="Controller"', 'TargetType="%s"' % target)
    i, j = text.index('<Program Name="P"'), text.index("</Program>") + len("</Program>")
    wrap = lambda c: "<ParameterConnections>%s</ParameterConnections>" % c if c else ""
    text = text[:i] + PARAM_PROGRAMS % (rung, wrap(p_conns), wrap(q_conns)) + text[j:]
    if modules is not None:
        text = with_modules(text, modules)
    if ctrl_tags:
        text = text.replace('<Tag Name="Cfg"', ctrl_tags + '<Tag Name="Cfg"', 1)
    return text


def conn(a, b):
    return '<ParameterConnection EndPoint1="%s" EndPoint2="%s"/>' % (a, b)


SAFE_MODS = LOCAL + module("Adapter", "1734-AENTR", "Local", "1") + module("SafeIn", "1734-IB8S", "Adapter", "2") + \
    module("SafeOut", "1734-OB8S", "Adapter", "3") + module("Std", "1734-IB8", "Adapter", "4") + \
    module("GL", "1756-L83ES", "Local", "5") + module("CL", "1756-L83E", "Local", "6")


class Round3FindingTests(Base):
    """Findings of the third review of PR #29 (5922b63): every way a rung's tag reference can reach an I/O module
    is resolved to the module and refused when it is a safety module, or named as not established."""

    src = RereviewFindingTests.src
    refused = RereviewFindingTests.refused
    second_line = RereviewFindingTests.second_line

    def written(self, text, name="w.L5X"):
        res = dr.roundtrip(self.src(text, "s_" + name), "P/R", self.out(name))
        self.assertTrue(os.path.exists(self.out(name)))
        return res

    def undetermined(self, res):
        return [x["reference"] for x in res["not_established"]]

    # N1b: program parameters and ParameterConnections
    def test_n1b_input_parameter_connected_to_a_safety_module_is_refused(self):
        self.refused(param_export("XIC(pin)OTE(b);", conn("\\P.pin", "SafeIn:I.Pt00Data"), modules=SAFE_MODS),
                     "SafeIn")

    def test_n1b_connection_listed_the_other_way_round_is_refused(self):
        self.refused(param_export("XIC(pin)OTE(b);", conn("SafeIn:I.Pt00Data", "\\P.pin"), modules=SAFE_MODS),
                     "SafeIn")

    def test_n1b_connection_through_another_program_is_followed(self):
        # P.pin <- Q.qout, and Q.qout is connected to the safety input
        self.refused(param_export("XIC(pin)OTE(b);", conn("\\P.pin", "\\Q.qout"),
                                  conn("\\Q.qout", "SafeIn:I.Pt00Data"), modules=SAFE_MODS), "SafeIn")

    def test_n1b_connection_to_a_controller_alias_of_a_safety_point_is_refused(self):
        tag = '<Tag Name="DoorIn" TagType="Alias" AliasFor="SafeIn:I.Pt01Data" ExternalAccess="Read/Write"/>\n'
        self.refused(param_export("XIC(pin)OTE(b);", conn("\\P.pin", "DoorIn"), modules=SAFE_MODS,
                                  ctrl_tags=tag), "SafeIn")

    def test_n1b_other_program_tag_named_in_the_rung_is_followed(self):
        self.refused(param_export("XIC(\\Q.pub)OTE(b);", q_conns=conn("\\Q.pub", "SafeOut:O.Pt00Data"),
                                  modules=SAFE_MODS), "SafeOut")

    def test_n1b_output_parameter_written_by_the_rung_is_followed(self):
        text = param_export("XIC(b)OTE(pin);", conn("\\P.pin", "SafeOut:O.Pt00Data"), modules=SAFE_MODS)
        self.refused(text.replace('Name="pin" TagType="Base" DataType="BOOL" Usage="Input"',
                                  'Name="pin" TagType="Base" DataType="BOOL" Usage="Output"'), "SafeOut")

    def test_n1b_connection_to_a_standard_module_is_written_with_no_note(self):
        res = self.written(param_export("XIC(pin)OTE(b);", conn("\\P.pin", "Std:I.Data.0"), modules=STD_MODS))
        self.assertEqual(res["not_established"], [])

    def test_n1b_connection_to_a_module_the_export_lacks_is_not_determined(self):
        res = self.written(param_export("XIC(pin)OTE(b);", conn("\\P.pin", "Gone:I.Data.0"), modules=STD_MODS))
        # listed under the name the rung uses, with the module it could not resolve in the reason
        self.assertEqual(self.undetermined(res), ["pin"])
        self.assertIn("module Gone", res["not_established"][0]["why"])

    def test_n1b_parameter_whose_connections_the_export_does_not_carry_is_not_determined(self):
        res = self.written(param_export("XIC(pin)OTE(b);", target="Rung"))
        self.assertEqual(self.undetermined(res), ["pin"])
        self.assertIn("parameter", res["not_established"][0]["why"])

    def test_n1b_unconnected_parameter_in_a_whole_controller_export_is_not_established(self):
        # round 4: positive evidence only; a parameter with no connection in the export is listed
        res = self.written(param_export("XIC(pin)OTE(b);", modules=STD_MODS))
        self.assertEqual(self.undetermined(res), ["pin"])

    # N1c: consumed and produced tags
    def consumed(self, producer):
        return ('<Tag Name="Rx" TagType="Consumed" DataType="DINT" ExternalAccess="Read/Write">'
                '<ConsumeInfo Producer="%s" RemoteTag="Tx" RemoteInstance="0" RPI="20" Unicast="false"/></Tag>\n'
                % producer)

    def test_n1c_consumed_tag_from_a_safety_controller(self):
        # round 4: the safety controller in the export stops the whole export at the gate
        with self.assertRaises(dr.DraftError) as cm:
            self.written(param_export("XIC(Rx.0)OTE(b);", modules=SAFE_MODS, ctrl_tags=self.consumed("GL")))
        self.assertIn("1756-L83ES", str(cm.exception))
        notes = self.second_line(param_export("XIC(Rx.0)OTE(b);", modules=SAFE_MODS, ctrl_tags=self.consumed("GL")))
        self.assertIn("GL", dict((x["reference"], x["why"]) for x in notes)["Rx"])

    def test_n1c_consumed_tag_from_an_unknown_producer_is_not_determined(self):
        res = self.written(param_export("XIC(Rx.0)OTE(b);", modules=STD_MODS, ctrl_tags=self.consumed("Far")))
        self.assertEqual(self.undetermined(res), ["Rx"])

    def test_n1c_consumed_tag_from_a_standard_controller_is_not_established(self):
        # round 4: consumed data comes from another controller, which the export does not describe
        res = self.written(param_export("XIC(Rx.0)OTE(b);", modules=STD_MODS, ctrl_tags=self.consumed("CL")))
        self.assertEqual(self.undetermined(res), ["Rx"])

    def test_n1c_produced_tag_is_not_determined(self):
        tag = ('<Tag Name="Tx" TagType="Produced" DataType="DINT" ExternalAccess="Read/Write">'
               '<ProduceInfo ProduceCount="2" PLC5Type="false"/></Tag>\n')
        res = self.written(param_export("XIC(b)MOV(1,Tx);", modules=STD_MODS, ctrl_tags=tag))
        self.assertEqual(self.undetermined(res), ["Tx"])

    # modules named without a tag: immediate output, module object access, message paths
    def test_module_named_by_iot_or_gsv_is_refused(self):
        self.refused(param_export("XIC(b)IOT(SafeOut);", modules=SAFE_MODS), "SafeOut")
        self.refused(param_export("GSV(Module,SafeIn,FaultCode,b);", modules=SAFE_MODS), "SafeIn")

    def message(self, path):
        return ('<Tag Name="Msg1" TagType="Base" DataType="MESSAGE" ExternalAccess="Read/Write"><Data Format="Message">'
                '<MessageParameters MessageType="CIP Generic" Service="14" Class="1" Instance="1" Attribute="1" '
                'ConnectionPath="%s"/></Data></Tag>\n' % path)

    def test_message_to_a_safety_module_is_refused_and_an_unresolved_path_is_named(self):
        self.refused(param_export("XIC(b)MSG(Msg1);", modules=SAFE_MODS, ctrl_tags=self.message("SafeIn")), "SafeIn")
        res = self.written(param_export("XIC(b)MSG(Msg1);", modules=STD_MODS, ctrl_tags=self.message("1, 0, 2, 5")))
        self.assertEqual(self.undetermined(res), ["Msg1"])
        res = self.written(param_export("XIC(b)MSG(Msg1);", modules=STD_MODS, ctrl_tags=self.message("Std")), "m2.L5X")
        self.assertEqual(res["not_established"], [])

    # paths the previous fix already closed, kept as tests of the class
    def test_indexed_indirect_and_aoi_argument_paths_are_refused(self):
        self.refused(param_export("MOV(Adapter:2:I.Data[b],b);", modules=SAFE_MODS), "Adapter:2")
        self.refused(param_export("XIC(b)COP(SafeIn:I,b,1);", modules=SAFE_MODS), "SafeIn")
        self.refused(param_export("XIC(b)OTE(Cfg.In.V.0)XIC(SafeIn:I.Pt00Data)OTE(b);", modules=SAFE_MODS), "SafeIn")

    def test_status_flags_are_not_taken_for_modules(self):
        # S:FS (first scan), S:N, S:Z, S:V, S:C, S:MINOR are controller status flags, not a module named S
        res = self.written(param_export("XIC(S:FS)XIO(S:MINOR)OTE(b);", modules=STD_MODS))
        self.assertEqual(res["not_established"], [])
        res = self.written(param_export("XIC(S:FS)OTE(b);"), "nomods.L5X")
        self.assertEqual(res["not_established"], [])

    # minors
    def test_deeply_nested_branches_are_refused_not_crashed(self):
        rung = "[" * 400 + "XIC(b)" + "]" * 400 + "OTE(b);"
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(self.src(param_export(rung)), "P/R", self.out())
        self.assertIn("nested", str(cm.exception))

    def test_legacy_branch_keywords_are_refused(self):
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(self.src(param_export("BST XIC(b) NXB XIC(pin) BND OTE(b);")), "P/R", self.out())
        self.assertIn("not Logix rung text", str(cm.exception))
        self.assertFalse(os.path.exists(self.out()))

    def test_localized_comments_are_refused_not_flattened(self):
        text = param_export("XIC(b)OTE(b);").replace(
            '<Rung Number="0" Type="N"><Text><![CDATA[XIC(b)',
            '<Rung Number="0" Type="N"><Comment><LocalizedComment Lang="en-US"><![CDATA[Output]]></LocalizedComment>'
            '<LocalizedComment Lang="es-ES"><![CDATA[Salida]]></LocalizedComment></Comment><Text><![CDATA[XIC(b)')
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(self.src(text), "P/R", self.out())
        self.assertIn("localized", str(cm.exception).lower())

    def test_result_records_the_drafts_sha256(self):
        res = dr.roundtrip(FILL, "MainProgram/MainRoutine", self.out())
        self.assertEqual(res["sha256"], sha(self.out()))
        res = dn.new(MODEL, "P", "R", "33.01", self.out("n.L5X"))
        self.assertEqual(res["sha256"], sha(self.out("n.L5X")))

    def test_control_characters_in_names_are_escaped_in_messages(self):
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(FILL, "Evil\u202e\x1b[31m/R", self.out())
        msg = str(cm.exception)
        self.assertNotIn("\x1b", msg)
        self.assertNotIn("\u202e", msg)
        self.assertIn("\\x1b", msg)
        self.assertIn("\\u202e", msg)


STD_MODS = LOCAL + module("Adapter", "1734-AENTR", "Local", "1") + module("Std", "1734-IB8", "Adapter", "4") + \
    module("ENB", "1756-EN2T", "Local", "2") + module("CL", "1756-L83E", "Local", "6")
GATE_MSG = "Rungstone does not write drafts from projects that contain safety content"


class Round4GateTests(Base):
    """Fourth review of PR #29 (788f30c): a whole-export gate refuses any export that shows safety content anywhere,
    before any tracing. Every safety marker, and the reviewer's four cases. Each test failed before its fix."""

    src = RereviewFindingTests.src

    def gated(self, text, *words):
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(self.src(text), "P/R", self.out())
        self.assertFalse(os.path.exists(self.out()))
        msg = str(cm.exception)
        self.assertIn(GATE_MSG, msg)
        for w in words:
            self.assertIn(w, msg)
        return msg

    def base(self, **kw):
        kw.setdefault("modules", STD_MODS)
        return param_export("XIC(b)OTE(b);", **kw)   # a rung that touches nothing but a standard tag

    def test_standard_export_passes_the_gate(self):
        dr.roundtrip(self.src(self.base()), "P/R", self.out())

    def test_safety_controller_type(self):
        self.gated(self.base().replace('<Controller Use="Target" Name="C">',
                                       '<Controller Use="Target" Name="C" ProcessorType="1756-L83ES">'), "1756-L83ES")

    def test_safety_controller_type_compact_guardlogix(self):
        self.gated(self.base().replace('<Controller Use="Target" Name="C">',
                                       '<Controller Use="Target" Name="C" ProcessorType="5069-L330ERMS2">'))

    def test_safety_task(self):
        self.gated(self.base().replace("</Programs>", '</Programs><Tasks><Task Name="ST" Type="PERIODIC" Class="Safety">'
                                       '<ScheduledPrograms><ScheduledProgram Name="Q"/></ScheduledPrograms></Task></Tasks>'),
                   "Task ST")

    def test_safety_program(self):
        self.gated(self.base().replace('<Program Name="Q" MainRoutineName="M">',
                                       '<Program Name="Q" MainRoutineName="M" Class="Safety">'), "Program Q")

    def test_safety_routine(self):
        self.gated(self.base().replace('<Routine Name="M" Type="RLL">', '<Routine Name="M" Type="RLL" Class="Safety">'),
                   "Routine M")

    def test_safety_tag_class(self):
        self.gated(self.base().replace('<Tag Name="Other" TagType="Base"', '<Tag Name="Other" TagType="Base" Class="Safety"'),
                   "Tag Other")

    def test_safety_data_type_and_aoi_class(self):
        self.gated(self.base().replace('<DataType Name="Unused" Family="NoFamily" Class="User">',
                                       '<DataType Name="Unused" Family="NoFamily" Class="Safety">'), "DataType Unused")
        self.gated(self.base().replace('<AddOnInstructionDefinition Name="Ramp" Revision="1.0">',
                                       '<AddOnInstructionDefinition Name="Ramp" Revision="1.0" Class="Safety">'), "Ramp")

    def test_safety_instruction_in_another_routine(self):
        self.gated(self.base().replace("<![CDATA[NOP();]]>", "<![CDATA[DCS(Gate1,x);]]>"), "DCS")

    def test_safety_signature_and_controller_safety_settings(self):
        self.gated(self.base().replace("<DataTypes>", '<SafetyInfo SafetySignature="16#0000_4a74_0352_14ab"/><DataTypes>'),
                   "signature")
        self.gated(self.base().replace("<DataTypes>", '<SafetyInfo SafetyLocked="false" SafetyLevel="SIL2/PLd"/><DataTypes>'),
                   "SafetyInfo")

    def test_zero_signature_and_safety_disabled_pass(self):
        text = self.base().replace("<DataTypes>", '<SafetyInfo SafetySignature="16#0000_0000_0000_0000"/>'
                                   '<SafetyInfo SafetyEnabled="false"/><DataTypes>')
        dr.roundtrip(self.src(text), "P/R", self.out())

    def test_safety_module_anywhere_in_the_export(self):
        self.gated(self.base(modules=STD_MODS + module("SafeIn", "1734-IB8S", "Adapter", "2")), "SafeIn", "1734-IB8S")

    def test_safety_enabled_module(self):
        self.gated(self.base(modules=STD_MODS + module("Odd", "1734-XX99", "Adapter", "2", ' SafetyEnabled="true"')),
                   "Odd", "SafetyEnabled")

    def test_safety_catalogs_from_the_review(self):
        for cat in ("1734-IE4S", "1756-OBV8S", "5094-IB16S", "5094-OB16S", "2198-D057-ERS3", "2198-H008-ERS2",
                    "1756-L7SP", "1756-L8SP"):
            self.gated(self.base(modules=STD_MODS + module("M1", cat, "Local", "7")), cat)

    def test_safety_partner(self):
        self.gated(self.base(modules=STD_MODS + module("Partner", "1756-L7SP", "Local", "1")), "Partner")

    def test_safety_module_data_type_on_a_tag(self):
        tag = '<Tag Name="Rack:3:I" TagType="Base" DataType="AB:1734_IB8S:I:0" ExternalAccess="Read/Write"/>\n'
        self.gated(self.base(ctrl_tags=tag), "Rack:3:I")

    # the reviewer's four cases, as they were built: each export holds the safety module
    def test_m1_controller_level_parameter_connection(self):
        text = param_export("XIC(pin)OTE(b);", modules=STD_MODS + module("SafeIn", "1734-IB8S", "Adapter", "2"))
        text = text.replace("</Programs>", "</Programs><ParameterConnections>%s</ParameterConnections>"
                            % conn("\\P.pin", "SafeIn:I.Pt00Data"))
        self.gated(text)

    def test_m2_reference_only_module_is_not_established(self):
        text = param_export("XIC(SafeRef:I.Pt00Data)OTE(b);", modules=STD_MODS + '<Module Use="Reference" Name="SafeRef"></Module>')
        res = dr.roundtrip(self.src(text), "P/R", self.out())
        self.assertIn("SafeRef:I", [x["reference"] for x in res["not_established"]])

    def test_m3_jsr_parameter(self):
        self.gated(param_export("JSR(Sub,1,SafeIn:I.Pt00Data);", modules=STD_MODS + module("SafeIn", "1734-IB8S", "Adapter", "2")))

    def test_m4_multi_hop_message_path(self):
        mods = STD_MODS + module("GL", "1756-L83ES", "ENB", "10.0.0.7").replace('ParentModPortId="1"', 'ParentModPortId="2"')
        self.gated(param_export("XIC(b)MSG(Msg1);", modules=mods,
                                ctrl_tags=Round3FindingTests.message(None, "ENB, 2, 10.0.0.7, 1, 0")))


class Round4EvidenceTests(Base):
    """For exports that pass the gate: a rung is written without a note only when every name it uses resolves to
    something positively known to be standard. Each test failed before its fix."""

    src = RereviewFindingTests.src

    def notes(self, rung, **kw):
        kw.setdefault("modules", STD_MODS)
        name = "o%d.L5X" % len(os.listdir(self.tmp))
        res = dr.roundtrip(self.src(param_export(rung, **kw), "s" + name), "P/R", self.out(name))
        return dict((x["reference"], x["why"]) for x in res["not_established"]), res

    def test_standard_tags_and_known_standard_module_io_have_no_note(self):
        notes, res = self.notes("XIC(b)XIC(Std:I.Data.0)XIC(Cfg.In.V.0)XIC(S:FS)OTE(Other);")
        self.assertEqual(notes, {})
        self.assertIn("Safety I/O check", res["safety_check"])

    def test_name_not_defined_in_the_export(self):
        notes, _ = self.notes("XIC(Nowhere)OTE(b);")
        self.assertIn("not defined", notes["Nowhere"])

    def test_module_not_described(self):
        notes, _ = self.notes("XIC(Gone:I.Data.0)OTE(b);")
        self.assertIn("Gone", notes["Gone:I"])

    def test_unknown_catalog(self):
        notes, _ = self.notes("XIC(Pro:I.Data.0)OTE(b);", modules=STD_MODS + module("Pro", "MVI56E-MCM", "Local", "3"))
        self.assertIn("MVI56E-MCM", notes["Pro:I"])

    def test_reference_only_module(self):
        notes, _ = self.notes("XIC(R1:I.Data.0)OTE(b);", modules=STD_MODS + '<Module Use="Reference" Name="R1"></Module>')
        self.assertIn("only by name", notes["R1:I"])

    def test_parameter_without_a_connection_even_in_a_whole_controller_export(self):
        notes, _ = self.notes("XIC(pin)OTE(b);")
        self.assertIn("connection", notes["pin"])

    def test_parameter_connected_to_known_standard_io_has_no_note(self):
        notes, _ = self.notes("XIC(pin)OTE(b);", p_conns=conn("\\P.pin", "Std:I.Data.0"))
        self.assertEqual(notes, {})

    def test_jsr_parameters_are_checked(self):
        notes, _ = self.notes("JSR(Sub,2,Nowhere,Gone:I.Data.0);")
        self.assertIn("Nowhere", notes)
        self.assertIn("Gone:I", notes)

    def test_subroutine_parameters_are_not_established(self):
        notes, _ = self.notes("SBR(b)XIC(b)RET(Other);")
        self.assertIn("b", notes)
        self.assertIn("Other", notes)

    def test_message_paths(self):
        msg = Round3FindingTests.message
        notes, _ = self.notes("XIC(b)MSG(Msg1);", ctrl_tags=msg(None, "Std"))
        self.assertEqual(notes, {})
        notes, _ = self.notes("XIC(b)MSG(Msg1);", ctrl_tags=msg(None, "THIS"))
        self.assertEqual(notes, {})
        notes, _ = self.notes("XIC(b)MSG(Msg1);", ctrl_tags=msg(None, "ENB, 2, 10.0.0.9"))
        self.assertIn("10.0.0.9", notes["Msg1"])
        empty = msg(None, "").replace(' ConnectionPath=""', "")
        notes, _ = self.notes("XIC(b)MSG(Msg1);", ctrl_tags=empty)
        self.assertIn("path", notes["Msg1"])

    def test_axis_to_drive(self):
        axis = ('<Tag Name="Ax1" TagType="Base" DataType="AXIS_CIP_DRIVE" ExternalAccess="Read/Write"><Data Format="Axis">'
                '<AxisParameters MotionModule="Drive2:Ch1"/></Data></Tag>\n')
        notes, _ = self.notes("XIC(b)MSO(Ax1,MsoCtl);", ctrl_tags=axis,
                              modules=STD_MODS + module("Drive2", "2198-H008-ER", "ENB", "10.0.0.8"))
        self.assertIn("Drive2", notes["Ax1"])

    def test_consumed_and_produced_tags(self):
        cons = Round3FindingTests.consumed(None, "CL")
        notes, _ = self.notes("XIC(Rx.0)OTE(b);", ctrl_tags=cons)
        self.assertIn("Rx", notes)

    def test_add_on_instruction_logic_is_refused(self):
        src = self.src(DEPS_EXPORT.replace('<Tag Name="Cfg"', '<Tag Name="Cfg"'), "aoi.L5X")
        with self.assertRaises(dr.DraftError) as cm:
            dr.roundtrip(src, "AOI:Ramp/Logic", self.out())
        self.assertIn("add-on instruction", str(cm.exception))


class Round4TracingTests(Base):
    """The tracing behind the gate (second line), called directly with an export the gate would refuse: M1 to M4."""

    def trace(self, rung, **kw):
        text = param_export(rung, **kw)
        nets = [gm.rll_graph(rung, 0)]
        return dr.refuse_safety_io(text, nets, "P")

    SAFE = STD_MODS + module("SafeIn", "1734-IB8S", "Adapter", "2")

    def test_m1_controller_level_connection_is_followed(self):
        text = param_export("XIC(pin)OTE(b);", modules=self.SAFE).replace(
            "</Programs>", "</Programs><ParameterConnections>%s</ParameterConnections>" % conn("\\P.pin", "SafeIn:I.Pt00Data"))
        with self.assertRaises(dr.DraftError):
            dr.refuse_safety_io(text, [gm.rll_graph("XIC(pin)OTE(b);", 0)], "P")

    def test_m2_reference_only_module_is_noted(self):
        notes = self.trace("XIC(SafeRef:I.Pt00Data)OTE(b);", modules=STD_MODS + '<Module Use="Reference" Name="SafeRef"></Module>')
        self.assertIn("SafeRef:I", [x["reference"] for x in notes])

    def test_m3_jsr_argument_is_followed(self):
        with self.assertRaises(dr.DraftError):
            self.trace("JSR(Sub,1,SafeIn:I.Pt00Data);", modules=self.SAFE)
        with self.assertRaises(dr.DraftError):
            self.trace("JSR(Sub,0,SafeIn:I.Pt00Data);", modules=self.SAFE)

    def test_m4_every_hop_of_a_message_path_is_walked(self):
        mods = STD_MODS + module("GL", "1756-L83ES", "ENB", "10.0.0.7").replace('ParentModPortId="1"', 'ParentModPortId="2"')
        with self.assertRaises(dr.DraftError):
            self.trace("XIC(b)MSG(Msg1);", modules=mods, ctrl_tags=Round3FindingTests.message(None, "ENB, 2, 10.0.0.7, 1, 0"))
        with self.assertRaises(dr.DraftError):
            self.trace("XIC(b)MSG(Msg1);", modules=self.SAFE, ctrl_tags=Round3FindingTests.message(None, "Adapter, 1, 2"))


class Round5Tests(Base):
    """Fifth review of PR #29 (59d5733). P1: "known standard" must be positive evidence, not a family prefix; gate
    hardening; two note wordings. Each test failed before its fix."""

    src = RereviewFindingTests.src
    gated = Round4GateTests.gated
    base = Round4GateTests.base
    notes = Round4EvidenceTests.notes

    SAFETY_SHAPED = ("1756-L73SXT", "1768-L43S", "1768-L45S", "1756-L84ESK", "1756-L83ESK", "1756-LSP", "1756-L7SP",
                     "1756-L8SPK", "1769-L33ERMS", "1769-L36ERMOS", "5069-L330ERMS2", "5069-L320ERS2K", "1756-IB16ISOE",
                     "1769-IQ16S", "1756-ZZ9S", "1734-IB8S/A", "5094-IB16SXT", "1756-L99SZ", "1715-OB8DE",
                     "1757-IB16", "MVI56E-MCM", "2198-H008-ERS2", "")
    STANDARD = ("1756-L83E", "1756-L71", "1756-L73XT", "1756-EN2T", "1756-EN2TR", "1756-IF16", "1756-OB16E",
                "1734-AENTR", "1734-IB8", "1734-IE4C", "1769-L33ER", "1769-IQ16", "5069-L330ER", "5094-AEN2TR",
                "5094-IB16", "1794-AENT", "1756-IB16/A", "1783-BMS10CGL")

    # P1: known standard is a positive match that excludes every safety form
    def test_safety_shaped_and_unknown_catalogs_are_not_known_standard(self):
        for cat in self.SAFETY_SHAPED:
            self.assertFalse(dr.known_standard_catalog(cat), cat)

    def test_listed_standard_catalogs_are_known_standard(self):
        for cat in self.STANDARD:
            self.assertTrue(dr.known_standard_catalog(cat), cat)

    def test_safety_controllers_from_the_review_are_refused_by_the_gate(self):
        for cat in ("1756-L73SXT", "1768-L43S", "1768-L45S", "1756-L84ESK", "1756-LSP"):
            self.gated(self.base().replace('<Controller Use="Target" Name="C">',
                                           '<Controller Use="Target" Name="C" ProcessorType="%s">' % cat), cat)
            self.gated(self.base(modules=STD_MODS + module("GL2", cat, "Local", "8")), cat)

    def test_a_safety_shaped_catalog_the_gate_does_not_know_is_not_established(self):
        notes, _ = self.notes("XIC(Odd:I.Data.0)OTE(b);", modules=STD_MODS + module("Odd", "1769-IQ16S", "Local", "3"))
        self.assertIn("1769-IQ16S", notes["Odd:I"])
        notes, _ = self.notes("GSV(Module,Odd,FaultCode,b);",
                              modules=STD_MODS + module("Odd", "1756-IB16ISOE", "Local", "3"))
        self.assertIn("1756-IB16ISOE", notes["Odd"])

    # gate hardening
    def test_safety_enabled_in_any_case(self):
        for v in ("True", "TRUE"):
            self.gated(self.base(modules=STD_MODS + module("Odd", "1734-IB8", "Adapter", "2",
                                                            ' SafetyEnabled="%s"' % v)), "SafetyEnabled")

    def test_lowercase_safety_class(self):
        self.gated(self.base().replace('<Program Name="Q" MainRoutineName="M">',
                                       '<Program Name="Q" MainRoutineName="M" Class="safety">'), "Program Q")

    def test_lowercase_safety_instruction_in_another_routine(self):
        self.gated(self.base().replace("<![CDATA[NOP();]]>", "<![CDATA[estop(E1,x);]]>"), "estop")

    def test_safety_tag_map(self):
        self.gated(self.base().replace("<DataTypes>", "<SafetyTagMap> StdA=SafeA </SafetyTagMap><DataTypes>"),
                   "SafetyTagMap")

    # protected content: real Rockwell library exports carry EncodedData with no Class at all (raC_Tec_* in the
    # corpus), so protected content is not refused whole; a safety-class one is, and a rung that uses a protected
    # add-on instruction not marked standard is not established
    ENC = ('<EncodedData EncodedType="AddOnInstructionDefinition" Name="Prot"%s EncryptionConfig="2">AAAA'
           '</EncodedData>')

    def with_protected(self, cls="", rung="XIC(b)OTE(b);"):
        text = param_export(rung, modules=STD_MODS,
                            ctrl_tags='<Tag Name="PI" TagType="Base" DataType="Prot" ExternalAccess="None"/>\n')
        self.assertIn("<AddOnInstructionDefinitions>", text)
        return text.replace("<AddOnInstructionDefinitions>", "<AddOnInstructionDefinitions>" + self.ENC % cls, 1)

    def test_safety_class_protected_content_is_refused(self):
        for cls in (' Class="Safety"', ' Class="safety"'):
            self.gated(self.with_protected(cls), "EncodedData Prot")

    def test_a_rung_using_protected_content_not_marked_standard_is_not_established(self):
        res = dr.roundtrip(self.src(self.with_protected(rung="XIC(PI.Done)OTE(b);"), "pa.L5X"), "P/R", self.out("a.L5X"))
        notes = dict((x["reference"], x["why"]) for x in res["not_established"])
        self.assertIn("source-protected", notes.get("PI", ""))
        res = dr.roundtrip(self.src(self.with_protected(' Class="Standard"', "XIC(PI.Done)OTE(b);"), "pb.L5X"),
                           "P/R", self.out("b.L5X"))
        self.assertNotIn("PI", [x["reference"] for x in res["not_established"]])

    def test_protected_content_the_rungs_do_not_use_does_not_stop_the_draft(self):
        res = dr.roundtrip(self.src(self.with_protected()), "P/R", self.out())
        self.assertEqual(res["not_established"], [])

    # note wording
    def test_slot_of_a_listed_module_says_the_export_does_not_say_which_module(self):
        notes, _ = self.notes("XIC(Adapter:6:I.Data.0)OTE(b);")
        self.assertIn("does not say which module is in slot 6 of Adapter", notes["Adapter:6:I"])
        notes, _ = self.notes("XIC(Nope:6:I.Data.0)OTE(b);")
        self.assertIn("no module Nope", notes["Nope:6:I"])

    def test_event_argument_is_a_task_name(self):
        notes, _ = self.notes("XIC(b)EVENT(EvTask);")
        self.assertNotIn("EvTask", notes)


if __name__ == "__main__":
    unittest.main()
