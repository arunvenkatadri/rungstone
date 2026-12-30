"""Text from an export reaches the Markdown reports only through _shared/mdtext.py.

The sweep (markdown_sweep.py) wraps a payload of Markdown and HTML markup, line breaks and control characters,
with the marker QZXQ between every two pieces, around every string the readers return for every fixture format,
and runs every command that writes Markdown. md_structure.py reads each report as CommonMark and GitHub's table
rule do; the test fails when the marker is anywhere a renderer would read markup (outside a code span or a fenced
code block), and when a command shows the marker in none of its reports (the payload did not reach it, so its
runs prove nothing; a single report can rightly hold none, such as a lint report with no findings). Every place the skills and the command line call _shared/mdtext.py is
found in the source (md_sites.py) and the test fails when the sweep never runs one (md_sites.NOT_RUN would list
any that no run can reach, with the reason; it is empty); entries no fixture gives are added to each command's
result once (markdown_sweep.filled). The HMI and operations reports are swept the same way on their results
(markdown_sweep_skills.py). The visual page of what-changed --html is read with an HTML parser for the payload in
any tag, attribute name, link, style, class, id, script or comment, for tag names and comments its own page does
not have, and without a parser for the payload's markup left unescaped.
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
        for v in ("a\nb", "a\rb", "a\r\nb", "a\u2028b", "a\u2029b", "a\x0bb", "a\x0cb", "a\x85b"):
            s = mt.code(v)
            self.assertEqual(len(s.splitlines()), 1, repr(s))
            self.assertTrue(s.endswith(mt.ESCAPED), s)
            lines = mt.block([("+ ", v)])
            self.assertEqual(len(lines), 4, lines)
            self.assertIn("line 1", lines[3])

    def test_escaped_form_is_one_to_one(self):
        # the review's cases: a literal that looks like an escape, or like the helper's own mark, and the
        # characters Unicode draws as nothing
        values = ["a\nb", "a\\nb", "a\\\nb", "Batch\nA", "Batch<U+000A>A", "Batch\\u000aA", "x\\x20", "x ",
                  "[escaped] a\\nb", "a\nb (escaped)", "a\\", "a\\\\", "\\", "a\tb", "a\\tb",
                  "a\ufe0fb", "a\u034fb", "a\u3164b", "a\u2800b", "a\u115fb", "a\uffa0b", "a\u202eb", "a\U000e0041b",
                  "a\ue000b", "a\U0010fffeb", "a\u200bb", "a\u00adb", "ab", "a b", "a\u00a0b", "a\u3000b"]
        for f in (lambda v: mt.shown(v)[0], lambda v: mt.shown(v, block=True)[0], mt.code, mt.cell,
                  lambda v: "\n".join(mt.block([("", v)]))):
            out = [f(v) for v in values]
            self.assertEqual(len(set(out)), len(values), [o for o in out if out.count(o) > 1])
        for v in values[15:27]:
            self.assertTrue(mt.shown(v)[1], repr(v))
            self.assertTrue(all(mt.visible(c) for c in mt.shown(v)[0]), repr(v))

    def test_marks_are_outside_the_code(self):
        lines = mt.block([("- ", "[escaped] a\\nb"), ("+ ", "a\nb")], "diff")
        self.assertEqual(lines[1:3], ["- [escaped] a\\\\nb", "+ a\\nb"])
        self.assertEqual(lines[3], "```")
        self.assertIn("lines 1, 2", lines[4])
        self.assertEqual(mt.code("(escaped)"), "`(escaped)`")
        self.assertEqual(mt.code("a\nb"), "`a\\nb`" + mt.ESCAPED)

    def test_block_keeps_own_prefix_and_indentation(self):
        self.assertEqual(mt.block([("  ", "ACTION N a"), ("", "\tx := 1;"), ("", "  y")]),
                         ["```", "  ACTION N a", "\tx := 1;", "  y", "```"])
        self.assertEqual(mt.block([("", "y  ")])[1], "y\\x20\\x20")

    def test_fence_is_longer_than_any_backtick_line(self):
        # export lines that are fences themselves neither close the block early nor leave it open after it
        for v in ("```", "````", "`````x", "a ``` b", "~~~", "~~~~~", "```diff"):
            lines = mt.block([("", v + "QZXQ"), ("", v), ("", "QZXQ")], "diff")
            found = md_structure.leaks("\n".join(lines + ["", "after QZXQ"]) + "\n", "QZXQ")
            self.assertEqual([live for _, _, live in found], ["after QZXQ"], lines)
        self.assertEqual(mt.fence(["````"])[0], "`````")
        self.assertEqual(mt.fence(["a"])[0], "```")

    def test_a_tab_is_escaped_in_a_span_and_kept_in_a_block(self):
        # in a span a tab shows as a space; in a code block it is indentation, and kept
        self.assertEqual(mt.code("a\tb"), "`a\\tb`" + mt.ESCAPED)
        self.assertEqual(mt.cell("a\tb"), "`a\\tb`" + mt.ESCAPED)
        self.assertEqual(mt.block([("", "\ta")])[1], "\ta")

    def test_trailing_spaces_are_visible(self):
        self.assertEqual(mt.code("a "), "`a\\x20`" + mt.ESCAPED)
        self.assertEqual(mt.code(" a"), "`\\x20a`" + mt.ESCAPED)
        self.assertEqual(mt.code("a  b"), "`a  b`")

    def test_pipe_in_a_table_cell(self):
        row = "| %s | %s |" % (mt.cell("a|b"), mt.cell("c\\|d"))
        self.assertEqual([c.strip() for c in md_structure.split_row(row)], ["", "`a|b`", "`c\\\\|d`" + mt.ESCAPED, ""])

    def test_long_values_are_cut_with_a_mark(self):
        v = "x" * (mt.LIMIT + 5)
        s = mt.code(v)
        digest = hashlib.sha256(v.encode()).hexdigest()[:12]
        self.assertIn("(cut: first %d of %d characters shown; SHA-256 %s)" % (mt.LIMIT, len(v), digest), s)
        self.assertNotEqual(s, mt.code(v[:-1] + "y"))
        self.assertEqual(mt.code("x" * mt.LIMIT), "`" + "x" * mt.LIMIT + "`")

    def test_long_block_lines_are_cut_with_a_note(self):
        # two code lines that differ only after the cut read differently: by the note after the block
        v = "x" * (2 * mt.LIMIT + 5)
        w = v[:-1] + "y"
        a, b = mt.block([("+ ", v)]), mt.block([("+ ", w)])
        self.assertEqual(a[1], "+ " + "x" * (2 * mt.LIMIT))
        self.assertEqual(a[1], b[1])
        for out, val in ((a, v), (b, w)):
            digest = hashlib.sha256(val.encode()).hexdigest()[:12]
            self.assertEqual(out[3], "Cut in the block above: line 1 (cut: first %d of %d characters shown; SHA-256 %s)."
                             % (2 * mt.LIMIT, len(val), digest))
        self.assertNotEqual(a, b)
        self.assertEqual(len(mt.block([("", "x" * (2 * mt.LIMIT))])), 3)

    def test_said_words_as_text_values_as_code(self):
        x = mt.Said("Tag %s changed: %s.", "a|b", ["c", "d\ne"])
        self.assertEqual(str(x), "Tag `a|b` changed: `c`, `d\\ne` (escaped).")
        self.assertEqual(mt.text(x), "Tag `a|b` changed: `c`, `d\\ne` (escaped).")
        self.assertEqual(mt.text(x, table=True), "Tag `a\\|b` changed: `c`, `d\\ne` (escaped).")
        self.assertEqual(mt.text(x + "!"), mt.code(str(x) + "!"))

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


class GraphicsIndex(unittest.TestCase):
    def test_own_indentation_is_not_export_text(self):
        """The drawing index writes Rungstone's own SFC indentation as it is, with no escape note for it."""
        out = tempfile.mkdtemp(prefix="rungstone-graphics-")
        try:
            p = subprocess.run([sys.executable, os.path.join(ROOT, "skills", "rungstone-plc", "scripts", "graphics.py"),
                                os.path.join(ROOT, "fixtures", "plc", "motion", "graphical", "Gantry_PLCopen.xml"),
                                "-o", out], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            with open(os.path.join(out, "index.md"), encoding="utf-8") as f:
                md = f.read()
        finally:
            shutil.rmtree(out, ignore_errors=True)
        self.assertIn("\n  ACTION N A_Out\n", md)
        self.assertNotIn("escapes", md)
        self.assertNotIn("\\x20", md)


class Checker(unittest.TestCase):
    """The checker finds export text put in without mdtext."""

    def test_raw_insertion_is_found(self):
        for raw in ("- %s", "| a | %s |", "# %s", "**%s**", "[%s](x)", "text %s text"):
            self.assertTrue(md_structure.leaks((raw % "QZXQ") + "\n", "QZXQ"), raw)

    def test_code_span_is_not_a_leak(self):
        for v in (ms.PAYLOAD, ms.GENTLE):
            md = "- %s\n\n| a | b |\n|---|---|\n| %s | x |\n\n%s\n" % (mt.code(v), mt.cell(v),
                                                                      "\n".join(mt.block([("", v)])))
            self.assertEqual(md_structure.leaks(md, ms.MARK), [], md)

    def test_link_destination_only_when_encoded(self):
        self.assertEqual(md_structure.leaks("![a](d/QZXQ_x%20.svg)\n", "QZXQ"), [])
        self.assertTrue(md_structure.leaks("![a](d/QZXQ x.svg)\n", "QZXQ"))
        self.assertTrue(md_structure.leaks("![a](d/QZXQ*x.svg)\n", "QZXQ"))

    def test_unseen_characters_are_found_inside_code_too(self):
        for ch in ("\ufe0f", "\u034f", "\u3164", "\u2800", "\u115f", "\uffa0", "\u200b", "\u202e", "\x00",
                   "\U000e0041", "\ue000"):
            self.assertTrue(md_structure.hidden("- `a%sb`\n" % ch), repr(ch))
            self.assertEqual(md_structure.hidden("- %s\n" % mt.code("a%sb" % ch)), [], repr(ch))
        self.assertEqual(md_structure.hidden("```\n\tx := 1;\n```\n"), [])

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

    def test_sweep(self):
        """Both modes, then every place the PLC skill and the command line call mdtext: each must have run."""
        import collections
        import md_sites
        import tag_data  # noqa: F401  (loaded, so its code() and fmt() are watched too)
        called = collections.Counter()
        with md_sites.record(called):
            for mode in ("fields", "all"):
                with self.subTest(mode=mode):
                    self.check(mode)
        static = md_sites.static_sites([p for p in md_sites.sources()
                                        if "/rungstone-plc/" in p.replace(os.sep, "/") or p.endswith("cli.py")])
        never, stale = md_sites.not_run(static, called)
        self.assertEqual(never, [], "Markdown writers the sweep never runs (%d of %d)" % (len(never), len(static)))
        self.assertEqual(stale, [], "md_sites.NOT_RUN entries that match no call")


class HtmlPage(html.parser.HTMLParser):
    WATCHED = ("href", "src", "style", "xlink:href", "action", "formaction", "class", "id", "for", "name")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.bad, self.tags, self.names, self.comments = [], 0, set(), 0

    def handle_starttag(self, tag, attrs):
        self.tags += 1
        self.names.add(tag)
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
        self.comments += 1
        if ms.MARK in d:
            self.bad.append(("comment", d[:80]))


def raw_markup(text):
    """The payload's markup pieces (a tag, a comment start, an entity) found in TEXT as written, unescaped: each
    piece sits between two markers in the payload, so an unescaped one reads MARK + piece + MARK (in any letter
    case, as a heading may change it). This needs no HTML parser, so it does not change with the parser's version.
    A piece that is the escaped form of another piece of a payload (the `&amp;` of the folder name's `&`) cannot be
    told from it this way and is left to the parser's checks."""
    import html as h
    low = text.lower()
    escaped = set(h.escape(y) for y in ms.PIECES + ["&"])
    return [("raw markup", x) for x in ms.PIECES if any(c in x for c in "<>&") and x not in escaped
            and (ms.MARK + x + ms.MARK).lower() in low]


def page_of(argv):
    code, out, err = ms.rs(argv)
    with open(argv[-1], encoding="utf-8") as f:
        text = f.read()
    os.remove(argv[-1])
    p = HtmlPage()
    p.feed(text)
    p.close()
    return text, p, err


class RungPage(unittest.TestCase):
    """what-changed --html with the same payload: it lands in text and quoted attribute values only."""

    def test_payload_stays_text(self):
        """Besides the payload never being in a tag, an attribute name, a link, a script or a comment, the page
        holds no tag or comment its own code does not write: every tag name in it is one the same pair's page
        without the payload holds, it has no comment where that page has none, and none of the payload's markup
        pieces is in it unescaped (raw_markup(), which does not depend on the parser)."""
        tmp = tempfile.mkdtemp(prefix="rungstone-page-sweep-")
        try:
            fx = ms.copy_fixtures(tmp)
            page = os.path.join(tmp, "page.html")
            for a, b in ms.pairs(fx):
                _, plain, _ = page_of(["what-changed", a, b, "--html", page])
                for mode in ("fields", "all"):
                    where = "%s %s" % (mode, a.replace(tmp, "T"))
                    with ms.hostile(mode):
                        text, p, err = page_of(["what-changed", a, b, "--html", page])
                    self.assertIn(ms.MARK, text, where)
                    self.assertGreater(p.tags, 50, where)
                    self.assertEqual(p.bad, [], where)
                    self.assertEqual(raw_markup(text), [], where)
                    # the payload holds a hidden character, so the page adds its own marks for it (page_text.py)
                    self.assertEqual(sorted(p.names - plain.names - {"details", "summary", "tspan", "bdi"}), [], where + ": tags the page does not write")
                    self.assertLessEqual(p.comments, plain.comments, where + ": comments the page does not write")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_check_finds_raw_markup(self):
        """The checks themselves: an unescaped piece of the payload is found with and without a parser."""
        text = "<p>%s</p>" % ms.PAYLOAD
        self.assertTrue(raw_markup(text))
        self.assertTrue(raw_markup(text.lower()))
        import html as h
        self.assertEqual(raw_markup("<p>%s</p>" % h.escape(ms.PAYLOAD)), [])
        p = HtmlPage()
        p.feed("<p>x<b>QZXQ</b><!--y--></p>")
        p.close()
        self.assertEqual((sorted(p.names), p.comments), (["b", "p"], 1))


class SkillReports(unittest.TestCase):
    """The HMI and operations reports, on their fixtures, with the payload in every string of their results."""

    def test_each(self):
        import markdown_sweep_skills as sk
        import md_sites
        tmp = tempfile.mkdtemp(prefix="rungstone-skill-sweep-")
        sites = os.path.join(tmp, "sites.json")
        env = dict(os.environ, RUNGSTONE_MD_SITES=sites)
        try:
            for tool in sk.TOOLS:
                p = subprocess.run([sys.executable, os.path.join(HERE, "markdown_sweep_skills.py"), tool,
                                    os.path.join(tmp, tool)], capture_output=True, text=True, timeout=600, env=env)
                self.assertEqual(p.returncode, 0, tool + "\n" + p.stderr[-2000:])
                self.assertIn(ms.MARK, p.stdout, tool)
                leaks = md_structure.leaks(p.stdout, ms.MARK) + md_structure.hidden(p.stdout)
                self.assertEqual(leaks, [], tool + "\n" + "\n".join("L%d %s: %r" % (n, why, live[:200])
                                                                    for n, why, live in leaks[:5]))
            called, _ = md_sites.load(sites)
            static = md_sites.static_sites([p for p in md_sites.sources()
                                            if "/rungstone-hmi-scada/" in p.replace(os.sep, "/")
                                            or "/rungstone-ops/" in p.replace(os.sep, "/")])
            never, stale = md_sites.not_run(static, called)
            self.assertEqual(never, [], "Markdown writers the sweep never runs (%d of %d)" % (len(never), len(static)))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
