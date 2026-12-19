"""change_report.py and `rungstone what-changed`: one review report of a change between two exports.

python3 -m unittest discover -s tests -p 'test_change_report.py'
"""
import contextlib
import hashlib
import io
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
sys.path.insert(0, ROOT)
sys.path.insert(0, SCRIPTS)

from rungstone import cli, netguard  # noqa: E402
import change_report as cr  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
BEFORE = os.path.join(FIX, "ai_change", "before")
AFTER = os.path.join(FIX, "ai_change", "after")
ESTOP = os.path.join(FIX, "estop", "Conveyor_Cell.L5X")
HAS_GIT = shutil.which("git") is not None
# claims the report must never make about a change
CLAIMS = re.compile(r"(?i)\b(?:verified|certified|validated|approved|guaranteed|compliant|safe|looks good|"
                    r"production-ready|passe[sd])\b")


def tree_hashes(*folders):
    out = {}
    for folder in folders:
        for dp, _, fns in os.walk(folder):
            for f in fns:
                p = os.path.join(dp, f)
                with open(p, "rb") as fh:
                    out[p] = hashlib.sha256(fh.read()).hexdigest()
    return out


def script(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cr.main(list(argv))
    return out.getvalue()


def rs(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid")
    subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, env=env)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-change-test-")
        self.seen = len(netguard.attempts())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.assertEqual(netguard.attempts()[self.seen:], [])

    def report(self, *inputs, svg=True):
        md, js = os.path.join(self.tmp, "r.md"), os.path.join(self.tmp, "r.json")
        argv = list(inputs) + ["--md", md, "-o", js]
        if svg:
            argv += ["--svg-dir", os.path.join(self.tmp, "drawings")]
        script(*argv)
        with open(md, encoding="utf-8") as f:
            text = f.read()
        with open(js, encoding="utf-8") as f:
            return json.load(f), text


class MixedChange(Base):
    """The press-cell fixture: textual (ST) and graphical (LD) changes, tag and type changes, a binary project
    archive, an HMI file and a TwinCAT native ladder POU."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="rungstone-change-mixed-")
        cls.before_hashes = tree_hashes(BEFORE, AFTER)
        md, js = os.path.join(cls.dir, "r.md"), os.path.join(cls.dir, "r.json")
        script(BEFORE, AFTER, "--md", md, "-o", js, "--svg-dir", os.path.join(cls.dir, "drawings"))
        with open(js, encoding="utf-8") as f:
            cls.r = json.load(f)
        with open(md, encoding="utf-8") as f:
            cls.md = f.read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_inputs_not_modified(self):
        self.assertEqual(tree_hashes(BEFORE, AFTER), self.before_hashes)

    def test_attention_first_and_names_interlocks(self):
        att = " ".join(a["where"] + " " + a["why"] for a in self.r["attention"])
        for name in ("GVL.bGuardInterlock", "GVL.bDoorClosed", "GVL.bJogCmd"):
            self.assertIn(name, att)
        heads = [l for l in self.md.splitlines() if l.startswith("## ")]
        self.assertEqual(heads[:4], ["## Needs the engineer's attention", "## Could not read or compare",
                                     "## Textual logic changes", "## Graphical logic changes"])

    def test_textual_and_graphical(self):
        tx = [c["routine"] for c in self.r["logic"]["textual"]]
        gr = [c["routine"] for c in self.r["logic"]["graphical"]]
        self.assertEqual(tx, ["PRG_Press"])
        self.assertEqual(sorted(gr), ["FB_Lamp_LD", "LD_Infeed"])
        ld = next(c for c in self.r["logic"]["graphical"] if c["routine"] == "LD_Infeed")
        d = ld["graph"][0]
        self.assertEqual([e["element"] for e in d["elements"]["added"]], ["contact GVL.bJogCmd"])
        self.assertEqual([e["element"] for e in d["elements"]["removed"]], ["contact GVL.bGuardInterlock"])
        # the before and after drawing exists and the Markdown links it relative to the report
        self.assertTrue(os.path.isfile(d["svg"]))
        with open(d["svg"], encoding="utf-8") as f:
            self.assertIn("<svg", f.read(400))
        self.assertIn("](drawings/diff_LD_Infeed_1.svg)", self.md)
        self.assertIn("T#5S", self.md)
        self.assertIn("- 2: GVL.bPressDown := GVL.bCycleStart AND GVL.bDoorClosed", self.md)

    def test_tags_and_data(self):
        added = sorted(t["name"] for t in self.r["data"]["tags"]["added"])
        self.assertEqual(added, ["bAiTestMode", "bJogCmd"])
        members = self.r["data"]["data_types"]["changed"][0]["members"]
        self.assertEqual(members, [{"name": "iStrokes", "old": "INT", "new": "SINT"}])
        self.assertTrue(any("bAiTestMode : BOOL := TRUE" in l["text"] for d in self.r["data"]["declarations"]
                            for h in d["hunks"] for l in h["new"]))

    def test_reach(self):
        rr = self.r["reach"]
        self.assertEqual(sorted(o["tag"] for o in rr["outputs_written"]), ["GVL.bInfeedMotor", "GVL.bPressDown"])
        press = next(a for a in rr["affects"] if a["tag"] == "GVL.bPressDown")
        # readers of this GVL member only, not of every other member of the GVL
        self.assertTrue(press["read_by"])
        self.assertTrue(all("(.bpressdown)" in x for x in press["read_by"]), press["read_by"])

    def test_gaps_never_silent(self):
        g = self.r["gaps"]
        not_read = dict((x["what"], x) for x in g if x["kind"] == "not_read")
        self.assertIn("Press_Cell.project", not_read)
        self.assertIn("Press_HMI_Screen.xml", not_read)
        self.assertEqual(not_read["Press_Cell.project"]["bytes"], "differ")
        self.assertIn("Export it from the vendor IDE", not_read["Press_Cell.project"]["why"])
        partly = [x for x in g if x["kind"] == "partly_read"]
        self.assertTrue(any(x["what"] == "FB_Lamp_LD" and "fingerprint" in x["why"] for x in partly))
        self.assertTrue(any(x["kind"] == "never_compared" for x in g))
        self.assertEqual(self.r["summary"]["gaps"]["not_read"], 2)
        # every gap is in the Markdown
        section = self.md.split("## Could not read or compare", 1)[1].split("## Textual logic changes", 1)[0]
        for x in g:
            self.assertIn(x["why"][:60], section)
        status = dict((x["path"], x["status"]) for x in self.r["inputs"] if x["side"] == "after")
        self.assertEqual(status, {"FB_Lamp_LD.TcPOU": "partly read", "Press_Cell.project": "not read",
                                  "Press_Cell_PLCopen.xml": "read", "Press_HMI_Screen.xml": "not read"})

    def test_questions_and_no_claims(self):
        self.assertGreaterEqual(self.r["summary"]["questions"], 10)
        self.assertIn("traced by reading, not simulated or hardware-tested", self.md)
        hits = [l for l in self.md.splitlines() if CLAIMS.search(l)]
        self.assertEqual(hits, [])


class Unsupported(Base):
    def test_only_unreadable_files(self):
        b, a = os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a")
        os.makedirs(b)
        os.makedirs(a)
        for d, n in ((b, 1), (a, 2)):
            with open(os.path.join(d, "Line.ACD"), "w") as f:
                f.write("stand-in for a binary project, revision %d\n" % n)
            with open(os.path.join(d, "Screen.xml"), "w") as f:
                f.write("<Display rev='%d'/>\n" % n)
            with open(os.path.join(d, "notes.docx"), "w") as f:
                f.write("same\n")
        r, md = self.report(b, a)
        self.assertFalse(r["summary"]["changed"])
        nr = dict((x["what"], x) for x in r["gaps"] if x["kind"] == "not_read")
        self.assertEqual(sorted(nr), ["Line.ACD", "Screen.xml", "notes.docx"])
        self.assertEqual(nr["Line.ACD"]["bytes"], "differ")
        self.assertEqual(nr["notes.docx"]["bytes"], "same")
        self.assertIn("No differences in what Rungstone compares", md)
        self.assertIn("Line.ACD", md)
        # the command line flags it: something could not be read
        code, out, err = rs("what-changed", b, a)
        self.assertEqual(code, 1, err)
        self.assertIn("## Could not read or compare", out)

    def test_file_only_on_one_side(self):
        b, a = os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a")
        shutil.copytree(BEFORE, b)
        shutil.copytree(AFTER, a)
        os.remove(os.path.join(b, "Press_HMI_Screen.xml"))
        r, _ = self.report(b, a, svg=False)
        x = next(g for g in r["gaps"] if g["what"] == "Press_HMI_Screen.xml")
        self.assertEqual((x["side"], x["bytes"]), ("after", "only after"))
        self.assertFalse(r["drawings_written"])

    def test_iec61499_ecc_listed(self):
        def fbt(path, dest):
            with open(path, "w") as f:
                f.write('<?xml version="1.0"?>\n<FBType Name="FB_Fill"><InterfaceList><EventInputs><Event Name="REQ"/>'
                        '</EventInputs></InterfaceList><BasicFB><ECC><ECState Name="START"/><ECState Name="RUN"/>'
                        '<ECTransition Source="START" Destination="%s" Condition="REQ"/></ECC>'
                        '<Algorithm Name="ALG"><ST Text="Q := TRUE;"/></Algorithm></BasicFB></FBType>\n' % dest)
        b, a = os.path.join(self.tmp, "b.fbt"), os.path.join(self.tmp, "a.fbt")
        fbt(b, "RUN")
        fbt(a, "START")
        r, _ = self.report(b, a, svg=False)
        x = next(g for g in r["gaps"] if g["what"] == "FB_Fill")
        self.assertEqual(x["kind"], "partly_read")
        self.assertIn("differ between before and after", x["why"])


class Safety(Base):
    def test_safety_logic_excluded_and_called_out(self):
        r, md = self.report(ESTOP, ESTOP, svg=False)
        self.assertTrue(any(g["kind"] == "safety_excluded" and g["what"] == "SafetyProgram" for g in r["gaps"]))
        self.assertTrue(any(a["where"] == "SafetyProgram" for a in r["attention"]))
        # nothing of the safety program's logic is in the report
        for text in ("DCS(", "S_EStop_Ctrl", "EStop_Ch_A", "Dual-channel"):
            self.assertNotIn(text, md)


class ReadOnly(Base):
    def test_refuses_to_write_into_an_input_folder(self):
        b, a = os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a")
        shutil.copytree(BEFORE, b)
        shutil.copytree(AFTER, a)
        before = tree_hashes(b, a)
        for flag, target in (("--md", os.path.join(a, "r.md")), ("-o", os.path.join(b, "sub", "r.json")),
                             ("--svg-dir", os.path.join(a, "drawings")),
                             ("--md", os.path.join(a, "Press_Cell_PLCopen.xml"))):
            with self.assertRaises(SystemExit):
                script(b, a, flag, target)
        self.assertEqual(tree_hashes(b, a), before)
        code, _, err = rs("what-changed", b, a, "-o", os.path.join(a, "r.md"))
        self.assertEqual(code, 3)
        self.assertIn("inside the input folder", err)
        self.assertEqual(tree_hashes(b, a), before)
        # its own .rungstone/ folder inside a project folder is allowed
        script(b, a, "--md", os.path.join(a, ".rungstone", "reports", "r.md"), "-o", os.path.join(self.tmp, "r.json"))
        self.assertTrue(os.path.isfile(os.path.join(a, ".rungstone", "reports", "r.md")))


class SameOutput(Base):
    def test_cli_and_script_write_the_same_report(self):
        out_dir = os.path.join(self.tmp, "out")
        os.makedirs(out_dir)
        script(BEFORE, AFTER, "--md", os.path.join(out_dir, "script.md"), "-o", os.path.join(self.tmp, "s.json"),
               "--svg-dir", os.path.join(out_dir, "cli-drawings"))
        code, _, err = rs("what-changed", BEFORE, AFTER, "-o", os.path.join(out_dir, "cli.md"))
        self.assertEqual(code, 1, err)
        with open(os.path.join(out_dir, "script.md"), encoding="utf-8") as f:
            a = f.read()
        with open(os.path.join(out_dir, "cli.md"), encoding="utf-8") as f:
            b = f.read()
        self.assertEqual(a, b)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "cli-drawings", "diff_LD_Infeed_1.svg")))
        code, out, _ = rs("what-changed", BEFORE, AFTER, "--json")
        self.assertEqual(json.loads(out)["tool"], "rungstone/change_report")
        code, _, _ = rs("what-changed", BEFORE, AFTER, "--exit-zero")
        self.assertEqual(code, 0)


@unittest.skipUnless(HAS_GIT, "git not installed")
class GitMode(Base):
    def test_two_revisions_and_working_tree(self):
        repo = os.path.join(self.tmp, "repo")
        shutil.copytree(BEFORE, repo)
        with open(os.path.join(repo, "notes.txt"), "w") as f:
            f.write("v1\n")
        git(repo, "init", "-q")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "before")
        for n in os.listdir(AFTER):
            shutil.copy(os.path.join(AFTER, n), os.path.join(repo, n))
        with open(os.path.join(repo, "notes.txt"), "w") as f:
            f.write("v2\n")
        head_before = tree_hashes(repo)
        # working tree against HEAD
        r, md = self.report("--git", "HEAD", "--repo", repo)
        self.assertEqual(r["mode"], "git")
        self.assertEqual(r["after"], "working tree")
        self.assertIn("GVL.bDoorClosed", " ".join(a["why"] for a in r["attention"]))
        nr = dict((x["what"], x["why"]) for x in r["gaps"] if x["kind"] == "not_read")
        self.assertIn("notes.txt", nr)
        self.assertIn("Press_Cell.project", nr)
        self.assertIn("Press_HMI_Screen.xml", nr)
        self.assertIn("changed between the revisions", nr["Press_HMI_Screen.xml"])
        self.assertEqual(tree_hashes(repo), head_before)
        # two commits, through the command line
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "after")
        code, out, err = rs("what-changed", "--git", "HEAD~1", "HEAD", "--repo", repo, "--json")
        self.assertEqual(code, 1, err)
        res = json.loads(out)
        self.assertEqual(sorted(c["routine"] for c in res["logic"]["graphical"]), ["FB_Lamp_LD", "LD_Infeed"])
        self.assertTrue(any(g["what"] == "notes.txt" for g in res["gaps"]))


class Wiring(unittest.TestCase):
    def test_command_and_docs(self):
        with open(os.path.join(ROOT, "commands", "what-changed.md"), encoding="utf-8") as f:
            self.assertIn("Workflow 7c", f.read())
        with open(os.path.join(ROOT, "skills", "rungstone-plc", "SKILL.md"), encoding="utf-8") as f:
            self.assertIn("change_report.py", f.read())
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.assertIn("docs/review-ai-changes.md", f.read())
        self.assertIn("what-changed", [n for n, _ in cli.self_tests() for n in [n.split(" ")[0]]])


if __name__ == "__main__":
    unittest.main()
