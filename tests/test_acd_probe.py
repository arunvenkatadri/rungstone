"""tools/acd_probe.py on containers built here byte by byte. This shows the probe reads the layout it describes and
says so when it meets another; that real projects have this layout was checked by hand (see the pull request)."""

import gzip
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(ROOT, "tools", "acd_probe.py")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import acd_probe  # noqa: E402

END = 0xFFFFFFFF
CTRL, PROGS, MAIN, MAIN_ROUTINES, LADDER, TEXT, TAGS, START, MOTOR, MAIN_TAGS, STEP, OTHER, OTHER_ROUTINES, SUB = range(1, 15)
TREE = [(CTRL, 0, "Cell"), (PROGS, CTRL, "RxProgramCollection"), (MAIN, PROGS, "Main"),
        (MAIN_ROUTINES, MAIN, "RxRoutineCollection"), (LADDER, MAIN_ROUTINES, "Ladder"), (TEXT, MAIN_ROUTINES, "Text"),
        (TAGS, CTRL, "RxTagCollection"), (START, TAGS, "Start"), (MOTOR, TAGS, "Motor"),
        (MAIN_TAGS, MAIN, "RxTagCollection"), (STEP, MAIN_TAGS, "Step"),
        (OTHER, PROGS, "Other"), (OTHER_ROUTINES, OTHER, "RxRoutineCollection"), (SUB, OTHER_ROUTINES, "Sub")]


def rec(body, magic=0xFAFA):
    return struct.pack("<HI", magic, len(body) + 6) + body


def dat(recs):
    return b"\0" * 12 + struct.pack("<I", 16) + b"".join(recs)


def obj(oid, parent, name, legacy=False):
    return rec(b"\0" * 12 + struct.pack("<III", int(legacy), oid, parent) + name.encode("utf-16-le").ljust(124, b"\0"))


def region(rid, text, raw=None):
    raw = text.encode("utf-16-le") if raw is None else raw
    return rec(b"\0" * 6 + struct.pack("<I", rid) + b"Rung NT".ljust(41, b"\0") + struct.pack("<I", len(raw)) + raw)


def links(chains):
    out = b"".join(b"\1" * 10 + struct.pack("<III", owner, this, after) for owner, ids in chains.items()
                   for this, after in zip([owner] + ids, ids + [END]))
    head = struct.pack("<HI", 0xFEFE, 22) + b"\0" * 12 + struct.pack("<I", 38)
    return b"\0" * 12 + struct.pack("<I", 16) + head + struct.pack("<HI", 0xFEFE, 6) + out


def nameless(owner, lines):
    ids = [500 + i for i in range(len(lines))]
    top = rec(b"\0" * 8 + struct.pack("<II", owner, 499) + b"\0" * 6 + b"".join(struct.pack("<I", i) for i in ids))
    # stored in another order than the source's: only the index gives the order
    return dat([top] + [rec(b"\0" * 8 + struct.pack("<II", 499, i) + b"\xff\xfe\xff" + bytes([len(t)]) + t.encode("utf-16-le"))
                        for i, t in reversed(list(zip(ids, lines)))])


def container(parts):
    data, entries = acd_probe.SIGNATURE.ljust(64, b"\0"), b""
    for name, raw in parts.items():
        raw = gzip.compress(raw)
        entries += name.encode("utf-16-le").ljust(520, b"\0") + struct.pack("<II", len(raw), len(data))
        data += raw
    return data + entries + struct.pack("<II", len(parts), 0)


def project(**other):
    parts = {"Comps.Dat": dat([obj(*x) for x in TREE]),
             "SbRegion.Dat": dat([region(102, "XIC(@%x@)OTE(@%x@);" % (STEP, MOTOR)),
                                  region(101, "XIC(@%x@)OTE(@%x@);" % (START, MOTOR)),
                                  region(103, "XIC(@%x@)NOP();" % STEP)]),
             "RegnLink.Dat": links({LADDER: [101, 102], SUB: [103]}),
             "Nameless.Dat": nameless(TEXT, ["IF Start THEN", "@%x@ := 1;" % MOTOR, "END_IF;"]),
             "QuickInfo.XML": '<X><SWVersion String="35.01"/></X>'.encode("utf-16"),
             "TagInfo.XML": '<T><Tag Name="Start"/></T>'.encode("utf-16")}
    parts.update((k.replace("_", "."), v) for k, v in other.items())
    return container(parts)


L5X = """<RSLogix5000Content SoftwareRevision="35.01"><Controller Name="Cell"><Tags><Tag Name="Start"/><Tag Name="Motor"/></Tags>
<Programs><Program Name="Main"><Routines>
<Routine Name="Ladder" Type="RLL"><RLLContent><Rung Number="0"><Text><![CDATA[XIC(Start)OTE(Motor);]]></Text></Rung>
<Rung Number="1"><Text><![CDATA[XIC(%s)OTE(Motor);]]></Text></Rung></RLLContent></Routine>
<Routine Name="Text" Type="ST"><STContent><Line Number="0"><![CDATA[IF Start THEN]]></Line>
<Line Number="1"><![CDATA[Motor := 1;]]></Line><Line Number="2"><![CDATA[END_IF;]]></Line></STContent></Routine>
</Routines></Program><Program Name="Other"><Routines><Routine Name="Sub" Type="RLL"><RLLContent>
<Rung Number="0"><Text><![CDATA[XIC(\\Main.Step)NOP();]]></Text></Rung></RLLContent></Routine></Routines></Program>
</Programs></Controller></RSLogix5000Content>"""


class AcdProbe(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def write(self, name, data):
        p = os.path.join(self.dir, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def read(self, data):
        return acd_probe.read_acd(self.write("p.ACD", data))

    def test_rungs_in_order_with_names_and_program_scope(self):
        got = self.read(project())
        self.assertEqual(got["routines"]["Main/Ladder"], ["XIC(Start)OTE(Motor);", "XIC(Step)OTE(Motor);"])
        self.assertEqual(got["routines"]["Other/Sub"], ["XIC(\\Main.Step)NOP();"])
        self.assertEqual((got["version"], got["rungs_unplaced"], got["unresolved"]), ("35.01", 0, 0))

    def test_structured_text_in_source_order(self):
        self.assertEqual(self.read(project())["st"]["Main/Text"], [["IF Start THEN", "Motor := 1;", "END_IF;"]])

    def test_comparison_with_the_export_and_a_difference_is_reported(self):
        acd = self.write("p.ACD", project())
        for name, equal in (("Step", 3), ("Stop", 2)):
            out = subprocess.run([sys.executable, "-I", PROBE, acd, self.write("p.L5X", (L5X % name).encode())],
                                 capture_output=True, text=True, check=True).stdout
            a = json.loads(out)["against_l5x"]
            self.assertEqual((a["rungs_in_l5x"], a["rungs_equal"], a["st_routines_equal"]), (3, equal, 1))
            self.assertEqual((a["tags_missing_from_object_tree"], a["tags_missing_from_taginfo"]), ([], ["Motor"]))

    def test_encrypted_rung_is_counted_and_not_shown(self):
        dats = dat([region(101, "", b"\1\xaa\x96\xaa" + b"\7" * 20), region(102, "NOP();"), region(103, "NOP();")])
        got = self.read(project(SbRegion_Dat=dats))
        self.assertEqual((got["closed_rungs"], got["routines"]["Main/Ladder"]), (1, [None, "NOP();"]))

    def test_rung_no_routine_holds_and_unknown_reference_are_counted(self):
        dats = dat([region(101, "XIC(@77@);"), region(102, "NOP();"), region(103, "NOP();"), region(104, "NOP();")])
        got = self.read(project(SbRegion_Dat=dats))
        self.assertEqual((got["rungs_unplaced"], got["unresolved"]), (1, 1))

    def test_other_files_and_layouts_are_refused(self):
        old = project(Comps_Dat=dat([obj(i, p, n, legacy=True) for i, p, n in TREE]))
        cut = bytearray(project())
        cut[-8:-4] = struct.pack("<I", 200)
        for data, why in ((b"<xml/>", "does not begin"), (old, "versions up to 23"), (bytes(cut), "does not fit")):
            with self.assertRaisesRegex(acd_probe.NotRead, why):
                self.read(data)

    def test_unpacking_is_capped(self):
        limit, acd_probe.MAX_BYTES = acd_probe.MAX_BYTES, 1000
        self.addCleanup(setattr, acd_probe, "MAX_BYTES", limit)
        with self.assertRaisesRegex(acd_probe.NotRead, "more than 1000 bytes"):
            self.read(container({"Comps.Dat": b"\0" * 5000}))


if __name__ == "__main__":
    unittest.main()
