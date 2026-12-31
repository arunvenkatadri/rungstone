"""The pip package: what pyproject.toml puts in it, what its PyPI page says, and when it may be published.

Building needs the network, so CI builds the wheel and the sdist and runs tools/check_package.py on them
(.github/workflows/package.yml). These tests need neither.

python3 -m unittest discover -s tests -p 'test_packaging.py'
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(folder, name):
    spec = importlib.util.spec_from_file_location("packaging_" + name, os.path.join(ROOT, folder, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


check = load("tools", "check_package")


class PackageContents(unittest.TestCase):
    def test_samples_are_the_doctors_and_ours(self):
        listed = check.package_fixtures()
        self.assertEqual(check.minimal(check.doctor_fixtures(), listed), listed)
        for x in listed:
            self.assertTrue(os.path.exists(os.path.join(ROOT, x)), x)
            self.assertTrue(any(x == a or x.startswith(a + "/") for a in check.authored_folders()), x)

    def test_an_unlisted_or_needless_sample_is_found(self):
        self.assertEqual(check.minimal(["fixtures/a/x"], ["fixtures/a", "fixtures/b"]), ["fixtures/a"])
        self.assertEqual(check.minimal(["fixtures/a/x", "fixtures/c"], ["fixtures/a"]), ["fixtures/a", "fixtures/c"])

    def test_foreign_changed_and_missing_files_are_found(self):
        want = {"rungstone/cli.py", "fixtures/plc/a.st"}
        files = {"rungstone/cli.py": b"x", "rungstone/_bundle/fixtures/plc/customer.st": b"x",
                 "rungstone-0.0.0.dist-info/METADATA": b"m"}
        bad = "\n".join(check.file_problems("w", files, want, lambda f: b"y"))
        self.assertIn("customer.st does not belong", bad)
        self.assertIn("rungstone/cli.py differs", bad)
        self.assertIn("fixtures/plc/a.st is missing", bad)
        self.assertNotIn("METADATA", bad)

    def test_secrets_are_found_and_not_printed(self):
        # put together here so that this file holds nothing shaped like a secret
        samples = {"private key": "-----BEGIN RSA " + "PRIVATE KEY-----", "GitHub token": "gh" + "p_" + "a1" * 18,
                   "API key": "sk" + "-" + "a1" * 18, "PyPI token": "py" + "pi-" + "a1" * 18,
                   "assigned password": "pass" + "word = 'hunter2hunter2'", "e-mail address": "someone" + "@plant.com"}
        self.assertEqual(set(samples), set(check.SECRETS))
        for what, text in samples.items():
            bad = check.secret_problems("w", {"f": ("line\n" + text).encode()})
            self.assertTrue(any("line 2" in b and what in b for b in bad), what)
            self.assertNotIn(text, "\n".join(bad))

    def test_the_sources_hold_no_secrets(self):
        files = {}
        for top in ["rungstone", check.SCRIPTS] + check.package_fixtures() + ["PYPI.md", "pyproject.toml"]:
            top = os.path.join(ROOT, top)
            paths = [top] if os.path.isfile(top) else [os.path.join(d, n) for d, _, ns in os.walk(top) for n in ns
                                                       if not n.endswith(".pyc")]
            for p in paths:
                with open(p, "rb") as f:
                    files[os.path.relpath(p, ROOT)] = f.read()
        self.assertGreater(len(files), 80)
        self.assertEqual(check.secret_problems("source", files), [])

    def test_the_command_finds_its_scripts_inside_the_package(self):
        """The installed layout (rungstone/_bundle/), copied by hand, away from the repository."""
        tmp = tempfile.mkdtemp(prefix="rungstone-installed-")
        try:
            skip = shutil.ignore_patterns("__pycache__")
            shutil.copytree(os.path.join(ROOT, "rungstone"), os.path.join(tmp, "rungstone"), ignore=skip)
            bundle = os.path.join(tmp, "rungstone", "_bundle")
            shutil.copytree(os.path.join(ROOT, check.SCRIPTS), os.path.join(bundle, check.SCRIPTS), ignore=skip)
            os.makedirs(os.path.join(bundle, ".claude-plugin"))
            shutil.copy(os.path.join(ROOT, check.MANIFEST), os.path.join(bundle, check.MANIFEST))
            shutil.copytree(os.path.join(ROOT, "fixtures", "plc", "graphical"), os.path.join(tmp, "samples"))
            env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
            for argv, code, want in (
                    (["--version"], 0, check.version()),
                    (["diff", "samples/plcopen/Batch_v1.xml", "samples/plcopen/Batch_v2.xml"], 1, "Batch"),
                    (["experimental-plcopen", "roundtrip", "samples/plcopen/Batch_v1.xml", "--pou", "LD_Motor", "--out",
                      "draft.xml"], 0, "LD_Motor")):
                p = subprocess.run([sys.executable, "-m", "rungstone"] + argv, cwd=tmp, env=env, capture_output=True,
                                   text=True, encoding="utf-8", timeout=120)
                self.assertEqual(p.returncode, code, p.stdout + p.stderr)
                self.assertIn(want, p.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PyPIPage(unittest.TestCase):
    def test_wording(self):
        """The README's rules: the shared sentence, no prices, no claim words."""
        same, lint = load("tests", "test_same_words"), load("tests", "test_wording_lint")
        page, toml = read("PYPI.md"), read("pyproject.toml")
        self.assertIn(same.WHAT, same.flat(page))
        self.assertIn('description = "%s"' % same.WHAT, toml)
        for name, text in (("PYPI.md", page), ("pyproject.toml", toml)):
            self.assertEqual(lint.wording_hits(name, text) + lint.local_claim_hits(name, text), [])
            self.assertNotRegex(text, r"(?i)\$\s?\d|per (?:site|month|year)|\bbuy\b|\bprice|\bPro\b|\bCloud\b")
            self.assertNotRegex(text, r"(?i)\b(?:verified|certified|secure|guarante\w+|safe to|gemini)\b")
        self.assertIn("the AI provider processes the files the assistant reads", same.flat(page))

    def test_links_work_on_pypi(self):
        links = re.findall(r"\]\(([^)]+)\)", read("PYPI.md"))
        self.assertTrue(links)
        for link in links:
            self.assertTrue(link.startswith("https://github.com/arunvenkatadri/rungstone"), link)


class Workflows(unittest.TestCase):
    def code(self, name):
        return "\n".join(l for l in read(".github", "workflows", name).splitlines() if not l.lstrip().startswith("#"))

    def test_publishes_only_on_a_release_or_by_hand(self):
        code = self.code("publish-pypi.yml")
        self.assertEqual(code[code.index("\non:"):code.index("\npermissions:")].split(),
                         "on: release: types: [published] workflow_dispatch:".split())
        self.assertIn('[ "$GITHUB_REF_TYPE" = tag ]', code)
        self.assertIn('[ "$GITHUB_REF_NAME" = "v$version" ]', code)
        self.assertIn("git merge-base --is-ancestor HEAD origin/main", code)

    def test_trusted_publishing_and_nothing_more(self):
        code = self.code("publish-pypi.yml")
        self.assertNotIn("secrets.", code)
        self.assertNotRegex(code, r"(?i)password:|skip-existing")
        build, publish = code.split("\n  publish:\n")
        self.assertNotIn("id-token", build)
        self.assertIn("environment: pypi\n    permissions:\n      id-token: write\n", publish)
        self.assertEqual(re.findall(r":\s*write\b", code), [": write"])
        # the job that can publish runs no command of ours: it takes the checked files and uploads them
        self.assertNotIn("run:", publish)
        self.assertNotIn("checkout", publish)

    def test_every_action_is_pinned(self):
        for name in ("publish-pypi.yml", "package.yml"):
            uses = re.findall(r"uses:\s*(\S+)", self.code(name))
            self.assertTrue(uses)
            for u in uses:
                self.assertRegex(u, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", name)

    def test_the_check_publishes_nothing(self):
        code = self.code("package.yml")
        self.assertNotRegex(code, r":\s*write\b|secrets\.|pypi-publish|environment:")


if __name__ == "__main__":
    unittest.main()
