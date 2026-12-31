"""The GitHub Action (action.yml and run.sh), without GitHub: run.sh on every case in tests/action_cases.py.

.github/workflows/action.yml runs the action itself on the same cases.

python3 -m unittest discover -s tests -p 'test_action.py'
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), ROOT]

import action_cases  # noqa: E402
import action_summary  # noqa: E402

TOOLS = shutil.which("git") and shutil.which("bash")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def code(text):
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))


@unittest.skipUnless(TOOLS, "git and bash needed")
class RunScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-action-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_action(self, repo, base, head, exports="plc", action=ROOT, accept=""):
        """(return code, log, {output: value}, job summary)"""
        t = tempfile.mkdtemp(dir=self.tmp)
        out, summary = os.path.join(t, "output"), os.path.join(t, "summary")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": self.tmp, "RUNNER_TEMP": t, "GITHUB_OUTPUT": out,
               "GITHUB_STEP_SUMMARY": summary, "ACTION_PATH": action, "REPO": repo, "EXPORTS": exports, "BASE": base,
               "HEAD": head, "ACCEPT": accept}
        p = subprocess.run(["bash", os.path.join(ROOT, "run.sh")], env=env, cwd=self.tmp, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, encoding="utf-8", timeout=300)
        return p.returncode, p.stdout, dict(l.split("=", 1) for l in action_cases.slurp(out).splitlines()), \
            action_cases.slurp(summary)

    def one_case(self, case):
        repo = os.path.join(self.tmp, case)
        base, head = action_cases.make(case, repo)
        exports, accept = action_cases.inputs(case)
        rc, log, out, summary = self.run_action(repo, base, head, exports=exports, accept=accept)
        folder = out["report-folder"]
        return log, summary, action_cases.slurp(os.path.join(folder, "summary.md")), action_cases.check(
            case, "failure" if rc else "success", out.get("exit-code", ""), out.get("coverage", ""), folder), \
            action_cases.git(repo, "status", "--porcelain", "--ignored")

    def test_cases(self):
        cases = list(action_cases.CASES) + list(action_cases.ACCEPTED)
        with ThreadPoolExecutor(4) as pool:
            for case, (log, summary, kept, bad, left) in zip(cases, pool.map(self.one_case, cases)):
                with self.subTest(case):
                    self.assertEqual(bad, [], log)
                    self.assertEqual(summary, kept)
                    self.assertEqual(left, "")
                    self.check_log(log)
                    # a step that passes on something not compared says so beside its green check
                    self.assertEqual("::warning::" in log, case in action_cases.ACCEPTED, log)

    def test_changes_outside_the_exports_folder(self):
        """Which changed files outside the folder look like PLC exports, and that one accepted reason is not another."""
        dosing = [action_cases.slurp(p) for p in action_cases.PAIR]
        plc = {"line2/cut.xml": dosing[0][:900], "line2/Moved.xml": dosing[0], "a.ACD": "x\0", "line2/logic.st": "x := 1;",
               "line2/tags.csv": "Name;Address\nMotor;%Q0.0\n", "safety/s.splcproj": "<Project/>", "safety/conf.xml": "<a/>",
               "line2/x\n::notice::Safe to merge.L5X": "x"}
        other = {"pom.xml": "<project><a>1</a></project>", "src/main.c": "int x;", "docs/a.pdf": "x", "n.csv": "1,2\n3,4\n",
                 "notes.txt": "Call the electrician about the panel."}
        repo = os.path.join(self.tmp, "r")
        os.makedirs(repo)
        action_cases.git(repo, "init", "-q")
        action_cases.commit(repo, {"plc/Dosing.xml": dosing[0], "plc/Moved.xml": dosing[0]}, "0")
        os.remove(os.path.join(repo, "plc", "Moved.xml"))
        action_cases.commit(repo, dict(plc, **other, **{"plc/Dosing.xml": dosing[1]}), "1")
        base, head = (action_cases.git(repo, "rev-parse", x) for x in ("HEAD~1", "HEAD"))
        with ThreadPoolExecutor(3) as pool:
            got = list(pool.map(lambda w: self.run_action(repo, base, head, accept=w), ("", "outside", "safety,not-read no-change")))
        for (rc, log, out, summary), want in zip(got, (1, 0, 1)):
            self.assertEqual((rc, out["exit-code"], out["coverage"]), (want, "1", "partial"), log)
            self.check_log(log)
            self.assertNotIn("Safe to merge", summary)
            with open(os.path.join(out["report-folder"], "outside-exports.json"), encoding="utf-8") as f:
                found = json.load(f)
            self.assertEqual({k: sorted(v) for k, v in found.items()},
                             {"look_like_plc_exports": sorted(plc), "other": sorted(other)})

    def test_an_input_that_is_wrong(self):
        repo = os.path.join(self.tmp, "r")
        base, head = action_cases.make("no-change", repo)
        for kw in ({"accept": "no-change all"}, {"accept": "* no-change"}, {"exports": "/etc\n::error::Safe"},
                   {"exports": ":(bad)\n::error::Safe"}):
            rc, log, out, summary = self.run_action(repo, base, head, **kw)
            self.assertEqual(rc, 1, log)
            self.assertIn("not run", summary)
            self.assertNotIn("Safe", log)
        rc, log, out, summary = self.run_action(repo + "\n::error::Safe", base, head)
        self.assertEqual(rc, 1, log)
        self.assertNotIn("Safe", log)

    def check_log(self, log):
        """Every log line GitHub would take as a command is run.sh's own."""
        live, word = [], None
        for line in log.splitlines():
            m = re.match(r"\s*::([^:]+)::(.*)", line)
            if m and word is None:
                live.append(m.group(1))
                word = m.group(2) if m.group(1) == "stop-commands" else None
            elif m and m.group(1) == word:
                word = None
        self.assertIsNone(word, "commands were left off")
        self.assertLessEqual(set(live), {"stop-commands", "error", "warning"}, log)
        self.assertNotIn("::error::Safe", log)

    def test_a_command_in_the_log_is_not_obeyed(self):
        """Whatever Rungstone prints, no line of it reaches the runner as a command."""
        fake = os.path.join(self.tmp, "fake")
        report = {"summary": {"attention": "0\n## Safe to merge", "questions": True, "gaps": "none", "tags_added": 3},
                  "gaps": [], "files": [{"path": "a", "status": "changed"}], "inputs": [{"path": "a", "status": "read"}],
                  "coverage": {"status": "complete"}}
        action_cases.put(os.path.join(fake, "rungstone", "__main__.py"),
                         "import sys\nprint('::notice::Safe to merge\\n::stop-commands::x\\n::x::\\n::error::Safe', end='')\n"
                         "open(sys.argv[sys.argv.index('-o') + 1], 'w').write(%r)\nsys.exit(1)\n" % json.dumps(report))
        shutil.copy(os.path.join(ROOT, "action_summary.py"), fake)
        os.symlink(os.path.join(ROOT, "skills"), os.path.join(fake, "skills"))
        repo = os.path.join(self.tmp, "r")
        rc, log, out, summary = self.run_action(repo, *action_cases.make("change", repo), action=fake)
        self.assertEqual(rc, 0, log)
        self.assertIn("::notice::Safe to merge", log)
        with self.assertRaises(AssertionError):   # the check below does see such a line when commands are on
            self.check_log(re.sub(r"::stop-commands::rungstone-\w+", "", log))
        obeyed = re.sub(r"(?s)::stop-commands::(rungstone-\w+)\n.*?\n::\1::", "", log)
        self.assertNotIn("::", obeyed)
        # text where a count belongs is shown as "?"
        for line in ("| Needs the engineer's attention | ? |", "| Review questions | ? |", "| Files not read | ? |",
                     "| Tags added | 3 |"):
            self.assertIn(line, summary)
        self.assertNotIn("Safe to merge", summary)

    def test_commits_that_are_missing_or_unrelated(self):
        repo = os.path.join(self.tmp, "r")
        base, head = action_cases.make("change", repo)
        for b, h in (("", head), (base, ""), ("0" * 40, head), ("--help", head)):
            rc, log, out, summary = self.run_action(repo, b, h)
            self.assertEqual(rc, 1, log)
            self.assertIn("is not in this checkout", log)
            self.assertIn("not run", summary)
        action_cases.git(repo, "checkout", "-q", "--orphan", "other")
        action_cases.git(repo, "commit", "-qm", "unrelated")
        rc, log, out, summary = self.run_action(repo, action_cases.git(repo, "rev-parse", "HEAD"), head)
        self.assertEqual(rc, 1, log)
        self.assertIn("no common ancestor", summary)


class ActionFiles(unittest.TestCase):
    def test_summary_has_the_example_workflows_counts(self):
        """The action's table ends with the rows of the workflow to copy, in the same words."""
        text = read("examples", "ci", "rungstone-what-changed.yml")
        text = text[text.index("for label, keys in ("):text.index('print("| %s | %s |"')]
        self.assertEqual(re.findall(r'\("([^"]+)", \(', text), list(action_cases.LABELS))
        self.assertEqual([x for x, _ in action_summary.ROWS], list(action_cases.LABELS))
        self.assertEqual(re.findall(r'\("[^"]+", \(([^)]*?),?\)', text),
                         [", ".join('"%s"' % k for k in keys) for _, keys in action_summary.ROWS])
        self.assertEqual(action_summary.REASONS, action_cases.SAID)

    def test_safety_item_counts_unless_it_did_not_change(self):
        gap = lambda what, why, kind="safety_excluded": {"kind": kind, "what": what, "why": why}
        self.assertEqual(action_summary.safety_changed([
            gap("a", "x; unchanged (content not compared)"), gap("b", "x; present in both (not compared)"),
            gap("c", "x", "not_read")]), 0)
        self.assertEqual(action_summary.safety_changed([
            gap("a", "name (; unchanged (content not compared)); changed (content not compared)"), gap("b", "x; added"),
            gap("c", "x; removed"), gap("d", "x; changed or not, not known (content not compared)"), gap("d", "x")]), 4)

    def test_no_input_is_pasted_into_a_script(self):
        text = code(read("action.yml"))
        runs = re.findall(r"^\s*run:\s*(.*)$", text, re.M)
        self.assertEqual(runs, ['bash "$ACTION_PATH/run.sh"'])
        self.assertNotIn("${{", read("run.sh") + read("action_summary.py"))
        self.assertNotIn("secrets.", text)

    def test_pins_and_permissions(self):
        for name in (("action.yml",), ("examples", "ci", "rungstone-action.yml"), (".github", "workflows", "action.yml")):
            text = code(read(*name))
            uses = [u for u in re.findall(r"uses:\s*(\S+)", text) if u != "./"]
            for u in uses:
                if u != "arunvenkatadri/rungstone@FULL_COMMIT_SHA":   # the reader fills this in
                    self.assertRegex(u, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", name)
            self.assertNotIn("pull_request_target", text)
            self.assertNotRegex(text, r":\s*write\b|secrets\.")
            self.assertEqual(text.count("persist-credentials: false"), text.count("actions/checkout@"))
            if name != ("action.yml",):
                self.assertIn("permissions:\n  contents: read\n", text)

    def test_wording(self):
        import test_wording_lint as lint
        for name in (("action.yml",), ("run.sh",), ("action_summary.py",), ("examples", "ci", "rungstone-action.yml")):
            self.assertEqual(lint.wording_hits(name[-1], read(*name)) + lint.local_claim_hits(name[-1], read(*name)), [])


if __name__ == "__main__":
    unittest.main()
