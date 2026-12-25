"""Comparing saved parses (rungstone parse --json) fails closed.

A saved parse has no declaration text, no Rockwell tag data and no SimaticML start values, so an initial value,
comment, pragma, tag value or start value changed only there cannot be compared from it. Each side read from a
saved parse records what it lacks as not read: the comparison's coverage is partial, its report starts with "Not
everything was analysed", and diff, review and what-changed exit 1, also with --exit-zero (the exit code contract
in docs/no-ai-mode.md). Found by an independent review (December 2026); the fixtures in fixtures/plc/plcopen_saved/
were written for Rungstone (README there)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F = os.path.join(ROOT, "fixtures", "plc", "plcopen_saved")
COMMANDS = ("diff", "review", "what-changed")


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=300)
    return p.returncode, p.stdout, p.stderr


def as_json(out):
    return json.loads(out[out.index("{"):out.rindex("}") + 1])


def save(tmp, src, name):
    rc, out, err = cli("parse", src, "--json")
    assert rc == 0, err
    p = os.path.join(tmp, name)
    with open(p, "w") as f:
        f.write(out)
    return p


class SavedPlcopen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exports = [os.path.join(F, "Dosing_%s.xml" % s) for s in ("before", "after")]
        cls.saved = [save(cls.tmp.name, x, os.path.basename(x)[:-4] + ".json") for x in cls.exports]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exports_show_the_initial_value_and_are_complete(self):
        rc, out, err = cli("diff", *(self.exports + ["--json"]))
        self.assertEqual(rc, 1)
        res = as_json(out)
        self.assertEqual(res["coverage"]["status"], "complete")
        (d,) = res["declarations"]
        self.assertEqual([(h["old"][0]["text"].strip(), h["new"][0]["text"].strip()) for h in d["hunks"]],
                         [("Max_Shots : INT := 12;", "Max_Shots : INT := 20;")])
        rc, out, err = cli("diff", *(self.exports + ["--exit-zero"]))
        self.assertEqual(rc, 0)   # everything was read: --exit-zero applies

    def test_every_command_fails_closed(self):
        for cmd in COMMANDS:
            for extra in ([], ["--json"], ["--exit-zero"], ["--json", "--exit-zero"]):
                rc, out, err = cli(cmd, *(self.saved + extra))
                self.assertEqual(rc, 1, (cmd, extra, err, out[:400]))
                if cmd != "what-changed":   # what-changed says it in its report (Could not read or compare)
                    self.assertIn("not everything was analysed", err, (cmd, extra))

    def test_coverage_is_partial_with_each_side_counted(self):
        for cmd in ("diff", "review"):
            rc, out, err = cli(cmd, *(self.saved + ["--json"]))
            res = as_json(out)
            self.assertEqual(res["coverage"]["status"], "partial", cmd)
            self.assertEqual(res["coverage"]["items_not_read"], 2, cmd)
            items = sorted((side, x["file"], x["item"]) for side, xs in res["not_read"].items() for x in xs)
            self.assertEqual(items, [("new", "Dosing_after.xml", "Dosing_after.xml declarations"),
                                     ("old", "Dosing_before.xml", "Dosing_before.xml declarations")], cmd)
            for x in res["not_read"]["old"] + res["not_read"]["new"]:
                self.assertIn("saved parse", x["reason"])
                self.assertIn("initial values", x["reason"])
        rc, out, err = cli("diff", *self.saved)
        self.assertIn("**Not everything was analysed.** 2 file(s) or object(s) were not read", out)

    def test_what_changed_lists_both_as_read_in_part(self):
        rc, out, err = cli("what-changed", *self.saved)
        self.assertIn("Could not read or compare: **2** item(s) (0 file(s) not read, 2 read in part", out)
        rc, out, err = cli("what-changed", *(self.saved + ["--json"]))
        res = as_json(out)
        gaps = [g for g in res["gaps"] if "saved parse" in g["why"] and g["kind"] != "never_compared"]
        self.assertEqual(sorted((g["kind"], g["side"]) for g in gaps),
                         [("partly_read", "after"), ("partly_read", "before")])

    def test_one_saved_side_is_named_alone(self):
        rc, out, err = cli("diff", self.saved[0], self.exports[1], "--json", "--exit-zero")
        self.assertEqual(rc, 1)
        res = as_json(out)
        self.assertEqual(res["coverage"]["items_not_read"], 1)
        self.assertEqual([x["file"] for x in res["not_read"]["old"]], ["Dosing_before.xml"])
        self.assertEqual(res["not_read"]["new"], [])


class SavedTagValues(unittest.TestCase):
    """Rockwell tag data and SimaticML start values are not in a saved parse either."""

    def check(self, before, after, what):
        with tempfile.TemporaryDirectory() as d:
            saved = [save(d, before, "a.json"), save(d, after, "b.json")]
            rc, out, err = cli("diff", *(saved + ["--json", "--exit-zero"]))
        self.assertEqual(rc, 1, err)
        res = as_json(out)
        self.assertEqual(res["coverage"]["status"], "partial")
        items = res["not_read"]["old"] + res["not_read"]["new"]
        self.assertEqual(len(items), 2)
        for x in items:
            self.assertTrue(x["item"].endswith(what), x)
            self.assertIn("saved parse", x["reason"])

    def test_rockwell(self):
        self.check(os.path.join(ROOT, "fixtures", "plc", "tag_data", "v1", "Mixer.L5X"),
                   os.path.join(ROOT, "fixtures", "plc", "tag_data", "v2", "Mixer.L5X"), " tag data")

    def test_simaticml(self):
        s = os.path.join(ROOT, "fixtures", "plc", "siemens_db_start_values")
        self.check(os.path.join(s, "DB_Line_before.xml"), os.path.join(s, "DB_Line_plain.xml"), " start values")


if __name__ == "__main__":
    unittest.main()
