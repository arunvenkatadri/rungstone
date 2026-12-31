"""rung_page.py and `rungstone what-changed --html`: the visual before-and-after page.

python3 -m unittest discover -s tests -p 'test_rung_page.py'
"""
import contextlib
import difflib
import hashlib
import html.parser
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, ROOT)
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from md_structure import plain  # noqa: E402  (a report's words with code spans shown as their content)

from rungstone import cli  # noqa: E402
import change_report as cr  # noqa: E402
import graph_model as gm  # noqa: E402
import rung_page as rp  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
MIXER1 = os.path.join(FIX, "graphical", "rockwell", "Mixer_v1.L5X")
MIXER2 = os.path.join(FIX, "graphical", "rockwell", "Mixer_v2.L5X")
BEFORE = os.path.join(FIX, "ai_change", "before")
AFTER = os.path.join(FIX, "ai_change", "after")
HAS_GIT = shutil.which("git") is not None
CLAIMS = re.compile(r"(?i)\b(?:verified|certified|validated|approved|guaranteed|compliant|safe|looks good|"
                    r"production-ready)\b")

# Elements and attributes the page itself uses; anything else in the output came from an input.
ALLOWED_TAGS = {"html", "head", "meta", "title", "style", "body", "main", "h1", "h2", "h3", "p", "div", "span", "b",
                "i", "a", "ul", "ol", "li", "table", "tr", "th", "td", "pre", "code", "svg", "rect", "path", "text", "g",
                # the exact one-line rung text, collapsed under the laid-out text
                "details", "summary",
                # marks and direction of names with hidden, look-alike or right-to-left characters (page_text.py)
                "tspan", "bdi"}
ALLOWED_ATTRS = {"charset", "http-equiv", "content", "name", "lang", "class", "id", "href", "style", "xmlns", "width",
                 "height", "viewbox", "role", "x", "y", "rx", "d", "fill", "stroke", "stroke-width", "stroke-dasharray",
                 "font-family", "font-size", "font-weight", "text-anchor", "data-mnemonic",
                 # the numbered badges and ghosts in the layer over each drawing, and the sentences they belong to
                 "data-id", "data-item", "data-for", "data-old", "data-new", "opacity", "overflow",
                 # an attention question nested under the change sentence it is about names that sentence
                 "data-of",
                 # laid-out rung text: leg numbers and sentence numbers, shown by CSS so they are not rung text
                 "data-leg", "data-n", "direction", "unicode-bidi",
                 # the list of numbered names is open when one of them hides characters
                 "open"}


class Audit(html.parser.HTMLParser):
    def __init__(self):
        html.parser.HTMLParser.__init__(self, convert_charrefs=True)
        self.bad = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag not in ALLOWED_TAGS:
            self.bad.append("tag <%s>" % tag)
        for k, v in attrs:
            if k not in ALLOWED_ATTRS:
                self.bad.append("attribute %s on <%s>" % (k, tag))
            if k == "href" and not (v or "").startswith("#"):
                self.bad.append("link %r" % v)
            if k == "style" and tag != "i":
                self.bad.append("inline style on <%s>" % tag)

    handle_startendtag = handle_starttag

    def handle_data(self, data):
        self.text.append(data)


def audit(page):
    a = Audit()
    a.feed(page)
    a.close()
    return a


def run_report(*argv):
    with contextlib.redirect_stdout(io.StringIO()):
        cr.main(list(argv))


HOSTILE = '</text></svg><script>alert(1)</script><img src=x onerror="alert(2)">'
HOSTILE_X = HOSTILE.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def hostile_l5x(rung_tag, comment):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.01" TargetName="Cell" TargetType="Program">'
            '<Controller Use="Context" Name="Cell"><Programs><Program Use="Target" Name="P%s"><Tags>'
            '<Tag Name="A" TagType="Base" DataType="BOOL"/></Tags><Routines>'
            '<Routine Name="R%s" Type="RLL"><RLLContent>'
            '<Rung Number="0" Type="N"><Comment><![CDATA[%s]]></Comment>'
            '<Text><![CDATA[XIC(A)[XIC(B) ,XIO(%s) ]MOV(%s,C)OTE(Out);]]></Text></Rung>'
            '</RLLContent></Routine></Routines></Program></Programs></Controller></RSLogix5000Content>\n'
            % (HOSTILE_X, HOSTILE_X, comment, rung_tag, rung_tag))


def rll_l5x(rungs):
    """An authored one-routine L5X: rungs is a list of (text, comment)."""
    body = "".join('<Rung Number="%d" Type="N">%s<Text><![CDATA[%s]]></Text></Rung>' % (
        i, "<Comment><![CDATA[%s]]></Comment>" % c if c else "", t) for i, (t, c) in enumerate(rungs))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.01" TargetName="Cell" TargetType="Program">'
            '<Controller Use="Context" Name="Cell"><Programs><Program Use="Target" Name="Main"><Routines>'
            '<Routine Name="Logic" Type="RLL"><RLLContent>%s</RLLContent></Routine></Routines></Program></Programs>'
            '</Controller></RSLogix5000Content>\n' % body)


def hostile_plcopen(contact):
    return ('<?xml version="1.0" encoding="utf-8"?>\n<project xmlns="http://www.plcopen.org/xml/tc6_0200">'
            '<fileHeader companyName="" productName="t" productVersion="1" creationDateTime="2026-12-19T00:00:00"/>'
            '<contentHeader name="t"><coordinateInfo><fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld>'
            '<sfc><scaling x="1" y="1"/></sfc></coordinateInfo></contentHeader><types><dataTypes/><pous>'
            '<pou name="LD%s" pouType="program"><interface><localVars><variable name="Out"><type><BOOL/></type>'
            '</variable></localVars></interface><body><LD>'
            '<leftPowerRail localId="1" height="40" width="10"><position x="10" y="20"/>'
            '<connectionPointOut formalParameter="none"><relPosition x="10" y="10"/></connectionPointOut></leftPowerRail>'
            '<contact localId="2" height="20" width="30"><position x="80" y="20"/><connectionPointIn>'
            '<relPosition x="0" y="10"/><connection refLocalId="1" formalParameter="none">'
            '<position x="80" y="30"/><position x="20" y="30"/></connection></connectionPointIn>'
            '<connectionPointOut><relPosition x="30" y="10"/></connectionPointOut><variable>%s</variable></contact>'
            '<comment localId="5" height="40" width="200"><position x="80" y="80"/><content>'
            '<xhtml xmlns="http://www.w3.org/1999/xhtml">%s</xhtml></content></comment>'
            '<coil localId="3" height="20" width="30"><position x="200" y="20"/><connectionPointIn>'
            '<relPosition x="0" y="10"/><connection refLocalId="2"><position x="200" y="30"/><position x="110" y="30"/>'
            '</connection></connectionPointIn><connectionPointOut><relPosition x="30" y="10"/></connectionPointOut>'
            '<variable>Out</variable></coil>'
            '<rightPowerRail localId="4" height="40" width="10"><position x="300" y="20"/><connectionPointIn>'
            '<relPosition x="0" y="10"/><connection refLocalId="3"><position x="300" y="30"/><position x="230" y="30"/>'
            '</connection></connectionPointIn></rightPowerRail>'
            '</LD></body></pou></pous></types><instances><configurations/></instances></project>\n'
            % (HOSTILE_X, contact, HOSTILE_X))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-page-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def page(self, before, after, *extra):
        out = os.path.join(self.tmp, "out", "page.html")
        run_report(before, after, "--html", out, *extra)
        with open(out, encoding="utf-8") as f:
            return f.read()


class RungTree(unittest.TestCase):
    def test_tree_follows_rll_graph_ids(self):
        text = "XIC(a)[XIC(b),XIO(c)XIC(d),]TON(t1,5000,0)OTE(e);"
        tree = rp.rll_tree(text)
        net = gm.rll_graph(text, 0)
        ids = []

        def walk(items):
            for it in items:
                if it[0] == "ins":
                    ids.append((it[1], it[2]))
                else:
                    for leg in it[1]:
                        walk(leg)
        walk(tree)
        by_id = dict((n["id"], n.get("type")) for n in net["nodes"])
        self.assertEqual([(i, by_id[i]) for i, _ in ids], ids)
        self.assertEqual([m for _, m in ids], ["XIC", "XIC", "XIO", "XIC", "TON", "OTE"])
        self.assertEqual(tree[1][0], "par")
        self.assertEqual(len(tree[1][1]), 3)      # three legs, the last one empty
        self.assertEqual(tree[1][1][2], [])

    def test_box_operands_are_labelled_and_never_cut(self):
        long_expr = "A + B * (C - D) / E + F + G + H + I + J + K + L + M + N + O + P + Q"
        rows = rp.box_rows("CPT", ["Dest", long_expr])
        self.assertEqual(rows[0], ("Dest", "Dest"))
        self.assertEqual(rows[1][0], "Expression")
        self.assertEqual("".join(v for _, v in rows[1:]), " ".join(long_expr.split()))
        self.assertEqual(rp.box_rows("TON", ["t", "100", "0"]), [("Timer", "t"), ("Preset", "100"), ("Accum", "0")])
        self.assertEqual(rp.box_rows("XYZ", ["a"]), [("(1)", "a")])   # unnamed operands are numbered

    def test_what_is_drawn(self):
        self.assertTrue(rp.drawable(gm.rll_graph("XIC(a)OTE(b);", 0), "rockwell-l5x")[0])
        ok, why = rp.drawable(gm.rll_graph("XIC(a)OTE(b);", 0), "ladder-text")
        self.assertFalse(ok)
        bad = gm.rll_graph("XIC(a)[OTE(b);", 0)
        self.assertFalse(rp.drawable(bad, "rockwell-l5x")[0])
        self.assertFalse(rp.drawable({"language": "FBD", "kind": "sheet"}, "rockwell-l5x")[0])
        self.assertFalse(rp.drawable({"language": "LD", "kind": "body", "coords": "partial"}, "plcopen-xml")[0])


class OpenPlcRail(unittest.TestCase):
    def test_unnamed_rail_points_are_one_pin(self):
        import xml.etree.ElementTree as ET
        body = ET.fromstring(
            '<LD xmlns="http://www.plcopen.org/xml/tc6_0200">'
            '<leftPowerRail localId="1" width="10" height="80"><position x="10" y="10"/>'
            '<connectionPointOut formalParameter=""><relPosition x="10" y="20"/></connectionPointOut>'
            '<connectionPointOut formalParameter=""><relPosition x="10" y="60"/></connectionPointOut></leftPowerRail>'
            '<contact localId="2" width="21" height="20"><position x="60" y="20"/><connectionPointIn>'
            '<relPosition x="0" y="10"/><connection refLocalId="1"><position x="60" y="30"/><position x="20" y="30"/>'
            '</connection></connectionPointIn><connectionPointOut><relPosition x="21" y="10"/></connectionPointOut>'
            '<variable>A</variable></contact>'
            '<contact localId="3" width="21" height="20"><position x="60" y="60"/><connectionPointIn>'
            '<relPosition x="0" y="10"/><connection refLocalId="1"><position x="60" y="70"/><position x="20" y="70"/>'
            '</connection></connectionPointIn><connectionPointOut><relPosition x="21" y="10"/></connectionPointOut>'
            '<variable>B</variable></contact></LD>')
        net = gm.plcopen_graph(body, "LD")
        self.assertNotIn("gaps", net)
        self.assertEqual(len(net["wires"]), 2)
        self.assertTrue(rp.drawable(net, "plcopen-xml")[0])
        svg, notes = rp.po_ld_svg(net)
        self.assertNotIn("no route", " ".join(notes))     # the export's routes are used
        self.assertEqual(svg.count('class="wire"'), 2)


class PlcopenModifiers(unittest.TestCase):
    """Every modifier an element carries is drawn, or the body falls back to text with a note naming it."""

    def body(self, inner):
        import xml.etree.ElementTree as ET
        return gm.plcopen_graph(ET.fromstring(
            '<LD xmlns="http://www.plcopen.org/xml/tc6_0200">'
            '<leftPowerRail localId="1" width="10" height="40"><position x="10" y="10"/>'
            '<connectionPointOut formalParameter=""/></leftPowerRail>%s</LD>' % inner), "LD")

    def element(self, tag, attrs, inner):
        return ('<%s localId="2" width="30" height="20" %s><position x="60" y="20"/><connectionPointIn>'
                '<connection refLocalId="1"/></connectionPointIn><connectionPointOut/>%s</%s>' % (tag, attrs, inner, tag))

    def test_drawn_modifiers(self):
        for tag, attrs, inner, mark in (
                ("contact", 'negated="true"', "<variable>A</variable>", None),
                ("contact", 'edge="rising"', "<variable>A</variable>", ">P<"),
                ("coil", 'storage="set"', "<variable>A</variable>", ">S<"),
                ("coil", 'storage="reset"', "<variable>A</variable>", ">R<"),
                ("coil", 'negated="true"', "<variable>A</variable>", ">/<"),
                ("coil", 'edge="falling"', "<variable>A</variable>", ">N<")):
            net = self.body(self.element(tag, attrs, inner))
            ok, why = rp.drawable(net, "plcopen-xml")
            self.assertTrue(ok, (tag, attrs, why))
            svg, _ = rp.po_ld_svg(net)
            if mark:
                self.assertIn(mark, svg, (tag, attrs))

    def test_modifiers_not_drawn_fall_back_with_a_note(self):
        cases = (
            (self.element("coil", 'storage="set" negated="true"', "<variable>Z</variable>"), "coil Z"),
            (self.element("coil", 'storage="reset" edge="rising"', "<variable>Z</variable>"), "coil Z"),
            ('<inOutVariable localId="2" width="30" height="20" negatedIn="true"><position x="60" y="20"/>'
             '<connectionPointIn><connection refLocalId="1"/></connectionPointIn><connectionPointOut/>'
             '<expression>X</expression></inOutVariable>', "X"),
            ('<inOutVariable localId="2" width="30" height="20" negatedOut="true"><position x="60" y="20"/>'
             '<connectionPointIn><connection refLocalId="1"/></connectionPointIn><connectionPointOut/>'
             '<expression>X</expression></inOutVariable>', "X"),
            ('<outVariable localId="2" width="30" height="20" edge="rising"><position x="60" y="20"/>'
             '<connectionPointIn><connection refLocalId="1"/></connectionPointIn><expression>Y</expression>'
             '</outVariable>', "Y"),
            ('<inVariable localId="3" width="30" height="20" edge="falling"><position x="60" y="60"/>'
             '<connectionPointOut/><expression>W</expression></inVariable>', "W"),
        )
        for inner, name in cases:
            net = self.body(inner)
            ok, why = rp.drawable(net, "plcopen-xml")
            self.assertFalse(ok, inner)
            self.assertIn(name, why)
        # an attribute or element kind the drawer does not know: text, never a plain element
        net = self.body(self.element("contact", "", "<variable>A</variable>"))
        net["nodes"][1]["something_new"] = "x"
        self.assertFalse(rp.drawable(net, "plcopen-xml")[0])
        net = self.body(self.element("contact", "", "<variable>A</variable>"))
        net["nodes"][1]["kind"] = "new_kind"
        self.assertFalse(rp.drawable(net, "plcopen-xml")[0])
        net = self.body(self.element("contact", "", "<variable>A</variable>"))
        net["nodes"][1]["pins"][0]["mystery"] = True
        self.assertFalse(rp.drawable(net, "plcopen-xml")[0])

    def test_long_comment_is_not_cut(self):
        words = " ".join("w%03d" % i for i in range(300))
        net = self.body('<comment localId="5" width="100" height="40"><position x="10" y="80"/><content>'
                        '<xhtml xmlns="http://www.w3.org/1999/xhtml">%s</xhtml></content></comment>' % words)
        svg, _ = rp.po_ld_svg(net)
        self.assertIn("w299", svg)


def marks_of(old_text, new_text):
    o, n = gm.rll_graph(old_text, 0), gm.rll_graph(new_text, 0)
    m = rp.exact_marks(o, n)
    label = lambda net, nid: rp.element_label(next(x for x in net["nodes"] if x["id"] == nid))  # noqa: E731
    return (sorted((label(o, k), v) for k, v in m["old"].items()), sorted((label(n, k), v) for k, v in m["new"].items()), m)


class ExactMarks(unittest.TestCase):
    """Marks come from matching elements by what they are: every changed element is marked and no unchanged one."""

    def test_insert_next_to_duplicates_marks_only_the_new_contact(self):
        old, new, m = marks_of("XIO(M)[XIC(M) ,XIC(A) ]XIC(M)OTE(Y);", "XIC(N)XIO(M)[XIC(M) ,XIC(A) ]XIC(M)OTE(Y);")
        self.assertEqual(old, [])
        self.assertEqual(new, [("XIC(N)", "added")])

    def test_insert_between_duplicate_boxes(self):
        old, new, m = marks_of("MUL(a,2,b)MUL(c,2,d)OTE(y);", "MUL(a,2,b)XIO(q)MUL(c,2,d)OTE(y);")
        self.assertEqual((old, new), ([], [("XIO(q)", "added")]))
        self.assertFalse([l for l in m["lines"] if "MUL" in l], m["lines"])

    def test_coil_change_next_to_duplicate_boxes(self):
        old, new, m = marks_of("LEQ(a,1)LEQ(a,1)OTE(y);", "LEQ(a,1)LEQ(a,1)OTL(y);")
        self.assertEqual((old, new), ([("OTE(y)", "changed")], [("OTL(y)", "changed")]))

    def test_swapped_legs_mark_nothing(self):
        """Legs of plain contacts listed in another order: nothing marked, said about the rung (no conclusion)."""
        old, new, m = marks_of("[XIC(a) ,XIO(b) ]OTE(y);", "[XIO(b) ,XIC(a) ]OTE(y);")
        self.assertEqual((old, new), ([], []))
        self.assertEqual([it["rung"] for it in m["items"]], [True])
        self.assertIn("legs of this branch now run in a different order", m["lines"][0])
        self.assertNotIn("unexplained", m)

    def test_series_into_branch_marks_the_reconnected_elements(self):
        old, new, m = marks_of("XIC(a)XIC(b)OTE(y);", "[XIC(a) ,XIC(b) ]OTE(y);")
        self.assertEqual(old, [("OTE(y)", "rewired"), ("XIC(a)", "rewired"), ("XIC(b)", "rewired")])
        self.assertEqual(new, old)

    def test_removed_series_contact(self):
        old, new, m = marks_of("XIC(a)XIC(b)XIC(a)OTE(y);", "XIC(a)XIC(a)OTE(y);")
        self.assertEqual((old, new), ([("XIC(b)", "removed")], []))

    def test_added_parallel_leg_marks_only_the_new_contact(self):
        """From the independent check: the change list said "connection added: left rail.out -> XIO(B).in"."""
        old, new, m = marks_of("XIC(A)XIO(B)OTE(D);", "[XIC(A),XIC(N)]XIO(B)OTE(D);")
        self.assertEqual((old, new), ([], [("XIC(N)", "added")]))
        self.assertEqual(m["lines"], ["added XIC(N)"])

    def test_removed_leg_marks_only_its_contact(self):
        old, new, m = marks_of("[XIC(A),XIC(N)]XIO(B)OTE(D);", "XIC(A)XIO(B)OTE(D);")
        self.assertEqual((old, new), ([("XIC(N)", "removed")], []))

    def test_moved_contact_marks_the_moved_one(self):
        old, new, m = marks_of("XIC(a)XIC(b)XIC(c)XIC(d)XIC(e)OTE(y);", "XIC(a)XIC(c)XIC(d)XIC(e)XIC(b)OTE(y);")
        self.assertEqual(old, [("XIC(b)", "rewired")])
        self.assertEqual(new, [("XIC(b)", "rewired")])
        self.assertEqual(m["items"][0]["old"], ["i2"])
        # and that it now runs later in the rung, said about the rung (contacts write nothing: no question)
        self.assertEqual(len(m["items"]), 2)
        self.assertTrue(m["items"][1]["rung"])
        self.assertIn("XIC(b) ran after XIC(a) and now runs after XIC(e)", m["items"][1]["text"])

    def test_bypass_of_a_contact_is_marked(self):
        """An empty leg added around a contact removes it from the logic: it must be marked."""
        old, new, m = marks_of("XIC(a)XIC(b)OTE(y);", "XIC(a)[XIC(b),]OTE(y);")
        self.assertIn(("XIC(b)", "rewired"), new)

    def test_removed_twin_leaves_its_neighbours_unmarked(self):
        old, new, m = marks_of("[XIO(a)XIO(p) ,XIO(p) ,XIC(q) ]OTE(y);", "[XIO(a) ,XIO(p) ,XIC(q) ]OTE(y);")
        self.assertEqual((old, new), ([("XIO(p)", "removed")], []))
        self.assertEqual(m["lines"], ["removed XIO(p)"])

    def test_series_twins_marked_exactly(self):
        """Twins in series are told apart by their place: only the one that changed is marked."""
        for n in (2, 5):
            before = "XIC(A)" * n + "OTE(Y);"
            after = "XIC(A)XIO(A)" + "XIC(A)" * (n - 2) + "OTE(Y);"
            old, new, m = marks_of(before, after)
            self.assertEqual((old, new), ([("XIC(A)", "changed")], [("XIO(A)", "changed")]), n)

    def test_twin_kept_in_its_own_leg(self):
        """From the independent check (a PCMD rung): of two identical boxes in legs 1 and 3, the one in leg 3 is
        kept and leg 1's is changed; the pairing must not cross the legs."""
        before = "NE(c,0)[EQ(c,1) BOX(p,Resume) ,EQ(c,2) BOX(p,Hold) ,EQ(c,0) BOX(p,Resume) ];"
        after = "[XIC(s) BOX(p,Start) ,XIC(h) BOX(p,Hold) ,XIC(r) BOX(p,Resume) ];"
        old, new, m = marks_of(before, after)
        self.assertIn("changed BOX(p,Resume) -> BOX(p,Start)", m["lines"])
        pairs, _ = rp.pair_elements(gm.rll_graph(before, 0), gm.rll_graph(after, 0))
        self.assertEqual(pairs.get("i7"), "i6")   # leg 3's box before is leg 3's box after
        self.assertEqual(pairs.get("i3"), "i2")   # leg 1's box is the one that changed

    def test_plcopen_set_and_reset_swapped(self):
        """Two coils exchanging set and reset: both are marked, each with what it became."""
        import xml.etree.ElementTree as ET

        def body(first, second):
            el = ('<leftPowerRail localId="1" width="10" height="80"><position x="10" y="10"/>'
                  '<connectionPointOut formalParameter=""/></leftPowerRail>'
                  '<contact localId="2" width="30" height="20"><position x="60" y="10"/><connectionPointIn>'
                  '<connection refLocalId="1"/></connectionPointIn><connectionPointOut/><variable>go</variable></contact>'
                  '<coil localId="3" width="30" height="20" storage="%s"><position x="200" y="10"/><connectionPointIn>'
                  '<connection refLocalId="2"/></connectionPointIn><connectionPointOut/><variable>A</variable></coil>'
                  '<coil localId="4" width="30" height="20" storage="%s"><position x="200" y="60"/><connectionPointIn>'
                  '<connection refLocalId="2"/></connectionPointIn><connectionPointOut/><variable>B</variable></coil>'
                  % (first, second))
            return gm.plcopen_graph(ET.fromstring('<LD xmlns="http://www.plcopen.org/xml/tc6_0200">%s</LD>' % el), "LD")
        m = rp.exact_marks(body("set", "reset"), body("reset", "set"))
        self.assertEqual(m["old"], {"3": "changed", "4": "changed"})
        self.assertEqual(m["new"], {"3": "changed", "4": "changed"})
        self.assertEqual(len(m["lines"]), 2, m["lines"])
        self.assertTrue(all("set" in l and "reset" in l for l in m["lines"]), m["lines"])

    def po_body(self, extra_ref=""):
        import xml.etree.ElementTree as ET
        el = ('<leftPowerRail localId="1" width="10" height="80"><position x="10" y="10"/>'
              '<connectionPointOut formalParameter=""/></leftPowerRail>'
              '<contact localId="4" width="30" height="20"><position x="60" y="10"/><connectionPointIn>'
              '<connection refLocalId="1"/></connectionPointIn><connectionPointOut/><variable>up</variable></contact>'
              '<contact localId="2" width="30" height="20"><position x="60" y="40"/><connectionPointIn>'
              '<connection refLocalId="1"/></connectionPointIn><connectionPointOut/><variable>go</variable></contact>'
              '<coil localId="3" width="30" height="20"><position x="200" y="40"/><connectionPointIn>'
              '<connection refLocalId="2"/>%s</connectionPointIn><connectionPointOut/><variable>A</variable></coil>'
              % extra_ref)
        return gm.plcopen_graph(ET.fromstring('<LD xmlns="http://www.plcopen.org/xml/tc6_0200">%s</LD>' % el), "LD")

    def test_plcopen_body_with_an_unread_connection_is_not_drawn(self):
        """A connection that could not be read would be missing from the drawing: the body is shown as text."""
        self.assertEqual(rp.drawable(self.po_body(), "plcopen-xml"), (True, None))
        ok, why = rp.drawable(self.po_body('<connection refLocalId="99"/>'), "plcopen-xml")
        self.assertFalse(ok)
        self.assertIn("did not read", why)

    def test_plcopen_change_mark_is_drawn_under_its_neighbours(self):
        """The mark around a changed contact takes in its name above it; it lies under every element, so the
        contact just above it stays readable."""
        svg, _ = rp.po_ld_svg(self.po_body(), {"2": "changed"})
        self.assertLess(svg.index('<g class="el contact changed"'), svg.index("up</text>"))

    def test_moved_twin_in_a_plcopen_body_marks_nothing(self):
        """N2: two identical contacts; moving one past the other changes their order by position, not the logic."""
        import xml.etree.ElementTree as ET

        def body(x2):
            el = ('<leftPowerRail localId="1" width="10" height="80"><position x="10" y="10"/>'
                  '<connectionPointOut formalParameter=""/></leftPowerRail>'
                  '<contact localId="2" width="30" height="20"><position x="%d" y="10"/><connectionPointIn>'
                  '<connection refLocalId="1"/></connectionPointIn><connectionPointOut/><variable>rev</variable></contact>'
                  '<contact localId="4" width="30" height="20"><position x="100" y="10"/><connectionPointIn>'
                  '<connection refLocalId="1"/></connectionPointIn><connectionPointOut/><variable>rev</variable></contact>'
                  '<coil localId="3" width="30" height="20"><position x="200" y="10"/><connectionPointIn>'
                  '<connection refLocalId="2"/></connectionPointIn><connectionPointOut/><variable>A</variable></coil>'
                  '<coil localId="5" width="30" height="20"><position x="200" y="60"/><connectionPointIn>'
                  '<connection refLocalId="4"/></connectionPointIn><connectionPointOut/><variable>B</variable></coil>'
                  % x2)
            return gm.plcopen_graph(ET.fromstring('<LD xmlns="http://www.plcopen.org/xml/tc6_0200">%s</LD>' % el), "LD")
        m = rp.exact_marks(body(60), body(130))
        self.assertEqual((m["old"], m["new"], m["old_wires"], m["new_wires"]), ({}, {}, {}, {}))
        self.assertEqual(m["moved"], ["contact rev"])

    def test_timer_preset(self):
        old, new, m = marks_of("XIC(a)TON(t,5000,0);", "XIC(a)TON(t,3000,0);")
        self.assertEqual((old, new), ([("TON(t,5000,0)", "changed")], [("TON(t,3000,0)", "changed")]))
        self.assertIn("changed TON(t,5000,0) -> TON(t,3000,0)", m["lines"])

    def test_plcopen_rename_with_two_left_rails(self):
        import xml.etree.ElementTree as ET

        def body(name):
            rung = ('<leftPowerRail localId="%d" width="10" height="20"><position x="10" y="%d"/>'
                    '<connectionPointOut formalParameter=""/></leftPowerRail>'
                    '<contact localId="%d" width="30" height="20"><position x="60" y="%d"/><connectionPointIn>'
                    '<connection refLocalId="%d"/></connectionPointIn><connectionPointOut/><variable>%s</variable>'
                    '</contact><coil localId="%d" width="30" height="20"><position x="160" y="%d"/>'
                    '<connectionPointIn><connection refLocalId="%d"/></connectionPointIn><connectionPointOut/>'
                    '<variable>%s</variable></coil>')
            return gm.plcopen_graph(ET.fromstring(
                '<LD xmlns="http://www.plcopen.org/xml/tc6_0200">%s%s</LD>' % (
                    rung % (1, 10, 2, 10, 1, "A", 3, 10, 2, "Y"), rung % (11, 60, 12, 60, 11, name, 13, 60, 12, "Z"))), "LD")
        o, n = body("B"), body("C")
        m = rp.exact_marks(o, n)
        self.assertEqual(m["old"], {"12": "removed"})
        self.assertEqual(m["new"], {"12": "added"})
        # only the two wires of the renamed contact, on each side
        wires = lambda net, ws: sorted("%s>%s" % (net["wires"][i]["from"][0], net["wires"][i]["to"][0]) for i in ws)  # noqa: E731
        self.assertEqual(wires(o, m["old_wires"]), ["11>12", "12>13"])
        self.assertEqual(wires(n, m["new_wires"]), ["11>12", "12>13"])


class RungTextStructure(unittest.TestCase):
    """Nothing in rung text the reader does not know can hide the rung's structure."""

    def test_keyword_branch_is_a_branch(self):
        text = "BST XIC(Auto) NXB XIC(Manual) BND TON(CycleTimer,1000,0);"
        self.assertEqual(rp.rll_tree(text), rp.rll_tree("[XIC(Auto) ,XIC(Manual) ]TON(CycleTimer,1000,0);"))
        g = gm.rll_graph(text, 0)
        self.assertNotIn("BST", [n.get("type") for n in g["nodes"]])
        self.assertFalse(rp.exact_marks(gm.rll_graph("[XIC(Auto) ,XIC(Manual) ]TON(CycleTimer,1000,0);", 0), g)["old"])

    def test_unknown_bare_word_stops_the_rung(self):
        for text in ("XIC(a) FOO OTE(b);", "XIC(a) BRANCH XIC(c) OTE(b);"):
            with self.assertRaises(ValueError):
                gm.rll_tokens(text)
            ok, why = rp.drawable(gm.rll_graph(text, 0), "rockwell-l5x")
            self.assertFalse(ok)
        self.assertEqual(gm.rll_tokens("NOP;"), [("ins", "NOP", [])])


class GraphDiffTwins(unittest.TestCase):
    """The report's own words: a twin whose neighbour changed is the same element, not removed and added."""

    def diff(self, a, b):
        import graph_diff as gd
        d = gd.diff_network(gm.rll_graph(a, 0), gm.rll_graph(b, 0))
        return dict((k, [e["element"] for e in v]) for k, v in d["elements"].items()), d

    def test_moved_block_leaves_the_twins_as_they_are(self):
        els, d = self.diff("XRP(q) [XIC(P) OTL(q),XIO(P) OTU(q)];", "[XIC(P) OTL(q) XRP(q),XIO(P) OTU(q)];")
        self.assertEqual(els, {"added": [], "removed": [], "changed": []})
        self.assertTrue(d["wires"]["added"] and d["wires"]["removed"])

    def test_neighbour_added_beside_a_twin(self):
        els, d = self.diff("[XIO(H) MOV(0,S),XIC(H) [XIC(O) MOV(1,S),XIC(C) MOV(2,S)]];",
                           "[XIO(H) MOV(0,S),XIC(H) [XIC(O) MOV(1,S),[XIC(C),XIC(N)] MOV(2,S)]];")
        self.assertEqual(els, {"added": ["contact N"], "removed": [], "changed": []})

    def test_swapped_legs_change_nothing(self):
        """Twins with the same connections are numbered in document order; legs that only changed places must
        not read as each contact inverted (XIC -> XIO and back)."""
        for a, b in (("[XIC(P) XIO(Q) OTE(S),XIO(P) XIC(Q) OTE(T)];", "[XIO(P) XIC(Q) OTE(T),XIC(P) XIO(Q) OTE(S)];"),
                     ("[XIC(E) MOV(H,L),XIO(E) MOV(V,L)];", "[XIO(E) MOV(V,L),XIC(E) MOV(H,L)];")):
            els, d = self.diff(a, b)
            self.assertEqual(els, {"added": [], "removed": [], "changed": []}, (a, b))

    def test_changed_twin_is_changed(self):
        els, d = self.diff("XIC(A)XIC(A)OTE(Y);", "XIC(A)XIO(A)OTE(Y);")
        self.assertEqual((els["added"], els["removed"], len(els["changed"])), ([], [], 1))


class Wording(Base):
    """The report's words for Logix rungs: operands named as the editor labels them, asked once."""

    def report(self, before, after, names=("x.L5X", "x.L5X")):
        paths = []
        for name, rungs, fname in (("b", before, names[0]), ("a", after, names[1])):
            os.makedirs(os.path.join(self.tmp, name), exist_ok=True)
            paths.append(os.path.join(self.tmp, name, fname))
            with open(paths[-1], "w", encoding="utf-8") as f:
                f.write(rll_l5x([(t, None) for t in rungs]))
        out = os.path.join(self.tmp, "r.json")
        run_report(paths[0], paths[1], "-o", out)
        with open(out, encoding="utf-8") as f:
            return json.load(f)

    def questions(self, r):
        return [a["why"] for a in r.get("attention") or []] + [q["question"] for q in r.get("questions") or []]

    def test_timer_preset_asked_once_by_its_operand_name(self):
        r = self.report(["XIC(A) TON(T1,1000,0);"], ["XIC(A) TON(T1,2000,0);"])
        qs = [q["question"] for q in r["questions"]]
        self.assertFalse([q for q in self.questions(r) if "arg2" in q], qs)
        preset = [q for q in qs if "1000 -> 2000" in q or "from 1000 to 2000" in q]
        self.assertEqual(len(preset), 1, qs)
        self.assertIn("Preset", preset[0])

    def test_box_source_is_an_input_not_a_condition(self):
        qs = self.questions(self.report(["XIC(A) MOV(Src,Dst);"], ["XIC(A) MOV(5,Dst);"]))
        gone = [q for q in qs if "`Src` no longer appears" in q]
        self.assertTrue(gone, qs)
        self.assertTrue(all("as an input" in q and "condition" not in q for q in gone), gone)

    def test_two_files_of_different_names_are_each_others_side(self):
        paths = []
        for name, body in (("old.L5X", "not an export 1"), ("new.L5X", "not an export 2")):
            paths.append(os.path.join(self.tmp, name))
            with open(paths[-1], "w", encoding="utf-8") as f:
                f.write(body)
        run_report(paths[0], paths[1], "-o", os.path.join(self.tmp, "r.json"))
        with open(os.path.join(self.tmp, "r.json"), encoding="utf-8") as f:
            r = json.load(f)
        whys = [g.get("why") or "" for g in r.get("gaps") or [] if g.get("bytes")]
        self.assertTrue(whys, r.get("gaps"))
        self.assertFalse([w for w in whys if "only in the" in w], whys)


class LegOrder(unittest.TestCase):
    """Logix runs a branch's legs top to bottom: legs that depend on each other, listed in another order, are a
    change of the logic, in the graph comparison (so the Markdown report and the page both say it)."""

    def legs(self, a, b):
        import graph_diff as gd
        d = gd.diff_network(gm.rll_graph(a, 0), gm.rll_graph(b, 0))
        return d["legs"], gd.is_empty(d)

    def test_legs_that_write_the_same_tag(self):
        for a, b, tag in (("[MOV(1,X),MOV(2,X)];", "[MOV(2,X),MOV(1,X)];", "X"),
                          ("XIC(A) [MOV(1,X),ADD(X,1,X)];", "XIC(A) [ADD(X,1,X),MOV(1,X)];", "X"),
                          ("[XIC(A) OTL(X),XIC(B) OTU(X)];", "[XIC(B) OTU(X),XIC(A) OTL(X)];", "X"),
                          ("[OTE(X),XIC(X) OTE(Y)];", "[XIC(X) OTE(Y),OTE(X)];", "X"),       # one writes what one reads
                          ("[TON(T1,100,0),XIC(T1.DN) OTE(Y)];", "[XIC(T1.DN) OTE(Y),TON(T1,100,0)];", "T1")):
            legs, empty = self.legs(a, b)
            self.assertFalse(empty, a)
            self.assertEqual([x["shared"] for x in legs], [[tag]], a)

    def test_subroutine_call_moved_against_a_writing_leg(self):
        legs, empty = self.legs("[JSR(Sub,0),OTE(Y)];", "[OTE(Y),JSR(Sub,0)];")
        self.assertEqual([(x["dependent"], x["opaque"]) for x in legs], [(True, True)])

    def test_same_tag_is_conservative(self):
        # members of one structure, elements of one array, an index and the array it picks, a whole-array copy:
        # all taken as possibly the same tag, so the reorder is asked about
        for a, b, want in (("XIO(E) [MOV(0,PID.SO),MOV(0,PID.OUT)];", "XIO(E) [MOV(0,PID.OUT),MOV(0,PID.SO)];", ["PID"]),
                           ("[OTL(M[1]),OTU(M[0])];", "[OTU(M[0]),OTL(M[1])];", ["M"]),
                           ("[MOV(1,X),OTE(X.0)];", "[OTE(X.0),MOV(1,X)];", ["X"]),
                           ("[MOV(1,I),XIC(A[I]) OTL(X)];", "[XIC(A[I]) OTL(X),MOV(1,I)];", ["I"]),
                           ("XIC(S) [MOV(Arr[2],Y),COP(Src,Arr[0],10)];", "XIC(S) [COP(Src,Arr[0],10),MOV(Arr[2],Y)];",
                            ["Arr"]),
                           ("[CPT(Y,X*2),MOV(1,X)];", "[MOV(1,X),CPT(Y,X*2)];", ["X"])):
            legs, _ = self.legs(a, b)
            self.assertEqual([(x["dependent"], x["shared"]) for x in legs], [(True, want)], a)

    def test_no_leg_is_exempt_by_its_conditions(self):
        # legs behind XIC(C) and XIO(C) still run (with a false rung condition): reported and asked about
        for a, b in (("[XIC(C) MOV(1,X),XIO(C) MOV(2,X)];", "[XIO(C) MOV(2,X),XIC(C) MOV(1,X)];"),
                     ("[XIC(A) OTE(X),XIO(A) OTE(X)];", "[XIO(A) OTE(X),XIC(A) OTE(X)];")):
            legs, empty = self.legs(a, b)
            self.assertFalse(empty, a)
            self.assertEqual([x["dependent"] for x in legs], [True], a)

    def test_inside_a_nested_branch(self):
        legs, empty = self.legs("XIC(A) [[MOV(1,X),MOV(2,X)],XIC(B)];", "XIC(A) [[MOV(2,X),MOV(1,X)],XIC(B)];")
        self.assertFalse(empty)
        self.assertEqual([x["old"] for x in legs], [[["MOV(1,X)"], ["MOV(2,X)"]]])

    def test_legs_that_touch_nothing_in_common_are_reported_not_asked(self):
        legs, empty = self.legs("[XIC(A) OTE(X),XIC(B) OTE(Y)];", "[XIC(B) OTE(Y),XIC(A) OTE(X)];")
        self.assertFalse(empty)
        self.assertEqual([x["dependent"] for x in legs], [False])

    def test_legs_of_plain_contacts(self):
        for a, b in (("[XIC(A),XIC(B)] OTE(Y);", "[XIC(B),XIC(A)] OTE(Y);"),
                     ("[XIC(A),XIO(B) XIC(C)] OTE(Y);", "[XIO(B) XIC(C),XIC(A)] OTE(Y);")):
            legs, empty = self.legs(a, b)
            self.assertEqual([(x["dependent"], x["contacts_only"]) for x in legs], [(False, True)], a)
            self.assertFalse(empty, a)

    def test_no_result_conclusion(self):
        import graph_diff as gd
        for a, b in (("[XIC(C) MOV(1,X),XIO(C) MOV(2,X)];", "[XIO(C) MOV(2,X),XIC(C) MOV(1,X)];"),
                     ("[XIC(A) OTE(X),XIC(B) OTE(Y)];", "[XIC(B) OTE(Y),XIC(A) OTE(X)];")):
            d = gd.diff_network(gm.rll_graph(a, 0), gm.rll_graph(b, 0))
            d.update(old=0, new=0, status="changed", kind="rung")
            text = "\n".join(gd.markdown("", [d]))
            self.assertIn("Rungstone does not work out whether the result changes", text)
            self.assertNotRegex(text, r"(?i)no result|no effect|at most one")

    def test_markdown_and_page_say_it(self):
        tmp = tempfile.mkdtemp(prefix="rungstone-legs-")
        try:
            for name, text in (("a", "[MOV(1,X),MOV(2,X)];"), ("b", "[MOV(2,X),MOV(1,X)];")):
                with open(os.path.join(tmp, name + ".L5X"), "w", encoding="utf-8") as f:
                    f.write(rll_l5x([(text, None)]))
            md, page = os.path.join(tmp, "r.md"), os.path.join(tmp, "p.html")
            run_report(os.path.join(tmp, "a.L5X"), os.path.join(tmp, "b.L5X"), "--md", md, "--html", page)
            with open(md, encoding="utf-8") as f:
                text = f.read()
            self.assertIn("legs of this branch now run in a different order", text)
            self.assertRegex(plain(text), r"\*\*Q\d+\*\* \(flow[^)]*\): The legs of this branch now run in a different "
                                   r"order: 1: MOV\(1,X\); 2: MOV\(2,X\) before")
            with open(page, encoding="utf-8") as f:
                html_ = f.read()
            self.assertIn("Changed rungs and networks (1)", html_)
            self.assertNotIn("same elements connected the same way", html_)
            self.assertEqual(len(re.findall(r'<g class="el changed" data-mnemonic="MOV"', html_)), 4)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PositionOrder(unittest.TestCase):
    """A PLCopen ladder body whose export stores no execution order: elements that moved into another order on
    the page are not called layout only."""

    def net(self, coil_y):
        return {"number": 1, "kind": "network", "language": "LD", "nodes": [
            {"id": "1", "kind": "coil", "operand": "X", "pos": [100, coil_y[0]]},
            {"id": "2", "kind": "coil", "operand": "Y", "pos": [100, coil_y[1]]}], "wires": []}

    def test_swapped_rows(self):
        import graph_diff as gd
        self.assertTrue(gd.position_order_changed(self.net((10, 50)), self.net((50, 10))))
        self.assertFalse(gd.position_order_changed(self.net((10, 50)), self.net((12, 60))))
        a, b = self.net((10, 50)), self.net((50, 10))
        a["order"] = b["order"] = "export"
        self.assertFalse(gd.position_order_changed(a, b))


class ControlFlow(unittest.TestCase):
    """AFI, JMP, JSR, MCR and the like act on the rung, the scan or what runs, not on data: they are drawn and
    worded apart from function blocks, and adding, removing or moving one is asked about in the attention list."""

    def report(self, before, after):
        tmp = tempfile.mkdtemp(prefix="rungstone-flow-")
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, rungs in (("a", before), ("b", after)):
            with open(os.path.join(tmp, name + ".L5X"), "w", encoding="utf-8") as f:
                f.write(rll_l5x([(t, None) for t in rungs]))
        md, page, js = (os.path.join(tmp, x) for x in ("r.md", "p.html", "r.json"))
        run_report(os.path.join(tmp, "a.L5X"), os.path.join(tmp, "b.L5X"), "--md", md, "--html", page, "-o", js)
        with open(md, encoding="utf-8") as f, open(page, encoding="utf-8") as g:
            return f.read(), g.read()

    def test_notes(self):
        self.assertIn("always false", gm.control_note("AFI"))
        self.assertEqual(gm.control_note("JSR", ["Fill"]), "JSR runs routine Fill when its rung condition is true")
        self.assertIn("the routine it names", gm.control_note("JSR"))
        self.assertIn("check its effect in the vendor documentation", gm.control_note("JXR"))
        self.assertIsNone(gm.control_note("MOV"))

    def test_afi_in_front_of_a_rung(self):
        import graph_diff as gd
        d = gd.diff_network(gm.rll_graph("XIC(Stop) OTE(Run);", 0), gm.rll_graph("AFI() XIC(Stop) OTE(Run);", 0))
        self.assertEqual([(x["element"], x["old"], x["new"]) for x in d["drives"]], [("coil Run", "Stop", "FALSE")])
        md, page = self.report(["XIC(Stop) OTE(Run);"], ["AFI() XIC(Stop) OTE(Run);"])
        attention = md.split("## Needs the engineer's attention", 1)[1].split("\n## ", 1)[0]
        self.assertIn("`AFI` was added. It is a control-flow instruction, not a function block: AFI (always false)",
                      attention)
        self.assertIn("added block AFI (control-flow instruction: AFI (always false)", plain(md))
        self.assertRegex(md, r"\*\*Q\d+\*\* \(flow")
        # the page: "added AFI()" with the question nested under it, and the box drawn as control flow
        self.assertRegex(page, r'id="n1-1"[^>]*>.*?added AFI\(\)')
        self.assertRegex(page, r'id="n1-1a"[^>]*>.*?AFI</code> was added')
        self.assertRegex(page, r'data-mnemonic="AFI"[^>]*><title>[^<]*control-flow instruction: AFI \(always false\)')
        self.assertIn('<rect class="flow"', page)
        self.assertIn("control-flow instruction (acts on the rung, the scan or what runs, not on data)", page)

    def test_moved_against_appended_after(self):
        md, _ = self.report(["XIC(A) JSR(Sub,0);", "NOP();"], ["JSR(Sub,0) XIC(A);", "NOP() XIC(B);"])
        self.assertIn("`JSR` moved in the rung", md)
        self.assertNotIn("`NOP` moved", md)   # something added after it is not a move

    def test_a_neighbour_replaced_or_removed_is_not_a_move(self):
        md, _ = self.report(["XIC(Old_Name) TND();", "XIC(Gate) JSR(Sub,0);"], ["XIC(New_Name) TND();", "JSR(Sub,0);"])
        self.assertNotIn("moved in the rung", md)

    def test_operand_changed_and_rung_added(self):
        md, _ = self.report(["XIC(A) JSR(Fill,0);"], ["XIC(A) JSR(Drain,0);", "XIC(B) JMP(Skip);"])
        self.assertIn("`JSR` changed (Routine Name Fill -> Drain). It is a control-flow instruction, not a function "
                      "block: JSR runs routine Drain when its rung condition is true.", md)
        self.assertIn("This rung, with `JMP`, was added. It is a control-flow instruction", md)
        attention = md.split("## Needs the engineer's attention", 1)[1].split("\n## ", 1)[0]
        self.assertIn("`JSR` changed", attention)
        self.assertIn("`JMP`, was added", attention)


    def test_afi_in_a_parallel_leg_acts_on_that_leg(self):
        md, page = self.report(["XIC(A) OTE(X);"], ["[XIC(A),AFI()] OTE(X);"])
        self.assertIn("makes the condition of the branch leg it sits in false from that point", md)
        self.assertNotIn("every instruction after it in the rung always sees a false rung", md)
        self.assertRegex(page, r'data-mnemonic="AFI"[^>]*><title>[^<]*the branch leg it sits in')

    def test_removed_control_flow_is_not_a_condition(self):
        for before, after in ((["XIC(B) JMP(L1);", "LBL(L1) XIC(C) OTE(Z);"], ["XIC(B) OTE(Y);", "LBL(L1) XIC(C) OTE(Z);"]),
                              (["XIC(B) MCR() OTE(Y);", "MCR();"], ["XIC(B) OTE(Y);", "MCR();"]),
                              (["XIC(B) TND() OTE(Y);"], ["XIC(B) OTE(Y);"]),
                              (["XIC(B) RET(R1) OTE(Y);"], ["XIC(B) OTE(Y);"])):
            md, _ = self.report(before, after)
            # the instruction and its label are not conditions; a tag it takes (RET's return value R1, a JSR's
            # parameters) is a tag like any other, and is asked about as main asks about it
            self.assertNotRegex(md, r"`(JMP|L1|MCR|TND|RET)`[^.]* no longer appear", before)
            self.assertRegex(md, r"`(JMP|MCR|TND|RET)` was removed\. It is a control-flow instruction", before)

    def test_control_flow_parameters_are_tags(self):
        """A JSR's input and return parameters and a FOR's index and limits are tags (main asks about them); its
        routine name and a JMP's label are not."""
        import review_change as rc
        self.assertEqual(rc.rll_idents([{"text": "XIC(A) JSR(Fill,2,In1,In2,Ret1);"}]), {"A", "In1", "In2", "Ret1"})
        self.assertEqual(rc.rll_idents([{"text": "FOR(Sub,Idx,0,End,1);"}]), {"Idx", "End"})
        self.assertEqual(rc.rll_idents([{"text": "XIC(B) JMP(L1);"}]), {"B"})

    def test_jmp_names_the_rungs_it_skips_or_repeats(self):
        md, page = self.report(["XIC(B) OTE(Y);", "XIC(C) OTE(Z);", "XIC(D) OTE(W);", "LBL(L1) XIC(E) OTE(V);"],
                               ["XIC(B) JMP(L1);", "XIC(C) OTE(Z);", "XIC(D) OTE(W);", "LBL(L1) XIC(E) OTE(V);"])
        self.assertIn("to rung 3 (LBL(L1)); rungs 1 to 2 in between do not run in that scan, and their outputs keep "
                      "their last state", md)
        md, _ = self.report(["LBL(L1) XIC(E) OTE(V);", "XIC(C) OTE(Z);", "XIC(B) OTE(Y);"],
                            ["LBL(L1) XIC(E) OTE(V);", "XIC(C) OTE(Z);", "XIC(B) JMP(L1);"])
        self.assertIn("JMP jumps back, when its rung condition is true, to rung 0 (LBL(L1)): rungs 0 to 2 run again "
                      "in the same scan", md)
        md, _ = self.report(["XIC(B) OTE(Y);"], ["XIC(B) JMP(Gone);"])
        self.assertIn("no rung of this routine holds LBL(Gone) in this version, so which rungs it skips could not be "
                      "worked out", md)

    def test_mcr_names_its_zone(self):
        md, _ = self.report(["XIC(B) OTE(Y);", "XIC(C) OTE(Z);", "OTE(Q);", "MCR();"],
                            ["XIC(B) MCR();", "XIC(C) OTE(Z);", "OTE(Q);", "MCR();"])
        self.assertIn("MCR starts a master control zone (from rung 0 to rung 3; inside it: rungs 1 to 2)", md)
        self.assertIn("the number of them changed, so the zones after this one may now cover other rungs", md)
        md, _ = self.report(["XIC(B) OTE(Y);", "OTE(Q);"], ["XIC(B) MCR();", "OTE(Q);"])
        self.assertIn("no later MCR rung ends it in this version, so which rungs the zone covers could not be worked "
                      "out", md)


class MovedRungs(ControlFlow):
    """A rung whose text now stands elsewhere moved: said as a move, from where to where, with an order question
    when a rung it passed reads or writes what it writes (or writes what it reads)."""

    def test_rung_moved_past_its_reader(self):
        md, page = self.report(["XIC(A) OTE(X);", "XIC(X) OTE(Y);"], ["XIC(X) OTE(Y);", "XIC(A) OTE(X);"])
        self.assertRegex(plain(md), r"- rung \d: moved from rung \d to rung \d, its text unchanged")
        self.assertNotIn("Logic that wrote", md)
        self.assertNotIn("no longer appear", md)
        attention = md.split("## Needs the engineer's attention", 1)[1].split("\n## ", 1)[0]
        self.assertIn("`X` is written by one of them and read or written by another", attention)
        self.assertIn('class="badge b-moved">moved', page)
        self.assertIn("(was ", page)

    def test_independent_rungs_moved_say_so_without_a_question(self):
        md, _ = self.report(["XIC(A) OTE(X);", "XIC(B) OTE(Y);", "XIC(C) OTE(Z);"],
                            ["XIC(B) OTE(Y);", "XIC(C) OTE(Z);", "XIC(A) OTE(X);"])
        self.assertIn("moved from rung 0 to rung 2, its text unchanged; Logix runs a routine's rungs top to bottom, so "
                      "it and rungs 0, 1 now run in the other order relative to each other (Rungstone does not work "
                      "out whether the result changes)", md)
        self.assertNotIn("now run in the other order;", md)    # no question: nothing it passed touches X

    def test_twin_edited_in_place_is_not_a_move(self):
        import graph_diff as gd
        r = lambda ts: {"language": "RLL", "rungs": [{"number": i, "text": t} for i, t in enumerate(ts)]}
        ds = gd.diff_routine(r(["NOP();", "NOP();", "XIC(A) OTE(B);"]), r(["NOP() XIC(Q);", "NOP();", "XIC(A) OTE(C);"]))
        self.assertEqual([d["status"] for d in ds], ["changed", "changed"])


class TwinCandidates(unittest.TestCase):
    """B1: an element added or removed beside an identical twin (two legs of one branch, or next to each other in
    series): which one it was cannot be told apart, so each candidate is marked, in the page and in the report's
    drawing; an extra mark, never a missing one."""

    def test_every_candidate_is_marked(self):
        import graph_diff as gd
        for a, b, ids in (("XIC(S)[CTU(C1,10,0),CTU(C1,5,0)];", "XIC(S)[CTU(C1,10,0),CTU(C1,10,0),CTU(C1,5,0)];",
                           {"i2", "i3"}),
                          ("[XIC(A),XIO(A)]OTE(B);", "[XIC(A),XIC(A),XIO(A)]OTE(B);", {"i1", "i2"}),
                          ("XIC(A) OTE(Y);", "XIC(A) XIC(A) OTE(Y);", {"i1", "i2"}),
                          ("XIC(S)[MOV(1,X),MOV(2,Y)];", "XIC(S)[MOV(1,X),MOV(1,X),MOV(2,Y)];", {"i2", "i3"})):
            o, n = gm.rll_graph(a, 0), gm.rll_graph(b, 0)
            m = rp.exact_marks(o, n)
            self.assertEqual(set(k for k, v in m["new"].items() if v), ids, a)
            self.assertTrue(any("cannot be told apart, so each is marked" in l for l in m["lines"]), a)
            d = gd.diff_network(o, n)
            self.assertEqual(set(d["_draw"]["new_hl"]) & ids, ids, a)
            d.update(old=0, new=0, status="changed", kind="rung", language="RLL")
            self.assertIn("cannot be told apart, so each is marked in the drawing", "\n".join(gd.markdown("", [d])))

    def test_a_twin_told_apart_by_its_neighbours_is_not_marked(self):
        o, n = gm.rll_graph("[XIO(a)XIO(p) ,XIO(p) ,XIC(q) ]OTE(y);", 0), gm.rll_graph("[XIO(a) ,XIO(p) ,XIC(q) ]OTE(y);", 0)
        m = rp.exact_marks(o, n)
        self.assertEqual(m["lines"], ["removed XIO(p)"])

    def test_twins_added_together_need_no_note(self):
        # both twins are new (no kept one could be mistaken for them): plainly added, no note, no crash
        import graph_diff as gd
        o = gm.rll_graph("XIC(A) OTE(B);", 0)
        n = gm.rll_graph("XIC(A) [TRN(X,Y),TRN(X,Y)] OTE(B);", 0)
        m = rp.exact_marks(o, n)
        self.assertFalse(any("cannot be told apart" in l for l in m["lines"]))
        self.assertEqual(sum(1 for l in m["lines"] if l.startswith("added TRN")), 2)
        self.assertFalse(gd.diff_network(o, n).get("twins"))


class Aliases(unittest.TestCase):
    def test_an_alias_and_its_base_are_one_tag(self):
        import graph_diff as gd
        r = lambda t: {"language": "RLL", "rungs": [{"number": 0, "text": t}]}
        a, b = r("[MOV(1,Fill_Valve),MOV(0,Out_Word)];"), r("[MOV(0,Out_Word),MOV(1,Fill_Valve)];")
        self.assertEqual([x["dependent"] for d in gd.diff_routine(a, b) for x in d["legs"]], [False])
        ds = gd.diff_routine(a, b, {"FILL_VALVE": "OUT_WORD"})
        self.assertEqual([(x["dependent"], x["shared"]) for d in ds for x in d["legs"]], [(True, ["Out_Word"])])


class IdenticalNeighbours(unittest.TestCase):
    """Two identical rungs next to each other (NOP(); NOP();), the first edited: each is paired with itself,
    not the old first with the new second (which read as rung 0 added and rung 1 removed)."""

    def test_edited_twin_rung_pairs_with_itself(self):
        import graph_diff as gd
        r = lambda ts: {"language": "RLL", "rungs": [{"number": str(i), "text": t} for i, t in enumerate(ts)]}
        for a, b, want in ((["NOP();", "NOP();", "XIC(A) OTE(B);"], ["NOP() XIC(RS_Added_Tag);", "NOP();", "XIC(A) OTE(C);"],
                            [("changed", "0", "0"), ("changed", "2", "2")]),
                           (["NOP();", "NOP();"], ["NOP() XIC(RS_Added_Tag);", "NOP();"], [("changed", "0", "0")]),
                           (["XIC(A) OTE(B);", "NOP();", "XIC(C) OTE(D);"], ["XIC(A) OTE(B);", "XIC(C) OTE(D);"],
                            [("removed", "1", None)])):
            self.assertEqual([(d["status"], d["old"], d["new"]) for d in gd.diff_routine(r(a), r(b))], want, a)


class OneCardPerQuestion(unittest.TestCase):
    """A removed rung 0 and the rung now numbered 0 share the name "rung 0": each attention question is nested
    under one of the two cards, the one whose elements it is about."""

    def test_removed_and_renumbered_share_a_name(self):
        tmp = tempfile.mkdtemp(prefix="rungstone-onecard-")
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, rungs in (("a", ["XIC(Stop) OTE(Motor);", "XIC(Guard) OTE(Lamp);"]),
                            ("b", ["XIC(Guard) XIO(Fault) OTE(Lamp);"])):
            with open(os.path.join(tmp, name + ".L5X"), "w", encoding="utf-8") as f:
                f.write(rll_l5x([(t, None) for t in rungs]))
        page = os.path.join(tmp, "p.html")
        run_report(os.path.join(tmp, "a.L5X"), os.path.join(tmp, "b.L5X"), "--html", page)
        with open(page, encoding="utf-8") as f:
            html_ = f.read()
        nested = re.findall(r'<li class="(?:question|rung-note)[^"]*" id="([^"]+)"[^>]*>.*?\((Q\d+)\)</span></li>',
                            html_)
        self.assertEqual(sorted(q for _, q in nested), ["Q1", "Q2"])   # each once
        where = dict((q, i) for i, q in nested)
        self.assertTrue(where["Q1"].startswith("n1-"))   # Fault, added to the rung now numbered 0
        self.assertTrue(where["Q2"].startswith("n2-"))   # Stop, in the removed rung 0
        self.assertIn('(Q2) <a href="#%s"' % where["Q2"], html_)


class Pages(Base):
    def two(self, before, after):
        for side, rungs in (("b", before), ("a", after)):
            os.makedirs(os.path.join(self.tmp, side))
            with open(os.path.join(self.tmp, side, "Cell.L5X"), "w", encoding="utf-8") as f:
                f.write(rll_l5x(rungs))
        return self.page(os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a"), "--md",
                         os.path.join(self.tmp, "out", "page.md"))

    def test_marks_on_the_page_are_exact(self):
        page = self.two([("MUL(a,2,b)MUL(c,2,d)OTE(y);", None)], [("MUL(a,2,b)XIO(q)MUL(c,2,d)OTE(y);", None)])
        self.assertEqual(re.findall(r'class="el ([a-z]+)" data-mnemonic="([A-Z]+)"', page), [("added", "XIO")])
        self.assertIn("added XIO(q)", page)
        self.assertNotIn("removed MUL", page)

    def test_comment_only_routine_has_no_unread_note(self):
        page = self.two([("XIC(a)OTE(y);", "old words")], [("XIC(a)OTE(y);", "new words")])
        self.assertNotIn("could not all be read", page)
        self.assertNotIn("Not drawn", page)
        self.assertIn("new words", page)

    def test_one_unreadable_rung_leaves_the_others_compared(self):
        """N1: a rung whose text cannot be read is listed as not read; its routine's other rungs still compare
        rung by rung, and nothing that still exists is shown as removed."""
        before = [("XIC(a)OTE(y);", None), ("XIC(b)OTE(z);", None), ("XIC(Start)OTE(Run);", None),
                  ("XIC(c)OTE(w);", None)]
        after = [("XIC(a)OTE(y);", None), ("XIC(b)XIO(q)OTE(z);", None), ("XIC(Start)OTE(Run", None),
                 ("XIC(c)OTE(w);", None)]
        page = self.two(before, after)
        with open(os.path.join(self.tmp, "out", "page.md"), encoding="utf-8") as f:
            md = f.read()
        self.assertNotIn("removed", re.sub(r"<[^>]+>", " ", page.split('id="ladder"', 1)[1].split("<h3>", 1)[1].split('id="routines"')[0])
                         .replace("removed (before)", ""))
        self.assertNotIn("Not in this version", page)
        self.assertIn("added XIO(q)", page)                     # rung 1 is drawn and compared as usual
        self.assertIn("rung 2", page)
        self.assertIn("1 read in part", page)                   # the unreadable rung is listed and counted
        self.assertIn("Logic rung 2", md)
        self.assertIn("rung 2: not compared element by element: its rung text was not read", plain(md))
        self.assertNotRegex(md, r"(?i)rung [0-3] removed|removed rung")

    def test_rung_too_deep_on_one_side_is_not_shown_removed(self):
        deep = "[" * 66 + "XIC(d)" + "]" * 66 + "OTE(q);"
        page = self.two([("XIC(a)OTE(y);", None), ("XIC(d)OTE(q);", None)], [("XIC(a)XIC(n)OTE(y);", None), (deep, None)])
        self.assertNotIn("Not in this version", page)
        self.assertNotIn('b-removed">removed', page)
        self.assertIn("added XIC(n)", page)
        self.assertIn("branches nested more than", page)
        self.assertIn("1 read in part", page)                  # listed once, not twice

    def test_removed_empty_rung(self):
        page = self.two([("XIC(a)OTE(y);", None), (";", None)], [("XIC(a)OTE(y);", None)])
        self.assertIn("an empty rung removed", page)
        self.assertNotIn("0 elements", page)

    def test_change_list_has_one_source(self):
        """N3: graph_diff keys twins by position (#1, #2), so with the legs swapped it reported changed contacts and
        "input ... now comes from" lines; the card lists only what the element matching found. Both legs write b
        (the leg behind the false condition still runs, with a false rung): the swap is said once, as legs that now
        run in a different order, with no conclusion about the result, on the two MOVs, and asked about."""
        page = self.two([("[XIC(E)MOV(a,b) ,XIO(E)MOV(a,b) ];", None)], [("[XIO(E)MOV(a,b) ,XIC(E)MOV(a,b) ];", None)])
        card = page.split('id="ladder"', 1)[1].split("<h3>", 1)[1].split('id="routines"')[0]
        self.assertNotIn("now comes from", card)
        self.assertNotIn("no element or connection changed", card)
        self.assertNotIn("same elements", card)
        self.assertEqual(card.count('<span class="say">legs of this branch now run in a different order'), 1)
        self.assertIn("Rungstone does not work out whether the result changes", card)
        self.assertNotIn("no result", page)
        self.assertEqual(sorted(re.findall(r'<g class="el changed" data-mnemonic="(\w+)"', card)), ["MOV"] * 4)
        self.assertNotIn('class="el removed', card)
        self.assertNotIn('class="el added', card)

    def test_leg_swap_routine_says_what_happened(self):
        page = self.two([("[XIC(a) ,XIO(b) ]OTE(y);", None)], [("[XIO(b) ,XIC(a) ]OTE(y);", None)])
        self.assertNotIn("could not all be read", page)
        self.assertNotIn("Not drawn", page)
        self.assertIn("legs of this branch now run in a different order", page)
        self.assertNotIn("could not say exactly what", page)

    def test_l5x_rung_drawn_before_and_after_with_marks(self):
        page = self.page(MIXER1, MIXER2)
        a = audit(page)
        self.assertEqual(a.bad, [])
        self.assertIn("Rung 0", page)
        self.assertEqual(page.count('role="img"'), 2)          # the one changed rung, before and after
        self.assertIn('class="el removed"', page)          # XIC(Jog) removed
        self.assertIn("Agitator runs with the lid closed", page)
        # FBD and SFC are not drawn: shown as text with a note
        self.assertEqual(page.count("Not drawn, shown as text:"), 2)
        self.assertIn('id="not-read"', page)
        self.assertIn("contains safety instruction ESTOP", page)
        self.assertIsNone(CLAIMS.search(" ".join(a.text)))

    def test_plcopen_body_and_every_unread_file_on_the_page(self):
        page = self.page(BEFORE, AFTER)
        self.assertEqual(audit(page).bad, [])
        self.assertIn("LD_Infeed", page)
        self.assertGreaterEqual(page.count('role="img"'), 2)
        self.assertIn('class="el contact added"', page)
        self.assertIn('class="el contact removed"', page)
        self.assertIn("This export stores no route", page)   # the fixture has no wire routes: said on the page
        for name in ("Press_HMI_Screen.xml", "Press_Cell.project", "FB_Lamp_LD.TcPOU"):
            self.assertIn(name, page)
        self.assertIn("Compared by fingerprint only", page)
        # changed ST as a text diff
        self.assertIn("PT := T#5S", page)
        self.assertIn('<tr class="del">', page)

    def test_page_is_self_contained(self):
        page = self.page(BEFORE, AFTER)
        self.assertIn("Content-Security-Policy", page)
        self.assertIn("script-src 'none'", page)
        low = page.lower()
        for needle in ("<script", "<link", "<img", "<iframe", "<object", "@import", "url(", "src=", "http://", "https://"):
            body = low.split("</style>", 1)[1]
            if needle in ("http://", "https://"):
                # the only URL allowed is the SVG namespace
                body = body.replace("http://www.w3.org/2000/svg", "")
            self.assertNotIn(needle, body, needle)

    def test_hostile_exports_cannot_inject_markup(self):
        for side, rung_tag, comment in (("before", "Q", "fine"), ("after", HOSTILE_X, HOSTILE)):
            os.makedirs(os.path.join(self.tmp, side))
            with open(os.path.join(self.tmp, side, "Cell.L5X"), "w", encoding="utf-8") as f:
                f.write(hostile_l5x(rung_tag, comment.replace("]]>", "")))
            with open(os.path.join(self.tmp, side, "Cell_PLCopen.xml"), "w", encoding="utf-8") as f:
                f.write(hostile_plcopen("Start" if side == "before" else HOSTILE_X))
        # a file Rungstone does not read, with a hostile name: listed under not read, escaped
        bad_name = 'x<img src=y onerror=alert(3)>.bin' if os.name != "nt" else "x.bin"
        with open(os.path.join(self.tmp, "after", bad_name), "wb") as f:
            f.write(b"\x00\x01")
        page = self.page(os.path.join(self.tmp, "before"), os.path.join(self.tmp, "after"))
        a = audit(page)
        self.assertEqual(a.bad, [])
        self.assertNotIn("<script", page.lower())
        self.assertNotIn("<img", page.lower())
        text = " ".join(a.text)
        self.assertIn("<script>alert(1)</script>", text)     # shown as text, escaped in the source
        self.assertIn("&lt;script&gt;", page)
        self.assertGreaterEqual(page.count("<svg"), 4)         # both hostile rungs and bodies were still drawn
        if os.name != "nt":
            self.assertIn("onerror=alert(3)", text)

    def test_no_html_without_flag_and_never_inside_an_input(self):
        with self.assertRaises(SystemExit):
            run_report(BEFORE, AFTER, "--html", os.path.join(BEFORE, "page.html"))
        self.assertFalse(os.path.exists(os.path.join(BEFORE, "page.html")))

    def test_inputs_are_not_modified(self):
        def digest(folder):
            h = hashlib.sha256()
            for dp, dns, fns in sorted(os.walk(folder)):
                for f in sorted(fns):
                    with open(os.path.join(dp, f), "rb") as fh:
                        h.update(f.encode() + fh.read())
            return h.hexdigest()
        d1, d2 = digest(BEFORE), digest(AFTER)
        self.page(BEFORE, AFTER)
        self.assertEqual((digest(BEFORE), digest(AFTER)), (d1, d2))


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, env=env).stdout


@unittest.skipUnless(HAS_GIT, "git not installed")
def cards_of(page):
    """Each drawn card's sentences, drawings and layers, read from the page with plain patterns."""
    out = []
    for chunk in page.split('<div class="panel net">')[1:]:
        chunk = chunk.split("<h3>")[0].split("<h2 ")[0]
        sides = {}
        for side in ("Before", "After"):
            k = chunk.find('<div class="lab">%s:' % side)
            part = chunk[k:chunk.find('<div class="lab">', k + 10)] if k >= 0 else ""
            svgs = re.findall(r"<svg\b.*?</svg>", part, re.S)
            sides[side] = {
                "marked": set(re.findall(r'<g class="el [a-z ]*?(?:added|removed|changed|rewired)"[^>]*data-id="([^"]+)"',
                                         svgs[0])) if svgs else set(),
                "ids": set(re.findall(r'<g class="el[^"]*"[^>]*data-id="([^"]+)"', svgs[0])) if svgs else set(),
                "badges": re.findall(r'<g class="badge [a-z -]*" data-item="(\d+)" data-for="([^"]+)"', svgs[1])
                if len(svgs) > 1 else [],
                "ghosts": re.findall(r'<g class="ghost (added|removed)" data-for="([^"]+)"', svgs[1])
                if len(svgs) > 1 else []}
        items = re.findall(r'<li class="item (change|attention)" id="[^"]+" data-item="(\d+)" data-old="([^"]*)" '
                           r'data-new="([^"]*)">', chunk)
        out.append({"sides": sides, "items": items, "disagree": 'class="disagree"' in chunk,
                    "drawn": "Not drawn, shown as text" not in chunk, "html": chunk})
    return out


class WordsAndDrawing(Base):
    """Every numbered sentence under a drawn rung has its number on a marked element of the drawings, and every
    marked element carries the number of a sentence about it (the page's own cross-check, read back here)."""

    def rll_page(self, before, after):
        for name, rungs in (("b", before), ("a", after)):
            os.makedirs(os.path.join(self.tmp, name), exist_ok=True)
            with open(os.path.join(self.tmp, name, "x.L5X"), "w", encoding="utf-8") as f:
                f.write(rll_l5x([(t, None) for t in rungs]))
        return self.page(os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a"))

    def assert_agree(self, page):
        cards = [c for c in cards_of(page) if c["drawn"]]
        self.assertTrue(cards)
        for c in cards:
            self.assertFalse(c["disagree"], c["html"][:400])
            b, a = c["sides"]["Before"], c["sides"]["After"]
            numbered = set(n for n, _ in b["badges"] + a["badges"])
            for kind, num, old, new in c["items"]:
                self.assertIn(num, numbered, "sentence %s has no badge" % num)
            for side in (b, a):
                ghosts = set(g for _, g in side["ghosts"])
                for num, for_id in side["badges"]:
                    self.assertTrue(for_id in side["ids"] or for_id in ghosts, for_id)
                for x in side["marked"]:
                    self.assertIn(x, set(f for _, f in side["badges"]), "marked %s has no number" % x)
        return cards

    def test_mixer_words_and_drawing_agree(self):
        page = self.page(MIXER1, MIXER2)
        cards = self.assert_agree(page)
        self.assertEqual(audit(page).bad, [])
        # the attention questions about an element are numbered under the sentence for that element (1a, 1b),
        # and the top list links down to them
        self.assertRegex(page, r'<li class="question attention" id="n\d+-\d+[a-z]" data-of="\d+">'
                               r'<span class="num attention">\d+[a-z]</span>')
        self.assertRegex(page, r'<a href="#n\d+-\d+[a-z]?">sentence \d+[a-z]?, beside its rung</a>')
        self.assertIn('<h2 id="rungs">Changed rungs and networks', page)
        # FBD shown as text: its sentences are numbered too, and the numbers sit beside the text rows
        text = [c for c in cards_of(page) if not c["drawn"]]
        self.assertTrue(any('<div class="trow"><span class="num' in c["html"] for c in text))

    def test_removed_contact_leaves_a_ghost_in_the_after_drawing(self):
        page = self.rll_page(["XIC(a)XIC(b)OTE(y);"], ["XIC(a)OTE(y);"])
        c = self.assert_agree(page)[0]
        self.assertEqual(c["sides"]["After"]["ghosts"], [("removed", "i2")])
        self.assertEqual(c["sides"]["Before"]["ghosts"], [])
        self.assertIn("was here", c["html"])

    def test_added_contact_leaves_a_ghost_gap_in_the_before_drawing(self):
        page = self.rll_page(["XIC(a)OTE(y);"], ["XIC(a)XIO(n)OTE(y);"])
        c = self.assert_agree(page)[0]
        self.assertEqual(c["sides"]["Before"]["ghosts"], [("added", "i2")])
        self.assertIn("added here", c["html"])

    def test_removed_branch_leg_leaves_a_ghost_leg(self):
        """A removed branch leg stands as a dashed ghost leg under the leg that is left, joined by dashed wires
        in the layer; the after drawing itself stays a plain series (no branch lines)."""
        page = self.rll_page(["[XIC(a) ,XIC(n) ]OTE(y);"], ["XIC(a)OTE(y);"])
        c = self.assert_agree(page)[0]
        self.assertEqual([s for s, _ in c["sides"]["After"]["ghosts"]], ["removed"])
        after = re.findall(r'<svg\b[^>]*role="img".*?</svg>', page, re.S)[1]
        self.assertNotRegex(after, r'd="M[\d.]+ [\d.]+V')       # no vertical branch line in the real drawing
        self.assertIn('class="ghost-wire"', page)
        # a branch that is still there gets the ghost as one more leg
        page = self.rll_page(["[XIC(a) ,XIC(b) ,XIC(n) ]OTE(y);"], ["[XIC(a) ,XIC(b) ]OTE(y);"])
        c = self.assert_agree(page)[0]
        self.assertEqual([s for s, _ in c["sides"]["After"]["ghosts"]], ["removed"])

    def test_no_ghost_where_it_cannot_be_placed_honestly(self):
        """When the leg that is left is no longer one run (an element came in between), the removed leg has no
        honest place in the after rung: only the number on the before side."""
        page = self.rll_page(["[XIC(a) XIC(c) ,XIC(n) ]OTE(y);"], ["XIC(a)XIO(z)XIC(c)OTE(y);"])
        c = self.assert_agree(page)[0]
        self.assertNotIn("removed", [s for s, _ in c["sides"]["After"]["ghosts"]])
        self.assertTrue(c["sides"]["Before"]["badges"])

    def test_ghosts_and_badges_stay_out_of_the_drawing(self):
        """The drawing itself (the first SVG) holds the logic only; the reader of the drawing still reads it."""
        page = self.rll_page(["XIC(a)XIC(b)OTE(y);"], ["XIC(a)OTE(y);"])
        svgs = re.findall(r'<svg\b[^>]*role="img".*?</svg>', page, re.S)
        self.assertEqual(len(svgs), 2)
        for svg in svgs:
            self.assertNotIn("ghost", svg)
            self.assertNotIn("badge", svg)

    def test_plcopen_ghost_only_where_the_old_place_is_free(self):
        import xml.etree.ElementTree as ET

        def body(*contacts):
            el = ('<leftPowerRail localId="1" width="10" height="80"><position x="10" y="10"/>'
                  '<connectionPointOut formalParameter=""/></leftPowerRail>'
                  '<coil localId="3" width="30" height="20"><position x="200" y="10"/><connectionPointIn>'
                  '%s</connectionPointIn><connectionPointOut/><variable>A</variable></coil>'
                  % "".join('<connection refLocalId="%d"/>' % i for i, _, _ in contacts))
            for i, y, name in contacts:
                el += ('<contact localId="%d" width="30" height="20"><position x="60" y="%d"/><connectionPointIn>'
                       '<connection refLocalId="1"/></connectionPointIn><connectionPointOut/><variable>%s</variable>'
                       '</contact>' % (i, y, name))
            return gm.plcopen_graph(ET.fromstring('<LD xmlns="http://www.plcopen.org/xml/tc6_0200">%s</LD>' % el), "LD")
        before = body((4, 10, "up"), (2, 50, "go"))
        for after, ghosts in ((body((4, 10, "up")), 1), (body((4, 10, "up"), (9, 50, "other")), 0)):
            m = rp.exact_marks(before, after)
            nodes = dict((x["id"], x) for x in before["nodes"])
            geo = rp.Geo()
            rp.po_ld_svg(after, m["new"], m["new_wires"], geo, [("removed", nodes["2"])])
            self.assertEqual(len(geo.ghosts), ghosts)
            layer = rp.layer_svg("po", geo, {}, {"2": [(1, "change")]})
            self.assertEqual(layer.count('class="ghost removed"'), ghosts)
            self.assertEqual(layer.count('data-item="1"'), ghosts)   # the ghost carries its element's number

    def test_cross_check(self):
        m = {"old": {"i2": "removed"}, "new": {}}
        ok = [{"kind": "change", "old": ["i2"], "new": []}]
        self.assertEqual(rp.cross_check(ok, m, {"old": {"i1", "i2"}, "new": {"i1"}}), [])
        lost = [{"kind": "change", "old": [], "new": []}]
        self.assertEqual(len(rp.cross_check(lost, m, {"old": {"i1", "i2"}, "new": {"i1"}})), 2)
        self.assertEqual(len(rp.cross_check(ok, m, {"old": {"i1"}, "new": {"i1"}})), 2)   # marked but not drawn

    def test_disagreement_is_said_on_the_rung_and_the_exit_code_stays(self):
        out = os.path.join(self.tmp, "d", "page.html")

        def run():
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return cli.main(["what-changed", MIXER1, MIXER2, "--html", out])
        rc_agree = run()
        real = rp.exact_marks

        def without_sentences(o, n, aliases=None):
            m = real(o, n, aliases)
            m["items"] = [dict(it, old=[], new=[]) for it in m["items"]]
            return m
        rp.exact_marks = without_sentences
        try:
            rc = run()
        finally:
            rp.exact_marks = real
        self.assertEqual(rc, rc_agree)
        self.assertNotEqual(rc, 0)
        with open(out, encoding="utf-8") as f:
            page = f.read()
        self.assertIn("The report and the drawing disagree here; read the rung text.", page)
        self.assertIn("Rung text before:", page)           # both sides are still shown
        self.assertIn('class="el removed"', page)
        self.assertRegex(page, r"<b>1</b>drawn rungs where the report and the drawing disagree")


FBD_SHEET = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<RSLogix5000Content SchemaRevision="1.0" '
             'SoftwareRevision="35.01" TargetName="P" TargetType="Program" ContainsContext="true"><Controller Use="Context" '
             'Name="C"><Programs Use="Context"><Program Use="Target" Name="P"><Routines><Routine Name="F" Type="FBD">'
             '<FBDContent SheetSize="Letter" SheetOrientation="Landscape">%s</FBDContent></Routine></Routines></Program>'
             '</Programs></Controller></RSLogix5000Content>\n')
ADD_SHEET = ('<Sheet Number="%d"><Block Type="ADD" ID="2" X="100" Y="100" Operand="ADD_1" VisiblePins="SourceA SourceB '
             'Dest"><InOutParameter Name="SourceA" Argument="X"/><InOutParameter Name="SourceB" Argument="Y"/></Block>'
             '<IRef ID="3" X="10" Y="100" Operand="K"/><ORef ID="4" X="300" Y="100" Operand="Q2"/>'
             '<Wire FromID="3" ToID="2" ToParam="SourceB"/><Wire FromID="2" FromParam="Dest" ToID="4"/></Sheet>')
PLAIN_SHEET = ('<Sheet Number="%d"><IRef ID="0" X="%d" Y="100" Operand="%s"/><ORef ID="1" X="300" Y="100" Operand="Q%d"/>'
               '<Wire FromID="0" ToID="1"/>%s</Sheet>')


class Round5(Base):
    """Round 5 of the review: networks with a part not read are compared as far as they are read (B2), a moved
    sheet whose block has named parameters (I2), same-kind swaps as an order, the pairing work limit."""

    def report(self, before, after, name="x.L5X"):
        a, b = os.path.join(self.tmp, "a", name), os.path.join(self.tmp, "b", name)
        for path, text in ((a, before), (b, after)):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        md, js, page = (os.path.join(self.tmp, x) for x in ("r.md", "r.json", "p.html"))
        run_report(a, b, "--md", md, "-o", js, "--html", page)
        with open(md, encoding="utf-8") as f, open(js, encoding="utf-8") as g, open(page, encoding="utf-8") as h:
            return f.read(), json.load(g), h.read()

    def sheet(self, operand, x=100, mystery='<Mystery ID="9" X="1" Y="1"/>'):
        return FBD_SHEET % (PLAIN_SHEET % (1, x, operand, 1, mystery))

    def test_a_network_with_a_part_not_read_is_compared_as_far_as_it_is_read(self):
        """B2 (since 3042cf7): a changed FBD sheet holding an element Rungstone does not read lost its element
        lines, questions and page card (its 'same text' test compared None with None)."""
        md, js, page = self.report(self.sheet("Start"), self.sheet("Stop"))
        self.assertIn("  - added input Stop", plain(md))
        self.assertIn("  - removed input Start", plain(md))
        self.assertIn("this sheet changed and Rungstone could not read all of it: review it in its own tool", md)
        cats = [q["category"] for q in js["questions"]]
        self.assertIn("interlock", cats)
        self.assertTrue(any("could not read all of it" in a["why"] for a in js["attention"]))
        self.assertIn("Changed rungs and networks (1)", re.sub(r"<[^>]+>", "", page))

    def test_a_change_in_the_part_not_read_is_said(self):
        md, js, page = self.report(self.sheet("Start"), self.sheet("Start", mystery='<Mystery ID="9" X="1" Y="1" '
                                                                                    'Mode="2"/>'))
        self.assertIn("could not read all of it", md)
        self.assertTrue(any("could not read all of it" in a["why"] for a in js["attention"]))
        md, js, page = self.report(self.sheet("Start"), self.sheet("Start", x=140))   # its place only
        self.assertNotIn("could not read all of it", md)

    def test_odd_numbers_and_names_do_not_stop_the_report(self):
        """Siblings of I2 (round 5): int() on a rung's or an ST line's Number, and an AOI parameter without a name,
        stopped the report with a traceback."""
        plain = ('<?xml version="1.0" encoding="UTF-8"?>\n<RSLogix5000Content SchemaRevision="1.0" '
                 'SoftwareRevision="35.01" TargetName="P" TargetType="Program" ContainsContext="true">'
                 '<Controller Use="Context" Name="C"><Programs Use="Context"><Program Use="Target" Name="P"><Routines>'
                 '<Routine Name="R" Type="RLL"><RLLContent><Rung Number="%s" Type="N"><Text><![CDATA[%s]]></Text>'
                 '</Rung></RLLContent></Routine><Routine Name="S" Type="ST"><STContent><Line Number="%s">'
                 '<![CDATA[%s]]></Line></STContent></Routine></Routines></Program></Programs></Controller>'
                 '</RSLogix5000Content>')
        md, js, page = self.report(plain % ("0", "XIC(A)OTE(B);", "0", "B := A;"),
                                   plain % ("x", "XIC(A)OTE(C);", "1e", "C := A;"))
        self.assertIn("XIC(A)OTE(C);", md)
        self.assertIn("C := A;", md)
        with open(os.path.join(ROOT, "fixtures", "plc", "declaration_changes", "v1", "Valve_Ctl_AOI.L5X"),
                  encoding="utf-8") as f:
            aoi = f.read()
        nameless = re.sub(r'<Parameter Name="[^"]*"', '<Parameter Name=""', aoi, count=1)
        self.assertNotEqual(aoi, nameless)
        md, js, page = self.report(aoi, nameless)
        self.assertIn("(unnamed 1)", md)

    def test_a_moved_sheet_with_named_block_parameters(self):
        """I2: moving an FBD sheet that holds a block with named parameters (SourceA) crashed instruction_text."""
        body = [ADD_SHEET % 1, PLAIN_SHEET % (2, 100, "A1", 1, ""), PLAIN_SHEET % (3, 100, "A3", 3, "")]
        moved = [PLAIN_SHEET % (1, 100, "A1", 1, ""), PLAIN_SHEET % (2, 100, "A3", 3, ""), ADD_SHEET % 3]
        md, js, page = self.report(FBD_SHEET % "".join(body), FBD_SHEET % "".join(moved))
        self.assertIn("moved from sheet 1 to sheet 3", md)
        self.assertEqual(gm.instruction_text({"kind": "block", "type": "ADD", "params": {"SourceA": "X", "SourceB": "Y"}}),
                         "ADD(X,Y)")

    def test_a_swap_of_one_kind_reads_as_an_order(self):
        import graph_diff as gd
        for a, b in (("XIC(A) MOV(1,X) MOV(2,X);", "XIC(A) MOV(2,X) MOV(1,X);"),
                     ("XIC(A) XIO(A) OTE(Y);", "XIO(A) XIC(A) OTE(Y);")):
            o, n = gm.rll_graph(a, 0), gm.rll_graph(b, 0)
            d = gd.diff_network(o, n)
            self.assertEqual(d["elements"]["changed"], [], a)
            self.assertTrue(d.get("run_order"), a)

    def test_the_pairing_of_identical_elements_stops_at_its_work_limit(self):
        body = " ".join(["[XIC(A) TRN(B,C),MOV(1,X) XIC(A)] OTE(X)"] * 60)
        o, n = gm.rll_graph(body + ";", 0), gm.rll_graph(body + " " + body + ";", 0)
        t = time.time()
        m = rp.exact_marks(o, n)
        self.assertLess(time.time() - t, 30)
        self.assertTrue(m.get("over_limit"))
        self.assertTrue(any("work limit (%d steps)" % rp.PAIRING_WORK_LIMIT in l for l in m["lines"]))
        self.assertTrue(any("cannot be told apart, so each is marked" in l for l in m["lines"]))
        small = rp.exact_marks(gm.rll_graph("XIC(A) XIC(A) OTE(X);", 0), gm.rll_graph("XIC(A) OTE(X);", 0))
        self.assertFalse(small.get("over_limit"))

    def test_long_rungs_are_paired_by_a_bounded_similarity(self):
        import graph_diff as gd
        a, b = "x" * 2000, "x" * 1999 + "y"
        self.assertGreaterEqual(gd.similarity(a, b), difflib.SequenceMatcher(a=a, b=b, autojunk=False).ratio())
        self.assertEqual(gd.similarity("abc", "abd"), difflib.SequenceMatcher(a="abc", b="abd").ratio())


class GitPages(Base):
    def test_two_commits_of_a_folder(self):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(repo, "exports"))
        git(repo, "init", "-q")
        shutil.copy(MIXER1, os.path.join(repo, "exports", "Mixer.L5X"))
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "v1")
        shutil.copy(MIXER2, os.path.join(repo, "exports", "Mixer.L5X"))
        git(repo, "commit", "-qam", "v2")
        with open(os.path.join(repo, "exports", "Mixer.L5X"), "a") as f:
            f.write("<!-- uncommitted edit -->\n")
        with open(os.path.join(repo, "untracked.txt"), "w") as f:
            f.write("x")
        hook = os.path.join(repo, ".git", "hooks", "post-checkout")
        marker = os.path.join(self.tmp, "hook-ran")
        with open(hook, "w") as f:
            f.write("#!/bin/sh\ntouch '%s'\n" % marker)
        os.chmod(hook, 0o755)
        status = git(repo, "status", "--porcelain")
        index = read_bytes(os.path.join(repo, ".git", "index"))
        head = git(repo, "rev-parse", "HEAD")
        out = os.path.join(self.tmp, "page.html")
        run_report("--git", "HEAD~1", "HEAD", "--repo", repo, "--path", "exports", "--html", out)
        with open(out, encoding="utf-8") as f:
            page = f.read()
        self.assertEqual(page.count('role="img"'), 2)
        self.assertIn("HEAD~1", page)
        self.assertEqual(git(repo, "status", "--porcelain"), status)
        self.assertEqual(read_bytes(os.path.join(repo, ".git", "index")), index)
        self.assertEqual(git(repo, "rev-parse", "HEAD"), head)
        self.assertFalse(os.path.exists(marker))
        self.assertFalse([x for x in os.listdir(repo) if x.startswith("rungstone")])

    def test_no_temporary_path_on_the_page(self):
        # a note about a file read from the revisions' temporary checkout (its encoding) names it by its path in
        # the repository, not by the temporary folder the user never typed
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(repo, "src"))
        git(repo, "init", "-q")
        body = b'FUNCTION_BLOCK FB_A\nVAR_INPUT x : INT; END_VAR\n// r\xe9glage\nBEGIN\n  x := x;\nEND_FUNCTION_BLOCK\n'
        with open(os.path.join(repo, "src", "FB_A.scl"), "wb") as f:
            f.write(body)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "v1")
        with open(os.path.join(repo, "src", "FB_A.scl"), "wb") as f:
            f.write(body.replace(b"x := x;", b"x := x + 1;"))
        git(repo, "commit", "-qam", "v2")
        out, md, js = (os.path.join(self.tmp, x) for x in ("p.html", "r.md", "r.json"))
        run_report("--git", "HEAD~1", "HEAD", "--repo", repo, "--html", out, "--md", md, "-o", js)
        for p in (out, md, js):
            with open(p, encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn("rungstone-change-", text, p)
            self.assertIn("src/FB_A.scl", text, p)
        with open(md, encoding="utf-8") as f:
            self.assertIn("src/FB_A.scl: encoding", f.read())

    def test_refused_outside_a_repository(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        with self.assertRaises(SystemExit) as cm:
            run_report("--git", "HEAD~1", "HEAD", "--repo", plain, "--html", os.path.join(self.tmp, "p.html"))
        self.assertIn("not inside a git repository", str(cm.exception.code))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "p.html")))

    def test_cli_flag(self):
        out = os.path.join(self.tmp, "cli", "page.html")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main(["what-changed", MIXER1, MIXER2, "--html", out, "-o", os.path.join(self.tmp, "cli", "r.md"),
                           "--exit-zero"])
        self.assertEqual(rc, 0)
        with open(out, encoding="utf-8") as f:
            self.assertIn("<svg", f.read())

    def test_git_guide_examples_work_as_written(self):
        """Every `what-changed --git` example of the git guide and the command-line page, run from the repository
        they describe."""
        lines = []
        for doc in ("exports-in-git.md", "no-ai-mode.md"):
            with open(os.path.join(ROOT, "docs", doc), encoding="utf-8") as f:
                lines += [l.strip() for l in f if l.strip().startswith("python3 -m rungstone what-changed --git")]
        self.assertGreaterEqual(len(lines), 4)
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(repo, "plc"))
        git(repo, "init", "-q")
        with open(os.path.join(repo, ".gitignore"), "w") as f:
            f.write(".rungstone/\n")   # as the guide says
        for tag, src in (("v1.4", MIXER1), ("v1.5", MIXER2)):
            shutil.copy(src, os.path.join(repo, "plc", "Mixer.L5X"))
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", tag)
            git(repo, "tag", tag)
        here = os.getcwd()
        os.chdir(repo)
        try:
            for line in lines:
                argv = shlex.split(line.split("#")[0])[3:]
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    rc = cli.main(argv + ["--exit-zero"])
                self.assertEqual(rc, 0, line)
                for i, a in enumerate(argv):
                    if a in ("--html", "-o"):
                        self.assertTrue(os.path.isfile(argv[i + 1]), line)
        finally:
            os.chdir(here)
        # the reports' folder is ignored as the guide says, so the reviews leave the working tree clean
        self.assertEqual(git(repo, "status", "--porcelain").strip(), b"")



PO_FBD = ('<?xml version="1.0" encoding="utf-8"?>\n<project xmlns="http://www.plcopen.org/xml/tc6_0200">'
          '<fileHeader companyName="" productName="t" productVersion="1" creationDateTime="2026-12-20T00:00:00"/>'
          '<contentHeader name="t"><coordinateInfo><fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld>'
          '<sfc><scaling x="1" y="1"/></sfc></coordinateInfo></contentHeader><types><dataTypes/><pous>'
          '<pou name="F" pouType="program"><interface><localVars>'
          '<variable name="A"><type><BOOL/></type></variable><variable name="B"><type><BOOL/></type></variable>'
          '<variable name="Q"><type><BOOL/></type></variable></localVars></interface><body><FBD>'
          '<inVariable localId="1" height="20" width="30"><position x="10" y="10"/>'
          '<connectionPointOut><relPosition x="30" y="10"/></connectionPointOut><expression>A</expression></inVariable>'
          '<inVariable localId="2" height="20" width="30"><position x="10" y="50"/>'
          '<connectionPointOut><relPosition x="30" y="10"/></connectionPointOut><expression>B</expression></inVariable>'
          '<block localId="3" typeName="AND" height="60" width="50"><position x="100" y="10"/>'
          '<inputVariables><variable %s><connectionPointIn><relPosition x="0" y="10"/>'
          '<connection refLocalId="1"/></connectionPointIn></variable>'
          '<variable formalParameter="IN2"><connectionPointIn><relPosition x="0" y="50"/>'
          '<connection refLocalId="%s"/></connectionPointIn></variable></inputVariables><inOutVariables/>'
          '<outputVariables><variable %s><connectionPointOut><relPosition x="50" y="10"/>'
          '</connectionPointOut></variable></outputVariables></block>'
          '<outVariable localId="4" height="20" width="30"><position x="200" y="10"/><connectionPointIn>'
          '<relPosition x="0" y="10"/><connection refLocalId="3" %s/></connectionPointIn><expression>Q</expression>'
          '</outVariable></FBD></body></pou></pous></types><instances><configurations/></instances></project>\n')


class Round7(Base):
    """Round 7 of the review: a PLCopen pin without formalParameter (X1), and a page that cannot take the text
    report down."""

    def files(self):
        a, b = os.path.join(self.tmp, "a", "x.xml"), os.path.join(self.tmp, "b", "x.xml")
        for path, text in ((a, PO_FBD % ('formalParameter="IN1"', "2", 'formalParameter="OUT"',
                                         'formalParameter="OUT"')),
                           (b, PO_FBD % ("", "1", "", ""))):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        return a, b

    def what_changed(self, *extra):
        a, b = self.files()
        md, page = os.path.join(self.tmp, "o", "r.md"), os.path.join(self.tmp, "o", "p.html")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = cli.main(["what-changed", a, b, "-o", md, "--html", page] + list(extra))
        return rc, md, page, err.getvalue()

    def test_a_pin_without_formal_parameter(self):
        """X1 (since 13599cd): wires holding a pin name of None were sorted with named ones; the report (as on
        main) and the page raised TypeError."""
        rc, md, page, err = self.what_changed()
        self.assertEqual(rc, 1, err)
        self.assertNotIn("internal error", err)
        with open(md, encoding="utf-8") as f:
            self.assertIn("wire removed: input A.out -> block AND.IN1", plain(f.read()))
        self.assertTrue(os.path.isfile(page))

    def test_an_interface_variable_without_a_name(self):
        """Also on main: a PLCopen interface variable with no name stopped review_change and dependency_map."""
        a, b = self.files()
        with open(b, encoding="utf-8") as f:
            text = f.read()
        with open(b, "w", encoding="utf-8") as f:
            f.write(text.replace('<variable name="B">', '<variable name="">'))
        md = os.path.join(self.tmp, "n", "r.md")
        run_report(a, b, "--md", md, "--html", os.path.join(self.tmp, "n", "p.html"))
        with open(md, encoding="utf-8") as f:
            self.assertIn("(unnamed 1)", f.read())

    def test_the_page_cannot_take_the_text_report_down(self):
        real = rp.page

        def broken(*args, **kw):
            raise RuntimeError("forced for the test")
        rp.page = broken
        try:
            rc, md, page, err = self.what_changed()
        finally:
            rp.page = real
        self.assertEqual(rc, 5)
        self.assertIn("the page could not be built (RuntimeError: forced for the test)", err)
        self.assertFalse(os.path.exists(page))
        with open(md, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("## Review questions", text)
        self.assertIn("wire removed: input A.out -> block AND.IN1", plain(text))
        a, b = self.files()    # the script itself: JSON and Markdown written in full, exit 5
        js, md2 = os.path.join(self.tmp, "s", "r.json"), os.path.join(self.tmp, "s", "r.md")
        rp.page = broken
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rv = cr.main([a, b, "-o", js, "--md", md2, "--html", os.path.join(self.tmp, "s", "p.html")])
        finally:
            rp.page = real
        self.assertEqual(rv, 5)
        with open(js, encoding="utf-8") as f:
            self.assertIn("could not be built", json.load(f)["page"]["error"])
        self.assertTrue(os.path.isfile(md2))


def old_split_args(s):
    """graph_model.split_args as it was before operand spans were added (the reference for the refactor)."""
    out, depth, cur, quote = [], 0, "", False
    for ch in s:
        if ch == "'" or ch == '"':
            quote = not quote
        if not quote and ch in "([":
            depth += 1
        elif not quote and ch in ")]":
            depth -= 1
        if ch == "," and depth == 0 and not quote:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip() or out:
        out.append(cur.strip())
    return out


class ShownText(html.parser.HTMLParser):
    """The text a browser shows for a piece of markup: every text node (CSS-generated labels are not in it)."""
    def __init__(self):
        html.parser.HTMLParser.__init__(self, convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def shown(markup):
    p = ShownText()
    p.feed(markup)
    p.close()
    return "".join(p.parts)


def no_ws(s):
    return re.sub(r"\s+", "", s)


def generated_rungs():
    """Rungs written to stress the layout: nesting to the limit, empty legs, keyword branches, odd spacing, long
    rungs, operands holding brackets, commas, quotes and markup."""
    out = ["XIC(a)OTE(b);", ";", "", "   ", "XIC(a) ;", "XIC(a)OTE(b);;", "\tXIC(a)\n\tOTE(b)\n;\n",
           "[,]OTE(a);", "[XIC(a),,XIC(b),]OTE(c);", "[ , XIC(a) , ]", "[XIC(a)[,[,]]]OTE(b);",
           "BST XIC(a) NXB XIC(b) BND OTE(c);", "bst xic(a) nxb bnd ote(c);",
           "BST XIC(a) NXB BST XIC(b) NXB XIC(c) BND BND OTE(d);", "XIC(a) BST NXB XIO(b) BND OTE(c);",
           "AFI NOP TND OTE(x);", "xic(a)ote(B);",
           "CPT(x, a + 1.5e+3 * (b - -2) / c[i + 1]);", "CPT(x,\n   a +\n   b);", "MOV(16#FF,b)MOV(2#0101_1010,c);",
           "COP(Arr[0,1],Dst[2],10)OTE(Out.0);", "MSG(Msg_1)JSR(Sub,2,In_1,Out_1)FOR(R,i,0,10,1);",
           "STOD(Text,'a,b[c](d)')OTE(x);", 'CONCAT("x ]","[ y",z);', "MOV(Local:1:I.Data.3,Tag.Member[2].Bit);",
           "XIC(%s)OTE(%s);" % (HOSTILE, HOSTILE.replace('"', "'")), "XIC(Größe)OTE(出力);",
           "XIC(EquipmentPhaseTest.BCMD_Start)OTU(EquipmentPhaseTest.BCMD_Start)PCMD(EquipmentPhase,Start,Result);"]
    for depth in (1, 2, 5, 20, gm.RLL_MAX_NESTING, gm.RLL_MAX_NESTING + 1):
        t = "XIC(a)"
        for k in range(depth):
            t = "[XIC(l%d)%s ,XIO(r%d) ]" % (k, t, k)
        out.append(t + "OTE(y);")
    for depth in (1, 3, 20):
        t = "XIC(a)"
        for k in range(depth):
            t = "BST XIC(l%d) %s NXB XIO(r%d) BND" % (k, t, k)
        out.append(t + " OTE(y);")
    out.append("XIC(a)" * 3000 + "OTE(y);")
    out.append("[" + ",".join("XIC(c%d)MOV(%d,d%d)" % (k, k, k) for k in range(500)) + "]OTE(y);")
    return out


class RungTextLayout(unittest.TestCase):
    """The rung text under each rung, laid out by its branches: every character of the export, in order."""

    def test_scan_spans_hold_every_token(self):
        for text in generated_rungs():
            try:
                scan = gm.rll_scan(text, keep_case=True)
            except ValueError:
                continue
            self.assertEqual([t for t, _, _ in scan], gm.rll_tokens(text, keep_case=True))
            rest, at = [], 0
            for tok, a, b in scan:
                rest.append(text[at:a])
                at = b
                if tok[0] == "ins" and "(" in text[a:b]:
                    inner = text[a:b][text[a:b].index("(") + 1:-1]
                    self.assertEqual(gm.split_args(inner), tok[2])
            rest.append(text[at:])
            self.assertEqual(no_ws("".join(rest)).strip(";"), "", text)

    def test_split_args_is_unchanged(self):
        import random
        rnd = random.Random(7)
        alphabet = "ab1 ,()[]'\"\t.#-+"
        for _ in range(3000):
            s = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 24)))
            self.assertEqual(gm.split_args(s), old_split_args(s), repr(s))

    def test_every_generated_rung_reads_back_exactly(self):
        laid = 0
        for text in generated_rungs():
            markup, why = rp.rung_text_html(text)
            try:
                tree = rp.rll_tree(text)
            except ValueError:
                self.assertIsNone(markup, text[:80])
                self.assertIn("not read as a rung structure", why)
                continue
            if gm.rll_depth(text) > rp.RT_MAX_DEPTH:   # read, but too deep to indent readably: one line
                self.assertIsNone(markup, text[:80])
                self.assertIn("nested more than %d deep" % rp.RT_MAX_DEPTH, why)
                continue
            self.assertIsNotNone(markup, (text[:80], why))
            laid += 1
            # the numbers after names that are not plain ASCII are marks (page_text.py), not text
            self.assertEqual(no_ws(re.sub("\u27e6#[0-9]+\u27e7", "", shown(markup))), no_ws(text), text[:80])
            # one instruction span per instruction, one leg line per leg, one bracket line per bracket
            ins, legs, branches = [0], [0], [0]

            def walk(items):
                for it in items:
                    if it[0] == "ins":
                        ins[0] += 1
                    else:
                        branches[0] += 1
                        legs[0] += len(it[1])
                        for leg in it[1]:
                            walk(leg)
            walk(tree)
            self.assertEqual(markup.count('<span class="ins '), ins[0])
            self.assertEqual(len(re.findall(r'<div class="ln leg', markup)), legs[0])
            self.assertEqual(len(re.findall(r'<div class="ln bk"', markup)), 2 * branches[0])
            self.assertEqual(markup.count('<div class="br">'), branches[0])
        self.assertGreater(laid, 35)

    def test_layout_follows_the_structure(self):
        markup, _ = rp.rung_text_html("XIC(a)[XIO(b) ,XIC(c)[OTE(x),]]OTE(d);")
        lines = re.findall(r'<div class="(ln[^"]*)"(?: data-leg="(\d+)")?>(.*?)</div>', markup)
        got = [(cls, leg, re.sub(r"<[^>]+>", "", body)) for cls, leg, body in lines]
        self.assertEqual(got, [("ln", "", "XIC(a)"), ("ln bk", "", "["), ("ln leg", "1", "XIO(b)"),
                               ("ln leg", "2", ", XIC(c)"), ("ln bk", "", "["), ("ln leg", "1", "OTE(x)"),
                               ("ln leg empty", "2", ","), ("ln bk", "", "]"), ("ln bk", "", "]"),
                               ("ln", "", "OTE(d) ;")])
        # nesting depth is the nesting of the branch blocks
        self.assertIn('<div class="br"><div class="ln leg" data-leg="1">', markup)
        self.assertEqual(markup.count('<div class="br">'), 2)
        kw, _ = rp.rung_text_html("BST XIC(a) NXB XIC(b) BND OTE(c);")
        self.assertEqual([re.sub(r"<[^>]+>", "", b) for b in re.findall(r'<div class="ln[^"]*"[^>]*>(.*?)</div>', kw)],
                         ["BST", "XIC(a)", "NXB XIC(b)", "BND", "OTE(c) ;"])

    def test_names_coloured_by_what_they_do(self):
        markup, _ = rp.rung_text_html("XIC(a)EQU(b,1)NOP JSR(S)MOV(1,c)OTE(d)MSG(m)PCMD(p,Start,r)FSC(c,0,x);")
        self.assertEqual(re.findall(r'<span class="ins k-(\w+)"[^>]*><span class="nm">(\w+)<', markup),
                         [("test", "XIC"), ("test", "EQU"), ("flow", "NOP"), ("flow", "JSR"), ("write", "MOV"),
                          ("write", "OTE"), ("write", "MSG"), ("other", "PCMD"), ("other", "FSC")])
        # SQRT is SQR's other spelling; ONS, OSR and OSF test the rung and write their storage bit: shown as
        # writes, so the write is not hidden (the legend says so)
        for mn in ("SQR", "SQRT", "ONS", "OSR", "OSF", "GSV", "CTUD"):
            self.assertEqual(rp.ins_kind(mn), "write", mn)
        self.assertIn("ONS, OSR and OSF", dict(rp.RT_KIND_TEXT)["write"])
        self.assertIn('<span class="k">1</span>', markup)
        self.assertIn('<span class="k">&#x27;x&#x27;</span>', rp.rung_text_html("STOD(a,'x');")[0])

    def test_repeated_member_prefix_is_dimmed_never_shortened(self):
        three = "XIC(T.a)XIC(T.b)OTE(T.c);"
        markup, _ = rp.rung_text_html(three, dim=rp.rung_prefixes(three))
        self.assertEqual(markup.count('<span class="dim">T.</span>'), 3)
        self.assertEqual(no_ws(shown(markup)), no_ws(three))
        self.assertEqual(rp.rung_prefixes("XIC(T.a)OTE(T.b);"), set())
        self.assertEqual(rp.rung_prefixes("XIC(T.a)OTE(T.b);", "XIC(T.c);"), {"T."})

    def test_only_layout_whitespace_is_replaced(self):
        """A character between instructions that the layout would show as a plain space (a no-break space, a line
        separator) makes the rung fall back to its one line; inside an operand it is written as its code."""
        for ch in (" ", " ", " ", "　", "\x0b", "\x0c", "\x85"):
            for text in ("XIC(a)%sOTE(b);" % ch, "%sXIC(a)OTE(b);" % ch, "XIC(a)OTE(b);%s" % ch,
                         "[XIC(a)%s,XIC(b)]OTE(c);" % ch):
                markup, why = rp.rung_text_html(text)
                self.assertIsNone(markup, repr(text))
                self.assertIn("U+%04X between instructions" % ord(ch), why)
        markup, why = rp.rung_text_html("XIC(a b) \t\r\n OTE(c) ;")
        self.assertIsNone(why)
        self.assertIn("a\u27e6U+00A0\u27e7b", markup)
        # the build-time rule counts only ASCII space, tab, CR and LF as layout whitespace
        self.assertEqual(rp.NO_WS.sub("", "a \t\r\n b"), "a b")

    def test_deep_nesting_is_one_line(self):
        def nest(k):
            t = "XIC(a)"
            for i in range(k):
                t = "[%s ,XIO(r%d) ]" % (t, i)
            return t + "OTE(y);"
        self.assertIsNotNone(rp.rung_text_html(nest(rp.RT_MAX_DEPTH))[0])
        markup, why = rp.rung_text_html(nest(rp.RT_MAX_DEPTH + 1))
        self.assertIsNone(markup)
        self.assertIn("too deep to indent readably", why)
        self.assertNotIn("not read", why)

    def test_dimmed_prefix_is_readable(self):
        def lum(h):
            c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

        def ratio(a, b):
            x, y = sorted((lum(a), lum(b)))
            return (y + 0.05) / (x + 0.05)
        for cls in (r"\.rt \.dim", r"\.rt \.k", r"\.rt \.ln\.leg::before", r"\.rt \.ln\.empty::after"):
            colour = re.search(cls + r"\{[^}]*?color:(#[0-9a-f]{6})", rp.CSS).group(1)
            # page and panel backgrounds, and the tints an instruction or operand can sit on
            for bg in ("#ffffff", "#f6f8fa", "#fff8c5", "#ffebe9", "#dafbe1", "#fbefff",
                       re.search(r"\.rt \.od\{background:(#[0-9a-f]{6})", rp.CSS).group(1)):
                if cls.endswith("::after") or cls.endswith("::before"):
                    if bg not in ("#ffffff", "#f6f8fa"):
                        continue
                self.assertGreaterEqual(ratio(colour, bg), 4.5, (cls, colour, bg))

    def test_fallback_when_the_text_does_not_read_back(self):
        real = rp.rung_lines

        def dropping(text):
            lines = real(text)
            lines[-1]["segs"] = lines[-1]["segs"][:-1]   # a layout that loses a piece
            return lines
        rp.rung_lines = dropping
        try:
            markup, why = rp.rung_text_html("XIC(a)OTE(b);")
        finally:
            rp.rung_lines = real
        self.assertIsNone(markup)
        self.assertIn("did not read back exactly", why)
        markup, why = rp.rung_text_html("XIC(a)FOO OTE(b);")
        self.assertIsNone(markup)
        self.assertIn("FOO without operands", why)

    def test_marks_follow_the_drawing(self):
        o = gm.rll_graph("TON(T1,500,0)XIC(Jog)OTE(y);", 0)
        n = gm.rll_graph("TON(T1,1000,0)OTE(y);", 0)
        m = rp.exact_marks(o, n)
        self.assertEqual(m["lines"], ["removed XIC(Jog)", "changed TON(T1,500,0) -> TON(T1,1000,0)"])
        d = rp.operand_diffs(o, n, m)
        self.assertEqual(d, {"old": {"i1": {1}}, "new": {"i1": {1}}})   # the preset, as the sentence says
        before, _ = rp.rung_text_html(o["text"], m["old"], {"i2": [(1, "change")]}, d["old"])
        self.assertIn('<span class="ins k-write st-changed" data-id="i1"><span class="nm">TON</span>(T1,'
                      '<span class="od"><span class="k">500</span></span>,<span class="k">0</span>)</span>', before)
        # an operand change the comparison reports as removed and added marks the instructions, not operands
        o2, n2 = gm.rll_graph("MOV(5,b)OTE(y);", 0), gm.rll_graph("MOV(6,b)OTE(y);", 0)
        self.assertEqual(rp.operand_diffs(o2, n2, rp.exact_marks(o2, n2)), {"old": {}, "new": {}})
        self.assertIn('<span class="ins k-test st-removed" data-id="i2"><span class="nm">XIC</span>(Jog)</span>'
                      '<span class="tn change" data-n="1"></span>', before)
        self.assertTrue(rp.ids_line_up(o, o["text"]))
        self.assertFalse(rp.ids_line_up(n, o["text"]))


class RungTextOnThePage(Base):
    two = Pages.two

    def rung_text_cards(self, page):
        body = page.split('<h2 id="full">', 1)[0]
        return [c for c in cards_of(page) if '<div class="rtext">' in c["html"]], body

    def test_each_rung_text_once(self):
        page = self.two([("XIC(a)OTE(y);", None), ("XIC(b)OTE(z);", None)],
                        [("XIC(a)XIO(q)OTE(y);", None), ("XIC(b) OTE(z);", None)])
        cards, body = self.rung_text_cards(page)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["html"].count('<div class="rtext">'), 1)
        self.assertEqual(cards[0]["html"].count('<div class="rt">'), 2)
        # the exact one-line text once, collapsed; the routine's text change links to the card instead of
        # printing rung 0 again; rung 1 (a spacing change, no card) is printed there
        self.assertEqual(body.count("XIC(a)XIO(q)OTE(y);"), 1)
        self.assertEqual(body.count("<div>Rung text after: <code>XIC(a)XIO(q)OTE(y);</code></div>"), 1)
        self.assertRegex(body, r'<details class="raw"><summary>[^<]*</summary><div class="mono"><div>Rung text before')
        self.assertEqual(len(re.findall(r'<a class="shown" href="#n\d+">rung 0 (before|after)', body)), 2)
        self.assertIn("XIC(b) OTE(z);", body)
        self.assertEqual(page.count('class="rt rtlegend"'), 1)

    def test_page_marks_equal_the_drawing_marks(self):
        seen = 0
        for before, after in ((MIXER1, MIXER2), (None, None)):
            if before:
                page = self.page(before, after)
            else:
                page = self.two([("[XIC(a) ,XIC(b) ]TON(T1,500,0)XIC(c)OTE(y);", None)],
                                [("[XIC(a) ,XIC(b) ,XIO(d) ]TON(T1,900,0)OTE(y)OTE(z);", None)])
            for c in [c for c in cards_of(page) if '<div class="rtext">' in c["html"]]:
                for side in ("Before", "After"):
                    k = c["html"].find('<div class="lab">%s:' % side)
                    nxt = c["html"].find('<div class="lab">', k + 10)
                    chunk = c["html"][k:nxt]
                    drawn = dict((i, st) for st, i in re.findall(r'<g class="el (\w+)" data-mnemonic="[^"]*" data-id="(\w+)"',
                                                                 chunk))
                    badges = set((i, int(n)) for n, i in re.findall(
                        r'<g class="badge (?:change|attention)" data-item="(\d+)" data-for="(\w+)"', chunk))
                    rt = c["html"].split('<div class="rsides">', 1)[1].split('<div class="lab">%s</div>' % side, 1)[1]
                    rt = rt.split('<div class="rside">', 1)[0]
                    marked = dict((i, st) for st, i in re.findall(r'<span class="ins k-\w+ st-(\w+)" data-id="(\w+)"', rt))
                    nums = set()
                    for i, tail in re.findall(r'<span class="ins [^"]*" data-id="(\w+)">(.*?)(?=<span class="ins |</div>)', rt):
                        nums |= set((i, int(n)) for n in re.findall(r'<span class="tn \w+" data-n="(\d+)">', tail))
                    self.assertEqual(marked, drawn, (side, c["html"][:200]))
                    self.assertEqual(nums, badges, (side, c["html"][:200]))
                    seen += len(marked) + len(nums)
        self.assertGreater(seen, 8)

    def test_a_layout_bug_costs_one_rung_not_the_page(self):
        """Any exception in the layout (not only ValueError) leaves that rung as its one line with a note; the
        page and the report are still built."""
        real = rp.rung_text_html

        def broken(text, *a, **kw):
            if "XIO(q)" in (text or ""):
                raise RuntimeError("forced for the test")
            return real(text, *a, **kw)
        rp.rung_text_html = broken
        try:
            page = self.two([("XIC(a)OTE(y);", None)], [("XIC(a)XIO(q)OTE(y);", None)])
        finally:
            rp.rung_text_html = real
        cards, _ = self.rung_text_cards(page)
        self.assertEqual(len(cards), 1)
        self.assertIn('<div class="fallback">Shown as one line: the page could not lay this rung out (RuntimeError: '
                      'forced for the test)', cards[0]["html"])
        self.assertIn('<div class="rt plain"><code>XIC(a)XIO(q)OTE(y);</code></div>', cards[0]["html"])
        self.assertIn('<div class="lab">Before</div><div class="rt">', cards[0]["html"])   # the other side laid out
        for name in ("operand_diffs", "ids_line_up"):
            shutil.rmtree(os.path.join(self.tmp, "b"))
            shutil.rmtree(os.path.join(self.tmp, "a"))
            keep = getattr(rp, name)
            setattr(rp, name, lambda *a, **kw: 1 / 0)
            try:
                page = self.two([("XIC(a)OTE(y);", None)], [("XIC(a)XIO(q)OTE(y);", None)])
            finally:
                setattr(rp, name, keep)
            self.assertIn("the page could not lay this rung out (ZeroDivisionError", page, name)

    def test_a_rung_with_no_text_says_so(self):
        page = self.two([("XIC(a)OTE(y);", None)], [("", None)])
        cards, _ = self.rung_text_cards(page)
        self.assertEqual(len(cards), 1)
        self.assertIn('<div class="none">This rung has no text in this export.</div>', cards[0]["html"])
        self.assertNotIn("Not in this version", cards[0]["html"].split('<div class="rtext">', 1)[1])

    def test_unreadable_rung_is_one_line_with_a_note(self):
        page = self.two([("XIC(a)OTE(y);", None)], [("XIC(a)FOO OTE(y);", None)])
        cards, body = self.rung_text_cards(page)
        self.assertEqual(len(cards), 1)
        self.assertIn('<div class="fallback">Shown as one line: the rung text was not read as a rung structure (FOO '
                      'without operands', cards[0]["html"])
        self.assertIn('<div class="rt plain"><code>XIC(a)FOO OTE(y);</code></div>', cards[0]["html"])
        self.assertIn('<div class="lab">Before</div><div class="rt">', cards[0]["html"])

    def test_no_legend_without_rung_text(self):
        page = self.page(BEFORE, AFTER).split("</style>", 1)[1]
        self.assertEqual(page.count("rtlegend"), page.count('class="rt rtlegend"'))
        self.assertLessEqual(page.count('class="rt rtlegend"'), 1)
        self.assertEqual(page.count('class="rt rtlegend"'), 1 if '<div class="rtext">' in page else 0)

    def test_markdown_is_the_same_with_the_page(self):
        for side, rungs in (("b", [("XIC(a)OTE(y);", None)]), ("a", [("[XIC(a) ,XIO(b) ]OTE(y);", None)])):
            os.makedirs(os.path.join(self.tmp, side))
            with open(os.path.join(self.tmp, side, "Cell.L5X"), "w", encoding="utf-8") as f:
                f.write(rll_l5x(rungs))
        b, a = os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a")
        run_report(b, a, "--md", os.path.join(self.tmp, "one.md"))
        run_report(b, a, "--md", os.path.join(self.tmp, "two.md"), "--html", os.path.join(self.tmp, "p.html"))
        self.assertEqual(read_bytes(os.path.join(self.tmp, "one.md")), read_bytes(os.path.join(self.tmp, "two.md")))


if __name__ == "__main__":
    unittest.main()
