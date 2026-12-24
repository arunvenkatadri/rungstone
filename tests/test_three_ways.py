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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from md_structure import plain  # noqa: E402  (a report's words with code spans shown as their content)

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


def W(f, t, tp=None, fp=None):
    return '<Wire FromID="%s"%s ToID="%s"%s/>' % (f, ' FromParam="%s"' % fp if fp else "", t,
                                                  ' ToParam="%s"' % tp if tp else "")


def twin_adds(second=("1", "3"), ren=0, k=("B", "D")):
    """L5X FBD: two ADD functions, X = A + B and Y = C + D (second: the reads wired to each SourceB; k: the
    operands of IRef 1 and 3, a tag or a constant); ren: added to every id."""
    i = lambda x: str(int(x) + ren)  # noqa: E731
    return L5xSheet('<IRef ID="%s" X="1" Y="1" Operand="A"/><IRef ID="%s" X="1" Y="2" Operand="%s"/>'
                    '<IRef ID="%s" X="1" Y="3" Operand="C"/><IRef ID="%s" X="1" Y="4" Operand="%s"/>'
                    '<Function ID="%s" X="3" Y="1" Type="ADD"/><Function ID="%s" X="3" Y="3" Type="ADD"/>'
                    '<ORef ID="%s" X="5" Y="1" Operand="X"/><ORef ID="%s" X="5" Y="3" Operand="Y"/>'
                    % (i(0), i(1), k[0], i(2), i(3), k[1], i(4), i(5), i(6), i(7)) +
                    W(i(0), i(4), "SourceA") + W(i(second[0]), i(4), "SourceB") + W(i(2), i(5), "SourceA") +
                    W(i(second[1]), i(5), "SourceB") + W(i(4), i(6), None, "Dest") + W(i(5), i(7), None, "Dest"))


def twin_contacts(swap, ids=("1", "2", "3", "4", "5", "6")):
    """PLCopen LD: A := go and B := h AND go, or (swap) A := h AND go and B := go: the left rail feed moved
    between the two contacts go."""
    r, g1, c1, g2, c2, h = ids
    f1, f2 = (r, h) if not swap else (h, r)
    return PlcOpen("LD", '<leftPowerRail localId="%s" width="10" height="40"><position x="10" y="10"/>'
                         '<connectionPointOut formalParameter=""/></leftPowerRail>' % r +
                   '<contact localId="%s" width="30" height="20"><position x="60" y="90"/><connectionPointIn>'
                   '<connection refLocalId="%s"/></connectionPointIn><connectionPointOut/><variable>h</variable>'
                   '</contact>' % (h, r) +
                   ''.join('<contact localId="%s" width="30" height="20"><position x="60" y="%d"/><connectionPointIn>'
                           '<connection refLocalId="%s"/></connectionPointIn><connectionPointOut/><variable>go'
                           '</variable></contact><coil localId="%s" width="30" height="20"><position x="200" y="%d"/>'
                           '<connectionPointIn><connection refLocalId="%s"/></connectionPointIn><connectionPointOut/>'
                           '<variable>%s</variable></coil>' % (g, y, f, c, y, g, v)
                           for g, c, f, y, v in ((g1, c1, f1, 10, "A"), (g2, c2, f2, 50, "B"))))


def feedback(fb, ren=0):
    """L5X FBD: ADD fed by A and by its own output, through a plain wire or a feedback wire."""
    i = lambda x: str(int(x) + ren)  # noqa: E731
    loop = ('<FeedbackWire FromID="%s" FromParam="Dest" ToID="%s" ToParam="SourceB"/>' % (i(4), i(4)) if fb else
            W(i(4), i(4), "SourceB", "Dest"))
    return L5xSheet('<IRef ID="%s" X="1" Y="1" Operand="A"/><Function ID="%s" X="3" Y="1" Type="ADD"/>'
                    '<ORef ID="%s" X="5" Y="1" Operand="X"/>' % (i(0), i(4), i(6)) + W(i(0), i(4), "SourceA") + loop +
                    W(i(4), i(6), None, "Dest"))


def two_hop_twins(anchor=None, ren=0, extra_on=None):
    """L5X FBD: two ADDs each fed by a read of A and feeding a MUL, the MULs feeding X and Y: the ADDs look the
    same, their own connections included, and differ two connections out. A comment on one (anchor 3 or 4), or an
    input B wired into one (extra_on)."""
    i = lambda x: str(int(x) + ren)  # noqa: E731
    body = ('<IRef ID="%s" X="1" Y="1" Operand="A"/><IRef ID="%s" X="1" Y="5" Operand="A"/>'
            '<IRef ID="%s" X="1" Y="9" Operand="B"/>' % (i(1), i(2), i(11)) +
            '<Function ID="%s" X="3" Y="1" Type="ADD"/><Function ID="%s" X="3" Y="5" Type="ADD"/>' % (i(3), i(4)) +
            '<Function ID="%s" X="5" Y="1" Type="MUL"/><Function ID="%s" X="5" Y="5" Type="MUL"/>' % (i(5), i(6)) +
            '<ORef ID="%s" X="9" Y="1" Operand="X"/><ORef ID="%s" X="9" Y="5" Operand="Y"/>' % (i(7), i(8)) +
            W(i(1), i(3), "SourceA") + W(i(2), i(4), "SourceA") + W(i(3), i(5), "SourceA", "Dest") +
            W(i(4), i(6), "SourceA", "Dest") + W(i(5), i(7), None, "Dest") + W(i(6), i(8), None, "Dest"))
    if anchor:
        body += ('<TextBox ID="%s" X="3" Y="0"><Text>bypass</Text></TextBox><Attachment ID="%s" FromID="%s" '
                 'ToID="%s"/>' % (i(9), i(10), i(9), i(anchor)))
    if extra_on:
        body += W(i(11), i(extra_on), "SourceB")
    return L5xSheet(body)


def po_order(order, twins=False):
    """PLCopen FBD with stored execution orders ({localId: executionOrderId}, absent when not given). Two chains,
    X := A + B (block 3, output 4) and Y := C - D (block 7, output 8); or (twins) two ADD(A, B) -> MOVE chains that
    look the same but for their outputs X and Y (ADD 3 and 13, MOVE 4 and 14, outputs 5 and 15)."""
    def eo(i):
        return ' executionOrderId="%s"' % order[i] if i in order else ""

    def inv(i, e, y):
        return ('<inVariable localId="%d"%s><position x="10" y="%d"/><connectionPointOut/><expression>%s</expression>'
                '</inVariable>' % (i, eo(i), y, e))

    def blk(i, t, ins, y):
        return ('<block localId="%d" typeName="%s"%s><position x="60" y="%d"/><inputVariables>%s</inputVariables>'
                '<inOutVariables/><outputVariables><variable formalParameter="OUT"><connectionPointOut/></variable>'
                '</outputVariables></block>' % (i, t, eo(i), y, "".join(
                    '<variable formalParameter="%s"><connectionPointIn><connection refLocalId="%d"/>'
                    '</connectionPointIn></variable>' % (p, r) for p, r in ins)))

    def outv(i, e, src, y):
        return ('<outVariable localId="%d"%s><position x="200" y="%d"/><connectionPointIn><connection refLocalId="%d" '
                'formalParameter="OUT"/></connectionPointIn><expression>%s</expression></outVariable>'
                % (i, eo(i), y, src, e))
    if twins:
        return PlcOpen("FBD", inv(1, "A", 10) + inv(2, "B", 40) + inv(11, "A", 110) + inv(12, "B", 140) +
                       blk(3, "ADD", [("IN1", 1), ("IN2", 2)], 10) + blk(13, "ADD", [("IN1", 11), ("IN2", 12)], 110) +
                       blk(4, "MOVE", [("IN", 3)], 10) + blk(14, "MOVE", [("IN", 13)], 110) + outv(5, "X", 4, 10) +
                       outv(15, "Y", 14, 110))
    return PlcOpen("FBD", inv(1, "A", 10) + inv(2, "B", 40) + blk(3, "ADD", [("IN1", 1), ("IN2", 2)], 10) +
                   outv(4, "X", 3, 10) + inv(5, "C", 110) + inv(6, "D", 140) + blk(7, "SUB", [("IN1", 5), ("IN2", 6)], 110) +
                   outv(8, "Y", 7, 110))


ALL_IDS = (1, 2, 3, 4, 5, 6, 7, 8)
ORDER_NET = ["the network's execution order changed and no change was reported",
             "elements now run in another order and no sentence says so"]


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
        # the report's words as a reader sees them (code spans shown as their content): these tests check what is
        # said; how export text is marked up is tests/test_markdown_sweep.py's
        return plain(p.stdout), said, ci.check_pair(before.graph(), after.graph(), None)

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

    # 6. a connection moved between elements that look alike: every count stays the same
    def test_pin_input_swapped_between_twins_real(self):
        """X = A + B, Y = C + D becomes X = A + D, Y = C + B (N2 of the review)."""
        md, said, net = self.real(twin_adds(), twin_adds(("3", "1")),
                                  "wire added: input D.out -> block ADD [->output X.in, <-input A.out, <-input B.out]"
                                  ".SourceB", "added input variable D.out -> block ADD [-> output variable X.in, <- "
                                  "input variable A.out, <- input variable B.out].SourceB", "the network's connections or execution order changed between elements that look alike and no change was reported")
        for s in said:   # never the same connection removed and added
            m = re.search(r"connection removed (.*?); added (.*?)\)", s)
            self.assertFalse(m and m.group(1) == m.group(2), s)

    def test_pin_input_near_miss_renumbered(self):
        self.near_miss(twin_adds(), twin_adds(ren=20), "wire added", "reconnected")

    def test_constant_swapped_between_twins_real(self):
        """X = A + 100, Y = C + 200 becomes X = A + 200, Y = C + 100 (N3)."""
        self.real(twin_adds(k=("100", "200")), twin_adds(("3", "1"), k=("100", "200")),
                  "changed block ADD [->output X.in, <-input A.out]: parameter SourceB 100 -> 200", "reconnected input variable 100 (literal)", "the network's connections or execution order changed between elements that look alike and no change was reported")

    def test_constant_near_miss_renumbered(self):
        self.near_miss(twin_adds(k=("100", "200")), twin_adds(k=("100", "200"), ren=20), "parameter SourceB",
                       "reconnected")

    def test_rail_feed_swapped_between_twin_contacts_real(self):
        """A := go, B := h AND go becomes A := h AND go, B := go (N4)."""
        self.real(twin_contacts(False), twin_contacts(True), "wire added (network 1): contact h.out -> contact go [->coil A.in",
                  "added contact h.out -> contact go [-> coil A.in, <- left rail.out].in", "the network's connections or execution order changed between elements that look alike and no change was reported")

    def test_rail_feed_near_miss_renumbered(self):
        self.near_miss(twin_contacts(False), twin_contacts(False, ids=("11", "12", "13", "14", "15", "16")),
                       "wire added", "reconnected")

    def test_wire_becomes_a_feedback_wire_real(self):
        """A Wire that becomes a FeedbackWire (N8): the same ends, another kind of wire."""
        self.real(feedback(False), feedback(True), "wire added: block ADD.Dest -> block ADD.SourceB (feedback wire)",
                  "connection block ADD.Dest -> block ADD.SourceB: a plain wire -> feedback wire",
                  "the network's connections changed and no change was reported")

    def test_feedback_wire_near_miss_renumbered(self):
        self.near_miss(feedback(True), feedback(True, ren=20), "feedback wire", "feedback wire")

    def test_input_added_at_one_of_two_copies(self):
        """The two ADDs look the same, their own connections included: the report numbers the one that changed by
        its order in the export, says that the number does not tell which copy it is, and asks for a check; the
        page says it cannot tell which copy it is."""
        md, said, net = self.run_pair(two_hop_twins(), two_hop_twins(extra_on=4))
        self.assertIn("(unexplained, P/F sheet 1): A change here is at one of several identical copies", md)
        self.assertTrue(any("so this page cannot tell which copy it is" in s for s in said), said)
        self.assertIn("the network's connections changed and no change was reported", net)

    # 7. a stored execution order, where not every element has one: an absent order reads as 0
    def test_order_given_to_one_element_real(self):
        """O1 of the review: the other elements store none, ADD now stores 5."""
        self.real(po_order({}), po_order({3: 5}), "changed block ADD: execution order (none) -> 5",
                  "changed block ADD: order (none) -> 5", ORDER_NET[0])
        md, said, net = self.run_pair(po_order({}), po_order({3: 5}))
        self.assertEqual(net, ORDER_NET)
        self.assertIn("(flow, P body 1): The execution order the export stores for block ADD changed (none -> 5)", md)

    def test_only_order_removed_real(self):
        """O2."""
        self.real(po_order({3: 5}), po_order({}), "changed block ADD: execution order 5 -> (none)",
                  "changed block ADD: order 5 -> (none)", ORDER_NET[0])

    def test_only_order_moved_real(self):
        """O3: which of ADD and SUB runs first."""
        md, said, net = self.real(po_order({3: 5}), po_order({7: 5}), "changed block SUB: execution order (none) -> 5",
                                  "changed block SUB: order (none) -> 5", ORDER_NET[0])
        self.assertIn("changed block ADD: execution order 5 -> (none)", md)

    def test_order_moved_between_twins_real(self):
        """O11: the only stored order moves from one of two ADDs that look the same to the other."""
        md, said, net = self.run_pair(po_order({3: 5}, twins=True), po_order({13: 5}, twins=True))
        self.assertIn("#1: execution order 5 -> (none)", md)
        self.assertIn("#2: execution order (none) -> 5", md)
        self.assertIn("(unexplained, P body 1): A change here is at one of several identical copies", md)
        self.assertIn("(flow, P body 1): The execution order the export stores for block ADD", md)
        self.assertTrue(net)

    def test_order_near_misses(self):
        """Absent and 0 are the same, and one value everywhere is no order: all 0 against none (what Beremiz writes
        against an export that leaves the attribute out), one 0 left out, all 4 against all 7."""
        zero = dict((i, 0) for i in ALL_IDS)
        for before, after in ((zero, {}), (zero, dict((i, 0) for i in ALL_IDS if i != 3)),
                              (dict((i, 4) for i in ALL_IDS), dict((i, 7) for i in ALL_IDS))):
            self.near_miss(po_order(before), po_order(after), "execution order", "order")
        # beside another change, so that the page is drawn: still no word about the order
        md, said, net = self.run_pair(po_order(zero), PlcOpen("FBD", po_order({}).body.replace(">D<", ">E<")))
        self.assertIn("input E", md)
        self.assertNotIn("execution order", md)
        self.assertFalse(any("order" in x for x in said), said)

    def test_an_element_added_with_its_own_order(self):
        """A full order and one more element at its end: the others still run in the same order relative to each
        other, so the net asks for the added element only, not for another order."""
        full = dict((i, i) for i in ALL_IDS)
        o = po_order(full).graph()
        n = PlcOpen("FBD", po_order(full).body + '<outVariable localId="9" executionOrderId="9"><position x="200" '
                    'y="200"/><connectionPointIn><connection refLocalId="7" formalParameter="OUT"/></connectionPointIn>'
                    '<expression>Z</expression></outVariable>').graph()
        got = ci.check_pair(o, n, None)
        self.assertIn("out var Z was added or changed and no sentence names it", got)
        self.assertNotIn(ORDER_NET[1], got)

    def test_a_single_zero_is_a_position(self):
        """CODESYS counts from 0: a single order 0 is a position like any other. ADD at 0 and SUB at 1 swapped is a
        change; every value shifted by 10 is not; all 0 (no order, as Beremiz writes it) against all 3 is."""
        self.real(po_order({3: 0, 7: 1}), po_order({3: 1, 7: 0}), "changed block ADD: execution order 0 -> 1",
                  "changed block ADD: order 0 -> 1", ORDER_NET[0])
        self.near_miss(po_order({3: 0, 7: 1}), po_order({3: 10, 7: 11}), "execution order", "order (none)")
        md, said, net = self.run_pair(po_order(dict((i, 0) for i in ALL_IDS)), po_order(dict((i, 3) for i in ALL_IDS)))
        self.assertIn("changed block ADD: execution order (none) -> 3", md)
        self.assertEqual(net, ORDER_NET)

    def test_order_renumbered_alike_near_miss(self):
        """Every stored value renumbered alike (3, 7 -> 4, 8): the same relative order."""
        self.near_miss(po_order({3: 3, 7: 7}), po_order({3: 4, 7: 8}), "execution order", "order (none)")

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

    def test_comment_moved_between_copies_that_differ_two_connections_out(self):
        """The two ADDs look the same, their own connections included (one ADD each, fed by A, feeding a MUL), and
        differ two connections out (X against Y): moving the comment is a difference for the net alone, ids
        renumbered or not; renumbered only, it is none (N1 of the review)."""
        o = two_hop_twins(3).graph()
        for n in (two_hop_twins(4), two_hop_twins(4, ren=20)):   # the comment is named, not only the network
            self.assertIn("comment bypass was removed or changed and no sentence names it",
                          ci.check_pair(o, n.graph(), None))
        self.assertEqual(ci.check_pair(o, two_hop_twins(3, ren=20).graph(), None), [])

    def test_order_counts_in_the_renaming(self):
        """Two copies nothing tells apart but their stored execution order, a comment on one: the comment now on
        the copy that runs second is a difference; the two copies' ids swapped is not."""
        def net(anchor, first, second):
            return {"nodes": [{"id": "1", "kind": "in_var", "expr": "A"}, {"id": "2", "kind": "in_var", "expr": "A"},
                              {"id": "3", "kind": "block", "type": "ADD", "order": first},
                              {"id": "4", "kind": "block", "type": "ADD", "order": second},
                              {"id": "9", "kind": "comment", "text": "c", "attached_to": anchor}],
                    "wires": [{"from": ["1", "out"], "to": ["3", "IN1"]}, {"from": ["2", "out"], "to": ["4", "IN1"]}]}
        self.assertTrue(ci.check_pair(net("3", 1, 2), net("3", 2, 1), None))
        self.assertEqual(ci.check_pair(net("3", 1, 2), net("4", 2, 1), None), [])

    def test_a_ladder_body_with_a_pin_made_from_a_wire_is_drawn(self):
        """A PLCopen LD body whose contact is fed through a named rail pin: the reader marks the pin it made, and
        the page still draws the body."""
        g = PlcOpen("LD", '<leftPowerRail localId="1" width="10" height="40"><position x="10" y="10"/>'
                          '<connectionPointOut formalParameter=""/></leftPowerRail><contact localId="2" width="30" '
                          'height="20"><position x="60" y="10"/><connectionPointIn><connection refLocalId="1" '
                          'formalParameter="left-rail"/></connectionPointIn><connectionPointOut/><variable>go'
                          '</variable></contact><coil localId="3" width="30" height="20"><position x="200" y="10"/>'
                          '<connectionPointIn><connection refLocalId="2"/></connectionPointIn><connectionPointOut/>'
                          '<variable>A</variable></coil>').graph()
        self.assertTrue(any(p.get("derived") for x in g["nodes"] for p in x.get("pins") or []))
        self.assertIsNone(rp.po_not_drawn(g))

    def test_numbered_copies_rules(self):
        """Which copies the attention item names: a change at a numbered copy, not a copy added or removed, not a
        comment's anchor alone, not a power rail, and not in a Logix rung."""
        d = {"language": "FBD", "elements": {"added": [{"element": "block ADD [] #3"}], "removed": [], "changed": [
            {"element": "comment c", "changes": {"attached to": {"old": "block ADD [] #1", "new": "block ADD [] #2"}}},
            {"element": "block MUL [] #2", "changes": {"attached to": {}}},
            {"element": "block SUB [] #1", "changes": {"parameter IN1": {}}}]},
             "wires": {"added": ["input A.out -> block ADD [] #3.IN1", "left rail [->contact go.in] #2.out -> contact h.in"],
                       "removed": ["input B.out -> block OR [->output Y.in] #1.IN2"]},
             "drives": [{"element": "output Z [<-block AND.OUT] #2", "pin": "in", "old": "a", "new": "b"}]}
        self.assertEqual(gd.numbered_copies(d), ["block OR [->output Y.in] #1", "block SUB [] #1",
                                                 "output Z [<-block AND.OUT] #2"])
        self.assertEqual(gd.numbered_copies(dict(d, language="RLL")), [])

    def test_a_power_rail_is_not_a_copy_on_the_page(self):
        g = PlcOpen("LD", '<leftPowerRail localId="1"><position x="10" y="10"/><connectionPointOut/></leftPowerRail>'
                          '<leftPowerRail localId="2"><position x="10" y="90"/><connectionPointOut/></leftPowerRail>'
                          '<contact localId="3"><position x="60" y="10"/><connectionPointIn><connection refLocalId="1"/>'
                          '</connectionPointIn><connectionPointOut/><variable>go</variable></contact>').graph()
        self.assertEqual(rp.context_label(g, "1"), ("left rail", False))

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
