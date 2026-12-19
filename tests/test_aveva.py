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
        gaps = [g["what"] for g in self.r["gaps"] if "access name" in g["what"]]
        self.assertEqual(len(gaps), 1)
        self.assertIn("access name AIR_PLC", gaps[0])
        other = [g["what"] for g in self.r["gaps"] if "access name" not in g["what"]]
        self.assertEqual(len(other), 1)
        self.assertIn("documented attributes Rungstone does not use", other[0])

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
                                     "FillTank3.Level.Lo", "FillTank3.Level.LoLo", "FillTank4.HighSwitch",
                                     "FillTank4.Level.HiHi", "Pump3.Running"])
        self.assertTrue(a["FillTank3.Level.Lo"]["disabled"])  # Alarmed=false: kept, and marked disabled
        self.assertEqual(a["FillTank3.Level.Lo"]["disabled_basis"], "Level.Lo.Alarmed is false")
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
        self.assertEqual((sm["tags"], sm["alarms"], sm["scripts"], sm["gaps"]), (19, 18, 1, 9))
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

        enabled = {}

        def walk(o):
            for t in o.get("tags", []):
                for a in t.get("alarms", []):
                    modes[a["name"]] = (a["mode"], a["setpointA"], a["priority"])
                    enabled[a["name"]] = a.get("enabled", True)
                walk(t)

        walk(tags)
        self.assertEqual(modes["TankLevel.LoLo"], ("BelowValue", 5.0, "Critical"))
        self.assertEqual(modes["TankLevel.Lo"], ("BelowValue", 15.0, "High"))
        self.assertEqual(modes["TankLevel.HiHi"], ("AboveValue", 95.0, "Critical"))
        self.assertEqual(modes["Pump3.Running"], ("Equality", 0.0, "High"))
        self.assertNotIn("TankLevel.ROC", modes)
        issues = set(issues_of(self.mig_report))
        self.assertIn(("TankLevel.ROC", "no direct equivalent"), issues)
        self.assertIn(("TankLevel.LoLo", "priority remap"), issues)
        self.assertIs(enabled["FillTank3.Level.Lo"], False)  # Alarmed=false: written disabled
        self.assertIs(enabled["Pump3.Running"], False)  # Alarmed not in the file: possibly disabled
        self.assertIs(enabled["TankLevel.Lo"], True)
        self.assertIn(("AirPressure.Lo", "disabled or possibly disabled"), issues)

    def test_no_ai_command_line(self):
        p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone"), "deps", "--plc", FILL_L5X, "--hmi", DBDUMP, GALAXY,
                            "--json"], capture_output=True, text=True, cwd=ROOT, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)  # deps always exits 0 when it ran
        data = json.loads(p.stdout)
        self.assertTrue(any(c["type"] == "competing_writers" and c["tag"] == "Fill_Valve" for c in data["conflicts"]))


def migrate(doc, to, tmp, name="in.csv", encoding="utf-8"):
    src = os.path.join(tmp, name)
    with open(src, "w", encoding=encoding, newline="") as f:
        f.write(doc)
    out = os.path.join(tmp, "out-" + to)
    rep = os.path.join(tmp, "rep-%s.json" % to)
    run(os.path.join(HMI, "migrate_tags.py"), "--hmi", src, "--to", to, "--out", out, "-o", rep)
    return out, load(rep)


def read_csv_rows(p, delim):
    import csv
    with open(p, encoding="utf-8", newline="") as f:
        return [r for r in csv.reader(f, delimiter=delim) if r and not r[0].startswith(";")]


REVIEW_DOC = (":IOAccess,Application,Topic\r\nP1,DASABCIP,T1\r\n"
              ":AlarmGroup,Group,LoAlarmDisable\r\nG1,$System,1\r\n"
              ":IODisc,Group,AccessName,ItemName,AlarmState,AlarmPri,DSCAlarmDisable,Comment\r\n"
              "DoorOpen,$System,P1,Door,On,10,1,Door open\r\n"
              "PumpRun,$System,P1,Run,Off,20,0,Pump running\r\n"
              ":IOReal,Group,AccessName,ItemName,LoLoAlarmState,LoLoAlarmValue,LoLoAlarmPri,LoAlarmState,LoAlarmValue,"
              "LoAlarmPri,LoAlarmDisable,MinorDevAlarmState,MinorDevAlarmValue,DevTarget,HiAlarmState,HiAlarmValue,"
              "HiAlarmPri,HiAlarmDisable\r\n"
              "Press,$System,P1,PT1,Yes,0,5,Yes,4.5,100,1,Yes,10,6,No,,,\r\n"
              "Temp,G1,P1,TT1,No,,,Yes,2,300,0,No,,,Yes,90,200,2\r\n")


class ReviewFixes(unittest.TestCase):
    """One test per finding of the PR #32 review; each failed on the reviewed head (d9990c2)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rungstone-aveva-review-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # M1: disabled alarms are never migrated as live alarms
    def test_disabled_alarms_written_disabled_in_ignition(self):
        out, rep = migrate(REVIEW_DOC, "ignition-json", self.tmp)
        alarms = {}

        def walk(o):
            for t in o.get("tags", []):
                for a in t.get("alarms", []):
                    alarms[a["name"]] = a
                walk(t)

        walk(load(os.path.join(out, "DRAFT_tags_ignition.json")))
        self.assertIs(alarms["DoorOpen.Discrete"]["enabled"], False)
        self.assertIs(alarms["Press.Lo"]["enabled"], False)
        self.assertIs(alarms["Temp.Lo"]["enabled"], False)  # its group's Lo flag (experimental)
        self.assertIs(alarms["Temp.Hi"]["enabled"], False)  # HiAlarmDisable=2 is not a documented value
        self.assertNotIn("enabled", alarms["PumpRun.Discrete"])
        issues = set((r.get("alarm"), r["issue"]) for r in rep["review"])
        for n in ("DoorOpen.Discrete", "Press.Lo", "Temp.Lo", "Temp.Hi"):
            self.assertIn((n, "disabled or possibly disabled"), issues)

    def test_disabled_alarms_not_written_to_csv_targets(self):
        for to, fn, delim in (("wincc-csv", "DRAFT_Alarms.csv", ";"), ("factorytalk-csv", "DRAFT_alarms_factorytalk.csv", ",")):
            out, rep = migrate(REVIEW_DOC, to, self.tmp)
            names = [r[1] if to == "wincc-csv" else r[0] for r in read_csv_rows(os.path.join(out, fn), delim)[1:]]
            for n in ("DoorOpen.Discrete", "Press.Lo", "Temp.Lo", "Temp.Hi"):
                self.assertNotIn(n, names, to)
            self.assertIn("PumpRun.Discrete", names, to)

    # M2: direction, deviation and rate of change on every target
    def test_direction_and_no_equivalent_on_every_target(self):
        out, rep = migrate(REVIEW_DOC, "wincc-csv", self.tmp)
        rows = dict((r[1], r) for r in read_csv_rows(os.path.join(out, "DRAFT_Alarms.csv"), ";")[1:])
        self.assertNotIn("Press.MinorDev", rows)
        self.assertIn("below the limit", rows["Press.LoLo"][7])
        self.assertIn(("Press.MinorDev", "no direct equivalent"), set((r.get("alarm"), r["issue"]) for r in rep["review"]))
        out, rep = migrate(REVIEW_DOC, "factorytalk-csv", self.tmp)
        rows = dict((r[0], r) for r in read_csv_rows(os.path.join(out, "DRAFT_alarms_factorytalk.csv"), ",")[1:])
        self.assertNotIn("Press.MinorDev", rows)
        self.assertEqual(rows["Press.LoLo"][2], "LoLo (alarm when below 0)")
        self.assertIn(("Press.MinorDev", "no direct equivalent"), set((r.get("alarm"), r["issue"]) for r in rep["review"]))

    # M3: a setpoint of 0 is written as 0
    def test_zero_setpoint_kept(self):
        out, _ = migrate(REVIEW_DOC, "wincc-csv", self.tmp)
        rows = dict((r[1], r) for r in read_csv_rows(os.path.join(out, "DRAFT_Alarms.csv"), ";")[1:])
        self.assertEqual(rows["PumpRun.Discrete"][5], "0")
        self.assertEqual(rows["Press.LoLo"][5], "0")
        out, _ = migrate(REVIEW_DOC, "factorytalk-csv", self.tmp)
        rows = dict((r[0], r) for r in read_csv_rows(os.path.join(out, "DRAFT_alarms_factorytalk.csv"), ",")[1:])
        self.assertEqual(rows["PumpRun.Discrete"][3], "0")
        self.assertEqual(rows["Press.LoLo"][3], "0")

    # M4: documented Galaxy alarm fields are read, unknown columns are named
    def test_galaxy_limit_feature_deadbands_and_alarm_source(self):
        doc = (":TEMPLATE=$T\n:Tagname,PV.InputSource,PV.LimitAlarmed,PV.Hi.Alarmed,PV.Hi.Limit,PV.Hi.Priority,"
               "PV.LimitAlarm.ValueDeadband,PV.LimitAlarm.TimeDeadband,Sw.Alarmed,Sw.ActiveAlarmState,Sw.AlarmSourceAttr,"
               "Sw.BooleanAlarm.TimeDeadband,Bit.InputSource,Sw2.Alarmed,Sw2.AlarmSourceAttr,Sw3.Alarmed,"
               "Sw3.AlarmSourceAttr,PV.EngUnits\n"
               "O1,D.S.PV,false,true,90,100,5,2,true,true,me.Bit,3,D.S.AlarmBit,true,D.S.Other,true,Elsewhere.X,%\n")
        r = aveva.read("g.csv", doc)
        a = dict((x["name"], x) for x in r["alarms"])
        hi = a["O1.PV.Hi"]
        self.assertTrue(hi["disabled"])
        self.assertEqual(hi["disabled_basis"], "PV.LimitAlarmed is false")
        self.assertEqual((hi["deadband"], hi["time_deadband_s"]), (5, 2))
        self.assertEqual(a["O1.Sw"]["plc_ref"]["path"], "AlarmBit")
        self.assertEqual(a["O1.Sw"]["time_deadband_s"], 3)
        self.assertEqual(a["O1.Sw2"]["plc_ref"]["path"], "Other")  # D is a DI object used in this file
        self.assertNotIn("plc_ref", a["O1.Sw3"])
        whats = " | ".join(g["what"] for g in r["gaps"])
        self.assertIn("AlarmSourceAttr Elsewhere.X", whats)
        self.assertIn("column(s) not read", whats)
        self.assertIn("PV.EngUnits", whats)

    # M5: .Output.Dest is read as an output
    def test_output_dot_dest(self):
        r = aveva.read("g.csv", ":TEMPLATE=$T\n:Tagname,Cmd.Output.Dest\nO1,D.S.CmdItem\n")
        t = r["tags"][0]
        self.assertEqual((t["name"], t["io"], t["plc_ref"]["path"]), ("O1.Cmd (output)", "output", "CmdItem"))
        self.assertIn("Output.Dest", t["column_basis"])

    # M6: cp1252 files are read whatever their length; UTF-16 without a BOM is recognised
    def test_encodings(self):
        base = ":IODisc,ItemName,AccessName,Comment\r\nFuelltank,F1,P,F\u00fclltank %s\r\n"
        for pad in ("", "x"):
            p = os.path.join(self.tmp, "cp%s.csv" % pad)
            with open(p, "wb") as f:
                f.write((base % pad).encode("cp1252"))
            inv = json.loads(run(os.path.join(HMI, "parse_hmi.py"), p))
            self.assertEqual(inv["summary"]["tags"], 1, pad)
            self.assertTrue(inv["tags"][0]["description"].startswith("F\u00fclltank"))
            self.assertTrue(any("cp1252" in json.dumps(g) for g in inv["gaps"]))
        p = os.path.join(self.tmp, "be.csv")
        with open(p, "wb") as f:
            f.write((base % "").encode("utf-16-be"))
        self.assertEqual(json.loads(run(os.path.join(HMI, "parse_hmi.py"), p))["summary"]["tags"], 1)

    # M7: unknown attribute names and values are reported
    def test_unknown_attributes_and_values(self):
        r = aveva.read("t.csv", ":IOReal,ItemName,AccessName,LoAlarmZustand,LoAlarmValue\nA,I,P,Yes,3\n"
                                ":IODisc,ItemName,AccessName,AlarmState\nD1,I2,P,Bogus\n"
                                ":IOInt,ItemName,AccessName,HiAlarmState,HiAlarmValue\nN1,I3,P,Maybe,4\n"
                                ":IOAccess,Application,DDEProtocol\nP,X,Telnet\n")
        whats = " | ".join(g["what"] for g in r["gaps"])
        self.assertIn("LoAlarmZustand", whats)
        self.assertIn("AlarmState of D1 is 'Bogus'", whats)
        self.assertIn("HiAlarmState of N1 is 'Maybe'", whats)
        self.assertIn("DDEProtocol of P is 'Telnet'", whats)

    # m1: duplicate tag names link each alarm to its own row
    def test_duplicates(self):
        r = aveva.read("t.csv", ":IOReal,ItemName,AccessName,LoAlarmState,LoAlarmValue\nT1,I1,P,Yes,1\nT1,I2,P,Yes,2\n")
        paths = [(a["setpoint"], a["plc_ref"]["path"]) for a in r["alarms"]]
        self.assertEqual(paths, [(1, "I1"), (2, "I2")])
        self.assertTrue(any("defined again" in g["what"] for g in r["gaps"]))

    # m2: a :Tagname line alone is not a Galaxy dump
    def test_tagname_alone_not_detected(self):
        self.assertIsNone(aveva.detect(":Tagname,Type,Address\nA,B,C\n"))

    # m3: AVEVA's documented defaults for empty fields, said in the output
    def test_documented_defaults(self):
        r = aveva.read("t.csv", ":IOReal,ItemName,AccessName,LoAlarmState,LoAlarmValue,LoAlarmPri\nT,I,P,Yes,,\n"
                                ":IODisc,ItemName,AccessName,AlarmState,AlarmPri\nD,I,P,On,\n")
        lo, d = r["alarms"]
        self.assertEqual((lo["setpoint"], lo["priority"]), (0, 1))
        self.assertIn("limit: empty, AVEVA default 0 applied", lo["defaults_applied"])
        self.assertEqual(d["priority"], 1)
        self.assertIn("priority: empty, AVEVA default 1 applied", d["defaults_applied"])

    # m4: no alarm message is invented from the tag comment
    def test_no_comment_fallback(self):
        r = aveva.read("t.csv", ":IODisc,ItemName,AccessName,AlarmState,Comment\nD,I,P,On,Tag comment\n")
        self.assertNotIn("message", r["alarms"][0])

    # m5 and m6: the fallback message and a missing output are stated honestly
    def test_galaxy_message_and_output_notes(self):
        r = aveva.read("g.csv", ":TEMPLATE=$T\n:Tagname,ShortDesc,PV.InputSource,PV.Hi.Alarmed,PV.Hi.Limit\n"
                                "O1,Tank one,D.S.PV,true,9\n")
        self.assertIn("267698", r["alarms"][0]["runtime_message"])
        self.assertIn("266783", r["alarms"][0]["runtime_message"])
        self.assertIn("not known", r["tags"][0]["output"])

    # m7: tag-level disables and quoted blanks
    def test_tag_level_disable_and_quoted_blank(self):
        r = aveva.read("t.csv", ":Group=Line1\n:IOReal,Group,ItemName,AccessName,LoAlarmState,LoAlarmValue,"
                                "LoAlarmDisable\nA,,I,P,Yes,1,1\nB,\"\",I,P,Yes,1,0\n")
        a = dict((x["tag"], x) for x in r["alarms"])
        self.assertTrue(a["A"]["disabled"])
        self.assertNotIn("disabled", a["B"])
        g = dict((t["name"], t.get("alarm_group")) for t in r["tags"])
        self.assertEqual(g, {"A": "Line1", "B": None})

    # m8: a value that looks like a trailing comment is reported
    def test_trailing_semicolon_value(self):
        r = aveva.read("t.csv", ":MemoryDisc,Comment\nA,; note\n")
        self.assertTrue(any("starts with ';'" in g["what"] for g in r["gaps"]))


DEFAULTS_DOC = (":IOAccess,Application,Topic\r\nP1,DASABCIP,T1\r\n"
                ":IOReal,Group,AccessName,ItemName,HiAlarmState,HiAlarmValue,HiAlarmPri,LoAlarmState,LoAlarmValue,"
                "LoAlarmPri,AlarmComment\r\n"
                "Press,$System,P1,PT1,On,,,On,2,,Low pressure\r\n")
GALAXY_DOC = (":TEMPLATE=$Tank\r\n:Tagname,Sw.InputSource,Sw.Alarmed,Sw.Category,Lvl.InputSource,Lvl.Hi.Alarmed,"
              "Lvl.Hi.Limit,Lvl.LimitAlarmed\r\nO1,D.S.Sw,true,Process,D.S.Lvl,true,9,true\r\n")


def issues_of(rep):
    """{(alarm or tag name, issue): item}; grouped items (alarms / tags lists) give one key per name."""
    out = {}
    for r in rep["review"]:
        for n in r.get("alarms") or r.get("tags") or [r.get("alarm") or r.get("tag")]:
            out[(n, r["issue"])] = r
    return out


def written_alarms(out, to):
    """Alarm names in a migration draft."""
    if to == "ignition-json":
        found = []

        def walk(o):
            for a in o.get("alarms", []):
                found.append(a)
            for c in o.get("tags", []):
                walk(c)
        walk(load(os.path.join(out, "DRAFT_tags_ignition.json")))
        return dict((a["name"], a) for a in found)
    if to == "wincc-csv":
        return dict((r[1], r) for r in read_csv_rows(os.path.join(out, "DRAFT_Alarms.csv"), ";")[1:])
    return dict((r[0], r) for r in read_csv_rows(os.path.join(out, "DRAFT_alarms_factorytalk.csv"), ",")[1:])


TARGETS = ("ignition-json", "wincc-csv", "factorytalk-csv")


class ReviewFixes2(unittest.TestCase):
    """Second review of PR #32: a value the source does not state is never written as if it were stated.
    Each test failed on 1d32228."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rungstone-aveva-review2-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # N1: a limit filled from AVEVA's default is not written; a defaulted priority is named in a high review item
    def test_defaulted_limit_and_priority(self):
        for to in TARGETS:
            out, rep = migrate(DEFAULTS_DOC, to, self.tmp)
            alarms = written_alarms(out, to)
            self.assertNotIn("Press.Hi", alarms, to)
            self.assertIn("Press.Lo", alarms, to)
            iss = issues_of(rep)
            self.assertEqual(iss[("Press.Hi", "setpoint missing")]["risk"], "high", to)
            self.assertIn("AVEVA's documented default", iss[("Press.Hi", "setpoint missing")]["detail"])
            pr = iss[("Press.Lo", "priority assumed")]
            self.assertEqual(pr["risk"], "high", to)
            self.assertIn("default", pr["detail"])
            self.assertIn("is 1", pr["detail"])

    # N2: a state alarm whose state is not in the file is not written, on any target
    def test_galaxy_state_not_in_file_not_written(self):
        for to in TARGETS:
            out, rep = migrate(GALAXY_DOC, to, self.tmp, name="g.csv")
            alarms = written_alarms(out, to)
            self.assertNotIn("O1.Sw", alarms, to)
            self.assertEqual(issues_of(rep)[("O1.Sw", "condition not stated")]["risk"], "high", to)

    # N3: a missing priority is named in a high review item with the value written
    def test_missing_priority_reviewed(self):
        for to in TARGETS:
            out, rep = migrate(GALAXY_DOC, to, self.tmp, name="g.csv")
            self.assertIn("O1.Lvl.Hi", written_alarms(out, to), to)
            pr = issues_of(rep)[("O1.Lvl.Hi", "priority assumed")]
            self.assertEqual(pr["risk"], "high")
            self.assertIn("no priority in the source", pr["detail"])

    # same rule for the other assumed values: access, data type, alarm text
    def test_other_assumed_values(self):
        doc = "Name;PLC tag;Connection\nMystery;DB1.Thing;PLC_1\n"
        out, rep = migrate(doc, "ignition-json", self.tmp, name="w.csv")
        iss = issues_of(rep)
        self.assertEqual(iss[("Mystery", "access assumed")]["risk"], "high")
        self.assertEqual(iss[("Mystery", "data type assumed")]["risk"], "high")
        tag = load(os.path.join(out, "DRAFT_tags_ignition.json"))["tags"][0]
        self.assertTrue(tag.get("readOnly"))
        out, rep = migrate(GALAXY_DOC, "wincc-csv", self.tmp, name="g.csv")
        self.assertIn(("O1.Lvl.Hi", "alarm text assumed"), issues_of(rep))

    # n1: UTF-16 without a byte order mark whose text is mostly not Latin
    def test_utf16_cjk_without_bom(self):
        sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
        import textdecode
        for enc in ("utf-16-le", "utf-16-be"):
            data = ("\u6e29\u5ea6\u30bb\u30f3\u30b5\u30fc,\u5727\u529b\u8a08\n" * 20).encode(enc)
            text, used = textdecode.decode(data)
            self.assertTrue(text.startswith("\u6e29\u5ea6"), enc)
            self.assertIn("utf-16", used)
        text, used = textdecode.decode(b"\xef\xbb\xbfab\xffc")
        self.assertIn("replaced", used)

    # n2: every reader that uses the shared decoder warns when a file's encoding was guessed
    def test_not_utf8_warning_in_other_readers(self):
        p = os.path.join(self.tmp, "wincc_tags.csv")
        with open(p, "wb") as f:
            f.write("Name;PLC tag;Connection;Comment\nF\u00fclltank;DB1.Level;PLC_1;x\n".encode("cp1252"))
        inv = json.loads(run(os.path.join(HMI, "parse_hmi.py"), p))
        self.assertTrue(any("cp1252" in w and "guessed" in w for w in inv["warnings"]), inv["warnings"])
        st = os.path.join(self.tmp, "prog.st")
        with open(st, "wb") as f:
            f.write("PROGRAM Main\nVAR\n  F\u00fcll : BOOL;\nEND_VAR\nF\u00fcll := TRUE;\nEND_PROGRAM\n".encode("cp1252"))
        pj = json.loads(run(os.path.join(PLC, "parse_project.py"), st))
        self.assertTrue(any("guessed" in w for pr in pj["projects"] for w in pr.get("warnings", [])), pj)
        dm = json.loads(run(os.path.join(PLC, "dependency_map.py"), "--plc", FILL_L5X, "--hmi", p))
        self.assertTrue(any("guessed" in w for w in dm.get("warnings", [])))


WINCC = os.path.join(ROOT, "fixtures", "hmi", "wincc")
IGNITION = os.path.join(ROOT, "fixtures", "hmi", "ignition")
FT = os.path.join(ROOT, "fixtures", "hmi", "factorytalk")


def migrate_paths(paths, to, tmp):
    out = tempfile.mkdtemp(dir=tmp)
    rep = os.path.join(out, "rep.json")
    run(os.path.join(HMI, "migrate_tags.py"), "--hmi", *paths, "--to", to, "--out", os.path.join(out, "o"), "-o", rep)
    return os.path.join(out, "o"), load(rep)


class ReviewFixes3(unittest.TestCase):
    """Third review of PR #32: stated conditions and types are carried, unstated enables are never written enabled,
    and review items stay meaningful. Each test failed on d57e8ce."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rungstone-aveva-review3-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # R1: a WinCC discrete alarm states its condition by trigger tag and bit
    def test_wincc_discrete_alarms_carried(self):
        for to in ("wincc-csv", "factorytalk-csv"):
            out, rep = migrate_paths([WINCC], to, self.tmp)
            alarms = written_alarms(out, to)
            self.assertEqual(sorted(alarms), ["Tank1_LowLevel", "Tank2_LowLevel", "Valve1_Fault"], to)
            self.assertFalse([r for r in rep["review"] if r["issue"] == "condition not stated"], to)
        out, _ = migrate_paths([WINCC], "wincc-csv", self.tmp)
        self.assertEqual([r[5] for r in read_csv_rows(os.path.join(out, "DRAFT_Alarms.csv"), ";")[1:]], ["0", "1", "2"])
        out, _ = migrate_paths([WINCC], "factorytalk-csv", self.tmp)
        self.assertIn("bit 2", written_alarms(out, "factorytalk-csv")["Valve1_Fault"][2])
        doc = ("Name;PLC tag;Connection;DataType\nAlarm_Word_1;DB1.Alarms;PLC_1;Word\n")
        src = os.path.join(self.tmp, "w")
        os.makedirs(src, exist_ok=True)
        with open(os.path.join(src, "HMITags.csv"), "w") as f:
            f.write(doc)
        shutil.copy(os.path.join(WINCC, "DiscreteAlarms.csv"), src)
        out, _ = migrate_paths([src], "ignition-json", self.tmp)
        al = written_alarms(out, "ignition-json")["Valve1_Fault"]
        self.assertEqual((al["mode"], al["bitPosition"]), ("Bit", 2))
        self.assertNotIn("setpointA", al)

    # R2: the documented InTouch tag types are mapped
    def test_intouch_types_mapped(self):
        out, rep = migrate_paths([DBDUMP], "ignition-json", self.tmp)
        types = dict((t["name"], (t["type"], t["type_basis"])) for t in rep["tags"])
        self.assertEqual(types["TankFull"], ("Boolean", "declared"))
        self.assertEqual(types["TankLevel"], ("Float4", "declared"))
        self.assertEqual(types["RecipeName"], ("String", "declared"))
        self.assertFalse([r for r in rep["review"] if r["issue"] == "data type assumed"])

    # R3: a Galaxy limit alarm whose LimitAlarmed is not in the dump is never written enabled
    def test_galaxy_limit_alarmed_not_in_dump(self):
        doc = (":TEMPLATE=$Tank\r\n:Tagname,Lvl.InputSource,Lvl.Hi.Alarmed,Lvl.Hi.Limit,Lvl.Hi.Priority\r\n"
               "O1,D.S.Lvl,true,9,500\r\n")
        a = aveva.read("g.csv", doc)["alarms"][0]
        self.assertIn("LimitAlarmed", a["enabled"])
        out, rep = migrate(doc, "ignition-json", self.tmp, name="g.csv")
        self.assertIs(written_alarms(out, "ignition-json")["O1.Lvl.Hi"]["enabled"], False)
        self.assertIn("LimitAlarmed", issues_of(rep)[("O1.Lvl.Hi", "disabled or possibly disabled")]["detail"])
        for to in ("wincc-csv", "factorytalk-csv"):
            out, rep = migrate(doc, to, self.tmp, name="g.csv")
            self.assertNotIn("O1.Lvl.Hi", written_alarms(out, to))
            self.assertEqual(issues_of(rep)[("O1.Lvl.Hi", "disabled or possibly disabled")]["risk"], "high")

    # r1: a deadband of 0 is no deadband; r2: one priority item per alarm, none for alarms not written
    def test_deadband_zero_and_priority_items(self):
        doc = (":IOReal,Group,AccessName,ItemName,HiAlarmState,HiAlarmValue,HiAlarmPri,LoAlarmState,LoAlarmValue,"
               "LoAlarmPri,AlarmValueDeadband,AlarmComment\r\nPress,$System,P1,PT1,On,,,On,2,,0,Low\r\n")
        _, rep = migrate(doc, "wincc-csv", self.tmp)
        self.assertNotIn(("Press.Lo", "not carried"), issues_of(rep))
        issues = list(issues_of(rep))
        self.assertEqual([i for i in issues if i[0] == "Press.Lo" and "priority" in i[1]], [("Press.Lo", "priority assumed")])
        self.assertFalse([i for i in issues if i[0] == "Press.Hi" and "priority" in i[1]])

    # r3: tag-level assumptions are one item per file, naming the tags
    def test_tag_items_grouped(self):
        _, rep = migrate_paths([WINCC], "wincc-csv", self.tmp)
        acc = [r for r in rep["review"] if r["issue"] == "access assumed"]
        self.assertEqual(len(acc), 1)
        self.assertEqual(len(acc[0]["tags"]), 5)

    # the stated acquisition cycle is carried; only tags without one get the placeholder
    def test_acquisition_cycle_carried(self):
        out, rep = migrate_paths([WINCC], "wincc-csv", self.tmp)
        rows = dict((r[0], r[7]) for r in read_csv_rows(os.path.join(out, "DRAFT_HMITags.csv"), ";")[1:])
        self.assertEqual(rows["Master_Run"], "500 ms")
        self.assertFalse([r for r in rep["review"] if r["issue"] == "value assumed"])

    # r4: encoding warnings belong to one run, and a file is one entry whatever path reaches it
    def test_encoding_registry_per_run(self):
        sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
        import textdecode
        p = os.path.join(self.tmp, "cp.csv")
        with open(p, "wb") as f:
            f.write("Füll;1\n".encode("cp1252"))
        textdecode.reset()
        textdecode.read_text(p)
        textdecode.read_text(os.path.relpath(p))
        self.assertEqual(len(textdecode.not_utf8_warnings()), 1)
        textdecode.reset()
        self.assertEqual(textdecode.not_utf8_warnings(), [])


# Review items on the ordinary, complete fixture exports, per source and target: the counts may only go down.
# Every item left is something the source does not state: DBDump, the rate-of-change and deviation alarms and the
# experimental group disable (high), grouped priority remaps, alarm texts and deadbands (medium); Galaxy, the tag
# types (a dump has none) and alarms whose Alarmed or LimitAlarmed is not in the dump (high); WinCC, the access of
# its tags (no read-only column), the bit numbering of discrete alarms carried to another platform, and in Ignition the discrete alarms whose trigger word is not in the tag file.
REVIEW_BUDGET = {
    ("dbdump", "ignition-json"): (6, 3), ("dbdump", "wincc-csv"): (7, 3), ("dbdump", "factorytalk-csv"): (6, 3),
    ("galaxy", "ignition-json"): (12, 10), ("galaxy", "wincc-csv"): (11, 10), ("galaxy", "factorytalk-csv"): (10, 10),
    ("wincc", "ignition-json"): (4, 4), ("wincc", "wincc-csv"): (1, 1), ("wincc", "factorytalk-csv"): (2, 1),
    ("ignition", "ignition-json"): (0, 0), ("ignition", "wincc-csv"): (1, 0), ("ignition", "factorytalk-csv"): (0, 0),
    ("factorytalk", "ignition-json"): (0, 0), ("factorytalk", "wincc-csv"): (0, 0), ("factorytalk", "factorytalk-csv"): (0, 0),
}
SOURCES = {"dbdump": [DBDUMP], "galaxy": [GALAXY], "wincc": [WINCC], "ignition": [IGNITION], "factorytalk": [FT]}


class ReviewItemBudget(unittest.TestCase):
    def test_counts_do_not_grow(self):
        tmp = tempfile.mkdtemp(prefix="rungstone-budget-")
        try:
            got = {}
            for (src, to), budget in sorted(REVIEW_BUDGET.items()):
                _, rep = migrate_paths(SOURCES[src], to, tmp)
                n = (len(rep["review"]), sum(1 for r in rep["review"] if r.get("risk") == "high"))
                got[(src, to)] = n
            over = dict((k, (v, REVIEW_BUDGET[k])) for k, v in got.items()
                        if REVIEW_BUDGET[k] is None or v[0] > REVIEW_BUDGET[k][0] or v[1] > REVIEW_BUDGET[k][1])
            self.assertEqual(over, {}, "review items (total, high) over budget: %r" % over)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def placed_alarms(out, to):
    """[(tag, alarm, enabled)] as written in a migration draft; a repeated alarm appears more than once."""
    if to == "ignition-json":
        found = []

        def walk(o, path):
            here = path + [o.get("name")] if o.get("name") else path
            for a in o.get("alarms", []):
                found.append(("/".join(here), a["name"], a.get("enabled", True)))
            for c in o.get("tags", []):
                walk(c, here)
        walk(load(os.path.join(out, "DRAFT_tags_ignition.json")), [])
        return found
    if to == "wincc-csv":
        return [(r[4], r[1], True) for r in read_csv_rows(os.path.join(out, "DRAFT_Alarms.csv"), ";")[1:]]
    return [(r[1], r[0], True) for r in read_csv_rows(os.path.join(out, "DRAFT_alarms_factorytalk.csv"), ",")[1:]]


# two InTouch tags reading one PLC item, each with its own alarm; DoorShown's alarm is disabled in the source
SHARED_ADDRESS = (":IOAccess,Application,Topic\r\nP1,DASABCIP,T1\r\n"
                  ":IODisc,Group,AccessName,ItemName,AlarmState,AlarmPri,DSCAlarmDisable,Comment\r\n"
                  "DoorOpen,$System,P1,Door,On,10,0,Door open\r\n"
                  "DoorShown,$System,P1,Door,Off,20,1,Door indicator\r\n")


class AlarmTagMatching(unittest.TestCase):
    """Re-review of PR #36: tags reading one PLC address got each other's alarms (on main and at 380f8e8), which
    put live alarms on tags whose own alarms are disabled. Each test failed on 380f8e8."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rungstone-alarm-match-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_two_tags_one_address(self):
        d = tempfile.mkdtemp(dir=self.tmp)
        src = os.path.join(d, "door.csv")
        with open(src, "w", newline="") as f:
            f.write(SHARED_ADDRESS)
        for to in TARGETS:
            out, rep = migrate_paths([src], to, self.tmp)
            got = sorted(placed_alarms(out, to))
            if to == "ignition-json":
                self.assertEqual(got, [("DoorOpen", "DoorOpen.Discrete", True),
                                       ("DoorShown", "DoorShown.Discrete", False)], to)
            else:  # the CSV drafts have no enabled column: the disabled alarm is left out
                self.assertEqual([(t, a) for t, a, _ in got], [("DoorOpen", "DoorOpen.Discrete")], to)
            self.assertFalse([r for r in rep["review"] if r.get("issue") == "matched by address"], to)

    def test_aveva_fixture(self):
        want = {"ignition-json": 14, "wincc-csv": 7, "factorytalk-csv": 7}
        for to in TARGETS:
            out, rep = migrate_paths([FIX], to, self.tmp)
            got = placed_alarms(out, to)
            names = [a for _, a, _ in got]
            self.assertEqual(len(got), want[to], (to, got))
            self.assertEqual(len(names), len(set(names)), (to, names))
            for tag, alarm, enabled in got:
                # each alarm sits on the tag it names: InTouch TankLevel.Hi on TankLevel, Galaxy
                # FillTank3.Level.Lo on FillTank3.Level (written FillTank3_Level in Ignition)
                stem = tag.replace("_", ".").replace("/", ".")
                self.assertTrue(alarm.startswith(stem + ".") or alarm == stem, (to, tag, alarm))
            if to == "ignition-json":
                self.assertFalse([a for t, a, e in got if t == "FillTank3_Level" and e is not False], got)

    def test_address_fallback(self):
        d = tempfile.mkdtemp(dir=self.tmp)
        with open(os.path.join(d, "tags.csv"), "w", newline="") as f:
            f.write("Name,PLC tag,Data type\r\nTankLevel,[PLC1]Tank_Level,Real\r\n"
                    "PumpRun,[PLC1]Pump_Run,Bool\r\nPumpRunCopy,[PLC1]Pump_Run,Bool\r\n")
        with open(os.path.join(d, "alarms.csv"), "w", newline="") as f:
            f.write("Name,Alarm text,Trigger tag,Limit,Condition,Priority\r\n"
                    "LevelHi,Level high,[PLC1]Tank_Level,90,AboveValue,High\r\n"
                    "PumpOn,Pump on,[PLC1]Pump_Run,1,Equality,Low\r\n")
        for to in TARGETS:
            out, rep = migrate_paths([os.path.join(d, "tags.csv"), os.path.join(d, "alarms.csv")], to, self.tmp)
            got = placed_alarms(out, to)
            issues = issues_of(rep)
            # the only tag reading the alarm's address: matched, and the inference is a review item
            self.assertIn(("TankLevel", "LevelHi"), [(t, a) for t, a, _ in got], to)
            self.assertIn(("LevelHi", "matched by address"), issues, to)
            # two tags read the address: the alarm goes on neither, and the item says why
            self.assertFalse([t for t, a, _ in got if a == "PumpOn" and t in ("PumpRun", "PumpRunCopy")], (to, got))
            self.assertIn(("PumpOn", "not matched"), issues, to)


if __name__ == "__main__":
    unittest.main()
