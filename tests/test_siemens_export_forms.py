"""SimaticML forms found in real TIA Portal exports (V14 SP1 to V21) that the reader used to drop or misread.

The fixtures in fixtures/plc/siemens_export_forms/ were written for Rungstone. Each reproduces the element
structure seen in public exports, with its own names and logic:

- SCL calls held as <Access Scope="Call"><Instruction> or <CallInfo> with tokens and <Parameter> elements
  (were rendered "#Timer?();" and "x := ?();" with every argument lost);
- STL CALL with <Parameter Section> and the EMPTY_LINE / COMMENT marker tokens (were rendered
  "CALL 0 #x 27648 #y" and "EMPTY_LINE"; deps then listed CALL and EMPTY_LINE as tags);
- LAD/FBD call parameters of section InOut (were recorded as read only);
- GRAPH interlocks, supervisions and pre/post operations wrapped as <Interlock>, <Supervision> and
  <PermanentOperation> (were all "not read");
- <AutomaticTyped> on a box (raised a "not read" warning)."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
F = os.path.join(ROOT, "fixtures", "plc", "siemens_export_forms")
sys.path.insert(0, SCRIPTS)

import dependency_map as dm  # noqa: E402
import parse_project as pp  # noqa: E402


def parse_path(path):
    return pp.parse_file(path, pp.Ctx([]))


def parse(name):
    return parse_path(os.path.join(F, name))


def networks(project):
    return {str(n["number"]): n for r in project["routines"] for n in r.get("networks") or []}


def edited(name, old, new):
    """A temporary copy of a fixture with one edit, for the cases the reader must flag."""
    d = tempfile.mkdtemp()
    with open(os.path.join(F, name), encoding="utf-8") as f:
        text = f.read()
    assert old in text, old
    path = os.path.join(d, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.replace(old, new))
    return d, path


def tags(project):
    res = dm.analyse([project], [])
    return {t["tag"]: t for t in res["tags"]}, res


class SclCallTests(unittest.TestCase):
    def setUp(self):
        self.p = parse("FB_Level_SCL.xml")
        self.text = networks(self.p)["1"]["text"]

    def test_instruction_calls_keep_every_argument(self):
        self.assertIn("#Level := SCALE_X(MIN := 0.0, VALUE := NORM_X(MIN := 0, VALUE := #RawLevel, MAX := 27648), "
                      "MAX := 100.0);", self.text)

    def test_instance_call_keeps_its_inputs(self):
        self.assertIn("#HighDelay(IN := #Level > #HighLimit,", self.text)
        self.assertIn("PT := T#5S);", self.text)

    def test_block_call_with_tokens_keeps_output_direction(self):
        self.assertIn('"FC_Report"(Alarm := #HighDelay.Q, Latched => #HighAlarm);', self.text)

    def test_nothing_lost_and_no_warning(self):
        self.assertNotIn("?(", self.text)
        self.assertEqual(self.p.get("warnings") or [], [])

    def test_dependency_map_sees_the_arguments(self):
        t, _ = tags(self.p)
        self.assertTrue(t["FB_Level.RawLevel"].get("readers"))
        self.assertTrue(t["FB_Level.HighLimit"].get("readers"))
        self.assertTrue(t["FB_Level.HighAlarm"].get("writers"))

    def test_unknown_call_form_is_reported(self):
        d, path = edited("FB_Level_SCL.xml", '<CallInfo Name="FC_Report" BlockType="FC" UId="120">',
                         '<CallForm Name="FC_Report" UId="120">')
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read().replace("</CallInfo>", "</CallForm>")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            p = parse_path(path)
            self.assertIn("?CallForm#", networks(p)["1"]["text"])
            self.assertTrue(any("call written as <CallForm>" in w for w in p.get("warnings") or []), p.get("warnings"))
        finally:
            shutil.rmtree(d)


class StlTests(unittest.TestCase):
    def setUp(self):
        self.p = parse("FC_Analog_STL.xml")
        self.nets = networks(self.p)

    def test_call_rendered_with_instruction_and_parameter_names(self):
        lines = self.nets["1"]["text"].split("\n")
        self.assertEqual(lines[0], "//Scale the raw value")
        self.assertEqual(lines[1], "CALL NORM_X (*src_type=Int, dest_type=Real*)(MIN := 0, VALUE := #RawValue, "
                                   "MAX := 27648, Ret_Val => #Ratio)")
        self.assertEqual(lines[2], "")
        self.assertEqual(lines[3], 'CALL "FC_Limit"(Value := #Ratio, Total := #Counts, Result => #Scaled)')

    def test_marker_tokens_are_not_text(self):
        for n in self.nets.values():
            self.assertNotRegex(n["text"], r"EMPTY_LINE|\bCOMMENT\b")

    def test_instruction_names_rendered_as_mnemonics(self):
        self.assertEqual(self.nets["2"]["text"], "A #Enable\n= #Running")

    def test_refs_by_instruction_and_section(self):
        refs = {(r["tag"], r["access"]) for r in self.nets["1"]["refs"]}
        self.assertEqual(refs, {("#RawValue", "read"), ("#Ratio", "write"), ("#Ratio", "read"),
                                ("#Counts", "read"), ("#Counts", "write"), ("#Scaled", "write")})
        self.assertEqual([(r["tag"], r["access"]) for r in self.nets["2"]["refs"]],
                         [("#Enable", "read"), ("#Running", "write")])

    def test_dependency_map_has_no_mnemonic_tags_and_no_false_conflict(self):
        t, res = tags(self.p)
        names = {n.split(".")[-1] for n in t}
        self.assertFalse(names & {"CALL", "EMPTY_LINE", "COMMENT", "Assign"})
        self.assertTrue(t["FC_Analog.Scaled"].get("writers"))
        self.assertTrue(t["FC_Analog.Counts"].get("writers"))
        self.assertFalse([c for c in res["conflicts"] if c["type"] == "read_never_written"
                          and c["tag"].endswith(("Ratio", "Scaled"))])

    def test_literal_operands_are_not_tags(self):
        for typ, val in (("Bool", "TRUE"), ("Bool", "false"), ("Word", "16#6C00"), ("String", "'abc'"),
                         ("Real", "1.0e3"), ("Real", "-2.5E-1"), ("Word", "W#16#FF")):
            d, path = edited("FC_Analog_STL.xml", "<ConstantType>Int</ConstantType><ConstantValue>27648</ConstantValue>",
                             "<ConstantType>%s</ConstantType><ConstantValue>%s</ConstantValue>" % (typ, val))
            try:
                refs = {r["tag"] for r in networks(parse_path(path))["1"]["refs"]}
                self.assertNotIn(val, refs)
            finally:
                shutil.rmtree(d)

    def test_unknown_instruction_gets_unknown_access(self):
        d, path = edited("FC_Analog_STL.xml", '<StlToken Text="A" />', '<StlToken Text="QQ" />')
        try:
            refs = networks(parse_path(path))["2"]["refs"]
            self.assertIn({"tag": "#Enable", "access": "unknown", "instr": "QQ"}, refs)
        finally:
            shutil.rmtree(d)


class LadInOutTests(unittest.TestCase):
    def setUp(self):
        self.p = parse("OB_Cell_LAD.xml")
        self.nets = networks(self.p)

    def test_inout_argument_is_read_and_written(self):
        refs = {(r["tag"], r["access"]) for r in self.nets["1"]["refs"]}
        self.assertIn(('"CellData".Counters', "read"), refs)
        self.assertIn(('"CellData".Counters', "write"), refs)
        self.assertIn(('"CellData".Mode', "read"), refs)
        self.assertNotIn(('"CellData".Mode', "write"), refs)

    def test_dependency_map_lists_the_inout_writer(self):
        t, _ = tags(self.p)
        row = [v for k, v in t.items() if k.startswith('"CellData"')][0]
        self.assertTrue(any("(.counters)" in w for w in row.get("writers") or []), row)
        self.assertFalse(any("(.mode)" in w for w in row.get("writers") or []), row)

    def test_automatic_typed_is_read(self):
        self.assertEqual(self.p.get("warnings") or [], [])
        self.assertIn("<SrcType> automatic", self.nets["2"]["text"])


class GraphWrapperTests(unittest.TestCase):
    def setUp(self):
        self.p = parse("FB_Press_GRAPH.xml")
        self.nets = networks(self.p)

    def test_no_gap(self):
        self.assertEqual(self.p.get("warnings") or [], [])

    def test_interlock_and_supervision_networks(self):
        titles = {n.get("title"): n for n in self.nets.values()}
        il = titles["interlock of step PressDown"]
        self.assertTrue(il["text"].endswith("RESULT := #GuardClosed"))
        sv = titles["supervision of step PressDown"]
        self.assertTrue(sv["text"].endswith("RESULT := NOT #AtBottom"))
        self.assertIn("interlock of step Wait", titles)
        self.assertIn("supervision of step Wait", titles)

    def test_pre_operation_read(self):
        pre = [n for n in self.nets.values() if n.get("title") == "pre-operation 1"]
        self.assertEqual(len(pre), 1)
        self.assertEqual({(r["tag"], r["access"]) for r in pre[0]["refs"]}, {("#Reset", "read"), ("#Ready", "write")})

    def test_step_lists_its_condition_networks(self):
        chart = self.nets["1"]["graph"]
        step = [n for n in chart["nodes"] if n.get("name") == "PressDown"][0]
        self.assertEqual(len(step["interlocks"]), 1)
        self.assertEqual(len(step["supervisions"]), 1)

    def test_supervision_alarm_text_is_on_the_step(self):
        chart = self.nets["1"]["graph"]
        step = [n for n in chart["nodes"] if n.get("name") == "PressDown"][0]
        self.assertEqual(step["params"]["supervision alarm text"], "en-US: Ram did not reach the bottom")

    def test_changed_supervision_alarm_text_is_a_change(self):
        d, new = edited("FB_Press_GRAPH.xml", "Ram did not reach the bottom", "Ram stuck above the bottom")
        p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone"), "diff", "--json",
                            os.path.join(F, "FB_Press_GRAPH.xml"), new], capture_output=True, text=True, timeout=120)
        shutil.rmtree(d)
        self.assertEqual(p.returncode, 1, p.stderr)
        res = json.loads(p.stdout)
        self.assertEqual(res["summary"]["routines_changed"], 1)
        self.assertIn("Ram stuck above the bottom", p.stdout)

    def test_authored_unwrapped_form_still_read(self):
        p = parse_path(os.path.join(ROOT, "fixtures", "plc", "graphical", "siemens", "FB_Wash_GRAPH.xml"))
        self.assertFalse([w for w in p.get("warnings") or [] if re.search(r"Interlock|Supervision", w)])


if __name__ == "__main__":
    unittest.main()
