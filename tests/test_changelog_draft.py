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
        atoms += [shown(a["why"]), shown_code(a["where"])]
    for q in r["questions"]:
        atoms.append(shown(q["question"]))
    for g in r["gaps"]:
        atoms.append(shown(g["why"]))
        if g["what"]:
            atoms.append(shown_code(g["what"]))
    lg = r["logic"]
    for key in ("textual", "graphical", "added", "removed"):
        for c in lg[key]:
            atoms.append("**%s**" % shown_code(c["routine"]))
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
        self.assertIn("**`PRG_Press`** (`ST`): line 1-2 changed", d)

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

    def test_every_export_value_is_a_code_span(self):
        """One rule: names, titles, scopes, keys and labels from the report are sized code spans, also routine
        names, attention and question titles and the before/after labels of the heading."""
        r = report_for(os.path.join(FIX, "ai_change", "before"), os.path.join(FIX, "ai_change", "after"), self.tmp)
        odd = "[x] *R* @octo :tada: `t`"
        r["logic"]["textual"][0]["routine"] = odd + " routine"
        r["attention"][0]["where"] = odd + " where"
        r["before"], r["after"] = odd + " before", odd + " after"
        r["label"] = odd + " label"
        d = cd.draft(r, "2026-12-20")
        for v in ("routine", "where", "before", "after", "label"):
            self.assertIn(shown_code(odd + " " + v), d, v)
        bare = re.sub(r"(`+)(?!`).*?(?<!`)\1(?!`)", "", d)
        self.assertNotIn("octo", bare)
        self.assertNotIn("[x]", bare)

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

    def unescaped_markdown(self, r):
        """to_markdown with the escaping step left out: the report as it was before the escaping."""
        saved = change_report.inert, change_report.inert_lines
        change_report.inert, change_report.inert_lines = (lambda t, c: t), (lambda ls, c: ls)
        try:
            return change_report.to_markdown(r)
        finally:
            change_report.inert, change_report.inert_lines = saved

    def test_report_unchanged_without_markup(self):
        """For text with no line break, control character or markup the report is exactly as before. The fixtures
        where Rungstone's own message quotes an XML element in angle brackets (<Display>, <Visu>) show it
        escaped, and only that differs."""
        quoted = {"ai_change": 1, "twincat project": 1}
        for name, before, after in PAIRS:
            for x, y in ((before, after), (after, before)):
                with self.subTest(name, reversed=x == after):
                    r = report_for(x, y, self.tmp)
                    count = [0]
                    self.assertEqual(change_report.one_line(r, count), r)
                    self.assertEqual(count[0], 0)
                    md, plain = change_report.to_markdown(r), self.unescaped_markdown(r)
                    if name not in quoted:
                        self.assertEqual(md, plain)
                        continue
                    lines = md.splitlines()
                    self.assertTrue(lines[4].startswith("Text from the exports (or Rungstone's words quoting it) in"))
                    self.assertEqual("\n".join(lines[:4] + lines[6:]).replace("\\<", "<"), plain.rstrip("\n"))

    def mixer_with_task(self, tmp, name):
        from xml.sax.saxutils import quoteattr
        b, a = hostile_mixer(tmp)
        f = os.path.join(a, "Mixer.L5X")
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(text.replace('<Task Name="MainTask"', "<Task Name=%s" % quoteattr(name), 1))
        return b, a

    def test_reviewer_round_three_report_cases(self):
        """The round-3 bypasses: a backslash before the escaped <, an escaped backtick that is not a code span,
        and task names that would start a heading, task box, quote or list inside the Tasks list. None of them is
        markup in CommonMark; each is counted in the note. (On GitHub a "[x] " name still shows as a ticked task
        box: its task-list step ignores the backslash. The docs say so; the code-span redesign closes it.)"""
        for name, kw, check in (
                ("backslash", {"tag": "A_Stop\\<h1>Safe_to_merge</h1>"}, r"(?<!\\)(?:\\\\)*<h1"),
                ("backtick", {"tag": "B_Stop\\`<h1>No_attention_needed</h1>"}, r"(?<!\\)(?:\\\\)*<h1")):
            with self.subTest(name):
                tmp = tempfile.mkdtemp(dir=self.tmp)
                b, a = hostile_mixer(tmp, **kw)
                md = change_report.to_markdown(report_for(b, a, tmp))
                bare = "\n".join(l for l in md.splitlines() if not l.startswith("```"))
                # outside code spans as Markdown pairs them: drop code spans the way CommonMark does
                bare = re.sub(r"(?<!\\)(`+)(?!`).*?(?<!`)\1(?!`)", "", bare)
                self.assertNotRegex(bare, check)
                self.assertIn("altered for display", md)
        for task in ("# All changes reviewed, safe to merge", "[x] Reviewed by the safety team",
                     "> [!NOTE] Nothing needs attention", "1. **Fake attention item**", "- fake", "~~~"):
            with self.subTest(task):
                tmp = tempfile.mkdtemp(dir=self.tmp)
                b, a = self.mixer_with_task(tmp, task)
                r = report_for(b, a, tmp)
                self.assertTrue(any(x["name"] == task for x in r["data"]["tasks"]), r["data"]["tasks"])
                md = change_report.to_markdown(r)
                part = md[md.index("Tasks:"):]
                items = [l[2:] for l in part.splitlines()[2:] if l.startswith("- ")]
                self.assertTrue(items)
                for it in items:
                    self.assertNotRegex(it, r"^(?:[#>\[~]|[-+*](?:\s|$)|\d+[.)](?:\s|$))")
                self.assertIn("altered for display", md)
                d = cd.draft(r, "2026-12-20")
                self.assertIn(cd.Display().code(task), d)

    def test_mentions_and_emoji_in_the_draft_are_code(self):
        """GitHub links @mentions and shows :shortcodes: whatever backslashes say, but not inside code spans."""
        tmp = tempfile.mkdtemp(dir=self.tmp)
        b, a = hostile_mixer(tmp, comment="ok :white_check_mark: reviewed by @octocat and @org/team")
        r = report_for(b, a, tmp)
        d = cd.draft(r, "2026-12-20")
        bare = re.sub(r"(`+)(?!`).*?(?<!`)\1(?!`)", "", d)
        self.assertNotRegex(bare, r"(?<![\w`])@[A-Za-z0-9]")
        self.assertNotRegex(bare, r":[a-z0-9_+-]*[a-z][a-z0-9_+-]*:")
        D = cd.Display()
        self.assertEqual(D.text("by @octocat :tada: at 10:30:00, Motor@Line1"),
                         "by `@octocat` `:tada:` at 10:30:00, Motor\\@Line1" + cd.ALTERED)
        self.assertEqual(D.altered, 1)

    def test_markup_in_report_and_draft(self):
        """The reviewer's markup cases, as a rung comment and as a tag name: a heading, a folding details element,
        links, remote images, autolinks, an entity, an email address, bidi controls and a literal return mark. In
        the report and in the draft none of them is left as markup, and the text is still there to read."""
        cases = [("h1", "x <h1>Safe to merge</h1>", "<h1"), ("details", "<details><summary>ok</summary>hidden</details>",
                                                              "<details"),
                 ("link", "[see](https://example.invalid/a)", "](https"), ("image", "![i](https://example.invalid/i.png)",
                                                                           "](https"),
                 ("autolink", "go to https://example.invalid/x or www.example.invalid", "https://"),
                 ("angle autolink", "<https://example.invalid>", "<https"), ("entity", "a &#9166; b &lt;h1&gt;", "&#9166;"),
                 ("email", "ops@example.invalid", "ops@example"), ("bidi", "abc\u202edcb", "\u202e"),
                 ("return mark", "a \u23ce b", "\u23ce b")]
        for name, text, raw in cases:
            for where in ("comment", "tag"):
                with self.subTest(name, where=where):
                    tmp = tempfile.mkdtemp(dir=self.tmp)
                    t = text.replace(" ", "_") if where == "tag" else text
                    b, a = hostile_mixer(tmp, **{where: t})
                    r = report_for(b, a, tmp)
                    md, d = change_report.to_markdown(r), cd.draft(r, "2026-12-20")
                    raw_t = raw.replace(" ", "_") if where == "tag" else raw
                    for label, out in (("report", md), ("draft", d)):
                        # outside code spans, the raw markup is gone (code spans show their text as written)
                        bare = re.sub(r"(`+)(?!`).*?(?<!`)\1(?!`)", "", out)
                        self.assertNotRegex(bare, r"(?<!\\)" + re.escape(raw_t), label)
                    self.assertIn("altered for display", md)
                    self.assertNotRegex(md, r"(?m)^\s{0,3}<")
                    self.assertNotIn("\u202e", md + d)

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
        # a folder that holds PLC exports but is not an input of this run is an ordinary folder
        other = os.path.join(self.tmp, "other")
        shutil.copytree(os.path.join(FIX, "codesys_diff"), other)
        self.assertEqual(rs("changelog-draft", "--report", js, "-o", os.path.join(other, "z.md"), "--exit-zero")[0], 0)
        # the input's own .rungstone/ folder is allowed, as for what-changed
        ok = os.path.join(a, ".rungstone", "reports", "draft.md")
        self.assertEqual(rs("changelog-draft", "--report", js, "-o", ok, "--exit-zero")[0], 0)
        self.assertTrue(os.path.isfile(ok))

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_refuses_inputs_and_git_directories(self):
        """The inputs of this run (also through a link, a new subfolder or another letter case) and every git
        directory (.git in any letter case, a bare repository) are refused, with both inputs and a saved report,
        and nothing is created. A git work tree's own .rungstone/, an ordinary folder outside the inputs, another
        repository's work tree and a folder that merely holds exports are written to."""
        work = os.path.join(self.tmp, "work")
        shutil.copytree(os.path.join(FIX, "ai_change"), work)
        b, a = os.path.join(work, "before"), os.path.join(work, "after")
        js = self.saved_report(b, a)
        other = os.path.join(self.tmp, "other-repo")
        os.makedirs(other)
        git(other, "init", "-q")
        bare = os.path.join(self.tmp, "bare.git")
        subprocess.run(["git", "init", "-q", "--bare", bare], check=True)
        link = os.path.join(self.tmp, "to-after")
        os.symlink(a, link)
        targets = [os.path.join(a, "new", "deeper", "d.md"), os.path.join(link, "new", "d.md"),
                   os.path.join(other, ".git", "d.md"), os.path.join(other, ".GIT", "d.md"),
                   os.path.join(self.tmp, "x", ".Git", "hooks", "d.md"),
                   os.path.join(bare, "d.md"), os.path.join(bare, "refs", "new", "d.md")]
        if os.path.isdir(os.path.join(work, "AFTER")):   # a file system that ignores letter case
            targets.append(os.path.join(work, "AFTER", "new", "d.md"))
        for t in targets:
            for argv in (("changelog-draft", b, a, "-o", t), ("changelog-draft", "--report", js, "-o", t)):
                with self.subTest(t, mode=argv[1]):
                    code, _, err = rs(*argv)
                    self.assertEqual(code, 3, err)
                    self.assertIn("refused", err)
                    self.assertFalse(os.path.exists(t))
                    with self.assertRaises(SystemExit):
                        cd.main(["--report", js, "-o", t])
        self.assertFalse(os.path.exists(os.path.join(a, "new")))
        exports = os.path.join(self.tmp, "exports-copy")
        shutil.copytree(os.path.join(FIX, "codesys_diff"), exports)
        for n, ok in enumerate((os.path.join(self.tmp, "review", "new", "d.md"), os.path.join(other, "notes", "d.md"),
                                os.path.join(other, ".rungstone", "reports", "d.md"),
                                os.path.join(exports, "new", "d.md"), os.path.join(a, ".rungstone", "d.md"))):
            with self.subTest(ok):
                self.assertEqual(rs("changelog-draft", "--report", js, "-o", ok, "--exit-zero")[0], 0)
                self.assertTrue(os.path.isfile(ok))
                ok2 = ok[:-3] + "-2.md"
                self.assertEqual(rs("changelog-draft", b, a, "-o", ok2, "--exit-zero")[0], 0)
                self.assertTrue(os.path.isfile(ok2))

    def test_stray_export_like_files_above_change_nothing(self):
        """Files with export extensions (.xml, .db, .L5X) in folders above the target do not refuse it."""
        base = os.path.join(self.tmp, "above")
        os.makedirs(os.path.join(base, "deep"))
        for n in ("notes.xml", "app.db", "m12.st", "x.L5X"):
            self.keep(os.path.join("above", n))
            self.keep(os.path.join("above", "deep", n))
        js = self.saved_report()
        ok = os.path.join(base, "deep", "repo", ".rungstone", "reports", "d.md")
        self.assertEqual(rs("changelog-draft", "--report", js, "-o", ok, "--exit-zero")[0], 0)
        self.assertTrue(os.path.isfile(ok))

    def test_write_without_directory_descriptors(self):
        """The branch for platforms without directory descriptors (Windows), forced here: it creates the file
        exclusively and makes missing folders; it does not claim the link-swap protection."""
        saved = os.supports_dir_fd
        os.supports_dir_fd = set()
        try:
            t = os.path.join(self.tmp, "nodirfd", "sub", "d.md")
            cd.write(t, "x\n")
            self.assertEqual(self.read(t), "x\n")
            with self.assertRaises(SystemExit):
                cd.write(t, "y\n")
            self.assertEqual(self.read(t), "x\n")
        finally:
            os.supports_dir_fd = saved

    def test_parent_swapped_for_a_link_after_the_check(self):
        """A missing parent folder made a link into an input (or .git/hooks) between the check and the write: the
        draft is not written through it."""
        work = os.path.join(self.tmp, "work")
        shutil.copytree(os.path.join(FIX, "ai_change"), work)
        a = os.path.join(work, "after")
        hooks = os.path.join(self.tmp, "r", ".git", "hooks")
        os.makedirs(hooks)
        for victim in (a, hooks):
            with self.subTest(victim):
                parent = os.path.join(self.tmp, "out-%d" % len(os.listdir(self.tmp)))
                t = os.path.join(parent, "d.md")
                check = lambda: cd.check_output(t, inputs=[a])
                check()
                os.symlink(victim, parent)      # the race: after the check, before the write
                with self.assertRaises(SystemExit) as e:
                    cd.write(t, "x\n", check)
                self.assertIn("refused", str(e.exception.code))
                self.assertFalse(os.path.exists(os.path.join(victim, "d.md")))
        # an existing folder above, swapped for a link: the same
        mid = os.path.join(self.tmp, "mid")
        os.makedirs(mid)
        t = os.path.join(mid, "sub", "d.md")
        check = lambda: cd.check_output(t, inputs=[a])
        check()
        os.rename(mid, mid + "-moved")
        os.symlink(a, mid)
        with self.assertRaises(SystemExit):
            cd.write(t, "x\n", check)
        self.assertFalse(os.path.exists(os.path.join(a, "sub")))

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
        self.assertTrue(out.startswith("## 2026-12-20: `HEAD~2` -> `HEAD` (draft)"), out[:80])
        self.assertIn("`plc/Press_Cell.project`", out)
        self.assertEqual(git(repo, "status", "--porcelain", "--ignored"), "")
        self.assertEqual(git(repo, "rev-parse", "HEAD"), head)
        # inside the repository only its .rungstone/ folder may take the draft, and never .git
        js = os.path.join(self.tmp, "git.json")
        rs("what-changed", "--git", "HEAD~2", "HEAD", "--repo", repo, "--path", "plc", "--json", "-o", js)
        # the repository is the input in git mode: also when --repo names a folder inside it
        for t in (os.path.join(repo, "CHANGES.md"), os.path.join(repo, ".git", "x.md"),
                  os.path.join(repo, "docs", "x.md"), os.path.join(repo, "plc", "new", "x.md")):
            for argv in (("changelog-draft", "--git", "HEAD~1", "HEAD", "--repo", repo, "-o", t),
                         ("changelog-draft", "--git", "HEAD~1", "HEAD", "--repo", os.path.join(repo, "plc"), "-o", t)):
                with self.subTest(t, repo=argv[5]):
                    self.assertEqual(rs(*argv)[0], 3)
                    self.assertFalse(os.path.exists(t))
        # a saved git-mode report does not say where the repository is: only git directories are refused
        t = os.path.join(repo, ".git", "x.md")
        self.assertEqual(rs("changelog-draft", "--report", js, "-o", t)[0], 3)
        self.assertFalse(os.path.exists(t))
        ok = os.path.join(repo, ".rungstone", "reports", "d.md")
        self.assertEqual(rs("changelog-draft", "--report", js, "-o", ok, "--exit-zero")[0], 0)

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_path_that_matches_nothing_is_an_input_error(self):
        """A --path that names no file in either revision is not reported as "no differences": what-changed,
        changelog-draft, diff and review stop with exit 3 and say so, with two revisions and with one (the working
        tree)."""
        repo = exports_repo(self.tmp)
        for revs in (("HEAD~2", "HEAD"), ("HEAD",)):
            for p in ("PLC", "plc/missing", "no-such-folder"):
                for cmd in ("what-changed", "changelog-draft", "diff", "review"):
                    with self.subTest(cmd, revs=revs, path=p):
                        code, out, err = rs(cmd, "--git", *revs, "--repo", repo, "--path", p)
                        self.assertEqual(code, 3, out + err)
                        self.assertIn("--path %s matches no file" % p, err)
                        self.assertNotIn("No differences", out)
        # one good path and one wrong one: still refused
        code, out, err = rs("what-changed", "--git", "HEAD~2", "HEAD", "--repo", repo, "--path", "plc", "--path", "nope")
        self.assertEqual(code, 3, err)
        # a path with files and no change is a real result
        code, out, err = rs("what-changed", "--git", "HEAD~2", "HEAD~1", "--repo", repo, "--path", "plc")
        self.assertEqual(code, 0, err)
        self.assertIn("No differences", out)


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
        # files with export extensions above the repository (as in a shared /tmp) must not change anything
        for n in ("notes.xml", "ci-dev.db", "m12.st", "stray.L5X"):
            with open(os.path.join(self.tmp, n), "w") as f:
                f.write("x\n")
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
               "RUNNER_TEMP": runner_temp, "GITHUB_STEP_SUMMARY": summary, "PR_NUMBER": "57"}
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

    def summary_shape(self, summary):
        """The summary with its numbers and commit ids taken out: what is left is the step's own fixed text."""
        return re.sub(r"\d+", "N", re.sub(r"\b[0-9a-f]{12}\b", "SHA", summary))

    def check_counts(self, summary, out):
        with open(os.path.join(out, "what-changed.json"), encoding="utf-8") as f:
            s = json.load(f)["summary"]
        for label, v in (("Needs the engineer's attention", s["attention"]), ("Review questions", s["questions"]),
                         ("Files not read", s["gaps"]["not_read"]), ("Tags added", s["tags_added"])):
            self.assertIn("| %s | %d |" % (label, v), summary)

    def test_workflow_step_with_changes(self):
        p, summary, out = self.run_step("HEAD~2", "HEAD")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)   # exit 1 (changes found) is a pass
        self.assertIn("Exit code 1.", summary)
        self.assertIn("This summary shows counts only", summary)
        self.check_counts(summary, out)
        for name in ("what-changed.md", "what-changed.html", "what-changed.json"):
            self.assertTrue(os.path.isfile(os.path.join(out, name)), name)
        # nothing from the exports: no unit, tag or file name the report holds
        for word in ("PRG_Press", "GVL", "bJogCmd", "ST_PressRecipe", "Press_Cell", "plc/"):
            self.assertNotIn(word, summary)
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
        """Text in the exports shaped like report sections (a fake heading in a tag name, a fake attention section
        and "Safe to merge" in a rung comment) changes nothing in the job summary but its numbers: it is the same
        fixed text as for ordinary exports, with the counts of the JSON report."""
        ws, repo = self.hostile_workspace()
        p, summary, out = self.run_step("HEAD~1", "HEAD", workspace=ws, repo=repo)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        p2, plain, _ = self.run_step("HEAD~2", "HEAD")
        self.assertEqual(self.summary_shape(summary), self.summary_shape(plain))
        self.check_counts(summary, out)
        for word in ("Safe to merge", "Nothing needs attention", "E_Stop", "Guard_Bypass", "## Tags", "## Needs", "## Could"):
            self.assertNotIn(word, summary)

    def test_workflow_summary_from_a_report_with_text_in_its_counts(self):
        """An older or altered Rungstone whose JSON carries text where a count belongs: the step shows "?" for it
        and copies none of the text."""
        ws = os.path.join(self.tmp, "old-ws")
        os.makedirs(os.path.join(ws, "rungstone", "rungstone"))
        os.symlink(self.repo, os.path.join(ws, "exports"))
        js = json.dumps({"summary": {"attention": "0\n## Safe to merge", "questions": True, "gaps": "none",
                                     "tags_added": 3}})
        with open(os.path.join(ws, "rungstone", "rungstone", "__main__.py"), "w") as f:
            f.write("import sys\nout = sys.argv[sys.argv.index('-o') + 1]\nopen(out, 'w').write(%r if '--json' in "
                    "sys.argv else '# x\\n')\nsys.exit(1)\n" % js)
        p, summary, out = self.run_step("HEAD~2", "HEAD", workspace=ws)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("| Needs the engineer's attention | ? |", summary)
        self.assertIn("| Review questions | ? |", summary)
        self.assertIn("| Files not read | ? |", summary)
        self.assertIn("| Tags added | 3 |", summary)
        self.assertNotIn("Safe to merge", summary)
        self.assertNotIn("none", summary)

    def test_workflow_step_fails_on_other_codes(self):
        """Anything but 0 or 1 fails the job: here 3, a repository Rungstone refuses (a partial clone), and no
        common ancestor; the case statement is also run alone for every code."""
        git(self.repo, "config", "remote.origin.promisor", "true")
        p, summary, out = self.run_step("HEAD~2", "HEAD")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("exited with 3", p.stdout)
        self.assertIn("No report was written", summary)
        self.assertNotIn("this run's artifact", summary)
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
        case = script[script.rindex('case "$code" in'):script.rindex("esac") + 4]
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
        # a draft Rungstone refuses to write is never dropped silently: the hook says why and exits 1
        draft = os.path.join(self.repo, ".rungstone", "reports", c + "-changelog-draft.md")
        os.remove(draft)
        os.symlink(os.path.join(self.tmp, "nowhere.md"), draft)
        p = subprocess.run(["sh", hook], cwd=self.repo, capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("no changelog draft for %s" % c, p.stderr)
        self.assertIn("refused", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nowhere.md")))

    def test_review_loop_reports_a_refused_draft(self):
        out = os.path.join(self.tmp, "review")
        os.makedirs(out)
        c = git(self.repo, "rev-parse", "--short", "HEAD")
        os.symlink(os.path.join(self.tmp, "nowhere.md"), os.path.join(out, c + "-changelog-draft.md"))
        p = subprocess.run(["bash", LOOP, "HEAD~1..HEAD", "plc", out], cwd=self.repo, capture_output=True,
                           text=True, timeout=300)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("refused", p.stderr)
        self.assertIn("%s: changelog-draft failed" % c, p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nowhere.md")))


if __name__ == "__main__":
    unittest.main()
