"""The definition of a data type excluded as safety-related is withheld in every format and every output: its name
stays, and nothing of its members (name, type, value, description) is shown. A change is still found, exits 1 and
is said by member place (Member[1]). Fixtures: fixtures/plc/safety_types (written for Rungstone), v1 and v2, one
file per format: Rockwell .L5X and .L5K, a TwinCAT .TcDUT, IEC ST, Siemens SCL source and a CODESYS PLCopen XML
export."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_tag_data import Pair, ROOT, SCRIPTS, cli, cli_json  # noqa: E402
import parse_project as pp  # noqa: E402
from _shared import safety_names  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc", "safety_types")
V1, V2 = os.path.join(FIX, "v1"), os.path.join(FIX, "v2")
SIEMENS_EXT = (".scl", ".udt", ".db")
SAFE_MEMBER_RE = re.compile(r"\bSAFE(?:BOOL|INT|DINT|WORD|BYTE|DWORD|TIME|UINT|SINT|USINT|UDINT)\b|\bSF_\w+", re.I)


def _base(t):
    t = re.sub(r"(?i)^\s*(?:ARRAY\s*\[[^\]]*\]\s*OF\s+|POINTER\s+TO\s+|REFERENCE\s+TO\s+)+", "", t or "")
    return re.split(r"[\[(:;\s]", t.strip().strip('"'), 1)[0].strip('"').upper()


def definitions(path):
    """Every data type definition in a file, read here independently of the parser: [(name, members as [(name,
    type)], other text of it (descriptions, enumeration values), span in the file)]."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    out = []
    if path.endswith(".L5X"):
        for m in re.finditer(r'<DataType Name="([^"]+)"[^>]*>(.*?)</DataType>', text, re.S):
            ms = re.findall(r'<Member Name="([^"]+)" DataType="([^"]+)"', m.group(2))
            out.append((m.group(1), ms, re.findall(r"<!\[CDATA\[(.*?)\]\]>", m.group(2)), m.span()))
    elif path.endswith(".L5K"):
        for m in re.finditer(r"DATATYPE (\w+)[^\n]*\n(.*?)END_DATATYPE", text, re.S):
            ms = [(n, t) for t, n in re.findall(r"^\s*(\w+)\s+(\w+)\s*\(", m.group(2), re.M)]
            out.append((m.group(1), ms, [], m.span()))
    elif path.endswith(".xml"):
        for m in re.finditer(r'<dataType name="([^"]+)">(.*?)</dataType>', text, re.S):
            ms = re.findall(r'<variable name="([^"]+)"><type><(\w+)', m.group(2))
            out.append((m.group(1), ms, re.findall(r"<xhtml[^>]*>(.*?)</xhtml>", m.group(2)), m.span()))
    else:
        for m in re.finditer(r'\bTYPE\s+"?(\w+)"?\s*:?(.*?)\bEND_TYPE\b', text, re.S):
            body = m.group(2)
            ms = re.findall(r"^\s*(\w+)\s*:\s*([^;\n]+);", body, re.M)
            extra = [x.strip() for g in re.findall(r"\(\*(.*?)\*\)|//([^\n]*)", body) for x in g if x.strip()]
            extra += re.findall(r"(\w+)\s*:=", body)
            out.append((m.group(1), ms, extra, m.span()))
    return text, out


def withheld_text(path):
    """(type names, the words of their definitions that must never be shown) for one file: the members, their
    descriptions and enumeration values of every type named after a safety function (an F_ name in Siemens only),
    with a member of a safety type, or holding such a type in the same file. A word that also appears outside
    those definitions in the file (standard code using it) is left out."""
    text, defs = definitions(path)
    siemens = path.lower().endswith(SIEMENS_EXT)
    held = set()
    for name, ms, _extra, _span in defs:
        if safety_names.safety_term(name) or (siemens and re.match(r"(?i)f_", name)) or \
                any(SAFE_MEMBER_RE.search(t) for _n, t in ms):
            held.add(name.upper())
    grew = True
    while grew:
        grew = False
        for name, ms, _extra, _span in defs:
            if name.upper() not in held and any(_base(t) in held for _n, t in ms):
                held.add(name.upper())
                grew = True
    words, spans = set(), []
    for name, ms, extra, span in defs:
        if name.upper() in held:
            words.update(n for n, _t in ms)
            words.update(extra)
            spans.append(span)
    outside = text
    for a, b in sorted(spans, reverse=True):
        outside = outside[:a] + outside[b:]
    return held, set(w for w in words if w and w not in outside and len(w) > 3)


def plc_files(folder):
    return sorted(os.path.join(folder, f) for f in os.listdir(folder) if not f.endswith(".md"))


def run(*args):
    p = subprocess.run([sys.executable, "-I"] + list(args), capture_output=True, text=True, cwd=ROOT, timeout=300)
    return p.returncode, p.stdout + p.stderr


class Fixtures(unittest.TestCase):
    """v1 -> v2 changes one member of each safety-named type (and a description, an enumeration value), and one
    member of three standard types."""

    @classmethod
    def setUpClass(cls):
        cls.rc, cls.res = cli_json("diff", V1, V2)

    def test_the_sweep_has_something_to_find(self):
        found = set()
        for f in plc_files(V1) + plc_files(V2):
            found |= withheld_text(f)[1]
        # every format's safety types, hidden L5X members and descriptions included
        for w in ("Trip_Limit_Kx", "ZZZZZZZZZZEStop_Data2", "Chain_B_Armed", "Stop_Set_Q", "Spare_Word_G",
                  "Door_Open_Ms_Kq", "nTripWindowKz", "MuteWindowKv", "CurtainSetKv", "ZoneGuardKv", "StTrippedKv",
                  "FStopDelayKw", "SclTripKw", "DoorDwellKp", "Window before a trip Kd", "Window before a trip Ke"):
            self.assertIn(w, found)

    def test_no_member_of_a_safety_type_in_any_output(self):
        words = set()
        for f in plc_files(V1) + plc_files(V2):
            words |= withheld_text(f)[1]
        out = {}
        d = tempfile.mkdtemp()
        try:
            for cmd in ("diff", "review", "what-changed", "changelog-draft"):
                for extra in ([], ["--json"]):
                    rc, text = cli(cmd, V1, V2, *extra)
                    self.assertEqual(rc, 1, (cmd, extra))
                    out["%s %s" % (cmd, extra)] = text
            page = os.path.join(d, "page.html")
            cli("what-changed", V1, V2, "--html", page)
            with open(page, encoding="utf-8") as f:
                out["page"] = f.read()
            for side in (V1, V2):
                files = plc_files(side)
                for cmd in ("parse", "check", "lockin", "motion"):
                    for extra in ([], ["--json"]):
                        out["%s %s %s" % (cmd, side, extra)] = cli(cmd, *(files + extra))[1]
                out["deps " + side] = cli("deps", "--plc", *files)[1]
                for f in files:   # the git textconv view (git-setup): TwinCAT files and PLCopen exports
                    if f.endswith((".TcDUT", ".xml")):
                        out["text view " + f] = run(os.path.join(SCRIPTS, "plc_text.py"), f)[1]
                mig = os.path.join(d, "mig" + os.path.basename(side))
                out["migrate " + side] = cli("migrate", os.path.join(side, "Filler_PLCopen.xml"), "--out", mig)[1]
                for base, _dirs, names in os.walk(mig):
                    for n in names:
                        with open(os.path.join(base, n), encoding="utf-8", errors="replace") as f:
                            out["migrate %s %s" % (side, n)] = f.read()
        finally:
            shutil.rmtree(d)
        self.assertGreater(len(out), 40)
        leaks = sorted((k, w) for k, text in out.items() for w in words if w in text)
        self.assertEqual(leaks, [])

    def test_each_safety_type_is_a_safety_change_by_place(self):
        self.assertEqual(self.rc, 1)
        s = dict((x["name"], x["change"]) for x in self.res["safety"])
        changed = {"EStop_Data": "`Member[1]` (3 before, 3 after)", "GuardDoor_Set": "`Member[1]` (2 before, 2 after)",
                   "ST_EStopChain": "`Member[1]`", "LightCurtain_Cfg": "`Member[1]`", "E_EStopState": "`Value[2]`",
                   "F_StopData": "`Member[1]`", "EStop_UDT": "`Member[1]`", "SafetyDoor_Data": "`Member[1]`"}
        for name, place in changed.items():
            self.assertTrue(s[name].startswith("changed (content not compared): the definition changed; 1 member "
                                               "place(s) differ: "), (name, s[name]))
            self.assertIn(place, s[name])
            self.assertIn("withheld because the data type is excluded as safety-related", s[name])
        for name in ("Press_Bundle", "ST_Station", "ST_Zone"):   # holders, and a SAFEBOOL member: not changed
            self.assertEqual(s[name], "unchanged (content not compared)")
        reasons = dict((x["name"], x["reason"]) for x in self.res["safety"])
        self.assertEqual(reasons["Press_Bundle"], "holds data of EStop_Data, excluded as safety-related")
        self.assertEqual(reasons["ST_Station"], "holds data of LightCurtain_Cfg, excluded as safety-related")
        self.assertEqual(reasons["ST_Zone"], "a member uses safety function/type SAFEBOOL")
        # none is compared as a data type, and the standard types still are, by member name
        dt = self.res["data_types"]
        self.assertEqual(sorted(x["name"] for x in dt["changed"]), ["Fill_Data", "Recipe", "ST_Belt"])
        self.assertEqual(dt["added"] + dt["removed"], [])
        self.assertEqual([x for x in (self.res.get("parts") or {}).get("changed") or []
                          if "DataType[" in x["path"]], [])

    def test_review_asks_by_place(self):
        rc, rv = cli_json("review", V1, V2)
        self.assertEqual(rc, 1)
        q = [x for x in rv["questions"] if x["where"] == "EStop_Data"]
        self.assertEqual(len(q), 1, rv["questions"])
        self.assertIn("In it, the definition changed; 1 member place(s) differ: `Member[1]`", q[0]["question"])
        self.assertIn("Has the safety team reviewed", q[0]["question"])

    def test_parse_keeps_the_name_and_why_only(self):
        rc, out = cli_json("parse", os.path.join(V2, "Press_Cell.L5X"))
        pr = out["projects"][0]
        types = dict((d["name"], d) for d in pr["data_types"])
        self.assertEqual(types["EStop_Data"], {"name": "EStop_Data",
                                               "safety": "name suggests a safety function (EStop_Data)"})
        self.assertEqual(sorted(types["Press_Bundle"]), ["name", "safety"])
        self.assertIn("members", types["Recipe"])
        ex = dict((e["name"], e) for e in pr["excluded_safety"])
        self.assertEqual(ex["EStop_Data"]["kind"], "data type")
        self.assertEqual([p[0] for p in ex["EStop_Data"]["places"]], ["Member[1]", "Member[2]", "Member[3]"])
        rc, md = cli("parse", os.path.join(V2, "Press_Cell.L5X"))
        self.assertIn("| EStop_Data | data type | name suggests a safety function (EStop_Data) | suspected |", md)


with open(os.path.join(V1, "Press_Cell.L5X"), encoding="utf-8") as _f:
    L5X = _f.read()


class Changes(unittest.TestCase):
    """What a change in a withheld definition says: by place only, and always exit 1."""

    def change(self, before, after, *args):
        with Pair(before, after) as p:
            rc, res = cli_json("diff", *(p.paths + list(args)))
            return rc, dict((x["name"], x["change"]) for x in res["safety"]), res, p.everything()

    def test_description_of_the_type_only(self):
        rc, s, _res, text = self.change(L5X, L5X.replace("Press stop chain settings", "Press stop chain"))
        self.assertEqual(rc, 1)
        self.assertIn("no member place differs, so the change is elsewhere in the definition (3 before, 3 after)",
                      s["EStop_Data"])
        self.assertNotIn("Press stop chain", text)

    def test_member_added(self):
        extra = ('<Member Name="Reset_Ack_Qx" DataType="DINT" Dimension="0" Radix="Decimal" Hidden="false" '
                 'ExternalAccess="Read/Write"/>\n</Members>\n</DataType>\n<DataType Name="Press_Bundle"')
        after = L5X.replace('</Members>\n</DataType>\n<DataType Name="Press_Bundle"', extra)
        rc, s, _res, text = self.change(L5X, after)
        self.assertEqual(rc, 1)
        self.assertIn("1 member place(s) differ: `Member[4]` (3 before, 4 after)", s["EStop_Data"])
        self.assertNotIn("Reset_Ack_Qx", text)

    def test_unknown_attribute_of_a_hidden_member(self):
        after = L5X.replace('Name="ZZZZZZZZZZEStop_Data2" DataType="SINT"', 'Name="ZZZZZZZZZZEStop_Data2" Qy="1" '
                            'DataType="SINT"')
        rc, s, res, text = self.change(L5X, after)
        self.assertEqual(rc, 1)
        self.assertIn("`Member[2]`", s["EStop_Data"])
        self.assertNotIn("ZZZZZZZZZZEStop_Data2", text)

    def test_namespaced_attribute(self):
        after = L5X.replace('<DataType Name="EStop_Data" Family="NoFamily"',
                            '<DataType Name="EStop_Data" xmlns:q="urn:x" q:Family="NoFamily"')
        rc, s, _res, _text = self.change(L5X, after)
        self.assertEqual(rc, 1)
        self.assertTrue(s["EStop_Data"].startswith("changed"), s)

    def test_released_type_is_compared_by_member(self):
        after = L5X.replace('"Trip_Limit_Kx" DataType="DINT"', '"Trip_Limit_Kx" DataType="INT"')
        with Pair(L5X, after) as p:
            rc, res = cli_json("diff", *(p.paths + ["--allow-suspected", "EStop_Data"]))
        self.assertEqual(rc, 1)
        self.assertIn("Trip_Limit_Kx", [m["name"] for d in res["data_types"]["changed"] for m in d["members"]])


class EveryFixture(unittest.TestCase):
    """No fixture's parse result holds a member, description or value of a safety type found by the independent
    reading above, and every such type is listed as excluded."""

    def test_sweep(self):
        n = 0
        for base, _dirs, names in os.walk(os.path.join(ROOT, "fixtures", "plc")):
            for name in sorted(names):
                f = os.path.join(base, name)
                if not name.endswith((".L5X", ".L5K", ".st", ".scl", ".udt", ".TcDUT", ".xml", ".TcPOU", ".TcGVL")):
                    continue
                held, words = withheld_text(f)
                if not held:
                    continue
                n += 1
                pr = pp.parse_file(f, pp.Ctx())
                text = json.dumps(pr, default=str, ensure_ascii=False)
                self.assertEqual([w for w in words if w in text], [], f)
                excluded = set(e["name"].upper() for e in pr["excluded_safety"] if e["kind"] == "data type")
                self.assertEqual(held - excluded, set(), f)
        self.assertGreaterEqual(n, 12)


if __name__ == "__main__":
    unittest.main()
