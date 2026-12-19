"""Tests for the experimental PLCopen TC6 2.01 writer (rungstone/experimental/plcopen.py and plcopen_new.py).

What these tests show: every written file is read back by Rungstone's own reader and gives the same graph (round
trip) or the same meaning (new POUs) as the one written; and, when the official PLCopen TC6 2.01 schema is
available on this machine, that xmllint finds no error in any written file against it. What they cannot show:
that CODESYS, OpenPLC Editor, Beremiz or any other editor imports the file. Nobody has tried that; every output
says so.

The schema is not in this repository: PLCopen publishes it as a free download (plcopen.org, Downloads, "PLCopen XML
version 2.01 xsd file") without a licence that allows redistribution. To run the schema tests, download it yourself
and point RUNGSTONE_TC6_XSD at tc6_xml_v201.xsd; they are skipped otherwise.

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
import parse_project as pp  # noqa: E402
sys.path.insert(0, ROOT)
from rungstone.experimental import plcopen as pd  # noqa: E402
from rungstone.experimental import plcopen_new as pn  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
BATCH = os.path.join(FIX, "graphical", "plcopen", "Batch_v1.xml")
LD_MODEL = os.path.join(FIX, "graphical", "plcopen", "new_ld_model.json")
FBD_MODEL = os.path.join(FIX, "graphical", "plcopen", "new_fbd_model.json")
SORTER = os.path.join(FIX, "codesys_sorter", "Sorter_PLCopen.xml")

# sha256 of tc6_xml_v201.xsd as PLCopen publishes it (zip "PLCopen XML version 2.01 xsd file", 85975 bytes)
TC6_201_SHA256 = "591b92ba65018a77c32ab9e606abf27bd810cb1f7761d972a85689531c51e20f"
XSD = os.environ.get("RUNGSTONE_TC6_XSD")


def schema_available():
    if not XSD or not os.path.isfile(XSD) or not shutil.which("xmllint"):
        return False
    with open(XSD, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest() == TC6_201_SHA256


SCHEMA = schema_available()
SKIP_WHY = ("set RUNGSTONE_TC6_XSD to PLCopen's own tc6_xml_v201.xsd (not in this repository; see the module "
            "docstring) and have xmllint on the PATH")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def out(self, name="draft.xml"):
        return os.path.join(self.tmp, name)

    def model(self, base, **change):
        with open(base, encoding="utf-8") as f:
            m = json.load(f)
        m.update(change)
        path = os.path.join(self.tmp, "model_%d.json" % len(os.listdir(self.tmp)))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(m, f)
        return path

    def read_pou(self, path, pou):
        pr = pp.parse_file(path, pp.Ctx())
        return next(x for x in pr["routines"] if x["id"] == pou)


class RoundTripTests(Base):
    def test_ld_and_fbd_bodies_read_back_as_the_same_graph(self):
        for pou in ("LD_Motor", "FBD_Heater"):
            out = self.out(pou + ".xml")
            res = pd.roundtrip(BATCH, pou, out)
            self.assertTrue(res["graph_identical"])
            src = self.read_pou(BATCH, pou)
            back = self.read_pou(out, pou)
            self.assertEqual(gd.routine_graphs(back), gd.routine_graphs(src))
            self.assertEqual(back["interface"], src["interface"])
            self.assertEqual(back["kind"], src["kind"])

    def test_written_in_the_tc6_201_namespace(self):
        out = self.out()
        pd.roundtrip(BATCH, "LD_Motor", out)
        with open(out, encoding="utf-8") as f:
            text = f.read()
        self.assertIn('xmlns="http://www.plcopen.org/xml/tc6_0201"', text)
        self.assertNotIn("tc6_0200", text)

    def test_every_output_says_untested_draft(self):
        out = self.out()
        res = pd.roundtrip(BATCH, "FBD_Heater", out)
        with open(out, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.split("\n")[1].startswith("<!-- UNTESTED DRAFT"))
        self.assertIn("<Comment>UNTESTED DRAFT", text)
        self.assertIn("has not been imported into any PLC editor", res["notice"])
        self.assertIn("engineer owns every decision", res["notice"])

    def test_only_ld_and_fbd_are_written(self):
        for pou in ("SFC_Fill", "CFC_Mix"):
            with self.assertRaises(pd.DraftError):
                pd.roundtrip(BATCH, pou, self.out(pou + ".xml"))
        with self.assertRaises(pd.DraftError):
            pd.roundtrip(SORTER, "PLC_PRG", self.out("st.xml"))

    def test_a_body_not_read_completely_is_refused(self):
        with open(BATCH, encoding="utf-8") as f:
            text = f.read()
        i = text.index('<pou name="LD_Motor"')
        j = text.index('refLocalId="', i)
        broken = text[:j] + 'refLocalId="999"' + text[text.index('"', j + len('refLocalId="')) + 1:]
        src = self.out("broken.xml")
        with open(src, "w", encoding="utf-8") as f:
            f.write(broken)
        with self.assertRaises(pd.DraftError):
            pd.roundtrip(src, "LD_Motor", self.out("o.xml"))
        self.assertFalse(os.path.exists(self.out("o.xml")))

    def test_nothing_is_overwritten_and_the_input_is_not_the_output(self):
        out = self.out()
        with open(out, "w") as f:
            f.write("keep")
        with self.assertRaises(pd.DraftError):
            pd.roundtrip(BATCH, "LD_Motor", out)
        with open(out) as f:
            self.assertEqual(f.read(), "keep")
        with self.assertRaises(pd.DraftError):
            pd.roundtrip(BATCH, "LD_Motor", BATCH)
        with self.assertRaises(pd.DraftError):
            pd.roundtrip(BATCH, "LD_Motor", self.out("draft.txt"))

    def test_safety_block_in_an_export_is_refused(self):
        with open(BATCH, encoding="utf-8") as f:
            text = f.read()
        i = text.index('<pou name="FBD_Heater"')
        j = text.index('typeName="', i) + len('typeName="')
        k = text.index('"', j)
        src = self.out("sf.xml")
        with open(src, "w", encoding="utf-8") as f:
            f.write(text[:j] + "SF_EmergencyStop" + text[k:])
        with self.assertRaises(pd.DraftError):
            pd.roundtrip(src, "FBD_Heater", self.out("o.xml"))
        self.assertFalse(os.path.exists(self.out("o.xml")))


class NewPouTests(Base):
    def test_ld_and_fbd_models_are_written_and_read_back(self):
        for path, pou, lang in ((LD_MODEL, "Conveyor_LD", "LD"), (FBD_MODEL, "Heater_FBD", "FBD")):
            out = self.out(pou + ".xml")
            res = pn.new(path, out)
            self.assertEqual((res["pou"], res["language"]), (pou, lang))
            back = self.read_pou(out, pou)
            self.assertEqual(back["language"], lang)
            nets = gd.routine_graphs(back)
            self.assertEqual(len(nets), 1)
            self.assertFalse(nets[0].get("gaps"))
            with open(path, encoding="utf-8") as f:
                m = json.load(f)
            self.assertEqual(pn.semantic(nets[0]), pn.semantic(pn.model_network(m)))
            self.assertIn("layout is generated", res["notice"])

    def test_interface_is_written(self):
        out = self.out()
        pn.new(FBD_MODEL, out)
        iface = self.read_pou(out, "Heater_FBD")["interface"]
        self.assertEqual([s["section"] for s in iface], ["inputVars", "outputVars", "localVars"])
        self.assertEqual([(v["name"], v["data_type"]) for v in iface[0]["members"]],
                         [("Enable", "BOOL"), ("Temp", "REAL"), ("Setpoint", "REAL")])

    def test_safety_names_and_blocks_are_refused(self):
        with open(FBD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        nodes = [dict(n) for n in m["nodes"]]
        nodes[5] = dict(nodes[5], type="SF_EmergencyStop", instance="Stop1")
        cases = [{"name": "EStop_Logic"}, {"nodes": nodes},
                 {"interface": {"inputVars": [{"name": "Safety_Gate_OK", "type": "BOOL"}]}}]
        for k, change in enumerate(cases):
            out = self.out("s%d.xml" % k)
            with self.assertRaises(pd.DraftError):
                pn.new(self.model(FBD_MODEL, **change), out)
            self.assertFalse(os.path.exists(out))

    def test_ld_elements_in_an_fbd_body_are_refused(self):
        with open(LD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        with self.assertRaises(pd.DraftError):
            pn.new(self.model(LD_MODEL, language="FBD", nodes=m["nodes"]), self.out())

    def test_unknown_kind_and_bad_pin_are_refused(self):
        with open(FBD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        bad_kind = [dict(n) for n in m["nodes"]] + [{"id": "s", "kind": "step", "name": "S1"}]
        bad_wire = list(m["wires"]) + [{"from": ["t", "out"], "to": ["and", "IN9"]}]
        for k, change in enumerate(({"nodes": bad_kind}, {"wires": bad_wire}, {"pouType": "class"},
                                    {"name": "not a name"})):
            with self.assertRaises(pd.DraftError):
                pn.new(self.model(FBD_MODEL, **change), self.out("b%d.xml" % k))

    def test_feedback_loop_is_refused_by_the_layout(self):
        with open(FBD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        wires = [w for w in m["wires"] if w["to"] != ["settle", "IN"]] + [{"from": ["and", "OUT"], "to": ["settle", "IN"]}]
        with self.assertRaises(pd.DraftError):
            pn.new(self.model(FBD_MODEL, wires=wires), self.out())


class ReaderTests(unittest.TestCase):
    def test_left_rail_with_one_unnamed_point_per_rung_is_one_pin(self):
        """OpenPLC Editor and Beremiz write a left rail with one connectionPointOut formalParameter="" per rung;
        connections from it name no pin. Each must still read as a wire from the rail's pin "out"."""
        body = pp.safe_xml.fromstring(
            '<LD xmlns="http://www.plcopen.org/xml/tc6_0201">'
            '<leftPowerRail localId="1" height="80" width="10"><position x="0" y="0"/>'
            '<connectionPointOut formalParameter=""><relPosition x="10" y="20"/></connectionPointOut>'
            '<connectionPointOut formalParameter=""><relPosition x="10" y="60"/></connectionPointOut></leftPowerRail>'
            '<contact localId="2" height="20" width="21"><position x="50" y="10"/><connectionPointIn>'
            '<connection refLocalId="1"/></connectionPointIn><variable>A</variable></contact>'
            '<contact localId="3" height="20" width="21"><position x="50" y="50"/><connectionPointIn>'
            '<connection refLocalId="1"/></connectionPointIn><variable>B</variable></contact></LD>')
        g = gm.plcopen_graph(body, "LD")
        self.assertFalse(g.get("gaps"))
        self.assertEqual([w["from"] for w in g["wires"]], [["1", "out"], ["1", "out"]])


@unittest.skipUnless(SCHEMA, SKIP_WHY)
class SchemaTests(Base):
    """Every kind of output, checked against PLCopen's own TC6 2.01 schema with xmllint."""

    def test_round_trip_outputs_match_the_schema(self):
        for pou in ("LD_Motor", "FBD_Heater"):
            res = pd.roundtrip(BATCH, pou, self.out(pou + ".xml"), XSD)
            self.assertEqual(res["schema_check"], "xmllint found no errors against tc6_xml_v201.xsd")

    def test_new_outputs_match_the_schema(self):
        for path in (LD_MODEL, FBD_MODEL):
            res = pn.new(path, self.out(os.path.basename(path) + ".xml"), XSD)
            self.assertEqual(res["schema_check"], "xmllint found no errors against tc6_xml_v201.xsd")

    def test_a_document_outside_the_schema_is_reported(self):
        # Batch_v1.xml is in the TC6 2.00 namespace, which the 2.01 schema does not declare
        with self.assertRaises(pd.DraftError):
            pd.schema_check(BATCH, XSD)


# An original two-POU project for the review-finding tests: Main (FBD) calls the user block Helper (ST).
REVIEW_BASE = """<?xml version="1.0" encoding="utf-8"?>
<project xmlns="http://www.plcopen.org/xml/tc6_0201" xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <fileHeader companyName="Test" productName="Test" productVersion="1" creationDateTime="2026-12-18T10:00:00"/>
  <contentHeader name="Review">
    <coordinateInfo><fbd><scaling x="0" y="0"/></fbd><ld><scaling x="0" y="0"/></ld><sfc><scaling x="0" y="0"/></sfc></coordinateInfo>
  </contentHeader>
  <types>
    <dataTypes>
      <dataType name="Pair"><baseType><struct><variable name="A"><type><BOOL/></type></variable></struct></baseType></dataType>
    </dataTypes>
    <pous>
      <pou name="Helper" pouType="functionBlock">
        <interface>
          <inputVars><variable name="IN"><type><BOOL/></type></variable></inputVars>
          <outputVars><variable name="OUT"><type><BOOL/></type></variable></outputVars>
          <!--HELPER_VARS-->
        </interface>
        <body><ST><xhtml:p>OUT := IN;</xhtml:p></ST></body>
      </pou>
      <pou name="Main" pouType="program">
        <interface>
          <localVars>
            <variable name="A"><type><BOOL/></type></variable>
            <variable name="B"><type><BOOL/></type></variable>
            <variable name="C"><type><BOOL/></type></variable>
            <variable name="P"><type><derived name="Pair"/></type></variable>
            <variable name="H1"><type><derived name="Helper"/></type></variable>
          </localVars>
        </interface>
        <!--MAIN_ACTIONS-->
        <body>
          <FBD>
            <inVariable localId="1" height="30" width="30"><position x="10" y="10"/><connectionPointOut><relPosition x="30" y="15"/></connectionPointOut><expression>A</expression></inVariable>
            <block localId="2" height="60" width="70" typeName="Helper" instanceName="H1"><position x="100" y="10"/>
              <inputVariables><variable formalParameter="IN"><connectionPointIn><relPosition x="0" y="30"/><connection refLocalId="1"/></connectionPointIn></variable></inputVariables>
              <inOutVariables/>
              <outputVariables><variable formalParameter="OUT"><connectionPointOut><relPosition x="70" y="30"/></connectionPointOut></variable></outputVariables>
            </block>
            <outVariable localId="3" height="30" width="30"><position x="250" y="10"/><connectionPointIn><relPosition x="0" y="15"/><connection refLocalId="2" formalParameter="OUT"/></connectionPointIn><expression>B</expression></outVariable>
            <inOutVariable localId="4" height="30" width="30"><position x="250" y="80"/><connectionPointIn><relPosition x="0" y="15"/><connection refLocalId="1"/></connectionPointIn><connectionPointOut><relPosition x="30" y="15"/></connectionPointOut><expression>C</expression></inOutVariable>
          </FBD>
        </body>
        <!--MAIN_BODY2-->
      </pou>
    </pous>
  </types>
  <instances><configurations/></instances>
</project>
"""


class ReviewFindingTests(Base):
    """Findings of the independent review of PR #29 (cd5cf3b). Each test failed before its fix."""

    def src(self, **edits):
        text = REVIEW_BASE
        for old, new in edits.items():
            old = {"helper_vars": "<!--HELPER_VARS-->", "actions": "<!--MAIN_ACTIONS-->",
                   "body2": "<!--MAIN_BODY2-->"}.get(old, old)
            self.assertIn(old, text)
            text = text.replace(old, new, 1)
        path = os.path.join(self.tmp, "src_%d.xml" % len(os.listdir(self.tmp)))
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def refused(self, path, *needles):
        out = self.out("o_%d.xml" % len(os.listdir(self.tmp)))
        with self.assertRaises(pd.DraftError) as cm:
            pd.roundtrip(path, "Main", out)
        self.assertFalse(os.path.exists(out))
        for n in needles:
            self.assertIn(n, str(cm.exception))
        return str(cm.exception)

    def test_base_round_trips(self):
        res = pd.roundtrip(self.src(), "Main", self.out())
        self.assertEqual(res["copied"], {"data_types": ["Pair"], "pous": ["Helper"]})

    # B1: a dependency the reader excludes as safety-related is never copied
    def test_b1_dependency_pou_with_a_safety_type_is_not_copied(self):
        path = self.src(helper_vars='<localVars><variable name="GuardOk"><type><derived name="SAFEBOOL"/></type>'
                                    '</variable></localVars>')
        self.assertIn("Helper", [e["name"] for e in pp.parse_file(path, pp.Ctx())["excluded_safety"]])
        self.refused(path, "Helper", "safety")

    def test_b1_dependency_data_type_with_a_safety_type_is_not_copied(self):
        self.refused(self.src(**{'<variable name="A"><type><BOOL/></type></variable></struct>':
                                 '<variable name="A"><type><SAFEBOOL/></type></variable></struct>'}), "Pair", "safety")

    def test_b1_dependency_with_a_safety_name_is_not_copied(self):
        text_edits = {'pou name="Helper"': 'pou name="EStop_Helper"', 'typeName="Helper"': 'typeName="EStop_Helper"',
                      '<derived name="Helper"/>': '<derived name="EStop_Helper"/>'}
        self.refused(self.src(**text_edits), "safety")

    # M4: schema-valid content the writer does not carry is refused by name, never dropped
    def test_m4_set_storage_on_an_output_variable_is_refused(self):
        self.refused(self.src(**{'<outVariable localId="3"': '<outVariable localId="3" storage="set"'}),
                     "outVariable", "storage")

    def test_m4_reset_storage_on_a_block_output_is_refused(self):
        self.refused(self.src(**{'<variable formalParameter="OUT">': '<variable formalParameter="OUT" storage="reset">'}),
                     "storage")

    def test_m4_edge_in_on_an_inout_variable_is_refused(self):
        self.refused(self.src(**{'<inOutVariable localId="4"': '<inOutVariable localId="4" edgeIn="rising"'}),
                     "inOutVariable", "edgeIn")

    def test_m4_storage_out_on_an_inout_variable_is_refused(self):
        self.refused(self.src(**{'<inOutVariable localId="4"': '<inOutVariable localId="4" storageOut="set"'}),
                     "storageOut")

    def test_m4_pou_actions_are_refused(self):
        self.refused(self.src(actions='<actions><action name="Reset"><body><ST><xhtml:p>B := FALSE;</xhtml:p></ST>'
                                      '</body></action></actions>'), "actions")

    def test_m4_a_second_body_is_refused(self):
        self.refused(self.src(body2='<body><ST><xhtml:p>B := TRUE;</xhtml:p></ST></body>'), "body")

    def test_m4_element_documentation_in_a_body_is_refused(self):
        self.refused(self.src(**{'<expression>B</expression></outVariable>':
                                 '<expression>B</expression><documentation><xhtml:p>note</xhtml:p></documentation>'
                                 '</outVariable>'}), "documentation")

    @unittest.skipUnless(SCHEMA, SKIP_WHY)
    def test_m4_sources_are_schema_valid(self):
        """The crafted sources above are valid TC6 2.01, so they are content a real file can hold."""
        for edits in ({}, {'<outVariable localId="3"': '<outVariable localId="3" storage="set"'},
                      {'<inOutVariable localId="4"': '<inOutVariable localId="4" edgeIn="rising" storageOut="set"'},
                      {"actions": '<actions><action name="R"><body><ST><xhtml:p>B := FALSE;</xhtml:p></ST></body>'
                                  '</action></actions>'},
                      {"body2": '<body><ST><xhtml:p>B := TRUE;</xhtml:p></ST></body>'}):
            pd.schema_check(self.src(**edits), XSD)

    # M4b: a model key the writer does not write is refused
    def test_m4b_model_pin_storage_is_refused(self):
        with open(FBD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        nodes = [dict(n) for n in m["nodes"]]
        nodes[5] = dict(nodes[5], pins=[dict(p, storage="set") if p["name"] == "Q" else p for p in nodes[5]["pins"]])
        with self.assertRaises(pd.DraftError) as cm:
            pn.new(self.model(FBD_MODEL, nodes=nodes), self.out())
        self.assertIn("storage", str(cm.exception))

    def test_m4b_model_storage_on_an_output_variable_is_refused(self):
        with open(FBD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        nodes = [dict(n, storage="set") if n["id"] == "out" else n for n in m["nodes"]]
        with self.assertRaises(pd.DraftError) as cm:
            pn.new(self.model(FBD_MODEL, nodes=nodes), self.out())
        self.assertIn("storage", str(cm.exception))

    # m5: a safety type in a new POU's interface is refused as safety, not as a read-back failure
    def test_m5_safety_type_in_a_model_interface_is_refused_as_safety(self):
        iface = {"inputVars": [{"name": "Gate", "type": "SAFEBOOL"}]}
        with self.assertRaises(pd.DraftError) as cm:
            pn.new(self.model(FBD_MODEL, interface=iface), self.out())
        self.assertIn("safety", str(cm.exception))
        self.assertNotIn("does not read back", str(cm.exception))

    # m6: without a schema check the result says the file may not match the schema
    def test_m6_unchecked_schema_is_stated(self):
        res = pd.roundtrip(self.src(), "Main", self.out())
        self.assertIn("may not match", res["schema_check"])

    # m7: the result names the output as the user gave it
    def test_m7_written_path_is_reported_as_given(self):
        src = self.src()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            res = pd.roundtrip(src, "Main", "rel.xml")
        finally:
            os.chdir(cwd)
        self.assertEqual(res["written"], "rel.xml")

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks here")
    def test_m4_minor_dangling_symlink_output_is_refused_clearly(self):
        link = self.out("link.xml")
        os.symlink(os.path.join(self.tmp, "nowhere.xml"), link)
        with self.assertRaises(pd.DraftError) as cm:
            pd.roundtrip(self.src(), "Main", link)
        self.assertIn("already exists", str(cm.exception))


class RereviewFindingTests(Base):
    """m3 of the re-review of PR #29 (80849b9): a draft marker in the written POU's documentation that survives
    import, stripped by the identity check exactly and nothing else. Each test failed before its fix."""

    src = ReviewFindingTests.src

    def docs(self, path):
        """{POU name: documentation text as written (None when the POU has none)}, read with the XML parser."""
        root = pp.safe_xml.fromstring(open(path, "rb").read())
        out = {}
        for p in root.iter():
            if gm.lname(p) == "pou":
                d = gm.kid(p, "documentation")
                # the text of the documentation's one XHTML element (the indentation around it is layout)
                out[p.attrib["name"]] = None if d is None else "".join(gm.kids(d)[0].itertext())
        return out

    def test_marker_is_the_documentation_of_a_pou_that_had_none(self):
        pd.roundtrip(self.src(), "Main", self.out())
        docs = self.docs(self.out())
        self.assertEqual(docs["Main"], pd.DRAFT_MARKER)
        self.assertIsNone(docs["Helper"])   # a copied dependency is copied unchanged
        for w in ("UNTESTED DRAFT", "Rungstone", "not been imported", "tested", "engineer to review"):
            self.assertIn(w, pd.DRAFT_MARKER)

    def test_marker_opens_existing_documentation_which_is_kept(self):
        path = self.src(body2="<documentation><xhtml:p>Line one</xhtml:p></documentation>")
        pd.roundtrip(path, "Main", self.out())
        self.assertEqual(self.docs(self.out())["Main"], pd.DRAFT_MARKER + "\nLine one")

    def test_user_documentation_resembling_the_marker_is_kept_whole(self):
        look = "UNTESTED DRAFT produced by Rungstone? No, written by hand."
        pd.roundtrip(self.src(body2="<documentation><xhtml:p>%s</xhtml:p></documentation>" % look), "Main", self.out())
        self.assertEqual(self.docs(self.out())["Main"], pd.DRAFT_MARKER + "\n" + look)

    def test_source_documentation_holding_the_marker_is_refused(self):
        path = self.src(body2="<documentation><xhtml:p>%s\nold</xhtml:p></documentation>" % pd.DRAFT_MARKER)
        out = self.out()
        with self.assertRaises(pd.DraftError) as cm:
            pd.roundtrip(path, "Main", out)
        self.assertIn("marker", str(cm.exception))
        self.assertFalse(os.path.exists(out))

    def test_unmark_strips_exactly_the_marker_and_nothing_else(self):
        X = "{%s}" % pd.XHTML

        def pou(text):
            el = pd.ET.Element(pd.q("pou"))
            pd.ET.SubElement(pd.ET.SubElement(el, pd.q("documentation")), X + "p").text = text
            return el
        self.assertIsNone(gm.kid(pd.unmark_pou(pou(pd.DRAFT_MARKER), added=True), "documentation"))
        self.assertEqual("".join(gm.kid(pd.unmark_pou(pou(pd.DRAFT_MARKER + "\nabc"), added=False),
                                        "documentation").itertext()), "abc")
        for bad in ("abc", pd.DRAFT_MARKER.lower(), "x" + pd.DRAFT_MARKER, pd.DRAFT_MARKER + "abc"):
            with self.assertRaises(pd.DraftError):
                pd.unmark_pou(pou(bad), added=False)

    def test_new_pou_carries_the_marker(self):
        pn.new(LD_MODEL, self.out())
        docs = self.docs(self.out())
        self.assertEqual(len(docs), 1)
        self.assertEqual(list(docs.values())[0], pd.DRAFT_MARKER)

    @unittest.skipUnless(SCHEMA, SKIP_WHY)
    def test_marked_drafts_are_schema_valid(self):
        for k, path in enumerate([self.src(), self.src(body2="<documentation><xhtml:p>Line one</xhtml:p></documentation>")]):
            res = pd.roundtrip(path, "Main", self.out("s%d.xml" % k), schema=XSD)
            self.assertEqual(res["schema_check"], "xmllint found no errors against tc6_xml_v201.xsd")
        res = pn.new(LD_MODEL, self.out("n.xml"), schema=XSD)
        self.assertEqual(res["schema_check"], "xmllint found no errors against tc6_xml_v201.xsd")


class Round3FindingTests(Base):
    """Minors of the third review of PR #29 (5922b63). Each test failed before its fix."""

    src = ReviewFindingTests.src

    def test_result_records_the_drafts_sha256(self):
        res = pd.roundtrip(BATCH, "LD_Motor", self.out())
        with open(self.out(), "rb") as f:
            self.assertEqual(res["sha256"], hashlib.sha256(f.read()).hexdigest())
        res = pn.new(LD_MODEL, self.out("n.xml"))
        with open(self.out("n.xml"), "rb") as f:
            self.assertEqual(res["sha256"], hashlib.sha256(f.read()).hexdigest())

    def test_control_characters_in_names_are_escaped_in_messages(self):
        with self.assertRaises(pd.DraftError) as cm:
            pd.roundtrip(BATCH, "Evil\u202e\x1b[31m", self.out())
        msg = str(cm.exception)
        self.assertNotIn("\x1b", msg)
        self.assertNotIn("\u202e", msg)
        self.assertIn("\\x1b", msg)

    def test_standard_falling_edge_block_instance_is_not_taken_for_a_safety_block(self):
        ctx = pp.Ctx()
        for name in ("F_TRIG", "F_TRIG0", "F_TRIG_1", "f_trig12"):
            self.assertFalse(ctx.name_is_suspected(name), name)
        for name in ("F_ESTOP1", "F_Door", "F_TRIG_SAFE", "F_TRIGGER_STO"):
            self.assertTrue(ctx.name_is_suspected(name), name)
        path = self.src(**{'name="H1"': 'name="F_TRIG0"', 'instanceName="H1"': 'instanceName="F_TRIG0"'})
        pd.roundtrip(path, "Main", self.out("ft.xml"))


class CorpusFindingTests(Base):
    """Found by the corpus run : an action or transition body is not a POU."""

    src = ReviewFindingTests.src

    def test_an_action_body_is_refused_not_crashed(self):
        fbd = ('<actions><action name="R"><body><FBD><inVariable localId="1" height="30" width="30">'
               '<position x="10" y="10"/><connectionPointOut><relPosition x="30" y="15"/></connectionPointOut>'
               '<expression>A</expression></inVariable><outVariable localId="2" height="30" width="30">'
               '<position x="100" y="10"/><connectionPointIn><relPosition x="0" y="15"/><connection refLocalId="1"/>'
               '</connectionPointIn><expression>B</expression></outVariable></FBD></body></action></actions>')
        path = self.src(actions=fbd)
        ids = [r["id"] for r in pp.parse_file(path, pp.Ctx())["routines"]]
        sub = [i for i in ids if i.startswith("Main") and i != "Main"]
        self.assertTrue(sub, ids)
        with self.assertRaises(pd.DraftError) as cm:
            pd.roundtrip(path, sub[0], self.out())
        self.assertIn("not a POU", str(cm.exception))
        self.assertFalse(os.path.exists(self.out()))


if __name__ == "__main__":
    unittest.main()
