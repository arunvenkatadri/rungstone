"""Robustness on file shapes seen in public PLC projects: blocks with no name, deeply nested branches, a CSV that is
not an I/O list, 4diac's external DOCTYPE, SCL REGION titles, AOI-local timers, a misnamed AOI element, German
safety names and 4diac F_ function types. Every file here is written for the test; none is copied from a project."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(ROOT, "rungstone")
sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
import safe_xml  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import graph_model as gm  # noqa: E402

L5X = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
       '<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.01" TargetType="Controller">'
       '<Controller Name="Cell" ProcessorType="1756-L83E"><AddOnInstructionDefinitions>%s</AddOnInstructionDefinitions>'
       '<Tags/><Programs>%s</Programs></Controller></RSLogix5000Content>')


def rung(n, text):
    return '<Rung Number="%d" Type="N"><Text><![CDATA[%s]]></Text></Rung>' % (n, text)


def program(name, rungs, tags=""):
    return ('<Program Name="%s"><Tags>%s</Tags><Routines><Routine Name="Main" Type="RLL"><RLLContent>%s'
            '</RLLContent></Routine></Routines></Program>') % (name, tags, "".join(rung(i, t) for i, t in enumerate(rungs)))


def aoi(name, rungs, local_tags="", attrs=""):
    return ('<AddOnInstructionDefinition%s Revision="1.0"%s><Parameters/><LocalTags>%s</LocalTags><Routines>'
            '<Routine Name="Logic" Type="RLL"><RLLContent>%s</RLLContent></Routine></Routines>'
            '</AddOnInstructionDefinition>') % (' Name="%s"' % name if name else "", attrs, local_tags,
                                                "".join(rung(i, t) for i, t in enumerate(rungs)))


def timer_tag(name):
    return '<LocalTag Name="%s" DataType="TIMER" ExternalAccess="None"/>' % name


class Files:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()

    def write(self, name, text, mode="w"):
        p = os.path.join(self.tmp.name, name)
        with open(p, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
            f.write(text)
        return p


def cli(*args, rc=0):
    p = subprocess.run([sys.executable, "-I", CLI] + list(args), capture_output=True, text=True, timeout=120)
    if rc is not None:
        assert p.returncode == rc, "rc=%d\n%s\n%s" % (p.returncode, p.stdout[-2000:], p.stderr[-2000:])
    return p


def parsed(path, rc=0):
    return json.loads(cli("parse", "--json", path, rc=rc).stdout)["projects"][0]


class UnnamedBlocks(unittest.TestCase):
    """Templates and generated files leave out a name; every command used to stop with a traceback (exit 5)."""

    def setUp(self):
        self.f = Files()

    def tearDown(self):
        self.f.tmp.cleanup()

    def test_l5x_aoi_without_name(self):
        p = self.f.write("lib.L5X", L5X % (aoi(None, ["XIC(In)OTE(Out);"]), program("Main", ["XIC(A)OTE(B);"])))
        pr = parsed(p)
        self.assertIn("(unnamed 1)", [a["name"] for a in pr["aois"]])
        self.assertTrue(any("has no name" in w for w in pr["warnings"]))
        for cmd in (["check", "--json", "--fail-on", "none"], ["deps", "--json", "--plc"], ["lockin", "--json"]):
            cli(*(cmd + [p]))
        cli("diff", "--json", p, p)

    def test_plcopen_pou_without_name_and_task_instance_by_name(self):
        xml = ('<?xml version="1.0" encoding="utf-8"?>'
               '<project xmlns="http://www.plcopen.org/xml/tc6_0201"><fileHeader companyName="x" productName="x" '
               'productVersion="1" creationDateTime="2024-01-01T00:00:00"/><contentHeader name="p"><coordinateInfo>'
               '<fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld><sfc><scaling x="1" y="1"/></sfc>'
               '</coordinateInfo></contentHeader><types><dataTypes/><pous>'
               '<pou pouType="program"><interface><localVars><variable name="a"><type><BOOL/></type></variable>'
               '</localVars></interface><body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">a := NOT a;</xhtml></ST>'
               '</body></pou></pous></types><instances><configurations><configuration name="c"><resource name="r">'
               '<task name="t" interval="T#10ms" priority="1"><pouInstance name="inst"/></task></resource>'
               '</configuration></configurations></instances></project>')
        p = self.f.write("noname.xml", xml)
        pr = parsed(p)
        self.assertIn("(unnamed 1)", [r["name"] for r in pr["routines"]])
        self.assertEqual(pr["tasks"][0]["programs"], ["inst"])
        cli("lockin", "--json", p)
        cli("check", "--json", "--fail-on", "none", p)


    def test_placeholder_skips_a_real_name(self):
        """PLCopen allows any text as a name: a POU really called "(unnamed 1)" is not mixed up with the placeholder
        given to a POU with no name."""
        pou = ('<pou %spouType="program"><interface><localVars><variable name="a"><type><BOOL/></type></variable>'
               '</localVars></interface><body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">a := NOT a;</xhtml>'
               '</ST></body></pou>')
        xml = ('<?xml version="1.0" encoding="utf-8"?>'
               '<project xmlns="http://www.plcopen.org/xml/tc6_0201"><fileHeader companyName="x" productName="x" '
               'productVersion="1" creationDateTime="2024-01-01T00:00:00"/><contentHeader name="p"><coordinateInfo>'
               '<fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld><sfc><scaling x="1" y="1"/></sfc>'
               '</coordinateInfo></contentHeader><types><dataTypes/><pous>%s%s</pous></types><instances>'
               '<configurations/></instances></project>' % (pou % 'name="(unnamed 1)" ', pou % ""))
        pr = parsed(self.f.write("clash.xml", xml))
        names = [r["name"] for r in pr["routines"]]
        self.assertEqual(sorted(names), ["(unnamed 1)", "(unnamed 2)"])
        self.assertTrue(any("listed as (unnamed 2)" in w for w in pr["warnings"]), pr["warnings"])

    def test_l5x_program_without_name_is_not_read(self):
        """Fuzz (seed 2027): an L5X Program with no Name stopped every command with a traceback. It is listed as not
        read, its routines are not compared, and the other programs still are."""
        nameless = program("Main", ["XIC(A)OTE(B);"]).replace('<Program Name="Main">', "<Program>")
        p = self.f.write("noprog.L5X", L5X % ("", nameless + program("Other", ["XIC(C)OTE(D);"])))
        pr = parsed(p, rc=1)   # 1: not everything was read
        self.assertEqual([r["program"] for r in pr["routines"]], ["Other"])
        self.assertEqual([n["item"] for n in pr["not_read"]], ["Program 1 of the controller (it has no Name)"])
        self.assertTrue(any("it has no Name" in w and "not read" in w for w in pr.get("warnings") or []),
                        pr.get("warnings"))
        old = self.f.write("old.L5X", L5X % ("", program("Main", ["XIC(A)OTE(B);"])))
        res = cli("what-changed", old, p, rc=1)
        self.assertIn("it has no Name", res.stdout)
        self.assertNotIn("Traceback", res.stderr)
        safety = nameless.replace("<Program>", '<Program Class="Safety">')
        pr = parsed(self.f.write("safe.L5X", L5X % ("", safety)), rc=None)
        self.assertEqual(pr.get("routines") or [], [])
        self.assertEqual([e["name"] for e in pr["excluded_safety"]], ["Program 1 of the controller (it has no Name)"])


class DeepBranches(unittest.TestCase):
    def test_rung_nested_past_the_limit_is_a_gap(self):
        f = Files()
        deep = "[" * 300 + "XIC(A)" + "]" * 300 + "OTE(%s);"
        old = f.write("old.L5X", L5X % ("", program("Main", [deep % "B", "XIC(C)OTE(D);"])))
        new = f.write("new.L5X", L5X % ("", program("Main", [deep % "E", "XIC(C)OTE(D);"])))
        res = json.loads(cli("diff", "--json", old, new, rc=1).stdout)   # 1: a change; was exit 5 (RecursionError)
        self.assertEqual(res["summary"]["routines_changed"], 1)       # the text diff still shows the change
        g = gm.rll_graph(deep % "B", 0)
        self.assertIn("nested more than 64 deep", json.dumps(g["gaps"]))
        self.assertFalse(gm.rll_graph("[" * 3 + "XIC(A)" + "]" * 3 + "OTE(B);", 1).get("gaps"))
        f.tmp.cleanup()


class DeepBranchesListed(unittest.TestCase):
    """A rung nested past the limit is listed as a gap where the user looks, never skipped silently."""

    def test_gap_in_parse_check_and_graphics_and_other_rungs_drawn(self):
        f = Files()
        deep = "[" * 70 + "XIC(A)" + "]" * 70 + "OTE(B);"
        p = f.write("deep.L5X", L5X % ("", program("Main", [deep, "XIC(C)OTE(D);"])))
        self.assertTrue(any("rung 0: branches nested more than 64 deep" in w for w in parsed(p)["warnings"]))
        na = json.loads(cli("check", "--json", "--fail-on", "none", p).stdout)["not_assessed"]
        self.assertTrue(any("nested more than 64 deep" in x["reason"] for x in na))
        g = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "skills", "rungstone-plc", "scripts", "graphics.py"),
                            p, "-o", os.path.join(f.tmp.name, "g")], capture_output=True, text=True, timeout=120)
        res = json.loads(g.stdout)
        self.assertEqual((res["routines"], res["networks"], res["gaps"]), (1, 1, 1))
        shallow = "[" * 3 + "XIC(A)" + "]" * 3 + "OTE(B);"
        self.assertEqual(parsed(f.write("ok.L5X", L5X % ("", program("Main", [shallow])))).get("warnings", []), [])
        f.tmp.cleanup()

    def test_rung_without_text_is_not_a_crash(self):
        # A <Rung> with a comment and no <Text> element: the depth check must not need the text.
        f = Files()
        empty = '<Rung Number="1" Type="N"><Comment><![CDATA[spare]]></Comment></Rung>'
        doc = (L5X % ("", program("Main", ["XIC(A)OTE(B);"]))).replace("</RLLContent>", empty + "</RLLContent>")
        p = f.write("norungtext.L5X", doc)
        for cmd in ("parse", "check", "lockin"):
            self.assertIn(cli(cmd, p, rc=None).returncode, (0, 1), cmd)
        self.assertIn(cli("diff", p, p, rc=None).returncode, (0, 1))
        f.tmp.cleanup()


class DeepXmlAndEncodings(unittest.TestCase):
    def test_deep_element_nesting_is_refused_not_a_crash(self):
        doc = FBT % ("", "Deep")
        doc = doc.replace('<InterfaceList>', '<InterfaceList>' + "<x>" * 3000 + "</x>" * 3000)
        with self.assertRaises(safe_xml.UnsafeXMLError):
            safe_xml.fromstring(doc)
        f = Files()
        p = f.write("Deep.fbt", doc)
        with self.assertRaises(safe_xml.UnsafeXMLError):
            safe_xml.parse_file(p)
        self.assertEqual(parsed(p, rc=3)["format"], "refused-xml")   # exit 3 (nothing analysed), no RecursionError
        ok = doc.replace("<x>" * 3000 + "</x>" * 3000, "<x>" * 200 + "</x>" * 200)
        self.assertEqual(safe_xml.fromstring(ok).tag, "FBType")
        f.tmp.cleanup()

    def test_utf16_without_bom_is_guarded(self):
        doc = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE FBType [<!ENTITY i "XXXX">]><FBType Name="&i;"/>'
        f = Files()
        for enc in ("utf-16-le", "utf-16-be"):
            data = doc.encode(enc)
            with self.assertRaises(safe_xml.UnsafeXMLError, msg=enc):
                safe_xml.fromstring(data)
            p = f.write("u_%s.fbt" % enc, data, "wb")
            with self.assertRaises(safe_xml.UnsafeXMLError, msg=enc):
                safe_xml.parse_file(p)
            self.assertNotIn("XXXX", cli("parse", "--json", p, rc=None).stdout)
        f.tmp.cleanup()

    def test_encodings_the_guard_cannot_read_are_refused(self):
        with self.assertRaises(safe_xml.UnsafeXMLError):
            safe_xml.fromstring('<?xml version="1.0"?><a/>'.encode("utf-32"))
        with self.assertRaises(safe_xml.UnsafeXMLError):
            safe_xml.fromstring(b'<?xml version="1.0" encoding="UTF-7"?><a/>')
        self.assertEqual(safe_xml.fromstring(b'<?xml version="1.0" encoding="ISO-8859-1"?><a>\xe9</a>').text, "\xe9")
        self.assertEqual(safe_xml.fromstring('<?xml version="1.0" encoding="UTF-16"?><a>x</a>'.encode("utf-16")).text, "x")


class CsvNotAnIoList(unittest.TestCase):
    def test_field_over_the_csv_limit_is_a_warning(self):
        f = Files()
        p = f.write("big.csv", 'Name,Comment\nX,"' + "a" * 200000 + '"\n')
        pr = parsed(p, rc=3)   # 3: nothing in the file could be analysed
        self.assertEqual(pr["format"], "unknown")
        self.assertTrue(any("was not read as an I/O list" in w for w in pr["warnings"]))
        f.tmp.cleanup()


FBT = ('<?xml version="1.0" encoding="UTF-8"?>\n%s<FBType Name="%s" Comment="authored for a test">'
       '<InterfaceList><EventInputs><Event Name="REQ" Type="Event"/></EventInputs><EventOutputs>'
       '<Event Name="CNF" Type="Event"/></EventOutputs><InputVars><VarDeclaration Name="IN" Type="BOOL"/></InputVars>'
       '<OutputVars><VarDeclaration Name="OUT" Type="BOOL"/></OutputVars></InterfaceList>'
       '<BasicFB><ECC><ECState Name="START"/></ECC><Algorithm Name="REQ"><ST><![CDATA[OUT := NOT IN;]]></ST></Algorithm>'
       '</BasicFB></FBType>\n')
DOCTYPE = '<!DOCTYPE FBType SYSTEM "../LibraryElement.dtd">\n'


class Doctype(unittest.TestCase):
    """4diac writes an external-only DOCTYPE in every type file; it is blanked, never loaded, and nothing else is let in."""

    def test_external_only_doctype_is_read(self):
        root = safe_xml.fromstring(FBT % (DOCTYPE, "Invert"))
        self.assertEqual(root.tag, "FBType")
        f = Files()
        p = f.write("Invert.fbt", FBT % (DOCTYPE, "Invert"))
        self.assertEqual(safe_xml.parse_file(p).tag, "FBType")
        pr = parsed(p)
        self.assertNotIn(pr["format"], ("refused-xml", "unknown", "unknown-xml"))
        self.assertTrue(pr["routines"])
        f.tmp.cleanup()

    def test_public_id_form_is_read(self):
        dt = '<!DOCTYPE FBType PUBLIC "-//x//DTD//EN" "LibraryElement.dtd">'
        self.assertEqual(safe_xml.fromstring(FBT % (dt, "Invert")).tag, "FBType")

    def test_everything_else_is_still_refused(self):
        hostile = [
            '<!DOCTYPE FBType [<!ENTITY x "y">]>',                                    # internal subset
            '<!DOCTYPE FBType SYSTEM "a.dtd" [<!ENTITY x "y">]>',                      # external plus internal subset
            DOCTYPE + DOCTYPE,                                                          # two declarations
            DOCTYPE + '<!ENTITY x "y">',                                                # entity after it
            '<!-- c --><?pi x?>' + DOCTYPE.replace("FBType", "FBType ") + '<!ENTITY a SYSTEM "file:///etc/passwd">',
        ]
        for dt in hostile:
            with self.assertRaises(safe_xml.UnsafeXMLError, msg=dt):
                safe_xml.fromstring(FBT % (dt, "Invert"))
        late = (FBT % (DOCTYPE, "Invert")).replace("</FBType>", "</FBType><!DOCTYPE x SYSTEM \"y\">")
        with self.assertRaises(safe_xml.UnsafeXMLError):
            safe_xml.fromstring(late)
        f = Files()
        for i, dt in enumerate(hostile):
            p = f.write("h%d.fbt" % i, FBT % (dt, "Invert"))
            with self.assertRaises(safe_xml.UnsafeXMLError):
                safe_xml.parse_file(p)
        f.tmp.cleanup()

    def test_entity_reference_stays_undefined(self):
        doc = (FBT % (DOCTYPE, "Invert")).replace('Comment="authored for a test"', 'Comment="&ext;"')
        with self.assertRaises(safe_xml.ParseError):
            safe_xml.fromstring(doc)

    def test_doctype_after_text_is_refused(self):
        doc = '<?xml version="1.0"?>\nhello' + DOCTYPE + "<FBType Name='x'/>"
        with self.assertRaises((safe_xml.UnsafeXMLError, safe_xml.ParseError)):
            safe_xml.fromstring(doc)


class SafetyNames(unittest.TestCase):
    def setUp(self):
        self.f = Files()

    def tearDown(self):
        self.f.tmp.cleanup()

    def test_4diac_f_function_types_are_read(self):
        pr = parsed(self.f.write("F_NOT_BOOL.fbt", FBT % (DOCTYPE, "F_NOT_BOOL")))
        self.assertEqual(pr.get("excluded_safety", []), [])
        self.assertTrue(pr["routines"])

    def test_4diac_safety_word_after_f_is_still_excluded(self):
        pr = json.loads(cli("parse", "--json", self.f.write("F_SafetyDoor.fbt", FBT % (DOCTYPE, "F_SafetyDoor")), rc=3).stdout)
        self.assertEqual([e["name"] for e in pr["excluded_safety"]], ["F_SafetyDoor"])

    def test_german_safety_names_are_excluded(self):
        for name in ("FB_NotAus_Kreis", "Nothalt_Linie", "FC_Tuerverriegelung", "Schutztuer_1", "Lichtgitter_Ein",
                     "Zweihand_Bedienung", "Sicherheit_Ueberwachung"):
            scl = 'FUNCTION_BLOCK "%s"\nVAR_INPUT\n  a : Bool;\nEND_VAR\nBEGIN\n  #a := NOT #a;\nEND_FUNCTION_BLOCK\n' % name
            res = json.loads(cli("parse", "--json", self.f.write(name + ".scl", scl), rc=3).stdout)   # 3: all of it excluded
            self.assertEqual([e["name"] for e in res["excluded_safety"]], [name], name)

    def test_other_german_names_are_not_safety(self):
        scl = 'FUNCTION_BLOCK "FB_Foerderband"\nVAR_INPUT\n  a : Bool;\nEND_VAR\nBEGIN\n  #a := NOT #a;\nEND_FUNCTION_BLOCK\n'
        res = json.loads(cli("parse", "--json", self.f.write("Foerderband.scl", scl)).stdout)
        self.assertEqual(res.get("excluded_safety", []), [])


class GermanSafetyWords(unittest.TestCase):
    """German safety terms are matched as words of a name (split at _ - . digits and case changes), so the
    established terms are excluded in every spelling and ordinary words that only contain them are not."""

    SAFETY = ("Not_Halt", "Not-Halt", "NOT_HALT", "NotHalt", "Nothalt_Linie", "FB_NotAus_Kreis", "NOTAUS_KREIS",
              "NotAusTaster", "Notaus", "Not_Stopp", "NotStop", "Zwei_Hand", "ZweiHand", "Zweihandbedienung",
              "Zweihand_Bedienung", "FC_Tuerverriegelung", "Tür_Verriegelung", "Schutztuer_1", "SchutzTür",
              "Schutzgitter", "Lichtgitter_Ein", "LichtVorhang", "Zuhaltung_Tor1", "Sicherheit_Ueberwachung",
              "SicherheitsTuer", "FB_Sicherheitsabschaltung")
    ORDINARY = ("Datensicherheit", "Kontaktsicherheit", "Notausgang", "AnnotAusgabe", "KnotAusgang", "Schutzturm",
                "not_ausgefuehrt", "IsNot_Austausch", "FB_Foerderband", "NotizAusgabe", "Turmsteuerung")

    def test_safety_terms_in_every_spelling(self):
        import parse_project as pp
        for n in self.SAFETY:
            self.assertTrue(pp.SAFETY_NAME_RE.search(n), n)
            self.assertTrue(pp.SAFETY_NAME_NO_F_RE.search(n), n)

    def test_ordinary_words_that_contain_them(self):
        import parse_project as pp
        for n in self.ORDINARY:
            self.assertFalse(pp.SAFETY_NAME_RE.search(n), n)

    def test_english_terms_and_f_prefix_unchanged(self):
        import parse_project as pp
        for n in ("FB_EStop", "SafetyDoor", "F_Door", "F_TRIG_SAFE", "LightCurtain1"):
            self.assertTrue(pp.SAFETY_NAME_RE.search(n), n)
        for n in ("F_TRIG", "F_TRIG_1", "FB_Conveyor"):
            self.assertFalse(pp.SAFETY_NAME_RE.search(n), n)
        self.assertFalse(pp.SAFETY_NAME_NO_F_RE.search("F_Door"))


class SclRegionTitles(unittest.TestCase):
    def test_region_title_words_are_not_tags(self):
        f = Files()
        scl = ('FUNCTION_BLOCK "Pump_Ctl"\nVAR_INPUT\n  Start : Bool;\nEND_VAR\nVAR_OUTPUT\n  Run : Bool;\nEND_VAR\n'
               'VAR\n  region : Int;\nEND_VAR\nBEGIN\n  REGION Motor Freigabe und Meldungen\n    #Run := #Start;\n'
               '  END_REGION Motor Freigabe\n  REGION [1] Zaehler\n    region := region + 1;\n  END_REGION\n'
               'END_FUNCTION_BLOCK\n')
        p = f.write("Pump_Ctl.scl", scl)
        deps = json.loads(cli("deps", "--json", "--plc", p).stdout)
        names = {t["tag"].lower() for t in deps["tags"]} if isinstance(deps["tags"], list) else {k.lower() for k in deps["tags"]}
        for word in ("motor", "freigabe", "meldungen", "zaehler"):
            self.assertNotIn(word, names)
        lint = json.loads(cli("check", "--json", "--fail-on", "none", p).stdout)
        self.assertFalse([x for x in lint["findings"] if "Freigabe" in json.dumps(x) or "Zaehler" in json.dumps(x)])
        f.tmp.cleanup()


class DepsWarningsInMarkdown(unittest.TestCase):
    def test_warnings_section(self):
        f = Files()
        p = f.write("lib.L5X", L5X % (aoi(None, ["XIC(In)OTE(Out);"]), program("Main", ["XIC(A)OTE(B);"])))
        md = cli("deps", "--plc", p).stdout
        self.assertIn("## Warnings", md)
        self.assertIn("has no name", md)
        f.tmp.cleanup()


class AoiLocalNames(unittest.TestCase):
    def test_same_local_timer_in_two_aois_is_not_shared(self):
        f = Files()
        aois = (aoi("Valve_A", ["TON(Tmr,?,?);"], timer_tag("Tmr")) + aoi("Valve_B", ["TON(Tmr,?,?);"], timer_tag("Tmr")))
        p = f.write("aois.L5X", L5X % (aois, program("Main", ["XIC(A)OTE(B);"])))
        rules = [x["rule"] for x in json.loads(cli("check", "--json", "--fail-on", "none", p).stdout)["findings"]]
        self.assertNotIn("timer_shared", rules)
        f.tmp.cleanup()

    def test_controller_timer_used_twice_is_still_shared(self):
        f = Files()
        p = f.write("ctl.L5X", L5X % ("", program("Main", ["TON(T1,?,?);", "TON(T1,?,?);"])))
        rules = [x["rule"] for x in json.loads(cli("check", "--json", "--fail-on", "none", p).stdout)["findings"]]
        self.assertIn("timer_shared", rules)
        f.tmp.cleanup()


class MisnamedAoiElement(unittest.TestCase):
    def test_other_element_under_definitions_is_warned(self):
        f = Files()
        other = aoi("Pump_AOI", ["XIC(In)OTE(Out);"]).replace("AddOnInstructionDefinition", "AddOnInstruction")
        p = f.write("gen.L5X", L5X % (other, program("Main", ["XIC(A)OTE(B);"])))
        pr = parsed(p)
        self.assertTrue(any("<AddOnInstruction Name=\"Pump_AOI\">" in w for w in pr["warnings"]), pr["warnings"])
        enc = ('<EncodedData EncryptionConfig="8" Type="AddOnInstructionDefinition" Name="Seal_AOI">'
               'QUJDRA==</EncodedData>')
        pr = parsed(f.write("enc.L5X", L5X % (enc, program("Main", ["XIC(A)OTE(B);"]))))
        self.assertIn("AOI Seal_AOI is source-protected (encoded); its logic and parameters cannot be read.", pr["warnings"])
        f.tmp.cleanup()


if __name__ == "__main__":
    unittest.main()


class RefusedHmiFile(unittest.TestCase):
    """deps --hmi with an HMI file that is refused as a whole: listed under Not read, and the exit code says
    that not everything was analysed (1), as for a PLC file (written for this test)."""

    def test_doctype_hmi_file_is_not_read_and_exit_1(self):
        f = Files()
        hmi = f.write("tags.xml", '<?xml version="1.0"?>\n<!DOCTYPE Tags [<!ENTITY x "y">]>\n'
                                  '<Tags><Tag name="Motor_Run"/></Tags>\n')
        plc = os.path.join(ROOT, "fixtures", "plc", "timers_hmi", "Fill_Station.L5X")
        p = cli("deps", "--json", "--plc", plc, "--hmi", hmi, rc=None)
        self.assertEqual(p.returncode, 1, p.stderr)
        res = json.loads(p.stdout)
        self.assertEqual([x["file"] for x in res["not_read"]], [os.path.basename(hmi)])
        self.assertEqual(res["coverage"]["status"], "partial")
        md = cli("deps", "--plc", plc, "--hmi", hmi, rc=None).stdout
        self.assertIn("Not read", md.split("## ")[1] if "## " in md else md)
        f.tmp.cleanup()

    def test_readable_hmi_file_keeps_exit_0(self):
        plc = os.path.join(ROOT, "fixtures", "plc", "timers_hmi", "Fill_Station.L5X")
        hmi = os.path.join(ROOT, "fixtures", "plc", "timers_hmi", "FTView_Fill_tags.csv")
        self.assertEqual(cli("deps", "--json", "--plc", plc, "--hmi", hmi, rc=None).returncode, 0)
