"""rung_page.py and `rungstone what-changed --html`: the visual before-and-after page.

python3 -m unittest discover -s tests -p 'test_rung_page.py'
"""
import contextlib
import hashlib
import html.parser
import io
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
                "i", "a", "ul", "ol", "li", "table", "tr", "th", "td", "pre", "code", "svg", "rect", "path", "text", "g"}
ALLOWED_ATTRS = {"charset", "http-equiv", "content", "name", "lang", "class", "id", "href", "style", "xmlns", "width",
                 "height", "viewbox", "role", "x", "y", "rx", "d", "fill", "stroke", "stroke-width", "stroke-dasharray",
                 "font-family", "font-size", "font-weight", "text-anchor", "data-mnemonic"}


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
        self.assertEqual(rp.box_rows("XYZ", ["a"]), [("", "a")])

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


class Pages(Base):
    def test_l5x_rung_drawn_before_and_after_with_marks(self):
        page = self.page(MIXER1, MIXER2)
        a = audit(page)
        self.assertEqual(a.bad, [])
        self.assertIn("Rung 0", page)
        self.assertEqual(page.count("<svg"), 2)          # the one changed rung, before and after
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
        self.assertGreaterEqual(page.count("<svg"), 2)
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
        self.assertEqual(page.count("<svg"), 2)
        self.assertIn("HEAD~1", page)
        self.assertEqual(git(repo, "status", "--porcelain"), status)
        self.assertEqual(read_bytes(os.path.join(repo, ".git", "index")), index)
        self.assertEqual(git(repo, "rev-parse", "HEAD"), head)
        self.assertFalse(os.path.exists(marker))
        self.assertFalse([x for x in os.listdir(repo) if x.startswith("rungstone")])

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


if __name__ == "__main__":
    unittest.main()
