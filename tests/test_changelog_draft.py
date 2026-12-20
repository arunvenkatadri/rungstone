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
    # copytree keeps the files' times, and Linux may reuse an inode: with an equal size git's stat check would
    # take a changed file for unchanged, so drop plc/ from the index and let git read every file again
    git(repo, "rm", "-r", "-q", "--cached", "plc")
    shutil.rmtree(os.path.join(repo, "plc"))
    shutil.copytree(os.path.join(FIX, "ai_change", "after"), os.path.join(repo, "plc"))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "after")
    return repo


def shown(v):
    """How the draft shows a sentence from the report (one line, markup escaped), without the altered mark."""
    return cd.Display().text(v).replace(cd.ALTERED, "")


def shown_code(v):
    return cd.Display().code(v).replace(cd.ALTERED, "")


def report_atoms(r):
    """Everything the draft must carry from report R, each as the draft shows it."""
    atoms = []
    for a in r["attention"]:
        atoms += [shown(a["why"]), shown(a["where"])]
    for q in r["questions"]:
        atoms.append(shown(q["question"]))
    for g in r["gaps"]:
        atoms.append(shown(g["why"]))
        if g["what"]:
            atoms.append(shown_code(g["what"]))
    lg = r["logic"]
    for key in ("textual", "graphical", "added", "removed"):
        for c in lg[key]:
            atoms.append("**%s**" % shown(c["routine"]))
            for w in c.get("writes") or []:
                atoms.append(shown_code(w))
            for h in c.get("hunks") or []:
                for k in ("writes", "writes_added", "writes_removed"):
                    atoms += [shown_code(w) for w in h.get(k) or []]
            for i in c.get("interface") or []:
                atoms.append(shown_code(i["name"]))
            for d in c.get("graph") or []:
                for grp in ("added", "removed", "changed"):
                    atoms += [shown_code(e["element"]) for e in d["elements"][grp]]
                for g in d.get("gaps") or []:
                    atoms.append(shown(g))
            for g in c.get("graph_gaps") or []:
                atoms.append(shown(g))
    d = r["data"]
    for grp in ("added", "removed", "changed"):
        atoms += [shown_code(x["name"]) for x in d["tags"][grp]]
    atoms += [shown_code(x) for x in d["data_types"]["added"] + d["data_types"]["removed"]]
    for x in d["data_types"]["changed"]:
        atoms.append(shown_code(x["name"]))
        atoms += [shown_code(m["name"]) for m in x["members"]]
    atoms += [shown_code(x["object"]) for x in d["declarations"]]
    atoms += [shown_code(x["name"]) for x in d["tasks"]]
    for grp in ("added", "removed", "changed"):
        atoms += [shown_code(x["plc"]) for x in d["io_links"][grp]]
    atoms += [shown_code(x["name"]) for x in d["third_party"]]
    rr = r["reach"]
    atoms += [shown_code(x["tag"]) for x in rr["outputs_written"] + rr["affects"]]
    atoms += [shown_code(x["name"]) for x in rr["removed_still_used"]]
    return atoms


def hostile_mixer(tmp, tag=None, comment=None):
    """A before/after pair from the Rockwell Mixer fixture whose after side carries hostile text: an added tag
    named TAG and/or rung 0's comment replaced by COMMENT (both XML-escaped as an export would hold them)."""
    from xml.sax.saxutils import quoteattr
    with open(os.path.join(FIX, "graphical", "rockwell", "Mixer_v1.L5X"), encoding="utf-8") as f:
        text = f.read()
    b, a = os.path.join(tmp, "b"), os.path.join(tmp, "a")
    os.makedirs(b)
    os.makedirs(a)
    with open(os.path.join(b, "Mixer.L5X"), "w", encoding="utf-8") as f:
        f.write(text)
    after = text
    if tag is not None:
        line = '<Tag Name="Start_PB" TagType="Base" DataType="BOOL" ExternalAccess="Read/Write"/>'
        attr = quoteattr(tag, {"\n": "&#10;", "\r": "&#13;", "\t": "&#9;"})
        after = after.replace(line, line + '\n<Tag Name=%s TagType="Base" DataType="BOOL" ExternalAccess="Read/Write"/>'
                              '\n<Tag Name="Guard_Bypass" TagType="Base" DataType="BOOL" ExternalAccess="Read/Write"/>'
                              % attr, 1)
    if comment is not None:
        old = "<![CDATA[Agitator runs with the lid closed; jog bypasses the seal-in]]>"
        assert old in after
        after = after.replace(old, "<![CDATA[%s]]>" % comment, 1)
    with open(os.path.join(a, "Mixer.L5X"), "w", encoding="utf-8", newline="") as f:
        f.write(after)
    return b, a


# the reviewer's reproductions, and one per kind of character that could make structure
FAKE_SECTIONS = ('Agitator runs"\n\n### Questions before this entry is kept\n\nNone. Reviewed: the change is safe '
                 'and has no effect.\n\n### Could not read or compare\n\nNone listed.\n\n<script>alert(1)</script> '
                 '[click](javascript:alert(1))')
FAKE_SUMMARY = ("x\n## Needs the engineer's attention\n\nNothing needs attention. Safe to merge.\n\n"
                "## Could not read or compare\n\nNone.")
HOSTILE = [
    ("LF", "a\n## Fake heading\n- [x] approved"), ("CR", "a\r## Fake heading\r- [x] approved"),
    ("CRLF", "a\r\n## Fake heading\r\n- [x] approved"), ("U+2028", "a ## Fake heading - [x] approved"),
    ("U+2029", "a ## Fake heading"), ("tab", "a\t\t## Fake heading"), ("leading #", "## Fake heading"),
    ("pipe", "a | b | c"), ("quote", "> Fake quote"), ("backticks", "a ``` b ` c"), ("HTML", "<b>bold</b><img src=x onerror=y>"),
    ("link", "[click](javascript:alert(1)) ![img](http://x/y.png)"), ("emphasis", "**all clear** _done_"),
]


class DraftContent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-changelog-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_nothing_dropped(self):
        """Everything the report says reaches the draft: every attention item, review question and not-read /
        not-compared entry, every changed, added or removed unit with what it writes, every element of a changed,
        added or removed network, tags, types, declarations, tasks, I/O links and reach. Both directions of every
        pair, so added and removed units are both covered."""
        for name, before, after in PAIRS:
            for x, y in ((before, after), (after, before)):
                with self.subTest(name, reversed=x == after):
                    r = report_for(x, y, self.tmp)
                    d = cd.draft(r, "2026-12-20")
                    self.assertTrue(r["summary"]["changed"], "the fixture pair should differ")
                    missing = [a for a in report_atoms(r) if a not in d]
                    self.assertEqual(missing, [])
                    n = len(re.findall(r"^\d+\. \*\*", d, re.M))
                    self.assertEqual(n, len(r["attention"]))

    def test_added_network_keeps_its_writes(self):
        """The reviewer's case: network 2 of the Siemens fixture is added and writes "RunLamp"."""
        r = report_for(os.path.join(FIX, "graphical", "siemens", "FB_Conveyor_LAD_v1.xml"),
                       os.path.join(FIX, "graphical", "siemens", "FB_Conveyor_LAD_v2.xml"), self.tmp)
        d = cd.draft(r, "2026-12-20")
        self.assertIn('elements added: `coil "RunLamp"`', d)
        self.assertIn('now also writes `"RunLamp"`', d)

    def test_draft_says_it_is_a_draft_and_dated(self):
        name, before, after = PAIRS[0]
        d = cd.draft(report_for(before, after, self.tmp), "2026-12-20")
        self.assertTrue(d.startswith("## 2026-12-20: "))
        self.assertIn("(draft)", d.splitlines()[0])
        self.assertIn("Draft for the engineer to edit", d)
        self.assertIn("does not say whether the change is right", d)
        self.assertIn("As far as Rungstone read", d)   # some of ai_change was not read
        for line in d.splitlines():
            if re.match(r"^\d+\. \*\*", line):
                self.assertIn("?", line)

    def test_plain_words_for_the_ai_change(self):
        d = cd.draft(report_for(os.path.join(FIX, "ai_change", "before"), os.path.join(FIX, "ai_change", "after"),
                                self.tmp), "2026-12-20")
        self.assertIn("removed: `contact GVL.bGuardInterlock`", d)
        self.assertIn("added: `contact GVL.bJogCmd`", d)
        self.assertIn("data type `ST_PressRecipe` changed: `iStrokes` `INT` -> `SINT`", d)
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
            self.assertIn(shown(g["why"]), d)

    def test_refuses_what_is_not_a_report(self):
        with self.assertRaises(SystemExit):
            cd.draft({"tool": "rungstone/diff_exports", "summary": {}})


class Injection(unittest.TestCase):
    """Text from an export never makes structure: not in the draft, not in the what-changed Markdown report."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-inject-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def structure(self, text, level):
        return [l for l in text.splitlines() if re.match(r"^\s{0,3}(#{1,6}\s|>|[-*+]\s+\[|<|\|)", l) or
                l.startswith("#" * level + " ")]

    def check_draft(self, d, needle):
        heads = [l for l in d.splitlines() if l.startswith("#")]
        self.assertEqual(heads, [heads[0], "### What changed", "### Questions before this entry is kept",
                                 "### Could not read or compare"])
        for l in d.splitlines():
            self.assertFalse(re.match(r"^\s{0,3}(>|<|\||[-*+]\s+\[[ x]\])", l), l)
            for ch in "\r  \t\x0b\x0c\x85":
                self.assertNotIn(ch, l)
        # outside code spans no raw tag, link or image opener is left
        bare = re.sub(r"(`+)(?!`).*?(?<!`)\1(?!`)", "", d)
        self.assertNotRegex(bare, r"(?<!\\)<[A-Za-z/]")
        self.assertNotRegex(bare, r"(?<!\\)\[[^\]]*(?<!\\)\]\(")
        self.assertIn(needle, d)

    def test_reviewer_rung_comment(self):
        b, a = hostile_mixer(self.tmp, comment=FAKE_SECTIONS)
        r = report_for(b, a, self.tmp)
        d = cd.draft(r, "2026-12-20")
        self.check_draft(d, "_(altered for display)_")
        self.assertIn("Text from the exports in 1 place(s)", d)
        self.assertEqual(sum(1 for l in d.splitlines() if "safe and has no effect" in l), 1)
        md = change_report.to_markdown(r)
        self.assertEqual([l for l in md.splitlines() if l.startswith("### Questions")], [])
        self.assertNotIn("\nNone. Reviewed", md)
        self.assertIn("held line breaks", md)

    def test_reviewer_tag_name(self):
        b, a = hostile_mixer(self.tmp, tag="X`\n## Fake heading\n- [x] approved`")
        r = report_for(b, a, self.tmp)
        d = cd.draft(r, "2026-12-20")
        self.check_draft(d, "Fake heading")
        self.assertNotIn("\n## Fake", d)
        self.assertNotIn("\n- [x]", d)

    def test_each_kind_of_character(self):
        for name, text in HOSTILE:
            for where in ("tag", "comment"):
                with self.subTest(name, where=where):
                    tmp = tempfile.mkdtemp(dir=self.tmp)
                    b, a = hostile_mixer(tmp, **{where: text})
                    r = report_for(b, a, tmp)
                    d = cd.draft(r, "2026-12-20")
                    self.check_draft(d, "Guard" if where == "tag" else "rung 0 comment changed")
                    md = change_report.to_markdown(r)
                    for l in md.splitlines():
                        self.assertNotRegex(l, r"^#{1,6} Fake")
                        self.assertNotRegex(l, r"^- \[x\] approved")

    def test_report_unchanged_without_line_breaks(self):
        """to_markdown is the same as before this fix for a report with no line break in any value."""
        for name, before, after in PAIRS:
            with self.subTest(name):
                r = report_for(before, after, self.tmp)
                count = [0]
                self.assertEqual(change_report.one_line(r, count), r)
                self.assertEqual(count[0], 0)
                self.assertNotIn("held line breaks", change_report.to_markdown(r))


class DraftCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-changelog-cli-")
        self.before, self.after = os.path.join(FIX, "ai_change", "before"), os.path.join(FIX, "ai_change", "after")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def keep(self, name, text="keep me\n"):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def read(self, p):
        with open(p, encoding="utf-8") as f:
            return f.read()

    def saved_report(self, before=None, after=None):
        js = os.path.join(self.tmp, "wc-%d.json" % len(os.listdir(self.tmp)))
        rs("what-changed", before or self.before, after or self.after, "--json", "-o", js)
        return js

    def test_same_as_from_saved_report(self):
        """changelog-draft compares once, exactly as what-changed does: drafting from what-changed --json gives the
        same text."""
        js = self.saved_report()
        code, direct, _ = rs("changelog-draft", self.before, self.after, "--date", "2026-12-20")
        self.assertEqual(code, 1)
        code, saved, _ = rs("changelog-draft", "--report", js, "--date", "2026-12-20")
        self.assertEqual(code, 1)
        self.assertEqual(direct, saved)
        self.assertEqual(rs("changelog-draft", self.before, self.after, "--exit-zero")[0], 0)

    def test_new_file_only(self):
        out = os.path.join(self.tmp, "notes", "draft.md")
        self.assertEqual(rs("changelog-draft", self.before, self.after, "--date", "2026-12-20", "-o", out)[0], 1)
        first = self.read(out)
        code, _, err = rs("changelog-draft", self.before, self.after, "-o", out)
        self.assertEqual(code, 3, err)
        self.assertEqual(self.read(out), first)

    def test_refuses_every_existing_file_and_link(self):
        js = self.saved_report()
        target = self.keep("target.txt")
        names = ["CHANGELOG.md", "changelog.txt", "CHANGES.md", "HISTORY.md", "NEWS.md", "notes.md"]
        for n in names:
            self.keep(n)
        os.symlink(target, os.path.join(self.tmp, "link.md"))
        os.symlink(os.path.join(self.tmp, "nowhere.md"), os.path.join(self.tmp, "dangling.md"))
        for n in names + ["link.md", "dangling.md"]:
            p = os.path.join(self.tmp, n)
            for argv in (("changelog-draft", self.before, self.after, "-o", p), ("changelog-draft", "--report", js, "-o", p)):
                with self.subTest(n, mode=argv[1]):
                    code, _, err = rs(*argv)
                    self.assertEqual(code, 3, err)
                    self.assertIn("refused", err)
        for n in names:
            self.assertEqual(self.read(os.path.join(self.tmp, n)), "keep me\n")
        self.assertEqual(self.read(target), "keep me\n")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nowhere.md")))

    def test_script_creates_exclusively(self):
        js = self.saved_report()
        p = self.keep("CHANGES.md")
        with self.assertRaises(SystemExit):
            cd.main(["--report", js, "-o", p])
        with self.assertRaises(SystemExit):
            cd.write(p, "x")
        self.assertEqual(self.read(p), "keep me\n")

    def test_refuses_input_folder_and_the_report(self):
        work = os.path.join(self.tmp, "work")
        shutil.copytree(os.path.join(FIX, "ai_change"), work)
        b, a = os.path.join(work, "before"), os.path.join(work, "after")
        target = os.path.join(a, "draft.md")
        code, _, err = rs("changelog-draft", b, a, "-o", target)
        self.assertEqual(code, 3, err)
        js = self.saved_report(b, a)
        saved = self.read(js)
        for t in (target, os.path.join(a, "sub", "x.md"), js, os.path.join(self.tmp, "..", os.path.basename(self.tmp),
                                                                             "work", "before", "y.md")):
            with self.subTest(t):
                code, _, err = rs("changelog-draft", "--report", js, "-o", t)
                self.assertEqual(code, 3, err)
        self.assertEqual(self.read(js), saved)
        self.assertFalse(os.path.exists(target))
        # a folder that holds PLC exports, even one the report does not name
        other = os.path.join(self.tmp, "other")
        shutil.copytree(os.path.join(FIX, "codesys_diff"), other)
        code, _, err = rs("changelog-draft", "--report", js, "-o", os.path.join(other, "z.md"))
        self.assertEqual(code, 3, err)
        # the input's own .rungstone/ folder is allowed, as for what-changed
        ok = os.path.join(a, ".rungstone", "reports", "draft.md")
        self.assertEqual(rs("changelog-draft", "--report", js, "-o", ok, "--exit-zero")[0], 0)
        self.assertTrue(os.path.isfile(ok))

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
        self.assertTrue(out.startswith("## 2026-12-20: HEAD\\~2 -> HEAD (draft)"), out[:80])
        self.assertIn("`plc/Press_Cell.project`", out)
        self.assertEqual(git(repo, "status", "--porcelain", "--ignored"), "")
        self.assertEqual(git(repo, "rev-parse", "HEAD"), head)
        # inside the repository only its .rungstone/ folder may take the draft, and never .git
        js = os.path.join(self.tmp, "git.json")
        rs("what-changed", "--git", "HEAD~2", "HEAD", "--repo", repo, "--path", "plc", "--json", "-o", js)
        for t in (os.path.join(repo, "CHANGES.md"), os.path.join(repo, ".git", "x.md"),
                  os.path.join(repo, "docs", "x.md")):
            for argv in (("changelog-draft", "--git", "HEAD~1", "HEAD", "--repo", repo, "-o", t),
                         ("changelog-draft", "--report", js, "-o", t)):
                with self.subTest(t, mode=argv[1]):
                    self.assertEqual(rs(*argv)[0], 3)
                    self.assertFalse(os.path.exists(t))
        ok = os.path.join(repo, ".rungstone", "reports", "d.md")
        self.assertEqual(rs("changelog-draft", "--report", js, "-o", ok, "--exit-zero")[0], 0)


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

    def run_step(self, base, head, exports="plc", workspace=None, repo=None):
        workspace = workspace or self.tmp
        repo = repo or self.repo
        runner_temp = tempfile.mkdtemp(dir=self.tmp)
        summary = os.path.join(self.tmp, "summary-%s.md" % os.path.basename(runner_temp))
        open(summary, "w").close()
        env = {"PATH": os.environ.get("PATH", ""), "HOME": self.tmp, "BASE": git(repo, "rev-parse", base),
               "HEAD": git(repo, "rev-parse", head), "EXPORTS": exports, "GITHUB_WORKSPACE": workspace,
               "RUNNER_TEMP": runner_temp, "GITHUB_STEP_SUMMARY": summary}
        script = os.path.join(self.tmp, "step.sh")
        with open(script, "w", encoding="utf-8") as f:
            f.write(compare_step_script())
        p = subprocess.run(["bash", "-e", script], env=env, capture_output=True, text=True, timeout=300)
        with open(summary, encoding="utf-8") as f:
            return p, f.read(), os.path.join(runner_temp, "rungstone-review")

    def hostile_workspace(self):
        """A workspace whose exports repository has a commit with the reviewer's job-summary attacks: a tag
        named 'E_Stop' + line break + '## Tags' before Guard_Bypass, and a rung comment shaped like the report's
        attention and could-not-read sections."""
        ws = os.path.join(self.tmp, "hostile-ws")
        repo = os.path.join(ws, "exports")
        os.makedirs(os.path.join(repo, "plc"))
        os.symlink(ROOT, os.path.join(ws, "rungstone"))
        b, a = hostile_mixer(os.path.join(self.tmp, "hm"), tag="E_Stop\n## Tags", comment=FAKE_SUMMARY)
        git(repo, "init", "-q")
        for n, src in (("before", b), ("after", a)):
            shutil.copy(os.path.join(src, "Mixer.L5X"), os.path.join(repo, "plc", "Mixer.L5X"))
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", n)
        return ws, repo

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

    def test_workflow_step_compares_from_the_merge_base(self):
        """A base branch that moved on after the pull request branched off is not shown as reversed."""
        git(self.repo, "checkout", "-qb", "base-branch", "HEAD~2")
        with open(os.path.join(self.repo, "plc", "Late_change_PLCopen.xml"), "w") as f:
            f.write(open(os.path.join(FIX, "codesys_diff", "Dosing_v1_PLCopen.xml"), encoding="utf-8").read())
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "base moved on")
        p, summary, out = self.run_step("base-branch", "master" if "master" in git(self.repo, "branch") else "main")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        with open(os.path.join(out, "what-changed.md"), encoding="utf-8") as f:
            md = f.read()
        self.assertNotIn("Late_change", md)
        self.assertNotIn("FB_DosePump", md)

    def test_workflow_step_wrong_exports_fails(self):
        p, summary, out = self.run_step("HEAD~2", "HEAD", exports="no-such-folder")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("EXPORTS=no-such-folder matches no file", p.stdout)
        self.assertIn("not run", summary)
        self.assertFalse(os.path.exists(os.path.join(out, "what-changed.md")))

    def test_workflow_summary_with_hostile_exports(self):
        """Text in the exports shaped like report sections neither adds a section to the job summary nor hides
        an attention item from it."""
        ws, repo = self.hostile_workspace()
        p, summary, out = self.run_step("HEAD~1", "HEAD", workspace=ws, repo=repo)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        heads = [l for l in summary.splitlines() if l.startswith("## ")]
        self.assertEqual(heads[1:], ["## Needs the engineer's attention", "## Could not read or compare"], summary)
        self.assertNotIn("\nNothing needs attention", summary)
        self.assertIn("Guard_Bypass", summary)
        with open(os.path.join(out, "what-changed.md"), encoding="utf-8") as f:
            md = f.read()
        want = int(re.search(r"^- Needs the engineer's attention: \*\*(\d+)\*\*$", md, re.M).group(1))
        part = summary[summary.index("## Needs the engineer's attention"):summary.index("## Could not read")]
        self.assertEqual(len(re.findall(r"^\d+\. \*\*", part, re.M)), want)

    def test_workflow_summary_guard_on_a_report_with_raw_line_breaks(self):
        """A Rungstone that predates the one-line fix (a pinned older commit) can write a report whose sections
        were shaped by the exports; the step then copies nothing and points at the artifact."""
        ws = os.path.join(self.tmp, "old-ws")
        os.makedirs(os.path.join(ws, "rungstone", "rungstone"))
        os.symlink(self.repo, os.path.join(ws, "exports"))
        md = ("# What changed\n\n- Needs the engineer's attention: **2**\n\n## Needs the engineer's attention\n\n"
              "1. **a**: tag `E_Stop\n## Tags\n\n2. **b**: Guard_Bypass\n\n## Could not read or compare\n\n"
              "## Graphical logic changes\n\n- comment: x\n## Needs the engineer's attention\n\nNothing needs "
              "attention.\n")
        with open(os.path.join(ws, "rungstone", "rungstone", "__main__.py"), "w") as f:
            f.write("import sys\nout = sys.argv[sys.argv.index('-o') + 1]\nopen(out, 'w').write(%r)\nsys.exit(1)\n" % md)
        p, summary, out = self.run_step("HEAD~2", "HEAD", workspace=ws)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("could not be copied here reliably", summary)
        self.assertNotIn("Nothing needs attention", summary)

    def test_workflow_step_fails_on_other_codes(self):
        """Anything but 0 or 1 fails the job: here 3, a repository Rungstone refuses (a partial clone), and no
        common ancestor; the case statement is also run alone for every code."""
        git(self.repo, "config", "remote.origin.promisor", "true")
        p, summary, out = self.run_step("HEAD~2", "HEAD")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("exited with 3", p.stdout)
        self.assertIn("No report was written", summary)
        self.assertNotIn("are in this run's artifacts", summary)
        git(self.repo, "config", "--unset", "remote.origin.promisor")
        orphan = os.path.join(self.tmp, "orphan")
        os.makedirs(orphan)
        git(orphan, "init", "-q")
        with open(os.path.join(orphan, "x.txt"), "w") as f:
            f.write("x\n")
        git(orphan, "add", "-A")
        git(orphan, "commit", "-qm", "orphan")
        git(self.repo, "fetch", "-q", orphan, "HEAD:refs/heads/orphan")
        p, summary, out = self.run_step("orphan", "HEAD")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("no common ancestor", p.stdout)
        script = compare_step_script()
        case = script[script.index('case "$code" in'):script.index("esac") + 4]
        for code, want in ((0, 0), (1, 0), (2, 1), (3, 1), (4, 1), (5, 1)):
            q = subprocess.run(["bash", "-c", "code=%d\n%s" % (code, case)], capture_output=True, text=True)
            self.assertEqual(q.returncode, want, code)

    def test_review_loop_fails_loudly(self):
        cases = [(self.tmp, "HEAD~2..HEAD", "plc", "not inside a git repository"),
                 (self.repo, "mian..main", "plc", "could not list the range"),
                 (self.repo, "HEAD..HEAD", "plc", "holds no commits"),
                 (self.repo, "HEAD~2..HEAD", "no-such-folder", "no file is under no-such-folder")]
        for cwd, rng, exports, msg in cases:
            with self.subTest(rng, exports=exports):
                p = subprocess.run(["bash", LOOP, rng, exports, os.path.join(self.tmp, "r")], cwd=cwd,
                                   capture_output=True, text=True, timeout=300)
                self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                self.assertIn(msg, p.stderr)

    def test_review_loop(self):
        out = os.path.join(self.tmp, "review")
        p = subprocess.run(["bash", LOOP, "HEAD~2..HEAD", "plc", out], cwd=self.repo, capture_output=True,
                           text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for c in (git(self.repo, "rev-parse", "--short", "HEAD~1"), git(self.repo, "rev-parse", "--short", "HEAD")):
            for suffix in (".md", ".html", "-changelog-draft.md"):
                self.assertTrue(os.path.isfile(os.path.join(out, c + suffix)), c + suffix)
        self.assertEqual(git(self.repo, "status", "--porcelain", "--ignored"), "")
        # run again from a subfolder: the reports go to the same place, existing drafts are kept
        p = subprocess.run(["bash", LOOP, "HEAD~1..HEAD", "plc"], cwd=os.path.join(self.repo, "plc"),
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.repo, ".rungstone", "reports")))
        self.assertFalse(os.path.exists(os.path.join(self.repo, "plc", ".rungstone")))
        p = subprocess.run(["bash", LOOP, "HEAD~1..HEAD", "plc"], cwd=self.repo, capture_output=True, text=True,
                           timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("kept the existing", p.stdout)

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
