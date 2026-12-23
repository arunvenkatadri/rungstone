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
EDGE = os.path.join(ROOT, "fixtures", "plc", "codesys_edge", "Edge_PLCopen.xml")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import openplc_check  # noqa: E402
import migrate_codesys  # noqa: E402
from _shared import safe_xml  # noqa: E402
import compile_openplc  # noqa: E402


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
        self.assertEqual(h["FB_JamCheck"]["compare"], {"match": 3, "differs": 0, "not run": 0})
        self.assertEqual(h["FB_JamCheck"]["tests_basis"], "original")
        # the original FB_Diverter uses SUPER^, which the simulator doesn't run: tests come from the migrated block
        self.assertEqual(h["FB_Diverter"]["compare"]["not run"], 3)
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
        self.assertIn("fbAxisZ(bEnable := bAutoMode, lrTargetPos := stActive.lrLayerHeight * INT_TO_LREAL(iLayer));", self.st)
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


class EdgeCaseTests(unittest.TestCase):
    """Regression cases from review: safety callers, pointers, FB arrays, keyword names, string lengths, method
    locals, method calls in IF, several tasks."""

    def setUp(self):
        self.m = Migrated.get(EDGE)
        self.st = read(os.path.join(self.m["out"], "st", "Edge_PLCopen.st"))
        self.items = self.m["res"]["items"]

    def item(self, text):
        hits = [i for i in self.items if text in i["construct"]]
        self.assertTrue(hits, text)
        return hits[0]

    def body(self, kind, name):
        return self.st.split("%s %s" % (kind, name))[1].split("END_%s" % kind)[0]

    def test_tasks_before_programs(self):
        res = self.st.split("RESOURCE Res0 ON PLC")[1]
        last_task = max(i for i, l in enumerate(res.splitlines()) if l.strip().startswith("TASK "))
        first_prog = min(i for i, l in enumerate(res.splitlines()) if l.strip().startswith("PROGRAM "))
        self.assertLess(last_task, first_prog)

    def test_caller_of_safety_fb_flagged(self):
        main = self.body("PROGRAM", "PRG_Main")
        self.assertNotIn("FB_SafetyGate;", main.split("(*")[0])
        it = self.item("Instance of safety logic")
        self.assertEqual(it["status"], "manual")
        self.assertIn("TODO(%s): uses fbGate, which was removed" % it["id"], main)
        pou = {p["name"]: p["result"] for p in self.m["res"]["pous"]}
        self.assertIn("TODO", pou["PRG_Main"])

    def test_pointer_and_fb_array_removed_and_reported(self):
        main = self.body("PROGRAM", "PRG_Main")
        for construct, var in (("Pointer or reference variable", "pVal"), ("Array of function block instances", "aTallies")):
            it = self.item(construct)
            self.assertEqual(it["status"], "manual")
            self.assertTrue(it["question"])
            self.assertIn("TODO(%s): uses %s, which was removed" % (it["id"], var), main)
            self.assertIn(construct, self.m["report"])
        self.assertNotIn("POINTER TO", main.split("(*")[0])

    def test_keyword_names_renamed_and_asked(self):
        self.assertIn("aT_v : INT;", self.st)
        self.assertIn("Step_v : INT := 1;", self.st)
        self.assertIn("aT_v := aT_v + Step_v;", self.st)
        self.assertIn("stLabel.Step_v := stLabel.Step_v + 1;", self.st)
        q = self.item("IEC keywords")["question"]
        self.assertIn("aT -> aT_v", q)
        self.assertIn("HMI", q)
        with open(os.path.join(self.m["out"], "mapping.csv"), newline="", encoding="utf-8") as f:
            rows = {r["old_symbol"]: r["new_symbol"] for r in csv.DictReader(f)}
        self.assertEqual(rows["FB_Tally.aT"], "FB_Tally.aT_v")
        self.assertEqual(rows["ST_Label.Step"], "ST_Label.Step_v")
        with open(os.path.join(self.m["out"], "harness", "FB_Tally", "mapping.csv"), newline="", encoding="utf-8") as f:
            self.assertTrue(f.read())

    def test_string_lengths_dropped(self):
        self.assertNotRegex(self.st, r"STRING\s*[\[(]")
        self.assertIn("sText : STRING;", self.st)
        self.assertIn("sMsg : STRING;", self.st)
        risks = {i["risk"] for i in self.items if "declared length" in i["construct"]}
        self.assertEqual(risks, {"low", "high"})  # sMsg was 200 long, more than MatIEC holds

    def test_method_locals_reset_and_calls(self):
        fb = self.body("FUNCTION_BLOCK", "FB_Tally")
        self.assertIn("Bump_iTmp := 1; (* fresh on every call", fb)
        self.assertIn("Bump_Result := 0; (* fresh on every call", fb)
        self.assertIn("Bump_n := 0;", fb)
        main = self.body("PROGRAM", "PRG_Main")
        self.assertIn("IF bGo THEN fbTally.Bump_n := 2; fbTally.Bump_Execute := TRUE; END_IF;", main)
        it = self.item("Method return value used in an expression")
        self.assertIn("TODO(%s)" % it["id"], main)
        self.assertTrue(self.item("Method locals")["question"])

    def test_todo_only_bodies_stay_valid(self):
        self.assertIn("TODO_Pending : BOOL;", self.body("PROGRAM", "PRG_Main"))
        for l in self.st.splitlines():
            if "(* TODO(M" in l and not l.strip().startswith("(*"):
                self.assertRegex(l.strip(), r"^(IF FALSE THEN |ELSIF FALSE THEN |WHILE FALSE DO |FOR \w+ := 1 TO 0 DO |)"
                                            r"TODO_Pending := TRUE;|^UNTIL TRUE", l)

    def ctrl(self):
        it = self.item("Control structure around code that needs manual work")
        self.assertEqual((it["status"], it["risk"]), ("manual", "high"))
        self.assertTrue(it["question"])
        return it["id"]

    def test_if_header_using_removed_variable_keeps_structure(self):
        main = self.body("PROGRAM", "PRG_Main")
        cid = self.ctrl()
        self.assertRegex(main, r"IF FALSE THEN TODO_Pending := TRUE; \(\* TODO\(M\d+\): uses fbGate, which was removed\. "
                               r"CODESYS original: IF fbGate\.bGateOk THEN \*\) \(\* TODO\(%s\)" % cid)
        after = main.split("CODESYS original: IF fbGate.bGateOk THEN")[1]
        self.assertRegex(after, r"^[^\n]*\n\s*iVal := 1;\n\s*ELSIF bGo THEN\n\s*iVal := 2;\n\s*END_IF;")

    def test_elsif_header_using_removed_variable_keeps_structure(self):
        main = self.body("PROGRAM", "PRG_Main")
        self.ctrl()
        self.assertIn("ELSIF FALSE THEN TODO_Pending := TRUE; (* TODO(", main)
        after = main.split("CODESYS original: ELSIF fbGate.bGateOk THEN")[1]
        self.assertRegex(after, r"^[^\n]*\n\s*iVal := 4;\n\s*ELSE\n\s*iVal := 5;\n\s*END_IF;")

    def test_case_while_for_repeat_headers(self):
        main = self.body("PROGRAM", "PRG_Main")
        self.assertIn("WHILE FALSE DO TODO_Pending := TRUE;", main)
        self.assertIn("FOR iRes := 1 TO 0 DO TODO_Pending := TRUE;", main)
        self.assertIn("UNTIL TRUE (* TODO(", main)
        case = main.split("CODESYS original: CASE pVal^ OF")[1].split("WHILE FALSE")[0]
        code = [l for l in case.splitlines()[1:] if l.strip()]
        self.assertTrue(code and all(l.strip().startswith("(* TODO(") for l in code), case)  # whole CASE commented
        self.assertIn("END_CASE *)", case)

    def test_multiline_header_is_joined_and_disabled_whole(self):
        main = self.body("PROGRAM", "PRG_Main")
        self.assertRegex(main, r"IF FALSE THEN TODO_Pending := TRUE; \(\* TODO\(M\d+\): uses fbGate, which was removed\. "
                               r"CODESYS original: IF NOT bGo OR \( \* door check \* \) fbGate\.bGateOk THEN")
        after = main.split("fbGate.bGateOk THEN *)")[-1]
        self.assertRegex(after, r"^[^\n]*\n\s*iVal := 8;\n\s*ELSE\n\s*iVal := 9;\n\s*END_IF;")
        q = [i for i in self.items if i["construct"] == migrate_codesys.Migration.CTRL_CONSTRUCT
             and "`IF NOT bGo OR fbGate.bGateOk THEN` became `IF FALSE THEN`" in i["question"]]
        self.assertEqual(len(q), 1)
        self.assertIn("this branch no longer runs", q[0]["question"])
        self.assertIn("ELSIF/ELSE branches", q[0]["question"])
        self.assertIn("bGo is now ignored", q[0]["question"])

    def test_last_statement_sharing_line_with_end_if(self):
        main = self.body("PROGRAM", "PRG_Main")
        self.assertRegex(main, r"IF bGo THEN\n\s*TODO_Pending := TRUE; END_IF; \(\* TODO\(M\d+\): uses fbGate")

    def test_disabled_conditions_first_in_report(self):
        r = self.m["report"]
        self.assertLess(r.index("## Read first: conditions disabled in the draft"), r.index("## Summary"))
        top = r.split("## Read first")[1].split("## Summary")[0]
        for header in ("`IF fbGate.bGateOk THEN`", "`ELSIF fbGate.bGateOk THEN`", "`CASE pVal^ OF`",
                       "`IF NOT bGo OR fbGate.bGateOk THEN`"):
            self.assertIn(header, top)
        self.assertNotIn("iRes is now ignored", top)

    def test_openplc_check_empty_branch_and_statement_in_condition(self):
        bad1 = self.st.replace("IF bGo THEN\n  \tTODO_Pending := TRUE; END_IF;", "IF bGo THEN\n  END_IF;", 1)
        self.assertNotEqual(bad1, self.st)
        self.assertIn("empty_branch", [e["rule"] for e in openplc_check.check(bad1)["errors"]])
        bad2 = self.st.replace("IF FALSE THEN TODO_Pending := TRUE; (* TODO(M6): uses fbGate, which was removed. "
                               "CODESYS original: IF NOT bGo", "IF NOT bGo OR\n  TODO_Pending := TRUE; (* TODO(M6): x. "
                               "CODESYS original: IF NOT bGo", 1)
        self.assertNotEqual(bad2, self.st)
        self.assertIn("statement_in_condition", [e["rule"] for e in openplc_check.check(bad2)["errors"]])
        ok = openplc_check.check(self.st)["errors"]
        self.assertEqual(ok, [])
        fine = ("(* DRAFT *)\nPROGRAM PX\nVAR x : INT; END_VAR\n"
                "IF LIMIT(MN := 0, IN := x, MX := 5) > 2 THEN x := 0; END_IF;\nEND_PROGRAM\n")
        self.assertNotIn("statement_in_condition", [e["rule"] for e in openplc_check.check(fine)["errors"]])

    def test_lossy_conversion_asked(self):
        self.assertIn("rOut := rScale * DINT_TO_REAL(diTotal);", self.st)
        it = self.item("can lose precision")
        self.assertEqual(it["status"], "check")
        self.assertEqual(it["where"], ["PRG_Slow line 3: DINT_TO_REAL(diTotal)"])
        self.assertIn("16,777,216", it["question"])

    def test_pou_with_todos_is_not_reported_translated(self):
        pou = {p["name"]: p["result"] for p in self.m["res"]["pous"]}
        self.assertTrue(pou["PRG_Main"].startswith("needs manual work"), pou["PRG_Main"])
        self.assertEqual(pou["PRG_Slow"], "translated")

    def test_openplc_check_catches_unbalanced_structures(self):
        broken = self.st.replace("IF FALSE THEN TODO_Pending := TRUE;", "TODO_Pending := TRUE;", 1)
        rules = [e["rule"] for e in openplc_check.check(broken)["errors"]]
        self.assertIn("control_structure", rules)
        self.assertNotIn("control_structure", [e["rule"] for e in openplc_check.check(self.st)["errors"]])

    def test_report_lists_static_check_and_basis(self):
        r = self.m["report"]
        self.assertIn("## Static check of `st/Edge_PLCopen.st` (openplc_check)", r)
        self.assertIn("Compiling is not completeness", r)
        self.assertIn("Expected values from", r)
        self.assertNotIn("safe choice", r)
        self.assertEqual(openplc_check.check(self.st)["errors"], [])


class HarnessBasisTests(unittest.TestCase):
    def test_circular_basis_is_said(self):
        m = Migrated.get(SORTER)
        plain = read(os.path.join(m["out"], "harness", "FB_Diverter", "FB_Diverter_tests_openplc.st"))
        self.assertIn("circular", plain)
        self.assertIn("migrated block (circular on OpenPLC", m["report"])
        orig = read(os.path.join(m["out"], "harness", "FB_JamCheck", "FB_JamCheck_tests_openplc.st"))
        self.assertNotIn("circular", orig)
        self.assertIn("ORIGINAL CODESYS block", orig)

    def test_starter_scenarios_raise_the_jam(self):
        m = Migrated.get(SORTER)
        h = {x["fb"]: x for x in m["res"]["harness"]}
        self.assertNotIn("bJam", h["FB_JamCheck"].get("unexercised") or [])
        sc = json.loads(read(os.path.join(m["out"], "harness", "FB_JamCheck", "scenarios.json")))
        self.assertEqual([s["id"] for s in sc["scenarios"]], ["S1", "S2", "S3"])

    def test_unexercised_outputs_reported(self):
        m = Migrated.get(PALLETIZER, "--scenarios", "FB_LayerCounter=" + LAYER_SCENARIOS)
        h = {x["fb"]: x for x in m["res"]["harness"]}
        self.assertIn("IsFaulted", h["FB_Conveyor"]["unexercised"])
        self.assertTrue([i for i in m["res"]["items"] if i["construct"].startswith("Outputs the starter scenarios")])


class RefusalTests(unittest.TestCase):
    def crafted(self, d, old, new, name="Crafted.xml"):
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(read(SORTER).replace(old, new))
        return p

    def test_pou_name_path_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            src = self.crafted(d, 'pou name="FB_JamCheck"', 'pou name="../../evil"')
            out = os.path.join(d, "a", "b", "out")
            code, so, se = run(src, "--out", out)
            self.assertNotEqual(code, 0)
            self.assertIn("not IEC identifiers", so + se)
            self.assertFalse(os.path.exists(out))
            self.assertEqual(sorted(os.listdir(d)), ["Crafted.xml"])

    def test_name_option_path_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            code, so, se = run(SORTER, "--out", os.path.join(d, "o"), "--name", "../x")
            self.assertNotEqual(code, 0)
            self.assertEqual(os.listdir(d), [])

    def test_outp_guard(self):
        with tempfile.TemporaryDirectory() as d:
            for bad in ("..", "../x", "a/b", "", ".hidden/..", "x\\y"):
                with self.assertRaises((SystemExit, ValueError)):
                    migrate_codesys.outp(d, "harness", bad, "f.st")

    def test_crash_leaves_no_partial_output(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "Sorter.xml")
            shutil.copy(SORTER, src)
            out = os.path.join(d, "out")
            real = migrate_codesys.build_harness

            def boom(*a, **k):
                raise RuntimeError("simulated crash")
            migrate_codesys.build_harness = boom
            try:
                with self.assertRaises(RuntimeError):
                    migrate_codesys.migrate([src], out)
            finally:
                migrate_codesys.build_harness = real
            self.assertEqual(os.listdir(d), ["Sorter.xml"])

    def test_source_changed_during_run(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "Sorter.xml")
            shutil.copy(SORTER, src)
            out = os.path.join(d, "out")
            real = migrate_codesys.build_harness

            def touch(*a, **k):
                with open(src, "a", encoding="utf-8") as f:
                    f.write("\n")
                return real(*a, **k)
            migrate_codesys.build_harness = touch
            try:
                with self.assertRaises(SystemExit) as cm:
                    migrate_codesys.migrate([src], out)
            finally:
                migrate_codesys.build_harness = real
            self.assertIn("changed", str(cm.exception))
            self.assertEqual(os.listdir(d), ["Sorter.xml"])

    def test_dtd_after_200kb_refused(self):
        with tempfile.TemporaryDirectory() as d:
            text = read(SORTER)
            head, rest = text.split("\n", 1)
            evil = head + "\n<!-- " + "x" * 300000 + " -->\n<!DOCTYPE project [<!ENTITY e \"boom\">]>\n" + rest
            src = os.path.join(d, "Big.xml")
            with open(src, "w", encoding="utf-8") as f:
                f.write(evil)
            with self.assertRaises(safe_xml.UnsafeXMLError):
                safe_xml.parse_file(src)
            with self.assertRaises(safe_xml.UnsafeXMLError):
                safe_xml.fromstring(evil.encode("utf-8"))
            code, so, se = run(src, "--out", os.path.join(d, "o"))
            self.assertNotEqual(code, 0)
            self.assertNotIn("Traceback", se)
            self.assertIn("was refused and nothing was written", so + se)
            self.assertFalse(os.path.exists(os.path.join(d, "o")))


class MatiecCompileTests(unittest.TestCase):
    """Compile every migrated program and every OpenPLC test program with MatIEC (iec2c) and gcc, the way the
    OpenPLC runtime builds them. TODO_Pending keeps blocks with TODO markers compilable too. Skipped without the
    Docker image, unless RUNGSTONE_REQUIRE_MATIEC is set (CI's matiec job)."""

    def test_all_fixtures_compile(self):
        if not compile_openplc.image_available():
            if os.environ.get("RUNGSTONE_REQUIRE_MATIEC"):
                self.fail("RUNGSTONE_REQUIRE_MATIEC is set but the rungstone-matiec image is missing")
            self.skipTest("MatIEC Docker image not built (docker build -t rungstone-matiec tools/matiec)")
        files = []
        for src, extra in ((SORTER, ()), (PALLETIZER, ("--scenarios", "FB_LayerCounter=" + LAYER_SCENARIOS)), (EDGE, ())):
            m = Migrated.get(src, *extra)
            files.append(os.path.join(m["out"], "st", os.path.splitext(os.path.basename(src))[0] + ".st"))
            hd = os.path.join(m["out"], "harness")
            for fb in sorted(os.listdir(hd)):
                for f in sorted(os.listdir(os.path.join(hd, fb))):
                    if f.endswith("_tests_openplc.st"):
                        files.append(os.path.join(hd, fb, f))
        self.assertGreaterEqual(len(files), 8)
        for f in files:
            r = compile_openplc.compile_st(f)
            self.assertTrue(r["iec2c_ok"], (f, r["log"]))
            self.assertTrue(r["gcc_ok"], (f, r["log"]))


if __name__ == "__main__":
    unittest.main()
