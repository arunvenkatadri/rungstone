"""Crashes and hangs reported from generated and unexpected inputs, each written as a failing test before its fix:
blocks that are never ended (the reader's time doubled with each), a changed STL title beside a changed statement
(review_change, change_report), a table that is not an HMI export (parse_hmi, verify_bindings, migrate_tags), and a
.rungstone folder with no project.json in it (retarget, state.py, the workbench)."""

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
HMI = os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts")
sys.path.insert(0, PLC)

import dependency_map as dm  # noqa: E402
import parse_project as pp  # noqa: E402
import st_reader  # noqa: E402
from _shared import state  # noqa: E402

OPENINGS = {"IF": "IF a THEN", "CASE": "CASE a OF 1:", "FOR": "FOR i := 1 TO 2 DO", "WHILE": "WHILE a DO",
            "REPEAT": "REPEAT", "__TRY": "__TRY"}


def run(script, *args, **kw):
    r = subprocess.run([sys.executable, script] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=120, **kw)
    return r.returncode, r.stdout, r.stderr


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p


class UnendedBlocks(TempCase):
    def program(self, body):
        return dm.load_projects([self.write("p.st", "PROGRAM P\nVAR y : INT; END_VAR\n%sEND_PROGRAM\n" % body)], [])[0]

    def test_time_does_not_double_with_each_block(self):
        for word, opening in sorted(OPENINGS.items()):
            with self.subTest(word):
                start = time.process_time()
                known, unknown, _ = st_reader.read_statements((opening + "\ny := 16#FF;\n") * 400)
                self.assertLess(time.process_time() - start, 5)
                self.assertEqual((known, unknown), (0, 400))   # each counted once

    def test_blocks_that_fail_for_another_reason(self):
        # every block is ended, and none can be read: __CATCH takes a name
        text = "y := 2;\n"
        for _ in range(60):
            text = "__TRY\n%s__CATCH(1)\ny := 1;\n__ENDTRY\n" % text
        start = time.process_time()
        known, unknown, _ = st_reader.read_statements(text)
        self.assertLess(time.process_time() - start, 5)
        self.assertLess(known + unknown, 400)

    def test_time_for_repeat_with_no_until(self):
        for n in (400, 3000):
            start = time.process_time()
            known, unknown, _ = st_reader.read_statements("REPEAT\ny := 1;\nEND_REPEAT;\n" * n)
            self.assertLess(time.process_time() - start, 3, n)
        pr = self.program("y := 1;\n" * 40 + "REPEAT\ny := 1;\nEND_REPEAT;\n")
        self.assertIn("REPEAT with no UNTIL at line 43", pr["not_read"][0]["reason"])

    def test_time_for_blocks_ended_in_the_wrong_order(self):
        for text in ("IF a THEN\nFOR i := 1 TO 2 DO\ny := 1;\nEND_IF;\nEND_FOR;\n", "WHILE a DO\nREPEAT\ny := 1;\nEND_WHILE;\n"
                     "UNTIL a END_REPEAT;\n", "CASE a OF 1:\nIF a THEN\ny := 1;\nEND_CASE;\n"):
            start = time.process_time()
            st_reader.read_statements(text * 1000)
            self.assertLess(time.process_time() - start, 5, text)

    def test_the_block_named(self):
        """The block without its end is named; where an inner one of the same kind is ended, that is said."""
        for text, want in (("IF a THEN\nFOR i := 1 TO 2 DO\nIF b THEN\ny := 1;\nEND_FOR;\nEND_IF;\n", [("IF", 2)]),
                           ("IF a THEN\nIF b THEN\ny := 1;\nEND_IF;\n", [("IF", 0)])):
            self.assertEqual(st_reader.unended_in(text), want)
        long = "y := y + 1;\n" * 40
        said = self.program(long + "IF a THEN\nIF b THEN\ny := 1;\nEND_IF;\n")["not_read"][0]["reason"]
        self.assertIn("IF at line 43", said)
        self.assertIn("The missing end may be that of a block of the same kind inside it", said)
        said = self.program(long + "IF a THEN\ny := 1;\n" + long)["not_read"][0]["reason"]
        self.assertNotIn("inside it", said)
        self.assertIn("skipped up to its first ';'", said)

    def test_the_reported_program(self):
        pr = self.program("__TRY\ny := 16#FF;\n" * 20)
        items = {x["item"]: x["reason"] for x in pr["not_read"]}
        self.assertIn("could not read 20 of its 20 statements", items["P"])
        self.assertIn("20 block(s) in this body are never ended (__TRY at line 3, __TRY at line 5,",
                      items["P unended blocks"])
        self.assertIn("and 15 more", items["P unended blocks"])

    def test_one_unended_block_in_a_long_body_is_said(self):
        lines = "y := y + 1;\n" * 20
        pr = self.program(lines + "IF y > 1 THEN\ny := 3;\n" + lines)
        self.assertEqual([x["item"] for x in pr["not_read"]], ["P unended blocks"])
        self.assertIn("IF at line 23", pr["not_read"][0]["reason"])
        self.assertEqual(pp.coverage([pr])["status"], "partial")   # the rest of the body is still analysed
        self.assertIn("lines", pr["routines"][0])

    def test_line_of_an_unended_block_in_a_body_with_no_declarations(self):
        p = self.write("q.scl", 'FUNCTION_BLOCK "F"\nTITLE = x\n\n' + '"y" := 1;\n' * 12 + "IF x THEN\n" + '"y" := 1;\n' * 12 +
                       "END_FUNCTION_BLOCK\n")
        pr = dm.load_projects([p], [])[0]
        self.assertIn("IF at line 16", pr["not_read"][0]["reason"])

    def test_ended_blocks_are_not_reported(self):
        body = ("IF a THEN y := 1; ELSIF b THEN y := 2; ELSE y := 3; END_IF;\nCASE y OF 1: y := 2; 2, 3: y := 4; ELSE y := 0; "
                "END_CASE\nFOR i := 1 TO 3 DO WHILE a DO REPEAT y := 1; UNTIL a END_REPEAT; END_WHILE; END_FOR;\n"
                "__TRY y := 1; __CATCH(e) y := 2; __FINALLY y := 3; __ENDTRY\nst.If := st.For;\n")
        self.assertEqual(st_reader.unended_in(body), [])
        self.assertEqual(st_reader.read_statements(body)[1], 0)
        self.assertNotIn("not_read", self.program(body * 5))

    def test_counts_match_the_statements_written(self):
        # random nested code that is all ended: every statement and block counted once, none unread
        rnd = random.Random(7)

        def block(depth):
            out, n = [], 0
            for _ in range(rnd.randint(1, 3)):
                kind = rnd.choice(sorted(OPENINGS)) if depth and rnd.random() < .6 else None
                if kind is None:
                    out.append("y := %d;" % rnd.randint(0, 9))
                    n += 1
                    continue
                inner, m = block(depth - 1)
                end = {"REPEAT": "UNTIL a END_REPEAT;"}.get(kind, st_reader.BLOCK_ENDS[kind] + ";")
                out.append("%s\n%s\n%s" % (OPENINGS[kind], inner, end))
                n += m + 1
            return "\n".join(out), n
        for _ in range(300):
            text, n = block(4)
            self.assertEqual(st_reader.read_statements(text), (n, 0, []), text)


STL = """FUNCTION_BLOCK "Unit"
VERSION : 0.1
VAR
  a : BOOL;
  b : BOOL;
END_VAR
BEGIN
NETWORK
TITLE = %s
      A #b;
      %s #a;
      = #b;
END_FUNCTION_BLOCK
"""


class StlTitleAndStatement(TempCase):
    def test_a_changed_title_beside_a_changed_statement(self):
        old = self.write("old/Unit.awl", STL % ("Fill valve", "A"))
        new = self.write("new/Unit.awl", STL % ("Fill valve open", "AN"))
        for script in ("review_change.py", "change_report.py"):
            with self.subTest(script):
                code, out, err = run(os.path.join(PLC, script), old, new)
                self.assertNotIn("Traceback", err)
                asked = [q for q in json.loads(out)["questions"] if "none of Rungstone's rules raised" in json.dumps(q)]
                self.assertEqual(len(asked), 1)
                self.assertIn("AN #a", json.dumps(asked[0]))


HISTORIAN = "Timestamp,TIC_101_SP,TIC_101_PV\n2026-01-01 00:00:00,50,49.8\n2026-01-01 00:00:01,50,49.9\n"
TAGS = "Name,Address,Data type\nLevel,DB1.DBD0,Real\n"


class NotAnHmiExport(TempCase):
    def commands(self, *hmi):
        out = os.path.join(self.tmp, "out")
        return [("parse_hmi.py",) + hmi, ("verify_bindings.py", "--hmi") + hmi,
                ("migrate_tags.py", "--to", "ignition-json", "--out", out, "--hmi") + hmi]

    def test_a_historian_export_alone(self):
        p = self.write("trend.csv", HISTORIAN)
        for cmd in self.commands(p):
            with self.subTest(cmd[0]):
                code, out, err = run(os.path.join(HMI, cmd[0]), *cmd[1:])
                self.assertNotIn("Traceback", err)
                self.assertIn("nothing was read: no HMI/SCADA export among the input(s)", err)
                self.assertIn("not an HMI/SCADA export: its table has no tag name or address column (columns: "
                              "Timestamp, TIC_101_SP, TIC_101_PV); it looks like values recorded over time", err)
                self.assertEqual(code, 3)

    def test_beside_a_tag_list(self):
        a, b = self.write("d/trend.csv", HISTORIAN), self.write("d/tags.csv", TAGS)
        code, out, err = run(os.path.join(HMI, "parse_hmi.py"), a, b)
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual([t["name"] for t in res["tags"]], ["Level"])
        self.assertEqual({os.path.basename(f["file"]): f["kind"] for f in res["files"]},
                         {"trend.csv": "unknown", "tags.csv": "tags"})
        self.assertTrue(any("not an HMI/SCADA export" in w for w in res["warnings"]))

    def retarget(self, *hmi):
        mapping = os.path.join(ROOT, "fixtures", "hmi", "retarget", "mapping.csv")
        return ("retarget.py", "--mapping", mapping, "--no-queue", "--out", os.path.join(self.tmp, "out"), "--hmi") + hmi

    def test_nothing_to_read_in_every_command(self):
        """An empty folder and PLC exports: exit code 3 with the reason, and no file written as if converted."""
        os.makedirs(os.path.join(self.tmp, "empty"))
        inputs = [("empty", os.path.join(self.tmp, "empty"), "no file"),
                  ("st", self.write("p.st", "PROGRAM P\nEND_PROGRAM\n"), "p.st"),
                  ("l5x", os.path.join(ROOT, "fixtures", "plc", "estop", "Conveyor_Cell.L5X"), "PLC export")]
        for d in ("codesys_sorter", "twincat_gripper"):
            for dp, _, fs in os.walk(os.path.join(ROOT, "fixtures", "plc", d)):
                inputs += [(f, os.path.join(dp, f), "PLC export") for f in sorted(fs)
                           if f.lower().endswith((".xml", ".tcpou"))][:1]
        for name, p, text in inputs:
            for cmd in self.commands(p) + [self.retarget(p)]:
                with self.subTest(name, command=cmd[0]):
                    code, out, err = run(os.path.join(HMI, cmd[0]), *cmd[1:])
                    self.assertNotIn("Traceback", err)
                    self.assertIn("nothing was read", err)
                    self.assertIn(text, err)
                    self.assertEqual(code, 3)
                    self.assertFalse(os.path.exists(os.path.join(self.tmp, "out")))

    def test_report_file_when_nothing_was_read(self):
        """verify_bindings still writes the reports asked for, and they say that nothing was read."""
        o, md = os.path.join(self.tmp, "r.json"), os.path.join(self.tmp, "r.md")
        code, out, err = run(os.path.join(HMI, "verify_bindings.py"), "--hmi", self.write("trend.csv", HISTORIAN), "--simulate",
                             "-o", o, "--md", md)
        self.assertEqual(code, 3, err)
        with open(o, encoding="utf-8") as f:
            res = json.load(f)
        self.assertEqual(res["bindings"], [])
        self.assertIn("no HMI/SCADA export among the input(s)", res["nothing_read"])
        self.assertNotIn("simulation", res)
        with open(md, encoding="utf-8") as f:
            self.assertIn("Nothing was read", f.read())

    def test_a_row_with_no_name_and_no_address(self):
        p = self.write("tags.csv", TAGS + ",,Int\n")
        code, out, err = run(os.path.join(HMI, "parse_hmi.py"), p)
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual(len(res["tags"]), 1)
        self.assertTrue(any("1 row(s) with no tag name and no address were not read (row 3)" in w for w in res["warnings"]))


    def test_tags_with_no_name_in_other_formats(self):
        prop = '<Property name="OPCItemPath">[PLC]Level</Property>'
        for name, text in (("tags.xml", '<Tags><Tag type="OPC">%s</Tag><Tag name="Level" type="OPC">%s</Tag></Tags>' % (prop, prop)),
                           ("dump.csv", ':mode=ask\n:IODisc,Group,Comment,ItemName,AlarmState\n"",$System,"x","L1",On\n"Level",$System,"x","L2",On\n')):
            for cmd in self.commands(self.write(name, text)):
                with self.subTest(name, command=cmd[0]):
                    code, out, err = run(os.path.join(HMI, cmd[0]), *cmd[1:])
                    self.assertEqual(code, 0, err)
                    if cmd[0] == "parse_hmi.py":
                        res = json.loads(out)
                        self.assertEqual([t["name"] for t in res["tags"]], ["Level"])
                        self.assertTrue(any("1 tag(s) with no name were not read" in json.dumps(w)
                                            for w in res["warnings"] + res["gaps"]))


class StateFolderWithoutAProject(TempCase):
    def setUp(self):
        TempCase.setUp(self)
        self.d = os.path.join(self.tmp, ".rungstone")
        os.makedirs(self.d)

    def test_retarget(self):
        mapping = os.path.join(ROOT, "fixtures", "hmi", "retarget", "mapping.csv")
        done = 0
        for src in sorted(os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(ROOT, "fixtures", "hmi")) for f in fs):
            name = os.path.basename(src)
            if src == mapping:
                continue
            shutil.rmtree(self.d)
            os.makedirs(self.d)
            code, out, err = run(os.path.join(HMI, "retarget.py"), "--mapping", mapping, "--hmi", src, "--out",
                                 os.path.join(self.tmp, "out", name), "--state", self.tmp)
            self.assertNotIn("Traceback", err, name)
            if code == 3:      # not an HMI export
                continue
            if json.loads(out)["review_queue_ids"]:
                done += 1
                self.assertTrue(state.load(self.d, "project.json")["outputs"], name)
        self.assertGreater(done, 0)

    def test_every_call_that_adds_to_the_project(self):
        f = self.write("a.st", "PROGRAM P\nEND_PROGRAM\n")
        for call in (lambda: state.add_source(self.d, f), lambda: state.add_output(self.d, f),
                     lambda: state.set_selected(self.d, ["a.st"]), lambda: state.remove_source(self.d, "a.st")):
            shutil.rmtree(self.d)
            os.makedirs(self.d)
            call()
            self.assertIn("sources", state.load(self.d, "project.json"))

    def test_commands_at_the_same_time(self):
        """Many commands writing one state folder at once: none fails, nothing is lost, and the log chain holds."""
        files = [self.write("s%d.st" % i, "PROGRAM P\nEND_PROGRAM\n") for i in range(12)]
        script = os.path.join(PLC, "_shared", "state.py")
        jobs = [["source", f] for f in files] + [["queue", "add", "--risk", "low", "--location", "l%d" % i, "--issue", "x",
                                                 "--fix", "y"] for i in range(12)]
        ps = [subprocess.Popen([sys.executable, script, "--dir", self.tmp] + j, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True) for j in jobs]
        for p in ps:
            err = p.communicate(timeout=120)[1]
            self.assertEqual((p.returncode, err), (0, ""))
        self.assertEqual(len(state.load(self.d, "project.json")["sources"]), 12)
        self.assertEqual(sorted(i["id"] for i in state.queue(self.d)["items"]), sorted("R%d" % (i + 1) for i in range(12)))
        self.assertTrue(state.log_verify(self.d)["ok"])
        self.assertEqual([f for f in os.listdir(self.d) if f.endswith(".tmp")], [])

    def test_files_already_there_are_kept(self):
        state.save(self.d, "tagmap.json", {"schema": "rungstone/tagmap@1", "tags": {"x": {}}})
        state.add_output(self.d, self.write("a.st", "x"))
        self.assertEqual(state.load(self.d, "tagmap.json")["tags"], {"x": {}})

    def test_select_on_the_command_line(self):
        code, out, err = run(os.path.join(PLC, "_shared", "state.py"), "--dir", self.tmp, "select", "--all")
        self.assertEqual((code, json.loads(out or "null")), (0, {"selected": []}), err)


if __name__ == "__main__":
    unittest.main()
