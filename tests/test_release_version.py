"""The release version is recorded once, in .claude-plugin/plugin.json, and every place that names it agrees.

What reads or names the version, and what this test checks for each:
- .claude-plugin/plugin.json `version`: the one place it is set (semantic version, checked here and in test_layout).
- .github/workflows/directory.yml: the release gate reads plugin.json's version, compares the `v<version>` tag with
  it, and refuses changed content under a version the `directory` branch already has.
- tools/build_directory.py: the directory edition's manifest keeps plugin.json's version.
- tools/build_codex.py: the Codex manifest, its README and the zip name `rungstone-codex-<version>.zip`.
- tools/build_grok.py: the Grok README and the zip name `rungstone-grok-<version>.zip`; the package also ships
  docs/grok-bot.md as GROK_BOT.md, whose download link names a release by version.
- rungstone/cli.py: `--version` and `doctor` (checked in test_cli.test_version).
- docs/releases/<version>.md: the release notes of the version being released.
The .skill packages (tools/build_skills.py) carry no version. The `full` branch keeps its own plugin.json and
historian server version; it is not on main, so it is not checked here.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def version():
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        return json.load(f)["version"]


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def build(tool):
    p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", tool)], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


class ReleaseVersionTests(unittest.TestCase):
    def test_version_is_semantic(self):
        self.assertRegex(version(), r"^\d+\.\d+\.\d+$")

    def test_release_gate_reads_plugin_json(self):
        wf = read(".github", "workflows", "directory.yml")
        self.assertIn('json.load(open(".claude-plugin/plugin.json"))["version"]', wf)
        self.assertIn('"$GITHUB_REF_NAME" = "v$version"', wf)
        self.assertIn('tags: ["v*"]', wf)

    def test_directory_manifest_keeps_the_version(self):
        spec = importlib.util.spec_from_file_location("build_directory", os.path.join(ROOT, "tools", "build_directory.py"))
        bd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bd)
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), "rb") as f:
            shipped = json.loads(bd.manifest(f.read()).decode("utf-8"))
        self.assertEqual(shipped["version"], version())

    def test_codex_package_names_the_version(self):
        out = build("build_codex.py")
        v = version()
        self.assertIn("rungstone-codex-%s.zip" % v, out)
        base = os.path.join(ROOT, "dist", "codex")
        with open(os.path.join(base, "rungstone", ".codex-plugin", "plugin.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["version"], v)
        with open(os.path.join(base, "rungstone", "README.md"), encoding="utf-8") as f:
            self.assertIn("Version %s." % v, f.read())
        self.assertEqual(sorted(n for n in os.listdir(base) if n.endswith(".zip")), ["rungstone-codex-%s.zip" % v])

    def test_grok_package_names_the_version(self):
        out = build("build_grok.py")
        v = version()
        self.assertIn("rungstone-grok-%s.zip" % v, out)
        z = zipfile.ZipFile(os.path.join(ROOT, "dist", "grok", "rungstone-grok-%s.zip" % v))
        self.assertIn("Version %s." % v, z.read("rungstone/README.md").decode("utf-8"))
        self.assertEqual(self.release_versions(z.read("rungstone/GROK_BOT.md").decode("utf-8")), {v})

    @staticmethod
    def release_versions(text):
        """Every version a release download link or a package file name in `text` names."""
        found = set(re.findall(r"/releases/download/v(\d+\.\d+\.\d+)/", text))
        found.update(re.findall(r"rungstone-(?:grok|codex)-(\d+\.\d+\.\d+)\.zip", text))
        return found

    def test_docs_name_only_this_release(self):
        """A download link or package name in the README, the docs (release notes of past versions aside) or an
        example must name the version being released, so no guide points at an older package."""
        v = version()
        self.assertEqual(self.release_versions(read("docs", "grok-bot.md")), {v})
        paths = [os.path.join(ROOT, "README.md")]
        for top in ("docs", "examples", "commands", "skills", "editions"):
            for dp, dns, fns in os.walk(os.path.join(ROOT, top)):
                dns[:] = [d for d in dns if d not in ("releases", "benchmarks", "__pycache__")]
                paths += [os.path.join(dp, fn) for fn in fns if fn.endswith((".md", ".yml", ".yaml", ".txt"))]
        for p in paths:
            with open(p, encoding="utf-8") as f:
                found = self.release_versions(f.read())
            self.assertLessEqual(found, {v}, os.path.relpath(p, ROOT))

    def test_release_notes_for_this_version(self):
        v = version()
        notes = read("docs", "releases", "%s.md" % v)
        self.assertTrue(notes.startswith("# Rungstone %s\n" % v), notes[:80])
        index = read("docs", "releases", "README.md")
        self.assertIn("(%s.md)" % v, index)


if __name__ == "__main__":
    unittest.main()
