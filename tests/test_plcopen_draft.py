"""Tests for the experimental PLCopen TC6 2.01 writer (skills/rungstone-plc/scripts/plcopen_draft.py).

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
import plcopen_draft as pd  # noqa: E402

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
            res = pd.new(path, out)
            self.assertEqual((res["pou"], res["language"]), (pou, lang))
            back = self.read_pou(out, pou)
            self.assertEqual(back["language"], lang)
            nets = gd.routine_graphs(back)
            self.assertEqual(len(nets), 1)
            self.assertFalse(nets[0].get("gaps"))
            with open(path, encoding="utf-8") as f:
                m = json.load(f)
            self.assertEqual(pd.semantic(nets[0]), pd.semantic(pd.model_network(m)))
            self.assertIn("layout is generated", res["notice"])

    def test_interface_is_written(self):
        out = self.out()
        pd.new(FBD_MODEL, out)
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
                pd.new(self.model(FBD_MODEL, **change), out)
            self.assertFalse(os.path.exists(out))

    def test_ld_elements_in_an_fbd_body_are_refused(self):
        with open(LD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        with self.assertRaises(pd.DraftError):
            pd.new(self.model(LD_MODEL, language="FBD", nodes=m["nodes"]), self.out())

    def test_unknown_kind_and_bad_pin_are_refused(self):
        with open(FBD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        bad_kind = [dict(n) for n in m["nodes"]] + [{"id": "s", "kind": "step", "name": "S1"}]
        bad_wire = list(m["wires"]) + [{"from": ["t", "out"], "to": ["and", "IN9"]}]
        for k, change in enumerate(({"nodes": bad_kind}, {"wires": bad_wire}, {"pouType": "class"},
                                    {"name": "not a name"})):
            with self.assertRaises(pd.DraftError):
                pd.new(self.model(FBD_MODEL, **change), self.out("b%d.xml" % k))

    def test_feedback_loop_is_refused_by_the_layout(self):
        with open(FBD_MODEL, encoding="utf-8") as f:
            m = json.load(f)
        wires = [w for w in m["wires"] if w["to"] != ["settle", "IN"]] + [{"from": ["and", "OUT"], "to": ["settle", "IN"]}]
        with self.assertRaises(pd.DraftError):
            pd.new(self.model(FBD_MODEL, wires=wires), self.out())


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
            res = pd.new(path, self.out(os.path.basename(path) + ".xml"), XSD)
            self.assertEqual(res["schema_check"], "xmllint found no errors against tc6_xml_v201.xsd")

    def test_a_document_outside_the_schema_is_reported(self):
        # Batch_v1.xml is in the TC6 2.00 namespace, which the 2.01 schema does not declare
        with self.assertRaises(pd.DraftError):
            pd.schema_check(BATCH, XSD)


if __name__ == "__main__":
    unittest.main()
