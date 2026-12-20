"""Tests for the changelog draft (changelog_draft.py, `rungstone changelog-draft`) and the per-commit recipes
(examples/ci/: the GitHub Actions workflow and the review loop; examples/git-hooks/post-commit).

The draft is made from the what-changed report alone, so every attention item, every review question and every
entry of the not-read / not-compared list in the report must appear in it, word for word. It writes only where
-o says, never into an existing changelog, never into an input folder, and never appends.

The workflow cannot run on GitHub here: these tests run the very shell its compare step runs, against a git
repository built in a temporary folder from the repository's own fixtures.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import contextlib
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

import change_report  # noqa: E402
import changelog_draft as cd  # noqa: E402
from rungstone import cli  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
WORKFLOW = os.path.join(ROOT, "examples", "ci", "rungstone-what-changed.yml")
LOOP = os.path.join(ROOT, "examples", "ci", "review-commits.sh")
HOOK = os.path.join(ROOT, "examples", "git-hooks", "post-commit")
HAS_GIT = shutil.which("git") is not None
HAS_BASH = shutil.which("bash") is not None

PAIRS = [
    ("ai_change", os.path.join(FIX, "ai_change", "before"), os.path.join(FIX, "ai_change", "after")),
    ("codesys_diff", os.path.join(FIX, "codesys_diff", "Dosing_v1_PLCopen.xml"),
     os.path.join(FIX, "codesys_diff", "Dosing_v2_PLCopen.xml")),
    ("plcopen graphical", os.path.join(FIX, "graphical", "plcopen", "Batch_v1.xml"),
     os.path.join(FIX, "graphical", "plcopen", "Batch_v2.xml")),
    ("rockwell graphical", os.path.join(FIX, "graphical", "rockwell", "Mixer_v1.L5X"),
     os.path.join(FIX, "graphical", "rockwell", "Mixer_v2.L5X")),
    ("siemens graphical", os.path.join(FIX, "graphical", "siemens", "FB_Conveyor_LAD_v1.xml"),
     os.path.join(FIX, "graphical", "siemens", "FB_Conveyor_LAD_v2.xml")),
    ("declarations", os.path.join(FIX, "declaration_changes", "v1"), os.path.join(FIX, "declaration_changes", "v2")),
    ("twincat", os.path.join(FIX, "twincat_diff", "v1"), os.path.join(FIX, "twincat_diff", "v2")),
    ("stl", os.path.join(FIX, "stl", "v1"), os.path.join(FIX, "stl", "v2")),
    ("twincat project", os.path.join(FIX, "twincat_project", "v1"), os.path.join(FIX, "twincat_project", "v2")),
]


def rs(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, env=env,
                          text=True).stdout.strip()


def report_for(before, after, tmp):
    out = os.path.join(tmp, "report.json")
    with contextlib.redirect_stdout(io.StringIO()):
        change_report.main([before, after, "-o", out])
    with open(out, encoding="utf-8") as f:
        return json.load(f)


def exports_repo(tmp):
    """A git repository with three commits: the ai_change 'before' exports in plc/, a commit that touches only
    README.md, then the 'after' exports."""
    repo = os.path.join(tmp, "exports")
    os.makedirs(os.path.join(repo, "plc"))
    git(repo, "init", "-q")
    shutil.copytree(os.path.join(FIX, "ai_change", "before"), os.path.join(repo, "plc"), dirs_exist_ok=True)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "before")
    with open(os.path.join(repo, "README.md"), "w") as f:
        f.write("exports\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "readme only")
    shutil.rmtree(os.path.join(repo, "plc"))
    shutil.copytree(os.path.join(FIX, "ai_change", "after"), os.path.join(repo, "plc"))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "after")
    return repo


class DraftContent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-changelog-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_nothing_dropped(self):
        """Every attention item, review question and not-read / not-compared entry is in the draft verbatim."""
        for name, before, after in PAIRS:
            with self.subTest(name):
                r = report_for(before, after, self.tmp)
                d = cd.draft(r, "2026-12-20")
                self.assertTrue(r["summary"]["changed"], "the fixture pair should differ")
                for a in r["attention"]:
                    self.assertIn(a["why"], d)
                    self.assertIn(a["where"], d)
                for q in r["questions"]:
                    self.assertIn(q["question"], d)
                for g in r["gaps"]:
                    self.assertIn(g["why"], d)
                    if g["what"]:
                        self.assertIn("`%s`" % g["what"], d)
                n = len(re.findall(r"^\d+\. \*\*", d, re.M))
                self.assertEqual(n, len(r["attention"]))
                # each routine that changed, was added or was removed is named
                for key in ("textual", "graphical", "added", "removed"):
                    for c in r["logic"][key]:
                        self.assertIn("**%s**" % c["routine"], d)

    def test_draft_says_it_is_a_draft_and_dated(self):
        name, before, after = PAIRS[0]
        d = cd.draft(report_for(before, after, self.tmp), "2026-12-20")
        self.assertTrue(d.startswith("## 2026-12-20: "))
        self.assertIn("(draft)", d.splitlines()[0])
        self.assertIn("Draft for the engineer to edit", d)
        self.assertIn("does not say whether the change is right", d)
        # every attention item reads as a question
        for line in d.splitlines():
            if re.match(r"^\d+\. \*\*", line):
                self.assertIn("?", line)

    def test_plain_words_for_the_ai_change(self):
        d = cd.draft(report_for(os.path.join(FIX, "ai_change", "before"), os.path.join(FIX, "ai_change", "after"),
                                self.tmp), "2026-12-20")
        self.assertIn("removed: `contact GVL.bGuardInterlock`", d)
        self.assertIn("added: `contact GVL.bJogCmd`", d)
        self.assertIn("data type `ST_PressRecipe` changed: iStrokes INT -> SINT", d)
        self.assertIn("**PRG_Press** (ST): line 1-2 changed", d)

    def test_wording(self):
        """The draft's own words carry no word the wording lint keeps out of what users read."""
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import test_wording_lint as wl
        for name, before, after in PAIRS:
            with self.subTest(name):
                self.assertEqual(wl.wording_hits("draft", cd.draft(report_for(before, after, self.tmp))), [])

    def test_no_change(self):
        f = os.path.join(FIX, "codesys_diff", "Dosing_v1_PLCopen.xml")
        r = report_for(f, f, self.tmp)
        d = cd.draft(r, "2026-12-20")
        self.assertIn("No differences in what Rungstone compares", d)
        for g in r["gaps"]:
            self.assertIn(g["why"], d)

    def test_refuses_what_is_not_a_report(self):
        with self.assertRaises(SystemExit):
            cd.draft({"tool": "rungstone/diff_exports", "summary": {}})


class DraftCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-changelog-cli-")
        self.before, self.after = os.path.join(FIX, "ai_change", "before"), os.path.join(FIX, "ai_change", "after")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_same_as_from_saved_report(self):
        """changelog-draft compares once, exactly as what-changed does: drafting from what-changed --json gives the
        same text."""
        js = os.path.join(self.tmp, "wc.json")
        code, _, _ = rs("what-changed", self.before, self.after, "--json", "-o", js)
        self.assertEqual(code, 1)
        code, direct, _ = rs("changelog-draft", self.before, self.after, "--date", "2026-12-20")
        self.assertEqual(code, 1)
        code, saved, _ = rs("changelog-draft", "--report", js, "--date", "2026-12-20")
        self.assertEqual(code, 1)
        self.assertEqual(direct, saved)
        self.assertEqual(rs("changelog-draft", self.before, self.after, "--exit-zero")[0], 0)

    def test_writes_only_to_o_and_never_appends(self):
        out = os.path.join(self.tmp, "notes", "draft.md")
        self.assertEqual(rs("changelog-draft", self.before, self.after, "--date", "2026-12-20", "-o", out)[0], 1)
        with open(out, encoding="utf-8") as f:
            first = f.read()
        rs("changelog-draft", self.before, self.after, "--date", "2026-12-20", "-o", out)
        with open(out, encoding="utf-8") as f:
            self.assertEqual(f.read(), first)   # rewritten whole, not appended

    def test_refuses_existing_changelog(self):
        for name in ("CHANGELOG.md", "changelog.txt", "Change_Log.md"):
            with self.subTest(name):
                p = os.path.join(self.tmp, name)
                with open(p, "w", encoding="utf-8") as f:
                    f.write("# Changelog\n\nkeep me\n")
                code, _, err = rs("changelog-draft", self.before, self.after, "-o", p)
                self.assertEqual(code, 3, err)
                self.assertIn("never writes into a changelog", err)
                with open(p, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "# Changelog\n\nkeep me\n")
                code, _, err = rs("changelog-draft", "--report", p, "-o", os.path.join(self.tmp, "x.md"))
                self.assertEqual(code, 3, err)

    def test_refuses_input_folder_and_the_report(self):
        work = os.path.join(self.tmp, "work")
        shutil.copytree(os.path.join(FIX, "ai_change"), work)
        target = os.path.join(work, "after", "draft.md")
        code, _, err = rs("changelog-draft", os.path.join(work, "before"), os.path.join(work, "after"), "-o", target)
        self.assertEqual(code, 3, err)
        self.assertFalse(os.path.exists(target))
        js = os.path.join(self.tmp, "wc.json")
        rs("what-changed", self.before, self.after, "--json", "-o", js)
        with open(js, encoding="utf-8") as f:
            saved = f.read()
        code, _, err = rs("changelog-draft", "--report", js, "-o", js)
        self.assertEqual(code, 3, err)
        with open(js, encoding="utf-8") as f:
            self.assertEqual(f.read(), saved)

    def test_usage(self):
        self.assertEqual(rs("changelog-draft", self.before, self.after, "--date", "20-12-2026")[0], 2)
        self.assertEqual(rs("changelog-draft", "--report", "x.json", self.before, self.after)[0], 2)

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_git_mode_and_repository_untouched(self):
        repo = exports_repo(self.tmp)
        head = git(repo, "rev-parse", "HEAD")
        code, out, err = rs("changelog-draft", "--git", "HEAD~2", "HEAD", "--repo", repo, "--path", "plc",
                            "--date", "2026-12-20")
        self.assertEqual(code, 1, err)
        self.assertTrue(out.startswith("## 2026-12-20: HEAD~2 -> HEAD (draft)"))
        self.assertIn("`plc/Press_Cell.project`", out, "\n".join([
            git(repo, "ls-tree", "-r", "--name-only", "HEAD~2"), git(repo, "diff", "--name-status", "HEAD~2", "HEAD"),
            git(repo, "status", "--porcelain", "--ignored"), git(repo, "--version"),
            subprocess.run(["git", "config", "--show-origin", "--list"], capture_output=True, text=True).stdout]))
        self.assertEqual(git(repo, "status", "--porcelain", "--ignored"), "")
        self.assertEqual(git(repo, "rev-parse", "HEAD"), head)
        # inside the repository only its .rungstone/ folder may take the draft
        code, _, _ = rs("changelog-draft", "--git", "HEAD~1", "HEAD", "--repo", repo, "-o",
                        os.path.join(repo, "CHANGES.md"))
        self.assertEqual(code, 3)
        self.assertFalse(os.path.exists(os.path.join(repo, "CHANGES.md")))


def workflow_text():
    with open(WORKFLOW, encoding="utf-8") as f:
        return f.read()


def compare_step_script():
    """The shell of the workflow's compare step, exactly as GitHub would run it."""
    lines = workflow_text().splitlines()
    i = next(n for n, l in enumerate(lines) if l.strip() == "- name: Compare the base and head commits")
    j = next(n for n in range(i, len(lines)) if lines[n].strip() == "run: |")
    indent = len(lines[j]) - len(lines[j].lstrip()) + 2
    body = []
    for l in lines[j + 1:]:
        if l.strip() and len(l) - len(l.lstrip()) < indent:
            break
        body.append(l[indent:])
    return "\n".join(body) + "\n"


class WorkflowRules(unittest.TestCase):
    def test_permissions_pins_and_triggers(self):
        t = workflow_text()
        code = "\n".join(l for l in t.splitlines() if not l.lstrip().startswith("#"))
        self.assertIn("permissions:\n  contents: read\n", code)
        self.assertNotRegex(code, r":\s*write\b")
        self.assertNotIn("secrets.", code)
        self.assertNotIn("pull_request_target", code)
        self.assertNotIn("github-script", code)
        self.assertNotRegex(code, r"\bgh\s+(?:pr|issue|api)\b")
        uses = re.findall(r"uses:\s*(\S+)", code)
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", "pin every action by its full commit sha")
        self.assertEqual(code.count("persist-credentials: false"), code.count("actions/checkout@"))
        refs = re.findall(r"^\s*ref:\s*(\S+)", code, re.M)
        self.assertTrue(refs and all(re.match(r"^[0-9a-f]{40}$", r) for r in refs))
        # PR values reach the shell through env, never pasted into the script
        self.assertNotIn("${{", compare_step_script())


@unittest.skipUnless(HAS_GIT and HAS_BASH, "git and bash needed")
class RecipesRun(unittest.TestCase):
    """The workflow's compare step, the review loop and the hook, run on a local repository of fixtures."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-recipes-")
        self.repo = exports_repo(self.tmp)
        os.symlink(ROOT, os.path.join(self.tmp, "rungstone"))   # where the workflow checks Rungstone out

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_step(self, base, head):
        runner_temp = tempfile.mkdtemp(dir=self.tmp)
        summary = os.path.join(self.tmp, "summary-%s.md" % os.path.basename(runner_temp))
        open(summary, "w").close()
        env = {"PATH": os.environ.get("PATH", ""), "HOME": self.tmp, "BASE": git(self.repo, "rev-parse", base),
               "HEAD": git(self.repo, "rev-parse", head), "EXPORTS": "plc", "GITHUB_WORKSPACE": self.tmp,
               "RUNNER_TEMP": runner_temp, "GITHUB_STEP_SUMMARY": summary}
        script = os.path.join(self.tmp, "step.sh")
        with open(script, "w", encoding="utf-8") as f:
            f.write(compare_step_script())
        p = subprocess.run(["bash", "-e", script], env=env, capture_output=True, text=True, timeout=300)
        with open(summary, encoding="utf-8") as f:
            return p, f.read(), os.path.join(runner_temp, "rungstone-review")

    def test_workflow_step_with_changes(self):
        p, summary, out = self.run_step("HEAD~2", "HEAD")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)   # exit 1 (changes found) is a pass
        self.assertIn("Exit code 1.", summary)
        self.assertIn("## Needs the engineer's attention", summary)
        self.assertIn("## Could not read or compare", summary)
        self.assertNotIn("## Textual logic changes", summary)
        with open(os.path.join(out, "what-changed.md"), encoding="utf-8") as f:
            md = f.read()
        section = md[md.index("## Needs the engineer's attention"):md.index("## Textual logic changes")]
        self.assertIn(section.strip(), summary)
        self.assertTrue(os.path.isfile(os.path.join(out, "what-changed.html")))
        self.assertEqual(git(self.repo, "status", "--porcelain", "--ignored"), "")

    def test_workflow_step_without_export_changes(self):
        p, summary, out = self.run_step("HEAD~2", "HEAD~1")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("Exit code 0.", summary)

    def test_workflow_step_fails_on_other_codes(self):
        """Anything but 0 or 1 fails the job (here 3: a revision that does not exist)."""
        script = compare_step_script()
        self.assertIn("0|1) exit 0 ;;", script)
        env = {"PATH": os.environ.get("PATH", ""), "HOME": self.tmp, "BASE": "0" * 40, "HEAD": "f" * 40,
               "EXPORTS": "plc", "GITHUB_WORKSPACE": self.tmp, "RUNNER_TEMP": tempfile.mkdtemp(dir=self.tmp),
               "GITHUB_STEP_SUMMARY": os.path.join(self.tmp, "fail.md")}
        path = os.path.join(self.tmp, "fail.sh")
        with open(path, "w", encoding="utf-8") as f:
            f.write(script)
        p = subprocess.run(["bash", "-e", path], env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 1)
        self.assertIn("exited with 3", p.stdout)
        # 5 (internal error) fails too: the same case statement, run alone
        for code, want in ((0, 0), (1, 0), (2, 1), (3, 1), (4, 1), (5, 1)):
            case = script[script.index('case "$code" in'):script.index("esac") + 4]
            q = subprocess.run(["bash", "-c", "code=%d\n%s" % (code, case)], capture_output=True, text=True)
            self.assertEqual(q.returncode, want, code)

    def test_review_loop(self):
        out = os.path.join(self.tmp, "review")
        p = subprocess.run(["bash", LOOP, "HEAD~2..HEAD", "plc", out], cwd=self.repo, capture_output=True,
                           text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for c in (git(self.repo, "rev-parse", "--short", "HEAD~1"), git(self.repo, "rev-parse", "--short", "HEAD")):
            for suffix in (".md", ".html", "-changelog-draft.md"):
                self.assertTrue(os.path.isfile(os.path.join(out, c + suffix)), c + suffix)
        self.assertEqual(git(self.repo, "status", "--porcelain", "--ignored"), "")

    def test_hook_as_the_user_installs_it(self):
        hook = os.path.join(self.repo, ".git", "hooks", "post-commit")
        with open(HOOK, encoding="utf-8") as f:
            text = f.read()
        text = text.replace("RUNGSTONE=/path/to/rungstone-main/rungstone", "RUNGSTONE=%s" % os.path.join(ROOT, "rungstone"))
        with open(hook, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(hook, 0o755)
        with open(os.path.join(self.repo, "README.md"), "a") as f:
            f.write("more\n")
        git(self.repo, "commit", "-qam", "touch readme")
        c = git(self.repo, "rev-parse", "--short", "HEAD")
        for suffix in (".md", ".html", "-changelog-draft.md"):
            self.assertTrue(os.path.isfile(os.path.join(self.repo, ".rungstone", "reports", c + suffix)), suffix)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "?? .rungstone/")


if __name__ == "__main__":
    unittest.main()
