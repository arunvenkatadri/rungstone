"""Text from an export reaches the Markdown reports only through _shared/mdtext.py.

The sweep (markdown_sweep.py) wraps a payload of Markdown and HTML markup, line breaks and control characters,
with the marker QZXQ between every two pieces, around every string the readers return for every fixture format,
and runs every command that writes Markdown. md_structure.py reads each report as CommonMark and GitHub's table
rule do; the test fails when the marker is anywhere a renderer would read markup (outside a code span or a fenced
code block), and when a command shows the marker in none of its reports (the payload did not reach it, so its
runs prove nothing; a single report can rightly hold none, such as a lint report with no findings). The HMI and operations reports are swept the same way on their results
(markdown_sweep_skills.py), and the visual page of what-changed --html is read with an HTML parser for the
payload in any tag, attribute name, link, style, class, id, script or comment.
"""
import hashlib
import html.parser
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
import md_structure  # noqa: E402
import mdtext as mt  # noqa: E402
import markdown_sweep as ms  # noqa: E402


class MdText(unittest.TestCase):
    def test_fence_is_longer_than_any_backtick_run(self):
        for v in ("a", "a`b", "a``b", "```", "`a", "a`", "` a `"):
            s = mt.code(v)
            self.assertEqual(md_structure.leaks("x " + s + " y", "a"), [], s)
        self.assertEqual(mt.code("a``b"), "```a``b```")
        self.assertEqual(mt.code("`a"), "`` `a ``")

    def test_two_different_values_stay_different(self):
        values = ["a\nb", "a\\nb", "a b", "a b", "a b", "a\tb", "a\\tb", "a ", "a", " a", "a\x00b",
                  "a\\x00b", "a\rb", "a\r\nb", "", None, "(none)", "(empty)", "a|b", "a\\|b"]
        shown = [mt.code(v) for v in values]
        self.assertEqual(len(set(shown)), len(values), shown)
        cells = [mt.cell(v) for v in values]
        self.assertEqual(len(set(cells)), len(values), cells)

    def test_line_breaks_never_reach_the_markdown(self):
        for v in ("a\nb", "a\rb", "a\r\nb", "a b", "a b", "a\x0bb", "a\x0cb", "a\x85b"):
            s = mt.code(v)
            self.assertEqual(len(s.splitlines()), 1, repr(s))
            self.assertTrue(s.endswith(mt.ESCAPED), s)
            line, note = mt.fenced_line(v)
            self.assertEqual(len(line.splitlines()), 1, repr(line))
            self.assertEqual(note, "[escaped] ")

    def test_trailing_spaces_are_visible(self):
        self.assertEqual(mt.code("a "), "`a\\x20`" + mt.ESCAPED)
        self.assertEqual(mt.code(" a"), "`\\x20a`" + mt.ESCAPED)
        self.assertEqual(mt.code("a  b"), "`a  b`")

    def test_pipe_in_a_table_cell(self):
        row = "| %s | %s |" % (mt.cell("a|b"), mt.cell("c\\|d"))
        self.assertEqual([c.strip() for c in md_structure.split_row(row)], ["", "`a|b`", "`c\\|d`", ""])

    def test_long_values_are_cut_with_a_mark(self):
        v = "x" * (mt.LIMIT + 5)
        s = mt.code(v)
        digest = hashlib.sha256(v.encode()).hexdigest()[:12]
        self.assertIn("(cut: first %d of %d characters shown; SHA-256 %s)" % (mt.LIMIT, len(v), digest), s)
        self.assertNotEqual(s, mt.code(v[:-1] + "y"))
        self.assertEqual(mt.code("x" * mt.LIMIT), "`" + "x" * mt.LIMIT + "`")

    def test_link_destination(self):
        self.assertEqual(mt.link("a b/(c)<d>.svg"), "a%20b/%28c%29%3Cd%3E.svg")

    def test_own_words_only_as_text(self):
        self.assertEqual(mt.text(mt.Own("Rungstone's words.")), "Rungstone's words.")
        self.assertEqual(mt.text("from an export"), "`from an export`")
        self.assertEqual(mt.text(mt.Own("a") + "b"), "`ab`")
        self.assertEqual(mt.word("Changed", ("Changed",)), "Changed")
        self.assertEqual(mt.word("*x*", ("Changed",)), "`*x*`")
        self.assertEqual(mt.num(12), "12")
        self.assertEqual(mt.num("1.2"), "1.2")
        self.assertEqual(mt.num("1*"), "`1*`")


class Checker(unittest.TestCase):
    """The checker finds export text put in without mdtext."""

    def test_raw_insertion_is_found(self):
        for raw in ("- %s", "| a | %s |", "# %s", "**%s**", "[%s](x)", "text %s text"):
            self.assertTrue(md_structure.leaks((raw % "QZXQ") + "\n", "QZXQ"), raw)

    def test_code_span_is_not_a_leak(self):
        for v in (ms.PAYLOAD, ms.GENTLE):
            md = "- %s\n\n| a | b |\n|---|---|\n| %s | x |\n\n%s\n" % (mt.code(v), mt.cell(v),
                                                                      "\n".join(mt.fence([mt.fenced_line(v)[0]])))
            self.assertEqual(md_structure.leaks(md, ms.MARK), [], md)

    def test_unsized_span_or_unescaped_pipe_is_found(self):
        self.assertTrue(md_structure.leaks("- `%s`\n" % ms.PAYLOAD, ms.MARK))
        self.assertTrue(md_structure.leaks("| a |\n|---|\n| %s |\n" % mt.code("QZXQ|QZXQ"), ms.MARK))
        self.assertTrue(md_structure.leaks("- %s\n" % mt.code("a").replace("a", "a\nQZXQ"), ms.MARK))


class Sweep(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rungstone-md-sweep-")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def check(self, mode):
        results = ms.sweep(mode, os.path.join(self.tmp, mode))
        reached = {}
        for label, argv, code, leaks, out, err in results:
            where = "%s %s" % (label, " ".join(a.replace(self.tmp, "T") for a in argv[1:3]))
            self.assertNotEqual(code, 5, where + "\n" + err[-2000:])
            self.assertEqual(leaks, [], where + "\n" + "\n".join("L%d %s: %r" % (n, why, live[:200])
                                                                for n, why, live in leaks[:5]))
            # a code or XML writer refuses names no PLC accepts (exit 3, no report); its "result:" run, with the
            # payload in the result the report is written from, is what reaches the report
            cmd = label.split(":")[-1]
            reached[cmd] = reached.get(cmd, False) or ms.MARK in out
        missing = sorted(k for k, v in reached.items() if not v)
        self.assertEqual(missing, [], "commands whose reports the payload never reached")
        self.assertGreaterEqual(len(reached), 15, sorted(reached))

    def test_fields(self):
        self.check("fields")

    def test_all(self):
        self.check("all")


class HtmlPage(html.parser.HTMLParser):
    WATCHED = ("href", "src", "style", "xlink:href", "action", "formaction", "class", "id", "for", "name")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.bad, self.tags = [], 0

    def handle_starttag(self, tag, attrs):
        self.tags += 1
        if ms.MARK in tag:
            self.bad.append(("tag", tag))
        for k, v in attrs:
            if ms.MARK in k:
                self.bad.append(("attribute name", k))
            elif v and ms.MARK in v and (k.startswith("on") or k in self.WATCHED):
                self.bad.append(("attribute " + k, v[:80]))

    def handle_endtag(self, tag):
        if ms.MARK in tag:
            self.bad.append(("end tag", tag))

    def handle_data(self, d):
        if self.lasttag in ("script", "style") and ms.MARK in d:
            self.bad.append((self.lasttag, d[:80]))

    def handle_comment(self, d):
        if ms.MARK in d:
            self.bad.append(("comment", d[:80]))


class RungPage(unittest.TestCase):
    """what-changed --html with the same payload: it lands in text and quoted attribute values only."""

    def test_payload_stays_text(self):
        tmp = tempfile.mkdtemp(prefix="rungstone-page-sweep-")
        try:
            fx = ms.copy_fixtures(tmp)
            for mode in ("fields", "all"):
                for a, b in ms.pairs(fx):
                    page = os.path.join(tmp, "page.html")
                    with ms.hostile(mode):
                        code, out, err = ms.rs(["what-changed", a, b, "--html", page])
                    where = "%s %s" % (mode, a.replace(tmp, "T"))
                    self.assertTrue(os.path.exists(page), where + "\n" + err[-1000:])
                    with open(page, encoding="utf-8") as f:
                        text = f.read()
                    os.remove(page)
                    p = HtmlPage()
                    p.feed(text)
                    p.close()
                    self.assertIn(ms.MARK, text, where)
                    self.assertGreater(p.tags, 50, where)
                    self.assertEqual(p.bad, [], where)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class SkillReports(unittest.TestCase):
    """The HMI and operations reports, on their fixtures, with the payload in every string of their results."""

    def test_each(self):
        import markdown_sweep_skills as sk
        tmp = tempfile.mkdtemp(prefix="rungstone-skill-sweep-")
        try:
            for tool in sk.TOOLS:
                p = subprocess.run([sys.executable, os.path.join(HERE, "markdown_sweep_skills.py"), tool,
                                    os.path.join(tmp, tool)], capture_output=True, text=True, timeout=600)
                self.assertEqual(p.returncode, 0, tool + "\n" + p.stderr[-2000:])
                self.assertIn(ms.MARK, p.stdout, tool)
                leaks = md_structure.leaks(p.stdout, ms.MARK)
                self.assertEqual(leaks, [], tool + "\n" + "\n".join("L%d %s: %r" % (n, why, live[:200])
                                                                    for n, why, live in leaks[:5]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
