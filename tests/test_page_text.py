"""What a review page shows for a name is the name the export holds: invisible and direction-changing characters are
written as their code, names with characters outside plain ASCII are numbered, and a page that could not be made never
leaves an older one in its place."""
import html
import json
import os
import re
import stat
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_ladder_page import FIX, L5X, V1, V2, Case, cli, lp, routine, run_cli  # noqa: E402
from test_rung_page import audit, rll_l5x  # noqa: E402
import page_text as pt  # noqa: E402
import rung_page as rp  # noqa: E402

RLO, PDF, ZWSP = "\u202e", "\u202c", "\u200b"
HIDDEN = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u200c\u200d\u200e\u200f\u061c\u2060\ufeff\u00ad\u00a0\u2028\u3164"
CYR = "Mot\u043er"      # with a Cyrillic o


class Pages(Case):
    def both(self, before, after, comment=None):
        """{command: page} for two versions of one routine."""
        a = self.write("a/P.L5X", rll_l5x([(t, comment) for t in before]))
        b = self.write("b/P.L5X", rll_l5x([(t, comment) for t in after]))
        out = {}
        for cmd, flag in (("diff", "--ladder-html"), ("what-changed", "--html")):
            p = os.path.join(self.tmp, cmd + ".html")
            code, _, err = run_cli(cmd, a, b, flag, p)
            self.assertEqual(code, 1, err)
            with open(p, encoding="utf-8") as f:
                out[cmd] = f.read()
            extra = ("data-routine", "data-unit", "data-q")
            self.assertEqual([x for x in audit(out[cmd]).bad if not any(y in x for y in extra)], [])
        return out


class Hidden(Pages):
    def test_no_hidden_character_reaches_a_page(self):
        rungs = ["XIC(Tag_%solleh)XIO(Stop_PB)OTE(Motor);" % RLO, "XIC(T%sg)MOV(a%sb,c)OTE(Q);" % (ZWSP, HIDDEN)]
        for cmd, page in self.both(rungs, [rungs[0].replace("XIO", "XIC"), rungs[1].replace("OTE", "OTL")],
                                   "Interlock %sdekcehc ton - ok" % RLO).items():
            with self.subTest(cmd=cmd):
                self.assertEqual([c for c in HIDDEN if c in page], [])
                self.assertRegex(page, r"Tag_<tspan[^>]*>\[U\+202E\]</tspan>olleh")        # in the drawing
                self.assertRegex(page, r'Tag_<span class="uc">U\+202E</span>olleh')         # in the rung text
                self.assertRegex(page, r'Interlock <span class="uc">U\+202E</span>dekcehc')
                self.assertIn("RIGHT-TO-LEFT OVERRIDE", page)
                self.assertIn("hide characters", page)

    def test_two_names_that_look_alike_are_told_apart(self):
        for other in (CYR, "Mot%sor" % ZWSP, "Moto\u0301r"):
            with self.subTest(name=ascii(other)):
                for page in self.both(["XIC(Motor)OTE(y);"], ["XIC(%s)OTE(y);" % other]).values():
                    self.assertRegex(page, r'<tspan[^>]*>\[#1\]</tspan>')
                    self.assertIn('<span class="nn" data-n="#1">', page)
                    self.assertIn('id="names"', page)
        for page in self.both(["XIC(Mot\u043er)OTE(y);"], ["XIC(Mot\u03bfr)OTE(y);"]).values():    # Cyrillic, Greek
            self.assertIn("[#1]", page)
            self.assertIn("[#2]", page)
            self.assertIn("CYRILLIC SMALL LETTER O", page)
            self.assertIn("GREEK SMALL LETTER OMICRON", page)

    def test_right_to_left_names_do_not_move_their_neighbours(self):
        a, b = "\u05d0\u05d1", "\u05d2\u05d3"
        for page in self.both(["MOV(%s,%s)OTE(y);" % (a, b)], ["MOV(%s,%s)OTL(y);" % (a, b)]).values():
            for name in (a, b):
                self.assertIn("<bdi>%s</bdi>" % name, page)
                self.assertRegex(page, r'<tspan direction="rtl" unicode-bidi="isolate">%s</tspan>' % name)
            body = re.sub(r"<(bdi|tspan)[^>]*>[^<]*</\1>", "", page)
            self.assertNotIn(a, re.sub(r'="[^"]*"|<title>[^<]*</title>', "", body))

    def test_the_mark_cannot_be_forged(self):
        for page in self.both(["XIC(a)OTE(y);"], ["XIC(a\u27e6U+202E\u27e7)OTE(y);"]).values():
            self.assertIn("U+27E6", page)
            self.assertNotIn(">[U+202E]<", page)

    def test_ascii_pages_carry_no_mark(self):
        for page in self.both(["XIC(a)OTE(y);"], ["XIC(b)OTE(y);"]).values():
            self.assertNotIn('id="names"', page)
            self.assertNotIn("class=\"nn\"", page)

    def test_rung_text_with_such_names_is_still_laid_out(self):
        for page in self.both(["XIC(%s)OTE(y);" % CYR], ["XIO(%s)OTE(y);" % CYR]).values():
            self.assertIn('class="rt"', page)
            self.assertNotIn("Shown as one line", page)

    def test_text_outputs_write_codes(self):
        a = self.write("a/P.L5X", rll_l5x([("XIC(Tag_%solleh)OTE(y);" % RLO, "c%s" % RLO)]))
        b = self.write("b/P.L5X", rll_l5x([("XIO(Tag_%solleh)OTE(y);" % RLO, "d%s" % ZWSP)]))
        for cmd in ("diff", "review", "what-changed"):
            for flags in ((), ("--json",)):
                out = run_cli(cmd, a, b, *flags)[1]
                self.assertEqual([c for c in HIDDEN if c in out], [], (cmd, flags))
                self.assertIn("\\u202e", out)

    def test_drawing_files_write_codes(self):
        with open(os.path.join(FIX, "ai_change", "before", "Press_Cell_PLCopen.xml"), encoding="utf-8") as f:
            text = f.read()
        name = re.search(r"<variable>(\w+)</variable>", text).group(1)
        a = self.write("a/x.xml", text)
        b = self.write("b/x.xml", text.replace("<variable>%s<" % name, "<variable>%s%s<" % (name, RLO)))
        run_cli("diff", a, b, "--svg-dir", os.path.join(self.tmp, "svg"))
        got = ""
        for d, _, names in os.walk(os.path.join(self.tmp, "svg")):
            for n in names:
                with open(os.path.join(d, n), encoding="utf-8") as f:
                    got += f.read()
        self.assertIn("U+202E", got)
        self.assertNotIn(RLO, got)


class EmptyLegs(Pages):
    def test_a_change_beside_an_empty_leg_still_gives_the_page(self):
        for x, y in (("XIC(a)[ ,XIC(b) ]OTE(c);", "XIC(a)[ ,XIC(d) ]OTE(c);"), ("XIC(a)[ ,OTE(b) ];", "XIC(a);"),
                     ("[ , ,XIC(b) ]OTE(c);", "[ , ]OTE(c);"), ("[XIC(a) , ,XIC(b) ]OTE(c);", "[XIC(a) , ]OTE(c);"),
                     ("[XIC(a) , ,XIC(b) ]OTE(c);", "XIC(a)OTE(c);")):
            for p, q in ((x, y), (y, x)):
                with self.subTest(old=p, new=q):
                    self.both([p], [q])

    def test_only_an_empty_leg_is_called_empty(self):
        def legs(text):
            return re.findall(r'<div class="ln leg( empty)?" data-leg="(\d)"', rp.rung_text_html(text)[0])
        self.assertEqual(legs("[XIC(z) ,[XIC(a) ,XIC(b) ]XIO(h) ]OTE(y);"), [("", "1"), ("", "2"), ("", "1"), ("", "2")])
        self.assertEqual(legs("[ ,XIC(b) , ]OTE(y);"), [(" empty", "1"), ("", "2"), (" empty", "3")])


class Files(Case):
    CMDS = (("diff", "--ladder-html", "ladder_page"), ("what-changed", "--html", "page"))

    def test_a_failed_build_leaves_no_older_page(self):
        for cmd, flag, key in self.CMDS:
            out = self.write(cmd + ".html", "OLD PAGE")
            with mock.patch.object(lp if cmd == "diff" else rp, "page", side_effect=ValueError("no")), \
                    mock.patch.dict(sys.modules, {"ladder_page": lp, "rung_page": rp}):
                code, text, err = run_cli(cmd, V1, V2, flag, out)
            self.assertEqual(code, cli.INTERNAL, err)
            self.assertTrue(text)
            with open(out, encoding="utf-8") as f:
                got = f.read()
            self.assertNotIn("OLD PAGE", got)
            self.assertIn("No result", got)

    def test_a_comparison_that_stops_leaves_no_older_page(self):
        import diff_exports as de
        out = self.write("p.html", "OLD PAGE")
        with mock.patch.object(de, "run_inputs", side_effect=RuntimeError("x")), \
                mock.patch.dict(sys.modules, {"diff_exports": de}):
            self.assertNotIn(run_cli("diff", V1, V2, "--ladder-html", out)[0], (0, 1))
        with open(out, encoding="utf-8") as f:
            self.assertIn("No result", f.read())

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, "needs file permissions")
    def test_a_page_that_cannot_be_written_keeps_the_comparison(self):
        shut = os.path.join(self.tmp, "shut")
        os.makedirs(shut)
        old = self.write("ro.html", "OLD PAGE")
        os.chmod(old, stat.S_IRUSR)
        os.chmod(shut, stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(os.chmod, shut, stat.S_IRWXU)
        folder = os.path.join(self.tmp, "folder.html")
        os.makedirs(folder)
        for cmd, flag, key in self.CMDS:
            want = run_cli(cmd, V1, V2)[1]
            for out in (os.path.join(shut, "p.html"), os.path.join(shut, "new", "p.html"), folder, old,
                        os.path.join(old, "p.html")):
                with self.subTest(cmd=cmd, out=os.path.relpath(out, self.tmp)):
                    code, text, err = run_cli(cmd, V1, V2, flag, out)
                    self.assertEqual((code, text), (cli.INTERNAL, want))
                    self.assertIn("could not be written", err)
                    self.assertNotIn("could not read the input", err)
                    self.assertNotIn("internal error", err)
                    if out == old:
                        self.assertIn("earlier run", err)
                    js = json.loads(run_cli(cmd, V1, V2, "--json", flag, out)[1])
                    self.assertIn("could not be written", js[key]["error"])


class NothingRead(Case):
    """A page never reads as "no change" when nothing was compared, and says first when something was not."""
    CMDS = (("diff", "--ladder-html"), ("what-changed", "--html"))
    NO_CHANGE = re.compile(r"(?i)no (?:ladder )?(?:routine|rung|differences?|change)s?\b[^.]{0,40}(?:changed|found|differ|in what)|"
                           r"found no change|\b0 (?:routine|tag|textual|need)|no changes?\b|unchanged")

    def page(self, cmd, flag, a, b):
        p = os.path.join(self.tmp, cmd + ".html")
        code, text, err = run_cli(cmd, a, b, flag, p)
        with open(p, encoding="utf-8") as f:
            got = f.read()
        main = got.split("<main>", 1)[1]
        return code, text, got, " ".join(html.unescape(re.sub(r"<[^>]*>", " ", main)).split())

    @staticmethod
    def said(text):
        """The coverage sentence of the text output, without its Markdown."""
        return next(x for x in text.split("\n") if x.startswith("**N")).replace("**", "")

    def test_nothing_read(self):
        bad, bad2 = self.write("x.L5X", "junk"), self.write("w.L5X", "other junk")
        folder, folder2 = [os.path.dirname(self.write(d + "/P.L5X", "junk " + d)) for d in ("a", "b")]
        for a, b in ((bad, bad2), (folder, folder2), (bad, V2), (V1, bad)):
            for cmd, flag in self.CMDS:
                with self.subTest(cmd=cmd, a=os.path.basename(a), b=os.path.basename(b)):
                    code, text, page, words = self.page(cmd, flag, a, b)
                    self.assertEqual(code, cli.INPUT)
                    said = self.said(text)
                    self.assertTrue(said.startswith("Nothing was analysed. "), said)
                    self.assertTrue(words.startswith(said), words[:300])
                    self.assertIn("<title>Nothing was analysed", page)
                    self.assertNotIn("<svg", page)
                    self.assertNotIn("data-unit", page)
                    self.assertIsNone(self.NO_CHANGE.search(words.replace(said, "")), words)
                    self.assertIn("Could not identify the format", words)       # what was not read, and why
                    if V2 in (a, b):        # a withheld safety rung of the side that was read is still named
                        self.assertIn("Has the safety team reviewed", words)

    def test_part_not_read(self):
        dirs = []
        for d, v in (("a", V1), ("b", V2), ("c", V1)):
            with open(v, encoding="utf-8") as f:
                self.write(d + "/P.L5X", f.read())
            dirs.append(os.path.dirname(self.write(d + "/z.L5X", "junk " + d)))
        for a, b in ((dirs[0], dirs[1]), (dirs[0], dirs[2])):      # with a ladder change, and with none
            said = self.said(run_cli("diff", a, b)[1])
            self.assertTrue(said.startswith("Not everything was analysed. "), said)
            for cmd, flag in self.CMDS:
                with self.subTest(cmd=cmd, b=os.path.basename(b)):
                    code, text, _, words = self.page(cmd, flag, a, b)
                    self.assertEqual(code, cli.ATTENTION)
                    self.assertTrue(words.startswith("Not everything was analysed. "), words[:300])
                    if cmd == "diff":
                        self.assertTrue(words.startswith(said), words[:300])
                    else:       # its text says it as a count
                        line = next(x for x in text.split("\n") if x.startswith("- Could not read or compare: "))
                        self.assertIn(line[2:].replace("*", ""), words[:600])

    def test_read_in_part(self):
        """One rung of a file that was read could not be: the page starts with the count the text gives."""
        code, text, _, words = self.page("what-changed", "--html", V1, V2)
        self.assertNotIn("**Not everything", text)
        line = next(x for x in text.split("\n") if x.startswith("- Could not read or compare: "))
        self.assertTrue(words.startswith(line[2:].replace("*", "")), words[:300])

    def test_all_read(self):
        a, b = [self.write(d + "/P.L5X", L5X % routine(["XIC(%s)OTE(y);" % d])) for d in "ab"]
        for cmd, flag in self.CMDS:
            page = self.page(cmd, flag, a, b)[2]
            self.assertNotIn("was analysed", page)
            self.assertNotIn('id="coverage"', page)


class Size(Case):
    def test_a_long_routine_stays_small_and_loses_nothing(self):
        before = ["XIC(In_%d)[XIC(A) ,XIO(B_%d) ]TON(T_%d,?,?)OTE(Out_%d);" % (i, i, i, i) for i in range(1500)]
        after = list(before)
        for i in (3, 700, 1400):
            after[i] = after[i].replace("XIC(A)", "XIO(A)")
        del after[900]
        page, st = self.rungs(before, after)
        self.assertLess(len(page), 3000000)
        for side, n in (("old", 1500), ("new", 1499)):
            self.assertEqual(st["rungs"][side], n)
            self.assertEqual(st["drawn"][side] + st["text"][side] + st["withheld"][side] + st["listed"][side], n)
            self.assertEqual(len(re.findall('data-unit="%s"' % side, page)), n)
        self.assertEqual(len(re.findall('class="row changed"', page)), 4)
        self.assertRegex(page, r"1,\d\d\d unchanged rungs are listed as text")
        for i in (50, 650, 1200):       # in the list, whole
            self.assertIn("OTE(Out_%d);" % i, page)
        self.assertRegex(page, r"Rung 1200 \(was 1201\)")

    def test_a_long_new_routine_is_capped_with_its_text_shown(self):
        n = lp.MAX_WHOLE + 40
        a = self.write("a/P.L5X", L5X % routine(["XIC(a)OTE(b);"]))
        b = self.write("b/P.L5X", L5X % (routine(["XIC(a)OTE(b);"]) + routine(["XIC(I%d)OTE(O%d);" % (i, i) for i in range(n)], "N")))
        page, st = self.build(a, b)
        self.assertEqual((st["drawn"]["new"], st["text"]["new"]), (lp.MAX_WHOLE, 40))
        self.assertIn("OTE(O%d);" % (n - 1), page)

    def test_short_routines_are_drawn_whole_as_before(self):
        _, st = self.rungs(["XIC(a%d)OTE(b%d);" % (i, i) for i in range(40)], ["XIC(a%d)OTE(b%d);" % (i, i) for i in range(39)])
        self.assertEqual(st["listed"], {"old": 0, "new": 0})


if __name__ == "__main__":
    unittest.main()
