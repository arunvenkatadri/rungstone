"""diff and review on declaration changes that real exports hold and that used to be reported as "no changes":
text STRUCT members and enum values, STEP 7 Classic data blocks, TwinCAT interface members and L5X AOI
parameter attributes. Fixture: fixtures/plc/declaration_changes (written for Rungstone)."""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
FIX = os.path.join(ROOT, "fixtures", "plc", "declaration_changes")
sys.path.insert(0, SCRIPTS)

import diff_exports  # noqa: E402
import parse_project as pp  # noqa: E402


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=300)
    return p.returncode, p.stdout


def diff_json(name):
    rc, out = cli("diff", os.path.join(FIX, "v1", name), os.path.join(FIX, "v2", name), "--json")
    return rc, json.loads(out)


class TextTypes(unittest.TestCase):
    def test_struct_members_read(self):
        pr = pp.parse_file(os.path.join(FIX, "v1", "Dose_Types.st"), pp.Ctx([]))
        recipe = next(d for d in pr["data_types"] if d["name"] == "ST_DoseRecipe")
        self.assertEqual([m["name"] for m in recipe["members"]], ["sName", "rSetpoint", "nRetries"])

    def test_enum_values_read(self):
        self.assertEqual(pp.enum_values("TYPE E : (a := 0, b, c := SHL(INT#1, 8)) INT; END_TYPE"),
                         [["a", "0"], ["b", None], ["c", "SHL(INT#1, 8)"]])
        self.assertEqual(pp.enum_values("TYPE T : INT; END_TYPE"), [])

    def test_member_and_value_changes(self):
        rc, d = diff_json("Dose_Types.st")
        self.assertEqual(rc, 1)
        ch = {x["name"]: x for x in d["data_types"]["changed"]}
        self.assertEqual({m["name"]: (m["old"], m["new"]) for m in ch["ST_DoseRecipe"]["members"]},
                         {"rSetpoint": ("REAL", "LREAL"), "tSettle": (None, "TIME")})
        self.assertEqual({v["name"]: (v["old"], v["new"]) for v in ch["E_DoseState"]["values"]},
                         {"Draining": ("20", "30"), "Fault": (None, "SHL(INT#1, 8)")})
        self.assertEqual(ch["E_DoseState"]["pragmas"], {"old": ["{attribute 'qualified_only'}"],
                                                         "new": ["{attribute 'qualified_only'}", "{attribute 'strict'}"]})


class PlcopenEnum(unittest.TestCase):
    def test_values_read(self):
        import tempfile
        xml = ('<?xml version="1.0" encoding="utf-8"?>\n<project xmlns="http://www.plcopen.org/xml/tc6_0201">'
               '<fileHeader companyName="" productName="test" productVersion="1" creationDateTime="2026-01-01T00:00:00"/>'
               '<contentHeader name="t"><coordinateInfo><fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld>'
               '<sfc><scaling x="1" y="1"/></sfc></coordinateInfo></contentHeader><types><dataTypes>'
               '<dataType name="E_Mode"><baseType><enum><values><value name="Off" value="0"/><value name="Auto"/>'
               '</values></enum></baseType></dataType></dataTypes><pous/></types><instances><configurations/>'
               '</instances></project>\n')
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "types.xml")
            with open(p, "w") as f:
                f.write(xml)
            pr = pp.parse_file(p, pp.Ctx([]))
        self.assertEqual(pr["data_types"][0]["values"], [["Off", "0"], ["Auto", None]])


class ClassicScl(unittest.TestCase):
    def test_udt_and_struct_data_block(self):
        rc, d = diff_json("Batch_Log.scl")
        self.assertEqual(rc, 1)
        self.assertEqual(d["data_types"]["changed"][0]["members"], [{"name": "Operator", "old": None, "new": "STRING[16]"}])
        self.assertEqual([t["name"] for t in d["tags"]["added"]], ['"DB_Batches".LastError'])
        self.assertEqual(d["tags"]["changed"][0]["changes"]["data_type"],
                         {"old": 'ARRAY[1..20] OF "UDT_Batch"', "new": 'ARRAY[0..20] OF "UDT_Batch"'})

    def test_spacing_inside_a_type_is_not_a_change(self):
        self.assertEqual(diff_exports.type_text("ARRAY [0..9] OF X"), diff_exports.type_text("ARRAY[ 0 .. 9 ] OF  X"))


class TwinCATInterface(unittest.TestCase):
    def test_methods_and_properties_compared(self):
        rc, d = diff_json("I_Valve.TcIO")
        self.assertEqual(rc, 1)
        itf = {i["name"]: (i["old"], i["new"]) for c in d["routines"]["changed"] for i in c["interface"]}
        self.assertEqual(itf["METHOD Close"], (None, "METHOD Close : BOOL"))
        self.assertIn("tTimeout : TIME", itf["METHOD Open"][1])
        self.assertEqual(itf["PROPERTY IsOpen"], ("PROPERTY IsOpen : BOOL [Get]", "PROPERTY IsOpen : BOOL [Get, Set]"))


class LogixAoi(unittest.TestCase):
    def test_parameter_attributes_compared(self):
        rc, d = diff_json("Valve_Ctl_AOI.L5X")
        self.assertEqual(rc, 1)
        self.assertEqual(d["summary"]["aoi_changes"], 1)
        items = {c["item"]: (c["old"], c["new"]) for c in d["aois"]["changed"][0]["changes"]}
        self.assertEqual(items["revision"], ("1.0", "1.1"))
        self.assertEqual(items["parameter Cmd_Open external_access"], ("None", "Read/Write"))
        self.assertEqual(items["parameter Out_Open external_access"], ("None", "Read Only"))
        self.assertEqual(items["parameter Fault"], (None, "added"))

    def test_markdown_says_there_are_changes(self):
        rc, out = cli("diff", os.path.join(FIX, "v1", "Valve_Ctl_AOI.L5X"), os.path.join(FIX, "v2", "Valve_Ctl_AOI.L5X"))
        self.assertEqual(rc, 1)
        self.assertIn("1 AOI definition change(s)", out)
        self.assertIn("## Add-On Instruction definitions", out)


class Review(unittest.TestCase):
    def test_questions_on_each_kind_of_change(self):
        rc, out = cli("review", os.path.join(FIX, "v1"), os.path.join(FIX, "v2"), "--json")
        text = " ".join(q["question"] if isinstance(q, dict) and "question" in q else json.dumps(q)
                        for q in json.loads(out)["questions"])
        for part in ("interface `I_Valve`", "ExternalAccess changed", "Enum `E_DoseState`", "Values of enum",
                     "The parameters of AOI `Valve_Ctl`"):
            self.assertIn(part, text)

    def test_aoi_only_change_is_listed(self):
        rc, out = cli("review", os.path.join(FIX, "v1", "Valve_Ctl_AOI.L5X"), os.path.join(FIX, "v2", "Valve_Ctl_AOI.L5X"))
        self.assertIn("1 AOI definition change(s)", out)
        self.assertNotIn("no differences in what Rungstone compares", out)


if __name__ == "__main__":
    unittest.main()
