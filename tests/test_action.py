"""The GitHub Action (action.yml and run.sh), without GitHub: run.sh on every case in tests/action_cases.py.

.github/workflows/action.yml runs the action itself on the same cases.

python3 -m unittest discover -s tests -p 'test_action.py'
"""
import base64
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
                    self.assertEqual("::notice::No changed file was recognised as a PLC export, and nothing was compared. "
                                     "Changed files looked at, by type and content: 3." in log, case == "no-change", log)

    def test_changes_outside_the_exports_folder(self):
        """Which changed files outside the folder look like PLC exports, and that one accepted reason is not another."""
        dosing = [action_cases.slurp(p) for p in action_cases.PAIR]
        plc = {"line2/Moved.xml": dosing[0], "a.ACD": "x\0", "line2/logic.st": "x := 1;",
               "line2/tags.csv": "Name;Address\nMotor;%Q0.0\n", "safety/s.splcproj": "<Project/>", "safety/conf.xml": "<a/>",
               "docs/plan.md": dosing[0], "docs/logo.png": dosing[0], "src/util.py": dosing[0], "old/Cell.L5X.bak": "x",
               "LICENSE": "FUNCTION_BLOCK FB_A\nVAR\nEND_VAR\nx := 1;\nEND_FUNCTION_BLOCK\n",
               "line2/x\n::notice::Safe to merge.L5X": "x"}
        unknown = {"line2/cut.xml": dosing[0][:900], "n.csv": "1,2\n3,4\n", "a.zip": "PK\3\4", "b.xyz": "x", "c.xml": "<Vendor><a/></Vendor>", "e.dat": "\0\1",
                   "part.md": "END_VAR\n", "docs/a.pdf": "%PDF-1.4", "f.txt": "0001 STR 00001\n0002 OUT 00500\n", "Data": "x",
                   "lfs.png": "version https://git-lfs.github.com/spec/v1\noid sha256:0\n"}
        other = {"pom.xml": '<project xmlns="http://maven.apache.org/POM/4.0.0"><a/></project>', "src/main.c": "int x;",
                 "docs/a.png": action_cases.png(7), "notes.txt": "Call the electrician about the panel on line two.",
                 "docs/howto.md": "# Timers\n\nA block with no code, to show the four words that every block has around its code.\n\n```\nFUNCTION_BLOCK FB_A\nVAR\nEND_VAR\nEND_FUNCTION_BLOCK\n```\n\nSet it.\n",
                 "src/gen.py": 'T = """\nFUNCTION_BLOCK FB_A\nVAR\nEND_VAR\nEND_FUNCTION_BLOCK\n"""\n', ".gitignore": "x\n"}
        repo = os.path.join(self.tmp, "r")
        os.makedirs(repo)
        action_cases.git(repo, "init", "-q")
        action_cases.commit(repo, {"plc/Dosing.xml": dosing[0], "plc/Moved.xml": dosing[0]}, "0")
        os.remove(os.path.join(repo, "plc", "Moved.xml"))
        action_cases.commit(repo, dict(plc, **unknown, **other, **{"plc/Dosing.xml": dosing[1]}), "1")
        base, head = (action_cases.git(repo, "rev-parse", x) for x in ("HEAD~1", "HEAD"))
        with ThreadPoolExecutor(3) as pool:
            got = list(pool.map(lambda w: self.run_action(repo, base, head, accept=w), ("", "outside, not-read", "safety,not-read")))
        for (rc, log, out, summary), want in zip(got, (1, 0, 1)):
            self.assertEqual((rc, out["exit-code"], out["coverage"]), (want, "1", "partial"), log)
            self.check_log(log)
            self.assertNotIn("Safe to merge", summary)
            with open(os.path.join(out["report-folder"], "not-compared.json"), encoding="utf-8") as f:
                found = json.load(f)
            self.assertEqual({k: sorted(v) for k, v in found.items()},
                             {"outside_exports": sorted(plc), "not_read": sorted(unknown), "not_recognised": sorted(other)})

    def test_an_export_under_any_name_is_seen(self):
        """Every PLC file of the fixtures, under the name of a document, a picture, a program or an archive."""
        sys.path.insert(0, action_summary.SCRIPTS)
        import input_files
        n = 0
        for where, _, names in sorted(os.walk(action_cases.FIX)):
            for name in sorted(names):
                if os.path.splitext(name)[1].lower() not in input_files.pp.PLC_EXT:
                    continue
                n += 1
                for as_name in ("x.md", "x.txt", "x.png", "x.json", "x.py", "x.html", "x.yml", "x.zip", "x.c", "LICENSE"):
                    copy = shutil.copy(os.path.join(where, name), os.path.join(self.tmp, "copy"))
                    self.assertNotEqual(action_summary.what_it_is(as_name, copy, input_files), action_summary.OTHER,
                                        (name, as_name))
        self.assertGreater(n, 100)

    def what(self, name, data):
        sys.path.insert(0, action_summary.SCRIPTS)
        import input_files
        copy = os.path.join(self.tmp, "copy")
        action_cases.put(copy, data)
        return action_summary.what_it_is(name, copy, input_files)

    def test_a_signature_is_not_the_file_type(self):
        """A picture, a PDF or an office file is one only when it is whole and nothing stands behind it."""
        st, l5x = action_cases.slurp(action_cases.FILL), action_cases.slurp(action_cases.MIXER)
        png, zipped = action_cases.png(1), action_cases.zipped
        types = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml"/></Types>'
        word = {"[Content_Types].xml": types, "_rels/.rels": "<a/>", "word/document.xml":
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'}
        odt = {"mimetype": "application/vnd.oasis.opendocument.text", "META-INF/manifest.xml": "<a/>", "content.xml":
               '<o:document-content xmlns:o="urn:oasis:names:tc:opendocument:xmlns:office:1.0"/>'}
        pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\nstartxref\n9\n%%EOF\n"
        for name, data in (("a.png", png), ("a.dat", png), ("a.pdf", pdf), ("a.docx", zipped(word)), ("a.odt", zipped(odt))):
            self.assertEqual(self.what(name, data), action_summary.OTHER, name)
        code = {"Cell.L5X": l5x}
        for name, data in (
                ("a.png", png + l5x.encode()), ("a.png", png + zipped(code)), ("a.png", png[:-4]), ("a.pdf", pdf + st.encode()),
                ("a.pdf", b"%PDF-1.4\n" + st.encode()), ("a.txt", "GIF89a\n" + st), ("a.txt", "(* aftyp *)\n" + st),
                ("a.inc", "wOFFSET_Base : WORD := 16#10;\n" + st), ("a.txt", "AC1015_Run := TRUE;\n" + st),
                ("a.docx", zipped(dict(word, **code))), ("a.odt", zipped(dict(odt, **code))), ("a.zip", zipped(code)),
                ("a.docx", zipped(dict(word, **{"word/document.xml": "<a/>"}))), ("a.docx", b"x" + zipped(word))):
            self.assertNotEqual(self.what(name, data), action_summary.OTHER, (name, data[:20]))

    def test_plain_reshaping_is_seen_through(self):
        st, l5x = action_cases.slurp(action_cases.FILL), action_cases.slurp(action_cases.MIXER)
        for name, data in (("a.md", " ".join(st.split())), ("a.ini", "(* one line *) " + " ".join(st.split())),
                           ("a.c", "".join("// %s\n" % l for l in st.splitlines())), ("a.ini", st.replace("\n", "\x0c")),
                           ("a.md", "The export:\n\n```xml\n%s\n```\n" % l5x), ("a.md", "Here.\n\n```\n%s\n```\n" % st)):
            self.assertEqual(self.what(name, data), action_summary.PLC, (name, data[:20]))

    def test_the_stated_limits(self):
        """What docs/review-every-commit.md says is not found. A case that is found one day moves to the test above."""
        st = action_cases.slurp(action_cases.FILL)
        for name, data in (("a.json", json.dumps({"export": base64.b64encode(st.encode()).decode()})),
                           ("a.yml", "lines:\n" + "".join("  - %s\n" % l for l in st.splitlines())),
                           ("a.ini", "[export]\n" + "".join("l=%s\n" % l for l in st.splitlines())),
                           ("a.py", "EXPORT = r'''%s'''\n" % st)):
            self.assertEqual(self.what(name, data), action_summary.OTHER, name)

    def test_other_exit_codes_fail(self):
        """A code the comparison cannot end with, and a repository Rungstone refuses (a partial clone)."""
        repo = os.path.join(self.tmp, "r")
        base, head = action_cases.make("change", repo)
        for n in (2, 3, 4, 5):
            fake = os.path.join(self.tmp, "fake%d" % n)
            action_cases.put(os.path.join(fake, "rungstone", "__main__.py"), "import sys\nsys.exit(%d)\n" % n)
            shutil.copy(os.path.join(ROOT, "action_summary.py"), fake)
            rc, log, out, summary = self.run_action(repo, base, head, action=fake, accept="outside safety not-read")
            self.assertEqual((rc, out["exit-code"], out["coverage"]), (1, str(n), "none"), log)
            self.assertIn("**Exit code %d: this is not a finished comparison.**" % n, summary)
        action_cases.git(repo, "config", "remote.origin.promisor", "true")
        rc, log, out, summary = self.run_action(repo, base, head)
        self.assertEqual((rc, out["exit-code"]), (1, "3"), log)

    def test_compares_from_the_merge_base(self):
        """A base branch that moved on after the pull request branched off is not shown as reversed."""
        repo = os.path.join(self.tmp, "r")
        base, head = action_cases.make("change", repo)
        action_cases.git(repo, "checkout", "-q", base)
        action_cases.commit(repo, {"plc/Late.L5X": action_cases.slurp(action_cases.MIXER)}, "base moved on")
        rc, log, out, summary = self.run_action(repo, action_cases.git(repo, "rev-parse", "HEAD"), head)
        self.assertEqual(rc, 0, log)
        self.assertNotIn("Late", action_cases.slurp(os.path.join(out["report-folder"], "what-changed.md")))
        self.assertIn("| Changed export files compared | 1 |", summary)

    def test_an_input_that_is_wrong(self):
        repo = os.path.join(self.tmp, "r")
        base, head = action_cases.make("no-change", repo)
        for kw in ({"accept": "safety all"}, {"accept": "* safety"}, {"accept": "no-change"}, {"exports": "/etc\n::error::Safe"},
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
        self.assertLessEqual(set(live), {"stop-commands", "error", "warning", "notice"}, log)
        self.assertNotIn("::error::Safe", log)

    def test_a_command_in_the_log_is_not_obeyed(self):
        """Whatever Rungstone prints, no line of it reaches the runner as a command."""
        fake = os.path.join(self.tmp, "fake")
        report = {"summary": {"attention": "0\n## Safe to merge", "questions": True, "gaps": "none", "tags_added": 3},
                  "gaps": [], "files": [{"path": "plc/Dosing.xml", "status": "changed"}],
                  "inputs": [{"path": "plc/Dosing.xml", "status": "read"}],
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
    def test_labels_and_reasons(self):
        self.assertEqual([x for x, _ in action_summary.ROWS], list(action_cases.LABELS))
        self.assertEqual(action_summary.REASONS, action_cases.SAID)

    def test_example_uses_the_action(self):
        """The workflow to copy has no comparison of its own, and sets only inputs the action has."""
        text = code(read("examples", "ci", "rungstone-what-changed.yml"))
        self.assertNotIn("run:", text)
        used = text[text.index("uses: arunvenkatadri/rungstone@"):]
        action = read("action.yml")
        known = re.findall(r"^  ([\w-]+):$", action[action.index("inputs:"):action.index("outputs:")], re.M)
        names = re.findall(r"^          ([\w-]+):", used, re.M)
        self.assertIn("exports", names)
        self.assertLessEqual(set(names), set(known))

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
        for name in (("action.yml",), ("examples", "ci", "rungstone-what-changed.yml"), (".github", "workflows", "action.yml")):
            text = code(read(*name))
            uses = [u for u in re.findall(r"uses:\s*(\S+)", text) if u != "./"]
            for u in uses:
                if u != "arunvenkatadri/rungstone@FULL_COMMIT_SHA":   # no release has the action yet: see the example
                    self.assertRegex(u, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", name)
            self.assertNotIn("pull_request_target", text)
            self.assertNotRegex(text, r":\s*write\b|secrets\.")
            self.assertEqual(text.count("persist-credentials: false"), text.count("actions/checkout@"))
            if name != ("action.yml",):
                self.assertIn("permissions:\n  contents: read\n", text)

    def test_wording(self):
        import test_wording_lint as lint
        for name in (("action.yml",), ("run.sh",), ("action_summary.py",), ("examples", "ci", "rungstone-what-changed.yml")):
            self.assertEqual(lint.wording_hits(name[-1], read(*name)) + lint.local_claim_hits(name[-1], read(*name)), [])


if __name__ == "__main__":
    unittest.main()
