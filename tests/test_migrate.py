"""CODESYS -> open IEC 61131-3 migration (migrate_codesys.py): output folder only, report, harness.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import csv
import hashlib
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
MIGRATE = os.path.join(SCRIPTS, "migrate_codesys.py")
SORTER = os.path.join(ROOT, "fixtures", "plc", "codesys_sorter", "Sorter_PLCopen.xml")
PALLETIZER = os.path.join(ROOT, "fixtures", "plc", "codesys_palletizer", "Palletizer_PLCopen.xml")
LAYER_SCENARIOS = os.path.join(ROOT, "fixtures", "plc", "codesys_palletizer", "tests", "scenarios_layercounter.json")
sys.path.insert(0, SCRIPTS)
import openplc_check  # noqa: E402


def run(*args, cwd=None):
    p = subprocess.run([sys.executable, "-I", MIGRATE] + list(args), capture_output=True, text=True, cwd=cwd, timeout=300)
    return p.returncode, p.stdout, p.stderr


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def tree(d):
    return sorted(os.path.relpath(os.path.join(b, f), d) for b, _, fs in os.walk(d) for f in fs)


class Migrated(object):
    """Run the migration once per fixture, on a copy of the fixture in a temp folder."""
    cache = {}

    @classmethod
    def get(cls, src, *extra):
        key = (src,) + extra
        if key not in cls.cache:
            tmp = tempfile.mkdtemp(prefix="rungstone-migrate-")
            srcdir = os.path.join(tmp, "src")
            os.makedirs(srcdir)
            copy = os.path.join(srcdir, os.path.basename(src))
            shutil.copy(src, copy)
            before = (sha(copy), tree(srcdir))
            out = os.path.join(tmp, "migrated")
            code, stdout, stderr = run(copy, "--out", out, *extra)
            assert code == 0, stdout + stderr
            cls.cache[key] = {"tmp": tmp, "src": copy, "srcdir": srcdir, "before": before, "out": out,
                              "stdout": json.loads(stdout), "res": json.loads(read(os.path.join(out, "migration.json"))),
                              "report": read(os.path.join(out, "PORTABILITY.md"))}
        return cls.cache[key]


def tearDownModule():
    for v in Migrated.cache.values():
        shutil.rmtree(v["tmp"], ignore_errors=True)


class OutputFolderTests(unittest.TestCase):
    def test_source_untouched_and_nothing_written_beside_it(self):
        for src in (SORTER, PALLETIZER):
            m = Migrated.get(src)
            self.assertEqual((sha(m["src"]), tree(m["srcdir"])), m["before"])
            self.assertEqual(m["res"]["sources"][0]["sha256"], m["before"][0])

    def test_refuses_existing_non_empty_folder(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "keep.txt"), "w") as f:
                f.write("x")
            code, out, err = run(SORTER, "--out", d)
            self.assertNotEqual(code, 0)
            self.assertIn("not empty", out + err)
            self.assertEqual(os.listdir(d), ["keep.txt"])

    def test_refuses_output_folder_holding_the_source(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "Sorter.xml")
            shutil.copy(SORTER, src)
            code, out, err = run(src, "--out", d)
            self.assertNotEqual(code, 0)
            self.assertEqual(os.listdir(d), ["Sorter.xml"])

    def test_refuses_other_formats(self):
        with tempfile.TemporaryDirectory() as d:
            code, out, err = run(os.path.join(ROOT, "fixtures", "plc", "estop", "Conveyor_Cell.L5X"),
                                 "--out", os.path.join(d, "o"))
            self.assertNotEqual(code, 0)
            self.assertIn("PLCopen", out + err)
            self.assertFalse(os.path.exists(os.path.join(d, "o", "st")))

    def test_layout(self):
        files = tree(Migrated.get(SORTER)["out"])
        for f in ("st/Sorter_PLCopen.st", "plcopen/plc.xml", "PORTABILITY.md", "migration.json", "mapping.csv",
                  "4diac/FB_JamCheck.fbt", "4diac/FB_JamCheck_App.fbt",
                  "harness/FB_JamCheck/scenarios.json", "harness/FB_JamCheck/mapping.csv",
                  "harness/FB_JamCheck/FB_JamCheck_migrated.st", "harness/FB_JamCheck/compare_starter.json",
                  "harness/FB_JamCheck/FB_JamCheck_Tests_cfunit.st", "harness/FB_JamCheck/FB_JamCheck_tests_openplc.st"):
            self.assertIn(f, files)


class CleanProjectTests(unittest.TestCase):
    """The sorter uses OOP, S=/R=, bit access, qualified globals, enums, PERSISTENT: all mechanical."""

    def setUp(self):
        self.m = Migrated.get(SORTER)
        self.st = read(os.path.join(self.m["out"], "st", "Sorter_PLCopen.st"))

    def test_no_manual_work_and_openplc_check_clean(self):
        self.assertEqual(self.m["res"]["todo_markers"], 0)
        self.assertEqual(self.m["res"]["counts"]["manual"], 0)
        res = openplc_check.check(self.st)
        self.assertEqual(res["errors"], [], res["errors"])

    def test_codesys_constructs_gone(self):
        code = "\n".join(re.sub(r"\(\*.*?\*\)", "", l) for l in self.st.splitlines())
        for pat in (r"\bEXTENDS\b", r"\bSUPER\s*\^", r"\bTHIS\s*\^", r"\bMETHOD\b", r"\bPROPERTY\b", r"\s[SR]=",
                    r"\{", r"//", r"GVL_IO\.", r"E_SortState\.", r"(?<![\w.#%])[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\.\d+\b(?!\.\d)", r"\bABSTRACT\b"):
            self.assertIsNone(re.search(pat, code), pat)

    def test_rewrites(self):
        st = self.st
        self.assertIn("IF bEnable AND rtPart.Q AND bTall THEN bDivert := TRUE; END_IF;", st)
        self.assertIn("IF tHold.Q OR NOT bEnable THEN bDivert := FALSE; END_IF;", st)
        self.assertIn("(* was SUPER^(): body of FB_Actuator inlined *)", st)
        self.assertIn("fbDiv.ClearCount_Execute := TRUE;", st)
        self.assertIn("IsBusy := bBusy;", st)
        self.assertIn("E_SortState#Running", st)
        self.assertIn("TYPE\n  E_SortState : (Stopped, Running, Clearing);", st)
        self.assertIn("IF bBeltMotor THEN wStatus := wStatus OR WORD#16#1; ELSE wStatus := wStatus AND NOT WORD#16#1; END_IF;", st)
        self.assertIn("bJamLamp := ((wStatus AND WORD#16#2) <> WORD#0);", st)
        self.assertIn("(* stop button is wired normally closed *)", st)
        self.assertIn("iMaxOnBelt : INT := 4;", st)
        self.assertRegex(st, r"VAR_GLOBAL RETAIN\n    udiTall : UDINT;")
        self.assertIn("bStartPB AT %IX0.0 : BOOL;", st)
        self.assertIn("    VAR_EXTERNAL\n    bBeltMotor : BOOL;".replace("    VAR", "  VAR"), st)
        self.assertIn("PROGRAM Inst_PLC_PRG WITH MainTask : PLC_PRG;", st)
        self.assertIn("CONFIGURATION Config0\n", st)
        self.assertNotIn("FUNCTION_BLOCK FB_Actuator", st)  # abstract base folded in

    def test_mapping(self):
        with open(os.path.join(self.m["out"], "mapping.csv"), newline="", encoding="utf-8") as f:
            rows = {r["old_symbol"]: r for r in csv.DictReader(f)}
        self.assertEqual(rows["GVL_IO.bStartPB"]["new_symbol"], "bStartPB")
        self.assertEqual(rows["GVL_IO.bStartPB"]["new_address"], "%IX0.0")
        self.assertEqual(rows["GVL_Count.udiTall"]["new_symbol"], "udiTall")

    def test_questions(self):
        qs = " ".join(q["question"] for q in self.m["res"]["questions"])
        self.assertIn("PERSISTENT", qs)
        self.assertIn("I/O map", qs)
        self.assertIn("next call", qs)  # method timing
        self.assertIn("last call", qs)  # property timing
        self.assertIn("## Questions for the engineer", self.m["report"])

    def test_plcopen_xml(self):
        xml = read(os.path.join(self.m["out"], "plcopen", "plc.xml"))
        self.assertIn('<pou name="FB_Diverter" pouType="functionBlock">', xml)
        self.assertIn("DRAFT FOR ENGINEER REVIEW", xml)

    def test_4diac(self):
        fd = self.m["res"]["fourdiac"]
        self.assertEqual([x["fb"] for x in fd], ["FB_JamCheck"])
        self.assertEqual(fd[0]["check_errors"], 0)

    def test_harness(self):
        h = {x["fb"]: x for x in self.m["res"]["harness"]}
        self.assertEqual(h["FB_JamCheck"]["compare"], {"match": 2, "differs": 0, "not run": 0})
        self.assertEqual(h["FB_JamCheck"]["tests_basis"], "original")
        # the original FB_Diverter uses SUPER^, which the simulator doesn't run: tests come from the migrated block
        self.assertEqual(h["FB_Diverter"]["compare"]["not run"], 2)
        self.assertEqual(h["FB_Diverter"]["tests_basis"], "migrated")
        cf = read(os.path.join(self.m["out"], "harness", "FB_Diverter", "FB_Diverter_Tests_cfunit.st"))
        self.assertIn("against the ORIGINAL block", cf)
        self.assertIn("uut.bEnable := TRUE;", cf)  # inherited input is driven
        sc = json.loads(read(os.path.join(self.m["out"], "harness", "FB_JamCheck", "scenarios.json")))
        self.assertEqual(sc["scenarios"][0]["initial"]["iMaxOnBelt"], 4)  # declared initial value
        for fb in ("FB_JamCheck", "FB_Diverter"):
            t = read(os.path.join(self.m["out"], "harness", fb, "%s_tests_openplc.st" % fb))
            self.assertEqual(openplc_check.check(t)["errors"], [], fb)
            self.assertIn("FUNCTION_BLOCK %s" % fb, t)

    def test_stdout_summary(self):
        s = self.m["stdout"]
        self.assertEqual(s["label"], "simulated, not hardware-tested")
        self.assertEqual(s["openplc_check"], 0)


class HardProjectTests(unittest.TestCase):
    """The palletizer has motion, file access, dynamic memory, interfaces, a union, CFC, tasks and safety."""

    def setUp(self):
        self.m = Migrated.get(PALLETIZER, "--scenarios", "FB_LayerCounter=" + LAYER_SCENARIOS)
        self.st = read(os.path.join(self.m["out"], "st", "Palletizer_PLCopen.st"))
        self.items = self.m["res"]["items"]

    def item(self, text):
        hits = [i for i in self.items if text in i["construct"]]
        self.assertTrue(hits, text)
        return hits[0]

    def test_safety_not_migrated(self):
        self.assertNotIn("SF_EmergencyStop", self.st)
        self.assertNotIn("PROGRAM PRG_SafetyMonitor", self.st)
        self.assertIn("(* PRG_SafetyMonitor is safety logic: not migrated. *)", self.st)
        self.assertEqual(self.item("Safety logic")["status"], "not_migrated")
        self.assertIn("Safety logic: not migrated", self.m["report"])

    def test_every_construct_reported(self):
        expect = {
            "qualified_only": "translated", "Enumeration with explicit values": "check", "LTIME": "check",
            "UNION U_StatusWord": "manual", "Util.BLINK": "check", "Inheritance (EXTENDS)": "translated",
            "Interfaces (IMPLEMENTS)": "translated", "Methods": "check", "Properties (Get)": "check",
            "S= / R=": "translated", "Bit access on integers": "translated",
            "enable_dynamic_creation": "check", "Block that needs manual work: FB_CycleLogger": "manual",
            "Block that needs manual work: FB_PickAxis": "manual", "Variable of interface type": "manual",
            "CFC body": "manual", "PERSISTENT": "check", "Direct I/O addresses": "check",
            "Task runs a program that is not in the export": "manual", "Several tasks": "check",
        }
        for construct, status in expect.items():
            self.assertEqual(self.item(construct)["status"], status, construct)
        for i in self.items:
            self.assertIn(i["status"], ("translated", "check", "manual", "not_migrated"))
            if i["status"] in ("check", "manual", "not_migrated"):
                self.assertTrue(i["question"], i["construct"])

    def test_every_todo_is_explained(self):
        ids = set(re.findall(r"TODO\((M\d+)\)", self.st))
        self.assertTrue(ids)
        known = {i["id"]: i for i in self.items}
        for t in ids:
            self.assertIn(t, known)
            self.assertIn("| %s |" % t, self.m["report"])
            self.assertIn(known[t]["status"], ("manual", "check"))

    def test_stubs_keep_callers_compiling(self):
        pick = self.st.split("FUNCTION_BLOCK FB_PickAxis")[1].split("END_FUNCTION_BLOCK")[0]
        self.assertIn("IsFaulted : BOOL;", pick)
        self.assertIn("Reset_Execute : BOOL;", pick)
        self.assertNotIn("MC_Power;", pick.split("(*")[0])
        self.assertIn("fbAxisZ(bEnable := bAutoMode, lrTargetPos := stActive.lrLayerHeight * iLayer);", self.st)
        self.assertEqual(openplc_check.check(self.st)["errors"], [])

    def test_union_and_interfaces_left_for_the_engineer(self):
        self.assertIn("TODO(%s): interface reference itfStations" % self.item("Variable of interface type")["id"], self.st)
        q = self.item("Variable of interface type")["question"]
        self.assertIn("itfStations[0] -> fbInfeed", q)
        self.assertIn("itfStations[1] -> fbAxisZ", q)
        self.assertIn("U_StatusWord overlays wRaw, abBytes", self.item("UNION U_StatusWord")["question"])

    def test_compat_block_and_tasks(self):
        self.assertIn("FUNCTION_BLOCK Compat_BLINK", self.st)
        self.assertIn("fbBlink : Compat_BLINK;", self.st)
        self.assertIn("TASK MainTask(INTERVAL := T#10ms, PRIORITY := 1);", self.st)
        self.assertIn("TASK EtherCAT_Task(INTERVAL := T#2ms, PRIORITY := 0);", self.st)
        self.assertIn("ltSettle : TIME;", self.st)

    def test_harness_with_engineer_scenarios(self):
        h = {x["fb"]: x for x in self.m["res"]["harness"]}
        self.assertEqual(h["FB_LayerCounter"]["compare"], {"match": 3, "differs": 0, "not run": 0})
        self.assertEqual(h["FB_LayerCounter"]["scenarios"], "engineer's (scenarios_layercounter.json)")
        self.assertEqual([t["id"] for t in h["FB_LayerCounter"]["tests"]], ["S1", "S2", "S3"])
        self.assertEqual(h["FB_PickAxis"]["status"], "skipped")
        cmp = json.loads(read(os.path.join(self.m["out"], "harness", "FB_LayerCounter", "compare_starter.json")))
        self.assertEqual(cmp["label"], "simulated, not hardware-tested")

    def test_report_wording(self):
        r = self.m["report"]
        self.assertIn("simulated, not hardware-tested", r)
        self.assertIn("does not show the blocks behave the same", r)
        self.assertIn("Not a quote", r)
        for bad in ("verified", "certified", "validated", "guaranteed", "is equivalent", "safe to"):
            self.assertNotIn(bad, r.lower())


if __name__ == "__main__":
    unittest.main()
