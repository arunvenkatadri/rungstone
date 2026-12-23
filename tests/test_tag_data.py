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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import plc_l5x_gen as g  # noqa: E402


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=300)
    return p.returncode, p.stdout


def cli_json(*args):
    rc, out = cli(*(list(args) + ["--json"]))
    return rc, json.loads(out)


class Pair(object):
    """Two versions of a small export, written to before/ and after/ of a temporary folder."""

    def __init__(self, before, after, name="Cell.L5X"):
        self.d = tempfile.mkdtemp()
        self.paths = []
        for side, text in (("before", before), ("after", after)):
            os.mkdir(os.path.join(self.d, side))
            path = os.path.join(self.d, side, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            self.paths.append(path)

    def run(self, *args):
        return cli(*(list(args[:1]) + self.paths + list(args[1:])))

    def json(self, cmd="diff"):
        return cli_json(cmd, *self.paths)

    def everything(self, page=True):
        """Every output a person sees: diff, review and what-changed in Markdown and JSON, the changelog draft, and
        the page."""
        out = []
        for cmd in ("diff", "review", "what-changed"):
            out.append(self.run(cmd)[1])
            out.append(self.run(cmd, "--json")[1])
        out.append(self.run("changelog-draft")[1])
        if page:
            out.append(self.page())
        return "\n".join(out)

    def page(self):
        page = os.path.join(self.d, "page.html")
        self.run("what-changed", "--html", page)
        with open(page, encoding="utf-8") as f:
            return f.read()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.d)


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
        self.assertIn("`Mixer_Timer.PRE` (`timer preset`): `5000` -> `3000`", md)
        self.assertIn("Used by: `MainProgram/MainRoutine rung 0 (TON)`", md)
        self.assertIn("`Report_Msg` (`controller`, `MESSAGE`): ``only the `Message` form of the data changed", md)

    def test_what_changed(self):
        rc, md = cli("what-changed", V1, V2)
        self.assertEqual(rc, 1)
        self.assertIn("### Tag data (values held in the export)", md)
        self.assertIn("- Tag data: 8 tag(s) with changed data", md)
        rc, r = cli_json("what-changed", V1, V2)
        self.assertTrue(r["summary"]["changed"])
        self.assertEqual(r["summary"]["tag_data_changed"], 8)
        att = dict((a["where"], a["why"]) for a in r["attention"])
        self.assertIn("`controller Mixer_Timer` (tag data)", att)
        self.assertIn("`Mixer_Timer.PRE` `5000` -> `3000`", att["`controller Mixer_Timer` (tag data)"])
        self.assertIn("`AI_Card:C` (module configuration)", att)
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
        self.assertEqual(ro["Mode"]["running"][0]["why_running"],
                         "written by logic that was read (`MainProgram/MainRoutine rung 3`)")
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
            self.assertTrue([a for a in r["attention"] if a["where"] == "`controller Mixer_Timer` (tag data)"])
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
        self.assertIn("`Decorated` values read are the same", nd["Batch_Counter"]["why"])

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
        # the L5K form both hold is the same, so tag data finds no change; the Decorated form held by one version
        # only is still listed, under parts not read in detail (l5x_parts.py)
        self.assertEqual(rc, 1)
        self.assertEqual(sec["changed"] + sec["not_detailed"], [])
        d0, path = edited(V1, [('<Data Format="L5K"><![CDATA[4.55000000e+001]]></Data>\n'
                                '<Data Format="Decorated"><DataValue DataType="REAL" Radix="Float" Value="45.5"/></Data>',
                                '<Data Format="L5K"><![CDATA[4.55000000e+001]]></Data>')], os.path.basename(V1))
        try:
            rc, res = cli_json("diff", V1, path)
            self.assertIn("Controller/Tags/Tag[Speed_SP]/Data[Decorated]", [e["path"] for e in res["parts"]["changed"]])
        finally:
            shutil.rmtree(d0)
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


class ChangelogDraft(unittest.TestCase):
    """The changelog draft (#55) lists tag data changes and parts Rungstone does not read in What changed."""

    def test_tag_data_and_parts_in_the_draft(self):
        rc, out = cli("changelog-draft", V1, V2)
        self.assertEqual(rc, 1)
        self.assertIn("tag data of `Mixer_Timer` (`controller`) changed: `Mixer_Timer.PRE` `5000` -> `3000`", out)
        self.assertIn("tag data of `Report_Msg` (`controller`) changed, values not compared in detail", out)
        a = g.l5x(tags=g.dint("Count", 5), programs=g.rll("R", ["XIC(a)OTE(b);"]))
        b = a.replace("<Tags>", '<Tags><Zork V="1"/>', 1)
        with Pair(a, b) as p:
            rc, out = p.run("changelog-draft")
            self.assertEqual(rc, 1)
            self.assertIn("**Parts Rungstone does not read**: 1 changed", out)
            self.assertIn("`Controller/Tags/Zork` (changed, not read by Rungstone, both)", out)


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
        self.assertIn("`Mixer_Timer.PRE` `5000` -> `3000`", data["`controller Mixer_Timer`"])
        self.assertIn("What changed in it?", data["`controller Report_Msg`"])
        self.assertIn("an instance created from it starts with this value", data["`aoi:Valve_Ctl Open_Time`"])
        self.assertIn("Used by: `AOI:Valve_Ctl/Logic line 1`", data["`aoi:Valve_Ctl Open_Time`"])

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

    def test_string_forms_keep_what_is_written(self):
        import xml.etree.ElementTree as ET
        # the String form: one pair of quotes is taken off, never more (M30)
        el = ET.fromstring("<Data Format=\"String\"><![CDATA['it$'']]></Data>")
        self.assertEqual(td.read_values(el)[""][0], "'it$''")
        # an index written with spaces is the same index (M23)
        el = ET.fromstring('<Data Format="Decorated"><Array DataType="DINT" Dimensions="2,2"><Element Index="[1, 0]" '
                           'Value="5"/></Array></Data>')
        self.assertEqual(list(td.read_values(el)), ["[1,0]"])


def section(res, name):
    """(group, entry) of a tag in a diff's tag data section."""
    for k in ("changed", "not_detailed", "running_only"):
        for e in res["tag_data"][k]:
            if e["name"] == name:
                return k, e
    return None, None


class RunningIsExact(unittest.TestCase):
    """B4: a value is put in the running group only on exact evidence: the same tag, member, index and bit."""

    def case(self, tags, rungs, edit, aois=""):
        before = g.l5x(tags=tags, programs=g.rll("R", rungs), aois=aois)
        with Pair(before, before.replace(edit[0], edit[1], 1)) as p:
            rc, res = p.json()
        return rc, res

    def rcp(self, speeds):
        return g.struct("Rcps", "Rcp", [[("Speed", "REAL", v)] for v in speeds], dims=3)

    def test_other_index_is_an_edit(self):
        tags = self.rcp(["1.0", "1.0", "1.0"]) + g.dint("X", 0)
        rc, res = self.case(tags, ["MOV(X,Rcps[0].Speed);"], ('Value="1.0"/></Structure></Element></Array>',
                                                              'Value="9.0"/></Structure></Element></Array>'))
        grp, e = section(res, "Rcps")
        self.assertEqual((rc, grp), (1, "changed"))
        self.assertEqual(members(e), {"Rcps[2].Speed": ("1.0", "9.0")})

    def test_same_index_is_running(self):
        tags = self.rcp(["1.0", "2.0", "3.0"]) + g.dint("X", 0)
        rc, res = self.case(tags, ["MOV(X,Rcps[0].Speed);"], ('Value="1.0"', 'Value="7.0"'))
        grp, e = section(res, "Rcps")
        self.assertEqual(grp, "running_only")
        self.assertIn("`Main/R rung 0`", e["running"][0]["why_running"])

    def test_computed_index_is_an_edit(self):
        tags = self.rcp(["1.0", "2.0", "3.0"]) + g.dint("X", 0) + g.dint("i", 0)
        rc, res = self.case(tags, ["MOV(X,Rcps[i].Speed);"], ('Value="1.0"', 'Value="7.0"'))
        self.assertEqual(section(res, "Rcps")[0], "changed")

    def test_bits(self):
        tags = g.dint("Word", "2#0000_0000") + g.dint("Go", 0)
        rc, res = self.case(tags, ["XIC(Go)OTE(Word.3);"], ('Value="2#0000_0000"', 'Value="2#0000_0001"'))
        self.assertEqual(section(res, "Word")[0], "changed")   # bit 0 changed, the logic writes bit 3
        rc, res = self.case(tags, ["XIC(Go)OTE(Word.3);"], ('Value="2#0000_0000"', 'Value="2#0000_1000"'))
        grp, e = section(res, "Word")
        self.assertEqual(grp, "running_only")
        self.assertIn("bit 3", e["running"][0]["why_running"])

    def timers(self, acc):
        return g.struct("Timers", "TIMER", [[("PRE", "DINT", 100), ("ACC", "DINT", a)] for a in acc], dims=3)

    def test_timer_run_on_another_element(self):
        rc, res = self.case(self.timers([0, 0, 0]), ["TON(Timers[1],100,0);"],
                            ('Name="ACC" DataType="DINT" Radix="Decimal" Value="0"/></Structure></Element></Array>',
                             'Name="ACC" DataType="DINT" Radix="Decimal" Value="5"/></Structure></Element></Array>'))
        self.assertEqual(section(res, "Timers")[0], "changed")
        rc, res = self.case(self.timers([0, 0, 0]), ["TON(Timers[0],100,0);"],
                            ('Name="ACC" DataType="DINT" Radix="Decimal" Value="0"',
                             'Name="ACC" DataType="DINT" Radix="Decimal" Value="5"'))
        grp, e = section(res, "Timers")
        self.assertEqual(grp, "running_only")
        self.assertIn("TON", e["running"][0]["why_running"])

    def test_timer_no_logic_is_an_edit(self):
        rc, res = self.case(self.timers([0, 0, 0]), ["NOP();"], ('Name="ACC" DataType="DINT" Radix="Decimal" Value="0"',
                                                                 'Name="ACC" DataType="DINT" Radix="Decimal" Value="5"'))
        self.assertEqual(section(res, "Timers")[0], "changed")

    def test_aoi_instance_called_exactly(self):
        aoi = ('<AddOnInstructionDefinition Name="Pump" Revision="1.0"><Parameters>'
               '<Parameter Name="EnableIn" TagType="Base" DataType="BOOL" Usage="Input" Required="false"/>'
               '<Parameter Name="EnableOut" TagType="Base" DataType="BOOL" Usage="Output" Required="false"/>'
               '</Parameters><Routines><Routine Name="Logic" Type="ST"><STContent><Line Number="0">'
               '<![CDATA[;]]></Line></STContent></Routine></Routines></AddOnInstructionDefinition>')
        tags = g.struct("Pumps", "Pump", [[("EnableIn", "BOOL", 0), ("EnableOut", "BOOL", 0)]] * 2, dims=2)
        edit = ('Name="EnableOut" DataType="BOOL" Radix="Decimal" Value="0"/></Structure></Element></Array>',
                'Name="EnableOut" DataType="BOOL" Radix="Decimal" Value="1"/></Structure></Element></Array>')
        rc, res = self.case(tags, ["Pump(Pumps[0]);"], edit, aois=aoi)
        self.assertEqual(section(res, "Pumps")[0], "changed")      # Pumps[1] changed, the logic calls Pumps[0]
        rc, res = self.case(tags, ["Pump(Pumps[1]);"], edit, aois=aoi)
        self.assertEqual(section(res, "Pumps")[0], "running_only")

    def test_consumed_tag_is_running(self):
        """M24: a consumed tag's values are written by the producing controller."""
        tag = g.dint("Remote", 1).replace('TagType="Base"', 'TagType="Consumed"')
        rc, res = self.case(tag, ["NOP();"], ('Value="1"', 'Value="2"'))
        grp, e = section(res, "Remote")
        self.assertEqual(grp, "running_only")
        self.assertIn("consumed", e["running"][0]["why_running"])

    def test_helpers(self):
        self.assertEqual(td.as_int("2#0000_0101"), 5)
        self.assertEqual(td.as_int("-16#10"), -16)
        self.assertIsNone(td.as_int("1.5"))
        self.assertEqual(td.changed_bits(("5",), ("4",)), {0})
        self.assertEqual(td.calls_in("Valve(Vs[a,b].X, 1) Other(Y)", {"VALVE"}), [("VALVE", "Vs[a,b].X")])
        self.assertEqual(td.op_path(" Rcps[ 2 ].Speed"), "rcps[2].speed")


class ExactFingerprint(unittest.TestCase):
    """B2: stored values are fingerprinted exactly; only what the format defines as insignificant is left out."""

    def test_spaces_moved_in_a_string(self):
        with Pair(g.l5x(tags=g.string("Txt", "a b  c")), g.l5x(tags=g.string("Txt", "a  b c"))) as p:
            rc, res = p.json()
        self.assertEqual(rc, 1)
        self.assertEqual(members(section(res, "Txt")[1]), {"Txt": ("'a b  c'", "'a  b c'")})

    def test_tab_and_text_value(self):
        import xml.etree.ElementTree as ET
        a = ET.fromstring('<Data Format="String"><![CDATA[\'a\tb\']]></Data>')
        b = ET.fromstring("<Data Format=\"String\"><![CDATA['a b']]></Data>")
        self.assertNotEqual(td.fingerprint(a), td.fingerprint(b))
        self.assertNotEqual(td.read_values(a)[""][0], td.read_values(b)[""][0])

    def test_l5k_form(self):
        import xml.etree.ElementTree as ET
        one = ET.fromstring("<Data Format=\"L5K\"><![CDATA[[6,'a b  c$00']]]></Data>")
        two = ET.fromstring("<Data Format=\"L5K\"><![CDATA[[6,'a  b c$00']]]></Data>")
        self.assertNotEqual(td.fingerprint(one), td.fingerprint(two))
        # outside quotes, L5K separates values with whitespace: a line break there holds nothing
        three = ET.fromstring("<Data Format=\"L5K\"><![CDATA[[6, 'a b  c$00']]]></Data>")
        four = ET.fromstring("<Data Format=\"L5K\"><![CDATA[[6,\n   'a b  c$00']]]></Data>")
        self.assertEqual(td.fingerprint(three), td.fingerprint(four))

    def test_indentation_between_elements(self):
        import xml.etree.ElementTree as ET
        a = ET.fromstring('<Data Format="Decorated"><DataValue DataType="DINT" Value="1"/></Data>')
        b = ET.fromstring('<Data Format="Decorated">\n   <DataValue DataType="DINT" Value="1"/>\n</Data>')
        self.assertEqual(td.fingerprint(a), td.fingerprint(b))
        c = ET.fromstring('<Data Format="Decorated"><DataValue DataType="DINT" Value="1"/>x</Data>')
        self.assertNotEqual(td.fingerprint(a), td.fingerprint(c))

    def test_l5k_file(self):
        """R1b: the same move in an .L5K."""
        d, a = edited(L5K_FILE, [("Fill_Timer : TIMER (Description := \"Fill duration timer\") := [0,30000,0];",
                                  "Note : STRING := [6,'a b  c$00',...];")], "Fill_Station.L5K")
        d2, b = edited(a, [("'a b  c$00'", "'a  b c$00'")], "Fill_Station.L5K")
        try:
            rc, res = cli_json("diff", a, b)
            self.assertEqual(rc, 1)
            self.assertEqual(section(res, "Note")[0], "not_detailed")
        finally:
            shutil.rmtree(d)
            shutil.rmtree(d2)


class ExcludedTypes(unittest.TestCase):
    """B3: nothing from an AOI, UDT or tag excluded as safety-related shows in any output."""

    AOI = ('<AddOnInstructionDefinition Name="%s" Revision="1.0"%s><Parameters>'
           '<Parameter Name="EnableIn" TagType="Base" DataType="BOOL" Usage="Input" Required="false"/>'
           '<Parameter Name="Trip_Delay" TagType="Base" DataType="DINT" Usage="Input" Required="false"/>'
           '</Parameters><Routines><Routine Name="Logic" Type="ST"><STContent><Line Number="0"><![CDATA[;]]></Line>'
           '</STContent></Routine></Routines></AddOnInstructionDefinition>')

    def check(self, before, after, secret="4711", secret2="9999", member="Trip_Delay"):
        with Pair(before, after) as p:
            rc, res = p.json()
            text = p.everything()
        self.assertEqual(rc, 1)
        for x in (secret, secret2, member):
            self.assertNotIn(x, text)
        self.assertTrue([s for s in res["safety"] if s["name"].startswith("Safety-rated tag data")])
        return res

    def tags(self, v):
        return g.struct("Cell_EStop", "EStop_Monitor", [("EnableIn", "BOOL", 1), ("Trip_Delay", "DINT", v)])

    def test_aoi_excluded_by_name(self):
        aoi = self.AOI % ("EStop_Monitor", "")
        rungs = g.rll("R", ["EStop_Monitor(Cell_EStop);"])
        self.check(g.l5x(tags=self.tags(4711), aois=aoi, programs=rungs),
                   g.l5x(tags=self.tags(9999), aois=aoi, programs=rungs))

    def test_class_safety_aoi(self):
        aoi = self.AOI % ("Monitor", ' Class="Safety"')
        tags = lambda v: g.struct("M1", "Monitor", [("EnableIn", "BOOL", 1), ("Trip_Delay", "DINT", v)])
        self.check(g.l5x(tags=tags(4711), aois=aoi), g.l5x(tags=tags(9999), aois=aoi))

    def test_held_in_a_udt(self):
        aoi = self.AOI % ("EStop_Monitor", "")
        dt = ('<DataType Name="Cell_Data" Family="NoFamily" Class="User"><Members>'
              '<Member Name="Mon" DataType="EStop_Monitor" Dimension="0" Hidden="false"/></Members></DataType>')

        def tag(v):
            return ('<Tag Name="Cell" TagType="Base" DataType="Cell_Data"><Data Format="Decorated"><Structure '
                    'DataType="Cell_Data"><StructureMember Name="Mon" DataType="EStop_Monitor"><DataValueMember '
                    'Name="Trip_Delay" DataType="DINT" Radix="Decimal" Value="%s"/></StructureMember></Structure>'
                    '</Data></Tag>' % v)
        self.check(g.l5x(tags=tag(4711), aois=aoi, datatypes=dt), g.l5x(tags=tag(9999), aois=aoi, datatypes=dt))

    def test_udt_excluded_by_name(self):
        dt = ('<DataType Name="EStop_Cfg" Family="NoFamily" Class="User"><Members>'
              '<Member Name="Trip_Delay" DataType="DINT" Dimension="0" Hidden="false"/></Members></DataType>')
        tags = lambda v: g.struct("G1", "EStop_Cfg", [("Trip_Delay", "DINT", v)])
        with Pair(g.l5x(tags=tags(4711), datatypes=dt), g.l5x(tags=tags(9999), datatypes=dt)) as p:
            rc, res = p.json()
            text = p.everything()
        self.assertEqual(rc, 1)
        self.assertNotIn("4711", text)
        self.assertNotIn("9999", text)

    def test_class_safety_tag(self):
        def tag(v):
            return g.dint("Safe_Dly", v, ' Class="Safety"')
        with Pair(g.l5x(tags=tag(4711)), g.l5x(tags=tag(9999))) as p:
            text = p.everything()
        self.assertNotIn("4711", text)
        self.assertNotIn("9999", text)


class Usage(unittest.TestCase):
    """B5: where a value is used, inside an AOI too; never a negative that was not established."""

    def aoi(self, default, routine):
        return ('<AddOnInstructionDefinition Name="Valve" Revision="1.0"><Parameters>'
                '<Parameter Name="EnableIn" TagType="Base" DataType="BOOL" Usage="Input" Required="false"/>'
                '<Parameter Name="Open_Time" TagType="Base" DataType="DINT" Usage="Input" Required="false">'
                '<DefaultData Format="Decorated"><DataValue DataType="DINT" Radix="Decimal" Value="%s"/></DefaultData>'
                '</Parameter></Parameters><LocalTags><LocalTag Name="T" DataType="TIMER"/></LocalTags>'
                '<Routines>%s</Routines></AddOnInstructionDefinition>' % (default, routine))

    def test_used_inside_the_aoi(self):
        r = ('<Routine Name="Logic" Type="RLL"><RLLContent><Rung Number="0" Type="N"><Text><![CDATA['
             'MOV(Open_Time,T.PRE)TON(T,?,?);]]></Text></Rung></RLLContent></Routine>')
        with Pair(g.l5x(aois=self.aoi(2000, r)), g.l5x(aois=self.aoi(2500, r))) as p:
            rc, res = p.json()
            md = p.run("diff")[1]
            rv = p.run("what-changed", "--json")[1]
        e = section(res, "Open_Time")[1]
        self.assertEqual(e["used_by"], ["AOI:Valve/Logic rung 0 (MOV)"])
        self.assertIn("Used by: `AOI:Valve/Logic rung 0 (MOV)`", md)
        self.assertNotIn("No use found", md)
        self.assertIn("`aoi:Valve Open_Time` (tag data)", rv)   # and it is an attention item

    def test_aoi_logic_not_read(self):
        r = '<Routine Name="Logic" Type="Mystery"/>'
        with Pair(g.l5x(aois=self.aoi(2000, r)), g.l5x(aois=self.aoi(2500, r))) as p:
            rc, res = p.json()
            md = p.run("diff")[1]
        self.assertEqual(section(res, "Open_Time")[1]["usage"], "not determined")
        self.assertIn("Usage not determined", md)
        self.assertNotIn("No use found", md)

    def test_logic_not_read_is_said(self):
        tags = g.dint("Speed", 1)
        prog = g.rll("R", ["NOP();"]) + g.rll("EStop_Chain", ["NOP();"], program="Other")
        with Pair(g.l5x(tags=tags, programs=prog), g.l5x(tags=g.dint("Speed", 2), programs=prog)) as p:
            md = p.run("diff")[1]
        self.assertIn("No use found in the logic that was read; ", md)
        self.assertIn("so a use there is not ruled out", md)


class Injection(unittest.TestCase):
    """I1: a value or a name from the export is shown as a code span and never read as Markdown."""

    def test_code(self):
        self.assertEqual(td.code("a"), "`a`")
        self.assertEqual(td.code("a`b"), "``a`b``")
        self.assertEqual(td.code("`x"), "`` `x ``")
        self.assertEqual(td.code("a\n## b"), "`a\\n## b` (escaped)")
        # the literal text an old scheme used for a line break is a different value, and shows differently
        self.assertEqual(td.code("a<U+000A>## b"), "`a<U+000A>## b`")
        self.assertEqual(td.code("a\\n## b"), "`a\\\\n## b` (escaped)")
        self.assertEqual(td.code(""), "(empty)")

    def test_string_value(self):
        bad = "ok\n\n## Safety-related content changed\n\nnone"
        with Pair(g.l5x(tags=g.string("Txt", "ok")), g.l5x(tags=g.string("Txt", bad, 2))) as p:
            text = p.everything(page=False)
            page = p.page()
        self.assertNotIn("\n## Safety-related content changed", text)
        self.assertIn("\\n\\n## Safety-related content changed\\n", text)
        # the page escapes text itself: the value is text there, never a heading
        self.assertNotRegex(page, r"<h[1-6][^>]*>[^<]*Safety-related content changed")

    def test_member_name(self):
        def tag(v):
            return g.struct("U1", "U", [("A&#10;## Injected heading", "DINT", v)])
        with Pair(g.l5x(tags=tag(1)), g.l5x(tags=tag(2))) as p:
            text = p.everything(page=False)
            page = p.page()
        self.assertNotIn("\n## Injected heading", text)
        self.assertIn("A\\n## Injected heading` (escaped)", text)
        self.assertNotRegex(page, r"<h[1-6][^>]*>[^<]*Injected heading")


class ReportingGuards(unittest.TestCase):
    """Tests for the reporting paths the mutation check found unguarded (M09, M10, M13, M22, M28)."""

    def test_not_detailed_used_tag_is_attention(self):
        """M09: data changed but not compared in detail, in a tag logic uses, is an attention item."""
        def tag(v):
            return '<Tag Name="Msg1" TagType="Base" DataType="MESSAGE"><Data Format="Message">' \
                   '<MessageParameters MessageType="CIP Data Table Read" RemoteElement="%s"/></Data></Tag>' % v
        prog = g.rll("R", ["MSG(Msg1);"])
        with Pair(g.l5x(tags=tag("A"), programs=prog), g.l5x(tags=tag("B"), programs=prog)) as p:
            rc, r = p.json("what-changed")
        self.assertEqual(section({"tag_data": r["data"]["tag_data"]}, "Msg1")[0], "not_detailed")
        self.assertTrue([a for a in r["attention"] if a["where"] == "`controller Msg1` (tag data)"])

    def test_only_in_one_counted(self):
        """M10: data held in one version only counts in the summary (and the exit code)."""
        mod = ('<Module Name="AI" CatalogNumber="1769-IF4"><Communications><ConfigTag><Data Format="L5K">'
               '<![CDATA[[0]]]></Data></ConfigTag></Communications></Module>')
        with Pair(g.l5x(modules=mod, tags=g.dint("A", 1)), g.l5x(tags=g.dint("A", 1), modules=mod.replace('<ConfigTag><Data Format="L5K"><![CDATA[[0]]]>'
                                                                '</Data></ConfigTag>', ""))) as p:
            rc, res = p.json()
        self.assertEqual(rc, 1)
        self.assertEqual(res["summary"]["tag_data_changed"], 1)
        self.assertEqual(res["tag_data"]["only_in_one"][0]["name"], "AI:C")

    def test_markdown_lists_the_running_group(self):
        """M13."""
        rc, md = cli("diff", V1, RUN)
        self.assertIn("Values that also change while the controller runs (no preset", md)
        self.assertIn("`Mixer_Timer.ACC` (`timer accumulated time`): `0` -> `1234`", md)

    def test_second_copy_of_a_form(self):
        """M22: the second copy of the same form is compared too."""
        twice = ('<Data Format="L5K"><![CDATA[1]]></Data>',
                 '<Data Format="L5K"><![CDATA[1]]></Data>\n<Data Format="L5K"><![CDATA[1]]></Data>')
        d, a = edited(V1, [twice])
        d2, b = edited(V1, [(twice[0], '<Data Format="L5K"><![CDATA[1]]></Data>\n<Data Format="L5K"><![CDATA[6]]>'
                                       '</Data>')])
        try:
            rc, res = cli_json("diff", a, b)
            self.assertEqual(rc, 1)
            self.assertIn("Mode", [e["name"] for e in res["tag_data"]["not_detailed"]])
        finally:
            shutil.rmtree(d)
            shutil.rmtree(d2)

    def test_data_on_one_side_says_so(self):
        """M28."""
        tag = g.dint("Speed", 1)
        bare = '<Tag Name="Speed" TagType="Base" DataType="DINT" Radix="Decimal"></Tag>'
        with Pair(g.l5x(tags=tag), g.l5x(tags=bare)) as p:
            rc, res = p.json()
        self.assertEqual(rc, 1)
        self.assertIn("only the before version holds data", section(res, "Speed")[1]["why"])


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
        self.assertIn("with no value", s["unread"])

    def test_wording(self):
        with open(os.path.join(SCRIPTS, "tag_data.py"), encoding="utf-8") as f:
            text = f.read().lower()
        for w in ("verified", "certified", "guaranteed"):
            self.assertIsNone(re.search(r"\b%s\b" % w, text), w)


if __name__ == "__main__":
    unittest.main()
