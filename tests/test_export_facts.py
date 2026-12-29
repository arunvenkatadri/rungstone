"""What a SimaticML, PLCopen XML or I/O list input says beside its logic, tags and types is compared, or named as not
compared: a block's number and properties, the types of call parameters and constants, a GRAPH transition without its
condition, a variable's attributes, the columns of an I/O list. The inputs are Rungstone's own fixtures, edited here.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import diff_exports as de  # noqa: E402

PLC = os.path.join(ROOT, "fixtures", "plc")
GRAPH = "siemens_export_forms/FB_Press_GRAPH.xml"
LAD = "graphical/siemens/FB_Conveyor_LAD_v1.xml"
CELL = "siemens_export_forms/OB_Cell_LAD.xml"
SCL = "siemens_export_forms/FB_Level_SCL.xml"
DB = "siemens_db_start_values/DB_Line_before.xml"
SORTER = "codesys_sorter/Sorter_PLCopen.xml"
GANTRY = "motion/graphical/Gantry_PLCopen.xml"
IO = ("Panel 4,,,,\nTag Name,Address,Type,Range,Description\nPT1,%IW2,INT,0-10,Pressure\nLT1,%IW4,INT,0-5,Level\n"
      ",,,,spare\n")


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def diff(self, name, old, new):
        paths = []
        for side, text in (("old", old), ("new", new)):
            os.makedirs(os.path.join(self.tmp, side), exist_ok=True)
            paths.append(os.path.join(self.tmp, side, os.path.basename(name)))
            with open(paths[-1], "w", encoding="utf-8") as f:
                f.write(text)
        return de.run([paths[0]], [paths[1]], [], 1)

    def edit(self, name, pattern, new, count=1):
        with open(os.path.join(PLC, name), encoding="utf-8") as f:
            old = f.read()
        text, n = re.subn(pattern, new, old, count=count)
        self.assertTrue(n and text != old, "nothing to change")
        return self.diff(name, old, text)

    def compared(self, res, item, old, new):
        self.assertEqual([c["meta"] for c in res["routines"]["changed"]], [{item: {"old": old, "new": new}}])
        self.assertEqual((res["coverage"]["status"], res.get("not_read")), ("complete", None))

    def named(self, res, item, words):
        self.assertEqual(res["coverage"]["status"], "partial")
        for side in ("old", "new"):
            self.assertEqual([x["item"] for x in res["not_read"][side]], [item])
            self.assertIn(words, res["not_read"][side][0]["reason"])


class SimaticmlFacts(Case):
    def test_a_block_number(self):
        self.compared(self.edit(GRAPH, "<Number>55<", "<Number>56<"), "block number", "55", "56")
        self.compared(self.edit(DB, r"<Number>\d+<", "<Number>999<"), "block number", "12", "999")

    def test_a_block_property(self):
        self.compared(self.edit(LAD, "<MemoryLayout>Optimized<", "<MemoryLayout>Standard<"), "property MemoryLayout",
                      "Optimized", "Standard")

    def test_the_type_of_a_call_parameter(self):
        self.compared(self.edit(CELL, r'(<Parameter Name="Mode" Section="Input" Type=")Int"', r'\1DWord"'),
                      "parameter Mode of FC_CountParts", "Input Int", "Input DWord")

    def test_the_type_of_a_constant(self):
        with open(os.path.join(PLC, LAD), encoding="utf-8") as f:
            text = f.read()
        old = re.sub(r"<ConstantValue>", "<ConstantType>Real</ConstantType><ConstantValue>",
                     re.sub(r"<ConstantType[^>]*>[^<]*</ConstantType>", "", text))
        self.assertIn("ConstantType", old)
        res = self.diff("a.xml", old, old.replace("<ConstantType>Real<", "<ConstantType>LReal<"))
        self.assertEqual(res["coverage"]["status"], "complete")
        meta = res["routines"]["changed"][0]["meta"]
        self.assertTrue(meta and all(k.startswith("type of constant ") for k in meta), meta)
        self.assertEqual(set((v["old"], v["new"]) for v in meta.values()), {("Real", "LReal")})

    def test_a_graph_transition_that_misses_its_condition(self):
        self.compared(self.edit(GRAPH, 'IsMissing="false" Name="T_Start"', 'IsMissing="true" Name="T_Start"'),
                      "condition of transition T_Start", "present", "missing")

    def test_a_variables_attributes(self):
        self.compared(self.edit(LAD, 'Name="Start" Datatype="Bool"', 'Name="Start" Datatype="Bool" Remanence="Retain"'),
                      "Remanence of Start", None, "Retain")

    def test_ids_dates_and_spacing_are_no_change(self):
        for name, pattern, new, count in ((LAD, 'UId="21"', 'UId="921"', 0), (GRAPH, 'ID="3"', 'ID="77"', 0),
                                          (LAD, "<Name>", "<ModifiedDate>2026-01-02</ModifiedDate>\n<Name>", 1),
                                          (GANTRY, "\n +<", "\n<", 0)):
            with self.subTest(pattern):
                res = self.edit(name, pattern, new, count)
                self.assertEqual((res["routines"]["changed"], res["coverage"]["status"]), ([], "complete"))

    def test_a_withheld_safety_network_shows_nothing(self):
        with open(os.path.join(PLC, CELL), encoding="utf-8") as f:
            old = f.read().replace("FC_CountParts", "ESTOP1")
        res = self.diff("a.xml", old, old.replace('Name="Mode" Section="Input" Type="Int"',
                                                  'Name="Mode" Section="Input" Type="DWord"'))
        self.assertTrue(res["safety"])
        self.assertNotIn("Mode", str(res["routines"]))
        self.assertNotIn("DWord", str(res))


class NamedWhenNotCompared(Case):
    def test_the_vendor_data_of_a_plcopen_block(self):
        res = self.edit(SORTER, r'(<data name="http://www.3s-software.com/plcopenxml/property")',
                        r'<data name="vendor/settings"><Setting Name="Trace" /></data>\1')
        self.named(res, "FB_Actuator", "vendor data")

    def test_the_type_of_a_codesys_property_is_not_silent(self):
        res = self.edit(SORTER, r'(name="IsBusy"[^>]*>\s*<interface><returnType>)<BOOL />', r"\1<INT />")
        self.assertTrue(res["declarations"] or res["coverage"]["status"] == "partial")

    def test_an_attribute_of_a_global_variable_list(self):
        res = self.edit("codesys_palletizer/Palletizer_PLCopen.xml", r'(<Attribute Name=")qualified_only"', r'\1strict"')
        self.assertEqual(res["coverage"]["status"], "partial")
        self.assertIn("global variable list", res["not_read"]["new"][0]["item"])

    def test_vendor_data_outside_the_blocks(self):
        res = self.edit(SORTER, r"(</instances>)", r'\1<addData><data name="x"><Library Name="Util" /></data></addData>')
        self.assertEqual(res["coverage"]["status"], "partial")

    def test_a_simaticml_part_no_reader_shows(self):
        res = self.edit(LAD, r'(<Section Name="Input")', r'\1 Hidden="1"')
        self.named(res, "FB_Conveyor", "its interface differs")

    def test_a_change_that_is_shown_is_not_named_again(self):
        res = self.edit(LAD, 'Name="Start" Datatype="Bool"', 'Name="Start" Datatype="Int"')
        self.assertEqual(res["coverage"]["status"], "complete")
        self.assertTrue(res["routines"]["changed"][0]["interface"])


class IoListColumns(Case):
    def test_a_column_beside_name_address_and_description(self):
        for old, new, col, tag in (("%IW2,INT", "%IW2,REAL", "column type", "PT1"), ("0-5", "0-9", "column range", "LT1")):
            with self.subTest(col):
                res = self.diff("io.csv", IO, IO.replace(old, new))
                self.assertEqual([(t["name"], list(t["changes"])) for t in res["tags"]["changed"]], [(tag, [col])])
                self.assertEqual(res["coverage"]["status"], "complete")

    def test_a_column_added(self):
        res = self.diff("io.csv", IO, IO.replace("Range,", "Range,Unit,").replace("0-10,", "0-10,bar,"))
        self.assertIn({"old": None, "new": "bar"}, [t["changes"].get("column unit") for t in res["tags"]["changed"]])

    def test_rows_with_no_signal_are_named(self):
        for old, new in (("spare", "used"), ("Panel 4", "Panel 5")):
            with self.subTest(old):
                res = self.diff("io.csv", IO, IO.replace(old, new))
                self.assertEqual(res["coverage"]["status"], "partial")
                self.assertEqual(len(res["not_read"]["new"]), 1)

    def test_the_parse_result_has_no_new_keys(self):
        p = os.path.join(self.tmp, "io.csv")
        with open(p, "w") as f:
            f.write(IO)
        for path in (p, os.path.join(PLC, LAD), os.path.join(PLC, SORTER)):
            pr = de.dm.pp.parse_file(path, de.dm.pp.Ctx([]))
            self.assertNotIn("_rest", pr)
            self.assertFalse([k for x in pr["tags"] + pr["routines"] for k in x if k in ("_facts", "_columns")])


if __name__ == "__main__":
    unittest.main()
