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


class SeveralTypesInOneBlock(unittest.TestCase):
    """A TYPE block may declare several types (CODESYS, Beremiz). Main listed only the first, with no members; each
    must be its own type with its own members, and every declaration change must be reported, never "no changes"."""

    def setUp(self):
        self.pr = pp.parse_file(os.path.join(FIX, "v1", "Mixer_Types.st"), pp.Ctx([]))
        self.types = {d["name"]: d for d in self.pr["data_types"]}

    def test_each_type_with_its_own_kind_and_members(self):
        self.assertEqual({k: v["kind"] for k, v in self.types.items()},
                         {"ST_Blade": "struct", "E_MixMode": "enum", "E_Speed": "enum", "T_Pct": "alias", "ST_Tank": "struct"})
        self.assertEqual([m["name"] for m in self.types["ST_Blade"]["members"]], ["rSpeed", "nCycles", "sTag"])
        self.assertEqual([v[0] for v in self.types["E_MixMode"]["values"]], ["Auto", "Manual", "Off"])

    def test_array_of_struct_and_multi_line_initial_value(self):
        self.assertEqual([(m["name"], m["data_type"]) for m in self.types["ST_Tank"]["members"]],
                         [("sName", "STRING(20)"), ("rLevel", "REAL"), ("aLimits", "ARRAY [1..2] OF REAL"),
                          ("aZones", "ARRAY [0..1] OF STRUCT"), ("aZones.bHeat", "BOOL"), ("aZones.rTemp", "REAL")])

    def test_every_change_reported(self):
        rc, d = diff_json("Mixer_Types.st")
        self.assertEqual(rc, 1)
        ch = {x["name"]: x for x in d["data_types"]["changed"]}
        self.assertEqual({m["name"]: (m["old"], m["new"]) for m in ch["ST_Tank"]["members"]},
                         {"aLimits": ("ARRAY[1..2] OF REAL", "ARRAY[1..3] OF REAL"),
                          "aZones": ("ARRAY[0..1] OF STRUCT", "ARRAY[0..3] OF STRUCT")})
        self.assertEqual(ch["ST_Tank"]["member_order"]["new"][:2], ["rLevel", "sName"])
        # implicit values renumbered by a reorder
        self.assertEqual({v["name"]: (v["old"], v["new"]) for v in ch["E_MixMode"]["values"]},
                         {"Auto": ("0 (implicit)", "1 (implicit)"), "Manual": ("1 (implicit)", "0 (implicit)")})
        # initial value, enum base type and default: line by line under Declarations
        decl = {x["object"]: x for x in d["declarations"]}
        self.assertEqual(sorted(decl), ["E_MixMode", "E_Speed", "ST_Blade", "ST_Tank"])
        text = json.dumps(decl["E_Speed"]) + json.dumps(decl["ST_Blade"])
        for part in ("DINT := Fast", "nCycles : INT := 5"):
            self.assertIn(part, text)

    def test_db_declaration_initial_value(self):
        rc, d = diff_json("Mixer_Data.scl")
        self.assertEqual(rc, 1)
        self.assertIn("Batches : Int := 4;", json.dumps(d["declarations"]))


class ArrayOfStructUse(unittest.TestCase):
    def test_members_used_through_an_index_are_used(self):
        import lint
        scl = ('FUNCTION_BLOCK "Log_Ring"\nVAR\n  n : DInt;\n  Rec : Array[0..9] of Struct\n    Seq : DInt;\n'
               '    Vals : Array[0..3] of Real;\n    Spare : Int;\n  END_STRUCT;\nEND_VAR\nBEGIN\n'
               '  #Rec[#n MOD 10].Seq := #n;\n  #Rec[#n MOD 10].Vals[0] := 1.0;\n  #n := #n + 1;\nEND_FUNCTION_BLOCK\n')
        import tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "Log_Ring.scl")
        with open(path, "w") as f:
            f.write(scl)
        pr = pp.parse_file(path, pp.Ctx([]))
        unused = [x["detail"] for x in lint.analyse([pr])["findings"] if x["rule"] == "unused_variable"]
        self.assertEqual(unused, ["Rec.Spare : INT"])


class AoiAttributes(unittest.TestCase):
    def test_order_dimensions_constant_radix_description_and_scan_modes(self):
        rc, d = diff_json("Mixer_Ctl_AOI.L5X")
        self.assertEqual(rc, 1)
        items = {c["item"]: (c["old"], c["new"]) for c in d["aois"]["changed"][0]["changes"]}
        self.assertEqual(items["scan modes executed"], (None, "Prescan"))
        self.assertIn("Fbk_Open, Cmd_Open", items["parameter order"][1])
        self.assertEqual(items["parameter Speeds dimensions"], ("8", "4"))
        self.assertEqual(items["parameter Speeds constant"], (False, True))
        self.assertEqual(items["parameter Mode_Word radix"], ("Decimal", "Hex"))
        self.assertEqual(items["parameter Speeds description"], ("Speed table", "Speed table, rpm"))

    def test_nulltype_radix_is_no_radix(self):
        self.assertEqual(diff_exports.diff_aois(
            [{"aois": [{"name": "A", "local_tags": [{"name": "x", "radix": "NullType"}]}]}],
            [{"aois": [{"name": "A", "local_tags": [{"name": "x"}]}]}])["changed"], [])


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


class QuotedNamesAndComments(unittest.TestCase):
    """// , (* and ; inside an SCL "quoted name" are part of the name, not a comment or an end: the declarations
    after such a name must still be read (round 2 review). One scanner reads comments, strings and names."""

    def setUp(self):
        self.pr = pp.parse_file(os.path.join(FIX, "v1", "Filler_Codes.scl"), pp.Ctx([]))

    def test_udt_members_after_a_quoted_name_with_comment_marks(self):
        udt = next(d for d in self.pr["data_types"] if d["name"] == "UDT_FillStep")
        self.assertEqual([(m["name"], m["data_type"]) for m in udt["members"]],
                         [('"//- section: targets"', "Bool"), ("a", "Int"), ("b", "Int"), ('"Step (1); main"', "Int"),
                          ("limits", "Array[1..2] of Int")])
        self.assertEqual(udt["members"][-1].get("description"), "high")

    def test_constants_after_a_quoted_name_with_comment_marks(self):
        fb = next(r for r in self.pr["routines"] if r["name"] == "FB_Filler")
        const = next(s["members"] for s in fb["interface"] if s["section"] == "VAR_CONSTANT")
        self.assertEqual([m["name"] for m in const], ['"//- error codes"', "ERR_A", "ERR_B", '"(* not a comment"', "ERR_C"])
        self.assertEqual(const[-1].get("description"), "after a name that looks like a comment")
        self.assertEqual(self.pr.get("warnings", []), [])

    def test_changes_after_quoted_names_are_reported(self):
        rc, d = diff_json("Filler_Codes.scl")
        self.assertEqual(rc, 1)
        ch = {x["name"]: x for x in d["data_types"]["changed"]}
        self.assertEqual([(m["name"], m["old"], m["new"]) for m in ch["UDT_FillStep"]["members"]], [("a", "Int", "DInt")])
        self.assertEqual(d["routines"]["changed"][0]["interface"],
                         [{"name": "ERR_C", "old": "VAR_CONSTANT Word", "new": "VAR_CONSTANT DWord"}])
        decl = json.dumps(d.get("declarations"))
        self.assertIn("16#8011", decl)

    def test_scanner(self):
        self.assertEqual(pp.mask_code('"//a" : W; // c'), '"//a" : W;     ')
        self.assertEqual(pp.mask_code("x := 'a//b'; (* \"q *) y"), "x := '    ';          y")
        self.assertFalse(pp.decl_open('"a;(" : Int := [1,\n 2];'))
        self.assertTrue(pp.decl_open('"a;" : Array[1..2] of Int := [1, // ]; "\n'))


class UnclosedInitialValue(unittest.TestCase):
    def test_member_kept_and_warned(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "Hostile.st")
            with open(p, "w") as f:
                f.write("TYPE ST_H :\nSTRUCT\n    Motor : BOOL := [[[[(096[[[[LSE;\n    Lamp : BOOL;\nEND_STRUCT\nEND_TYPE\n")
            pr = pp.parse_file(p, pp.Ctx([]))
        t = pr["data_types"][0]
        self.assertEqual([(m["name"], m["data_type"]) for m in t["members"]], [("Motor", "BOOL"), ("Lamp", "BOOL")])
        self.assertEqual(pr["warnings"], ["type ST_H Motor: declaration not closed by ';' before the end of its section; only its name and "
                                          "type are read"])

    def test_every_unclosed_declaration_is_kept_and_a_long_initial_value_is_read(self):
        import tempfile
        rows = ",\n".join("        (Month := %d, Day := %d)" % (i % 12 + 1, i) for i in range(300))
        text = ("PROGRAM P\nVAR\n    Halt : BOOL := FALSE\n    Speed : INT := 0\n    Gain : REAL;\nEND_VAR\n"
                "VAR\n    aTable : ARRAY[0..299] OF ST_Day := [\n%s];\n    Fwd : ARRAY [1..3] OF // counts\n"
                "        INT;\nEND_VAR\nEND_PROGRAM\n" % rows)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "Gaps.st")
            with open(p, "w") as f:
                f.write(text)
            pr = pp.parse_file(p, pp.Ctx([]))
        members = [m for s in pr["routines"][0]["interface"] for m in s["members"]]
        self.assertEqual([(m["name"], m["data_type"], bool(m.get("gap"))) for m in members],
                         [("Halt", "BOOL", True), ("Speed", "INT", True), ("Gain", "REAL", False),
                          ("aTable", "ARRAY[0..299] OF ST_Day", False), ("Fwd", "ARRAY [1..3] OF INT", False)])
        self.assertEqual(len(pr["warnings"]), 2)
        self.assertEqual([w.split(": ", 1)[1] for w in pr["warnings"]],
                         ["declaration not closed by ';' before the next declaration; only its name and type are read"] * 2)


if __name__ == "__main__":
    unittest.main()
