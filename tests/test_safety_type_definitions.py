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
sys.path.insert(0, SCRIPTS)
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
        self.assertIn("| `EStop_Data` | `data type` | `name suggests a safety function (EStop_Data)` | `suspected` |", md)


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
        self.assertIn("no member place differs, so the change is elsewhere in the definition", s["EStop_Data"])
        self.assertIn("(3 before, 3 after)", s["EStop_Data"])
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


ST_BASE = """TYPE Plain_Recipe :
STRUCT
    PlainSpeed : DINT := 5;
END_STRUCT
END_TYPE

{attribute 'qq_safety_pragma'}
// Qq lead comment of the stop settings
TYPE EStop_Cfg :
STRUCT
    // QqFreeComment
    QqTrip : DINT := 1234; (* QqDesc *)
    QqArr : ARRAY[0..3] OF INT := [1, 2, 3, 4];
    QqStr : STRING(20) := 'QqInit';
END_STRUCT
END_TYPE

TYPE E_EStopMode : (QqIdle := 0, QqRunning := 1) INT := QqIdle;
END_TYPE

TYPE EStop_Alias : ARRAY[0..7] OF INT;
END_TYPE
"""

SCL_BASE = """TYPE "EStop_Scl"
TITLE = QqTitle
VERSION : 0.1
   STRUCT
      QqSclTrip : Int := 7;
   END_STRUCT;
END_TYPE
"""

TC_BASE = """<?xml version="1.0" encoding="utf-8"?>
<TcPlcObject Version="1.1.0.1" ProductVersion="3.1.4024.35">
  <DUT Name="ST_EStopCfg" Id="{4a7b1d53-8e6f-429a-bdc3-f4a5b6c7d802}">
    <Declaration><![CDATA[TYPE ST_EStopCfg :
STRUCT
	nQqTrip : DINT := 100;
	bQqOther : BOOL;
END_STRUCT
END_TYPE]]></Declaration>
  </DUT>
</TcPlcObject>
"""

PO_BASE = """<?xml version="1.0" encoding="utf-8"?>
<project xmlns="http://www.plcopen.org/xml/tc6_0201">
  <fileHeader companyName="Rungstone tests" productName="CODESYS" productVersion="3.5" creationDateTime="2026-12-22T09:00:00"/>
  <contentHeader name="Filler"><coordinateInfo><fbd><scaling x="1" y="1"/></fbd><ld><scaling x="1" y="1"/></ld><sfc><scaling x="1" y="1"/></sfc></coordinateInfo></contentHeader>
  <types>
    <dataTypes>
      <dataType name="EStop_Po"><baseType><struct>
        <variable name="QqPoTrip"><type><DINT/></type><initialValue><simpleValue value="555"/></initialValue></variable>
      </struct></baseType></dataType>
      <dataType name="EStop_PoAlias"><baseType><derived name="Plain_Base"/></baseType></dataType>
      <dataType name="Plain_Base"><baseType><INT/></baseType></dataType>
    </dataTypes>
    <pous/>
  </types>
  <instances><configurations/></instances>
</project>
"""

TIA_BASE = """<?xml version="1.0" encoding="utf-8"?>
<Document>
  <Engineering version="V17" />
  <SW.Types.PlcStruct ID="0">
    <AttributeList>
      <Interface><Sections xmlns="http://www.siemens.com/automation/Openness/SW/Interface/v5">
  <Section Name="None">
    <Member Name="QqTiaTrip" Datatype="Int">
      <StartValue>12</StartValue>
    </Member>
  </Section>
</Sections></Interface>
      <Name>EStop_Tia</Name>
    </AttributeList>
  </SW.Types.PlcStruct>
</Document>
"""


def safety_change(before, after, name, type_name):
    """(diff exit, review exit, the safety item's change, every output) for one changed file."""
    with Pair(before, after, name=name) as p:
        rc, res = cli_json("diff", *p.paths)
        rr = cli("review", *p.paths)[0]
        s = dict((x["name"], x["change"]) for x in res["safety"])
        return rc, rr, s.get(type_name), p.everything(page=False)


class NeverSilent(unittest.TestCase):
    """Rule 1: a change anywhere in a withheld definition, including what the parser does not keep (an initial or
    start value, an alias's type, a free comment, an SCL TITLE), is a change: never "unchanged", never exit 0."""

    def check(self, base, old, new, name, type_name):
        self.assertIn(old, base)
        rc, rr, change, text = safety_change(base, base.replace(old, new), name, type_name)
        self.assertEqual((rc, rr), (1, 1), (old, new))
        self.assertTrue(change and change.startswith("changed (content not compared)"), (old, change))
        self.assertNotRegex(text, r"Qq[A-Za-z]")

    def test_st(self):
        for old, new, t in ((":= 1234", ":= 1235", "EStop_Cfg"), ("'QqInit'", "'QqInit2'", "EStop_Cfg"),
                            ("INT := QqIdle", "INT := QqRunning", "E_EStopMode"),
                            ("ARRAY[0..7] OF INT", "ARRAY[0..7] OF DINT", "EStop_Alias"),
                            ("ARRAY[0..7]", "ARRAY[0..9]", "EStop_Alias"),
                            ("// QqFreeComment", "// QqFreeComment2", "EStop_Cfg"),
                            ("[1, 2, 3, 4]", "[1, 2, 3, 5]", "EStop_Cfg"),
                            ("{attribute 'qq_safety_pragma'}", "{attribute 'qq_safety_pragma2'}", "EStop_Cfg"),
                            ("// Qq lead comment", "// Qq lead comment2", "EStop_Cfg")):
            self.check(ST_BASE, old, new, "Cell_Types.st", t)

    def test_st_multi_type_block(self):
        base = ("TYPE\n  Plain_A : STRUCT x : INT; END_STRUCT;\n  EStop_M : STRUCT QqM : INT := 1; END_STRUCT;\n"
                "END_TYPE\n")
        self.check(base, "QqM : INT := 1", "QqM : INT := 2", "Types.st", "EStop_M")

    def test_scl(self):
        self.check(SCL_BASE, "Int := 7", "Int := 8", "Stop_Types.udt", "EStop_Scl")
        self.check(SCL_BASE, "TITLE = QqTitle", "TITLE = QqTitle2", "Stop_Types.udt", "EStop_Scl")

    def test_twincat(self):
        self.check(TC_BASE, "DINT := 100", "DINT := 101", "ST_EStopCfg.TcDUT", "ST_EStopCfg")
        self.check(TC_BASE, "\tbQqOther : BOOL;", "\t// QqNote\n\tbQqOther : BOOL;", "ST_EStopCfg.TcDUT",
                   "ST_EStopCfg")

    def test_plcopen(self):
        self.check(PO_BASE, 'value="555"', 'value="556"', "Filler_PLCopen.xml", "EStop_Po")
        self.check(PO_BASE, '<derived name="Plain_Base"/></baseType></dataType>\n      <dataType name="Plain_Base">',
                   '<INT/></baseType></dataType>\n      <dataType name="Plain_Base">', "Filler_PLCopen.xml",
                   "EStop_PoAlias")

    def test_tia_start_value(self):   # silent on main too
        self.check(TIA_BASE, "<StartValue>12<", "<StartValue>13<", "EStop_Tia.xml", "EStop_Tia")

    def test_saved_results_of_two_runs_are_not_called_unchanged(self):
        d = tempfile.mkdtemp()
        try:
            paths = []
            for side in ("a", "b"):
                f = os.path.join(d, side + ".st")
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(ST_BASE)
                j = os.path.join(d, side + ".json")
                cli("parse", f, "--json", "-o", j)
                paths.append(j)
            rc, res = cli_json("diff", *paths)
        finally:
            shutil.rmtree(d)
        s = dict((x["name"], x["change"]) for x in res["safety"])
        self.assertEqual(rc, 1)
        self.assertTrue(s["EStop_Cfg"].startswith("changed or not, not known"), s)


class WholeSpan(unittest.TestCase):
    """Rule 4: a pragma or comment written just above a TYPE belongs to it, not to the type before it."""

    def test_pragma_above_a_safety_type(self):
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "Cell_Types.st")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(ST_BASE)
            pr = pp.parse_file(f, pp.Ctx())
        finally:
            shutil.rmtree(d)
        plain = [t for t in pr["data_types"] if t["name"] == "Plain_Recipe"][0]
        self.assertNotIn("pragmas", plain)
        self.assertNotIn("qq_safety_pragma", json.dumps(pr))


HOLDERS = """TYPE EStop_Base :
STRUCT
    QqNb : INT;
END_STRUCT
END_TYPE

TYPE Plain_RefTo :
STRUCT
    QqR1 : REF_TO EStop_Base;
END_STRUCT
END_TYPE

TYPE Plain_Arr2 :
STRUCT
    QqR2 : ARRAY[0..1, 0..2] OF EStop_Base;
END_STRUCT
END_TYPE

TYPE Plain_Ptr :
STRUCT
    QqR3 : POINTER TO EStop_Base;
END_STRUCT
END_TYPE

TYPE Plain_Ref :
STRUCT
    QqR4 : REFERENCE TO EStop_Base;
END_STRUCT
END_TYPE

TYPE Plain_ArrArr :
STRUCT
    QqR5 : ARRAY [0..1] OF ARRAY [0..1] OF EStop_Base;
END_STRUCT
END_TYPE

TYPE Plain_Alias : EStop_Base;
END_TYPE

TYPE Plain_AliasArr : ARRAY[0..3] OF EStop_Base;
END_TYPE

TYPE Plain_AliasChain : Plain_Alias;
END_TYPE

TYPE Plain_Ext EXTENDS EStop_Base :
STRUCT
    QqR7 : INT;
END_STRUCT
END_TYPE

TYPE Plain_Nested :
STRUCT
    QqOuter : STRUCT
        QqInner : Plain_RefTo;
    END_STRUCT;
END_STRUCT
END_TYPE

TYPE Plain_Init :
STRUCT
    QqR6 : EStop_Base := (QqNb := 3);
END_STRUCT
END_TYPE

TYPE Plain_Library :
STRUCT
    QqLib : Lib.ST_EStopInfo;
END_STRUCT
END_TYPE

TYPE Plain_Ordinary :
STRUCT
    PlainA : INT;
    PlainB : ARRAY[0..1] OF Plain_Recipe;
    PlainC : ARRAY[0..cEStopCount] OF INT;   (* a bound is not a type: not a holder *)
    PlainD : STRING(cEStopLen) := 'EStop';
END_STRUCT
END_TYPE

TYPE Plain_Recipe :
STRUCT
    PlainSpeed : INT;
END_STRUCT
END_TYPE
"""


class Holders(unittest.TestCase):
    """Rule 3: a type that reaches a safety type in any way is withheld; one that does not is not."""

    def test_every_way_of_holding(self):
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "Cell.st")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(HOLDERS)
            rc, out = cli_json("parse", f)
        finally:
            shutil.rmtree(d)
        types = dict((t["name"], t) for t in out["projects"][0]["data_types"])
        for n in ("EStop_Base", "Plain_RefTo", "Plain_Arr2", "Plain_Ptr", "Plain_Ref", "Plain_ArrArr", "Plain_Alias",
                  "Plain_AliasArr", "Plain_AliasChain", "Plain_Ext", "Plain_Nested", "Plain_Init", "Plain_Library"):
            self.assertIn("safety", types[n], n)
        self.assertNotIn("safety", types["Plain_Ordinary"])
        self.assertNotIn("safety", types["Plain_Recipe"])
        self.assertNotRegex(json.dumps(out), r"Qq[A-Za-z]")

    def test_holder_in_another_file(self):
        """One TwinCAT .TcDUT per type: the holder is in one file and the safety type in another; the holder of a
        SAFEBOOL type is withheld through two files."""
        d = tempfile.mkdtemp()
        try:
            def dut(name, body):
                return TC_BASE.replace("ST_EStopCfg", name).replace(
                    "\tnQqTrip : DINT := 100;\n\tbQqOther : BOOL;", body)
            for side, extra in (("a", ""), ("b", "2")):
                os.mkdir(os.path.join(d, side))
                for name, body in (("ST_Zone", "\tbQqZone : SAFEBOOL;"),
                                   ("ST_Holder", "\tstQqHeld%s : ST_Zone;" % extra),
                                   ("ST_Outer", "\tstQqOuter : ARRAY[0..1] OF ST_Holder;"),
                                   ("ST_Plain", "\tnPlainCount%s : INT;" % extra)):
                    with open(os.path.join(d, side, name + ".TcDUT"), "w", encoding="utf-8") as fh:
                        fh.write(dut(name, body))
            rc, res = cli_json("diff", os.path.join(d, "a"), os.path.join(d, "b"))
            text = "\n".join(cli(c, os.path.join(d, "a"), os.path.join(d, "b"), *x)[1]
                              for c in ("diff", "review", "what-changed") for x in ([], ["--json"]))
            parsed = cli("parse", os.path.join(d, "b"), "--json")[1]
        finally:
            shutil.rmtree(d)
        self.assertEqual(rc, 1)
        s = dict((x["name"], x) for x in res["safety"])
        self.assertTrue(s["ST_Holder"]["change"].startswith("changed (content not compared)"), s)
        self.assertEqual(s["ST_Holder"]["reason"], "holds data of ST_Zone, excluded as safety-related")
        self.assertEqual(s["ST_Outer"]["reason"], "holds data of ST_Holder, excluded as safety-related")
        self.assertIn("ST_Plain", [x["name"] for x in res["data_types"]["changed"]])
        self.assertNotRegex(text + parsed, r"Qq[A-Za-z]")


class OneVersionOnly(unittest.TestCase):
    """A data type withheld in one version only is a change, and its members are shown in neither."""

    def test_declassified_and_classified(self):
        before = ("TYPE Plain_Zone :\nSTRUCT\n    QqSb : SAFEBOOL;\n    QqZoneB : INT;\nEND_STRUCT\nEND_TYPE\n")
        after = before.replace("SAFEBOOL", "BOOL")
        for a, b, side in ((before, after, "before"), (after, before, "after")):
            rc, rr, change, text = safety_change(a, b, "Zone.st", "Plain_Zone")
            self.assertEqual((rc, rr), (1, 1))
            self.assertEqual(change, "changed (content not compared): the data type is in both versions and excluded "
                                     "as safety-related in the %s version only, so its definition is withheld from "
                                     "both" % side)
            self.assertNotRegex(text, r"Qq[A-Za-z]")


class Fingerprints(unittest.TestCase):
    """A printed fingerprint of a withheld type is keyed per run: it is not the plain sha256 of anything a guess
    could rebuild, and two runs on the same file print different values."""

    def test_keyed_per_run(self):
        f = os.path.join(V1, "Cell_Types.st")
        runs = [cli_json("parse", f)[1] for _ in range(2)]
        ex = [dict((e["name"], e) for e in r["projects"][0]["excluded_safety"]) for r in runs]
        a, b = ex[0]["LightCurtain_Cfg"], ex[1]["LightCurtain_Cfg"]
        self.assertNotEqual(a["fingerprint"], b["fingerprint"])
        self.assertNotEqual(a["places"], b["places"])
        self.assertNotEqual(a["run"], b["run"])
        import hashlib
        guess = json.dumps({"data_type": "DINT", "description": "Window before a trip Kd", "name": "MuteWindowKv"},
                           sort_keys=True)
        self.assertNotIn(hashlib.sha256(guess.encode()).hexdigest()[:16], json.dumps(runs))


class HmiBindings(unittest.TestCase):
    """Rule 2: withholding a type's members never turns a failed check into a pass. A binding to a member of a tag
    of a withheld type is checked without the member names (keys of this run), and is never resolved when it
    cannot be checked."""

    def run_vb(self, plc, rows):
        d = tempfile.mkdtemp()
        try:
            hmi = os.path.join(d, "HMITags.csv")
            with open(hmi, "w", encoding="utf-8") as fh:
                fh.write("Name,PLC Tag\n" + "".join("%s,%s\n" % r for r in rows))
            out = os.path.join(d, "vb.json")
            run(os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts", "verify_bindings.py"), "--hmi", hmi,
                "--plc", plc, "-o", out)
            with open(out, encoding="utf-8") as fh:
                res = json.load(fh)
            return dict((b["path"], b) for b in res["bindings"]), json.dumps(res)
        finally:
            shutil.rmtree(d)

    def test_safety_type_members_checked(self):
        rows = [("Good", "Stops.Trip_Limit_Kx"), ("Bad", "Stops.NoSuchMemberQx"), ("Plain", "Batch.Speed"),
                ("PlainBad", "Batch.NoSuchMemberQx")]
        b, text = self.run_vb(os.path.join(V1, "Press_Cell.L5X"), rows)
        self.assertEqual(b["Stops.Trip_Limit_Kx"]["status"], "resolved")
        self.assertEqual(b["Stops.NoSuchMemberQx"]["status"], "member_invalid")
        self.assertEqual(b["Batch.Speed"]["status"], "resolved")
        self.assertEqual(b["Batch.NoSuchMemberQx"]["status"], "member_invalid")
        for w in ("Chain_B_Armed", "ZZZZZZZZZZEStop_Data2", "Press stop chain"):   # PLC members not bound
            self.assertNotIn(w, text)

    def test_not_checked_from_another_run(self):
        d = tempfile.mkdtemp()
        try:
            j = os.path.join(d, "plc.json")
            cli("parse", os.path.join(V1, "Press_Cell.L5X"), "--json", "-o", j)
            b, _text = self.run_vb(j, [("Bad", "Stops.NoSuchMemberQx"), ("Good", "Stops.Trip_Limit_Kx")])
        finally:
            shutil.rmtree(d)
        self.assertEqual(b["Stops.NoSuchMemberQx"]["status"], "not_checked")
        self.assertEqual(b["Stops.Trip_Limit_Kx"]["status"], "not_checked")


class GapBetweenDefinitions(unittest.TestCase):
    """Rule 4, across blank lines: everything between the end of one definition and a TYPE belongs to the TYPE,
    and a comment there, whose owner is not certain, also counts for the block before it. A change there is found
    on the withheld one and is never printed under an ordinary type."""

    BLANK = ("TYPE Okm_Before :\nSTRUCT\n    OkmB : INT;\nEND_STRUCT\nEND_TYPE\n\n{attribute 'qq_blank_pragma'}\n\n"
             "TYPE EStop_Blank :\nSTRUCT\n    Qq_X : INT;\nEND_STRUCT\nEND_TYPE\n")
    SPAN = ("TYPE Okm_Before :\nSTRUCT\n    OkmB : INT;\nEND_STRUCT\nEND_TYPE\n// Qq_LeadComment\n\n"
            "{attribute 'qq_sep_pragma'}\n\n(* Qq_LeadBlock *)\nTYPE EStop_Span :\nSTRUCT\n    Qq_S1 : INT;\n"
            "END_STRUCT\nEND_TYPE // Qq_AfterEnd\nTYPE Okm_After :\nSTRUCT\n    OkmA : INT;\nEND_STRUCT\nEND_TYPE\n")
    AFTER = ("TYPE EStop_Prev :\nSTRUCT\n    Qq_A : INT;\nEND_STRUCT\nEND_TYPE\n\n// QqGapComment\n\n"
             "{attribute 'okm_next_pragma'}\nTYPE Okm_Next :\nSTRUCT\n    OkmN : INT;\nEND_STRUCT\nEND_TYPE\n")
    AFTER_FB = ("FUNCTION_BLOCK FB_EStopQ\nVAR\n    qqLocal : INT;\nEND_VAR\nqqLocal := 1;\nEND_FUNCTION_BLOCK\n\n"
                "(* QqGapBlock *)\n\nTYPE Okm_Next :\nSTRUCT\n    OkmN : INT;\nEND_STRUCT\nEND_TYPE\n")

    def check(self, base, old, new, type_name, ordinary=()):
        self.assertIn(old, base)
        with Pair(base, base.replace(old, new), name="Cell.st") as p:
            rc, res = cli_json("diff", *p.paths)
            text = p.everything(page=False)
        s = dict((x["name"], x["change"]) for x in res["safety"])
        self.assertEqual(rc, 1, (old, s))
        self.assertTrue(s.get(type_name, "").startswith("changed"), (old, s))
        changed = [x["name"] for x in res["data_types"]["changed"]]
        for n in ordinary:
            self.assertNotIn(n, changed, old)
        self.assertNotRegex(text, r"Qq[A-Za-z_]")

    def test_pragma_after_a_blank_line(self):
        self.check(self.BLANK, "'qq_blank_pragma'", "'qq_blank_pragma2'", "EStop_Blank", ("Okm_Before",))
        rc, out = cli_json("parse", *[self._file(self.BLANK)])
        before = [t for t in out["projects"][0]["data_types"] if t["name"] == "Okm_Before"][0]
        self.assertNotIn("pragmas", before)

    def test_separated_pragma_and_comments(self):
        for old, new in (("'qq_sep_pragma'", "'qq_sep_pragma2'"), ("// Qq_LeadComment", "// Qq_LeadComment2"),
                         ("(* Qq_LeadBlock *)", "(* Qq_LeadBlock2 *)"), ("// Qq_AfterEnd", "// Qq_AfterEnd2")):
            self.check(self.SPAN, old, new, "EStop_Span", ("Okm_Before", "Okm_After"))

    def test_comment_of_several_lines(self):
        base = self.BLANK.replace("{attribute 'qq_blank_pragma'}", "(* Qq first line\n   Qq_Second line *)")
        self.check(base, "Qq_Second line", "Qq_Second line2", "EStop_Blank", ("Okm_Before",))

    def test_comment_after_a_withheld_type(self):
        self.check(self.AFTER, "// QqGapComment", "// QqGapComment2", "EStop_Prev")

    def test_comment_after_an_excluded_block(self):
        self.check(self.AFTER_FB, "(* QqGapBlock *)", "(* QqGapBlock2 *)", "FB_EStopQ")

    def _file(self, text):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        f = os.path.join(d, "Cell.st")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(text)
        return f


class CrossFileFixpoint(unittest.TestCase):
    """The holder rule across files runs until nothing more is withheld: a chain read top first (the holder before
    what it holds) is withheld to the top."""

    def test_chain_in_reverse_order(self):
        files = (("a_top.st", "TYPE Plain_Top :\nSTRUCT\n    QqTop : Plain_Mid;\nEND_STRUCT\nEND_TYPE\n"),
                 ("b_mid.st", "TYPE Plain_Mid : ARRAY[0..1] OF REF_TO Plain_Low;\nEND_TYPE\n"),
                 ("c_low.st", "TYPE Plain_Low : Plain_Base;\nEND_TYPE\n"),
                 ("d_base.st", "TYPE Plain_Base :\nSTRUCT\n    QqBase : SAFEBOOL;\nEND_STRUCT\nEND_TYPE\n"))
        d = tempfile.mkdtemp()
        try:
            for n, t in files:
                with open(os.path.join(d, n), "w", encoding="utf-8") as fh:
                    fh.write(t)
            paths = [os.path.join(d, n) for n, _t in files]
            rc, out = cli_json("parse", *paths)
            deps = cli("deps", "--plc", *paths)[1]
        finally:
            shutil.rmtree(d)
        types = dict((t["name"], t) for pr in out["projects"] for t in pr["data_types"])
        for n in ("Plain_Top", "Plain_Mid", "Plain_Low", "Plain_Base"):
            self.assertIn("safety", types[n], n)
        self.assertNotRegex(json.dumps(out) + deps, r"Qq[A-Za-z]")


class DepsEnumValues(unittest.TestCase):
    """deps checks the values of a withheld enumeration by their keys: they are constants, never tags."""

    PROG = ("TYPE E_EStopMode : (QqIdle := 0, QqRun := 1) INT;\nEND_TYPE\n\nTYPE E_OkmMode : (OkmIdle := 0, "
            "OkmRun := 1) INT;\nEND_TYPE\n\nPROGRAM Main\nVAR\n    mode : E_EStopMode;\n    omode : E_OkmMode;\n"
            "    out1 : INT;\nEND_VAR\nIF mode = QqRun THEN out1 := 1; END_IF;\nIF omode = OkmRun THEN out1 := 2; "
            "END_IF;\nIF mode = E_EStopMode.QqIdle THEN out1 := 3; END_IF;\nEND_PROGRAM\n")

    def test_withheld_enum_values_are_not_tags(self):
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "prog.st")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(self.PROG)
            rc, out = cli("deps", "--plc", f)
        finally:
            shutil.rmtree(d)
        self.assertEqual(rc, 0)
        self.assertNotIn("OkmRun", out)   # the ordinary enumeration's values: constants, as main
        self.assertNotRegex(out, r"Qq[A-Za-z]")


class TextViewFingerprint(unittest.TestCase):
    """The text view (git textconv) of a withheld data type: salted with the element's object id, never an unsalted
    hash a guess could confirm; with no object id (a PLCopen export written without them) no fingerprint is
    printed, and diff still says whether it changed."""

    def test_twincat_salted_with_the_guid(self):
        d = tempfile.mkdtemp()
        try:
            outs = []
            for guid in ("{4a7b1d53-8e6f-429a-bdc3-f4a5b6c7d802}", "{11111111-2222-3333-4444-555555555555}"):
                f = os.path.join(d, guid[1:9] + ".TcDUT")
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(TC_BASE.replace("{4a7b1d53-8e6f-429a-bdc3-f4a5b6c7d802}", guid))
                outs.append(run(os.path.join(SCRIPTS, "plc_text.py"), f)[1])
        finally:
            shutil.rmtree(d)
        fps = [re.search(r"Fingerprint (\w+)", o).group(1) for o in outs]
        self.assertNotEqual(fps[0], fps[1])   # the same definition, another object id
        import hashlib
        view = "\n".join(TC_BASE.split("<![CDATA[")[1].split("]]>")[0].splitlines())
        self.assertNotIn(hashlib.sha256(view.encode()).hexdigest()[:16], outs[0])
        self.assertNotRegex("".join(outs), r"Qq[A-Za-z]")

    def test_plcopen_without_object_ids(self):
        self.assertNotIn("ObjectId", PO_BASE)
        with Pair(PO_BASE, PO_BASE.replace('value="555"', 'value="556"'), name="Filler_PLCopen.xml") as p:
            views = [run(os.path.join(SCRIPTS, "plc_text.py"), f)[1] for f in p.paths]
            rc, res = cli_json("diff", *p.paths)
        self.assertEqual(views[0].count("No fingerprint is shown"), 2)   # EStop_Po and EStop_PoAlias
        self.assertNotRegex(views[0], r"Fingerprint \w+")
        self.assertEqual(views[0], views[1])   # the git diff of the view shows nothing to guess from
        s = dict((x["name"], x["change"]) for x in res["safety"])
        self.assertEqual(rc, 1)
        self.assertTrue(s["EStop_Po"].startswith("changed (content not compared)"), s)
        self.assertTrue(s["EStop_PoAlias"].startswith("unchanged"), s)


class NoPrivateKeys(unittest.TestCase):
    """The readers' private keys (_source, which can be an XML element, _refs, members' _text) never reach an
    output: parse --json works on every format with withheld types, and no output key starts with _."""

    def keys(self, o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if str(k).startswith("_"):
                    yield path + "/" + str(k)
                for x in self.keys(v, path + "/" + str(k)):
                    yield x
        elif isinstance(o, list):
            for v in o:
                for x in self.keys(v, path):
                    yield x

    def test_parse_json_every_format(self):
        for name, text in (("Filler_PLCopen.xml", PO_BASE), ("EStop_Tia.xml", TIA_BASE), ("Cell_Types.st", ST_BASE),
                           ("Stop_Types.udt", SCL_BASE), ("ST_EStopCfg.TcDUT", TC_BASE)):
            d = tempfile.mkdtemp()
            try:
                f = os.path.join(d, name)
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(text)
                rc, out = cli("parse", f, "--json")
            finally:
                shutil.rmtree(d)
            self.assertEqual(rc, 0, (name, out[-300:]))
            res = json.loads(out)
            self.assertTrue(res["projects"][0]["excluded_safety"], name)
            self.assertEqual(list(self.keys(res["projects"][0].get("data_types"))), [], name)

    def test_every_fixture(self):
        ctx = pp.Ctx()
        for top, _dirs, files in os.walk(os.path.join(ROOT, "fixtures", "plc")):
            for n in files:
                f = os.path.join(top, n)
                if n.endswith((".md", ".csv", ".json")):
                    continue
                try:
                    pr = pp.parse_file(f, ctx)
                except Exception:
                    continue   # files no reader takes are tested elsewhere
                if isinstance(pr, dict):
                    self.assertEqual(list(self.keys(pr.get("data_types"))), [], f)
                    json.dumps(pr.get("data_types"))


HAVE_GIT = shutil.which("git") is not None


@unittest.skipUnless(HAVE_GIT, "git not installed")
class GitWholeProject(unittest.TestCase):
    """In --git mode only the changed files are compared, but whether a data type is withheld is decided on the
    whole project at each side: a holder of a safety type whose file did not change is withheld, with --path too.
    When part of the tree cannot be read, that is said and a type naming a type nothing read defines is withheld."""

    CELLIO = TC_BASE.replace("ST_EStopCfg", "ST_CellIo").replace(
        "\tnQqTrip : DINT := 100;\n\tbQqOther : BOOL;", "\tbQqIo : SAFEBOOL;")
    ZONE = TC_BASE.replace("ST_EStopCfg", "ST_Zone2").replace("{4a7b1d53-8e6f-429a-bdc3-f4a5b6c7d802}",
                                                              "{5a7b1d53-8e6f-429a-bdc3-f4a5b6c7d803}").replace(
        "\tnQqTrip : DINT := 100;\n\tbQqOther : BOOL;", "\tnQqZ2 : INT;\n\tstQqIo : ST_CellIo;")

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                               "-c", "commit.gpgsign=false"] + list(args), capture_output=True, check=True).stdout

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.repo)
        self.git("init", "-q")
        os.mkdir(os.path.join(self.repo, "plc"))
        for n, t in (("ST_CellIo", self.CELLIO), ("ST_Zone2", self.ZONE)):
            with open(os.path.join(self.repo, "plc", n + ".TcDUT"), "w", encoding="utf-8") as fh:
                fh.write(t)
        with open(os.path.join(self.repo, "plc", "b_io.st"), "w", encoding="utf-8") as fh:
            fh.write("TYPE Okm_Io :\nSTRUCT\n    QqIoBit : SAFEBOOL;\nEND_STRUCT\nEND_TYPE\n")
        with open(os.path.join(self.repo, "plc", "a_use.st"), "w", encoding="utf-8") as fh:
            fh.write("TYPE Okm_Use :\nSTRUCT\n    QqUseV : INT;\n    QqUseIo : Okm_Io;\nEND_STRUCT\nEND_TYPE\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "one")
        for n, old, new in (("ST_Zone2.TcDUT", "nQqZ2 : INT", "nQqZ2R : INT"), ("a_use.st", "QqUseV", "QqUseVR")):
            f = os.path.join(self.repo, "plc", n)
            with open(f, encoding="utf-8") as fh:
                t = fh.read()
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(t.replace(old, new))
        self.git("commit", "-qam", "two")

    def outputs(self, *extra):
        out = {}
        for cmd in ("diff", "review", "what-changed", "changelog-draft"):
            for j in ([], ["--json"]):
                rc, text = cli(cmd, "--git", "HEAD~1", "HEAD", "--repo", self.repo, *(list(extra) + j))
                out["%s %s" % (cmd, j)] = (rc, text)
        return out

    def test_holder_in_an_unchanged_file(self):
        for extra in ([], ["--path", "plc/ST_Zone2.TcDUT"]):
            out = self.outputs(*extra)
            for k, (rc, text) in out.items():
                self.assertEqual(rc, 1, (extra, k))
                self.assertNotRegex(text, r"Qq[A-Za-z]", (extra, k))
            res = json.loads(out["diff ['--json']"][1])
            s = dict((x["name"], x) for x in res["safety"])
            self.assertEqual(s["ST_Zone2"]["reason"], "holds data of ST_CellIo, excluded as safety-related")
            self.assertTrue(s["ST_Zone2"]["change"].startswith("changed (content not compared)"))
            self.assertFalse(res["withholding_consulted"]["unread"])
            if not extra:
                self.assertEqual(s["Okm_Use"]["reason"], "holds data of Okm_Io, excluded as safety-related")
            rv = json.loads(out["review ['--json']"][1])
            safety_q = sorted(q["where"] for q in rv["questions"] if q["category"] == "safety")
            self.assertIn("ST_Zone2", safety_q, extra)   # the holder is asked about as safety-related

    def test_part_of_the_tree_not_readable(self):
        oid = self.git("rev-parse", "HEAD:plc/ST_CellIo.TcDUT").decode().strip()
        loose = os.path.join(self.repo, ".git", "objects", oid[:2], oid[2:])
        self.assertTrue(os.path.exists(loose))
        os.remove(loose)   # as a partial clone without that blob
        rc, text = cli("diff", "--git", "HEAD~1", "HEAD", "--repo", self.repo, "--json")
        self.assertEqual(rc, 1, text[-500:])
        res = json.loads(text)
        s = dict((x["name"], x) for x in res["safety"])
        self.assertIn("nothing that could be read defines", s["ST_Zone2"]["reason"])
        self.assertEqual(sorted(u["side"] for u in res["withholding_consulted"]["unread"]), ["new", "old"])
        self.assertTrue(any("could not be read to decide" in x for x in res["not_compared"]))
        self.assertNotRegex(text + cli("diff", "--git", "HEAD~1", "HEAD", "--repo", self.repo)[1], r"Qq[A-Za-z]")


class GapEveryBlockKind(unittest.TestCase):
    """The gap rule holds for every block kind: a pragma or comment above an excluded FUNCTION_BLOCK, also after a
    blank line or on the END_ line of the block before, belongs to it; above the first block too."""

    @staticmethod
    def without_tmp(text, folder):
        """`text` with the temporary folder's path, in every form an output prints it (as given, resolved, and
        escaped for JSON or Markdown), replaced by a placeholder. The marker search below is case-insensitive, so a
        random temporary folder name or a TMPDIR holding "qq" would otherwise match it; the files' own text is not
        touched, so a marker from the export still fails the search."""
        for d in sorted({folder, os.path.realpath(folder)}, key=len, reverse=True):
            for form in (d, json.dumps(d)[1:-1], d.replace("\\", "\\\\")):
                text = text.replace(form, "<TMP>")
        return text

    def check(self, base, old, new, name, ordinary=()):
        self.assertIn(old, base)
        with Pair(base, base.replace(old, new), name="Cell.st") as p:
            rc, res = cli_json("diff", *p.paths)
            text = self.without_tmp(p.everything(page=False), p.d)
        s = dict((x["name"], x["change"]) for x in res["safety"])
        self.assertEqual(rc, 1, (old, s))
        self.assertTrue(s.get(name, "").startswith("changed"), (old, s))
        changed = [x["name"] for x in res["data_types"]["changed"]] + [x.get("name") for x in res["declarations"]]
        for n in ordinary:
            self.assertNotIn(n, changed, old)
        self.assertNotRegex(text, r"(?i)qq")

    FB = ("TYPE Okm_T1 :\nSTRUCT\n    Okm1 : INT;\nEND_STRUCT\nEND_TYPE\n%s\nFUNCTION_BLOCK FB_EStopQ\nVAR\n"
          "    qqS : SAFEBOOL;\nEND_VAR\nqqS := TRUE;\nEND_FUNCTION_BLOCK\n")

    def test_pragma_above_an_excluded_function_block(self):
        for gap in ("{attribute 'qqgap1'}", "\n{attribute 'qqgap1'}\n", "// qqgap1", "(* qqgap1\n *)"):
            self.check(self.FB % gap, "qqgap1", "qqgap2", "FB_EStopQ", ("Okm_T1",))

    def test_pragma_on_the_end_line_before(self):
        base = ("TYPE Okm_T1 :\nSTRUCT\n    Okm1 : INT;\nEND_STRUCT\nEND_TYPE {attribute 'qqgap1'}\nTYPE EStop_T2 :\n"
                "STRUCT\n    QqM2 : INT;\nEND_STRUCT\nEND_TYPE\n")
        self.check(base, "qqgap1", "qqgap2", "EStop_T2", ("Okm_T1",))

    def test_above_the_first_block(self):
        base = ("(* qqfirst1 *)\n{attribute 'qqfirst1'}\n\nTYPE EStop_T1 :\nSTRUCT\n    QqM1 : INT;\nEND_STRUCT\n"
                "END_TYPE\nTYPE Okm_T2 :\nSTRUCT\n    Okm2 : INT;\nEND_STRUCT\nEND_TYPE\n")
        self.check(base, "(* qqfirst1 *)", "(* qqfirst2 *)", "EStop_T1", ("Okm_T2",))
        self.check(base, "{attribute 'qqfirst1'}", "{attribute 'qqfirst2'}", "EStop_T1", ("Okm_T2",))
        f = GapBetweenDefinitions._file(self, base.replace("(* qqfirst1 *)", "qqstray;"))
        rc, out = cli("parse", f)
        out = self.without_tmp(out, os.path.dirname(f))
        self.assertNotRegex(out, r"(?i)qq")   # text above a TYPE is not quoted in the not-read note

    def test_without_tmp_keeps_the_export_text(self):
        """The placeholder replaces only the folder path: a marker in the export's own text still shows."""
        d = os.path.join(tempfile.gettempdir(), "qqfolder")
        text = "%s/before/Cell.st: QqM1\n%s\n" % (d, json.dumps(os.path.join(d, "after"))[1:-1])
        self.assertEqual(self.without_tmp(text, d), "<TMP>/before/Cell.st: QqM1\n<TMP>/after\n")
        self.assertRegex(self.without_tmp(text, d), r"(?i)qq")

    def test_crlf_pragma_of_the_next_ordinary_type(self):
        base = ("TYPE EStop_T1 :\r\nSTRUCT\r\n    QqM1 : INT;\r\nEND_STRUCT\r\nEND_TYPE\r\n{attribute 'okm_p1'}\r\n"
                "TYPE Okm_T2 :\r\nSTRUCT\r\n    Okm2 : INT;\r\nEND_STRUCT\r\nEND_TYPE\r\n")
        with Pair(base, base.replace("okm_p1", "okm_p2"), name="Cell.st") as p:
            rc, res = cli_json("diff", *p.paths)
        s = dict((x["name"], x["change"]) for x in res["safety"])
        self.assertTrue(s["EStop_T1"].startswith("unchanged"), s)   # the pragma is the ordinary type's
        self.assertIn("Okm_T2", [x["name"] for x in res["data_types"]["changed"]])


@unittest.skipUnless(HAVE_GIT, "git not installed")
class GitEntriesNotRead(unittest.TestCase):
    """In --git mode no link is followed, no submodule entered and no Git LFS content fetched: such an entry, a
    missing blob, a file over the cap and the files past the read budget are named under Not compared, and a type
    naming a type nothing read defines is withheld."""

    IO = "TYPE Okm_Io :\nSTRUCT\n    QqSb : SAFEBOOL;\nEND_STRUCT\nEND_TYPE\n"
    USE = "TYPE Okm_Use :\nSTRUCT\n    QqU : Okm_Io;\n    QqV : INT;\nEND_STRUCT\nEND_TYPE\n"

    def git(self, *args, repo=None):
        return subprocess.run(["git", "-C", repo or self.repo, "-c", "user.name=test", "-c",
                               "user.email=test@example.invalid", "-c", "commit.gpgsign=false"] + list(args),
                              capture_output=True, check=True).stdout

    def write(self, rel, text):
        f = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(text)

    def make(self, how, holder_in_b_only=False):
        """Commit a: the safety type reached only through `how`; commit b: the holder changed (or added)."""
        self.top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.top)
        self.repo = os.path.join(self.top, "r")
        os.mkdir(self.repo)
        self.git("init", "-q")
        if how == "link_in":
            self.write("defs/b_io.txt", self.IO)
            os.makedirs(os.path.join(self.repo, "plc"))
            os.symlink("../defs/b_io.txt", os.path.join(self.repo, "plc", "b_io.st"))
        elif how == "link_out":
            os.makedirs(os.path.join(self.top, "outside"))
            with open(os.path.join(self.top, "outside", "b_io.st"), "w", encoding="utf-8") as fh:
                fh.write(self.IO)
            os.makedirs(os.path.join(self.repo, "plc"))
            os.symlink("../../outside/b_io.st", os.path.join(self.repo, "plc", "b_io.st"))
        elif how == "lfs":
            self.write(".gitattributes", "plc/b_io.st filter=lfs diff=lfs merge=lfs -text\n")
            self.write("plc/b_io.st", "version https://git-lfs.github.com/spec/v1\noid sha256:%064d\nsize 80\n" % 0)
        elif how == "big":
            self.write("plc/b_io.st", self.IO + "(* %s *)\n" % ("x" * 4096))
        elif how == "link_dir":   # an extensionless link to a folder outside the repository
            os.makedirs(os.path.join(self.top, "outside", "lib"))
            with open(os.path.join(self.top, "outside", "lib", "b_io.st"), "w", encoding="utf-8") as fh:
                fh.write(self.IO)
            os.makedirs(os.path.join(self.repo, "plc"))
            os.symlink("../../outside/lib", os.path.join(self.repo, "plc", "lib"))
        elif how == "broken":   # a TwinCAT DUT cut short: its reader reports it as not read
            self.write("plc/Okm_Io.TcDUT", self.TCDUT[:self.TCDUT.index("END_STRUCT")])
        if not holder_in_b_only:
            self.write("plc/a_use.st", self.USE)
        self.git("add", "-A")
        if how == "submodule":
            self.git("update-index", "--add", "--cacheinfo", "160000,%s,plc/lib" % ("1" * 40))
        self.git("commit", "-qm", "a")
        if holder_in_b_only:
            self.write("plc/a_use.st", self.USE)
        else:
            self.write("plc/a_use.st", self.USE.replace("QqV ", "QqVX "))
        self.git("add", "-A")
        self.git("commit", "-qm", "b")

    TCDUT = ('<?xml version="1.0" encoding="utf-8"?>\n<TcPlcObject Version="1.1.0.1">\n'
             '  <DUT Name="Okm_Io" Id="{4a7b1d53-8e6f-429a-bdc3-f4a5b6c7d899}">\n    <Declaration><![CDATA['
             + IO + ']]></Declaration>\n  </DUT>\n</TcPlcObject>\n')

    def commit_b(self, change, add=True):
        """Amend commit b: change(self) edits the work tree (or, add=False, the index); the result is committed
        as b."""
        change(self)
        if add:
            self.git("add", "-A")
        self.git("commit", "-q", "--amend", "-m", "b")

    def check(self, how, why, extra=(), rev_new=("HEAD",)):
        texts = []
        for cmd in ("diff", "what-changed", "changelog-draft", "review"):
            for p in ([], ["--path", "plc/a_use.st"]):
                rc, text = cli(cmd, "--git", "HEAD~1", *(list(rev_new) + ["--repo", self.repo] + p + list(extra)))
                self.assertEqual(rc, 1, (how, cmd, p, text[-300:]))
                texts.append(text)
        rc, text = cli("diff", "--git", "HEAD~1", *(list(rev_new) + ["--repo", self.repo, "--json"]))
        res = json.loads(text)
        s = dict((x["name"], x) for x in res["safety"])
        self.assertIn("nothing that could be read defines", s["Okm_Use"]["reason"], how)
        whys = [u["why"] for u in res["withholding_consulted"]["unread"]]
        self.assertTrue(any(why in w for w in whys), (how, whys))
        self.assertTrue(any("could not be read to decide" in x for x in res["not_compared"]), how)
        self.assertNotRegex("".join(texts) + text, r"Qq[A-Za-z]", how)

    def test_link_inside(self):
        self.make("link_in")
        self.check("link_in", "a link, not followed")

    def test_link_out(self):
        self.make("link_out")
        self.check("link_out", "a link, not followed")

    def test_submodule(self):
        self.make("submodule")
        self.check("submodule", "a submodule (gitlink), not entered")

    def test_lfs_pointer(self):
        self.make("lfs")
        self.check("lfs", "a Git LFS pointer")

    def test_working_tree_link_out(self):
        self.make("link_out")
        self.write("plc/a_use.st", self.USE.replace("QqV ", "QqVW "))
        self.check("link_out", "a link", rev_new=())

    def test_working_tree_file_replaced_by_a_link(self):
        self.make("big")
        os.makedirs(os.path.join(self.top, "outside"))
        with open(os.path.join(self.top, "outside", "b_io.st"), "w", encoding="utf-8") as fh:
            fh.write(self.IO)
        os.remove(os.path.join(self.repo, "plc", "b_io.st"))
        os.symlink("../../outside/b_io.st", os.path.join(self.repo, "plc", "b_io.st"))
        self.write("plc/a_use.st", self.USE.replace("QqV ", "QqVW "))
        rc, text = cli("diff", "--git", "HEAD", "--repo", self.repo, "--json")
        res = json.loads(text)
        self.assertEqual(rc, 1)
        whys = [u["why"] for u in res["withholding_consulted"]["unread"]]
        self.assertIn("a compared file that was not read", whys)
        self.assertIn("nothing that could be read defines", dict((x["name"], x["reason"]) for x in res["safety"])["Okm_Use"])
        self.assertNotRegex(text + cli("diff", "--git", "HEAD", "--repo", self.repo)[1], r"Qq[A-Za-z]")

    def test_holder_added_in_the_new_version_only(self):
        self.make("link_in", holder_in_b_only=True)
        rc, text = cli("diff", "--git", "HEAD~1", "HEAD", "--repo", self.repo, "--json")
        res = json.loads(text)
        self.assertEqual(rc, 1)
        self.assertIn("Okm_Use", [x["name"] for x in res["safety"]])
        self.assertNotRegex(text + cli("diff", "--git", "HEAD~1", "HEAD", "--repo", self.repo)[1], r"Qq[A-Za-z]")

    def in_process(self, **caps):
        import diff_exports as de
        saved = dict((k, getattr(de, k)) for k in caps)
        for k, v in caps.items():
            setattr(de, k, v)
        tmp = tempfile.mkdtemp()
        try:
            consult = {}
            of, nf, cf, listing = de.git_sides(self.repo, "HEAD~1", "HEAD", [], tmp, consult=consult)
            return de.run(of, nf, [], 1, cf, listing_only=True, consult=consult)
        finally:
            for k, v in saved.items():
                setattr(de, k, v)
            shutil.rmtree(tmp)

    def test_over_the_file_cap(self):
        self.make("big")
        res = self.in_process(CONSULT_FILE_CAP=1024)
        whys = [u["why"] for u in res["withholding_consulted"]["unread"]]
        self.assertTrue(any("cap for this read" in w for w in whys), whys)
        s = dict((x["name"], x) for x in res["safety"])
        self.assertIn("nothing that could be read defines", s["Okm_Use"]["reason"])
        self.assertNotRegex(json.dumps(res), r"Qq[A-Za-z]")

    def test_past_the_budget(self):
        self.make("big")
        self.write("plc/c_other.st", "TYPE Okm_Other :\nSTRUCT\n    okmO : INT;\nEND_STRUCT\nEND_TYPE\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "c")
        self.git("tag", "c")
        for caps in ({"CONSULT_FILES": 0}, {"CONSULT_BYTES": 10}):
            res = self.in_process(**caps)
            whys = [u["why"] for u in res["withholding_consulted"]["unread"]]
            self.assertTrue(any("budget of this read" in w for w in whys), (caps, whys))
            self.assertNotRegex(json.dumps(res), r"Qq[A-Za-z]")

    def test_a_file_that_cannot_be_parsed_is_named(self):
        self.make("big")
        import diff_exports as de
        real = de.dm.pp.parse_file

        def failing(f, ctx):
            if f.endswith("b_io.st") and getattr(ctx, "declarations_only", False):
                raise ValueError("test")
            return real(f, ctx)
        de.dm.pp.parse_file = failing
        try:
            res = self.in_process()
        finally:
            de.dm.pp.parse_file = real
        whys = [u["why"] for u in res["withholding_consulted"]["unread"]]
        self.assertTrue(any("could not be parsed" in w for w in whys), whys)
        self.assertNotRegex(json.dumps(res), r"Qq[A-Za-z]")

    def link(self, target, rel="plc/b_io.st"):
        p = os.path.join(self.repo, rel)
        if os.path.lexists(p):
            os.remove(p)
        os.symlink(target, p)

    def test_a_changed_link_is_not_followed(self):
        # the link itself is the changed file: its blob is the target's path, never copied as the file's content
        self.make("link_in")
        self.write("defs/b_io2.txt", self.IO)
        self.commit_b(lambda t: t.link("../defs/b_io2.txt"))
        self.check("retarget", "a compared file that was not read")
        res = json.loads(cli("diff", "--git", "HEAD~1", "HEAD", "--repo", self.repo, "--json")[1])
        self.assertIn("plc/b_io.st", [x["file"] for x in res["not_read"]["new"] + res["not_read"]["old"]])
        self.assertIn("skipped (a link, not followed)", [f.get("status") for f in res["files"]])
        self.link("../defs/b_io2.txt", "plc/c_io.st")   # a link added: not copied either
        self.git("add", "-A")
        self.git("commit", "-qm", "c")
        res = json.loads(cli("diff", "--git", "HEAD~1", "HEAD", "--repo", self.repo, "--json")[1])
        self.assertEqual([("plc/c_io.st", "skipped (a link, not followed)")],
                         [(f["path"], f.get("status")) for f in res["files"]])

    def test_a_link_replacing_a_file_is_the_only_change(self):
        self.make("big")
        self.write("defs/b_io.txt", self.IO)
        self.link("../defs/b_io.txt")
        self.git("add", "-A")
        self.git("commit", "-qm", "c")
        for cmd in ("diff", "what-changed", "changelog-draft", "review"):
            rc, text = cli(cmd, "--git", "HEAD~1", "HEAD", "--repo", self.repo)
            self.assertEqual(rc, 1, (cmd, text[-300:]))
            self.assertIn("plc/b_io.st", text, cmd)
            self.assertNotRegex(text, r"Qq[A-Za-z]", cmd)

    def test_a_file_that_becomes_a_link_and_back(self):
        self.make("big")
        self.write("defs/b_io.txt", self.IO)
        self.commit_b(lambda t: t.link("../defs/b_io.txt"))
        self.check("blob to link", "a compared file that was not read")
        res = json.loads(cli("diff", "--git", "HEAD~1", "HEAD", "--repo", self.repo, "--json")[1])
        sides = [s_ for s_ in ("old", "new") for x in res["not_read"][s_] if x["file"] == "plc/b_io.st"]
        self.assertEqual(sides, ["old", "new"])   # neither side of the pair is compared, so neither is read
        os.remove(os.path.join(self.repo, "plc", "b_io.st"))
        self.write("plc/b_io.st", self.IO)
        self.write("plc/a_use.st", self.USE.replace("QqV ", "QqVL "))
        self.git("add", "-A")
        self.git("commit", "-qm", "c")
        self.check("link to blob", "a compared file that was not read")

    def test_a_changed_lfs_pointer(self):
        self.make("lfs")
        self.commit_b(lambda t: t.write("plc/b_io.st", "version https://git-lfs.github.com/spec/v1\\noid sha256:%064d\\n"
                                                      "size 81\\n" % 1))
        self.check("changed lfs", "a Git LFS pointer")

    def test_a_changed_submodule_named_like_a_plc_file(self):
        self.make("submodule")   # plc/b_io.st is a gitlink in a and in b, at another commit in each
        self.git("tag", "a", "HEAD~1")
        self.git("tag", "b", "HEAD")
        for rev, oid in (("a", "1"), ("b", "2")):
            self.git("checkout", "-q", rev)
            self.git("rm", "-q", "--cached", "--ignore-unmatch", "plc/lib")
            self.git("update-index", "--add", "--cacheinfo", "160000,%s,plc/b_io.st" % (oid * 40))
            self.git("commit", "-q", "--amend", "-m", rev)
            self.git("tag", "x" + oid)
        self.git("checkout", "-q", "x2")
        rc, text = cli("diff", "--git", "x1", "x2", "--repo", self.repo, "--json")
        res = json.loads(text)
        self.assertEqual(rc, 1, text[-300:])
        self.assertIn("skipped (a gitlink, not followed)", [f.get("status") for f in res["files"]])
        self.assertIn(("new", "plc/b_io.st", "a compared file that was not read"),
                      [(u["side"], u["path"], u["why"]) for u in res["withholding_consulted"]["unread"]])

    def test_extensionless_link_to_a_folder(self):
        self.make("link_dir")
        self.check("link_dir", "a link, not followed")

    def test_working_tree_submodule(self):
        self.make("submodule")
        self.git("update-index", "--add", "--cacheinfo", "160000,%s,plc/lib" % ("1" * 40))   # staged, no folder
        self.write("plc/a_use.st", self.USE.replace("QqV ", "QqVW "))
        self.check("working tree submodule", "a submodule (gitlink), not entered", rev_new=())
        res = json.loads(cli("diff", "--git", "HEAD", "--repo", self.repo, "--json")[1])
        self.assertIn(("new", "plc/lib", "a submodule (gitlink), not entered"),
                      [(u["side"], u["path"], u["why"]) for u in res["withholding_consulted"]["unread"]])

    def test_a_consult_file_its_reader_cannot_read(self):
        self.make("broken")
        self.check("broken", "not read by its reader")


class Folders(Pair):
    """Two versions of a project folder: before/ and after/, each written from {file name: text}."""

    def __init__(self, before, after):
        self.d = tempfile.mkdtemp()
        self.paths = []
        for side, files in (("before", before), ("after", after)):
            os.mkdir(os.path.join(self.d, side))
            for name, text in files.items():
                with open(os.path.join(self.d, side, name), "w", encoding="utf-8") as f:
                    f.write(text)
            self.paths.append(os.path.join(self.d, side))


class GivenFileNotRead(unittest.TestCase):
    """Folder mode agrees with git mode: a given file its reader reports as not read is named under Not compared,
    and a data type naming a type nothing read defines is withheld."""

    def test_truncated_dut(self):
        files = {"Okm_Io.TcDUT": GitEntriesNotRead.TCDUT[:GitEntriesNotRead.TCDUT.index("END_STRUCT")],
                 "a_use.st": GitEntriesNotRead.USE}
        with Folders(files, dict(files, **{"a_use.st": GitEntriesNotRead.USE.replace("QqV ", "QqVX ")})) as p:
            texts = []
            for cmd in ("diff", "what-changed", "changelog-draft", "review"):
                rc, text = cli(cmd, *p.paths)
                self.assertEqual(rc, 1, (cmd, text[-300:]))
                texts.append(text)
            rc, res = cli_json("diff", *p.paths)
        self.assertIn("Okm_Use", [x["name"] for x in res["safety"]])
        self.assertTrue(any("could not be read to decide" in x and "Okm_Io.TcDUT" in x for x in res["not_compared"]))
        self.assertNotRegex("".join(texts) + json.dumps(res), r"Qq[A-Za-z]")


class DuplicateDefinitions(unittest.TestCase):
    """A name defined more than once in what was read, one of the definitions withheld: the name is withheld
    (ambiguity resolves to withheld), and so is every type that holds it."""

    SAFE = "TYPE Okm_Io :\nSTRUCT\n    QqSb : SAFEBOOL;\nEND_STRUCT\nEND_TYPE\n"
    PLAIN = "TYPE Okm_Io :\nSTRUCT\n    QqPl : INT;\nEND_STRUCT\nEND_TYPE\n"

    def check(self, files):
        with Folders(files, dict(files, **{"a_use.st": GitEntriesNotRead.USE.replace("QqV ", "QqVX ")})) as p:
            rc, res = cli_json("diff", *p.paths)
            text = p.everything(page=False) + cli("parse", "--json", p.paths[1])[1] + cli("deps", "--plc", p.paths[1])[1]
        self.assertEqual(rc, 1)
        self.assertIn("Okm_Use", [x["name"] for x in res["safety"]])
        self.assertNotRegex(text + json.dumps(res), r"Qq[A-Za-z]")

    def test_in_two_files(self):
        for order in (("a_io.st", "b_io.st"), ("b_io.st", "a_io.st")):
            self.check({order[0]: self.SAFE, order[1]: self.PLAIN, "a_use.st": GitEntriesNotRead.USE})

    def test_in_one_file(self):
        for body in (self.SAFE + self.PLAIN, self.PLAIN + self.SAFE):
            self.check({"io.st": body, "a_use.st": GitEntriesNotRead.USE})

    def test_a_holder_defined_twice_in_one_file(self):
        plain = "TYPE Okm_Use :\nSTRUCT\n    QqPu : INT;\nEND_STRUCT\nEND_TYPE\n"
        for body in (GitEntriesNotRead.USE + plain, plain + GitEntriesNotRead.USE):
            self.check({"io.st": self.SAFE, "a_use.st": body})


class LineNumbers(unittest.TestCase):
    """The line numbers of a later block's lines are its own, counted once from the top of the file."""

    def test_third_block(self):
        text = "".join("FUNCTION_BLOCK FB_%s\nVAR\n  %s : INT;\nEND_VAR\n%s := 1;\nEND_FUNCTION_BLOCK\n%s"
                       % (n, n.lower(), n.lower(), "\n" * k) for k, n in enumerate("ABC", 1))
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "Cell.st")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(text)
            pr = pp.parse_file(f, pp.Ctx([]))
        finally:
            shutil.rmtree(d)
        lines = text.splitlines()
        for r in pr["routines"]:
            for ln in r["lines"]:
                self.assertEqual(lines[ln["number"] - 1], ln["text"], r["name"])
        self.assertEqual(sorted(len(r["lines"]) for r in pr["routines"]), [1, 1, 1])


class TextViewPragmas(unittest.TestCase):
    """The text view (git textconv) keeps a pragma above an ordinary FUNCTION_BLOCK, also after a blank line, so
    a change to it shows in git diff."""

    def test_pragma_above_an_ordinary_function_block(self):
        base = ("TYPE Okm_T1 :\nSTRUCT\n    Okm1 : INT;\nEND_STRUCT\nEND_TYPE\n\n{attribute 'okm_p1'}\n\n"
                "FUNCTION_BLOCK FB_Okm\nVAR\n    okmA : INT;\nEND_VAR\nokmA := 1;\nEND_FUNCTION_BLOCK\n")
        with Pair(base, base.replace("okm_p1", "okm_p2"), name="Cell.st") as p:
            views = [run(os.path.join(SCRIPTS, "plc_text.py"), f)[1] for f in p.paths]
            rc, res = cli_json("diff", *p.paths)
        self.assertIn("okm_p1", views[0])
        self.assertIn("okm_p2", views[1])
        self.assertEqual(rc, 1)

if __name__ == "__main__":
    unittest.main()
