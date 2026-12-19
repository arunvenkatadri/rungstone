"""AVEVA InTouch DBDump CSV and System Platform Galaxy dump CSV: read as text into the shared tag, alarm and
script records, and used by the inventory, binding check, dependency map and tag migration.

The fixtures in fixtures/hmi/aveva/ were written for these tests by hand from the layouts in AVEVA's public
documentation; they are not exports from a real InTouch application or Galaxy.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HMI = os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts")
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
FIX = os.path.join(ROOT, "fixtures", "hmi", "aveva")
DBDUMP = os.path.join(FIX, "FillLine3_DBDump.csv")
GALAXY = os.path.join(FIX, "FillPlant_GalaxyDump.csv")
FILL_L5X = os.path.join(ROOT, "fixtures", "plc", "timers_hmi", "Fill_Station.L5X")
sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
import aveva  # noqa: E402


def text(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise AssertionError("%s failed: %s" % (os.path.basename(script), p.stderr[-2000:]))
    return p.stdout


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class InTouchDBDump(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = aveva.read(DBDUMP, text(DBDUMP))
        cls.tags = dict((t["name"], t) for t in cls.r["tags"])
        cls.alarms = dict((a["name"], a) for a in cls.r["alarms"])

    def test_detected(self):
        self.assertEqual(aveva.detect(text(DBDUMP)), "intouch-dbdump")
        self.assertEqual(self.r["mode"], "ask")
        self.assertEqual(self.r["sections"], {":IOAccess": 2, ":AlarmGroup": 2, ":MemoryDisc": 1, ":IODisc": 5,
                                              ":IOInt": 3, ":IOReal": 2, ":IOMsg": 1})

    def test_access_names(self):
        acc = dict((a["name"], a) for a in self.r["access_names"])
        self.assertEqual(acc["FILL_PLC"]["application"], "DASABCIP")
        self.assertEqual(acc["FILL_PLC"]["topic"], "FILL_PLC")
        self.assertEqual(acc["FILL_PLC"]["protocol"], "SuiteLink")
        self.assertEqual(sorted(acc), ["FILL_PLC", "UTIL_PLC"])

    def test_alarm_groups(self):
        g = dict((x["name"], x) for x in self.r["alarm_groups"])
        self.assertEqual(g["Utility"]["disabled"], ["Lo"])
        self.assertNotIn("disabled", g["FillLine"])
        self.assertEqual(g["FillLine"]["parent"], "$System")

    def test_io_tags_and_addresses(self):
        t = self.tags["TankFull"]
        self.assertEqual(t["plc_ref"], {"device": "FILL_PLC", "path": "Tank_Full", "topic": "FILL_PLC",
                                        "application": "DASABCIP"})
        self.assertEqual(t["access"], "read")
        self.assertEqual(t["data_type"], "I/O Discrete")
        self.assertEqual(self.tags["ResetCount"]["access"], "read/write")
        self.assertEqual(self.tags["FillTimePreset"]["plc_ref"]["path"], "Fill_Timer.PRE")
        self.assertEqual(self.tags["TankLevel"]["eng_units"], "%")
        self.assertEqual(self.tags["TankLevel"]["max_eu"], 100)
        self.assertEqual(self.tags["RecipeName"]["data_type"], "I/O Message")

    def test_item_use_tagname_across_a_continued_line(self):
        t = self.tags["Fill_Active"]
        self.assertEqual(t["plc_ref"]["path"], "Fill_Active")
        self.assertIn("ItemUseTagname", t["item_basis"])
        self.assertEqual(t["row"], 17)

    def test_memory_tag_takes_keyword_default(self):
        t = self.tags["ShiftActive"]
        self.assertNotIn("plc_ref", t)
        self.assertEqual(t["value_source"], "memory")
        self.assertEqual(t["alarm_group"], "FillLine")  # empty Group field, :Group=FillLine above it

    def test_reset_clears_defaults(self):
        doc = (":Group=Line1\n:MemoryDisc,Group,Comment\nA,,first\n:RESET\n:MemoryDisc,Group,Comment\nB,,second\n"
               "C,\"\",third\n")
        r = aveva.read("t.csv", doc)
        g = dict((t["name"], t.get("alarm_group")) for t in r["tags"])
        self.assertEqual(g, {"A": "Line1", "B": None, "C": None})

    def test_alarms(self):
        a = self.alarms
        self.assertEqual(sorted(a), sorted(["TankFull.Discrete", "AirLow.Discrete", "FillTimePreset.Hi", "TankLevel.LoLo",
                                            "TankLevel.Lo", "TankLevel.Hi", "TankLevel.HiHi", "TankLevel.ROC",
                                            "AirPressure.Lo", "AirPressure.MinorDev"]))
        self.assertEqual((a["TankLevel.LoLo"]["condition"], a["TankLevel.LoLo"]["setpoint"], a["TankLevel.LoLo"]["priority"]),
                         ("LoLo", 5, 50))
        self.assertEqual(a["TankLevel.Hi"]["deadband"], 1)
        self.assertEqual(a["TankFull.Discrete"]["condition"], "discrete: alarm when On")
        self.assertEqual(a["TankFull.Discrete"]["message"], "Fill tank high level - check XV-301 closes")
        self.assertEqual(a["TankFull.Discrete"]["plc_ref"]["path"], "Tank_Full")
        self.assertEqual(a["TankFull.Discrete"]["priority_scale"], "1 (most severe) to 999")
        self.assertEqual(a["AirPressure.Lo"]["group_disable"]["group"], "Utility")
        self.assertEqual(a["AirPressure.Lo"]["group_disable"]["status"], "experimental")
        self.assertNotIn("group_disable", a["AirPressure.MinorDev"])
        self.assertEqual(a["AirPressure.MinorDev"]["target"], 6)
        self.assertIn("rate of change", a["TankLevel.ROC"]["condition"])

    def test_undefined_access_name_is_a_gap(self):
        gaps = [g["what"] for g in self.r["gaps"]]
        self.assertEqual(len(gaps), 1)
        self.assertIn("access name AIR_PLC", gaps[0])

    def test_attributes_read_by_name_not_position(self):
        doc = (":IOAccess,Topic,Application\nPLC1,T1,DASABCIP\n"
               ":IODisc,ItemName,AccessName,ReadOnly,AlarmState,AlarmPri,Comment\n"
               "Valve,Valve_Open,PLC1,Yes,On,7,\"Valve open\"\n")
        r = aveva.read("t.csv", doc)
        t = r["tags"][0]
        self.assertEqual(t["plc_ref"], {"device": "PLC1", "path": "Valve_Open", "topic": "T1", "application": "DASABCIP"})
        self.assertEqual(r["alarms"][0]["priority"], 7)
        self.assertEqual(r["access_names"][0]["topic"], "T1")

    def test_unread_input_is_reported(self):
        doc = ("Orphan,1,2\n:IODisc,Comment\nA,one,extra\n:Something,X\nB,2\n:IODisc,ItemName,AccessName\nC,,P\n")
        r = aveva.read("t.csv", doc)
        whats = " | ".join(g["what"] for g in r["gaps"])
        self.assertIn("record before any keyword row", whats)
        self.assertIn("more values than its keyword row names", whats)
        self.assertIn(":Something is not one AVEVA documents", whats)
        self.assertIn("1 record(s) under :Something not read", whats)
        self.assertIn("I/O tag C has no item name", whats)


class GalaxyDump(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = aveva.read(GALAXY, text(GALAXY))
        cls.tags = dict((t["name"], t) for t in cls.r["tags"])
        cls.alarms = dict((a["name"], a) for a in cls.r["alarms"])

    def test_structure(self):
        self.assertEqual(aveva.detect(text(GALAXY)), "galaxy-dump")
        self.assertEqual(self.r["galaxy"], "FillPlant")
        self.assertEqual(self.r["templates"], {"$FillTank": 2, "$TransferPump": 1})
        objs = dict((o["name"], o) for o in self.r["objects"])
        self.assertEqual(objs["Pump3"]["container"], "FillTank3")
        self.assertEqual(objs["Pump3"]["wizard_choices"], {"Running.Priority": "400"})
        self.assertEqual(objs["FillTank4"]["io_device"], "FILL_DI.Fast")

    def test_io_references(self):
        self.assertEqual(self.tags["FillTank3.Level"]["plc_ref"], {"device": "FILL_DI", "scan_group": "Fast",
                                                                   "path": "Tank_Level"})
        self.assertEqual(self.tags["FillTank3.Level"]["access"], "read")
        self.assertEqual(self.tags["FillTank3.Preset"]["io"], "input and output")
        self.assertEqual(self.tags["FillTank3.Preset"]["plc_ref"]["path"], "Fill_Timer.PRE")
        self.assertEqual(self.tags["FillTank3.ValveCmd (output)"]["access"], "read/write")
        self.assertEqual(self.tags["Pump3.Speed"]["plc_ref"]["path"], "N7:10")
        self.assertNotIn("description", self.tags["FillTank3.Level"])  # ShortDesc describes the object, not the attribute
        self.assertEqual(self.r["galaxy_refs"][0]["reference"], "FillTank3.HighSwitch")
        self.assertFalse(any(t["object"] == "FillTank4" for t in self.r["tags"]))

    def test_auto_assignment_and_blobs_are_gaps(self):
        whats = [g["what"] for g in self.r["gaps"]]
        auto = [w for w in whats if "I/O auto assignment" in w]
        self.assertEqual(len(auto), 3)
        self.assertTrue(any("<IODevice>.FillTank4.Level.InputSource" in w for w in auto))
        for col in ("UDAs", "Extensions", "CmdData"):
            self.assertTrue(any(w.startswith("column %s holds an XML description" % col) for w in whats), col)
        self.assertTrue(any("locked in a template" in w for w in whats))

    def test_alarms(self):
        a = self.alarms
        self.assertEqual(sorted(a), ["FillTank3.HighSwitch", "FillTank3.Level.Hi", "FillTank3.Level.HiHi",
                                     "FillTank3.Level.LoLo", "FillTank4.HighSwitch", "FillTank4.Level.HiHi",
                                     "Pump3.Running"])  # FillTank3.Level.Lo has Alarmed=false
        hh = a["FillTank3.Level.HiHi"]
        self.assertEqual((hh["condition"], hh["setpoint"], hh["priority"]), ("HiHi", 95.0, 50))
        self.assertEqual(hh["message"], "Tank 3 level high high")
        self.assertEqual(hh["message_basis"], "from FillTank3.HiHiText")
        self.assertEqual(hh["plc_ref"]["path"], "Tank_Level")
        self.assertNotIn("message", a["FillTank3.Level.Hi"])
        self.assertIn("ShortDesc", a["FillTank3.Level.Hi"]["runtime_message"])
        st = a["Pump3.Running"]
        self.assertEqual((st["condition"], st["setpoint"], st["priority"]), ("state alarm when false", 0, 400))
        self.assertIn("not stated in the file", st["enabled"])
        self.assertEqual(a["FillTank3.HighSwitch"]["category"], "Process")

    def test_script_text_and_references(self):
        s = self.r["scripts"]
        self.assertEqual(len(s), 1)
        s = s[0]
        self.assertEqual((s["name"], s["trigger"], s["expression"]), ("FillTank3.AutoClose.ExecuteText", "OnTrue", "Me.Level"))
        self.assertEqual(s["text"].count("\n"), 4)
        self.assertIn('LogMessage("FillTank high: valve closed")', s["text"])
        self.assertEqual(s["writes"], ["FillTank3.ValveCmd"])
        self.assertEqual(s["reads"], ["FillTank3.HighSwitch", "FillTank3.Level", "FillTank3.Level.HiHi.Limit"])
        self.assertEqual(s["side_effects"], ["LogMessage"])

    def test_script_escapes(self):
        self.assertEqual(aveva.unescape_script(r"a = 1;\nb = \\n;"), "a = 1;\nb = \\n;")
        q = aveva.quickscript_summary('IF MyArea.Mode == 2 THEN Me.Out = 1; ENDIF;\nX.Y = "A.B";', "Obj")
        self.assertEqual(q["writes"], ["Obj.Out", "X.Y"])
        self.assertEqual(q["reads"], ["MyArea.Mode"])
        self.assertEqual(q["relative_refs"], ["MyArea.Mode"])
        self.assertIn("not by a full parser", q["reading"])

    def test_quickscript_comments_and_relative_references(self):
        q = aveva.quickscript_summary('{ a comment\nMe.Hidden = 1; }\n\' Me.AlsoHidden = 1;\n'
                                      'MyContainer.Inlet.Cmd = "{kept}";\nMyEngine.Flag = MyArea.Mode;',
                                      "Valve1", container="Tank1", area="Line3")
        self.assertEqual(q["writes"], ["MyEngine.Flag", "Tank1.Inlet.Cmd"])
        self.assertEqual(q["reads"], ["Line3.Mode"])
        self.assertEqual(q["relative_refs"], ["MyEngine.Flag"])

    def test_io_ref_forms(self):
        self.assertEqual(aveva.io_ref("PLC1.Fast.Program:Main.Tank.Level")[1]["path"], "Program:Main.Tank.Level")
        self.assertEqual(aveva.io_ref("‑‑‑Auto‑‑‑")[0], "auto")
        self.assertEqual(aveva.io_ref("Tank1.PV")[0], "galaxy")
        self.assertEqual(aveva.io_ref(""), (None, None))


class OtherCsvUntouched(unittest.TestCase):
    def test_other_csv_not_detected(self):
        for p in ("fixtures/hmi/wincc/HMITags.csv", "fixtures/hmi/wincc/DiscreteAlarms.csv",
                  "fixtures/hmi/alarms/alarm_history.csv", "fixtures/plc/timers_hmi/FTView_Fill_tags.csv"):
            with open(os.path.join(ROOT, p), encoding="utf-8-sig", errors="replace") as f:
                self.assertIsNone(aveva.detect(f.read()), p)


class CommandsOnAveva(unittest.TestCase):
    """The inventory, binding check, dependency map and tag migration run on both files, which stay unchanged."""

    @classmethod
    def setUpClass(cls):
        cls.before = {p: sha(p) for p in (DBDUMP, GALAXY)}
        cls.tmp = tempfile.mkdtemp(prefix="rungstone-aveva-")
        inv = os.path.join(cls.tmp, "inv.json")
        run(os.path.join(HMI, "parse_hmi.py"), DBDUMP, GALAXY, "-o", inv)
        cls.inv = load(inv)
        vb = os.path.join(cls.tmp, "v.json")
        run(os.path.join(HMI, "verify_bindings.py"), "--hmi", FIX, "--plc", FILL_L5X, "-o", vb, "--md",
            os.path.join(cls.tmp, "v.md"))
        cls.vb = load(vb)
        dm = os.path.join(cls.tmp, "d.json")
        run(os.path.join(PLC, "dependency_map.py"), "--plc", FILL_L5X, "--hmi", DBDUMP, GALAXY, "-o", dm)
        cls.dm = load(dm)
        cls.mig = os.path.join(cls.tmp, "mig")
        mj = os.path.join(cls.tmp, "mig.json")
        run(os.path.join(HMI, "migrate_tags.py"), "--hmi", FIX, "--to", "ignition-json", "--out", cls.mig, "-o", mj)
        cls.mig_report = load(mj)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_inputs_unchanged(self):
        self.assertEqual({p: sha(p) for p in (DBDUMP, GALAXY)}, self.before)

    def test_inventory(self):
        kinds = dict((os.path.basename(f["file"]), f["kind"]) for f in self.inv["files"])
        self.assertEqual(kinds, {"FillLine3_DBDump.csv": "intouch-dbdump", "FillPlant_GalaxyDump.csv": "galaxy-dump"})
        sm = self.inv["summary"]
        self.assertEqual((sm["tags"], sm["alarms"], sm["scripts"], sm["gaps"]), (19, 17, 1, 8))
        sc = self.inv["scripts"][0]
        self.assertNotIn("text", sc)
        self.assertEqual([r["path"] for r in sc["plc_writes"]], ["Fill_Valve"])
        self.assertEqual(sc["non_plc_or_unresolved"], ["FillTank3.Level.HiHi.Limit"])
        av = dict((os.path.basename(a["file"]), a) for a in self.inv["aveva"])
        self.assertEqual(len(av["FillLine3_DBDump.csv"]["access_names"]), 2)
        self.assertEqual(len(av["FillPlant_GalaxyDump.csv"]["objects"]), 3)
        refs = dict((r["norm"], r) for r in self.inv["refs"])
        self.assertEqual(refs["fill_valve"]["writers"], ["script FillPlant_GalaxyDump.csv:FillTank3.AutoClose.ExecuteText"])

    def test_binding_check_against_plc(self):
        res = self.vb["results"] if "results" in self.vb else self.vb["bindings"]
        status = {}
        for b in res:
            status.setdefault(b["where"], b["status"])
        self.assertEqual(status["tag TankFull"], "resolved")
        self.assertEqual(status["tag FillTank3.HighSwitch"], "resolved")
        self.assertEqual(status["tag Fill_Active"], "resolved")
        self.assertEqual(status["tag TankLevel"], "broken")
        self.assertEqual(status["alarm FillTank3.Level.HiHi"], "broken")
        self.assertEqual(status["tag ShiftActive"], "not_plc")
        types = set((c["type"], c["tag"]) for c in self.vb["conflicts"])
        self.assertIn(("competing_writers", "Fill_Valve"), types)
        self.assertIn(("label_mismatch", "Batch_Count.ACC"), types)
        self.assertIn(("broken_link", "Tank_Level"), types)

    def test_dependency_map(self):
        conf = self.dm["conflicts"]
        cw = [c for c in conf if c["type"] == "competing_writers" and c["tag"] == "Fill_Valve"]
        self.assertTrue(cw)
        self.assertTrue(any("AutoClose" in e for e in cw[0]["evidence"]))
        self.assertTrue(any(c["type"] == "broken_link" and c["tag"] == "Tank_Level" for c in conf))
        self.assertTrue(any("I/O auto assignment" in w for w in self.dm["warnings"]))
        self.assertTrue(any("access name AIR_PLC" in w for w in self.dm["warnings"]))

    def test_migration_keeps_alarm_direction(self):
        tags = load(os.path.join(self.mig, "DRAFT_tags_ignition.json"))
        modes = {}

        def walk(o):
            for t in o.get("tags", []):
                for a in t.get("alarms", []):
                    modes[a["name"]] = (a["mode"], a["setpointA"], a["priority"])
                walk(t)

        walk(tags)
        self.assertEqual(modes["TankLevel.LoLo"], ("BelowValue", 5.0, "Critical"))
        self.assertEqual(modes["TankLevel.Lo"], ("BelowValue", 15.0, "High"))
        self.assertEqual(modes["TankLevel.HiHi"], ("AboveValue", 95.0, "Critical"))
        self.assertEqual(modes["Pump3.Running"], ("Equality", 0.0, "High"))
        self.assertNotIn("TankLevel.ROC", modes)
        issues = set((r.get("alarm"), r.get("issue")) for r in self.mig_report["review"])
        self.assertIn(("TankLevel.ROC", "no direct equivalent"), issues)
        self.assertIn(("TankLevel.LoLo", "priority remap"), issues)

    def test_no_ai_command_line(self):
        p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone"), "deps", "--plc", FILL_L5X, "--hmi", DBDUMP, GALAXY,
                            "--json"], capture_output=True, text=True, cwd=ROOT, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)  # deps always exits 0 when it ran
        data = json.loads(p.stdout)
        self.assertTrue(any(c["type"] == "competing_writers" and c["tag"] == "Fill_Valve" for c in data["conflicts"]))


if __name__ == "__main__":
    unittest.main()
