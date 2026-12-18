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
PAL = os.path.join(FIX, "codesys_palletizer", "Palletizer_PLCopen.xml")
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


def run_rc(script, *args, cwd=None):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script)] + list(args), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, cwd=cwd)
    return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8")


LD_POU = """<?xml version="1.0" encoding="utf-8"?>
<TcPlcObject Version="1.1.0.1" ProductVersion="3.1.4024.35">
  <POU Name="{name}" Id="{{{guid}}}" SpecialFunc="None">
    <Declaration><![CDATA[FUNCTION_BLOCK {name}
VAR_INPUT
	A : BOOL;
	B : BOOL;
END_VAR
VAR_OUTPUT
	Q : BOOL;
END_VAR]]></Declaration>
    <Implementation>
      <NWL>
        <XmlArchive>
          <Data>
            <o xml:space="preserve" t="NWL"><v n="Expr">"A {op} B"</v><v n="Output">"Q"</v></o>
          </Data>
        </XmlArchive>
      </NWL>
    </Implementation>
    <LineIds Name="{name}"><LineId Id="{line}" Count="0" /></LineIds>
  </POU>
</TcPlcObject>
"""


def write_ld(folder, name, op, guid="11111111-2222-3333-4444-555555555555", line=1):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name + ".TcPOU"), "w") as f:
        f.write(LD_POU.format(name=name, op=op, guid=guid, line=line))


def repo_snapshot(repo):
    """Everything a read-only run must leave alone: working tree status, refs, local config."""
    return (git(repo, "status", "--porcelain", "--untracked-files=all"), git(repo, "for-each-ref"),
            git(repo, "config", "--local", "--list"))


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
        before = repo_snapshot(self.repo)
        res = json.loads(run("diff_exports.py", "--git", "HEAD~1", "HEAD", "--repo", self.repo))
        run("review_change.py", "--git", "HEAD~1", "HEAD", "--repo", self.repo)
        self.assertEqual(repo_snapshot(self.repo), before)  # read-only: tree, refs and config untouched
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
        self.assertNotIn("cachetextconv", git(self.repo, "config", "--local", "--list"))
        # an older setup's textconv cache ref is cleaned up too
        git(self.repo, "update-ref", "refs/notes/textconv/rungstone", "HEAD")
        before = repo_snapshot(self.repo)
        dry = json.loads(run("git_setup.py", "--repo", self.repo, "--remove"))
        self.assertFalse(dry["written"])
        self.assertTrue(dry["delete_empty_gitattributes"])
        self.assertEqual(repo_snapshot(self.repo), before)  # --remove alone changes nothing
        run("git_setup.py", "--repo", self.repo, "--remove", "--write")
        self.assertFalse(json.loads(run("git_setup.py", "--repo", self.repo, "--check"))["ready"])
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".gitattributes")))
        self.assertEqual(git(self.repo, "for-each-ref", "refs/notes"), "")
        self.assertNotIn("diff.rungstone", git(self.repo, "config", "--local", "--list"))
        self.assertIn("CDATA", git(self.repo, "diff", "--", "Line/FB_Conveyor.TcPOU"))

    def test_remove_keeps_a_tracked_gitattributes(self):
        with open(os.path.join(self.repo, ".gitattributes"), "w") as f:
            f.write("*.L5X -text\n")
        git(self.repo, "add", ".gitattributes")
        git(self.repo, "commit", "-qm", "attrs")
        run("git_setup.py", "--repo", self.repo, "--write")
        run("git_setup.py", "--repo", self.repo, "--remove", "--write")
        with open(os.path.join(self.repo, ".gitattributes")) as f:
            self.assertEqual(f.read(), "*.L5X -text\n")

    def test_option_injection_refused(self):
        target = os.path.join(self.repo, "..", os.path.basename(self.repo) + "_pwned.txt")
        before = repo_snapshot(self.repo)
        for script in ("diff_exports.py", "review_change.py"):
            for args in (["--git=--output=%s" % target], ["--git", "HEAD", "--output=%s" % target],
                         ["--git", "-p"], ["--git", "HEAD", "--", "--output=x"]):
                rc, out, err = run_rc(script, *args, "--repo", self.repo)
                self.assertNotEqual(rc, 0, (script, args))
                self.assertFalse(os.path.exists(target), (script, args))
        self.assertEqual(repo_snapshot(self.repo), before)
        rc, out, err = run_rc("diff_exports.py", "--git", "no-such-rev", "--repo", self.repo)
        self.assertNotEqual(rc, 0)

    def test_review_rejects_mixed_inputs(self):
        rc, out, err = run_rc("review_change.py", "--git", "HEAD", TC1, TC2, "--repo", self.repo)
        self.assertNotEqual(rc, 0)
        self.assertIn("no OLD/NEW", err)

    def test_only_a_pou_changed_outputs_still_classified(self):
        # only MAIN changes: the GVL with AT %Q* and the .tsproj are unchanged context
        main = os.path.join(self.repo, "Line", "MAIN.TcPOU")
        shutil.copy(os.path.join(TC1, "MAIN.TcPOU"), main)
        git(self.repo, "checkout", "--", "Line")
        with open(main) as f:
            text = f.read()
        with open(main, "w") as f:
            f.write(text.replace("GVL_IO.bMotor := fbConveyor.bMotorRun;",
                                 "GVL_IO.bMotor := fbConveyor.bMotorRun AND NOT GVL_IO.bTableFull;"))
        for n in os.listdir(os.path.join(self.repo, "Line")):
            if not os.path.exists(os.path.join(TC1, n)):
                os.remove(os.path.join(self.repo, "Line", n))
        res = json.loads(run("diff_exports.py", "--git", "HEAD", "--repo", self.repo))
        self.assertEqual([f["path"] for f in res["files"]], ["Line/MAIN.TcPOU"])
        self.assertIn({"tag": "GVL_IO.bMotor", "kind": "physical output"}, res["outputs_written"])
        rv = json.loads(run("review_change.py", "--git", "HEAD", "--repo", self.repo))
        self.assertTrue(any(q["category"] == "output" and "GVL_IO.bMotor" in q["question"] for q in rv["questions"]))

    def test_untracked_new_file_in_working_tree_mode(self):
        shutil.copy(os.path.join(TC2, "FB_StackLight.TcPOU"), os.path.join(self.repo, "Line", "FB_StackLight.TcPOU"))
        res = json.loads(run("diff_exports.py", "--git", "HEAD", "--repo", self.repo))
        self.assertIn({"status": "added (untracked)", "path": "Line/FB_StackLight.TcPOU"}, res["files"])
        self.assertIn("FB_StackLight", [r["routine"] for r in res["routines"]["added"]])

    def test_skipped_folders_are_not_project_changes(self):
        # Rungstone's own translations and TwinCAT build output are not part of the project
        for folder in (".rungstone/out", "Line/_Boot", "Line/_CompileInfo"):
            os.makedirs(os.path.join(self.repo, folder), exist_ok=True)
            with open(os.path.join(self.repo, folder, "FB_X.st"), "w") as f:
                f.write("FUNCTION_BLOCK FB_X\nVAR_OUTPUT q : BOOL; END_VAR\nq := TRUE;\nEND_FUNCTION_BLOCK\n")
        res = json.loads(run("diff_exports.py", "--git", "HEAD", "--repo", self.repo))
        self.assertFalse([f for f in res["files"] if "FB_X" in f["path"]])
        self.assertNotIn("FB_X", json.dumps(res["routines"]))
        rv = json.loads(run("review_change.py", "--git", "HEAD", "--repo", self.repo))
        self.assertNotIn("FB_X", json.dumps(rv["questions"]))
        # a committed change under a skipped folder is not listed either
        git(self.repo, "add", "-f", ".rungstone/out/FB_X.st")
        git(self.repo, "commit", "-qm", "state")
        res = json.loads(run("diff_exports.py", "--git", "HEAD~1", "HEAD", "--repo", self.repo))
        self.assertEqual(res["files"], [])

    def test_unknown_revision_message(self):
        rc, out, err = run_rc("diff_exports.py", "--git", "no-such-rev", "--repo", self.repo)
        self.assertNotEqual(rc, 0)
        self.assertIn("unknown revision: 'no-such-rev'", err)

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks")
    def test_symlink_out_of_repo_not_read(self):
        outside = tempfile.mkdtemp()
        try:
            write_ld(outside, "FB_Outside", "AND")
            os.symlink(os.path.join(outside, "FB_Outside.TcPOU"), os.path.join(self.repo, "Line", "FB_Outside.TcPOU"))
            res = json.loads(run("diff_exports.py", "--git", "HEAD", "--repo", self.repo))
            self.assertNotIn("FB_Outside", json.dumps(res["routines"]))
            self.assertIn({"status": "skipped (link or path outside the repository)", "path": "Line/FB_Outside.TcPOU"},
                          res["files"])
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_graphical_changes_in_git(self):
        write_ld(os.path.join(self.repo, "Line"), "FB_ConvLD", "AND")
        write_ld(os.path.join(self.repo, "Line"), "FB_EStopLD", "AND")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "ld v1")
        write_ld(os.path.join(self.repo, "Line"), "FB_ConvLD", "OR")
        write_ld(os.path.join(self.repo, "Line"), "FB_EStopLD", "OR")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "ld v2")
        run("git_setup.py", "--repo", self.repo, "--write")
        out = git(self.repo, "diff", "HEAD~1", "HEAD", "--", "Line/FB_ConvLD.TcPOU", "Line/FB_EStopLD.TcPOU")
        self.assertIn("-graphical content digest:", out)
        self.assertIn("+graphical content digest:", out)
        self.assertIn("Fingerprint", out)
        self.assertNotIn("A OR B", out.split("FB_EStopLD")[-1])
        res = json.loads(run("diff_exports.py", "--git", "HEAD~1", "HEAD", "--repo", self.repo))
        self.assertEqual({x["name"]: x["change"] for x in res["safety"]}["FB_EStopLD"], "changed (content not compared)")
        self.assertIn("content_digest", res["routines"]["changed"][0]["meta"])


class NoLazyFetchTests(unittest.TestCase):
    """git_cmd() adds --no-lazy-fetch when git accepts it (2.44+) and falls back to plain git when it does not."""

    def _load(self, script):
        import importlib.util
        spec = importlib.util.spec_from_file_location("nlf_" + script[:-3], os.path.join(SCRIPTS, script))
        mod = importlib.util.module_from_spec(spec)
        sys.path.insert(0, SCRIPTS)
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.path.remove(SCRIPTS)
        return mod

    def test_probe_result_decides(self):
        from unittest import mock
        for script in ("diff_exports.py", "git_setup.py"):
            for rc, want in ((0, ["git", "--no-lazy-fetch"]), (129, ["git"])):
                mod = self._load(script)
                done = subprocess.CompletedProcess([], rc, b"", b"")
                with mock.patch.object(mod.subprocess, "run", return_value=done) as run:
                    self.assertEqual(mod.git_cmd(), want, (script, rc))
                    self.assertEqual(mod.git_cmd(), want)  # cached: probed once
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args[0][0], ["git", "--no-lazy-fetch", "version"])


class GraphicalTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_changed_graphical_safety_pou_is_not_called_unchanged(self):
        a, b = os.path.join(self.d, "a"), os.path.join(self.d, "b")
        write_ld(a, "FB_EStopLD", "AND")
        write_ld(b, "FB_EStopLD", "OR")
        res = json.loads(run("diff_exports.py", a, b))
        self.assertEqual(res["safety"][0]["change"], "changed (content not compared)")
        rv = json.loads(run("review_change.py", a, b))
        self.assertTrue(any(q["category"] == "safety" and "FB_EStopLD" in q["question"] for q in rv["questions"]))
        self.assertNotIn("A OR B", json.dumps(res) + json.dumps(rv))

    def test_guid_and_line_ids_only_stay_unchanged(self):
        a, b = os.path.join(self.d, "a"), os.path.join(self.d, "b")
        write_ld(a, "FB_EStopLD", "AND")
        write_ld(b, "FB_EStopLD", "AND", guid="99999999-8888-7777-6666-555555555555", line=7)
        write_ld(a, "FB_ConvLD", "AND")
        write_ld(b, "FB_ConvLD", "AND", guid="99999999-8888-7777-6666-555555555555", line=7)
        res = json.loads(run("diff_exports.py", a, b))
        self.assertEqual(res["safety"][0]["change"], "unchanged (content not compared)")
        self.assertEqual(res["routines"]["changed"], [])

    def test_graphical_standard_pou_changes_are_shown(self):
        a, b = os.path.join(self.d, "a"), os.path.join(self.d, "b")
        write_ld(a, "FB_ConvLD", "AND")
        write_ld(b, "FB_ConvLD", "OR")
        ta = run("plc_text.py", os.path.join(a, "FB_ConvLD.TcPOU"))
        tb = run("plc_text.py", os.path.join(b, "FB_ConvLD.TcPOU"))
        self.assertNotEqual(ta, tb)
        self.assertIn("open it in the vendor tool", tb)
        with tempfile.TemporaryDirectory() as d:
            run("review_change.py", a, b, "--md", os.path.join(d, "r.md"))
            with open(os.path.join(d, "r.md")) as f:
                md = f.read()
        self.assertIn("## Graphical logic not shown as text", md)
        self.assertIn("`FB_ConvLD`", md)
        self.assertIn("graphical (LD/FBD) logic", md)
        self.assertNotIn("(NWL)", md)

    def test_plcopen_cfc_layout_change_detected(self):
        with open(PAL) as f:
            v1 = f.read()
        v2 = v1.replace('<outVariable localId="3"><position x="16" y="2" />', '<outVariable localId="3"><position x="17" y="2" />')
        self.assertNotEqual(v1, v2)
        p = os.path.join(self.d, "v2.xml")
        with open(p, "w") as f:
            f.write(v2)
        res = json.loads(run("diff_exports.py", PAL, p))
        ch = {c["routine"]: c for c in res["routines"]["changed"]}
        # read as a graph: the change is reported as a moved element, layout only, with no logic change
        g = ch["PRG_Lamps"]["graph"]
        self.assertEqual(len(g), 1)
        self.assertTrue(g[0]["layout_only"])
        self.assertEqual(g[0]["moved"], ["output GVL_IO.bBeacon"])
        self.assertEqual(g[0]["elements"], {"added": [], "removed": [], "changed": []})
        self.assertEqual(g[0]["wires"], {"added": [], "removed": []})

    def test_unreadable_safety_named_file_not_printed(self):
        p = os.path.join(self.d, "FB_EStop_Chain.TcPOU")
        with open(p, "w") as f:
            f.write("<TcPlcObject><POU Name=\"FB_EStop_Chain\"> bSecretTrip := A AND B")
        out = run("plc_text.py", p)
        self.assertNotIn("bSecretTrip", out)
        self.assertIn("safety-related by its name", out)


class TextconvCommandTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, SCRIPTS)
        import git_setup
        self.gs = git_setup

    def test_windows_paths_survive_the_shell(self):
        import shlex
        cmd = self.gs.textconv_command("C:\\Program Files\\Python 3.12\\python.exe",
                                       "C:\\Users\\eng $HOME`x`\\rungstone\\plc_text.py")
        self.assertNotIn("\\", cmd)
        self.assertEqual(shlex.split(cmd), ["C:/Program Files/Python 3.12/python.exe",
                                            "C:/Users/eng $HOME`x`/rungstone/plc_text.py"])

    def test_check_reads_quoted_paths(self):
        self.assertEqual(self.gs.command_script("'/opt/My Python/python3' '/x/plc_text.py'"), "/x/plc_text.py")
        self.assertEqual(self.gs.command_script('"/opt/My Python/python3" /x/plc_text.py'), "/x/plc_text.py")

    @unittest.skipUnless(HAVE_GIT and os.name != "nt", "git and a POSIX shell needed")
    def test_end_to_end_from_a_path_with_spaces_and_dollar(self):
        base = tempfile.mkdtemp()
        try:
            scripts = os.path.join(base, "my tools $HOME `x`", "scripts")
            shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
            repo = os.path.join(base, "repo")
            os.makedirs(repo)
            git(repo, "init", "-q")
            shutil.copytree(TC1, os.path.join(repo, "Line"))
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "v1")
            shutil.copy(os.path.join(TC2, "FB_Conveyor.TcPOU"), os.path.join(repo, "Line", "FB_Conveyor.TcPOU"))
            r = subprocess.run([sys.executable, os.path.join(scripts, "git_setup.py"), "--repo", repo, "--write"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([sys.executable, os.path.join(scripts, "git_setup.py"), "--repo", repo, "--check"],
                               stdout=subprocess.PIPE)
            self.assertTrue(json.loads(r.stdout)["ready"])
            out = git(repo, "diff", "--", "Line/FB_Conveyor.TcPOU")
            self.assertIn("+tJam(IN := bMotorRun AND bJamSensor, PT := T#5S);", out)
        finally:
            shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
