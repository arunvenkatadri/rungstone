"""Wording lint: Rungstone never claims more than it did.

Words that promise an outcome nobody checked are kept out of everything a user reads: skills,
commands, references, docs, the workbench, manifests, the skills-only directory edition as built, and
the MANIFEST.md an export writes. A forbidden word is allowed only as a quoted rule, i.e. wrapped in
quotes on its own (Never write "verified"). Anything else is reworded, not given an exception.

Allowed wording: "simulated, not hardware-tested", "emulated on PRODUCT VERSION, not hardware-tested",
"approved by ENGINEER NAME", "signed off by ENGINEER NAME".

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARED = os.path.join(ROOT, "skills", "rungstone-plc", "scripts", "_shared")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LINT = _load("directory_lint_for_wording", os.path.join(ROOT, "tests", "test_directory_lint.py"))

FORBIDDEN = ("verified", "certified", "validated", "guaranteed", "safe to load", "production-ready",
             "compliant", "approved by Rungstone", "approved by Extelligence")
OPEN_QUOTE = "[\"'“‘]"
CLOSE_QUOTE = "\\\\?[\"'”’]"
# A forbidden phrase, unless the phrase alone sits inside quotes ("verified", \"verified\", 'verified').
WORDING = re.compile(r"(?<!%s)\b(?:%s)\b(?!%s)" % (OPEN_QUOTE, "|".join(re.escape(w).replace(r"\ ", r"\s+")
                                                                      for w in FORBIDDEN), CLOSE_QUOTE), re.I)


def wording_hits(name, text):
    return ["%s:%d [%s] %s" % (name, n, m.group(0), line.strip()[:120])
            for n, line in enumerate(text.splitlines(), 1) for m in WORDING.finditer(line)]


def run(script, *args, cwd=None):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, cwd=cwd,
                       timeout=120)
    return p.returncode, p.stdout, p.stderr


class WordingLintTests(unittest.TestCase):
    def test_rule_bites(self):
        for bad in ("Behavior verified on the simulator.", "A certified tool", "VALIDATED", "guaranteed to work",
                    "safe  to load", "Production-ready code", "IEC compliant", "approved by Rungstone",
                    "approved by Extelligence", "never verified"):
            self.assertTrue(WORDING.search(bad), bad)
        for ok in ('Never write "verified".', "never say \\\"certified\\\"", "'validated' is banned",
                   "simulated, not hardware-tested", "approved by J. Smith", "signed off by J. Smith",
                   "verify", "verification", "validation", "unverifiable"):
            self.assertFalse(WORDING.search(ok), ok)

    def test_repo_text(self):
        found = []
        for path in LINT.checked_files():
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                found += wording_hits(path, f.read())
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_directory_edition_as_built(self):
        found = []
        for path, data in LINT.BUILD.contents().items():
            if path.endswith(LINT.TEXT_EXT) or os.path.basename(path) == "LICENSE":
                found += wording_hits(path, data.decode("utf-8"))
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_export_manifest(self):
        st, ex = os.path.join(SHARED, "state.py"), os.path.join(SHARED, "export.py")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run(st, "init", "--name", "t", cwd=d)[0], 0)
            f = os.path.join(d, "out.scl")
            with open(f, "w") as fh:
                fh.write("// draft\n")
            run(st, "output", f, cwd=d)
            code, out, err = run(ex, f, cwd=d)
            self.assertEqual(code, 0, out + err)
            with open(os.path.join(json.loads(out)["folder"], "MANIFEST.md"), encoding="utf-8") as fh:
                manifest = fh.read()
        self.assertEqual(wording_hits("MANIFEST.md", manifest), [])


if __name__ == "__main__":
    unittest.main()
