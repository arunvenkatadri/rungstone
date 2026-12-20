"""The five kinds of difference the comparison learned to say in PR #56 (a block's stored pins, pins the reader makes
from wires, a comment's anchor, a constant wired to nothing, a power rail), each as a real change and as a near-miss
that is no change, asserted three ways: the Markdown report, the visual page, and the safety net alone
(change_invariants) with the comparison silenced.

A real change must be said by the report and by the page, and found by the net on its own. A near-miss must not be
told as a change of that kind, and the net must not find one.

python3 -m unittest discover -s tests -p 'test_three_ways.py'
"""
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, SCRIPTS)

import change_invariants as ci  # noqa: E402
import graph_diff as gd  # noqa: E402
import graph_model as gm  # noqa: E402
import parse_project as pp  # noqa: E402
import rung_page as rp  # noqa: E402

PO = "http://www.plcopen.org/xml/tc6_0200"
VAGUE = "could not say exactly what"


# ---------------------------------------------------------------------------------------------------------------------
# Inputs: one network, as the XML body a file holds and as the graph the net reads from that same body
# ---------------------------------------------------------------------------------------------------------------------

class L5xSheet(object):
    """An L5X FBD routine with one sheet (body: the sheet's children)."""

    def __init__(self, body):
        self.body = body

    def graph(self):
        return gm.l5x_fbd_graphs(ET.fromstring('<FBDContent><Sheet Number="1">%s</Sheet></FBDContent>' % self.body))[0]

    def file(self):
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision='
                '"33.00" TargetName="T" TargetType="Controller"><Controller Name="T"><Programs><Program Name="P">'
                '<Routines><Routine Name="F" Type="FBD"><FBDContent SheetSize="Letter - 8.5 x 11 in" '
                'SheetOrientation="Landscape"><Sheet Number="1">%s</Sheet></FBDContent></Routine></Routines></Program>'
                '</Programs></Controller></RSLogix5000Content>\n' % self.body), "x.L5X"


class L5xChart(L5xSheet):
    def graph(self):
        return gm.l5x_sfc_graph(ET.fromstring("<SFCContent>%s</SFCContent>" % self.body))

    def file(self):
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision='
                '"33.00" TargetName="T" TargetType="Controller"><Controller Name="T"><Programs><Program Name="P">'
                '<Routines><Routine Name="S" Type="SFC"><SFCContent>%s</SFCContent></Routine></Routines></Program>'
                '</Programs></Controller></RSLogix5000Content>\n' % self.body), "x.L5X"


class PlcOpen(object):
    """A PLCopen XML project with one program P whose body is one FBD or LD network."""

    def __init__(self, language, body):
        self.language, self.body = language, body

    def graph(self):
        return gm.plcopen_graph(ET.fromstring('<%s xmlns="%s">%s</%s>' % (self.language, PO, self.body,
                                                                           self.language)), self.language)

    def file(self):
        return ('<?xml version="1.0" encoding="utf-8"?>\n<project xmlns="%s"><fileHeader companyName="t" '
                'productName="t" productVersion="1" creationDateTime="2026-12-20T00:00:00"/><contentHeader name="t">'
                '<coordinateInfo><fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld><sfc><scaling x="1" '
                'y="1"/></sfc></coordinateInfo></contentHeader><types><dataTypes/><pous><pou name="P" '
                'pouType="program"><interface><localVars><variable name="A"><type><BOOL/></type></variable>'
                '<variable name="B"><type><BOOL/></type></variable><variable name="Y"><type><BOOL/></type></variable>'
                '<variable name="go"><type><BOOL/></type></variable></localVars></interface><body><%s>%s</%s></body>'
                '</pou></pous></types><instances><configurations/></instances></project>\n'
                % (PO, self.language, self.body, self.language)), "x.xml"


def po_block(inputs, ids=("1", "2", "3"), negated=()):
    """PLCopen FBD: input A into block valves v0 (inputs: its input pins, the first wired), output to Y."""
    a, b, c = ids
    ins = "".join('<variable formalParameter="%s"%s><connectionPointIn>%s</connectionPointIn></variable>' % (
        p, ' negated="true"' if p in negated else "", '<connection refLocalId="%s"/>' % a if k == 0 else "")
        for k, p in enumerate(inputs))
    return PlcOpen("FBD", '<inVariable localId="%s"><position x="10" y="10"/><connectionPointOut/><expression>A'
                          '</expression></inVariable><block localId="%s" typeName="valves" instanceName="v0"><position '
                          'x="100" y="10"/><inputVariables>%s</inputVariables><inOutVariables/><outputVariables>'
                          '<variable formalParameter="OUT"><connectionPointOut/></variable></outputVariables></block>'
                          '<outVariable localId="%s"><position x="300" y="10"/><connectionPointIn><connection '
                          'refLocalId="%s" formalParameter="OUT"/></connectionPointIn><expression>Y</expression>'
                          '</outVariable>' % (a, b, ins, c, b))


def po_ld(right_rail=True, ids=("1", "2", "3", "4")):
    a, b, c, d = ids
    rail = ('<rightPowerRail localId="%s" width="10" height="40"><position x="300" y="10"/><connectionPointIn>'
            '<connection refLocalId="%s"/></connectionPointIn></rightPowerRail>' % (d, c)) if right_rail else ""
    return PlcOpen("LD", '<leftPowerRail localId="%s" width="10" height="40"><position x="10" y="10"/>'
                         '<connectionPointOut formalParameter=""/></leftPowerRail><contact localId="%s" width="30" '
                         'height="20"><position x="60" y="10"/><connectionPointIn><connection refLocalId="%s"/>'
                         '</connectionPointIn><connectionPointOut/><variable>go</variable></contact><coil localId="%s" '
                         'width="30" height="20"><position x="200" y="10"/><connectionPointIn><connection '
                         'refLocalId="%s"/></connectionPointIn><connectionPointOut/><variable>Y</variable></coil>%s'
                         % (a, b, a, c, b, rail))


def band(pins="In1 In2 Out", extra="", wires="", ids=("0", "1", "2", "3")):
    """L5X FBD: IRef A and B, block BAND_01, ORef X; A wired to In1, Out to X."""
    a, b, c, d = ids
    return L5xSheet('<IRef ID="{a}" X="100" Y="100" Operand="A"/><IRef ID="{b}" X="100" Y="300" Operand="B"/>'
                    '<Block Type="BAND" ID="{c}" X="300" Y="100" Operand="BAND_01" VisiblePins="{pins}"/>'
                    '<ORef ID="{d}" X="500" Y="100" Operand="X"/>{extra}<Wire FromID="{a}" ToID="{c}" ToParam="In1"/>'
                    '<Wire FromID="{c}" FromParam="Out" ToID="{d}"/>{wires}'.format(a=a, b=b, c=c, d=d, pins=pins,
                                                                                  extra=extra, wires=wires))


def two_a(anchor, renumber=False):
    """L5X FBD: two reads of tag A, the first into timer T1, the second into T2, and a comment on one of them
    (anchor 1 or 2)."""
    p, q = ("21", "22") if renumber else ("1", "2")
    return L5xSheet('<IRef ID="%s" X="1" Y="1" Operand="A"/><IRef ID="%s" X="1" Y="5" Operand="A"/>'
                    '<Block Type="TONR" ID="3" X="5" Y="1" Operand="T1" VisiblePins="TimerEnable DN"/>'
                    '<Block Type="TONR" ID="4" X="5" Y="5" Operand="T2" VisiblePins="TimerEnable DN"/>'
                    '<TextBox ID="6" X="1" Y="0"><Text>why</Text></TextBox><Attachment ID="7" FromID="6" ToID="%s"/>'
                    '<Wire FromID="%s" ToID="3" ToParam="TimerEnable"/><Wire FromID="%s" ToID="4" '
                    'ToParam="TimerEnable"/>' % (p, q, p if anchor == 1 else q, p, q))


def two_add(anchor, ids=None):
    """L5X FBD: two ADD functions (no operand: the same element but for their wiring), A+B into X and C+D into Y,
    and a comment on one of them ("f1" or "f2")."""
    i = dict(a="0", b="1", f1="2", f2="3", x="4", y="5", c="8", d="9")
    i.update(ids or {})
    return L5xSheet(
        '<IRef ID="{a}" X="1" Y="1" Operand="A"/><IRef ID="{b}" X="1" Y="2" Operand="B"/><IRef ID="{c}" X="1" Y="3" '
        'Operand="C"/><IRef ID="{d}" X="1" Y="4" Operand="D"/><Function ID="{f1}" X="5" Y="1" Type="ADD"/>'
        '<Function ID="{f2}" X="5" Y="3" Type="ADD"/><ORef ID="{x}" X="9" Y="1" Operand="X"/><ORef ID="{y}" X="9" '
        'Y="3" Operand="Y"/><TextBox ID="6" X="5" Y="0"><Text>note</Text></TextBox><Attachment ID="7" FromID="6" '
        'ToID="{anchor}"/><Wire FromID="{a}" ToID="{f1}" ToParam="SourceA"/><Wire FromID="{b}" ToID="{f1}" '
        'ToParam="SourceB"/><Wire FromID="{c}" ToID="{f2}" ToParam="SourceA"/><Wire FromID="{d}" ToID="{f2}" '
        'ToParam="SourceB"/><Wire FromID="{f1}" FromParam="Dest" ToID="{x}"/><Wire FromID="{f2}" FromParam="Dest" '
        'ToID="{y}"/>'.format(anchor=i[anchor], **i))


def symmetric(anchor):
    """Two ADD functions that nothing in the logic tells apart (each fed by a read of A), a comment on one."""
    return L5xSheet('<IRef ID="0" X="1" Y="1" Operand="A"/><IRef ID="1" X="1" Y="3" Operand="A"/>'
                    '<Function ID="2" X="5" Y="1" Type="ADD"/><Function ID="3" X="5" Y="3" Type="ADD"/>'
                    '<TextBox ID="6" X="5" Y="0"><Text>note</Text></TextBox><Attachment ID="7" FromID="6" ToID="%s"/>'
                    '<Wire FromID="0" ToID="2" ToParam="SourceA"/><Wire FromID="1" ToID="3" ToParam="SourceA"/>'
                    % anchor)


def chart(with_action):
    act = ('<Action ID="9" Operand="Action_000" Qualifier="N"><Body><STContent><Line Number="0">x := 1;</Line>'
           '</STContent></Body></Action>') if with_action else ""
    return L5xChart('<Step ID="0" X="100" Y="100" Operand="Step_000" InitialStep="true">%s</Step><Transition ID="1" '
                    'X="100" Y="200" Operand="Tran_000"><Condition><STContent><Line Number="0">go</Line></STContent>'
                    '</Condition></Transition><DirectedLink FromID="0" ToID="1"/>' % act)


# ---------------------------------------------------------------------------------------------------------------------

class ThreeWays(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rs-three-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_pair(self, before, after):
        """(Markdown, the page's sentences, the net's findings with the comparison silenced)."""
        (ta, name), (tb, _) = before.file(), after.file()
        a, b, page = os.path.join(self.tmp, "a_" + name), os.path.join(self.tmp, "b_" + name), \
            os.path.join(self.tmp, "p.html")
        for path, text in ((a, ta), (b, tb)):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        p = subprocess.run([sys.executable, "-m", "rungstone", "what-changed", a, b, "--html", page], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 1), p.stderr)
        with open(page, encoding="utf-8") as f:
            text = f.read()
        said = [html.unescape(x) for x in re.findall(r'<span class="say">(.*?)</span>', text)]
        self.assertNotIn(VAGUE, p.stdout)
        self.assertNotIn(VAGUE, text)
        return p.stdout, said, ci.check_pair(before.graph(), after.graph(), None)

    def real(self, before, after, md_line, page_line, net_reason):
        md, said, net = self.run_pair(before, after)
        self.assertIn(md_line, md)
        self.assertTrue(any(page_line in s for s in said), said)
        self.assertIn(net_reason, net)
        return md, said, net

    def near_miss(self, before, after, not_md, not_page, net=()):
        md, said, got = self.run_pair(before, after)
        self.assertNotIn(not_md, md)
        self.assertFalse(any(not_page in s for s in said), said)
        self.assertEqual(got, list(net))
        return md, said, got

    # 1. a block's pins as the export stores them
    def test_pin_set_real(self):
        self.real(po_block(["IN1", "STOP"]), po_block(["IN1"]),
                  "changed block v0: pins inputs IN1, STOP; outputs OUT -> inputs IN1; outputs OUT",
                  "pins inputs IN1, STOP; outputs OUT -> inputs IN1; outputs OUT",
                  "block v0 was removed or changed and no sentence names it")

    def test_pin_negated_real_says_what_differs(self):
        """Only a pin's negation changed: the page line says which pin and how, never the same text twice."""
        md, said, net = self.real(po_block(["IN1", "STOP"]), po_block(["IN1", "STOP"], negated=("STOP",)),
                                  "changed block v0: negated_pins (none) -> ['STOP']", "pin STOP negated: (none) -> yes",
                                  "block v0 was removed or changed and no sentence names it")
        for s in said:
            m = re.search(r": (.*) -> (.*)$", s)
            self.assertFalse(m and m.group(1) == m.group(2), s)

    def test_pin_set_near_miss_renumbered(self):
        self.near_miss(po_block(["IN1", "STOP"]), po_block(["IN1", "STOP"], ids=("11", "12", "13")),
                       "pins inputs", "pins inputs")

    # 2. pins the reader makes from wires (an L5X block stores no direction; a step's action pin)
    def test_made_pins_real(self):
        self.real(band(), band(pins="In1 Out"), "changed block BAND_01: pins In1, In2, Out -> In1, Out",
                  "pins In1, In2, Out -> In1, Out", "block BAND_01 was removed or changed and no sentence names it")

    def test_made_pins_near_miss_wiring_a_free_input(self):
        md, said, net = self.near_miss(band(), band(wires='<Wire FromID="1" ToID="2" ToParam="In2"/>'),
                                       "changed block BAND_01", "changed block BAND_01",
                                       ["the network's connections changed and no change was reported"])
        self.assertIn("wire added: input B.out -> block BAND_01.In2", md)

    def test_made_pins_near_miss_action_added_to_a_step(self):
        md, said, net = self.near_miss(chart(False), chart(True), "changed step", "changed step",
                                       ["the network's elements, connections changed and no change was reported",
                                        "action Action_000 was added or changed and no sentence names it"])
        self.assertIn("added action Step_000 Action_000", md)

    # 3. a comment's anchor
    def test_anchor_real_between_two_reads_of_one_tag(self):
        """B9 of the review: the net was blind to this move (two reads of A, the same kind and name)."""
        self.real(two_a(1), two_a(2),
                  "comment why moved from input A [->block T1.TimerEnable] to input A [->block T2.TimerEnable]",
                  'comment "why" moved from input variable A [-> block T1.TimerEnable] to input variable A '
                  '[-> block T2.TimerEnable]', "comment why was removed or changed and no sentence names it")

    def test_anchor_real_renumbered_and_moved(self):
        self.real(two_a(1), two_a(2, renumber=True), "comment why moved from", 'comment "why" moved from',
                  "comment why was added or changed and no sentence names it")

    def test_anchor_real_between_two_unnamed_functions(self):
        """B1 of the review: two ADD functions, told apart only by their wiring."""
        self.real(two_add("f1"), two_add("f2"), "comment note moved from block ADD [", 'comment "note" moved from',
                  "comment note was removed or changed and no sentence names it")

    def test_anchor_real_raw_id_kept_but_names_the_other_function(self):
        """B8 of the review: the ids of the two ADDs swapped, so the raw anchor id stays "2" but names the other
        ADD now. Main's net missed it."""
        self.real(two_add("f1"), two_add("f2", {"f1": "3", "f2": "2"}), "comment note moved from",
                  'comment "note" moved from', "comment note was removed or changed and no sentence names it")

    def test_anchor_near_miss_renumbered(self):
        self.near_miss(two_a(1), two_a(1, renumber=True), "moved from", "moved from")

    def test_anchor_near_miss_ids_swapped_same_element(self):
        """B7: the ids of the two ADDs swapped and the comment stays on the ADD fed by A and B."""
        self.near_miss(two_add("f1"), two_add("f1", {"f1": "3", "f2": "2"}), "moved from", "moved from")

    def test_anchor_between_copies_nothing_tells_apart(self):
        """Two ADDs that the logic does not tell apart: the net finds an exact renumbering (it may), and the report
        says the comment is now on the other copy, that the copies cannot be told apart, and asks for a check."""
        md, said, net = self.run_pair(symmetric("2"), symmetric("3"))
        self.assertEqual(net, [])
        self.assertIn("identical copies of block ADD", md)
        self.assertIn("(unexplained, P/F sheet 1): comment note is now attached to another of the identical copies", md)
        self.assertIn("Needs the engineer's attention: **1**", md)
        self.assertTrue(any("identical copies of" in x and 'comment "note"' in x for x in said), said)

    # 4. a constant wired to nothing
    def test_unwired_constant_real(self):
        self.real(band(), band(extra='<IRef ID="7" X="100" Y="500" Operand="100"/>'), "added input 100",
                  "added input variable 100", "in var 100 was added or changed and no sentence names it")

    def test_unwired_constant_near_miss_renumbered(self):
        self.near_miss(band(extra='<IRef ID="7" X="100" Y="500" Operand="100"/>'),
                       band(extra='<IRef ID="17" X="100" Y="500" Operand="100"/>'), "input 100", "input variable 100")

    # 5. a power rail
    def test_rail_real(self):
        self.real(po_ld(True), po_ld(False), "removed right rail", "removed right rail",
                  "right rail was removed or changed and no sentence names it")

    def test_rail_near_miss_renumbered(self):
        self.near_miss(po_ld(True), po_ld(True, ids=("11", "12", "13", "14")), "right rail", "right rail")


class NetDesign(unittest.TestCase):
    """The net's anchors are its own: no kind-and-name shortcut, and a renumbering only when an exact renaming
    shows it."""

    def test_anchor_target_named_by_more_than_its_kind(self):
        """Moving a comment from input A to input B is a difference even if both are inputs (guards an anchor
        described by its kind only)."""
        o = band(extra='<TextBox ID="5" X="1" Y="1"><Text>n</Text></TextBox><Attachment ID="6" FromID="5" ToID="0"/>')
        n = band(extra='<TextBox ID="5" X="1" Y="1"><Text>n</Text></TextBox><Attachment ID="6" FromID="5" ToID="1"/>')
        self.assertIn("comment n was added or changed and no sentence names it", ci.check_pair(o.graph(), n.graph(),
                                                                                                None))

    def test_renumbering_needs_the_whole_network(self):
        a, b = ci.Side(symmetric("2").graph()), ci.Side(symmetric("3").graph())
        self.assertTrue(ci.same_up_to_renumbering(a, b))
        self.assertFalse(ci.same_up_to_renumbering(ci.Side(two_add("f1").graph()), ci.Side(two_add("f2").graph())))
        # past the work limit the networks count as different
        self.assertFalse(ci.same_up_to_renumbering(a, b, limit=1))

    def test_copies_that_cannot_be_told_apart_and_another_change(self):
        """An anchor the net cannot tell apart is let go only by an exact renumbering of the whole network: with the
        comment's text changed as well, the net still finds it."""
        o, n = symmetric("2"), symmetric("2")
        n.body = n.body.replace("<Text>note</Text>", "<Text>other</Text>")
        self.assertTrue(ci.check_pair(o.graph(), n.graph(), None))
        n = symmetric("3")
        n.body = n.body.replace('<IRef ID="1" X="1" Y="3" Operand="A"/>', '<IRef ID="1" X="1" Y="3" Operand="B"/>')
        self.assertTrue(ci.check_pair(o.graph(), n.graph(), None))

    def test_a_pin_the_export_states_is_not_the_readers(self):
        """A pin first made from a wire and then stated by the export is the element's own (it is no longer marked
        as made by the reader), and the element as stored keeps it."""
        net = gm.Net(1, "sheet", "FBD")
        b = net.node("1", "block", type="X")
        net.pin(b, "IN", "in", derived=True)
        self.assertEqual(b["pins"][0].get("derived"), "pin")
        net.pin(b, "IN", "in")
        self.assertNotIn("derived", b["pins"][0])
        self.assertEqual([p["name"] for p in gm.stored_pins(b)], ["IN"])

    def test_anchor_to_an_element_not_in_the_network(self):
        o = band(extra='<TextBox ID="5" X="1" Y="1"><Text>n</Text></TextBox><Attachment ID="6" FromID="5" ToID="0"/>')
        n = band(extra='<TextBox ID="5" X="1" Y="1"><Text>n</Text></TextBox><Attachment ID="6" FromID="5" ToID="99"/>')
        self.assertIn("comment n was added or changed and no sentence names it", ci.check_pair(o.graph(), n.graph(),
                                                                                                None))

    def test_a_pin_left_open_on_purpose_stays_part_of_the_element(self):
        """Siemens: an input left open (OpenCon) is a pin the reader makes from a wire, kept because it says more
        than its name. Dropping the open wire is a difference for the net, the comparison and the page."""
        def lt(open_in2):
            A = '<Access Scope="GlobalVariable" UId="21"><Symbol><Component Name="Level"/></Symbol></Access>'
            return gm.flgnet_graph(ET.fromstring(
                '<FlgNet><Parts>%s<Part Name="Lt" UId="30"><TemplateValue Name="SrcType" Type="Type">Int'
                '</TemplateValue></Part><Part Name="Coil" UId="31"/></Parts><Wires><Wire UId="1"><Powerrail/>'
                '<NameCon UId="30" Name="pre"/></Wire><Wire UId="2"><IdentCon UId="21"/><NameCon UId="30" Name="in1"/>'
                '</Wire>%s<Wire UId="4"><NameCon UId="30" Name="out"/><NameCon UId="31" Name="in"/></Wire></Wires>'
                '</FlgNet>' % (A, '<Wire UId="5"><OpenCon UId="99"/><NameCon UId="30" Name="in2"/></Wire>'
                               if open_in2 else "")), 1, "LAD", pp.sml_access)
        o, n = lt(True), lt(False)
        self.assertTrue(any("left open" in str(p) or p.get("open") for p in gm.stored_pins(
            next(x for x in o["nodes"] if x.get("type") == "Lt"))))
        self.assertTrue(ci.check_pair(o, n, None))
        d = gd.diff_network(o, n, [o], [n])
        self.assertTrue(any("in2 (left open)" in str(e["changes"]) for e in d["elements"]["changed"]), d["elements"])
        self.assertTrue(any("in2" in l for l in rp.exact_marks(o, n)["lines"]))

    def test_made_pins_are_marked_and_left_out(self):
        """The reader marks a pin it made from a wire, and the element as stored leaves it out (guards the marks
        that end the false alarms)."""
        g = band(wires='<Wire FromID="1" ToID="2" ToParam="In2"/>').graph()
        blk = next(x for x in g["nodes"] if x["kind"] == "block")
        self.assertEqual(dict((p["name"], p.get("derived")) for p in blk["pins"]),
                         {"In1": "dir", "In2": "dir", "Out": "dir"})
        self.assertEqual([p["dir"] for p in gm.stored_pins(blk)], ["?", "?", "?"])
        made = band(wires='<Wire FromID="1" ToID="2" ToParam="In3"/>').graph()
        blk = next(x for x in made["nodes"] if x["kind"] == "block")
        self.assertEqual([p["name"] for p in gm.stored_pins(blk)], ["In1", "In2", "Out"])
        step = next(x for x in chart(True).graph()["nodes"] if x["kind"] == "step")
        self.assertEqual(dict((p["name"], p.get("derived")) for p in step["pins"]).get("action"), "pin")
        self.assertNotIn("action", [p["name"] for p in gm.stored_pins(step)])


if __name__ == "__main__":
    unittest.main()
