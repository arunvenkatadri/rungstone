"""Rockwell tag data (tag_data.py): a change held only in tag data (a timer preset, a setpoint, a recipe value, a
module's configuration) is never reported as "no differences". Fixtures: fixtures/plc/tag_data (written for
Rungstone): v1, v2 (values edited) and running (the same project as v1, exported from a running controller)."""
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
FIX = os.path.join(ROOT, "fixtures", "plc", "tag_data")
V1, V2, RUN = (os.path.join(FIX, d, "Mixer.L5X") for d in ("v1", "v2", "running"))
L5K_FILE = os.path.join(ROOT, "fixtures", "plc", "l5k", "Fill_Station.L5K")
sys.path.insert(0, SCRIPTS)

import diff_exports as de  # noqa: E402
import parse_project as pp  # noqa: E402
import tag_data as td  # noqa: E402


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=300)
    return p.returncode, p.stdout


def cli_json(*args):
    rc, out = cli(*(list(args) + ["--json"]))
    return rc, json.loads(out)


def by_name(entries):
    return dict((e["name"], e) for e in entries)


def members(entry, key="edits"):
    return dict((x["member"], (x["old"], x["new"])) for x in entry.get(key) or [])


class Edited(unittest.TestCase):
    """v1 -> v2: values edited in tag data and nothing else."""

    @classmethod
    def setUpClass(cls):
        cls.rc, cls.res = cli_json("diff", V1, V2)
        cls.sec = cls.res["tag_data"]

    def test_never_silent(self):
        self.assertEqual(self.rc, 1)
        self.assertEqual(self.res["summary"]["tag_data_changed"], 8)

    def test_values_by_member(self):
        ch = by_name(self.sec["changed"])
        self.assertEqual(members(ch["Mixer_Timer"]), {"Mixer_Timer.PRE": ("5000", "3000")})
        self.assertEqual(ch["Mixer_Timer"]["edits"][0]["what"], "timer preset")
        self.assertEqual(members(ch["Speed_SP"]), {"Speed_SP": ("45.5", "50.0")})
        self.assertEqual(members(ch["Recipe_1"]), {"Recipe_1.Mix_Time": ("60000", "90000")})
        self.assertEqual(members(ch["Valve_1"]), {"Valve_1.Open_Time": ("2000", "2500")})
        self.assertEqual(members(ch["Batch_Name"]), {"Batch_Name": ("'Batch A'", "'Batch B'")})
        self.assertEqual(members(ch["AI_Card:C"]), {"AI_Card:C.Ch0Range": ("4", "3")})
        self.assertEqual(members(ch["Open_Time"]), {"Open_Time": ("2000", "2500")})
        self.assertEqual(ch["Open_Time"]["scope"], "aoi:Valve_Ctl")

    def test_where_the_tag_is_used(self):
        ch = by_name(self.sec["changed"])
        self.assertIn("MainProgram/MainRoutine rung 0 (TON)", ch["Mixer_Timer"]["used_by"])
        self.assertIn("timer", ch["Mixer_Timer"]["use_kinds"])
        self.assertIn("comparison", ch["Speed_SP"]["use_kinds"])
        self.assertIn("add-on instruction", ch["Valve_1"]["use_kinds"])
        self.assertEqual(ch["Batch_Name"]["used_by"], [])

    def test_message_is_fingerprinted_only(self):
        nd = by_name(self.sec["not_detailed"])
        self.assertEqual(list(nd), ["Report_Msg"])
        self.assertIn("Message", nd["Report_Msg"]["why"])

    def test_safety_tag_fingerprint_only(self):
        s = [x for x in self.res["safety"] if x["name"].startswith("Safety-rated tag data")]
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]["change"], "changed (content not compared)")
        names = set(e["name"] for k in ("changed", "not_detailed", "running_only") for e in self.sec[k])
        self.assertNotIn("Gate_Closed", names)
        self.assertNotIn("Gate_Closed", json.dumps(self.res))

    def test_markdown(self):
        rc, md = cli("diff", V1, V2)
        self.assertEqual(rc, 1)
        self.assertIn("## Tag data (values held in the export)", md)
        self.assertIn("`Mixer_Timer.PRE` (timer preset): 5000 -> 3000", md)
        self.assertIn("Used by: MainProgram/MainRoutine rung 0 (TON)", md)
        self.assertIn("**Report_Msg** (controller, MESSAGE): only the Message form of the data changed", md)

    def test_what_changed(self):
        rc, md = cli("what-changed", V1, V2)
        self.assertEqual(rc, 1)
        self.assertIn("### Tag data (values held in the export)", md)
        self.assertIn("- Tag data: 8 tag(s) with changed data", md)
        rc, r = cli_json("what-changed", V1, V2)
        self.assertTrue(r["summary"]["changed"])
        self.assertEqual(r["summary"]["tag_data_changed"], 8)
        att = dict((a["where"], a["why"]) for a in r["attention"])
        self.assertIn("controller Mixer_Timer (tag data)", att)
        self.assertIn("`Mixer_Timer.PRE` 5000 -> 3000", att["controller Mixer_Timer (tag data)"])
        self.assertIn("AI_Card:C (module configuration)", att)
        # a tag no logic that was read uses is listed, not an attention item
        self.assertFalse(any("Batch_Name" in w for w in att))
        self.assertIn("Mixer_Timer", json.dumps(r["data"]["tag_data"]))

    def test_page(self):
        d = tempfile.mkdtemp()
        try:
            page = os.path.join(d, "page.html")
            rc, _ = cli("what-changed", V1, V2, "--html", page)
            self.assertEqual(rc, 1)
            with open(page, encoding="utf-8") as f:
                html = f.read()
            self.assertIn('<h2 id="tag-data">', html)
            self.assertIn("Mixer_Timer.PRE</span> (timer preset): 5000 &rarr; 3000", html)
        finally:
            shutil.rmtree(d)


class Running(unittest.TestCase):
    """v1 -> running: the same project exported from a running controller. Reported, in their own group, and not
    attention items."""

    @classmethod
    def setUpClass(cls):
        cls.rc, cls.res = cli_json("diff", V1, RUN)
        cls.sec = cls.res["tag_data"]

    def test_reported_apart(self):
        self.assertEqual(self.rc, 1)
        self.assertEqual(self.sec["changed"], [])
        self.assertEqual(self.sec["not_detailed"], [])
        ro = by_name(self.sec["running_only"])
        self.assertEqual(sorted(ro), ["AI_Card:I", "Batch_Counter", "Mixer_Timer", "Mode", "Valve_1"])
        self.assertEqual(members(ro["Mixer_Timer"], "running"), {
            "Mixer_Timer.ACC": ("0", "1234"), "Mixer_Timer.EN": ("0", "1"), "Mixer_Timer.TT": ("0", "1")})
        self.assertEqual(ro["Mode"]["running"][0]["why_running"], "written by logic that was read")
        # Cmd is a required input (copied in on each scan), EnableOut is set by the instruction
        self.assertEqual(sorted(members(ro["Valve_1"], "running")), ["Valve_1.Cmd", "Valve_1.EnableOut"])

    def test_not_attention(self):
        rc, r = cli_json("what-changed", V1, RUN)
        self.assertEqual(rc, 1)
        self.assertFalse([a for a in r["attention"] if "tag data" in a["where"]])
        rc, md = cli("what-changed", V1, RUN)
        self.assertIn("Values that also change while the controller runs", md)

    def test_preset_with_running_values_is_attention(self):
        d = tempfile.mkdtemp()
        try:
            with open(RUN, encoding="utf-8") as f:
                text = f.read()
            text = text.replace('Name="PRE" DataType="DINT" Radix="Decimal" Value="5000"',
                                'Name="PRE" DataType="DINT" Radix="Decimal" Value="4000"', 1)
            path = os.path.join(d, "Mixer.L5X")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            rc, r = cli_json("what-changed", V1, path)
            sec = r["data"]["tag_data"]
            ch = by_name(sec["changed"])
            self.assertEqual(members(ch["Mixer_Timer"]), {"Mixer_Timer.PRE": ("5000", "4000")})
            self.assertEqual(sorted(members(ch["Mixer_Timer"], "running")),
                             ["Mixer_Timer.ACC", "Mixer_Timer.EN", "Mixer_Timer.TT"])
            self.assertTrue([a for a in r["attention"] if a["where"] == "controller Mixer_Timer (tag data)"])
        finally:
            shutil.rmtree(d)


def edited(src, pairs, name="Mixer.L5X"):
    """A copy of src in a new temporary folder with each (old, new) text replaced once; (folder, path)."""
    d = tempfile.mkdtemp()
    with open(src, encoding="utf-8") as f:
        text = f.read()
    for a, b in pairs:
        assert text.count(a) >= 1, a
        text = text.replace(a, b, 1)
    path = os.path.join(d, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return d, path


class FallsBackToFingerprint(unittest.TestCase):
    """Whatever the reader cannot take apart is still reported, as data changed but not compared in detail."""

    def run_case(self, pairs, src=V1):
        d, path = edited(src, pairs, os.path.basename(src))
        try:
            rc, res = cli_json("diff", src, path)
            return rc, res["tag_data"]
        finally:
            shutil.rmtree(d)

    def test_l5k_form_only(self):
        rc, sec = self.run_case([("<![CDATA[[0,10,0]]]>", "<![CDATA[[0,12,0]]]>")])
        self.assertEqual(rc, 1)
        nd = by_name(sec["not_detailed"])
        self.assertEqual(list(nd), ["Batch_Counter"])
        self.assertIn("Decorated values read are the same", nd["Batch_Counter"]["why"])

    def test_unknown_element(self):
        rc, sec = self.run_case([(
            '<Structure DataType="Recipe"><DataValueMember Name="Mix_Time" DataType="DINT" Radix="Decimal" Value="60000"/>',
            '<Structure DataType="Recipe"><Mystery Name="Mix_Time" Value="60001"/>')])
        self.assertEqual(rc, 1)
        nd = by_name(sec["not_detailed"])
        self.assertIn("Recipe_1", nd)
        self.assertIn("<Mystery>", nd["Recipe_1"]["why"])

    def test_radix_only(self):
        rc, sec = self.run_case([('<DataValue DataType="DINT" Radix="Decimal" Value="1"/>',
                                  '<DataValue DataType="DINT" Radix="Hex" Value="1"/>')])
        self.assertEqual(rc, 1)
        self.assertIn("radix", by_name(sec["not_detailed"])["Mode"]["why"])

    def test_different_forms(self):
        rc, sec = self.run_case([('<Data Format="L5K"><![CDATA[4.55000000e+001]]></Data>\n'
                                  '<Data Format="Decorated"><DataValue DataType="REAL" Radix="Float" Value="45.5"/></Data>',
                                  '<Data Format="L5K"><![CDATA[4.55000000e+001]]></Data>')])
        # the L5K form both hold is the same: the data did not change
        self.assertEqual(rc, 0)
        d, one = edited(V1, [('<Data Format="L5K"><![CDATA[4.55000000e+001]]></Data>\n', '')])
        d2, other = edited(V1, [('\n<Data Format="Decorated"><DataValue DataType="REAL" Radix="Float" Value="45.5"/></Data>', '')])
        try:
            rc, res = cli_json("diff", one, other)
            self.assertEqual(rc, 1)
            self.assertIn("different forms", by_name(res["tag_data"]["not_detailed"])["Speed_SP"]["why"])
        finally:
            shutil.rmtree(d)
            shutil.rmtree(d2)

    def test_data_removed_from_one_side(self):
        rc, sec = self.run_case([('<Data Format="L5K"><![CDATA[[10,20,30,40]]]></Data>\n<Data Format="Decorated"><Array DataType="DINT" Dimensions="4" Radix="Decimal"><Element Index="[0]" Value="10"/><Element Index="[1]" Value="20"/><Element Index="[2]" Value="30"/><Element Index="[3]" Value="40"/></Array></Data>\n', '')])
        self.assertEqual(rc, 1)
        self.assertIn("Levels", by_name(sec["not_detailed"]))

    def test_data_with_no_format(self):
        rc, sec = self.run_case([('<Data Format="L5K"><![CDATA[1]]></Data>\n<Data Format="Decorated"><DataValue DataType="DINT" Radix="Decimal" Value="1"/></Data>',
                                  '<Data><![CDATA[1]]></Data>')], src=V1)
        self.assertEqual(rc, 1)
        d, a = edited(V1, [('<Data Format="L5K"><![CDATA[1]]></Data>', '<Data><![CDATA[1]]></Data>')])
        d2, b = edited(V1, [('<Data Format="L5K"><![CDATA[1]]></Data>', '<Data><![CDATA[7]]></Data>')])
        try:
            rc, res = cli_json("diff", a, b)
            self.assertEqual(rc, 1)
            self.assertIn("Mode", [e["name"] for e in res["tag_data"]["not_detailed"]])
        finally:
            shutil.rmtree(d)
            shutil.rmtree(d2)

    def test_same_form_twice(self):
        twice = ('<Data Format="L5K"><![CDATA[1]]></Data>',
                 '<Data Format="L5K"><![CDATA[1]]></Data>\n<Data Format="L5K"><![CDATA[1]]></Data>')
        d, a = edited(V1, [twice])
        d2, b = edited(V1, [(twice[0], '<Data Format="L5K"><![CDATA[5]]></Data>\n<Data Format="L5K"><![CDATA[1]]></Data>')])
        try:
            rc, res = cli_json("diff", a, b)
            self.assertEqual(rc, 1)
            self.assertIn("Mode", [e["name"] for e in res["tag_data"]["not_detailed"]])
        finally:
            shutil.rmtree(d)
            shutil.rmtree(d2)

    def test_module_tag_outside_a_connection(self):
        pairs = [('<Connections><Connection Name="InputData" RPI="20000" Type="Input">', ''),
                 ('</InputTag>\n</Connection></Connections>', '</InputTag>')]
        d, a = edited(V1, pairs)
        d2, b = edited(a, [('<Data Format="L5K"><![CDATA[[0,0]]]></Data>', '<Data Format="L5K"><![CDATA[[9,0]]]></Data>')])
        try:
            rc, res = cli_json("diff", a, b)
            self.assertEqual(rc, 1)
            self.assertEqual([e["name"] for e in res["tag_data"]["running_only"]], ["AI_Card:I (connection none)"])
        finally:
            shutil.rmtree(d)
            shutil.rmtree(d2)

    def test_array_element(self):
        rc, sec = self.run_case([('<![CDATA[[10,20,30,40]]]>', '<![CDATA[[10,20,35,40]]]>'),
                                 ('<Element Index="[2]" Value="30"/>', '<Element Index="[2]" Value="35"/>')])
        self.assertEqual(rc, 1)
        ch = by_name(sec["changed"])
        self.assertEqual(members(ch["Levels"]), {"Levels[2]": ("30", "35")})
        self.assertIn("comparison", ch["Levels"]["use_kinds"])

    def test_program_scope_timer(self):
        rc, sec = self.run_case([('<![CDATA[[0,2000,0]]]>', '<![CDATA[[0,2500,0]]]>'),
                                 ('Name="PRE" DataType="DINT" Radix="Decimal" Value="2000"',
                                  'Name="PRE" DataType="DINT" Radix="Decimal" Value="2500"')])
        ch = by_name(sec["changed"])
        self.assertEqual(ch["Hold_Timer"]["scope"], "program:MainProgram")
        self.assertEqual(members(ch["Hold_Timer"]), {"Hold_Timer.PRE": ("2000", "2500")})
        self.assertIn("MainProgram/MainRoutine rung 5 (TON)", ch["Hold_Timer"]["used_by"])

    def test_suspected_safety_program(self):
        """A program excluded as safety-related by its name: its tag data is compared by fingerprint only."""
        src_d, src = edited(V1, [('<Program Name="MainProgram"', '<Program Name="EStop_Logic"'),
                                 ('<ScheduledProgram Name="MainProgram"/>', '<ScheduledProgram Name="EStop_Logic"/>')])
        try:
            rc, sec = self.run_case([('<![CDATA[[0,2000,0]]]>', '<![CDATA[[0,2500,0]]]>'),
                                     ('Name="PRE" DataType="DINT" Radix="Decimal" Value="2000"',
                                      'Name="PRE" DataType="DINT" Radix="Decimal" Value="2500"')], src=src)
            names = [e["name"] for k in ("changed", "not_detailed", "running_only") for e in sec[k]]
            self.assertNotIn("Hold_Timer", names)
            d, path = edited(src, [('<![CDATA[[0,2000,0]]]>', '<![CDATA[[0,2500,0]]]>')])
            try:
                rc, res = cli_json("diff", src, path)
                self.assertEqual(rc, 1)
                self.assertIn("Safety-rated tag data (program:EStop_Logic)", [s["name"] for s in res["safety"]])
                self.assertNotIn("2500", json.dumps(res))
            finally:
                shutil.rmtree(d)
        finally:
            shutil.rmtree(src_d)


class Streaming(unittest.TestCase):
    """Big exports are streamed and their tag data dropped while parsing: what it held is summarised first, so the
    result is the same as for a small file."""

    def test_same_result_streamed(self):
        small = de.run([V1], [V2], [], 1)
        old = pp.STREAM_BYTES
        pp.STREAM_BYTES = 0
        try:
            big = de.run([V1], [V2], [], 1)
            pr = pp.parse_file(V1, pp.Ctx([]))
        finally:
            pp.STREAM_BYTES = old
        self.assertEqual(small["tag_data"], big["tag_data"])
        self.assertEqual(small["summary"]["tag_data_changed"], 8)
        # the content really was dropped from the tree: the values come from the summaries
        self.assertTrue(any(r.get("values") for r in pr["_tag_data"]))


class L5K(unittest.TestCase):
    def test_tag_value(self):
        d, path = edited(L5K_FILE, [("Fill_Timer : TIMER (Description := \"Fill duration timer\") := [0,30000,0];",
                                "Fill_Timer : TIMER (Description := \"Fill duration timer\") := [0,20000,0];")],
                         "Fill_Station.L5K")
        try:
            rc, res = cli_json("diff", L5K_FILE, path)
            self.assertEqual(rc, 1)
            nd = by_name(res["tag_data"]["not_detailed"])
            self.assertEqual(list(nd), ["Fill_Timer"])
            self.assertIn("L5K", nd["Fill_Timer"]["why"])
        finally:
            shutil.rmtree(d)

    def test_self_diff_is_clean(self):
        rc, res = cli_json("diff", L5K_FILE, L5K_FILE)
        self.assertEqual(rc, 0)
        rc, res = cli_json("diff", V1, V1)
        self.assertEqual(rc, 0)
        self.assertNotIn("## Tag data", cli("diff", V1, V1)[1])

    def test_module_data(self):
        body = ("\t\tConfigData (ExternalAccess := Read Only) := [8,102,1];\n"
                "\t\tCONNECTION Input (Rate := 20000)\n"
                "\t\t\tInputData (ExternalAccess := Read Only) := [0,5];\n"
                "\t\tEND_CONNECTION\n")
        d, base = edited(L5K_FILE, [("\t                Slot := 1)\n", "\t                Slot := 1)\n" + body)],
                         "Fill_Station.L5K")
        d2, cfg = edited(base, [("[8,102,1]", "[8,102,3]")], "Fill_Station.L5K")
        d3, inp = edited(base, [("[0,5]", "[0,7]")], "Fill_Station.L5K")
        try:
            rc, res = cli_json("diff", base, cfg)
            self.assertEqual(rc, 1)
            self.assertEqual([e["name"] for e in res["tag_data"]["not_detailed"]], ["DI_Card:C"])
            rc, res = cli_json("diff", base, inp)
            self.assertEqual(rc, 1)
            self.assertEqual([e["name"] for e in res["tag_data"]["running_only"]], ["DI_Card:I"])
            rc, r = cli_json("what-changed", base, inp)
            self.assertFalse([a for a in r["attention"] if "DI_Card" in a["where"]])
        finally:
            for x in (d, d2, d3):
                shutil.rmtree(x)


class Review(unittest.TestCase):
    def test_questions(self):
        rc, r = cli_json("review", V1, V2)
        self.assertEqual(rc, 1)
        data = dict((q["where"], q["question"]) for q in r["questions"] if q["category"] == "data")
        self.assertIn("`Mixer_Timer.PRE` 5000 -> 3000", data["controller Mixer_Timer"])
        self.assertIn("What changed in it?", data["controller Report_Msg"])
        self.assertIn("a new instance of the AOI", data["aoi:Valve_Ctl Open_Time"])

    def test_running_controller_is_not_no_differences(self):
        rc, md = cli("review", V1, RUN)
        self.assertEqual(rc, 1)
        self.assertNotIn("no differences in what Rungstone compares", md)
        self.assertIn("5 tag(s) differ only in values that also change while the controller runs", md)


class Members(unittest.TestCase):
    def test_string_length_alone(self):
        import xml.etree.ElementTree as ET

        def val(ln, text):
            el = ET.fromstring('<Data Format="Decorated"><Structure DataType="R"><StructureMember Name="N" '
                               'DataType="STRING"><DataValueMember Name="LEN" DataType="DINT" Radix="Decimal" '
                               'Value="%s"/><DataValueMember Name="DATA" DataType="STRING" Radix="ASCII">'
                               '<![CDATA[%s]]></DataValueMember></StructureMember></Structure></Data>' % (ln, text))
            return td.read_values(el)[".N"][0]
        self.assertEqual(val(3, "'a$0Db'"), "'a$0Db'")
        self.assertEqual(val(0, ""), "''")
        self.assertEqual(val(9, ""), "'' (LEN 9)")

    def test_fbd_timer(self):
        rec = {}
        leaf = ("1", "BOOL", "FBD_TIMER", "EnableIn", None)
        self.assertTrue(td.running_reason(rec, ".EnableIn", leaf, set(), {}))
        leaf = ("500", "DINT", "FBD_TIMER", "PRE", None)
        self.assertIsNone(td.running_reason(rec, ".PRE", leaf, set(), {}))
        self.assertTrue(td.running_reason(rec, ".PRE", leaf, {".pre"}, {}))
        # a user structure with a member named like a timer status bit is not put in the group by its name
        leaf = ("1", "BOOL", "My_Timer_UDT", "DN", None)
        self.assertIsNone(td.running_reason(rec, ".DN", leaf, set(), {}))


class Model(unittest.TestCase):
    def test_parse_output_has_no_values(self):
        rc, out = cli("parse", V1, "--json")
        self.assertNotIn("_tag_data", out)
        self.assertNotIn("Batch A", out)

    def test_parse_json_input_is_listed(self):
        d = tempfile.mkdtemp()
        try:
            for v, src in (("a", V1), ("b", V2)):
                p = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "parse_project.py"), src, "-o",
                                    os.path.join(d, v + ".json")], capture_output=True, text=True, timeout=300)
                self.assertEqual(p.returncode, 0, p.stderr)
            res = de.run([os.path.join(d, "a.json")], [os.path.join(d, "b.json")], [], 1)
            self.assertTrue([x for x in res["not_compared"] if "tag data was not read" in x])
        finally:
            shutil.rmtree(d)

    def test_unreadable_is_never_guessed(self):
        import xml.etree.ElementTree as ET
        el = ET.fromstring('<Data Format="Decorated"><Structure DataType="X"><DataValueMember Name="A" '
                           'DataType="DINT"/></Structure></Data>')
        s = td.summarize(el)
        self.assertNotIn("values", s)
        self.assertIn("has no value", s["unread"])

    def test_wording(self):
        with open(os.path.join(SCRIPTS, "tag_data.py"), encoding="utf-8") as f:
            text = f.read().lower()
        for w in ("verified", "certified", "guaranteed"):
            self.assertIsNone(re.search(r"\b%s\b" % w, text), w)


if __name__ == "__main__":
    unittest.main()
