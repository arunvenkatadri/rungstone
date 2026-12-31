"""The GitHub Action (action.yml and run.sh), without GitHub: run.sh on every case in tests/action_cases.py.

.github/workflows/action.yml runs the action itself on the same cases.

python3 -m unittest discover -s tests -p 'test_action.py'
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import action_cases  # noqa: E402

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

    def run_action(self, repo, base, head, exports="plc", action=ROOT):
        """(return code, log, {output: value}, job summary)"""
        t = tempfile.mkdtemp(dir=self.tmp)
        out, summary = os.path.join(t, "output"), os.path.join(t, "summary")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": self.tmp, "RUNNER_TEMP": t, "GITHUB_OUTPUT": out,
               "GITHUB_STEP_SUMMARY": summary, "ACTION_PATH": action, "REPO": repo, "EXPORTS": exports, "BASE": base,
               "HEAD": head}
        p = subprocess.run(["bash", os.path.join(ROOT, "run.sh")], env=env, cwd=self.tmp, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, encoding="utf-8", timeout=300)
        return p.returncode, p.stdout, dict(l.split("=", 1) for l in action_cases.slurp(out).splitlines()), \
            action_cases.slurp(summary)

    def test_cases(self):
        for case in action_cases.CASES:
            with self.subTest(case):
                repo = os.path.join(self.tmp, case)
                base, head = action_cases.make(case, repo)
                rc, log, out, summary = self.run_action(repo, base, head, "exprts" if case == "wrong-folder" else "plc")
                folder = out["report-folder"]
                self.assertEqual(action_cases.check(case, "failure" if rc else "success", out.get("exit-code", ""), folder),
                                 [], log)
                self.assertEqual(summary, action_cases.slurp(os.path.join(folder, "summary.md")))
                self.assertEqual(action_cases.git(repo, "status", "--porcelain", "--ignored"), "")
                self.check_log(log)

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
        self.assertLessEqual(set(live), {"stop-commands", "error"}, log)
        self.assertNotIn("::error::Safe", log)

    def test_a_command_in_the_log_is_not_obeyed(self):
        """Whatever Rungstone prints, no line of it reaches the runner as a command."""
        fake = os.path.join(self.tmp, "fake")
        action_cases.put(os.path.join(fake, "rungstone", "__main__.py"),
                         "import sys\nprint('::notice::Safe to merge\\n::stop-commands::x\\n::x::\\n::error::Safe', end='')\n"
                         "open(sys.argv[sys.argv.index('-o') + 1], 'w').write('{\"summary\": {\"attention\": "
                         "\"0\\\\n## Safe to merge\", \"questions\": true, \"gaps\": \"none\", \"tags_added\": 3}}')\nsys.exit(1)\n")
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
    def test_summary_is_the_example_workflows(self):
        """run.sh and the workflow to copy count the same things in the same words."""
        def table(text):
            text = text[text.index('for label, keys in ('):text.index('print("| %s | %s |"')]
            return re.sub(r"\s+", " ", text)
        self.assertEqual(table(read("run.sh")), table(read("examples", "ci", "rungstone-what-changed.yml")))
        self.assertEqual(re.findall(r'\(("[^"]+"), \(', table(read("run.sh"))), ['"%s"' % x for x in action_cases.LABELS])

    def test_no_input_is_pasted_into_a_script(self):
        text = code(read("action.yml"))
        runs = re.findall(r"^\s*run:\s*(.*)$", text, re.M)
        self.assertEqual(runs, ['bash "$ACTION_PATH/run.sh"'])
        self.assertNotIn("${{", read("run.sh"))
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
        for name in (("action.yml",), ("run.sh",), ("examples", "ci", "rungstone-action.yml")):
            self.assertEqual(lint.wording_hits(name[-1], read(*name)) + lint.local_claim_hits(name[-1], read(*name)), [])


if __name__ == "__main__":
    unittest.main()
