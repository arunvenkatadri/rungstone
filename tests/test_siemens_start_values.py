"""SimaticML start values: a change only in a <StartValue> must never read as "no differences".

Before this test, sml_members read a member's name and type and skipped its <StartValue>, so diff, review and
what-changed reported two data blocks that differ only in a start value as unchanged, and exited 0. The fixtures in
fixtures/plc/siemens_db_start_values/ were written for Rungstone (README there)."""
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
F = os.path.join(ROOT, "fixtures", "plc", "siemens_db_start_values")
sys.path.insert(0, SCRIPTS)

import dependency_map as dm  # noqa: E402
import diff_exports  # noqa: E402
import parse_project as pp  # noqa: E402

BEFORE = os.path.join(F, "DB_Line_before.xml")
# case: [(member, old, new)] every change the pair holds
CASES = {
    "plain": [("DB_Line.FillSetpoint", "42.5", "48.0")],
    "nested": [("DB_Line.Conveyor.Speed", "120", "95")],
    "deep": [("DB_Line.Conveyor.Limits.Ramp.Accel.Time", "T#2S", "T#500MS")],
    "array": [("DB_Line.RecipeSteps[1]", "20", "25")],
    "grid": [("DB_Line.Grid[1,0]", "true", None), ("DB_Line.Grid[0,1]", None, "true")],
    "struct_array": [("DB_Line.Stations[2].Enabled", "false", "true")],
    "udt": [("DB_Line.Pump.MinFlow", "3.0", "4.5")],
    "added": [("DB_Line.Conveyor.JamDelay", None, "T#3S")],
    "removed": [("DB_Line.CipEnabled", "true", None)],
    "constant": [("DB_Line.Conveyor.Speed", "120", "120 [ConstantName=LINE_SPEED]")],
}


def after(case):
    return os.path.join(F, "DB_Line_%s.xml" % case)


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True, text=True,
                       cwd=ROOT, timeout=120)
    return p.returncode, p.stdout + p.stderr


def diff_json(old, new):
    rc, out = cli("diff", old, new, "--json")
    return rc, json.loads(out[:out.rindex("}") + 1])


def edits(res):
    return [(x["member"], x["old"], x["new"]) for e in res["tag_data"]["changed"] for x in e["edits"]]


class EveryCaseIsAChange(unittest.TestCase):
    def test_diff_lists_each_start_value_with_before_and_after(self):
        for case, want in CASES.items():
            with self.subTest(case=case):
                rc, res = diff_json(BEFORE, after(case))
                self.assertEqual(rc, 1, case)
                self.assertEqual(sorted(edits(res), key=str), sorted(want, key=str))
                self.assertEqual(res["summary"]["tag_data_changed"], 1)
                e = res["tag_data"]["changed"][0]
                self.assertEqual((e["name"], e["scope"], e["where"]), ("DB_Line", "data block", "start values"))
                # what reads a start value is not traced: never "none found"
                self.assertEqual(e["usage"], "not determined")

    def test_markdown_of_each_command_names_the_value_and_exits_1(self):
        for case, want in CASES.items():
            member, old, new = want[0]
            for cmd in ("diff", "review", "what-changed"):
                with self.subTest(case=case, cmd=cmd):
                    rc, out = cli(cmd, BEFORE, after(case))
                    self.assertEqual(rc, 1, out)
                    self.assertNotRegex(out, r"(?i)no differences")
                    self.assertIn("`%s`" % member, out)
                    for v in (old, new):
                        self.assertIn("`%s`" % v if v is not None else "(none)", out)
                    if cmd != "diff":
                        self.assertIn("Start values changed", out)

    def test_what_changed_puts_it_in_the_attention_list(self):
        rc, out = cli("what-changed", BEFORE, after("plain"), "--json")
        r = json.loads(out[:out.rindex("}") + 1])
        self.assertEqual(r["summary"]["attention"], 1)
        self.assertIn("DB_Line.FillSetpoint", json.dumps(r["attention"]))

    def test_review_asks_a_question(self):
        rc, out = cli("review", BEFORE, after("nested"), "--json")
        r = json.loads(out[:out.rindex("}") + 1])
        qs = [q for q in r["questions"] if q.get("category") == "data"]
        self.assertEqual(len(qs), 1, r["questions"])
        self.assertIn("DB_Line.Conveyor.Speed", json.dumps(qs))

    def test_same_file_is_no_change(self):
        for cmd in ("diff", "review", "what-changed"):
            rc, out = cli(cmd, BEFORE, BEFORE)
            self.assertEqual(rc, 0, out)

    def test_not_compared_no_longer_says_start_values_are_left_out(self):
        rc, res = diff_json(BEFORE, after("plain"))
        self.assertFalse([x for x in res["not_compared"] if "start values of DBs" in x], res["not_compared"])


def block(kind, name, members, extra=""):
    return """<?xml version="1.0" encoding="utf-8"?>
<Document>
  <Engineering version="V18" />
  <%s ID="0">
    <AttributeList>
      <Interface><Sections xmlns="http://www.siemens.com/automation/Openness/SW/Interface/v5">
  <Section Name="Static">
%s
  </Section>
</Sections></Interface>
      <Name>%s</Name>
      <Number>3</Number>
      <ProgrammingLanguage>%s</ProgrammingLanguage>
    </AttributeList>%s
  </%s>
</Document>
""" % (kind, members, name, "DB" if "DB" in kind else "SCL", extra, kind)


class Shapes(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def pair(self, a, b, name="x.xml"):
        pa, pb = os.path.join(self.d, "a_" + name), os.path.join(self.d, "b_" + name)
        for p, t in ((pa, a), (pb, b)):
            with open(p, "w") as f:
                f.write(t)
        return pa, pb

    def test_fb_interface_and_plc_data_type_start_values(self):
        fb = '<Member Name="Gain" Datatype="Real"><StartValue>%s</StartValue></Member>'
        a, b = self.pair(block("SW.Blocks.FB", "FB_Dose", fb % "1.5"), block("SW.Blocks.FB", "FB_Dose", fb % "2.5"))
        rc, res = diff_json(a, b)
        self.assertEqual(rc, 1)
        self.assertEqual(edits(res), [("FB_Dose.Gain", "1.5", "2.5")])
        udt = """<?xml version="1.0" encoding="utf-8"?>
<Document><Engineering version="V18" /><SW.Types.PlcStruct ID="0"><AttributeList>
<Interface><Sections xmlns="http://www.siemens.com/automation/Openness/SW/Interface/v5"><Section Name="None">
<Member Name="Volume" Datatype="Int"><StartValue>%s</StartValue></Member></Section></Sections></Interface>
<Name>UDT_Dose</Name></AttributeList></SW.Types.PlcStruct></Document>"""
        a, b = self.pair(udt % "10", udt % "11", "udt.xml")
        rc, res = diff_json(a, b)
        self.assertEqual(rc, 1)
        self.assertEqual(edits(res), [("UDT_Dose.Volume", "10", "11")])

    def test_instance_db_informative_marking_is_part_of_the_value(self):
        m = '<Member Name="Gain" Datatype="Real"><StartValue%s>1.5</StartValue></Member>'
        a, b = self.pair(block("SW.Blocks.InstanceDB", "IDB", m % ' Informative="true"'),
                         block("SW.Blocks.InstanceDB", "IDB", m % ""))
        rc, res = diff_json(a, b)
        self.assertEqual(rc, 1)
        self.assertEqual(edits(res), [("IDB.Gain", "1.5 [Informative=true]", "1.5")])

    def test_unknown_child_inside_start_value_still_shows_a_change(self):
        m = '<Member Name="S" Datatype="Int"><StartValue><Odd V="%s" /></StartValue></Member>'
        a, b = self.pair(block("SW.Blocks.GlobalDB", "DB_X", m % 1), block("SW.Blocks.GlobalDB", "DB_X", m % 2))
        rc, res = diff_json(a, b)
        self.assertEqual(rc, 1)
        (member, old, new), = edits(res)
        self.assertEqual(member, "DB_X.S")
        self.assertIn("not read", old)
        self.assertNotEqual(old, new)

    def test_start_value_under_a_safety_named_type_is_fingerprint_only(self):
        m = ('<Member Name="Door" Datatype="&quot;UDT_EStop&quot;"><Sections><Section Name="None">'
             '<Member Name="Delay" Datatype="Time"><StartValue>%s</StartValue></Member></Section></Sections></Member>'
             '<Member Name="Speed" Datatype="Int"><StartValue>%s</StartValue></Member>')
        a, b = self.pair(block("SW.Blocks.GlobalDB", "DB_Cell", m % ("T#1S", "5")),
                         block("SW.Blocks.GlobalDB", "DB_Cell", m % ("T#9S", "5")))
        rc, res = diff_json(a, b)
        self.assertEqual(rc, 1)
        self.assertEqual(edits(res), [])
        text = json.dumps(res)
        self.assertNotIn("T#9S", text)
        self.assertNotIn("Delay", text)
        self.assertTrue([s for s in res["safety"] if "Safety-rated tag data" in s["name"]], res["safety"])

    def test_start_value_under_a_type_withheld_in_another_file(self):
        udt = """<?xml version="1.0" encoding="utf-8"?>
<Document><Engineering version="V18" /><SW.Types.PlcStruct ID="0"><AttributeList>
<Interface><Sections xmlns="http://www.siemens.com/automation/Openness/SW/Interface/v5"><Section Name="None">
<Member Name="Trip" Datatype="Bool" /></Section></Sections></Interface>
<Name>Shield</Name></AttributeList></SW.Types.PlcStruct></Document>"""
        # Shield's own name says nothing; it is withheld because a member of it is a safety type
        udt = udt.replace('Datatype="Bool"', 'Datatype="SAFEBOOL"')
        m = ('<Member Name="S" Datatype="&quot;Shield&quot;"><Sections><Section Name="None">'
             '<Member Name="Trip" Datatype="Bool"><StartValue>%s</StartValue></Member></Section></Sections></Member>')
        for side, v in (("a", "false"), ("b", "true")):
            os.makedirs(os.path.join(self.d, side))
            with open(os.path.join(self.d, side, "Shield.xml"), "w") as f:
                f.write(udt)
            with open(os.path.join(self.d, side, "DB_S.xml"), "w") as f:
                f.write(block("SW.Blocks.GlobalDB", "DB_S", m % v))
        rc, res = diff_json(os.path.join(self.d, "a"), os.path.join(self.d, "b"))
        self.assertEqual(rc, 1)
        self.assertEqual(edits(res), [])
        self.assertTrue([s for s in res["safety"] if "Safety-rated tag data" in s["name"]], res["safety"])

    def test_streamed_file_reads_the_same_start_values(self):
        saved = pp.STREAM_BYTES
        try:
            whole = pp.parse_file(BEFORE, pp.Ctx([]))["_tag_data"]
            pp.STREAM_BYTES = 0
            streamed = pp.parse_file(BEFORE, pp.Ctx([]))["_tag_data"]
        finally:
            pp.STREAM_BYTES = saved
        self.assertEqual(streamed, whole)
        self.assertEqual(len(whole[0]["values"]), 12)

    def test_user_constant_value(self):
        # a start value written with ConstantName takes the constant's value: a change there is a change too
        t = """<?xml version="1.0" encoding="utf-8"?>
<Document><Engineering version="V18" />
<SW.Tags.PlcTagTable ID="0"><AttributeList><Name>Consts</Name></AttributeList><ObjectList>
<SW.Tags.PlcUserConstant ID="1" CompositionName="UserConstants"><AttributeList><DataTypeName>Int</DataTypeName>
<Name>LINE_SPEED</Name><Value>%s</Value></AttributeList></SW.Tags.PlcUserConstant>
</ObjectList></SW.Tags.PlcTagTable></Document>"""
        a, b = self.pair(t % "120", t % "140", "c.xml")
        rc, res = diff_json(a, b)
        self.assertEqual(rc, 1)
        self.assertEqual(res["tags"]["changed"], [{"name": "LINE_SPEED", "scope": "constant",
                                                   "changes": {"value": {"old": "120", "new": "140"}}}])
        rc, out = cli("review", a, b)
        self.assertEqual(rc, 1)
        self.assertIn("The value of constant `LINE_SPEED` changed (`120` -> `140`)", out)

    def test_start_values_appearing_in_a_block_with_none(self):
        a, b = self.pair(block("SW.Blocks.GlobalDB", "DB_E", '<Member Name="A" Datatype="Int" />'),
                         block("SW.Blocks.GlobalDB", "DB_E", '<Member Name="A" Datatype="Int"><StartValue>7</StartValue></Member>'))
        rc, res = diff_json(a, b)
        self.assertEqual(rc, 1)
        self.assertEqual(edits(res), [("DB_E.A", None, "7")])


if __name__ == "__main__":
    unittest.main()
