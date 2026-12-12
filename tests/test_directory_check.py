"""tools/directory_check.py, the CI check that reads the directory edition the way the plugin directory does.

Calibration: run against the directory-branch commits the portal refused, it must flag every file the portal
named. Those commits are on the `directory` branch; the CI checkout has full history, a local shallow clone may
not, and then those tests are skipped.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CHECK = _load("directory_check", os.path.join(ROOT, "tools", "directory_check.py"))
BUILD = _load("build_directory_for_check", os.path.join(ROOT, "tools", "build_directory.py"))

SKILL_FILES = ("skills/rungstone-plc/SKILL.md", "skills/rungstone-hmi-scada/SKILL.md", "skills/rungstone-ops/SKILL.md")
# Directory-branch commit refused by the portal -> the files its refusal named.
REFUSED = {
    "2166379": ("README.md", "PRIVACY.md") + SKILL_FILES,
    "778ce96": ("README.md", "PRIVACY.md") + SKILL_FILES,
    "f85906f": ("skills/rungstone-hmi-scada/references/ignition.md",
                "skills/rungstone-hmi-scada/references/output-formats.md",
                "skills/rungstone-plc/SKILL.md",
                "skills/rungstone-plc/references/openplc.md",
                "skills/rungstone-plc/references/iec61499.md"),
}


def have(rev):
    return subprocess.run(["git", "cat-file", "-e", rev + "^{commit}"], cwd=ROOT, capture_output=True).returncode == 0


class CalibrationTests(unittest.TestCase):
    def test_flags_every_file_the_portal_named(self):
        tried = 0
        for rev, named in REFUSED.items():
            if not have(rev):
                continue
            tried += 1
            flagged = {f.path for f in CHECK.run_checks(ROOT, rev) if f.level == "error"}
            self.assertEqual(sorted(set(named) - flagged), [], "refused %s: named files the check misses" % rev)
        if not tried:
            self.skipTest("refused directory commits not in this clone")


class EditionTests(unittest.TestCase):
    def test_built_edition_has_no_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            BUILD.write_tree(tmp)
            errors = [str(f) for f in CHECK.run_checks(tmp, None) if f.level == "error"]
        self.assertEqual(errors, [], "\n" + "\n".join(errors))


class RuleTests(unittest.TestCase):
    """Each rule bites on the examples the refusal pages gave."""

    def flag(self, text, path="skills/x/SKILL.md"):
        files = {path: text.encode(), ".claude-plugin/plugin.json": b'{"name": "rungstone"}'}
        return {f.rule for f in CHECK.scan_text(files) if f.path == path and f.level == "error"}

    def test_examples_from_the_refusals(self):
        for sample in ("pip install x", "npm i", "curl -L x", "$TOKEN", "${HOME}", ".mcp.json", "see https://x.y",
                       "www.example.com", "me@example.com", "SessionStart", "CLAUDE.md", "--allowedTools",
                       "it&#39;s", "window.top", "${user_config.name}", "download it", "the code.py file",
                       "com.inductiveautomation.perspective", "meta.name", "broken_link", "[a][ref]",
                       "Needs the Rungstone MCP server", "Rungstone has no servers", "run claude -p 'x'",
                       "listed in the Claude plugin directory"):
            self.assertTrue(self.flag(sample), sample)

    def test_plain_text_passes(self):
        for sample in ("Read the rung and name each tag.", "See [the pitfalls](references/x.md).",
                       "The OPC server exposes the tags.", "imu['a']['x'] < -10"):
            files = {"skills/x/references/x.md": b"x\n"}
            found = {f.rule for f in CHECK.scan_text(dict(files, **{"skills/x/SKILL.md": sample.encode(),
                     ".claude-plugin/plugin.json": b'{"name": "rungstone"}'})) if f.level == "error"}
            self.assertEqual(found, set(), sample)

    def test_readme_may_hold_addresses_but_not_install_steps(self):
        files = {"README.md": b"See https://example.com.\n", ".claude-plugin/plugin.json": b'{"name": "r"}'}
        self.assertEqual([f for f in CHECK.scan_text(files) if f.level == "error"], [])
        files["README.md"] = b"Install it with npm.\n"
        self.assertTrue([f for f in CHECK.scan_text(files) if f.level == "error"])


if __name__ == "__main__":
    unittest.main()
