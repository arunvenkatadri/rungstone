"""Plugin layout checks that mirror the directory's blocking rules."""
import json
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = {".git", "__pycache__", "dist", ".rungstone"}


def files():
    for dp, dns, fns in os.walk(ROOT):
        dns[:] = [d for d in dns if d not in SKIP and not d.endswith("-workspace")]
        for fn in fns:
            if fn in SKIP:
                continue   # a git worktree's .git is a file pointing at the repository, not part of the plugin
            yield os.path.join(dp, fn)


class LayoutTests(unittest.TestCase):
    def test_manifest(self):
        m = json.load(open(os.path.join(ROOT, ".claude-plugin", "plugin.json")))
        self.assertEqual(m["name"], "rungstone")
        self.assertEqual(m["displayName"], "Rungstone")
        self.assertRegex(m["version"], r"^\d+\.\d+\.\d+$")
        self.assertTrue(m.get("license"))
        # directory edition (main): no hooks or local MCP server. Full edition (branch "full"): the historian
        # server is registered but off until the user sets its config in userConfig
        full = os.path.isdir(os.path.join(ROOT, "mcp"))
        self.assertEqual(list(m.get("mcpServers", {})), ["rungstone-historian"] if full else [])
        self.assertEqual(os.path.isdir(os.path.join(ROOT, "hooks")), full)
        self.assertFalse(os.path.exists(os.path.join(ROOT, ".mcp.json")))

    # File-count limits. History: the Claude directory's pre-submission checklist allows at most 512 files in a
    # plugin, and from the first commit (2026-10-19) this test applied that rule to the whole repo, because the
    # directory scanned main. Since PR #4 (2026-12-11) the directory scans only the generated `directory` branch,
    # which tools/build_directory.py writes and checks (MAX_FILES), so the 512 rule is tested on what it
    # writes, and the repo as a whole has a separate ceiling of 1024 files: our own choice, not a directory rule.
    # The other built editions (the .skill packages, Codex, Grok) have no documented file-count limit; their
    # builders refuse any file over 256 KiB, which the per-file check below covers for every file they package.
    REPO_FILE_CEILING = 1024   # our own choice (see above)

    def test_directory_edition_file_count(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("build_directory", os.path.join(ROOT, "tools", "build_directory.py"))
        bd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bd)
        self.assertEqual(bd.MAX_FILES, 512)
        shipped = bd.contents()
        self.assertLessEqual(len(shipped), 512, "the directory edition holds more than 512 files")

    def test_repo_limits(self):
        fs = [f for f in files() if not f.endswith(".pyc")]
        self.assertLess(len(fs), self.REPO_FILE_CEILING, "the repo holds more files than our own ceiling")
        for f in fs:
            self.assertNotIn(os.path.basename(f), (".DS_Store", "Thumbs.db"), f)
            self.assertFalse(os.path.islink(f), f)
            self.assertLessEqual(os.path.getsize(f), 256 * 1024, "%s > 256 KiB" % f)

    def test_readme_and_license(self):
        words = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read().split()
        self.assertGreaterEqual(len(words), 40)
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "LICENSE")))

    def test_commands_frontmatter(self):
        cdir = os.path.join(ROOT, "commands")
        names = sorted(f[:-3] for f in os.listdir(cdir) if f.endswith(".md"))
        self.assertEqual(names, sorted(["understand", "translate", "verify", "dependencies", "portability", "check", "diff", "review", "what-changed", "changelog-draft", "git-diff", "tests", "migrate", "hmi", "alarms",
                                        "troubleshoot", "pid", "report", "workbench", "export", "motion"]))
        for n in names:
            t = open(os.path.join(cdir, n + ".md"), encoding="utf-8").read()
            self.assertTrue(re.match(r"^---\ndescription: .+\n", t), n)

    def test_skills(self):
        sdir = os.path.join(ROOT, "skills")
        for name in os.listdir(sdir):
            p = os.path.join(sdir, name, "SKILL.md")
            self.assertTrue(os.path.isfile(p), p)
            t = open(p, encoding="utf-8").read()
            m = re.match(r"^---\nname: (\S+)\ndescription: (.+?)\n(?:\w[\w-]*:.*\n)*---\n", t)
            self.assertTrue(m, name)
            self.assertEqual(m.group(1), name)
            self.assertLessEqual(len(m.group(2)), 1024)
            self.assertNotRegex(m.group(2), r"[<>]")
            self.assertLess(t.count("\n"), 500, name)
            self.assertIn("Non-negotiable rules", t, name)
            self.assertIn("simulated, not hardware-tested", " ".join(t.split()), name)

    def test_shared_in_sync(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "sync_shared.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "hooks")), "full edition only")
    def test_hooks_json(self):
        h = json.load(open(os.path.join(ROOT, "hooks", "hooks.json")))
        for ev, groups in h["hooks"].items():
            for g in groups:
                for hk in g["hooks"]:
                    script = re.search(r"hooks/scripts/(\w+\.py)", hk["command"]).group(1)
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, "hooks", "scripts", script)), script)


if __name__ == "__main__":
    unittest.main()
