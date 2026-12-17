"""Tests for git-native diff and review of CODESYS and TwinCAT projects: plc_text.py (the textconv view),
diff_exports.py on folders and git revisions, review_change.py (questions, never verdicts) and git_setup.py."""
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
FIX = os.path.join(ROOT, "fixtures", "plc")
TC1 = os.path.join(FIX, "twincat_diff", "v1")
TC2 = os.path.join(FIX, "twincat_diff", "v2")
CS1 = os.path.join(FIX, "codesys_diff", "Dosing_v1_PLCopen.xml")
CS2 = os.path.join(FIX, "codesys_diff", "Dosing_v2_PLCopen.xml")
HAVE_GIT = shutil.which("git") is not None
# safety content in the fixtures that must never reach any output
SAFETY_CONTENT = ("bEStopChannelA", "bEStopChannelB", "bTrip")
# wording a review must never use: it asks, it does not judge
VERDICT_RE = re.compile(r"(?i)\b(verified|certified|validated|guaranteed|safe to|is safe|approved|compliant|"
                        r"looks good|no issues|correct change|production-ready)\b")


def run(script, *args, cwd=None):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script)] + list(args), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, cwd=cwd)
    if r.returncode:
        raise AssertionError("%s failed: %s" % (script, r.stderr.decode()))
    return r.stdout.decode("utf-8")


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                           "-c", "commit.gpgsign=false"] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout.decode()


class TextViewTests(unittest.TestCase):
    def test_twincat_pou_without_guids(self):
        out = run("plc_text.py", os.path.join(TC2, "FB_Conveyor.TcPOU"))
        self.assertIn("==== POU FB_Conveyor ====", out)
        self.assertIn("PT := T#5S", out)
        self.assertIn("---- implementation (ST) ----", out)
        self.assertNotIn("{6b0f3c11", out)
        self.assertNotIn("<", out.split("\n", 1)[1].replace("<->", ""))

    def test_same_input_same_text(self):
        f = os.path.join(TC2, "MAIN.TcPOU")
        self.assertEqual(run("plc_text.py", f), run("plc_text.py", f))

    def test_guid_only_change_is_invisible(self):
        with open(os.path.join(TC1, "MAIN.TcPOU")) as f:
            v = f.read()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "MAIN.TcPOU")
            with open(p, "w") as f:
                f.write(v.replace("1d4e8a20", "99999999").replace("\n", "\r\n"))
            self.assertEqual(run("plc_text.py", p).split("\n", 1)[1],
                             run("plc_text.py", os.path.join(TC1, "MAIN.TcPOU")).split("\n", 1)[1])

    def test_task_and_io_mapping(self):
        tto = run("plc_text.py", os.path.join(TC1, "PlcTask.TcTTO"))
        self.assertIn("cycle time: 10 ms", tto)
        self.assertIn("calls: MAIN", tto)
        sys_ = run("plc_text.py", os.path.join(TC2, "Line.tsproj"))
        self.assertIn("cycle time: 5 ms", sys_)
        self.assertIn("GVL_IO.bStartButton (PlcTask Inputs) <-> Device 1 (EtherCAT)/Term 1 (EK1100)/Term 2 (EL1008)/Channel 3/Input", sys_)

    def test_safety_object_hidden_but_fingerprinted(self):
        a = run("plc_text.py", os.path.join(TC1, "FB_EStopMonitor.TcPOU"))
        b = run("plc_text.py", os.path.join(TC2, "FB_EStopMonitor.TcPOU"))
        for s in SAFETY_CONTENT:
            self.assertNotIn(s, a + b)
        self.assertIn("safety-related, not shown", b)
        self.assertNotEqual(re.search(r"Fingerprint (\w+)", a).group(1), re.search(r"Fingerprint (\w+)", b).group(1))

    def test_plcopen_declarations_with_initial_values(self):
        out = run("plc_text.py", CS2)
        self.assertIn("rTarget : REAL := 40.0;", out)
        self.assertIn("bLowLevel AT %IX0.2 : BOOL;", out)
        self.assertIn("==== TASK MainTask ====", out)

    def test_unknown_file_passes_through(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "notes.xml")
            with open(p, "w") as f:
                f.write("<notes><n>hello</n></notes>\n")
            self.assertEqual(run("plc_text.py", p), "<notes><n>hello</n></notes>\n")
            p2 = os.path.join(d, "broken.TcPOU")
            with open(p2, "w") as f:
                f.write("<TcPlcObject><POU Name=")
            self.assertEqual(run("plc_text.py", p2), "<TcPlcObject><POU Name=")


class ParserTests(unittest.TestCase):
    def test_tto_tsproj_and_dut_members(self):
        out = json.loads(run("parse_project.py", TC2))
        prs = {os.path.basename(p["file"]): p for p in out["projects"]}
        self.assertEqual(prs["PlcTask.TcTTO"]["tasks"][0]["interval"], "5 ms")
        self.assertEqual(prs["PlcTask.TcTTO"]["tasks"][0]["programs"], ["MAIN"])
        links = {l["plc"]: l for l in prs["Line.tsproj"]["io_links"]}
        self.assertEqual(links["GVL_IO.bHorn"]["direction"], "output")
        self.assertTrue(links["GVL_IO.bStartButton"]["device"].endswith("Channel 3/Input"))
        members = [m["name"] for m in prs["ST_ConveyorStatus.TcDUT"]["data_types"][0]["members"]]
        self.assertEqual(members, ["bRunning", "bJammed", "bHornOn", "nParts"])


class FolderDiffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.md = os.path.join(cls.d, "diff.md")
        run("diff_exports.py", TC1, TC2, "--md", cls.md, "-o", os.path.join(cls.d, "diff.json"))
        with open(os.path.join(cls.d, "diff.json")) as f:
            cls.res = json.load(f)
        with open(cls.md) as f:
            cls.text = f.read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def test_pous(self):
        r = self.res["routines"]
        self.assertEqual([x["routine"] for x in r["added"]], ["FB_StackLight"])
        self.assertEqual(sorted(x["routine"] for x in r["changed"]), ["FB_Conveyor", "MAIN"])
        conv = next(x for x in r["changed"] if x["routine"] == "FB_Conveyor")
        self.assertIn("bHorn", [i["name"] for i in conv["interface"]])

    def test_variables_types_tasks_io(self):
        self.assertEqual([t["name"] for t in self.res["tags"]["added"]], ["bHorn"])
        self.assertEqual(self.res["tags"]["changed"][0]["changes"]["data_type"], {"old": "INT", "new": "DINT"})
        self.assertEqual(self.res["data_types"]["changed"][0]["name"], "ST_ConveyorStatus")
        self.assertEqual(sorted(t["name"] for t in self.res["tasks"]), ["PlcTask (PLC task object)", "PlcTask (real-time task)"])
        io = self.res["io_links"]
        self.assertEqual([x["plc"] for x in io["added"]], ["GVL_IO.bHorn"])
        self.assertEqual([x["plc"] for x in io["changed"]], ["GVL_IO.bStartButton"])

    def test_declaration_line_diffs(self):
        decl = {"%s %s" % (d["kind"], d["object"]): d for d in self.res["declarations"]}
        h = decl["GVL GVL_Param"]["hunks"][0]
        self.assertIn("T#5S", h["old"][0]["text"])
        self.assertIn("T#8S", h["new"][0]["text"])
        self.assertIn("## Declarations", self.text)
        self.assertIn("## I/O mapping", self.text)

    def test_outputs_written(self):
        kinds = {o["tag"]: o["kind"] for o in self.res["outputs_written"]}
        self.assertEqual(kinds["GVL_IO.bHorn"], "physical output")
        self.assertEqual(kinds["bMotorRun"], "function block output")

    def test_safety_changed_but_never_read(self):
        self.assertEqual(self.res["safety"][0]["change"], "changed (content not compared)")
        dump = json.dumps(self.res) + self.text
        for s in SAFETY_CONTENT:
            self.assertNotIn(s, dump)

    def test_identical_folders(self):
        res = json.loads(run("diff_exports.py", TC1, TC1))
        s = res["summary"]
        self.assertEqual(s["items_changed"] + s["declarations_changed"] + s["io_links_changed"] + s["tasks_changed"], 0)
        self.assertEqual(res["safety"][0]["change"], "unchanged (content not compared)")


class ReviewTests(unittest.TestCase):
    def review(self, a, b):
        with tempfile.TemporaryDirectory() as d:
            run("review_change.py", a, b, "--md", os.path.join(d, "r.md"), "-o", os.path.join(d, "r.json"))
            with open(os.path.join(d, "r.json")) as f:
                rv = json.load(f)
            with open(os.path.join(d, "r.md")) as f:
                return rv, f.read()

    def test_twincat_questions(self):
        rv, md = self.review(TC1, TC2)
        cats = rv["summary"]["by_category"]
        for c in ("safety", "interlock", "output", "io", "timer", "task", "type"):
            self.assertIn(c, cats, c)
        inter = [q for q in rv["questions"] if q["category"] == "interlock"][0]
        self.assertIn("bDownstreamFull", inter["question"])
        self.assertIn("bMotorRun", inter["question"])
        self.assertNotIn("bHorn", inter["question"])
        timers = " ".join(q["question"] for q in rv["questions"] if q["category"] == "timer")
        self.assertIn("T#3S -> T#5S", timers)
        self.assertIn("tJamClear", timers)
        tasks = [q for q in rv["questions"] if q["category"] == "task"]
        self.assertEqual(len(tasks), 1)  # task object and real-time task changed alike: one question
        self.assertTrue(all(q["question"].rstrip().endswith("?") for q in rv["questions"]))
        self.assertIn("questions, not findings", md)

    def test_codesys_questions(self):
        rv, md = self.review(CS1, CS2)
        qs = " ".join(q["question"] for q in rv["questions"])
        self.assertIn("`bTankLow` no longer appears", qs)
        self.assertIn("%IX0.1 to %IX0.2", qs)
        self.assertIn("T#10S -> T#20S", qs)
        self.assertIn("25.0 -> 40.0", qs)
        self.assertIn("INT to DINT", qs)
        self.assertIn("PT0.01S -> PT0.02S", qs)

    def test_no_verdicts(self):
        for a, b in ((TC1, TC2), (CS1, CS2), (TC1, TC1)):
            rv, md = self.review(a, b)
            self.assertIsNone(VERDICT_RE.search(md), VERDICT_RE.search(md) and VERDICT_RE.search(md).group(0))
            for s in SAFETY_CONTENT:
                self.assertNotIn(s, md)

    def test_from_diff_json(self):
        with tempfile.TemporaryDirectory() as d:
            j = os.path.join(d, "d.json")
            run("diff_exports.py", CS1, CS2, "-o", j)
            rv = json.loads(run("review_change.py", "--diff", j))
        self.assertGreaterEqual(rv["summary"]["questions"], 6)


@unittest.skipUnless(HAVE_GIT, "git not installed")
class GitTests(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        git(self.repo, "init", "-q")
        shutil.copytree(TC1, os.path.join(self.repo, "Line"))
        os.makedirs(os.path.join(self.repo, "docs"))
        with open(os.path.join(self.repo, "docs", "notes.txt"), "w") as f:
            f.write("not a PLC file\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "v1")
        for n in os.listdir(TC2):
            shutil.copy(os.path.join(TC2, n), os.path.join(self.repo, "Line", n))
        with open(os.path.join(self.repo, "docs", "notes.txt"), "a") as f:
            f.write("changed\n")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def commit_v2(self):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "v2")

    def test_two_revisions(self):
        self.commit_v2()
        before = git(self.repo, "status", "--porcelain")
        res = json.loads(run("diff_exports.py", "--git", "HEAD~1", "HEAD", "--repo", self.repo))
        self.assertEqual(git(self.repo, "status", "--porcelain"), before)  # read-only
        paths = {f["path"]: f["status"] for f in res["files"]}
        self.assertEqual(paths["Line/FB_StackLight.TcPOU"], "added")
        self.assertNotIn("docs/notes.txt", paths)
        self.assertEqual([x["routine"] for x in res["routines"]["added"]], ["FB_StackLight"])
        self.assertEqual([x["plc"] for x in res["io_links"]["changed"]], ["GVL_IO.bStartButton"])
        self.assertEqual(res["safety"][0]["change"], "changed (content not compared)")

    def test_working_tree_and_path(self):
        res = json.loads(run("diff_exports.py", "--git", "HEAD", "--path", "Line/GVL_Param.TcGVL", cwd=self.repo))
        self.assertEqual(res["new"], "working tree")
        self.assertEqual([f["path"] for f in res["files"]], ["Line/GVL_Param.TcGVL"])
        self.assertEqual([d["object"] for d in res["declarations"]], ["GVL_Param"])

    def test_rename_keeps_pou_identity(self):
        self.commit_v2()
        git(self.repo, "mv", "Line/MAIN.TcPOU", "Line/MAIN_renamed.TcPOU")
        git(self.repo, "commit", "-qm", "rename")
        res = json.loads(run("diff_exports.py", "--git", "HEAD~1", "HEAD", "--repo", self.repo))
        self.assertEqual(res["files"][0]["status"], "renamed")
        self.assertEqual(res["summary"]["routines_changed"] + res["summary"]["routines_added"], 0)

    def test_review_git(self):
        self.commit_v2()
        with tempfile.TemporaryDirectory() as d:
            md = os.path.join(d, "r.md")
            run("review_change.py", "--git", "HEAD~1", "HEAD", "--repo", self.repo, "--md", md)
            with open(md) as f:
                text = f.read()
        self.assertIn("# Review questions: HEAD~1 -> HEAD", text)
        self.assertIn("bDownstreamFull", text)

    def test_setup_textconv(self):
        dry = json.loads(run("git_setup.py", "--repo", self.repo))
        self.assertFalse(dry["written"])
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".gitattributes")))
        run("git_setup.py", "--repo", self.repo, "--write")
        self.assertTrue(json.loads(run("git_setup.py", "--repo", self.repo, "--check"))["ready"])
        out = git(self.repo, "diff", "--", "Line/FB_Conveyor.TcPOU", "Line/Line.tsproj")
        self.assertIn("-tJam(IN := bMotorRun AND bJamSensor, PT := T#3S);", out)
        self.assertIn("+GVL_IO.bStartButton (PlcTask Inputs) <-> ", out)
        self.assertNotIn("CDATA", out)
        raw = git(self.repo, "diff", "--no-textconv", "--", "Line/FB_Conveyor.TcPOU")
        self.assertIn("CDATA", raw)
        # running it again adds nothing
        again = json.loads(run("git_setup.py", "--repo", self.repo))
        self.assertEqual(again["add_lines"], [])
        run("git_setup.py", "--repo", self.repo, "--remove")
        self.assertFalse(json.loads(run("git_setup.py", "--repo", self.repo, "--check"))["ready"])
        self.assertIn("CDATA", git(self.repo, "diff", "--", "Line/FB_Conveyor.TcPOU"))


if __name__ == "__main__":
    unittest.main()
