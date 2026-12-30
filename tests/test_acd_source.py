"""The experimental .ACD input: what is read equals the .L5X export of the same project, what is not read is named every
time, and a file that does not add up is refused (fixtures/plc/acd/README.md says where the files come from)."""

import collections
import gzip
import json
import os
import random
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("tools", os.path.join("skills", "rungstone-plc", "scripts")):
    sys.path.insert(0, os.path.join(ROOT, d))
import acd_reduce as ar  # noqa: E402
import acd_source as acd  # noqa: E402
import diff_exports as de  # noqa: E402
import review_change as rc  # noqa: E402

HERE = os.path.join(ROOT, "fixtures", "plc", "acd")
with open(os.path.join(HERE, "originals.json"), encoding="utf-8") as _f:
    PAIRS = json.load(_f)["pairs"]
STANDARD = [p["name"] for p in PAIRS if p["name"] != "safety_example"]


def small(name):
    with open(os.path.join(HERE, name + ".ACD"), "rb") as f:
        return f.read()


def export(name):
    with gzip.open(os.path.join(HERE, name + ".L5X.gz")) as f:
        return f.read()


def rs(*args):
    p = subprocess.run([sys.executable, "-m", "rungstone"] + list(args), cwd=ROOT, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, universal_newlines=True)
    return p.returncode, p.stdout, p.stderr


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t.name

    def put(self, name, data):
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def pair(self, name):
        return self.put(name + ".ACD", small(name)), self.put(name + ".L5X", export(name))

    def diff(self, a, b, untested=False, allow=()):
        with acd.reading((a, b), untested):
            return de.run_inputs(a, b, list(allow), 1)

    def refused(self, data, why, untested=False):
        with self.assertRaises(acd.NotRead) as e:
            acd.decode(data, untested)
        self.assertRegex(str(e.exception), why)

    def changed(self, name, member, edit=None):
        """The small file with one member edited, or several ({member: edit})."""
        parts = acd.members(small(name))
        names = {"quickinfo.xml": "QuickInfo.XML", "comps.dat": "Comps.Dat", "sbregion.dat": "SbRegion.Dat",
                 "regnlink.dat": "RegnLink.Dat", "nameless.dat": "Nameless.Dat", "version.log": "Version.Log"}
        for m, f in (member if edit is None else {member: edit}).items():
            parts[m] = f(parts[m])
        return ar.container(dict((names[k], v) for k, v in parts.items()))


class SameAsTheExport(Base):
    """Permanent: an .ACD compared with an .L5X of the same project gives no logic difference."""
    def test_every_pair_every_way_round(self):
        for name in STANDARD:
            a, x = self.pair(name)
            for old, new in ((a, x), (x, a), (a, a)):
                with self.subTest(pair=name, old=old[-3:], new=new[-3:]):
                    res = self.diff(old, new)
                    self.assertEqual([res["routines"][k] for k in ("added", "removed", "changed")], [[], [], []])
                    self.assertFalse([k for k, v in res["summary"].items() if v and k != "not_read"], res["summary"])
                    self.assertEqual(res["coverage"]["status"], "partial")
                    self.assertEqual(rc.review(res)["questions"], [])

    def test_the_text_is_that_of_the_export(self):
        total = 0
        for p in PAIRS:
            with self.subTest(pair=p["name"]):
                got = acd.decode(small(p["name"]))
                self.assertEqual(got["version"], p["version"])
                bad, same = ar.differences(got, export(p["name"]))
                self.assertEqual(bad, [])
                total += same
        self.assertEqual(total, 1544)

    def test_every_tested_version_has_a_pair(self):
        self.assertEqual(sorted(set(p["version"] for p in PAIRS)), sorted(acd.TESTED))

    def test_a_change_shows_as_it_does_between_exports(self):
        a, x = self.pair("golf_ball")
        text = export("golf_ball").decode("utf-8")
        with_change = text.replace("Feeder_Motion_Storage := ", "Feeder_Motion_Storage := NOT ", 1)
        self.assertNotEqual(text, with_change)
        y = self.put("new/golf_ball.L5X", with_change.encode("utf-8"))
        from_acd, from_export = self.diff(a, y), de.run_inputs(x, y, [], 1)
        self.assertEqual(len(from_acd["routines"]["changed"]), 1)
        def shown(res):
            return [dict((k, v) for k, v in c.items() if k != "file") for c in res["routines"]["changed"]]
        self.assertEqual(shown(from_acd), shown(from_export))
        self.assertTrue(rc.review(from_acd)["questions"])


class SaysWhatIsNotRead(Base):
    def test_named_every_time(self):
        a, x = self.pair("with_aoi")
        for cmd in ("diff", "review"):
            for old, new in ((a, x), (x, a), (a, a)):
                with self.subTest(cmd=cmd, old=old[-3:], new=new[-3:]):
                    code, out, err = rs(cmd, old, new, "--exit-zero")
                    self.assertEqual(code, 1, err)        # never 0: something was not read
                    plain = out.replace("\\", "")
                    for part in acd.NOT_READ:
                        self.assertIn(part, plain)
                    self.assertIn("Experimental .ACD input: logic only", out)
                    self.assertIn("save each version as .L5X", plain)
                    self.assertIn("FBDRoutine", out)
                    self.assertIn("SequentialFunctionChart", out)

    def test_a_change_an_acd_does_not_give_is_not_shown_and_named(self):
        a, _ = self.pair("golf_ball")
        x = export("golf_ball").decode("utf-8").replace("<Tags>", '<Tags>\n<Tag Name="NewOne" TagType="Base" '
                                                        'DataType="BOOL" ExternalAccess="Read/Write"/>', 1)
        res = self.diff(a, self.put("golf_ball.L5X", x.encode("utf-8")))
        self.assertEqual(res["summary"]["tags_added"], 0)
        self.assertIn("ladder rungs and structured text are the only parts compared", " ".join(map(str, res["not_compared"])))

    def test_only_diff_and_review_of_a_named_file(self):
        a, _ = self.pair("aoi_lab")
        for args in (("parse", a), ("check", a), ("what-changed", a, a)):
            code, out, err = rs(*args)
            self.assertNotEqual(code, 0, args)
            self.assertNotIn("LabAccumulator", out + err)
        self.put("old/P.ACD", small("aoi_lab"))
        self.put("new/P.ACD", small("cicd_example"))
        code, out, _ = rs("diff", os.path.join(self.tmp, "old"), os.path.join(self.tmp, "new"))
        self.assertEqual(code, 3)
        self.assertNotIn("Experimental .ACD", out)

    def test_ladder_page(self):
        a, _ = self.pair("simple_example")
        x = export("simple_example").decode("utf-8")
        page = os.path.join(self.tmp, "p.html")
        code, _, err = rs("diff", a, self.put("simple_example.L5X", x.replace("MOVE(40,Step)", "MOVE(50,Step)").encode()),
                          "--ladder-html", page)
        self.assertEqual(code, 1, err)
        with open(page, encoding="utf-8") as f:
            self.assertIn("logic only", f.read())


class Refuses(Base):
    def nothing(self, a, b, why, *flags):
        for cmd in ("diff", "review"):
            code, out, err = rs(cmd, a, b, *flags)
            self.assertEqual(code, 3, err)
            self.assertIn("Nothing was compared", out)
            self.assertRegex(out.replace("\\", ""), why)
            self.assertNotIn("Traceback", err)

    def version(self, v, code=None):
        def edit(b):
            t = b[2:].decode("utf-16-le").replace("v35.03", "v" + v).replace('MajorRevision="35"', 'MajorRevision="%s"' % v[:2])
            return b"\xff\xfe" + (t.replace('ProductCode="168"', 'ProductCode="%d"' % code) if code else t).encode("utf-16-le")
        return self.changed("aoi_lab", {"quickinfo.xml": edit, "version.log": lambda b: b.replace(b"V35.03.", b"V%s." % v.encode())})

    def test_untested_version_and_controller(self):
        _, x = self.pair("aoi_lab")
        for data, what in ((self.version("33.01"), "33.01"), (self.version("38.00"), "38.00"),
                           (self.version("35.03", 999), "product code 999")):
            a = self.put("new.ACD", data)
            self.nothing(a, x, "not tested with .*%s.*--acd-untested" % what)
            code, out, err = rs("diff", "--acd-untested", a, x)
            self.assertEqual(code, 1, err)
            self.assertIn("**Untested.**", out)
            self.assertIn(what, out)
            self.assertIn("0 routine(s) changed", out)

    def test_safety_project(self):
        a, x = self.pair("safety_example")
        self.nothing(a, x, "safety controller .*mark of a safety program.*save|safety controller")
        self.nothing(x, a, "safety level", "--acd-untested")

    def test_each_sign_of_safety_alone(self):
        def level(b):
            return b.replace(
                ' ProductCode="168"'.encode("utf-16-le"), ' ProductCode="168" SilLevel="SIL2"'.encode("utf-16-le"))
        self.assertIn("safety level (SIL2)", acd.decode(self.changed("aoi_lab", "quickinfo.xml", level))["safety"][0])
        self.assertTrue(acd.decode(self.version("35.03", 215))["safety"])

        def mark(b):
            out = []
            for r in acd.records(b, "comps.dat", False):
                r = bytearray(r)
                if r[24:46] == "MainProgram".encode("utf-16-le"):
                    r[377] = 6
                out.append(ar.framed(r))
            return ar.database(out)
        self.assertIn("mark of a safety program", acd.decode(self.changed("aoi_lab", "comps.dat", mark))["safety"][0])

        def instruction(b):
            return self.rungs(b, lambda t: t.replace("OTE(", "DCS("))
        a = self.put("i.ACD", self.changed("with_aoi", "sbregion.dat", instruction))
        self.nothing(a, a, "safety instruction DCS")

        def name(b):
            return b.replace("STRoutine".encode("utf-16-le"), "SafetyDoo".encode("utf-16-le"))
        a = self.put("n.ACD", self.changed("with_aoi", "comps.dat", name))
        self.nothing(a, a, "names suggest safety functions: SafetyDoo")
        self.assertEqual(rs("diff", a, a, "--allow-suspected", "SafetyDoo")[0], 1)

    def rungs(self, b, edit):
        return ar.database([ar.rung_record(acd.u32(r, 6), edit(bytes(r[55:]).decode("utf-16-le")).encode("utf-16-le"))
                            for r in acd.records(b, "sbregion.dat")])

    def test_what_does_not_add_up(self):
        def chains(edit):
            def f(b):
                orders = acd.chains(b)
                edit(max(orders.values(), key=len))
                return ar.link_database(sorted(orders.items()))
            return f

        def count(at, by):
            return lambda b: b[:at] + struct.pack("<I", acd.u32(b, at) + by) + b[at + 4:]

        def third_text(b):        # a pending edit: the second text of a routine names a line
            out = []
            for r in acd.records(b, "nameless.dat"):
                r = bytearray(r)
                if acd.u16(r, 16) == 2003 and acd.u16(r, 32) != 1:
                    struct.pack_into("<H", r, 32, 1)
                out.append(ar.framed(r))
            return ar.database(out)

        name = "with_aoi"
        for member, edit, why in (
                ("sbregion.dat", lambda b: self.rungs(b, lambda t: t.replace("@", "@0", 1)), "unknown form|not in the file"),
                ("sbregion.dat", lambda b: self.rungs(b, lambda t: "XIC(@0badbad0@)" + t), "not in the file .number 0badbad0"),
                ("sbregion.dat", lambda b: self.rungs(b, lambda t: t.replace("(", "\u202e", 1)), "not a whole rung"),
                ("sbregion.dat", lambda b: self.rungs(b, lambda t: t.replace(";", "")), "not a whole rung"),
                ("sbregion.dat", count(20, 1), "declares \\d+ records and holds"),
                ("nameless.dat", count(20, -1), "declares \\d+ records and holds"),
                ("regnlink.dat", count(24, 1), "declares \\d+ links and holds"),
                ("sbregion.dat", count(8, 5), "declares a length|unknown form|do not end"),
                ("regnlink.dat", chains(lambda o: o.pop()), "belong to no routine"),
                ("regnlink.dat", chains(lambda o: o.append(0x123456)), "\\d+ rungs in its order and \\d+ in the file"),
                ("nameless.dat", third_text, "stored in an unknown form"),
                ("comps.dat", lambda b: b[:-600], "declares a length")):
            with self.subTest(member=member, why=why):
                self.refused(self.changed(name, member, edit), why)

    def retyped(self, name, routine, kind):
        """The small file with the type of one routine changed."""
        def edit(b):
            out = []
            for r in acd.records(b, "comps.dat", False):
                r = bytearray(r)
                if bytes(r[24:148]).decode("utf-16-le", "replace").split("\0")[0] == routine:
                    struct.pack_into("<H", r, 210, kind)
                out.append(ar.framed(r))
            return ar.database(out)
        data = self.changed(name, "comps.dat", edit)
        self.assertNotEqual(data, small(name))
        return data

    def test_every_logic_text_is_claimed_by_one_routine_of_its_kind(self):
        st, rll = "StructuredTextRoutine", "MainRoutine"
        # structured text under a routine that says ladder, function blocks or a chart: 19 lines nothing would show
        for kind in (acd.RLL, acd.FBD, acd.SFC):
            with self.subTest(structured_text_as=kind):
                self.refused(self.retyped("simple_example", st, kind), "structured text .*no structured text routine|has no entry", True)
        a = self.put("lost.ACD", self.retyped("simple_example", st, acd.RLL))
        self.nothing(a, a, "structured text that belongs to no structured text routine")
        # the mirror: ladder under a routine that says something else
        for kind in (acd.FBD, acd.SFC, acd.ST):
            with self.subTest(ladder_as=kind):
                self.refused(self.retyped("with_aoi", rll, kind), "is no ladder routine but has rungs", True)

        def records(b, edit):
            return ar.database([ar.framed(r) for r in edit([bytearray(r) for r in acd.records(b, "nameless.dat")])])

        def moved(kind, to):
            def f(b):
                def edit(rs):
                    struct.pack_into("<I", [r for r in rs if acd.u16(r, 16) == kind][0], 8, to)
                    return rs
                return records(b, edit)
            return f

        def loose_line(b):      # one more line that no list names
            def edit(rs):
                extra = bytearray([r for r in rs if acd.u16(r, 16) == 2001][0])
                struct.pack_into("<II", extra, 8, 0x7001, 0x7002)
                return rs + [extra]
            return records(b, edit)

        def two_bodies(b):      # one routine, two bodies
            def edit(rs):
                extra = bytearray([r for r in rs if acd.u16(r, 16) == 2005][0])
                struct.pack_into("<I", extra, 12, 0x7002)
                return rs + [extra]
            return records(b, edit)

        def twice(b):           # one line in the lists of two texts
            def edit(rs):
                lists = [r for r in rs if acd.u16(r, 16) == 2002 and acd.u16(r, 24)]
                struct.pack_into("<I", lists[1], 26, acd.u32(lists[0], 26))
                return rs
            return records(b, edit)
        for what, name, edit, why in (
                ("a body whose routine is gone", "with_aoi", moved(2005, 0x7001), "texts where one is expected"),
                ("a line in no list", "with_aoi", loose_line, "structured text that belongs to no"),
                ("two bodies", "with_aoi", two_bodies, "has 2 texts where one is expected"),
                ("a line claimed twice", "simple_example", twice, "are not all in its list")):
            with self.subTest(what):
                self.refused(self.changed(name, "nameless.dat", edit), why, True)

        def shared(b):          # a rung in the order of two routines
            orders = acd.chains(b)
            full = sorted((o for o in orders if orders[o]), key=lambda o: len(orders[o]))
            orders[full[0]] = orders[full[0]][:-1] + orders[full[1]][:1]
            return ar.link_database(sorted(orders.items()))
        self.refused(self.changed("simple_example", "regnlink.dat", shared), "belongs to two routines|belong to no routine", True)

    def test_a_deleted_line_is_no_logic(self):
        """Studio 5000 keeps emptied lines of deleted text under the project's Recycling Bin."""
        def bin_line(text):
            def nameless(b):
                r = bytearray(28)
                struct.pack_into("<IIH", r, 8, 0x7001, 0x7002, 2001)
                r[24:28] = b"\xff\xfe\xff" + bytes([len(text)])
                return ar.database([ar.framed(x) for x in acd.records(b, "nameless.dat")] +
                                   [ar.framed(bytes(r) + text.encode("utf-16-le"))])
            return self.changed("with_aoi", {"nameless.dat": nameless, "comps.dat": lambda b: ar.database(
                [ar.framed(x) for x in acd.records(b, "comps.dat", False)] +
                [ar.comps_record(0x7001, 0, "Recycling Bin".encode("utf-16-le"))])})
        self.assertEqual(acd.decode(bin_line("")), acd.decode(small("with_aoi")))
        self.refused(bin_line("a := 1;"), "structured text that belongs to no")

    def test_unknown_marks_of_a_rung(self):
        for at in (18, 30, 50):
            def mark(b):
                rs = [bytearray(r) for r in acd.records(b, "sbregion.dat")]
                rs[0][at] = 1
                return ar.database([ar.framed(r) for r in rs])
            self.refused(self.changed("with_aoi", "sbregion.dat", mark), "a rung has a mark this reader does not know", True)

        def edited(kind, tail=b"RUNG_EDIT_TYPE"):
            def f(b):
                rs = [bytes(r) for r in acd.records(b, "sbregion.dat")]
                body = b"\3" + b"\0" * 11 + b"RUNG" + b"\0" * 24 + tail + struct.pack("<I", kind) + b"\0" * 16
                ast = rs[0][:10] + b"REGION AST".ljust(41, b"\0") + struct.pack("<I", len(body)) + body
                return ar.database([ar.framed(r) for r in rs + [ast]])
            return self.changed("with_aoi", "sbregion.dat", f)
        self.assertEqual(acd.decode(edited(2)), acd.decode(small("with_aoi")))      # the value in every file known
        for data in (edited(1), edited(3), edited(2, b"RUNG_SOMETHING")):
            self.refused(data, "edit type", True)

    def test_the_version_is_given_three_times(self):
        def quick(old, new):
            return {"quickinfo.xml": lambda b: b.replace(old.encode("utf-16-le"), new.encode("utf-16-le"))}
        for edit in (quick("v35.03", "v34.01"), quick("v35.03", "v35.04"), quick('MajorRevision="35"', 'MajorRevision="30"'),
                     quick('MajorRevision="35"', ""), {"version.log": lambda b: b.replace(b"V35.03", b"V30.00")},
                     {"version.log": lambda b: b.replace(b"V35.03", b"")}):
            for untested in (False, True):
                self.refused(self.changed("aoi_lab", edit), "does not give one version", untested)

    def test_a_very_long_rung_is_refused_or_compared_in_bounded_time(self):
        def long(n):
            left = ["NOP()" * (n // 5)]
            return self.changed("with_aoi", "sbregion.dat", lambda b: self.rungs(b, lambda t: (left.pop() if left else "") + t))
        self.refused(long(acd.MAX_RUNG), "size caps", True)
        a, b = self.put("a.ACD", long(acd.MAX_RUNG - 500)), self.put("b.ACD", small("with_aoi"))
        t = time.process_time()
        self.assertEqual(len(self.diff(a, b)["routines"]["changed"]), 1)
        self.assertLess(time.process_time() - t, 30)

    def test_container(self):
        data = small("with_aoi")
        self.refused(b"", "does not begin")
        self.refused(b"PK\3\4" + data, "does not begin")
        self.refused(data[:-1], ".")
        at = data.index(b"\x1f\x8b") + 40
        self.refused(data[:at] + bytes([data[at] ^ 1]) + data[at + 1:], "does not unpack|ends too early")
        a = self.put("cut.ACD", data[:3000])
        self.nothing(a, a, "refused")

    def test_two_objects_with_one_number_and_a_lost_parent(self):
        def twice(b):
            r = [ar.framed(x) for x in acd.records(b, "comps.dat", False)]
            return ar.database(r + r[-1:])

        def orphan(b):
            r = [ar.framed(x) for x in acd.records(b, "comps.dat", False)]
            return ar.database(r + [ar.comps_record(0x7001, 0x7777, "A".encode("utf-16-le"))])
        self.refused(self.changed("with_aoi", "comps.dat", twice), "two objects with one number")
        self.refused(self.changed("with_aoi", "comps.dat", orphan), "not in the file")

    def test_size_caps(self):
        self.refused(self.changed("empty", "comps.dat", lambda b: b"\0" * (acd.MAX_KEPT + 1)), "size cap")
        self.refused(self.changed("with_aoi", "sbregion.dat", lambda b: self.rungs(b, lambda t: "NOP()" * 60000 + t)),
                     "size caps")
        self.refused(self.changed("with_aoi", "sbregion.dat", lambda b: self.rungs(b, lambda t: "NOP()" * 13000 + t)),
                     "size caps")


def mutate(rnd, b):
    b, k = bytearray(b), rnd.randrange(6)
    i, j, n = rnd.randrange(len(b)), rnd.randrange(len(b)), rnd.randrange(1, 200)
    if k == 0:
        return bytes(b[:i])
    if k == 1:
        for _ in range(rnd.choice((1, 1, 2, 8, 64))):
            b[rnd.randrange(len(b))] = rnd.randrange(256)
    elif k == 2:
        b[i:i + 4] = rnd.choice((b"\xff" * 4, b"\0" * 4, b"\1\0\0\0", b"\xff\xff\xff\x7f"))
    elif k == 3:
        del b[i:i + n]
    elif k == 4:
        b[i:i + n] = b[j:j + n]
    else:
        b[i] ^= 1 << rnd.randrange(8)
    return bytes(b)


class Fuzz(Base):
    """Truncated and corrupted files with fixed seeds: read as before, or a clean refusal, and never another exception."""
    FILES = ("with_aoi", "cicd_example", "converter_test")

    def test_damaged_files_never_give_other_logic(self):
        seen = collections.Counter()
        for name in self.FILES:
            rnd, data = random.Random(name), small(name)
            want = acd.decode(data)
            for _ in range(400):
                try:
                    self.assertEqual(acd.decode(mutate(rnd, data), True), want)     # every packed part has a checksum
                    seen["same"] += 1
                except acd.NotRead:
                    seen["refused"] += 1
        self.assertGreater(seen["refused"], 600)

    def test_damaged_content_is_refused_or_read_without_a_crash(self):
        seen, slowest = collections.Counter(), 0
        for name in self.FILES:
            rnd, parts = random.Random(name + "2"), acd.members(small(name))
            for _ in range(500):
                m = rnd.choice(sorted(parts))
                data = ar.container(dict(parts, **{m: mutate(rnd, parts[m])}))
                t = time.time()
                try:
                    acd.decode(data, True)
                    seen["read"] += 1
                except acd.NotRead:
                    seen["refused"] += 1
                slowest = max(slowest, time.time() - t)
        self.assertGreater(seen["refused"], 700)
        self.assertLess(slowest, 10)

    def test_what_is_still_read_goes_through_the_comparison(self):
        rnd, parts = random.Random(7), acd.members(small("cicd_example"))
        done = 0
        _, x = self.pair("cicd_example")
        while done < 25:
            bad = ar.container(dict(parts, **{"sbregion.dat": mutate(rnd, parts["sbregion.dat"])}))
            try:
                acd.decode(bad)
            except acd.NotRead:
                continue
            done += 1
            res = self.diff(self.put("m.ACD", bad), x)
            de.to_markdown(res, "a", "b")
            rc.review(res)


if __name__ == "__main__":
    unittest.main()
