"""The what-changed page read back by an independent reader (tools/rung_page_check.py).

The reader takes only the emitted HTML and SVG and rebuilds the logic from the drawing's coordinates: which
elements are in series, which in parallel, what each glyph is, and which elements carry a change mark. It shares
no code with rung_page.py, graph_model.py or graph_diff.py, and parses the rung text and the PLCopen XML with its
own parsers.

Tests marked expectedFailure are findings of the independent review of the page (each names the problem and
how to reproduce it). They fail today on purpose; when the page is fixed they report an unexpected success, and
the marker comes off.

python3 -m unittest discover -s tests -p 'test_rung_page_check.py'
"""
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import rung_page_check as K  # noqa: E402
import rung_page_browser as B  # noqa: E402

FIX = os.path.join(ROOT, "fixtures")
SAFETY_INS = re.compile(r"\b(DCS\w*|DCM|DCA\w*|DIN|EMD|ESTOP|ENPEN|FPMS|FSBM|LC|RIN|ROUT|SMAT|THRS\w*|TSAM|TSSM|CROUT)\(")
RLL_FIXTURES = [os.path.join(FIX, p) for p in (
    "plc/motion/rockwell/Lift_Bad.L5X", "plc/motion/rockwell/Lift_Good.L5X", "plc/timers_hmi/Fill_Station.L5X",
    "plc/graphical/rockwell/Mixer_v1.L5X", "plc/graphical/rockwell/Mixer_v2.L5X", "plc/estop/Conveyor_Cell.L5X",
    "ops/pid/TIC_101_PIDE.L5X", "ops/pump_station/Pump_Station.L5X")]
LD_FIXTURES = [os.path.join(FIX, p) for p in (
    "plc/graphical/plcopen/Batch_v1.xml", "plc/graphical/plcopen/Batch_v2.xml",
    "plc/ai_change/before/Press_Cell_PLCopen.xml")]
PRESS_AFTER = os.path.join(FIX, "plc/ai_change/after/Press_Cell_PLCopen.xml")


def what_changed(before, after, page, *extra):
    p = subprocess.run([sys.executable, "-m", "rungstone", "what-changed", before, after, "--html", page] + list(extra),
                       cwd=ROOT, capture_output=True, text=True)
    return p


def safety_excluded(page):
    """Names the page lists under Safety-related (excluded on purpose)."""
    return set(K.unescape(x) for x in re.findall(
        r'<tr><td>Safety-related \(excluded on purpose\)</td><td>[^<]*</td><td class="mono">([^<]*)</td>', page))


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rs-check-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, *p):
        return os.path.join(self.tmp, *p)

    def page_for(self, before_rungs, after_rungs):
        """The page for two one-routine L5X files built from (rung text, comment) lists."""
        a, b, page = self.path("a.L5X"), self.path("b.L5X"), self.path("p.html")
        open(a, "w", encoding="utf-8").write(K.l5x_doc(before_rungs))
        open(b, "w", encoding="utf-8").write(K.l5x_doc(after_rungs))
        p = what_changed(a, b, page)
        self.assertNotIn("Traceback", p.stderr)
        self.assertNotIn("internal error", p.stderr)
        return p, open(page, encoding="utf-8").read()

    def draw_all(self, src, strip, ext):
        """Every ladder network of src drawn: src compared with a copy of itself with the networks taken out."""
        text = open(src, encoding="utf-8-sig").read()
        before = self.path("before" + ext)
        os.makedirs(self.path("after"), exist_ok=True)
        after = self.path("after", os.path.basename(src))
        open(before, "w", encoding="utf-8").write(re.sub(strip[0], strip[1], text, flags=re.S))
        shutil.copy(src, after)
        page = self.path("p.html")
        p = what_changed(before, after, page, "--exit-zero")
        self.assertEqual(p.returncode, 0, p.stderr[-500:])
        return open(page, encoding="utf-8").read(), after


class ReaderSelfTest(unittest.TestCase):
    """The reader itself: rung text parsing and canonical trees, and a drawing it must refuse."""

    def test_text_parser(self):
        t = K.canon(K.rung_text_tree("XIC(a) [XIO(b) ,XIC(c[1,2]) [,XIC(d)] ] MOV(x.y,z) OTE(q);"))
        self.assertEqual(K.show(t), "XIC(a) [XIO(b),XIC(c[1,2]) [-,XIC(d)]] MOV(x.y,z) OTE(q)")
        self.assertEqual(K.canon(K.rung_text_tree("[XIC(a)] OTE(b);")), K.canon(K.rung_text_tree("XIC(a) OTE(b);")))
        with self.assertRaises(ValueError):
            K.rung_text_tree("XIC(a [OTE(b);")

    def test_edits_round_trip(self):
        tree = K.rung_text_tree("XIC(a) [XIO(b),XIC(c)] OTE(d);")
        self.assertEqual(K.serialize(K.tuple_tree(K._copy(tree))), "XIC(a) [XIO(b),XIC(c)] OTE(d);")
        rng = random.Random(1)
        for kind in K.EDIT_KINDS:
            new, exp = K.make_edit(tree, kind, rng)
            if new is not None:
                K.rung_text_tree(K.serialize(K.tuple_tree(new)))


class PictureReadsBackAsText(Scratch):
    """Every rung of the repository's L5X fixtures and every LD body of its PLCopen fixtures, drawn, then read
    back from the SVG alone: the series/parallel structure, instructions and operands equal the rung text, and the
    wires join the pins the XML joins."""

    def test_l5x_rungs(self):
        n = 0
        for src in RLL_FIXTURES:
            with self.subTest(src=os.path.relpath(src, ROOT)):
                page, after = self.draw_all(src, (r"<Rung\b[^>]*?(/>|>.*?</Rung>)", ""), ".L5X")
                res = K.check_page_rll(page, [after])
                excluded = safety_excluded(page)
                want = [k for k in K.l5x_rungs(src) if not any(k[0] == x or k[0].startswith(x + "/") for x in excluded)]
                self.assertEqual(len(res), len(want), "every rung outside the safety-excluded routines is drawn")
                self.assertEqual([r for r in res if r["routine"] in excluded], [])
                for r in res:
                    n += 1
                    self.assertTrue(r["from_source"], r)
                    self.assertTrue(r["quoted_matches"], "the rung text quoted on the page is not the rung's text")
                    self.assertTrue(r["ok"], "%s rung %s: %s %s" % (r["routine"], r["rung"], r["kind"], r.get("detail")))
        self.assertGreater(n, 30)

    def test_plcopen_ld_bodies(self):
        for src in LD_FIXTURES:
            with self.subTest(src=os.path.relpath(src, ROOT)):
                page, after = self.draw_all(src, (r"<LD>.*?</LD>", "<LD></LD>"), ".xml")
                res = [r for r in K.check_page_ld(page, [after]) if r["side"] == "after"]
                self.assertTrue(res, "the LD body is drawn")
                for r in res:
                    self.assertTrue(r["ok"], r["diffs"])
                    self.assertEqual([g for g in r["geometry"] if "overlap" in g or "touches no pin" in g], [])

    def test_fixture_pairs_both_sides(self):
        """Real before/after pairs in the fixtures: both sides of every drawn card read back as their source."""
        pairs = [(os.path.join(FIX, "plc/graphical/rockwell/Mixer_v1.L5X"), os.path.join(FIX, "plc/graphical/rockwell/Mixer_v2.L5X")),
                 (os.path.join(FIX, "plc/graphical/plcopen/Batch_v1.xml"), os.path.join(FIX, "plc/graphical/plcopen/Batch_v2.xml"))]
        for a, b in pairs:
            with self.subTest(pair=os.path.basename(b)):
                page = self.path("p.html")
                what_changed(a, b, page, "--exit-zero")
                page = open(page, encoding="utf-8").read()
                if b.endswith(".L5X"):
                    res = K.check_page_rll(page, [b], [a])
                    self.assertTrue(res)
                    for r in res:
                        self.assertTrue(r["ok"] and r["from_source"] and r["quoted_matches"], r)
                    for c in K.page_cards(page):
                        if c["format"] and "l5x" in c["format"] and not c["fallback"]:
                            j = K.judge_real_card(c, c["texts"].get("before"), c["texts"].get("after"))
                            self.assertEqual(j["under"], [], "an element the text diff changes is not marked")
                else:
                    res = K.check_page_ld(page, [b], [a])
                    self.assertTrue(res)
                    for r in res:
                        self.assertTrue(r["ok"], r["diffs"])

    def test_left_rail_touches_rung_wire(self):
        """Finding: every L5X rung's wire starts 2 px right of the left rail (rail x 14..18, wire from x 20)."""
        page, after = self.draw_all(RLL_FIXTURES[2], (r"<Rung\b[^>]*?(/>|>.*?</Rung>)", ""), ".L5X")
        res = K.check_page_rll(page, [after])
        self.assertEqual([g for r in res for g in r["geometry"]], [])


class MarksForKnownEdits(Scratch):
    """One known edit per real fixture rung; the marks are judged from the HTML only."""

    def rungs(self):
        out = []
        for src in RLL_FIXTURES:
            for key, (text, comment) in sorted(K.l5x_rungs(src).items(), key=str):
                try:
                    out.append((K.rung_text_tree(text), comment))
                except ValueError:
                    pass
        return out

    def run_kind(self, kind, n=6, seed=3):
        """n pages, each with the same real rungs and exactly one of them edited."""
        rng = random.Random(seed)
        rungs = [(t, c) for t, c in self.rungs() if not SAFETY_INS.search(K.serialize(K.tuple_tree(K._copy(t))))]
        base = [(K.serialize(K.tuple_tree(K._copy(t))), c) for t, c in rungs]
        out = []
        for i, (tree, comment) in enumerate(rungs):
            new, exp = K.make_edit(tree, kind, rng)
            if new is None:
                continue
            after = list(base)
            after[i] = (K.serialize(K.tuple_tree(new)), (comment or "") + " edited" if kind == "comment" else comment)
            p, page = self.page_for(base, after)
            out.append(K.judge_marks(page, "P/R", str(i), exp))
            if len(out) == n:
                break
        self.assertTrue(out)
        return None, None, out

    def test_exact_marks(self):
        for kind in ("remove", "add", "operand", "type"):
            with self.subTest(kind=kind):
                p, page, js = self.run_kind(kind)
                for j in js:
                    self.assertTrue(j["visible"], "a real change is shown as unchanged")
                    self.assertTrue(j["exact"], j)
                    self.assertEqual(j["problems"], [])

    def test_edited_element_always_marked(self):
        for kind in ("add_branch", "remove_leg", "move"):
            with self.subTest(kind=kind):
                p, page, js = self.run_kind(kind)
                for j in js:
                    self.assertTrue(j["visible"])
                    self.assertEqual(j["missing"], [], j)
                    self.assertEqual(j["wrong"], [], j)
                    # anything else marked is a "connection changed" mark, never added/removed/changed
                    self.assertEqual([x for x in j["extra"] if x[2] != "rewired"], [], j)

    def test_no_element_marks_but_visible(self):
        for kind in ("comment", "reorder_legs"):
            with self.subTest(kind=kind):
                p, page, js = self.run_kind(kind)
                for j in js:
                    self.assertTrue(j["visible"], "the change appears nowhere on the page")
                    self.assertEqual(j["got"], {"before": {}, "after": {}})

    def test_no_change(self):
        rungs = [(K.serialize(K.tuple_tree(K._copy(t))), c) for t, c in self.rungs()]
        rungs = [r for r in rungs if not SAFETY_INS.search(r[0])]
        p, page = self.page_for(rungs, rungs)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(K.page_cards(page), [])
        self.assertNotIn('class="el ', page)

    def test_twins_below_nine_exact(self):
        rng = random.Random(11)
        for n in (2, 4, 8):
            legs = ["XIC(A) OTE(C%d)" % i for i in range(n)]
            perm = list(range(n))
            rng.shuffle(perm)
            e = rng.randrange(n)
            new = [legs[i] if i != e else "XIO(A) OTE(C%d)" % i for i in perm]
            p, page = self.page_for([("[" + ",".join(legs) + "];", "")], [("[" + ",".join(new) + "];", "")])
            j = K.judge_marks(page, "P/R", "0", {"before": {2 * e: {"changed", "removed"}},
                                                  "after": {2 * perm.index(e): {"changed", "added"}}})
            self.assertTrue(j["exact"], (n, j))

    def test_twins_nine_and_more(self):
        """Known limit: with 9 or more identical contacts in branch legs that are reordered, more elements are
        marked than were edited (never fewer)."""
        rng = random.Random(5)
        n = 13
        legs = ["XIC(A) OTE(C%d)" % i for i in range(n)]
        perm = list(range(n))
        rng.shuffle(perm)
        new = [legs[i] if i != 4 else "XIO(A) OTE(C4)" for i in perm]
        p, page = self.page_for([("[" + ",".join(legs) + "];", "")], [("[" + ",".join(new) + "];", "")])
        j = K.judge_marks(page, "P/R", "0", {"before": {8: {"changed", "removed"}},
                                              "after": {2 * perm.index(4): {"changed", "added"}}})
        self.assertEqual(j["missing"], [])
        self.assertTrue(j["exact"], j)

    def test_two_edited_neighbours_not_drawn_as_removed_and_added(self):
        """Finding: two neighbouring rungs, one branch leg removed from each, are drawn as "Rung 0 removed" (all
        six elements marked removed) and "Rung 1 added" (four elements marked added); the real edits appear only
        in the text table."""
        p, page = self.page_for(
            [("[XIC(Start_PB),XIC(Agitator)] XIO(Stop_PB) [XIC(Lid_Closed),XIC(Jog)] OTE(Agitator);", ""),
             ("[XIC(Start_PB),XIC(Agitator)] XIO(Stop_PB) XIC(Lid_Closed) OTE(Agitator);", "")],
            [("[XIC(Start_PB),XIC(Agitator)] XIO(Stop_PB) [XIC(Lid_Closed)] OTE(Agitator);", ""),
             ("[XIC(Agitator)] XIO(Stop_PB) XIC(Lid_Closed) OTE(Agitator);", "")])
        self.assertEqual([(c["number"], c["status"]) for c in K.page_cards(page)], [("0", "changed"), ("1", "changed")])

    def test_rungs_edited_in_place_stay_paired(self):
        """Finding: two rungs each edited in place are drawn as one rung added, one removed and a cross-paired
        "Rung 1 (was 0)" card marking XIO(C) removed, which was never removed."""
        p, page = self.page_for([("XIC(A) [,XIO(C)] OTE(D);", ""), ("XIC(A) OTE(D);", "")],
                                [("XIC(A) [,XIO(C)];", ""), ("XIC(RS_Added_Tag) XIC(A) OTE(D);", "")])
        heads = [(c["number"], c["was"], c["status"]) for c in K.page_cards(page)]
        self.assertEqual(heads, [("0", None, "changed"), ("1", None, "changed")])


class ShapesAndGaps(Scratch):
    def test_one_leg_and_empty_legs(self):
        rungs = [("[XIC(a)] OTE(b);", ""), ("[XIC(a) XIO(b)] [XIC(c),] OTE(d);", ""), ("XIC(a) [,XIO(c)] [,] OTE(d);", ""),
                 ("[[XIC(a),XIC(b)],XIC(c)] OTE(d);", "")]
        p, page = self.page_for([], rungs)
        res = K.check_page_rll(page, [self.path("b.L5X")])
        self.assertEqual(len(res), len(rungs))
        for r in res:
            self.assertTrue(r["ok"] and r["quoted_matches"], r)

    def test_nesting_limit(self):
        """At and below the reader's nesting limit the rung is drawn and reads back as its text; past it the rung
        is not drawn, is listed as read in part, and its text change still shows."""
        def nest(d, last="XIC"):
            s = "%s(x%d)" % (last, d)
            for i in range(d - 1, -1, -1):
                s = "[XIC(x%d),%s]" % (i, s)
            return s + " OTE(y);"
        for d in (63, 64):
            p, page = self.page_for([], [(nest(d), "")])
            res = K.check_page_rll(page, [self.path("b.L5X")])
            self.assertEqual([(r["ok"], r["kind"]) for r in res], [(True, "same")], d)
        for d in (65, 100):
            p, page = self.page_for([(nest(d), "")], [(nest(d, "XIO"), "")])
            self.assertNotIn("<svg", page)
            self.assertIn("Read in part", page)
            self.assertEqual(K.page_hunks(page).get("P/R"), {("del", "0", False), ("add", "0", False)})

    def test_unread_rung_is_text_not_drawing(self):
        """A rung Rungstone could not read is shown as text with a note, never as a drawing."""
        p, page = self.page_for([("XIC(a) OTE(b);", "")], [("XIC(a) [XIO(b) OTE(c);", "")])
        cards = K.page_cards(page)
        self.assertTrue(cards)
        for c in cards:
            self.assertIsNone(c["after"])
            self.assertTrue(c["fallback"])


    def test_network_with_unread_part_is_not_drawn(self):
        """A PLCopen network with a wire Rungstone left out (it names an element not in the body) is listed as read
        in part and not drawn: a drawing without that wire would show the logic wrongly."""
        src = os.path.join(FIX, "plc/graphical/plcopen/Batch_v1.xml")
        text = open(src, encoding="utf-8").read()
        m = re.search(r'refLocalId="\d+"', text)
        os.makedirs(self.path("after"))
        after, page = self.path("after", "Batch_v1.xml"), self.path("p.html")
        open(after, "w", encoding="utf-8").write(text[:m.start()] + 'refLocalId="9999"' + text[m.end():])
        p = what_changed(src, after, page)
        self.assertNotIn("Traceback", p.stderr)
        html = open(page, encoding="utf-8").read()
        self.assertIn("9999", html.split("Read in part", 1)[-1])
        for c in K.page_cards(html):
            self.assertIsNone(c["after"], c)


class Hostile(Scratch):
    def test_names_stay_text(self):
        rungs = [("XIC(a</text><script>alert(1)</script>) OTE(b);", "<script>alert(3)</script><img src=x onerror=alert(4)>"),
                 ("XIC(q\"><svg onload=alert(2)>) OTE(r);", ""),
                 ("MOV(]]>x,</svg><foreignObject><iframe src=http://example.invalid/></iframe></foreignObject>) "
                  "OTE(javascript:alert(5));", "</div><a href=\"http://example.invalid/\">link</a>")]
        p, page = self.page_for([], rungs)
        self.assertEqual(B.hostile_check(page), [])
        self.assertNotIn("<script", page.lower().replace("&lt;script", ""))

    def test_wide_characters_fit_their_box(self):
        """Finding: box widths assume 6.8 px per character, so CJK operands (about 11 px each) run out of the
        MOV box (also measured in Chrome by tools/rung_page_browser.py)."""
        p, page = self.page_for([], [("MOV(温度設定値_摂氏_最大値_上限_警報レベル,タンク温度_現在値) OTE(ポンプ出力);", "")])
        res = K.check_page_rll(page, [self.path("b.L5X")])
        self.assertEqual([g for r in res for g in r["geometry"] if "sticks out" in g], [])


class PlcopenShortRail(Scratch):
    def test_rail_reaches_every_wire(self):
        """Finding: in the repository's own AI-change fixture the added jog bypass contact GVL.bJogCmd sits below
        the end of the left rail as the export sizes it (rail y 20..100, contact y 120). The page draws its wire
        starting in empty space, so the picture shows the bypass not connected to the rail."""
        page, after = self.draw_all(PRESS_AFTER, (r"<LD>.*?</LD>", "<LD></LD>"), ".xml")
        res = [r for r in K.check_page_ld(page, [after]) if r["side"] == "after"]
        self.assertTrue(res)
        for r in res:
            self.assertTrue(r["ok"], r["diffs"])
            self.assertEqual([g for g in r["geometry"] if "touches no pin" in g], [])



GHOST_LABEL = re.compile(r"covers the label '(was here|added here)'$")


class WordsAndDrawing(Scratch):
    """The numbered sentences under each rung against the drawing, read from the page markup only: each badge has
    a sentence and each sentence a badge, the badge sits on the element the sentence names, ghosts are faint,
    labelled and placed between their old neighbours, and a known edit is described with the right verb."""

    EDITS = [("remove", "XIC(A) XIO(B) OTE(D);", "XIC(A) OTE(D);", {"before": {"1": ["removed"]}, "after": {}}),
             ("add", "XIC(A) OTE(D);", "XIC(A) XIC(N) OTE(D);", {"before": {}, "after": {"1": ["added"]}}),
             ("operand", "XIC(A) XIO(B) OTE(D);", "XIC(A) XIO(Q) OTE(D);",
              {"before": {"1": ["changed", "removed"]}, "after": {"1": ["changed", "added"]}}),
             ("type", "XIC(A) XIC(B) OTE(D);", "XIC(A) XIO(B) OTE(D);",
              {"before": {"1": ["changed"]}, "after": {"1": ["changed"]}}),
             ("add_branch", "XIC(A) XIO(B) OTE(D);", "[XIC(A),XIC(N)] XIO(B) OTE(D);", {"before": {}, "after": {"1": ["added"]}}),
             ("remove_leg", "[XIC(A),XIC(N)] XIO(B) OTE(D);", "XIC(A) XIO(B) OTE(D);", {"before": {"1": ["removed"]}, "after": {}}),
             ("move", "XIC(A) XIO(B) XIC(C) OTE(D);", "XIC(A) XIC(C) XIO(B) OTE(D);",
              {"before": {"1": ["any"]}, "after": {"2": ["any"]}}),
             ("box", "XIC(A) MOV(Src,Dst);", "XIC(A) MOV(Src2,Dst);",
              {"before": {"1": ["changed", "removed"]}, "after": {"1": ["changed", "added"]}}),
             ("timer", "XIC(A) TON(T1,1000,0);", "XIC(A) TON(T1,2000,0);", {"before": {"1": ["changed"]}, "after": {"1": ["changed"]}})]

    def card(self, before, after):
        p, page = self.page_for([(before, "")], [(after, "")])
        cards = K.page_cards(page)
        self.assertEqual(len(cards), 1, [c["title"] for c in cards])
        return page, cards[0]

    def test_known_edits_said_and_badged(self):
        for kind, before, after, exp in self.EDITS:
            with self.subTest(kind):
                page, c = self.card(before, after)
                j = K.judge_words(page, "P/R", "0", exp, before, after)
                self.assertEqual((j["missing"], j["wrong"]), ([], []), j["says"])
                r = K.check_words(c)
                self.assertGreater(r["badges"], 0)
                # known findings are tested on their own below
                rest = [x for x in r["problems"] if not GHOST_LABEL.search(x) and "covers the label" not in x]
                self.assertEqual(rest, [])
                self.assertFalse(r["disagree"])

    def test_ghosts_faint_labelled_and_in_place(self):
        for kind, before, after, side in (("remove", "XIC(A) XIO(B) OTE(D);", "XIC(A) OTE(D);", "after"),
                                          ("add", "XIC(A) OTE(D);", "XIC(A) XIC(N) OTE(D);", "before")):
            with self.subTest(kind):
                page, c = self.card(before, after)
                r = K.check_words(c)
                self.assertEqual(r["ghosts"], 1)
                self.assertEqual((r["ghost_placed"], r["ghost_place_checked"]), (1, 1))
                lay = K.read_layer(K.side_layers(c["html"])[side.capitalize()])
                g = lay["ghosts"][0]
                self.assertLessEqual(g["opacity"], K.GHOST_MAX_OPACITY)
                self.assertIn("was here" if kind == "remove" else "added here", g["texts"])
                self.assertTrue(g["dashed"])
                # the ghost is in the layer, not the drawing: the drawing still reads back as the rung text
                self.assertEqual(K.compare_rll(c[side], before if side == "before" else after)["kind"], "same")

    def test_page_says_when_words_and_drawing_disagree(self):
        """A contact named by its connections used to be said to be removed and added when a leg beside it gains
        a contact, and the page said the words and the drawing disagree. Fixed at the source in the author's
        round 3 (graph_diff keeps such a twin as the same element): the words now agree with the drawing, so
        there is nothing to disagree about."""
        page, c = self.card("[XIO(H) MOV(0,S),XIC(H) [XIC(O) MOV(1,S),XIC(C) MOV(2,S)]];",
                            "[XIO(H) MOV(0,S),XIC(H) [XIC(O) MOV(1,S),[XIC(C),XIC(N)] MOV(2,S)]];")
        r = K.check_words(c)
        self.assertEqual([x for x in r["problems"] if " says " in x], [], r["problems"])
        self.assertFalse(r["disagree"], r["problems"])

    def test_disagreement_note_still_fires_when_a_sentence_is_lost(self):
        """Positive control for the page's own cross-check (the test above now has nothing to disagree about).
        The page is made with rung_page.cross_check handed the sentences minus the last one, the way a lost
        sentence would reach it; the rung must then carry the disagreement note and the tile must count it."""
        a, b, page = self.path("a.L5X"), self.path("b.L5X"), self.path("p.html")
        open(a, "w", encoding="utf-8").write(K.l5x_doc([("XIC(A) XIC(B) OTE(C);", "")]))
        open(b, "w", encoding="utf-8").write(K.l5x_doc([("XIC(B) XIC(A) OTE(C);", "")]))
        code = ("import sys; sys.path.insert(0, %r); sys.path.insert(0, %r); import rung_page as R; f = R.cross_check; "
                "R.cross_check = lambda items, m, drawn: f(items[:-1], m, drawn); "
                "from rungstone import cli; sys.exit(cli.main(sys.argv[1:]))"
                % (ROOT, os.path.join(ROOT, "skills", "rungstone-plc", "scripts")))
        p = subprocess.run([sys.executable, "-c", code, "what-changed", a, b, "--html", page], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertNotIn("Traceback", p.stderr)
        text = open(page, encoding="utf-8").read()
        c = K.page_cards(text)[0]
        self.assertTrue(K.check_words(c)["disagree"])
        self.assertIn("has no sentence about it", c["html"])
        self.assertRegex(re.sub(r"<[^>]+>", " ", text), r"\b1\s+drawn rungs where the report and the drawing disagree")

    def test_moved_twin_not_told_as_inverted(self):
        """XIO(A) moves from in front of coil X to in front of coil Y, beside two XIC(A). The page says the
        XIO(A) was reconnected; pairing it with an XIC(A) instead would tell two contacts as inverted (XIC <-> XIO),
        which neither was. Catches a same_elements that pairs twins of another view first."""
        page, c = self.card("XIC(A) XIO(A) OTE(X) XIC(A) OTE(Y);", "XIC(A) OTE(X) XIC(A) XIO(A) OTE(Y);")
        says = [it["text"] for it in K.card_items(c["html"].split('<a class="anchor"')[0])]
        self.assertTrue(says, page[-2000:])
        self.assertEqual([s for s in says if s.startswith("changed")], [], says)
        self.assertFalse("normally open" in K.unescape(re.sub(r"<[^>]+>", "", page)), "a contact told as inverted")

    def test_swapped_legs_that_write_are_a_changed_rung(self):
        """Finding: Logix runs parallel legs top to bottom, so swapping legs that write the same tag changes the
        result ([MOV(1,X),MOV(2,X)] leaves X=2, the swap leaves X=1). The page counts 0 changed rungs and says
        "every rung holds the same elements connected the same way (for example branch legs listed in another
        order)"; the rung text diff is the only trace. 73436c4 drew this rung as changed."""
        for before, after in (("[MOV(1,X),MOV(2,X)];", "[MOV(2,X),MOV(1,X)];"),
                              ("XIC(A) [MOV(1,X),ADD(X,1,X)];", "XIC(A) [ADD(X,1,X),MOV(1,X)];"),
                              ("[XIC(A) OTL(X),XIC(B) OTU(X)];", "[XIC(B) OTU(X),XIC(A) OTL(X)];")):
            with self.subTest(before):
                p, page = self.page_for([(before, "")], [(after, "")])
                self.assertEqual(len(K.page_cards(page)), 1)

    def order_said(self, before, after):
        """(cards on the page, the page says the order changes no result) for a one-rung edit."""
        p, page = self.page_for([(before, "")], [(after, "")])
        text = K.unescape(re.sub(r"<[^>]+>", " ", page))
        return len(K.page_cards(page)), "changes no result" in text or "at most one of them runs" in text

    def test_swapped_legs_inside_a_nested_branch_are_a_changed_rung(self):
        """Finding (f885ac4): legs swapped inside an inner branch are not compared for order. The page counts 0
        changed rungs and says the order "changes no result", though X ends 2 before and 1 after."""
        for before, after in (("XIC(A) [[MOV(1,X),MOV(2,X)],XIC(B)];", "XIC(A) [[MOV(2,X),MOV(1,X)],XIC(B)];"),
                              ("[[XIC(A) OTL(X),XIC(B) OTU(X)],XIC(C)] OTE(Y);",
                               "[[XIC(B) OTU(X),XIC(A) OTL(X)],XIC(C)] OTE(Y);")):
            with self.subTest(before):
                self.assertEqual(self.order_said(before, after), (1, False))

    def test_swapped_legs_that_write_an_index_are_a_changed_rung(self):
        """Finding (f885ac4): a leg that writes I and a leg that uses A[I] depend on their order (the index is
        read), but the page counts 0 changed rungs and says the order changes no result."""
        for before, after in (("[MOV(1,I),XIC(A[I]) OTL(X)];", "[XIC(A[I]) OTL(X),MOV(1,I)];"),
                              ("[MOV(1,I),MOV(5,A[I])];", "[MOV(5,A[I]),MOV(1,I)];")):
            with self.subTest(before):
                self.assertEqual(self.order_said(before, after), (1, False))

    def test_exclusive_legs_still_run_with_a_false_rung(self):
        """Finding (f885ac4): legs that start with XIC(A) and XIO(A) are said to change no result when swapped
        ("at most one of them runs in a scan"). In Logix every leg runs each scan, the other with a false rung
        condition: OTE writes 0, ONS/OSR clear their storage bit, TON resets. [XIC(A) OTE(X),XIO(A) OTE(X)] leaves
        X = NOT A, the swap leaves X = A. A[I] and A[J] are not the same bit, so those legs are not exclusive."""
        for before, after in (("[XIC(A) OTE(X),XIO(A) OTE(X)];", "[XIO(A) OTE(X),XIC(A) OTE(X)];"),
                              ("[XIC(A) OTE(X),XIO(A) OTL(X)];", "[XIO(A) OTL(X),XIC(A) OTE(X)];"),
                              ("[XIC(A) ONS(S) OTE(X),XIO(A) ONS(S) OTE(Y)];", "[XIO(A) ONS(S) OTE(Y),XIC(A) ONS(S) OTE(X)];"),
                              ("[XIC(A) TON(T1,100,0),XIO(A) MOV(50,T1.ACC)];", "[XIO(A) MOV(50,T1.ACC),XIC(A) TON(T1,100,0)];"),
                              ("[XIC(A[I]) MOV(1,X),XIO(A[J]) MOV(2,X)];", "[XIO(A[J]) MOV(2,X),XIC(A[I]) MOV(1,X)];")):
            with self.subTest(before):
                self.assertEqual(self.order_said(before, after), (1, False))

    def test_exclusive_legs_reorder_reported_without_a_result_conclusion(self):
        """Rule (coordinator, round 4): the product reads and traces, it does not simulate, so a reorder of legs
        holding more than plain contacts is reported as legs running in a different order, with no conclusion
        about the result, even where the legs look exclusive (XIC(A) ... / XIO(A) ...). Fails at f885ac4, which
        says "at most one of them runs in a scan" and "changes no result"."""
        self.assertEqual(self.order_said("[XIC(A) MOV(1,X),XIO(A) MOV(2,X)];", "[XIO(A) MOV(2,X),XIC(A) MOV(1,X)];"),
                         (1, False))

    def test_no_leg_swap_gets_a_result_conclusion(self):
        """Rule (coordinator, round 4): no page or Markdown output concludes that a difference has no effect.
        Seeded leg swaps of the kinds the tester's fuzz uses (plain outputs, XIC/XIO-guarded legs, ONS, nested
        outputs, an instruction after the branch, a swap plus an edit), each rung its own pair, checked in the
        HTML page and in the Markdown report. Fails at f885ac4 ("changes no result")."""
        rnd = random.Random(4)
        ins, outs = ["A", "B"], ["X", "Y"]

        def con(pool):
            return "%s(%s)" % (rnd.choice(["XIC", "XIO"]), rnd.choice(pool))

        def leg(mode):
            pool = ins + outs + (["S"] if mode == "ons" else [])
            cs = [con(pool) for _ in range(rnd.randint(0, 2))]
            if mode == "excl":
                cs = [rnd.choice(["XIC(A)", "XIO(A)"])] + cs
            if mode == "ons" and rnd.random() < .5:
                cs.append("ONS(S)")
            kind = rnd.choice(["OTE", "OTL", "OTU", "MOV"])
            o = "MOV(%d,%s)" % (rnd.randint(0, 1), rnd.choice(outs)) if kind == "MOV" else "%s(%s)" % (kind, rnd.choice(outs))
            if mode == "nested" and rnd.random() < .4:
                o = "[%s,%s OTE(%s)]" % (o, con(pool), rnd.choice(outs))
            return " ".join(cs + [o])

        before, after = [], []
        for mode in ("plain", "excl", "ons", "nested", "post", "edit"):
            n = 0
            while n < 8:
                legs = [leg(mode) for _ in range(rnd.randint(2, 3))]
                if len(set(legs)) < 2:
                    continue
                swapped = legs[:]
                while swapped == legs:
                    rnd.shuffle(swapped)
                post = " XIC(X) OTE(Y)" if mode == "post" else ""
                b, a = "[%s]%s;" % (",".join(legs), post), "[%s]%s;" % (",".join(swapped), post)
                if mode == "edit":
                    a = a.replace("XIC(", "XIO(", 1) if "XIC(" in a else a.replace("OTE(", "OTL(", 1)
                before.append(b)
                after.append(a)
                n += 1
        before += ["[XIC(A) MOV(1,X),XIO(A) MOV(2,X)];", "[XIC(A) OTE(X),XIO(A) OTE(X)];",
                   "XIC(A) [[MOV(1,X),MOV(2,X)],XIC(B)];", "[MOV(1,I),XIC(A[I]) OTL(X)];"]
        after += ["[XIO(A) MOV(2,X),XIC(A) MOV(1,X)];", "[XIO(A) OTE(X),XIC(A) OTE(X)];",
                  "XIC(A) [[MOV(2,X),MOV(1,X)],XIC(B)];", "[XIC(A[I]) OTL(X),MOV(1,I)];"]
        conclusion = re.compile(r"(?i)changes? no result|no result is changed|at most one of them runs|"
                                r"(?:gives?|leaves?) the same result|order (?:does not|cannot) (?:matter|change)")
        found = []
        for k, (b, a) in enumerate(zip(before, after)):
            ctx = [("XIC(U1) OTE(V1);", "")]
            p, page = self.page_for(ctx + [(b, "")], ctx + [(a, "")])
            md = subprocess.run([sys.executable, "-m", "rungstone", "what-changed", self.path("a.L5X"),
                                 self.path("b.L5X")], cwd=ROOT, capture_output=True, text=True).stdout
            for where, text in (("page", K.unescape(re.sub(r"<[^>]+>", " ", page))), ("markdown", md)):
                m = conclusion.search(text)
                if m:
                    found.append("%s: %s -> %s: %r" % (where, b, a, m.group(0)))
        self.assertEqual(found, [], "%d of %d outputs conclude about the result" % (len(found), 2 * len(before)))

    def test_always_false_before_a_stop_is_in_the_attention_list(self):
        page, c = self.card("XIC(Stop) OTE(Run);", "AFI() XIC(Stop) OTE(Run);")
        j = page.find('<h2 id="attention">')
        att = K.unescape(re.sub(r"<[^>]+>", "", page[j:page.find("<h2", j + 5)]))
        self.assertIn("FALSE", att)
        self.assertIn("AFI", att)

    def test_badges_leave_ghost_labels_readable(self):
        """Finding: the first badge of a removed contact or an added element is drawn over its ghost's "was here" /
        "added here" label (the label reads "was he", "added h")."""
        for before, after in (("XIC(A) XIO(B) OTE(D);", "XIC(A) OTE(D);"), ("XIC(A) OTE(D);", "XIC(A) XIC(N) OTE(D);")):
            page, c = self.card(before, after)
            self.assertEqual([x for x in K.check_words(c)["problems"] if GHOST_LABEL.search(x)], [])

    def test_badges_leave_box_names_readable(self):
        """Finding: a third or fourth badge on a narrow box covers its name (XRP, TON)."""
        page, c = self.card("XRP(q) [XIC(P) OTL(q),XIO(P) OTU(q)];", "[XIC(P) OTL(q) XRP(q),XIO(P) OTU(q)];")
        self.assertEqual([x for x in K.check_words(c)["problems"] if "covers the label" in x], [])

    def test_sentences_spell_names_as_exported(self):
        """Finding: the drawing spells an add-on instruction as exported (My_Aoi) but the sentence upper-cases it
        ("added MY_AOI(inst,D)"); 317 corpus rungs."""
        page, c = self.card("XIC(A) OTE(D);", "XIC(A) My_Aoi(inst,D);")
        self.assertEqual([x for x in K.check_words(c)["problems"] if "; sentence:" in x], [])

    def test_moved_block_not_described_as_removed_contacts(self):
        """Finding: moving XRP to after the first coil is told as "P [...] was removed" and "P [...] was added"
        (contacts named by their connections), though both P contacts are drawn unchanged; the page does not say
        the words and the drawing disagree."""
        page, c = self.card("XRP(q) [XIC(P) OTL(q),XIO(P) OTU(q)];", "[XIC(P) OTL(q) XRP(q),XIO(P) OTU(q)];")
        self.assertEqual([x for x in K.check_words(c)["problems"] if " says " in x], [])

    def test_base_tag_sentence_is_not_a_disagreement(self):
        """Finding (false alarm): "ARR no longer appears in the logic that writes OUT.0" names the array of the
        removed contact XIC(ARR[0]); the page says the words and the drawing disagree, though both are right."""
        page, c = self.card("XIC(ARR[0]) OTE(OUT.0);", "OTE(OUT.0);")
        self.assertFalse(K.check_words(c)["disagree"])

    def test_series_twins_marked_exactly(self):
        """Regression in this round: XIC(A) XIC(A) -> XIC(A) XIO(A) now marks the untouched first contact
        "rewired" on both sides ("which of them changed cannot be told apart"); series position tells them apart,
        and the previous round marked exactly the changed one."""
        p, page = self.page_for([("XIC(A) XIC(A) OTE(Y);", "")], [("XIC(A) XIO(A) OTE(Y);", "")])
        j = K.judge_marks(page, "P/R", "0", {"before": {1: {"changed", "removed"}}, "after": {1: {"changed", "added"}}})
        self.assertEqual(j["missing"], [])
        self.assertTrue(j["exact"], j)


class KeywordBranches(Scratch):
    def test_bst_nxb_bnd_drawn_as_a_branch(self):
        """Finding: rung text in the keyword branch form "BST XIC(Auto) NXB XIC(Manual) BND TON(T,1000,0)" (one
        public L5X has it) is drawn as boxes BST, NXB, BND in series with both contacts, which reads Auto AND
        Manual; the logic is Auto OR Manual. A rung the page cannot read as written should be shown as text."""
        text = "BST XIC(Auto) NXB XIC(Manual) BND TON(CycleTimer,1000,0);"
        p, page = self.page_for([], [(text, "")])
        for c in K.page_cards(page):
            if c["after"]:
                self.assertEqual(K.compare_rll(c["after"], text)["kind"], "same")


# The comparison silenced, as a bug in it would silence it: graph_diff's entries emptied after it runs, and the
# page's own matching told that every element pairs with the one at the same place, unchanged, with no connection,
# leg order or run order changed. What is left to report a change is the safety net (change_invariants.py).
SILENCE = """
import graph_diff as G, graph_model as M, rung_page as R
_diff = G.diff_network
def _blank(*a, **k):
    d = _diff(*a, **k)
    for s in d["elements"]:
        d["elements"][s] = []
    for s in d["wires"]:
        d["wires"][s] = []
    d["moved"], d["legs"] = [], []
    for x in ("drives", "run_order", "twins"):
        d.pop(x, None)
    d["_draw"] = {"old_hl": {}, "new_hl": {}, "old_ws": {}, "new_ws": {}}
    return d
G.diff_network = _blank
R.pair_elements = lambda o, n, ambiguous: (dict(zip([x["id"] for x in o["nodes"]], [x["id"] for x in n["nodes"]])), set())
R.link_diff = lambda *a, **k: (set(), set())
M.leg_order_changes = lambda *a, **k: []
M.run_order_change = lambda *a, **k: None
"""

PLCOPEN_TON = """<?xml version="1.0" encoding="utf-8"?>
<project xmlns="http://www.plcopen.org/xml/tc6_0200">
  <fileHeader companyName="t" productName="t" productVersion="1" creationDateTime="2026-01-01T00:00:00"/>
  <contentHeader name="t"><coordinateInfo><fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld><sfc><scaling x="1" y="1"/></sfc></coordinateInfo></contentHeader>
  <types><dataTypes/><pous><pou name="P" pouType="program">
    <interface><localVars><variable name="Go"><type><BOOL/></type></variable><variable name="Lamp"><type><BOOL/></type></variable><variable name="T0"><type><derived name="TON"/></type></variable></localVars></interface>
    <body><LD>
      <leftPowerRail localId="1"><position x="0" y="0"/><connectionPointOut formalParameter="none"/></leftPowerRail>
      <contact localId="2" negated="false"><position x="20" y="10"/><connectionPointIn><connection refLocalId="1"/></connectionPointIn><connectionPointOut/><variable>Go</variable></contact>
      <inVariable localId="3" height="20" width="60"><position x="20" y="60"/><connectionPointOut><relPosition x="60" y="10"/></connectionPointOut><expression>T#2s</expression></inVariable>
      <block localId="4" width="80" height="60" typeName="TON" instanceName="T0"><position x="100" y="10"/>
        <inputVariables>
          <variable formalParameter="IN"%s><connectionPointIn><relPosition x="0" y="20"/><connection refLocalId="2"/></connectionPointIn></variable>
          <variable formalParameter="PT"><connectionPointIn><relPosition x="0" y="40"/><connection refLocalId="3"/></connectionPointIn></variable>
        </inputVariables><inOutVariables/>
        <outputVariables><variable formalParameter="Q"><connectionPointOut><relPosition x="80" y="20"/></connectionPointOut></variable><variable formalParameter="ET"><connectionPointOut><relPosition x="80" y="40"/></connectionPointOut></variable></outputVariables>
      </block>
      <coil localId="5" negated="false"><position x="220" y="10"/><connectionPointIn><connection refLocalId="4" formalParameter="Q"/></connectionPointIn><connectionPointOut/><variable>Lamp</variable></coil>
      <rightPowerRail localId="6"><position x="300" y="0"/><connectionPointIn><connection refLocalId="5"/></connectionPointIn></rightPowerRail>
    </LD></body>
  </pou></pous></types>
  <instances><configurations><configuration name="C"><resource name="R"><task name="t" interval="T#10ms" priority="0"><pouInstance name="i" typeName="P"/></task></resource></configuration></configurations></instances>
</project>
"""


class SafetyNet(Scratch):
    """The safety net under the comparison (change_invariants.py), tested by silencing the comparison."""

    def run_silenced(self, a, b, silence=True):
        """(page text, Markdown) of what-changed a b with the comparison silenced (SILENCE) or as shipped."""
        page = self.path("p.html")
        code = ("import sys; sys.path.insert(0, %r); sys.path.insert(0, %r)\n%s\n"
                "from rungstone import cli; sys.exit(cli.main(sys.argv[1:]))"
                % (ROOT, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"), SILENCE if silence else ""))
        p = subprocess.run([sys.executable, "-c", code, "what-changed", a, b, "--html", page], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertNotIn("Traceback", p.stderr)
        q = subprocess.run([sys.executable, "-c", code, "what-changed", a, b], cwd=ROOT, capture_output=True,
                           text=True)
        self.assertNotIn("Traceback", q.stderr)
        return open(page, encoding="utf-8").read(), q.stdout

    def rungs(self, before, after, silence=True):
        a, b = self.path("a.L5X"), self.path("b.L5X")
        open(a, "w", encoding="utf-8").write(K.l5x_doc([(t, "") for t in before]))
        open(b, "w", encoding="utf-8").write(K.l5x_doc([(t, "") for t in after]))
        return self.run_silenced(a, b, silence)

    EDITS = (("XIC(A) OTE(X);", "XIC(B) OTE(X);"),
             ("XIC(A) OTE(X);", "XIO(A) OTE(X);"),
             ("TON(T1,100,0);", "TON(T1,1000,0);"),
             ("[XIC(A),XIC(B)] OTE(X);", "[XIC(B),XIC(A)] OTE(X);"),
             ("XIC(A) MOV(1,X) MOV(2,X);", "XIC(A) MOV(2,X) MOV(1,X);"),
             ("XIC(A) XIC(B) OTE(X);", "[XIC(A),XIC(B)] OTE(X);"),
             ("XIC(A) [OTE(X),OTE(Y)];", "XIC(A) OTE(X) OTE(Y);"),
             ("XIC(A) OTE(X);", "XIC(A) XIC(C) OTE(X);"),
             ("XIC(A) XIC(C) OTE(X);", "XIC(A) OTE(X);"))

    def test_every_edited_rung_reported_with_the_comparison_silenced(self):
        """Round 5 (102bfb4): with graph_diff's entries emptied and the page's matching saying every element is
        unchanged, each edited rung still has a card and a Markdown line, both saying the rung changed and
        Rungstone could not say exactly what. On the 1,847 corpus edits and the 900 leg-order swaps the same
        mutation left no edited rung unreported."""
        for before, after in self.EDITS:
            with self.subTest(before + " -> " + after):
                page, md = self.rungs(["XIC(U) OTE(V);", before], ["XIC(U) OTE(V);", after])
                cards = K.page_cards(page)
                self.assertEqual([c["number"] for c in cards], ["1"])
                self.assertIn("could not say exactly what", cards[0]["html"])
                line = re.search(r"(?m)^- rung 1:.*", md)
                self.assertTrue(line, md[-1500:])
                self.assertIn("could not say exactly what", line.group(0))

    def test_net_silent_as_shipped_on_these_edits(self):
        """The control: as shipped, the comparison itself says each of these (no rescue sentence), except the
        series swap of two instructions of one kind, which the Markdown pairs by place (see the next test)."""
        for before, after in self.EDITS:
            if "MOV(1,X) MOV(2,X)" in before:
                continue
            with self.subTest(before + " -> " + after):
                page, md = self.rungs(["XIC(U) OTE(V);", before], ["XIC(U) OTE(V);", after], silence=False)
                self.assertEqual([c["number"] for c in K.page_cards(page)], ["1"])
                self.assertNotIn("could not say exactly what", page)
                self.assertNotIn("could not say exactly what", md)

    def test_series_swap_of_one_kind_told_as_an_order_in_markdown(self):
        """Finding (102bfb4): XIC(A) MOV(1,X) MOV(2,X) -> XIC(A) MOV(2,X) MOV(1,X) leaves X=1 instead of 2. The
        page says the instructions now run in another order; the Markdown pairs the two MOVs by place ("changed
        block MOV: parameter arg1 1 -> 2", "2 -> 1"), says nothing about order, and only the safety net adds "this
        rung changed and Rungstone could not say exactly what". Real data: 3 of 54 corpus rung moves (JSR, EQU,
        MUL swaps)."""
        page, md = self.rungs(["XIC(A) MOV(1,X) MOV(2,X);"], ["XIC(A) MOV(2,X) MOV(1,X);"], silence=False)
        line = re.search(r"(?ms)^- rung 0:.*?(?=^\S|\Z)", md).group(0)
        self.assertNotIn("could not say exactly what", line)
        self.assertIn("different order", line)

    def plcopen(self, before_pin, after_pin, silence):
        a, b = self.path("a.xml"), self.path("b.xml")
        open(a, "w", encoding="utf-8").write(PLCOPEN_TON % before_pin)
        open(b, "w", encoding="utf-8").write(PLCOPEN_TON % after_pin)
        return self.run_silenced(a, b, silence)

    def test_plcopen_contact_change_reported_with_the_comparison_silenced(self):
        a, b = self.path("a.xml"), self.path("b.xml")
        open(a, "w", encoding="utf-8").write(PLCOPEN_TON % "")
        open(b, "w", encoding="utf-8").write((PLCOPEN_TON % "").replace('<contact localId="2" negated="false">',
                                                                         '<contact localId="2" negated="true">'))
        page, md = self.run_silenced(a, b)
        self.assertIn("could not say exactly what", md)
        self.assertEqual(len(K.page_cards(page)), 1)

    def test_plcopen_block_pin_negation_said_as_shipped(self):
        page, md = self.plcopen("", ' negated="true"', silence=False)
        self.assertIn("NOT Go", md)
        self.assertEqual(len(K.page_cards(page)), 1)

    def test_plcopen_block_pin_negation_reported_with_the_comparison_silenced(self):
        """Finding (102bfb4): the net compares a PLCopen element by every field but its id, position, size and
        pins, so a block input that becomes negated (or edge-triggered) is outside it: with the comparison
        silenced the body has no card and no Markdown line, though the logic changed (IN := Go -> IN := NOT Go).
        Also with edge="rising" on the pin."""
        page, md = self.plcopen("", ' negated="true"', silence=True)
        self.assertEqual(len(K.page_cards(page)), 1)
        self.assertRegex(md, r"(?m)^- body 1:")

    def test_jump_and_zone_scope_named(self):
        """Round 5: an added JMP names its label's rung and the rungs it skips, a backward one says the rungs run
        again, an MCR pair names its zone, and a removed JMP is not asked about as a condition."""
        base = ["XIC(A%d) OTE(X%d);" % (i, i) for i in range(8)]
        after = list(base)
        after[1], after[4] = "XIC(J) JMP(L1);", "LBL(L1) XIC(A4) OTE(X4);"
        p, page = self.page_for([(t, "") for t in base], [(t, "") for t in after])
        text = K.unescape(re.sub(r"<[^>]+>", " ", page))
        self.assertIn("to rung 4 (LBL(L1)); rungs 2 to 3 in between do not run", text)
        before = list(base)
        before[1] = "LBL(L1) XIC(A1) OTE(X1);"
        after = list(before)
        after[5] = "XIC(J) JMP(L1);"
        p, page = self.page_for([(t, "") for t in before], [(t, "") for t in after])
        self.assertIn("jumps back, when its rung condition is true, to rung 1 (LBL(L1)): rungs 1 to 5 run again",
                      K.unescape(re.sub(r"<[^>]+>", " ", page)))
        after = list(base)
        after[1], after[5] = "XIC(M) MCR();", "MCR();"
        p, page = self.page_for([(t, "") for t in base], [(t, "") for t in after])
        self.assertIn("from rung 1 to rung 5; inside it: rungs 2 to 4", K.unescape(re.sub(r"<[^>]+>", " ", page)))
        p, page = self.page_for([("XIC(B) JMP(L1);", "")], [("XIC(B) OTE(Y);", "")])
        self.assertNotRegex(K.unescape(re.sub(r"<[^>]+>", " ", page)), r"`?(JMP|L1)`? no longer appears?")

    def test_moved_rung_told_as_moved(self):
        p, page = self.page_for([("XIC(A) OTE(X);", ""), ("XIC(X) OTE(Y);", "")],
                                [("XIC(X) OTE(Y);", ""), ("XIC(A) OTE(X);", "")])
        text = K.unescape(re.sub(r"<[^>]+>", " ", page))
        self.assertIn("moved from rung 0 to rung 1", text)
        self.assertNotIn("Logic that wrote", text)

    @unittest.skipUnless(os.environ.get("RUNG_PAGE_SLOW"), "takes up to a minute; set RUNG_PAGE_SLOW=1")
    def test_page_finishes_on_a_doubled_rung_of_repeated_instructions(self):
        """Finding (102bfb4): the page's twin pairing grows about with the cube of identical elements. A rung of
        40 copies of "[XIC(A) TRN(B,C),MOV(1,X) XIC(A)] OTE(X)" (200 instructions) pasted twice takes 12 s for
        the page (the Markdown alone 1 s); 424 instructions of this kind doubled ran over 300 s."""
        body = " ".join(["[XIC(A) TRN(B,C),MOV(1,X) XIC(A)] OTE(X)"] * 60)
        a, b, page = self.path("a.L5X"), self.path("b.L5X"), self.path("p.html")
        open(a, "w", encoding="utf-8").write(K.l5x_doc([(body + ";", "")]))
        open(b, "w", encoding="utf-8").write(K.l5x_doc([(body + " " + body + ";", "")]))
        try:
            subprocess.run([sys.executable, "-m", "rungstone", "what-changed", a, b, "--html", page], cwd=ROOT,
                           capture_output=True, text=True, timeout=20)
        except subprocess.TimeoutExpired:
            self.fail("the page took over 20 s")

    def test_tag_dimensions_usage_and_access_reported_or_listed(self):
        """Finding (also on main): an L5X tag whose Dimensions (32 -> 64), Usage (Input -> Output) or
        ExternalAccess (Read/Write -> None) changes gives "Tags: None." and exit code 0, and none of the three is
        listed under "Never compared by Rungstone" (which does list tag data values)."""
        def doc(**kw):
            attrs = dict(Name="A", TagType="Base", DataType="BOOL", Dimensions="32", ExternalAccess="Read/Write")
            attrs.update(kw)
            tag = "<Tag %s/>" % " ".join('%s="%s"' % kv for kv in sorted(attrs.items()))
            return K.l5x_doc([("XIC(A[0]) OTE(X);", "")]).replace('<Controller Name="T">',
                                                                    '<Controller Name="T"><Tags>%s</Tags>' % tag)
        for change in (dict(Dimensions="64"), dict(Usage="Output"), dict(ExternalAccess="None")):
            with self.subTest(change):
                a, b = self.path("a.L5X"), self.path("b.L5X")
                open(a, "w", encoding="utf-8").write(doc(**({"Usage": "Input"} if "Usage" in change else {})))
                open(b, "w", encoding="utf-8").write(doc(**change))
                p = subprocess.run([sys.executable, "-m", "rungstone", "what-changed", a, b], cwd=ROOT,
                                   capture_output=True, text=True)
                field = list(change)[0]
                listed = re.search(r"(?is)### Never compared by Rungstone.*?%s" % {
                    "Dimensions": "dimension", "Usage": "usage", "ExternalAccess": "external access"}[field], p.stdout)
                tags = p.stdout.split("## Tags, data types and declarations", 1)[1].split("\n## ", 1)[0]
                self.assertTrue("None." not in tags or listed, tags[:300])


class RealDataNoise(Scratch):
    """Round 6 findings: vague cards on real git pairs that are false alarms."""

    FBD = ('<Routine Name="F" Type="FBD"><FBDContent SheetSize="Letter - 8.5 x 11 in" SheetOrientation="Landscape">'
           '<Sheet Number="1"><IRef ID="0" X="100" Y="100" Operand="A" HideDesc="false"/>'
           '<IRef ID="1" X="100" Y="200" Operand="B" HideDesc="false"/>'
           '<Block Type="BAND" ID="2" X="300" Y="100" Operand="BAND_01" VisiblePins="In1 In2 Out" HideDesc="false"/>'
           '<ORef ID="3" X="500" Y="100" Operand="X" HideDesc="false"/>'
           '<Wire FromID="0" ToID="2" ToParam="In1"/>%s<Wire FromID="2" FromParam="Out" ToID="3"/>'
           '</Sheet></FBDContent></Routine>')

    @unittest.expectedFailure
    def test_wiring_an_unwired_fbd_input_is_not_a_vague_card(self):
        """Finding at 65cc4ce: wiring a free FBD block input (In2) is told exactly ("wire added: input B.out ->
        block BAND_01.In2"), yet the card also says "this sheet changed and Rungstone could not say exactly what"
        and the net reports "block BAND_01 was removed or changed and no sentence names it". The block's pin
        direction is guessed from its wires ('?' unwired, 'in' wired), so the block counts as changed. Seen on 6
        of the 15 real git pages with a vague card (L5Sharp TOFR_01, PLC_Defuser valves_handler0, SFC steps)."""
        def doc(wire):
            return K.l5x_doc([("XIC(A) OTE(Y);", "")]).replace("</Routines>", self.FBD % wire + "</Routines>")
        a, b, page = self.path("a.L5X"), self.path("b.L5X"), self.path("p.html")
        open(a, "w", encoding="utf-8").write(doc(""))
        open(b, "w", encoding="utf-8").write(doc('<Wire FromID="1" ToID="2" ToParam="In2"/>'))
        md = what_changed(a, b, page).stdout
        self.assertIn("BAND_01.In2", md)
        self.assertNotIn("could not say exactly what", md)
        self.assertNotIn("could not say exactly what", open(page, encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
