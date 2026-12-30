"""ladder_page.py and `rungstone diff --ladder-html`: every changed ladder routine drawn whole, before and after.

python3 -m unittest discover -s tests -p 'test_ladder_page.py'
"""
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, ROOT)
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rungstone import cli  # noqa: E402
import diff_exports as de  # noqa: E402
import ladder_page as lp  # noqa: E402
import review_change as rc  # noqa: E402
from test_rung_page import Audit  # noqa: E402  (the markup allow-list the what-changed page is held to)

FIX = os.path.join(ROOT, "fixtures", "plc")
V1, V2 = [os.path.join(FIX, "ladder_page", v, "Filler.L5X") for v in ("v1", "v2")]
L5X = """<?xml version="1.0"?><RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.01" TargetName="P" TargetType="Program">
<Controller Use="Context" Name="C"><Programs Use="Context"><Program Use="Target" Name="P"><Routines>%s</Routines></Program></Programs>
</Controller></RSLogix5000Content>"""


def routine(rungs, name="R"):
    return '<Routine Name="%s" Type="RLL"><RLLContent>%s</RLLContent></Routine>' % (name, "".join(
        '<Rung Number="%d" Type="N"><Text><![CDATA[%s]]></Text></Rung>' % (i, t) for i, t in enumerate(rungs)))


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ladder-page-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def build(self, old, new):
        """(page, stats) for two files."""
        keep = {}
        res = de.run_inputs(old, new, [], 1, keep=keep)
        res["old"], res["new"] = old, new
        return lp.page(res, keep, "FULL-DIFF-TEXT", ("old.L5X", "new.L5X"))

    def rungs(self, before, after):
        return self.build(self.write("a/P.L5X", L5X % routine(before)), self.write("b/P.L5X", L5X % routine(after)))


class WholeRoutine(Case):
    @classmethod
    def setUpClass(cls):
        keep = {}
        cls.res = de.run_inputs(V1, V2, [], 1, keep=keep)
        cls.res["old"], cls.res["new"] = V1, V2
        cls.html, cls.stats = lp.page(cls.res, keep, "FULL-DIFF-TEXT", ("v1", "v2"))

    def routine(self, name):
        return self.html.split('data-routine="Filler/%s"' % name, 1)[1].split('class="routine"', 1)[0]

    def test_every_rung_of_both_versions_is_counted_once(self):
        # v1: Fill 13 rungs, Purge 1. v2: Fill 13, Rinse 2.
        self.assertEqual(self.stats["rungs"], {"old": 14, "new": 15})
        self.assertEqual(self.stats["drawn"], {"old": 12, "new": 13})
        self.assertEqual(self.stats["text"], {"old": 1, "new": 1})
        self.assertEqual(self.stats["withheld"], {"old": 1, "new": 1})
        self.assertEqual(len(re.findall(r'data-unit="old"', self.html)), 14)
        self.assertEqual(len(re.findall(r'data-unit="new"', self.html)), 15)

    def test_unchanged_rungs_are_drawn_too_and_long_runs_are_folded(self):
        fill = self.routine("Fill")
        for name in ("CTU", "TON", "RES", "ONS", "Case_Log"):
            self.assertIn('data-mnemonic="%s"' % name, fill)
        self.assertRegex(fill, r"<summary>\d+ unchanged rungs")

    def test_rungs_stand_in_the_order_of_the_new_version_with_removed_ones_in_place(self):
        fill = self.routine("Fill")
        got = [(int(a) if a else None, int(b) if b else None)
               for a, b in re.findall(r'class="row[^"]*" data-old="(\d*)" data-new="(\d*)"', fill)]
        self.assertEqual(got, [(0, 0), (1, 1), (2, 2), (3, 3), (None, 4)] + [(i, i + 1) for i in range(4, 12)] + [(12, None)])

    def test_nested_branch_change_is_marked(self):
        fill = self.routine("Fill")
        self.assertRegex(fill, r'class="el removed" data-mnemonic="XIC"')
        self.assertRegex(fill, r'class="el added" data-mnemonic="XIC"')
        self.assertRegex(fill, r'class="el changed" data-mnemonic="TON"')
        self.assertEqual(len(re.findall(r'class="el changed" data-mnemonic="TON"', fill)), 2)

    def test_unreadable_rung_is_its_text_on_both_sides(self):
        fill = self.routine("Fill")
        self.assertIn("Not drawn, shown as text", fill)
        for t in ("XIC(Legacy_In)OTE(Legacy_Out;", "XIC(Legacy_In)XIC(Legacy_En)OTE(Legacy_Out;"):
            self.assertIn(t, fill)
        self.assertIn("Filler/Fill rung 11", self.stats["text_rungs"])

    def test_safety_rung_is_named_and_its_text_never_shown(self):
        self.assertIn("Withheld", self.routine("Fill"))
        self.assertNotIn("Gate_Out", self.html)

    def test_comment_change_on_an_unchanged_rung_is_said(self):
        self.assertIn("Comment changed: Case is full at 24 bottles", self.routine("Fill"))

    def test_added_and_removed_routines_are_drawn(self):
        self.assertIn('data-mnemonic="TOF"', self.routine("Rinse"))
        self.assertIn("Purge_Valve", self.routine("Purge"))
        self.assertIn("added", self.routine("Rinse"))

    def test_what_the_page_does_not_draw_is_named(self):
        rest = self.html.split('id="not-here"', 1)[1]
        self.assertIn("Filler/Rate", rest)              # Structured Text, changed
        self.assertIn("Filler/Idle", rest)              # ladder, not changed
        self.assertIn("FULL-DIFF-TEXT", rest)

    def test_every_review_question_is_on_the_page_once(self):
        qs = rc.review(self.res)["questions"]
        self.assertTrue(qs)
        for q in qs:
            self.assertEqual(len(re.findall(r'data-q="%s"|\(%s\)' % (q["id"], q["id"]), self.html)), 1, q)
        self.assertEqual(self.stats["questions"]["total"], len(qs))
        self.assertEqual(sum(self.stats["questions"][k] for k in ("beside_rungs", "routine", "elsewhere")), len(qs))

    def test_question_stands_in_the_row_of_its_rung(self):
        rows = re.split(r'(?=<div class="row)', self.routine("Fill"))
        row0 = next(r for r in rows if 'data-old="0" data-new="0"' in r)
        self.assertIn("Was dropping it as a condition intended", row0)
        row1 = next(r for r in rows if 'data-old="1" data-new="1"' in r)
        self.assertIn("3000 -&gt; 4500", row1)

    def test_self_contained_markup_only(self):
        a = Audit()
        a.feed(self.html)
        extra = ("data-routine", "data-unit", "data-q")
        self.assertEqual([b for b in a.bad if not any(x in b for x in extra)], [])
        self.assertIn("script-src 'none'", self.html)
        self.assertNotRegex(self.html, r"(?i)<script|https?://(?!www\.w3\.org/2000/svg)|url\(|@import")


class Hard(Case):
    def test_no_rung_is_lost_whatever_the_rungs_are(self):
        deep = "[" * 66 + "XIC(d)" + "]" * 66 + "OTE(q);"
        cases = [
            (["XIC(a)OTE(y);", "XIC(b)OTE(z);"], ["XIC(b)OTE(z);", "XIC(a)OTE(y);"]),                # swapped
            (["XIC(a)OTE(y);"] * 4, ["XIC(a)OTE(y);"] * 6),                                           # twins
            (["XIC(a)OTE(y);", deep], ["XIC(a)XIC(n)OTE(y);"]),                                       # too deep, one side
            (["XIC(a)OTE(y);", deep], ["XIC(a)XIC(n)OTE(y);", deep.replace("XIC", "XIO")]),           # too deep, changed
            (["XIC(a)OTE(y);", "XIC(a"], ["XIC(a)XIO(b)OTE(y);", "XIC(a"]),                           # unread, same text
            ([";", "XIC(a)OTE(y);"], ["XIC(a)XIC(c)OTE(y);"]),                                        # empty rung
            (["CROUT(a,b);", "XIC(a)OTE(y);"], ["XIC(a)XIC(c)OTE(y);", "CROUT(a,c);", "ROUT(q);"]),   # withheld
        ]
        for before, after in cases:
            page, st = self.rungs(before, after)
            self.assertEqual(st["rungs"], {"old": len(before), "new": len(after)}, before)
            for side in ("old", "new"):
                self.assertEqual(st["drawn"][side] + st["text"][side] + st["withheld"][side], st["rungs"][side], before)
                self.assertEqual(page.count('data-unit="%s"' % side), st["rungs"][side], before)

    def test_too_deep_rung_changed_is_said_as_changed_text(self):
        deep = "[" * 66 + "XIC(d)" + "]" * 66 + "OTE(q);"
        page, st = self.rungs(["XIC(a)OTE(y);", deep], ["XIC(a)XIC(n)OTE(y);", deep.replace("XIC(d)", "XIO(d)")])
        self.assertIn("text differs", page)
        self.assertEqual(st["text"], {"old": 1, "new": 1})

    def test_a_rung_left_out_stops_the_page(self):
        with mock.patch.object(lp, "rows_of", lambda *a, **k: []):
            with self.assertRaises(lp.RungLost):
                self.rungs(["XIC(a)OTE(y);"], ["XIO(a)OTE(y);"])

    def test_hostile_names_are_escaped(self):
        evil = 'XIC(a<script>alert(1)</script>)OTE("><img src=x>);'
        page, _ = self.rungs(["XIC(a)OTE(y);", evil], ["XIC(b)OTE(y);", evil])
        self.assertNotIn("<script", page)
        self.assertNotIn("<img", page)


class OtherFormats(Case):
    def pair(self, *names):
        return [os.path.join(FIX, *n) for n in names]

    def test_l5k_rungs_are_drawn(self):
        with open(os.path.join(FIX, "l5k", "Fill_Station.L5K"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("XIC(", text)
        a, b = self.write("a/F.L5K", text), self.write("b/F.L5K", text.replace("XIC(", "XIO(", 1))
        page, st = self.build(a, b)
        self.assertGreater(st["drawn"]["new"], 0)
        self.assertEqual(st["text"], {"old": 0, "new": 0})
        self.assertIn('class="el changed" data-mnemonic="XIO"', page)

    def test_rung_text_file_is_drawn(self):
        page, st = self.build(*self.pair(("ladder_page", "v1", "Filler_rungs.txt"), ("ladder_page", "v2", "Filler_rungs.txt")))
        self.assertEqual(st["drawn"], {"old": 10, "new": 10})

    def test_plcopen_ladder_is_drawn(self):
        page, st = self.build(*self.pair(("ai_change", "before", "Press_Cell_PLCopen.xml"),
                                         ("ai_change", "after", "Press_Cell_PLCopen.xml")))
        self.assertGreater(st["drawn"]["new"], 0)

    def test_slc_ascii_and_siemens_ladder_are_text_and_counted(self):
        with open(os.path.join(FIX, "two_tank", "two_tank_slc.txt"), encoding="utf-8") as f:
            text = f.read()
        a, b = self.write("a/t.txt", text), self.write("b/t.txt", text.replace("16384", "16000"))
        page, st = self.build(a, b)
        self.assertEqual(st["drawn"], {"old": 0, "new": 0})
        self.assertEqual(st["text"], {"old": 7, "new": 7})
        self.assertIn("SCP I:3.0 3277 16000 0 1000 N7:0", page)
        page, st = self.build(*self.pair(("graphical", "siemens", "FB_Conveyor_LAD_v1.xml"),
                                         ("graphical", "siemens", "FB_Conveyor_LAD_v2.xml")))
        self.assertEqual(st["drawn"], {"old": 0, "new": 0})
        self.assertGreater(st["text"]["new"], 0)


class CommandLine(Case):
    def test_diff_output_is_the_same_with_and_without_the_page(self):
        out = os.path.join(self.tmp, "out", "ladder.html")
        plain, with_page = run_cli("diff", V1, V2), run_cli("diff", V1, V2, "--ladder-html", out)
        self.assertEqual(plain, with_page)
        self.assertEqual(plain[0], 1)
        with open(out, encoding="utf-8") as f:
            self.assertIn("<!DOCTYPE html>", f.read())

    def test_json_names_the_page_only_when_asked(self):
        out = os.path.join(self.tmp, "ladder.html")
        self.assertNotIn("ladder_page", json.loads(run_cli("diff", V1, V2, "--json")[1]))
        got = json.loads(run_cli("diff", V1, V2, "--json", "--ladder-html", out)[1])["ladder_page"]
        self.assertEqual(got["text"], {"old": 1, "new": 1})

    def test_never_writes_into_an_input_and_inputs_stay_as_they_were(self):
        folder = os.path.join(self.tmp, "in")
        shutil.copytree(os.path.dirname(V1), folder)
        code, _, err = run_cli("diff", folder, os.path.dirname(V2), "--ladder-html", os.path.join(folder, "x.html"))
        self.assertEqual(code, cli.INPUT, err)
        self.assertEqual(sorted(os.listdir(folder)), sorted(os.listdir(os.path.dirname(V1))))

        def digest(p):
            with open(p, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        before = digest(V1)
        code, _, err = run_cli("diff", V1, V2, "--ladder-html", V1)
        self.assertEqual(code, cli.INPUT, err)
        self.assertEqual(digest(V1), before)

    def test_a_page_that_fails_leaves_the_diff_whole_and_says_so(self):
        out = os.path.join(self.tmp, "ladder.html")
        want = run_cli("diff", V1, V2)[1]
        with mock.patch.object(lp, "page", side_effect=lp.RungLost("a rung is missing")), \
                mock.patch.dict(sys.modules, {"ladder_page": lp}):
            code, text, err = run_cli("diff", V1, V2, "--ladder-html", out)
        self.assertEqual((code, text), (cli.INTERNAL, want))
        self.assertIn("a rung is missing", err)
        self.assertFalse(os.path.exists(out))

    def test_no_change_still_gives_a_page_that_says_so(self):
        out = os.path.join(self.tmp, "ladder.html")
        self.assertEqual(run_cli("diff", V1, V1, "--ladder-html", out)[0], run_cli("diff", V1, V1)[0])
        with open(out, encoding="utf-8") as f:
            self.assertIn("No ladder routine changed", f.read())

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_git_revisions(self):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(repo)
        git = lambda *a: subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com"]  # noqa: E731
                                        + list(a), check=True, capture_output=True)
        git("init", "-q")
        for v in (V1, V2):
            shutil.copy(v, os.path.join(repo, "Filler.L5X"))
            git("add", "."), git("commit", "-qm", "x")
        out = os.path.join(self.tmp, "ladder.html")
        self.assertEqual(run_cli("diff", "--git", "HEAD~1", "HEAD", "--repo", repo, "--ladder-html", out)[0], 1)
        with open(out, encoding="utf-8") as f:
            page = f.read()
        self.assertIn('data-routine="Filler/Fill"', page)
        self.assertNotIn("rungstone-diff-", page)   # the temporary checkout is not named


if __name__ == "__main__":
    unittest.main()
