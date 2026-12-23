"""Withheld safety data types (test_safety_type_definitions.py) and the Markdown helper (_shared/mdtext.py)
together: the definition of a data type excluded as safety-related is withheld from every output even when its
member names and descriptions hold text the helper escapes (markup, a backslash, a backtick, an invisible
character), and the member places that say what changed are shown as code.

The fixtures are a copy of fixtures/plc/safety_types/v1 and v2 with QZ text written into the withheld definitions:
a member name and descriptions holding markup. No escaped form written by the helper or the page (a doubled
backslash, \\u200b, a table cell's \\|, an HTML entity, a percent-encoded link, a JSON string) changes the letters
"Qz", so "Qz" in an output is a leak in whatever form it was written. The same text with "Qy" is written into the
controller description, which is shown: it proves that the text reaches the outputs and how it is written there."""
import os
import re
import shutil
import sys
import tempfile
import unittest
from xml.sax.saxutils import escape as xml_escape

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_tag_data import ROOT, SCRIPTS, cli, cli_json  # noqa: E402
from test_safety_type_definitions import V1, V2, plc_files, run  # noqa: E402

PAYLOAD = "%sWin | <b>%sTrip</b> & \\ `%sTick` *%sStar* [%sLink](x) ​%sEnd %s"
PLACE_RE = re.compile(r"\b(?:Member|Value)\[[0-9]+\]")


def payload(tag, suffix):
    return PAYLOAD % ((tag,) * 6 + (suffix,))


def variant(src, dst):
    """A copy of the fixture folder SRC in DST with QZ text in the withheld definitions and QY text in the
    controller description of the L5X export (XML-escaped where the file is XML text outside CDATA)."""
    os.mkdir(dst)
    for path in plc_files(src):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        esc = xml_escape if path.endswith(".xml") else (lambda s: s)
        for suffix in ("Kd", "Ke"):
            text = text.replace("Window before a trip " + suffix, esc(payload("Qz", suffix)))
        text = text.replace('"Trip_Limit_Kx"', '"QzTrip_Limit_Kx"')
        text = text.replace("Press cell - written for Rungstone's safety data type tests", payload("Qy", "Kc"))
        with open(os.path.join(dst, os.path.basename(path)), "w", encoding="utf-8") as f:
            f.write(text)
    return dst


def code_ranges(md):
    """The (start, end) offsets of MD that Markdown shows as code: inline code spans (a run of backticks closed
    by the next run of the same length on the line) and the lines of fenced code blocks."""
    out, pos, fence = [], 0, None
    for line in md.split("\n"):
        m = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence is not None:
            out.append((pos, pos + len(line)))
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):]:
                fence = None
        elif m:
            fence = m.group(1)
            out.append((pos, pos + len(line)))
        else:
            runs = [(r.start(), r.end()) for r in re.finditer(r"`+", line)]
            k = 0
            while k < len(runs):
                a, b = runs[k]
                close = [j for j in range(k + 1, len(runs)) if runs[j][1] - runs[j][0] == b - a]
                if close:
                    out.append((pos + b, pos + runs[close[0]][0]))
                    k = close[0] + 1
                else:
                    k += 1
        pos += len(line) + 1
    return out


def in_code(md, start, end):
    return any(a <= start and end <= b for a, b in code_ranges(md))


class WithheldTypesThroughTheHelper(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.v1 = variant(V1, os.path.join(cls.d, "v1"))
        cls.v2 = variant(V2, os.path.join(cls.d, "v2"))
        cls.md, cls.out = {}, {}
        for cmd in ("diff", "review", "what-changed", "changelog-draft"):
            rc, text = cli(cmd, cls.v1, cls.v2)
            cls.md[cmd] = text
            cls.out[cmd] = text
            cls.out[cmd + " --json"] = cli(cmd, cls.v1, cls.v2, "--json")[1]
        page = os.path.join(cls.d, "page.html")
        cli("what-changed", cls.v1, cls.v2, "--html", page)
        with open(page, encoding="utf-8") as f:
            cls.out["page"] = f.read()
        for side in (cls.v1, cls.v2):
            files = plc_files(side)
            for cmd in ("parse", "check", "lockin", "motion"):
                cls.md["%s %s" % (cmd, side)] = cls.out["%s %s" % (cmd, side)] = cli(cmd, *files)[1]
                cls.out["%s %s --json" % (cmd, side)] = cli(cmd, *(files + ["--json"]))[1]
            cls.md["deps " + side] = cls.out["deps " + side] = cli("deps", "--plc", *files)[1]
            for f in files:   # the git textconv view: TwinCAT files and PLCopen exports
                if f.endswith((".TcDUT", ".xml")):
                    cls.out["text view " + f] = run(os.path.join(SCRIPTS, "plc_text.py"), f)[1]
            mig = os.path.join(cls.d, "mig" + os.path.basename(side))
            cls.out["migrate " + side] = cli("migrate", os.path.join(side, "Filler_PLCopen.xml"), "--out", mig)[1]
            for base, _dirs, names in os.walk(mig):
                for n in names:
                    with open(os.path.join(base, n), encoding="utf-8", errors="replace") as f:
                        cls.out["migrate %s %s" % (side, n)] = f.read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d)

    def test_the_text_reaches_the_outputs(self):
        # the shown copy (the controller description) is in the parse report, in the helper's escaped form
        md = self.md["parse %s" % self.v2]
        shown = "``QyWin | <b>QyTrip</b> & \\\\ `QyTick` *QyStar* [QyLink](x) \\u200bQyEnd Kc`` (escaped)"
        self.assertIn(shown, md)
        self.assertTrue(in_code(md, md.index("QyWin"), md.index("QyEnd")))
        # the withheld types are still found and changed, by place
        rc, res = cli_json("diff", self.v1, self.v2)
        self.assertEqual(rc, 1)
        s = dict((x["name"], x["change"]) for x in res["safety"])
        for name in ("EStop_Data", "ST_EStopChain", "LightCurtain_Cfg", "GuardDoor_Set"):
            self.assertIn("1 member place(s) differ: `Member[1]`", s[name])

    def test_no_withheld_text_in_any_form(self):
        self.assertGreater(len(self.out), 30)
        leaks = sorted((k, m.start(), text[max(0, m.start() - 30):m.end() + 30])
                       for k, text in self.out.items() for m in re.finditer("Qz", text.replace(self.d, "<tmp>")))
        self.assertEqual(leaks, [])

    def test_places_are_code(self):
        found = 0
        for k, md in self.md.items():
            for m in PLACE_RE.finditer(md):
                found += 1
                self.assertTrue(in_code(md, m.start(), m.end()), (k, md[max(0, m.start() - 80):m.end() + 20]))
        self.assertGreater(found, 20)
        for cmd in ("diff", "review", "what-changed"):
            self.assertRegex(self.md[cmd], PLACE_RE, cmd)


class CodeRanges(unittest.TestCase):
    """The code-span reading the tests above rely on."""

    def test_spans(self):
        md = "a `b` c ``d ` e`` f `g"
        got = [md[a:b] for a, b in code_ranges(md)]
        self.assertEqual(got, ["b", "d ` e"])

    def test_fence(self):
        md = "x\n```diff\n- Member[1]\n```\ny Member[2]"
        self.assertTrue(in_code(md, md.index("Member[1]"), md.index("Member[1]") + 9))
        self.assertFalse(in_code(md, md.index("Member[2]"), md.index("Member[2]") + 9))


if __name__ == "__main__":
    unittest.main()
