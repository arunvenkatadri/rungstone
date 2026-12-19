"""Tests for the non-Claude packages: tools/build_codex.py and tools/build_grok.py."""
import os
import subprocess
import sys
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build(tool):
    p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", tool)], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


class PackageTests(unittest.TestCase):
    def test_grok_package(self):
        build("build_grok.py")
        out = os.path.join(ROOT, "dist", "grok")
        zips = [f for f in os.listdir(out) if f.endswith(".zip")]
        self.assertEqual(len(zips), 1)
        names = zipfile.ZipFile(os.path.join(out, zips[0])).namelist()
        for skill in ("rungstone-plc", "rungstone-hmi-scada", "rungstone-ops"):
            self.assertIn("rungstone/skills/%s/SKILL.md" % skill, names)
        self.assertIn("rungstone/GROK_BOT.md", names)
        self.assertFalse([n for n in names if "/hooks/" in n or n.endswith(".mcp.json")])
        with open(os.path.join(out, "rungstone", "skills", "rungstone-plc", "scripts", "_shared", "workbench", "server.py")) as f:
            self.assertIn('DEFAULT_APP = "grok"', f.read())
        with open(os.path.join(out, "rungstone", "skills", "rungstone-plc", "SKILL.md")) as f:
            text = f.read()
        self.assertNotIn("CLAUDE_SKILL_DIR", text)
        self.assertIn("<skill-dir>", text)

    def test_codex_package_still_codex(self):
        build("build_codex.py")
        with open(os.path.join(ROOT, "dist", "codex", "rungstone", "skills", "rungstone-plc", "scripts", "_shared",
                               "workbench", "server.py")) as f:
            self.assertIn('DEFAULT_APP = "codex"', f.read())


# The experimental draft writers are reached only through `python3 -m rungstone experimental-...`. Nothing that
# a packaged skill edition carries may hold them, so an assistant running a skill cannot find or run them.
WRITER_MARKERS = ("l5x_rung_draft", "plcopen_draft", "l5x_rungs", "plcopen_new", "UNTESTED DRAFT written by Rungstone")


def writer_hits(names, read):
    hits = []
    for n in names:
        base = os.path.basename(n)
        if any(m in base for m in WRITER_MARKERS[:4]):
            hits.append(n)
        elif base.endswith((".py", ".md", ".json", ".txt")):
            text = read(n)
            if any(m in text for m in WRITER_MARKERS):
                hits.append(n)
    return hits


class ExperimentalWritersStayOutOfPackages(unittest.TestCase):
    def test_skill_folders_hold_no_writer(self):
        names = []
        for dp, _dns, fns in os.walk(os.path.join(ROOT, "skills")):
            names += [os.path.join(dp, f) for f in fns if "__pycache__" not in dp]

        def read(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read()
        self.assertEqual(writer_hits(names, read), [])

    def test_no_packaged_edition_holds_a_writer(self):
        build("build_skills.py")
        build("build_codex.py")
        build("build_grok.py")
        zips = [os.path.join(ROOT, "dist", f) for f in os.listdir(os.path.join(ROOT, "dist")) if f.endswith(".skill")]
        for sub in ("codex", "grok"):
            d = os.path.join(ROOT, "dist", sub)
            zips += [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".zip")]
        self.assertGreaterEqual(len(zips), 5)
        for z in zips:
            with zipfile.ZipFile(z) as zf:
                hits = writer_hits(zf.namelist(), lambda n: zf.read(n).decode("utf-8", "replace"))
            self.assertEqual(hits, [], z)

    # Residual of the re-review: the Claude Code plugin installs from the repository root, so its copy holds
    # rungstone/experimental; the docs must say so, and no skill, command or reference text may lead there.
    MENTIONS = ("experimental-l5x-rungs", "experimental-plcopen", "rungstone/experimental", "rungstone.experimental",
                "l5x_rungs", "plcopen_new", "l5x_rung_draft", "plcopen_draft", "UNTESTED DRAFT produced by Rungstone")
    TEXT = (".md", ".json", ".txt", ".yaml", ".yml", ".toml")

    def mentions(self, names, read):
        return [n for n in names if n.endswith(self.TEXT) and any(m in read(n) for m in self.MENTIONS)]

    def test_docs_say_the_plugin_copy_holds_the_experimental_writers(self):
        with open(os.path.join(ROOT, "docs", "no-ai-mode.md"), encoding="utf-8") as f:
            text = " ".join(f.read().split())
        self.assertIn("The Claude Code plugin installs from the repository root, so its installed copy holds "
                      "`rungstone/experimental/`", text)

    def test_no_skill_command_or_reference_text_in_any_edition_mentions_the_writers(self):
        def read_file(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                return f.read()
        # the Claude Code plugin, installed from the repository root: its manifests, commands and skills
        plugin = [os.path.join(ROOT, ".claude-plugin", f) for f in os.listdir(os.path.join(ROOT, ".claude-plugin"))]
        plugin += [os.path.join(ROOT, "commands", f) for f in os.listdir(os.path.join(ROOT, "commands"))]
        for dp, _dns, fns in os.walk(os.path.join(ROOT, "skills")):
            plugin += [os.path.join(dp, f) for f in fns]
        self.assertGreater(len(plugin), 20)
        self.assertEqual(self.mentions(plugin, read_file), [])
        # the directory edition
        build("build_directory.py")
        tree = []
        for dp, _dns, fns in os.walk(os.path.join(ROOT, "dist", "directory")):
            tree += [os.path.join(dp, f) for f in fns]
        self.assertTrue(tree)
        self.assertEqual(self.mentions(tree, read_file), [])
        # the .skill, Codex and Grok packages
        build("build_skills.py")
        build("build_codex.py")
        build("build_grok.py")
        zips = [os.path.join(ROOT, "dist", f) for f in os.listdir(os.path.join(ROOT, "dist")) if f.endswith(".skill")]
        for sub in ("codex", "grok"):
            d = os.path.join(ROOT, "dist", sub)
            zips += [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".zip")]
        self.assertGreaterEqual(len(zips), 5)
        for z in zips:
            with zipfile.ZipFile(z) as zf:
                self.assertEqual(self.mentions(zf.namelist(), lambda n: zf.read(n).decode("utf-8", "replace")), [], z)


if __name__ == "__main__":
    unittest.main()
