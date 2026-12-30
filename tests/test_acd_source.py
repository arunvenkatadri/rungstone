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
STANDARD = [p["name"] for p in PAIRS]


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

    def changed(self, name, member, edit):
        """The small file with one member edited."""
        parts = acd.members(small(name))
        names = {"quickinfo.xml": "QuickInfo.XML", "comps.dat": "Comps.Dat", "sbregion.dat": "SbRegion.Dat",
                 "regnlink.dat": "RegnLink.Dat", "nameless.dat": "Nameless.Dat"}
        parts[member] = edit(parts[member])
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
        self.assertEqual(total, 1375)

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
            t = b[2:].decode("utf-16-le").replace("v35.03", "v" + v)
            return b"\xff\xfe" + (t.replace('ProductCode="168"', 'ProductCode="%d"' % code) if code else t).encode("utf-16-le")
        return self.changed("aoi_lab", "quickinfo.xml", edit)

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

    def test_each_sign_of_safety_alone(self):
        def level(b):
            return b.replace(' MinorRevision'.encode("utf-16-le"), b"").replace(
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
