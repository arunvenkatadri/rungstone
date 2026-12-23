"""False "could not say exactly what" cards on real git pairs, and the safety net still seeing each difference.

Real data (564 changed git pages) gave 15 vague cards where the change was told elsewhere or was only a pin, a
comment's anchor or a power rail. These tests hold the causes: the comparison now says each of those differences, and
the net (change_invariants) still reports any of them when the comparison is silent.

python3 -m unittest discover -s tests -p 'test_vague_cards.py'
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from md_structure import plain  # noqa: E402  (a report's words with code spans shown as their content)

import change_invariants as ci  # noqa: E402
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import rung_page as rp  # noqa: E402

PO = "http://www.plcopen.org/xml/tc6_0200"
VAGUE = "could not say exactly what"


def po(body, language="FBD"):
    return gm.plcopen_graph(ET.fromstring('<%s xmlns="%s">%s</%s>' % (language, PO, body, language)), language)


def po_block(inputs):
    """A PLCopen FBD body: input A into block valves v0 (inputs: its input pins, the first wired), output to Y."""
    ins = "".join('<variable formalParameter="%s"><connectionPointIn>%s</connectionPointIn></variable>' % (
        p, '<connection refLocalId="1"/>' if k == 0 else "") for k, p in enumerate(inputs))
    return po('<inVariable localId="1"><position x="10" y="10"/><connectionPointOut/><expression>A</expression>'
              '</inVariable><block localId="2" typeName="valves" instanceName="v0"><position x="100" y="10"/>'
              '<inputVariables>%s</inputVariables><inOutVariables/><outputVariables><variable formalParameter="OUT">'
              '<connectionPointOut/></variable></outputVariables></block><outVariable localId="3"><position x="300" '
              'y="10"/><connectionPointIn><connection refLocalId="2" formalParameter="OUT"/></connectionPointIn>'
              '<expression>Y</expression></outVariable>' % ins)


def po_ld(right_rail=True):
    rail = ('<rightPowerRail localId="4" width="10" height="40"><position x="300" y="10"/><connectionPointIn>'
            '<connection refLocalId="3"/></connectionPointIn></rightPowerRail>') if right_rail else ""
    return po('<leftPowerRail localId="1" width="10" height="40"><position x="10" y="10"/>'
              '<connectionPointOut formalParameter=""/></leftPowerRail>'
              '<contact localId="2" width="30" height="20"><position x="60" y="10"/><connectionPointIn>'
              '<connection refLocalId="1"/></connectionPointIn><connectionPointOut/><variable>go</variable></contact>'
              '<coil localId="3" width="30" height="20"><position x="200" y="10"/><connectionPointIn>'
              '<connection refLocalId="2"/></connectionPointIn><connectionPointOut/><variable>A</variable></coil>'
              + rail, "LD")


def l5x_sheet(extra="", attach=""):
    """An L5X FBD sheet: IRef A and B, block BAND_01 (In1 In2 Out), ORef X; extra elements and attachments added."""
    return gm.l5x_fbd_graphs(ET.fromstring(
        '<FBDContent><Sheet Number="1"><IRef ID="0" X="100" Y="100" Operand="A"/><IRef ID="1" X="100" Y="200" '
        'Operand="B"/><Block Type="BAND" ID="2" X="300" Y="100" Operand="BAND_01" VisiblePins="In1 In2 Out"/>'
        '<ORef ID="3" X="500" Y="100" Operand="X"/><TextBox ID="5" X="300" Y="20"><Text>note</Text></TextBox>%s'
        '<Wire FromID="0" ToID="2" ToParam="In1"/><Wire FromID="2" FromParam="Out" ToID="3"/>%s</Sheet></FBDContent>'
        % (extra, attach)))[0]


def l5x_sfc(with_action):
    act = ('<Action ID="9" Operand="Action_000" Qualifier="N"><Body><STContent><Line Number="0">x := 1;</Line>'
           '</STContent></Body></Action>') if with_action else ""
    return gm.l5x_sfc_graph(ET.fromstring(
        '<SFCContent><Step ID="0" X="100" Y="100" Operand="Step_000" InitialStep="true">%s</Step>'
        '<Transition ID="1" X="100" Y="200" Operand="Tran_000"><Condition><STContent><Line Number="0">go</Line>'
        '</STContent></Condition></Transition><DirectedLink FromID="0" ToID="1"/></SFCContent>' % act))


def compare(o, n):
    """(graph_diff's entry, the net's findings on it, the page's marks) for one pair of networks."""
    d = gd.diff_network(o, n, [o], [n])
    return d, ci.check_pair(o, n, d), rp.exact_marks(o, n)


class ComparisonSaysIt(unittest.TestCase):
    def test_block_pin_removed_is_told(self):
        """PLC_Defuser a4990f03c2: a block lost an unwired input pin. Nothing was said before."""
        o, n = po_block(["IN1", "STOP"]), po_block(["IN1"])
        d, fails, marks = compare(o, n)
        self.assertEqual(fails, [])
        (ch,) = d["elements"]["changed"]
        self.assertEqual(ch["changes"]["pins"], {"old": "inputs IN1, STOP; outputs OUT", "new": "inputs IN1; outputs OUT"})
        self.assertNotIn("unexplained", marks)
        self.assertTrue(any("pins" in l and "STOP" in l for l in marks["lines"]), marks["lines"])

    def test_block_with_more_inputs_is_told(self):
        """beremiz f5eda37f7d: an AND with three inputs became one with four (unnamed functions, told by type)."""
        d, fails, marks = compare(po_block(["IN1", "IN2", "IN3"]), po_block(["IN1", "IN2", "IN3", "IN4"]))
        self.assertEqual(fails, [])
        self.assertNotIn("unexplained", marks)

    def test_wiring_a_free_l5x_input_is_only_a_wire(self):
        """An L5X block stores no pin direction: wiring In2 is a wire added, the block itself did not change."""
        o, n = l5x_sheet(), l5x_sheet(attach='<Wire FromID="1" ToID="2" ToParam="In2"/>')
        d, fails, marks = compare(o, n)
        self.assertEqual(fails, [])
        self.assertEqual(d["elements"]["changed"], [])
        self.assertEqual(d["wires"]["added"], ["input B.out -> block BAND_01.In2"])
        self.assertNotIn("unexplained", marks)

    def test_comment_anchor_is_told(self):
        """L5Sharp 002b4d40ec: a text box attached to a block. Told as exactly that."""
        o, n = l5x_sheet(), l5x_sheet(attach='<Attachment ID="6" FromID="5" ToID="2"/>')
        d, fails, marks = compare(o, n)
        self.assertEqual(fails, [])
        (ch,) = d["elements"]["changed"]
        self.assertEqual(ch["changes"], {"attached to": {"old": None, "new": "block BAND_01"}})
        self.assertNotIn("unexplained", marks)
        self.assertIn('comment "note" is now attached to block BAND_01 (it was attached to nothing)', marks["lines"])

    def test_unwired_constant_is_an_element(self):
        """L5Sharp 5f13d4b824: two constants placed on the sheet and wired to nothing were not told at all."""
        o, n = l5x_sheet(), l5x_sheet(extra='<IRef ID="7" X="100" Y="300" Operand="100"/>')
        d, fails, marks = compare(o, n)
        self.assertEqual(fails, [])
        self.assertEqual([e["element"] for e in d["elements"]["added"]], ["input 100"])
        self.assertNotIn("unexplained", marks)

    def test_action_added_to_a_step(self):
        """fanno 7f4f5b6fac: an action added to a step; the step's action pin comes from the action, not the step."""
        d, fails, marks = compare(l5x_sfc(False), l5x_sfc(True))
        self.assertEqual(fails, [])
        self.assertNotIn("unexplained", marks)

    def test_power_rail_removed_is_said(self):
        """kaitoray 7763caeb7a: a right rail removed. The page names it instead of a vague card."""
        o, n = po_ld(True), po_ld(False)
        marks = rp.exact_marks(o, n)
        self.assertNotIn("unexplained", marks)
        self.assertIn("removed right rail", " ".join(marks["lines"]))


class NetStillSeesIt(unittest.TestCase):
    """The net is not quieter: with the comparison silent, each of these differences is still reported."""

    def test_pin_removed(self):
        self.assertTrue(ci.check_pair(po_block(["IN1", "STOP"]), po_block(["IN1"]), None))

    def test_free_input_wired(self):
        fails = ci.check_pair(l5x_sheet(), l5x_sheet(attach='<Wire FromID="1" ToID="2" ToParam="In2"/>'), None)
        self.assertEqual(fails, ["the network's connections changed and no change was reported"])

    def test_comment_anchored(self):
        o, n = l5x_sheet(), l5x_sheet(attach='<Attachment ID="6" FromID="5" ToID="2"/>')
        fails = ci.check_pair(o, n, None)
        self.assertIn("comment note was added or changed and no sentence names it", fails)
        self.assertIn("comment note was removed or changed and no sentence names it", fails)

    def test_comment_anchor_moved_with_a_sentence_about_something_else(self):
        """A sentence about another element does not stand in for the comment's."""
        o = l5x_sheet(attach='<Attachment ID="6" FromID="5" ToID="2"/>')
        n = l5x_sheet(attach='<Attachment ID="6" FromID="5" ToID="3"/>')
        d = gd.diff_network(o, n, [o], [n])
        d["_said"] = {"old": ["2"], "new": ["2"]}
        d["elements"]["changed"] = [{"element": "block BAND_01", "kind": "block", "changes": {}}]
        self.assertTrue(any("comment note" in f for f in ci.check_pair(o, n, d)))

    def test_unwired_constant(self):
        fails = ci.check_pair(l5x_sheet(), l5x_sheet(extra='<IRef ID="7" X="100" Y="300" Operand="100"/>'), None)
        self.assertIn("in var 100 was added or changed and no sentence names it", fails)

    def test_rail(self):
        self.assertIn("right rail was removed or changed and no sentence names it",
                      ci.check_pair(po_ld(True), po_ld(False), None))

    def test_derived_pin_negated_is_kept(self):
        """A pin the reader made that says more than its name (negated) still counts as part of the element."""
        x = {"id": "1", "kind": "block", "pins": [{"name": "IN", "dir": "in", "derived": "pin", "negated": True}]}
        y = {"id": "1", "kind": "block", "pins": [{"name": "IN", "dir": "in", "derived": "pin"}]}
        self.assertNotEqual(ci.element_of(x), ci.element_of(y))


class Pages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rs-vague-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fbd_anchor_and_constant_through_the_cli(self):
        sheet = ('<Routine Name="F" Type="FBD"><FBDContent SheetSize="Letter - 8.5 x 11 in" SheetOrientation='
                 '"Landscape"><Sheet Number="1"><IRef ID="0" X="100" Y="100" Operand="A" HideDesc="false"/>'
                 '<Block Type="BAND" ID="2" X="300" Y="100" Operand="BAND_01" VisiblePins="In1 In2 Out" '
                 'HideDesc="false"/><ORef ID="3" X="500" Y="100" Operand="X" HideDesc="false"/><TextBox ID="5" '
                 'X="300" Y="20" Width="0"><Text>note</Text></TextBox>%s<Wire FromID="0" ToID="2" ToParam="In1"/>'
                 '<Wire FromID="2" FromParam="Out" ToID="3"/>%s</Sheet></FBDContent></Routine>')
        doc = ('<?xml version="1.0" encoding="UTF-8"?>\n<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision='
               '"33.00" TargetName="T" TargetType="Controller"><Controller Name="T"><Programs><Program Name="P">'
               '<Routines>%s</Routines></Program></Programs></Controller></RSLogix5000Content>\n')
        a, b, page = (os.path.join(self.tmp, x) for x in ("a.L5X", "b.L5X", "p.html"))
        with open(a, "w", encoding="utf-8") as f:
            f.write(doc % (sheet % ("", "")))
        with open(b, "w", encoding="utf-8") as f:
            f.write(doc % (sheet % ('<IRef ID="7" X="100" Y="300" Operand="100" HideDesc="false"/>',
                                    '<Attachment ID="6" FromID="5" ToID="2"/>')))
        p = subprocess.run([sys.executable, "-m", "rungstone", "what-changed", a, b, "--html", page], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stderr)
        with open(page, encoding="utf-8") as f:
            html = f.read()
        for text in (p.stdout, html):
            self.assertNotIn(VAGUE, text)
        self.assertIn("added input 100", plain(p.stdout))
        self.assertIn("attached to", p.stdout)


class Wording(unittest.TestCase):
    def test_a_pin_with_no_name_is_not_called_none(self):
        """A PLCopen variable without formalParameter: its pin was printed "block AND.None"."""
        import review_change as rc
        self.assertEqual(gm.pin_label(None), "(pin with no name)")
        self.assertEqual(rc.NO_PIN_NAME, gm.NO_PIN_NAME)
        self.assertEqual(gd.wire_text(("block AND", None, "output Y", "in")), "block AND.(pin with no name) -> output Y.in")
        self.assertEqual(rc.drive_idents("SR1.(pin with no name) AND B"), {"SR1.(pin with no name)", "B"})
        self.assertEqual(gm.pins_text({"pins": [{"name": None, "dir": "out"}]}), "outputs (pin with no name)")

    def test_a_moved_sheet_does_not_read_as_logic_removed(self):
        """Sheet 1 moved to the end: sheets 2 and 3 are renumbered, and their statements were asked about as removed
        ("Logic that wrote Q1 was removed"). Only the order question stays."""
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import test_rung_page as T
        body = [T.ADD_SHEET % 1, T.PLAIN_SHEET % (2, 100, "A1", 1, ""), T.PLAIN_SHEET % (3, 100, "A3", 3, "")]
        moved = [T.PLAIN_SHEET % (1, 100, "A1", 1, ""), T.PLAIN_SHEET % (2, 100, "A3", 3, ""), T.ADD_SHEET % 3]
        tmp = tempfile.mkdtemp(prefix="rs-moved-")
        self.addCleanup(shutil.rmtree, tmp, True)
        a, b = os.path.join(tmp, "a.L5X"), os.path.join(tmp, "b.L5X")
        for path, sheets in ((a, body), (b, moved)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(T.FBD_SHEET % "".join(sheets))
        md = subprocess.run([sys.executable, "-m", "rungstone", "what-changed", a, b], cwd=ROOT, capture_output=True,
                            text=True).stdout
        self.assertNotIn("Logic that wrote", md)
        self.assertNotIn("no longer appears", md)
        self.assertIn("moved from sheet 1 to sheet 3", md)
        self.assertIn("Is the new order intended", md)

    def test_a_removed_sheet_still_asks(self):
        """The same statements removed, not added back elsewhere: still asked about."""
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import test_rung_page as T
        body = [T.ADD_SHEET % 1, T.PLAIN_SHEET % (2, 100, "A1", 1, ""), T.PLAIN_SHEET % (3, 100, "A3", 3, "")]
        after = [T.PLAIN_SHEET % (1, 100, "A3", 3, ""), T.ADD_SHEET % 2]
        tmp = tempfile.mkdtemp(prefix="rs-moved-")
        self.addCleanup(shutil.rmtree, tmp, True)
        a, b = os.path.join(tmp, "a.L5X"), os.path.join(tmp, "b.L5X")
        for path, sheets in ((a, body), (b, after)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(T.FBD_SHEET % "".join(sheets))
        md = subprocess.run([sys.executable, "-m", "rungstone", "what-changed", a, b], cwd=ROOT, capture_output=True,
                            text=True).stdout
        self.assertIn("Logic that wrote `Q1`", md)

    def test_one_of_two_copies_removed_still_asks(self):
        """Two sheets hold the same statements and only one comes back, moved: the moved copy is not asked about as
        removed, the one that went is (a moved network is matched only when as many copies come back)."""
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import test_rung_page as T
        body = [T.ADD_SHEET % 1, T.PLAIN_SHEET % (2, 100, "A1", 1, ""), T.PLAIN_SHEET % (3, 100, "A1", 1, "")]
        after = [T.PLAIN_SHEET % (1, 100, "A1", 1, ""), T.ADD_SHEET % 2]
        tmp = tempfile.mkdtemp(prefix="rs-moved-")
        self.addCleanup(shutil.rmtree, tmp, True)
        a, b = os.path.join(tmp, "a.L5X"), os.path.join(tmp, "b.L5X")
        for path, sheets in ((a, body), (b, after)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(T.FBD_SHEET % "".join(sheets))
        md = subprocess.run([sys.executable, "-m", "rungstone", "what-changed", a, b], cwd=ROOT, capture_output=True,
                            text=True).stdout
        self.assertIn("Logic that wrote `Q1` was removed", md)
        self.assertIn("This sheet was removed", md)


class SupersetCheck(unittest.TestCase):
    """tools/superset_check.py: E3 matches by kind, and relative paths work."""

    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import superset_check as sc
        self.sc = sc

    def test_e3_needs_a_head_item_of_the_same_kind(self):
        sc = self.sc
        sc.CTX_.clear()
        sc.CTX_.update(mnemonics=set(), control=set(), rt_main={}, rt_head={}, unread_head={})
        w = ("P/R", "3")
        q = ("questions", "interlock | P/R rung 3 | `Stop` no longer appears", w, "`Stop` no longer appears")
        el = ("elements", "- removed contact Stop", w, "  - removed contact Stop")
        # the head names Stop only in an element line: main's question is not covered by it
        head = [("elements", "- changed contact Stop: negated", w, "  - changed contact Stop: negated no -> yes")]
        self.assertEqual(sc.classify([q], head)[0][0], "UNEXPLAINED")
        # a head question of the same category at the same place, naming Stop, covers it
        hq = ("questions", "interlock | P/R rung 3 | Stop changed", w, "`Stop` changed")
        self.assertTrue(sc.classify([q], head + [hq])[0][0].startswith("E3"))
        # of another category it does not
        oq = ("questions", "output | P/R rung 3 | Stop changed", w, "`Stop` changed")
        self.assertEqual(sc.classify([q], head + [oq])[0][0], "UNEXPLAINED")
        # an element line is covered by an element line, not by a question
        self.assertEqual(sc.classify([el], [hq])[0][0], "UNEXPLAINED")
        self.assertTrue(sc.classify([el], head)[0][0].startswith("E3"))

    def test_e18_a_vague_card_the_head_now_explains(self):
        """Main's safety-net item is explained only when the head names that element by kind and name together at
        that place, and has no net finding there."""
        sc = self.sc
        sc.CTX_.clear()
        sc.CTX_.update(mnemonics=set(), control=set(), rt_main={}, rt_head={}, unread_head={})
        w = ("P/F", "1")
        net = "  - the safety net found: comment Test was added or changed and no sentence names it"
        main = [("elements", sc.norm(net), w, net)]
        told = ("elements", "x", w, "  - changed comment Test: attached to (none) -> block A")
        other = ("elements", "y", w, "  - added continuation Test")   # the same name on another kind of element
        self.assertTrue(sc.classify(main, [told])[0][0].startswith("E18"))
        self.assertEqual(sc.classify(main, [other])[0][0], "UNEXPLAINED")
        still = ("elements", "z", w, "  - the safety net found: block B was added or changed and no sentence names it")
        self.assertFalse(sc.net_finding_covered(net, w, [told, still]))   # the head's own net finding there
        card = ("attention", "c", w, "This sheet changed and Rungstone could not say exactly what (in var 100 was added "
                "or changed and no sentence names it; block TOFR_01 was added or changed and no sentence names it).")
        lines = [("elements", "a", w, "  - added input 100"), ("elements", "b", w, "  - wire added: block TOFR_01.ACC -> x")]
        self.assertTrue(sc.classify([card], lines)[0][0].startswith("E18"))
        self.assertEqual(sc.classify([card], lines[:1])[0][0], "UNEXPLAINED")
        elsewhere = [(k, i, ("P/F", "2"), t) for k, i, _, t in lines]   # the same lines at another place
        self.assertEqual(sc.classify([card], elsewhere)[0][0], "UNEXPLAINED")
        self.assertEqual(sc.classify([card], [])[0][0], "UNEXPLAINED")
        nothing = ("attention", "d", w, "This sheet changed and Rungstone could not say exactly what (the network's "
                   "connections changed and no change was reported).")
        self.assertEqual(sc.classify([nothing], lines[:1])[0][0], "UNEXPLAINED")   # an element line, no wire line
        self.assertTrue(sc.classify([nothing], lines)[0][0].startswith("E18"))
        order = nothing[:3] + (nothing[3].replace("connections", "execution order"),)
        self.assertEqual(sc.classify([order], lines)[0][0], "UNEXPLAINED")   # nothing in the head can match an order
        elements = nothing[:3] + (nothing[3].replace("connections", "elements"),)
        wire_only = [l for l in lines if "wire" in l[3]]
        self.assertEqual(sc.classify([elements], wire_only)[0][0], "UNEXPLAINED")   # a wire line, no element line
        self.assertTrue(sc.classify([elements], lines)[0][0].startswith("E18"))
        unnamed = card[:3] + ("This sheet changed and Rungstone could not say exactly what (block was added or changed "
                              "and no sentence names it).",)
        self.assertEqual(sc.classify([unnamed], lines + [("elements", "u", w, "  - added block [<-input A.out]")])[0][0],
                         "UNEXPLAINED")   # an element with no name is matched by nothing
        odd = card[:3] + ("This sheet changed and Rungstone could not say exactly what (something this check does not "
                          "know).",)
        self.assertEqual(sc.classify([odd], lines)[0][0], "UNEXPLAINED")   # a reason it cannot read

    def test_relative_paths(self):
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="rs-superset-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        pairs = os.path.join(tmp, "pairs.json")
        fix = os.path.relpath(os.path.join(ROOT, "fixtures", "plc", "codesys_diff"), tmp)
        with open(pairs, "w", encoding="utf-8") as f:
            f.write('[{"set": "t", "name": "c", "fmt": "xml", "a": "%s/Dosing_v1_PLCopen.xml", '
                    '"b": "%s/Dosing_v2_PLCopen.xml"}]' % (fix, fix))
        scripts = os.path.relpath(SCRIPTS, tmp)
        p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "tools", "superset_check.py"), scripts, "out",
                            "--head", scripts, "--pairs", "pairs.json", "--jobs", "1"], cwd=tmp, capture_output=True,
                           text=True, timeout=600)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("errored pairs 0", p.stdout)
        self.assertTrue(os.path.exists(os.path.join(tmp, "out", "head", "c.md")))


if __name__ == "__main__":
    unittest.main()
