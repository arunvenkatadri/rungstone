"""Parts of a Rockwell export no reader looks at (l5x_parts.py). Every element and attribute in an .L5X is either
read by a named reader, left out for a written reason (IGNORED, listed in docs/no-ai-mode.md), or not read; a
change in a part that is not read is reported as "changed, not read by Rungstone" with its path, and the run
exits 1. An element a future Logix version adds falls into "not read". Fixtures are written by plc_l5x_gen."""
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_tag_data import Pair, ROOT, SCRIPTS, cli_json  # noqa: E402
import plc_l5x_gen as g  # noqa: E402

sys.path.insert(0, SCRIPTS)
import diff_exports as de  # noqa: E402
import l5x_parts  # noqa: E402
import parse_project as pp  # noqa: E402
import tag_data as td  # noqa: E402

UDT = ('<DataType Name="Recipe" Family="NoFamily" Class="User"%s><Members>'
       '<Member Name="Speed" DataType="DINT" Dimension="0" Radix="Decimal" Hidden="false" ExternalAccess="Read/Write"%s/>'
       '</Members></DataType>')
AOI = ('<AddOnInstructionDefinition Name="Valve" Revision="1.0" ExecutePrescan="false" ExecutePostscan="false" '
       'ExecuteEnableInFalse="false"%s><Parameters><Parameter Name="EnableIn" TagType="Base" DataType="BOOL" '
       'Usage="Input" Radix="Decimal" Required="false" Visible="false" ExternalAccess="Read Only"/></Parameters>'
       '<LocalTags/><Routines><Routine Name="Logic" Type="RLL"><RLLContent><Rung Number="0" Type="N"><Text>'
       '<![CDATA[NOP();]]></Text></Rung></RLLContent></Routine></Routines></AddOnInstructionDefinition>')
MODULE = ('<Module Name="AI" CatalogNumber="1756-IF8" Vendor="1" ParentModule="Local" ParentModPortId="1"%s>'
          '<Ports><Port Id="1" Address="1" Type="ICP" Upstream="true"/></Ports><Communications>%s'
          '<Connections><Connection Name="Data" RPI="%s" Type="Input"/></Connections></Communications></Module>')
SAFE_MODULE = ('<Module Name="SafeIn" CatalogNumber="1734-IB8S" Vendor="1" ParentModule="Local" ParentModPortId="1">'
               '<Communications><SafetyScript>%s</SafetyScript></Communications></Module>')


def project(zork="", where=None, rpi="20", config="", export_date="Mon Dec 14 10:00:00 2026", tag_extra="",
            controller_attrs="", rung=None):
    """One small export. where: the parent the unknown element <Zork V="..."/> is put under."""
    z = lambda w: zork if where == w else ""  # noqa: E731
    tags = g.dint("Count", 5, tag_extra).replace("<Data ", z("Tag") + "<Data ")
    rung_text = rung or "XIC(Start)OTE(Run);"
    programs = ('<Program Name="Main" MainRoutineName="R">%s<Tags/><Routines><Routine Name="R" Type="RLL">%s'
                '<RLLContent><Rung Number="0" Type="N">%s<Text><![CDATA[%s]]></Text></Rung></RLLContent></Routine>'
                '</Routines></Program>' % (z("Program"), z("Routine"), z("Rung"), rung_text))
    out = g.l5x(tags=tags, programs=programs, aois=AOI % "", modules=MODULE % ("", config, rpi),
                datatypes=UDT % ("", ""), export_date=export_date, controller_attrs=controller_attrs)
    if where == "Controller":
        out = out.replace("<Tags>", zork + "<Tags>", 1)
    elif where == "AOI":
        out = out.replace("<Parameters>", zork + "<Parameters>", 1)
    elif where == "DataType":
        out = out.replace("<Members>", zork + "<Members>", 1)
    elif where == "Member":
        out = out.replace('ExternalAccess="Read/Write"/>', 'ExternalAccess="Read/Write">%s</Member>' % zork, 1)
    elif where == "Module":
        out = out.replace("<Ports>", zork + "<Ports>", 1)
    elif where == "Connection":
        out = out.replace('Type="Input"/>', 'Type="Input">%s</Connection>' % zork, 1)
    elif where == "Task":
        out = out.replace("<ScheduledPrograms>", zork + "<ScheduledPrograms>", 1)
    elif where == "Root":
        out = out.replace("</Controller>", "</Controller>" + zork, 1)
    return out


def parts(res):
    return res.get("parts", {}).get("changed", [])


class UnknownElements(unittest.TestCase):
    """B1: an element no reader knows, under any parent, changed between versions, is reported with its path."""

    PARENTS = {
        "Controller": "Controller/Zork",
        "Tag": "Controller/Tags/Tag[Count]/Zork",
        "Module": "Controller/Modules/Module[AI]/Zork",
        "Connection": "Controller/Modules/Module[AI]/Communications/Connections/Connection[Data]/Zork",
        "Program": "Controller/Programs/Program[Main]/Zork",
        "Routine": "Controller/Programs/Program[Main]/Routines/Routine[R]/Zork",
        "Rung": "Controller/Programs/Program[Main]/Routines/Routine[R]/RLLContent/Rung[0]/Zork",
        "AOI": "Controller/AddOnInstructionDefinitions/AddOnInstructionDefinition[Valve]/Zork",
        "DataType": "Controller/DataTypes/DataType[Recipe]/Zork",
        "Member": "Controller/DataTypes/DataType[Recipe]/Members/Member[Speed]/Zork",
        "Task": "Controller/Tasks/Task[T]/Zork",
        "Root": "Zork",
    }

    def test_changed_under_every_parent(self):
        for where, path in self.PARENTS.items():
            with self.subTest(where):
                with Pair(project('<Zork V="1"/>', where), project('<Zork V="2"/>', where)) as p:
                    rc, res = p.json()
                    self.assertEqual(rc, 1)
                    got = [(e["path"], e["part"], e["change"]) for e in parts(res)]
                    self.assertIn((path, "element", "changed"), got)
                    self.assertEqual(res["summary"]["parts_not_read_changed"], len(got))
                    rc, md = p.run("diff")
                    self.assertEqual(rc, 1)
                    self.assertIn("Changed, not read by Rungstone", md)
                    self.assertIn(path, md)
                    self.assertNotIn("No differences", md)
                    rc, md = p.run("review")
                    self.assertEqual(rc, 1, md)
                    self.assertIn("Zork", md)
                    rc, md = p.run("what-changed")
                    self.assertEqual(rc, 1, md)
                    self.assertIn("Zork", md)

    def test_added_in_one_version(self):
        for where in ("Tag", "Rung", "Module", "AOI"):
            with self.subTest(where):
                with Pair(project(), project("<Zork>x</Zork>", where)) as p:
                    rc, res = p.json()
                    self.assertEqual(rc, 1)
                    self.assertIn((self.PARENTS[where], "element", "only in the after version"),
                                  [(e["path"], e["part"], e["change"]) for e in parts(res)])

    def test_text_of_an_unknown_element(self):
        with Pair(project("<Zork>a b</Zork>", "Tag"), project("<Zork>a  b</Zork>", "Tag")) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertTrue(parts(res))

    def test_the_same_twice_is_clean(self):
        for where in self.PARENTS:
            with self.subTest(where):
                text = project('<Zork V="1"/>', where)
                with Pair(text, text) as p:
                    rc, res = p.json()
                    self.assertEqual(rc, 0, parts(res))
                    self.assertEqual(parts(res), [])


class KnownParts(unittest.TestCase):
    """Attributes and elements of known parts that no reader compares are reported; what a reader compares is not
    reported twice."""

    def test_tag_radix(self):
        with Pair(project(), project().replace('Radix="Decimal">', 'Radix="Hex">', 1)) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn(("Controller/Tags/Tag[Count] attribute Radix", "attribute"),
                          [(e["path"], e["part"]) for e in parts(res)])

    def test_connection_rpi(self):
        with Pair(project(rpi="20"), project(rpi="80")) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn(("Controller/Modules/Module[AI]/Communications/Connections/Connection[Data] attribute RPI",
                           "attribute"), [(e["path"], e["part"]) for e in parts(res)])
            rc, md = p.run("what-changed")
            self.assertEqual(rc, 1)
            self.assertIn("(module, not read by Rungstone)", md)

    def test_module_config_data_and_script(self):
        for el in ("ConfigData", "ConfigScript"):
            with self.subTest(el):
                a = project(config='<%s ConfigSize="4"><Data>08 00 66 00</Data></%s>' % (el, el))
                b = project(config='<%s ConfigSize="4"><Data>08 00 67 00</Data></%s>' % (el, el))
                with Pair(a, b) as p:
                    rc, res = p.json()
                    self.assertEqual(rc, 1)
                    e = [x for x in parts(res) if x["path"].endswith(el)]
                    self.assertEqual(len(e), 1, parts(res))
                    self.assertEqual(e[0]["module"], "Controller/Modules/Module[AI]")
                    for cmd in ("review", "what-changed"):
                        rc, md = p.run(cmd)
                        self.assertEqual(rc, 1, md)
                    rc, wc = cli_json("what-changed", *p.paths)
                    self.assertTrue(any("Module[AI]" in x.get("where", "") for x in wc.get("attention", [])), wc)

    def test_safety_module_script_is_a_safety_item(self):
        a = project().replace("<Modules>", "<Modules>" + SAFE_MODULE % "<Data>01</Data>")
        b = project().replace("<Modules>", "<Modules>" + SAFE_MODULE % "<Data>02</Data>")
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            e = [x for x in parts(res) if x["path"].endswith("SafetyScript")]
            self.assertTrue(e and e[0].get("safety"), parts(res))
            self.assertTrue(any("Module[SafeIn]" in s.get("name", "") for s in res["safety"]), res["safety"])
            rc, md = p.run("what-changed")
            self.assertEqual(rc, 1)
            self.assertIn("Module[SafeIn]", md)
            self.assertIn("safety", md.lower())

    def test_ignored_attributes_are_clean(self):
        a = project(export_date="Mon Dec 14 10:00:00 2026",
                    controller_attrs=' LastModifiedDate="Mon Dec 14 09:00:00 2026"')
        b = project(export_date="Tue Dec 15 11:00:00 2026",
                    controller_attrs=' LastModifiedDate="Tue Dec 15 08:00:00 2026"')
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 0, parts(res))

    def test_an_unknown_controller_attribute_is_not_ignored(self):
        a = project(controller_attrs=' FutureSetting="1"')
        b = project(controller_attrs=' FutureSetting="2"')
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn(("Controller attribute FutureSetting", "attribute"),
                          [(e["path"], e["part"]) for e in parts(res)])

    def test_added_parts_are_reported_by_their_reader_only(self):
        """An added tag or module is reported once (by the tag reader, or as a module element), not once per part."""
        b = project().replace("</Tags>", g.dint("Extra", 1) + "</Tags>", 1)
        with Pair(project(), b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertEqual(parts(res), [])
            self.assertEqual(res["summary"]["tags_added"], 1)
        b = project().replace("</Modules>", (MODULE % ("", "", "20")).replace('"AI"', '"AO"') + "</Modules>", 1)
        with Pair(project(), b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertEqual([e["path"] for e in parts(res)], ["Controller/Modules/Module[AO]"])

    def test_whitespace_in_a_rung_is_reported(self):
        """The routine comparison folds whitespace in rung text; the backstop still says the text differs."""
        with Pair(project(rung="XIC(Start) OTE(Run);"), project(rung="XIC(Start)  OTE(Run);")) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertEqual(res["summary"]["routines_changed"], 0)
            self.assertTrue(any("Rung[0]" in e["path"] for e in parts(res)), parts(res))

    def test_a_changed_rung_is_not_reported_twice(self):
        with Pair(project(rung="XIC(Start)OTE(Run);"), project(rung="XIO(Start)OTE(Run);")) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertEqual(parts(res), [])
            self.assertEqual(res["summary"]["routines_changed"], 1)

    def test_streamed_export_gives_the_same_parts(self):
        a = project('<Zork V="1"/>', "Tag", config='<ConfigData><Data>01</Data></ConfigData>')
        b = project('<Zork V="2"/>', "Tag", config='<ConfigData><Data>02</Data></ConfigData>')
        with Pair(a, b) as p:
            small = de.run([p.paths[0]], [p.paths[1]], [], 1)
            saved = pp.STREAM_BYTES
            pp.STREAM_BYTES = 0
            try:
                big = de.run([p.paths[0]], [p.paths[1]], [], 1)
            finally:
                pp.STREAM_BYTES = saved
            self.assertEqual(small["parts"], big["parts"])
            self.assertEqual(len(small["parts"]["changed"]), 2, small["parts"])

    def test_a_difference_a_reader_folds_is_reported(self):
        """A reader may compare a part in a folded form (a stripped description, a missing "false", Radix="NullType"
        and no radix); the exact difference is still reported when that reader found nothing."""
        base = project()
        aoi_desc = 'ExecuteEnableInFalse="false"><Description><![CDATA[%s]]></Description>'
        local = '<LocalTags><LocalTag Name="Empty" DataType="DINT"%s ExternalAccess="None"/></LocalTags>'
        cases = {
            "AOI description": (base.replace('ExecuteEnableInFalse="false">', aoi_desc % "x"),
                                base.replace('ExecuteEnableInFalse="false">', aoi_desc % "x "),
                                "AddOnInstructionDefinition[Valve]/Description"),
            "Required": (base, base.replace('Required="false"', 'Required="False"'),
                         "Parameter[EnableIn] attribute Required"),
            "Hidden": (base, base.replace(' Hidden="false"', ""), "Member[Speed] attribute Hidden"),
        }
        for label, (a, b, where) in cases.items():
            with self.subTest(label):
                with Pair(a, b) as p:
                    rc, res = p.json()
                    self.assertEqual(rc, 1)
                    self.assertTrue(any(e["path"].endswith(where) for e in parts(res)), parts(res))
        with self.subTest("NullType radix"):
            with Pair(base.replace("<LocalTags/>", local % ' Radix="NullType"'), base.replace("<LocalTags/>", local % "")) as p:
                rc, res = p.json()
                self.assertEqual(rc, 1)
                self.assertEqual(res["summary"]["aoi_changes"], 1)

    def test_a_change_its_reader_reports_is_not_reported_again(self):
        b = project().replace('DataType="DINT" Radix="Decimal">', 'DataType="INT" Radix="Decimal">', 1)
        b = b.replace('Priority="10"', 'Priority="9"').replace('Name="Valve" Revision="1.0"', 'Name="Valve" Revision="1.1"')
        with Pair(project(), b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertEqual(parts(res), [])
            self.assertEqual((res["summary"]["tags_changed"], res["summary"]["tasks_changed"],
                              res["summary"]["aoi_changes"]), (1, 1, 1))

    def test_parse_output_has_no_parts(self):
        with Pair(project(), project()) as p:
            rc, res = cli_json("parse", p.paths[0])
            self.assertNotIn("_parts", repr(res))


class SafetyProgramParts(unittest.TestCase):
    """Parts inside an excluded safety program are covered by that exclusion: nothing about them is shown."""

    def test_unknown_element_in_a_safety_program(self):
        def one(v):
            return project().replace('<Program Name="Main" MainRoutineName="R">',
                                     '<Program Name="Main" MainRoutineName="R" Class="Safety"><Zork V="%s"/>' % v)
        with Pair(one("Secret1"), one("Secret2")) as p:
            out = p.everything()
            self.assertNotIn("Secret", out)
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertEqual(parts(res), [])
            self.assertTrue(res["summary"]["safety_changed"] or res["summary"]["safety_items"], res["summary"])


class L5KParts(unittest.TestCase):
    """The L5K reader keeps what it does not map, so a change there is reported too."""

    L5K = ('IE_VER := 2.6;\nCONTROLLER C (ProcessorType := "1756-L73", Major := 33)\n'
           'TAG\n\tMsg1 : MESSAGE (MessageType := CIP Data Table Read, RemoteElement := "%s") := [0];\n'
           '\tCount : DINT := 5;\nEND_TAG\n'
           'PROGRAM Main (Main := R)\nROUTINE R\nN: XIC(Start)OTE(Run);\nEND_ROUTINE\nEND_PROGRAM\n'
           'TASK T (Type := CONTINUOUS)\nMain;\nEND_TASK\nEND_CONTROLLER\n')

    def test_message_attribute(self):
        with Pair(self.L5K % "Src[0]", self.L5K % "Src[1]", name="Cell.L5K") as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn("RemoteElement", repr(parts(res)))

    def test_guardlogix_controller_tags(self):
        a = (self.L5K % "Src[0]").replace("1756-L73", "1756-L73S")
        b = a.replace("Count : DINT := 5", "Count : DINT := 6")
        with Pair(a, b, name="Cell.L5K") as p:
            rc, res = p.json()
            self.assertEqual(rc, 3)  # every part is excluded as safety-related: nothing was analysed
            self.assertTrue(any("Controller tags" in s.get("name", "") for s in res["safety"]), res["safety"])
            self.assertNotIn("Count", p.everything(page=False).replace("tags_", ""))

    def test_guardlogix_program(self):
        a = (self.L5K % "Src[0]").replace("1756-L73", "1756-L73S")
        b = a.replace("XIC(Start)OTE(Run);", "XIO(Start)OTE(Run);")
        with Pair(a, b, name="Cell.L5K") as p:
            rc, res = p.json()
            self.assertEqual(rc, 3)
            self.assertTrue(any(s.get("name") == "Main" for s in res["safety"]), res["safety"])
            self.assertNotIn("XIO", p.everything(page=False))


class Guards(unittest.TestCase):
    """Each line that keeps a part no reader reads from going silent, or keeps its safety label, has a test that fails
    without it (the tester's surviving mutants P02, P03, P23, P10, P30, P32, P18 and P12)."""

    def test_text_inside_an_element(self):  # P02
        a = project()
        b = a.replace('<Tag Name="Count" TagType="Base" DataType="DINT" Radix="Decimal">',
                      '<Tag Name="Count" TagType="Base" DataType="DINT" Radix="Decimal">junk', 1)
        self.assertNotEqual(a, b)
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn("Controller/Tags/Tag[Count] text", [e["path"] for e in parts(res)])

    def test_text_after_an_element(self):  # P03
        a = project()
        b = a.replace("</Data></Tag>", "</Data>junk</Tag>", 1)
        self.assertNotEqual(a, b)
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn("Controller/Tags/Tag[Count]/Data[Decorated] (text after it)", [e["path"] for e in parts(res)])

    L5K = ('IE_VER := 2.6;\nCONTROLLER C (ProcessorType := "1756-L73", Major := 33)\n'
           'MODULE AI_1 (Parent := Local, CatalogNumber := 1756-IF8, Major := 2, Slot := 1)\n'
           '\tCONNECTION StandardInput (Rate := %s, InputData := [0,0,%s])\n\tEND_CONNECTION\nEND_MODULE\n'
           'TAG\n\tCount : DINT := 5;\nEND_TAG\n'
           'PROGRAM Main (Main := R)\nROUTINE R\nN: XIC(Start)OTE(Run);\nEND_ROUTINE\nEND_PROGRAM\n'
           'CONFIG ASCII (XONXOFFEnable := 0, BaudRate := %s) END_CONFIG\n'
           'TASK T (Type := CONTINUOUS)\nMain;\nEND_TASK\nEND_CONTROLLER\n')

    def test_l5k_parts_kept_as_text(self):  # P23
        base = ("20000", "0", "9600")
        for label, after in (("CONFIG component", ("20000", "0", "19200")), ("module InputData", ("20000", "1", "9600")),
                             ("connection Rate", ("10000", "0", "9600"))):
            with self.subTest(label):
                with Pair(self.L5K % base, self.L5K % after, name="Cell.L5K") as p:
                    rc, res = p.json()
                    self.assertEqual(rc, 1, label)
                    self.assertTrue(parts(res), label)
                    for cmd in ("review", "what-changed"):
                        self.assertEqual(p.run(cmd)[0], 1, (label, cmd))

    def test_safety_module_keeps_its_label(self):  # P10
        mod = ('<Module Name="SafeIn" CatalogNumber="5094-IB16S/A" Vendor="1" ParentModule="Local" '
               'ParentModPortId="1" Inhibited="%s"/>')
        a = project().replace("<Modules>", "<Modules>" + mod % "false")
        b = project().replace("<Modules>", "<Modules>" + mod % "true")
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            e = [x for x in parts(res) if "Module[SafeIn]" in x["path"]]
            self.assertTrue(e and all("safety I/O module" in (x.get("safety") or "") for x in e), e)
            self.assertTrue(any("Module[SafeIn]" in s.get("name", "") for s in res["safety"]), res["safety"])

    def test_a_safety_word_in_a_part_name(self):  # P30
        a = project('<SafetyLimit V="1"/>', "Tag")
        b = project('<SafetyLimit V="2"/>', "Tag")
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            e = [x for x in parts(res) if x["path"].endswith("SafetyLimit")]
            self.assertTrue(e and e[0].get("safety"), parts(res))
            self.assertTrue(res["safety"])

    def test_tag_of_an_excluded_type_keeps_its_label(self):  # P32
        udt = ('<DataType Name="EStop_Cfg" Family="NoFamily" Class="User"><Members><Member Name="Lim" DataType="DINT" '
               'Dimension="0" Radix="Decimal" Hidden="false" ExternalAccess="Read/Write"/></Members></DataType>')
        tag = ('<Tag Name="Cfg1" TagType="Base" DataType="EStop_Cfg" ExternalAccess="Read/Write" Odd="%s"/>')
        def one(v):
            return project().replace("<DataTypes>", "<DataTypes>" + udt).replace("<Tags>", "<Tags>" + tag % v, 1)
        with Pair(one("1"), one("2")) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            e = [x for x in parts(res) if "Tag[Cfg1]" in x["path"]]
            self.assertTrue(e and e[0].get("safety"), parts(res))

    def test_every_part_of_a_guardlogix_l5k_is_safety(self):  # P18
        a = (self.L5K % ("20000", "0", "9600")).replace("1756-L73", "1756-L73S")
        b = (self.L5K % ("20000", "0", "19200")).replace("1756-L73", "1756-L73S")
        with Pair(a, b, name="Cell.L5K") as p:
            rc, res = p.json()
            self.assertNotEqual(rc, 0)
            self.assertTrue(parts(res))
            self.assertTrue(all(e.get("safety") for e in parts(res)), parts(res))

    def test_folders_of_several_exports(self):  # P12
        d = tempfile.mkdtemp()
        try:
            for side, v in (("before", "1"), ("after", "2")):
                os.mkdir(os.path.join(d, side))
                for name, text in (("A.L5X", project()), ("B.L5X", project('<Zork V="%s"/>' % v, "Tag"))):
                    with open(os.path.join(d, side, name), "w", encoding="utf-8") as f:
                        f.write(text)
            rc, res = cli_json("diff", os.path.join(d, "before"), os.path.join(d, "after"))
            self.assertEqual(rc, 1)
            self.assertEqual([(e.get("file"), e["path"]) for e in parts(res)],
                             [("B.L5X", "Controller/Tags/Tag[Count]/Zork")])
        finally:
            shutil.rmtree(d)


class ContainersAndNames(unittest.TestCase):
    """A part is read only as the readers take it: the first of a container (a second Tags block is not read), an
    attribute by its plain name (a namespaced x:Name is not the key), and an element a reader reads that is in one
    version only is reported unless that reader reported a change there."""

    def test_second_tags_block(self):
        extra = '<Tags>%s</Tags>' % g.dint("Hidden_SP", "%s")
        a = project().replace("</Tags>", "</Tags>" + extra % "1", 1)
        b = project().replace("</Tags>", "</Tags>" + extra % "2", 1)
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn("Controller/Tags[2]", [e["path"] for e in parts(res)])
            for cmd in ("review", "what-changed"):
                self.assertEqual(p.run(cmd)[0], 1, cmd)

    def test_second_description(self):
        d = '<Description><![CDATA[a]]></Description>'
        a = project().replace('<Data Format="Decorated">', d + d.replace("a", "x") + '<Data Format="Decorated">', 1)
        b = project().replace('<Data Format="Decorated">', d + d.replace("a", "y") + '<Data Format="Decorated">', 1)
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertTrue(any("Description[2]" in e["path"] for e in parts(res)), parts(res))

    def test_namespaced_key_attribute(self):
        def one(v):
            return project().replace("<Tag Name=\"Count\"", "<Tag xmlns:x=\"urn:x\" x:Name=\"%s\" Name=\"Count\"" % v, 1)
        with Pair(one("a"), one("b")) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn("Controller/Tags/Tag[Count] attribute {urn:x}Name", [e["path"] for e in parts(res)])

    def test_format_in_another_letter_case(self):
        a = project().replace('<Data Format="Decorated">', '<Data Format="L5K"><![CDATA[5]]></Data><Data Format="Decorated">', 1)
        b = a.replace('Format="L5K"', 'Format="l5k"')
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            paths = [e["path"] for e in parts(res)]
            self.assertIn("Controller/Tags/Tag[Count]/Data[l5k]", paths)

    def test_an_added_tag_is_still_reported_once(self):
        b = project().replace("</Tags>", g.dint("Extra", 1) + "</Tags>", 1)
        with Pair(project(), b) as p:
            rc, res = p.json()
            self.assertEqual(parts(res), [])
            self.assertEqual(res["summary"]["tags_added"], 1)

    def test_no_attribute_of_an_unknown_part_under_a_safety_part_is_shown(self):
        def one(v):
            return project('<Odd Name="Secret_%s"/>' % v, "Tag").replace(
                '<Tag Name="Count" TagType="Base" DataType="DINT"', '<Tag Name="Count" TagType="Base" DataType="DINT" '
                'Class="Safety"', 1)
        with Pair(one("88000"), one("88001")) as p:
            self.assertNotIn("Secret", p.everything())


class RoundFour(unittest.TestCase):
    """The tester's notes at e3c03d1: P37 (AOI local tag order), C31 (a description change beside a value change of
    the same tag) and the member names of a safety-named UDT's definition in parts lines."""

    LOCALS = '<LocalTags>%s</LocalTags>'
    LOCAL = '<LocalTag Name="%s" DataType="DINT" Radix="Decimal" ExternalAccess="None"/>'

    def test_local_tag_order(self):  # P37
        a = project().replace("<LocalTags/>", self.LOCALS % "".join(self.LOCAL % n for n in ("Elapsed", "Limit", "LT")))
        b = project().replace("<LocalTags/>", self.LOCALS % "".join(self.LOCAL % n for n in ("Limit", "LT", "Elapsed")))
        with Pair(a, b) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            items = [c["item"] for x in res["aois"]["changed"] for c in x["changes"]]
            self.assertEqual(items, ["local tag order"])
            rc, md = p.run("review")
            self.assertEqual(rc, 1)
            self.assertIn("different order", md)
            self.assertEqual(p.run("what-changed")[0], 1)

    def test_description_part_beside_a_value_change(self):  # C31
        def one(desc, value):
            return project().replace('<Data Format="Decorated">', '<Description><![CDATA[d]]><Odd V="%s"/></Description>'
                                     '<Data Format="Decorated">' % desc, 1).replace('Value="5"', 'Value="%s"' % value, 1)
        with Pair(one("1", "5"), one("2", "6")) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            self.assertIn("Count", [e["name"] for e in res["tag_data"]["changed"]])
            self.assertIn("Controller/Tags/Tag[Count]/Description", [e["path"] for e in parts(res)])

    def test_safety_type_definition_named_by_place(self):
        udt = ('<DataType Name="EStop_Data" Family="NoFamily" Class="User"><Members><Member Name="Lim_Kx" '
               'DataType="DINT" Dimension="0" Radix="Decimal" Hidden="false" ExternalAccess="Read/Write" Qq="%s"/>'
               '</Members></DataType>')
        def one(v):
            return project().replace("<DataTypes>", "<DataTypes>" + udt % v)
        with Pair(one("1"), one("2")) as p:
            rc, res = p.json()
            self.assertEqual(rc, 1)
            # the definition is excluded whole (as an excluded AOI is): no parts line, one safety item by place
            self.assertEqual([x for x in parts(res) if "EStop_Data" in x["path"]], [])
            s = [x for x in res["safety"] if x["name"] == "EStop_Data"]
            self.assertEqual(len(s), 1, res["safety"])
            self.assertTrue(s[0]["change"].startswith("changed"), s)
            self.assertIn("`Member[1]`", s[0]["change"])
            # the member name is in no parts line, no safety item and no review question about the parts
            self.assertNotIn("Lim_Kx", repr(parts(res)) + repr(res["safety"]))
            self.assertNotIn("Lim_Kx", p.run("review")[1])
            self.assertNotIn("Lim_Kx", p.run("what-changed")[1])


class Docs(unittest.TestCase):
    """Every part left out on purpose, and every fold in the fingerprint, is listed in docs/no-ai-mode.md."""

    def test_ignored_and_folded_are_documented(self):
        with open(os.path.join(ROOT, "docs", "no-ai-mode.md"), encoding="utf-8") as f:
            doc = f.read()
        for (element, attr), reason in l5x_parts.IGNORED.items():
            self.assertTrue(re.search(r"`%s`.*`%s`" % (element, attr), doc), (element, attr))
        for fold in td.FOLDED:
            self.assertIn(fold.split(" (")[0], doc)


if __name__ == "__main__":
    unittest.main()
