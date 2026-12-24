"""Comparing two saved parses (rungstone parse --json) names what a saved parse does not hold.

A saved parse has no declaration text, so an initial value, comment or pragma written in a declaration cannot be
compared from it. Found by an independent review (December 2026); the fixtures in fixtures/plc/plcopen_saved/ were
written for Rungstone (README there)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F = os.path.join(ROOT, "fixtures", "plc", "plcopen_saved")


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=120)
    return p.returncode, p.stdout + p.stderr


def as_json(out):
    return json.loads(out[out.index("{"):out.rindex("}") + 1])


class SavedParse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.saved = []
        for side in ("before", "after"):
            rc, out = cli("parse", os.path.join(F, "Dosing_%s.xml" % side), "--json")
            p = os.path.join(cls.tmp.name, "%s.json" % side)
            with open(p, "w") as f:
                f.write(out)
            cls.saved.append(p)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exports_show_the_initial_value(self):
        rc, out = cli("diff", os.path.join(F, "Dosing_before.xml"), os.path.join(F, "Dosing_after.xml"), "--json")
        self.assertEqual(rc, 1)
        (d,) = as_json(out)["declarations"]
        self.assertEqual([(h["old"][0]["text"].strip(), h["new"][0]["text"].strip()) for h in d["hunks"]],
                         [("Max_Shots : INT := 12;", "Max_Shots : INT := 20;")])

    def test_saved_parses_say_declarations_were_not_read(self):
        rc, out = cli("diff", *(self.saved + ["--json"]))
        res = as_json(out)
        self.assertEqual(res["declarations"], [])
        notes = [x for x in res["not_compared"] if "declarations were not read" in x]
        self.assertEqual([n.split(":", 1)[0] for n in notes],
                         ["In the old version, Dosing_before.xml", "In the new version, Dosing_after.xml"])
        for n, s in zip(notes, ("before.json", "after.json")):
            self.assertIn("a parse_project JSON, %s" % s, n)
            self.assertIn("initial value", n)
        for cmd in ("diff", "review"):
            rc, out = cli(cmd, *self.saved)
            self.assertEqual(out.count("declarations were not read"), 2, (cmd, out[:600]))

    def test_what_changed_counts_them_as_read_in_part(self):
        rc, out = cli("what-changed", *self.saved)
        self.assertEqual(rc, 1, out[:800])   # something could not be compared: a person looks
        self.assertIn("Could not read or compare: **2** item(s) (0 file(s) not read, 2 read in part", out)
        self.assertEqual(out.count("which holds no declaration text (initial values, comments, pragmas)"), 2)
        self.assertNotIn("declarations were not read", out)   # listed once, under Read in part
        rc, out = cli("what-changed", *(self.saved + ["--json"]))
        gaps = [g for g in as_json(out)["gaps"] if "saved parse" in g["why"]]
        self.assertEqual([(g["kind"], g["side"]) for g in gaps], [("partly_read", "before"), ("partly_read", "after")])

    def test_one_saved_side_is_named_alone(self):
        rc, out = cli("diff", self.saved[0], os.path.join(F, "Dosing_after.xml"), "--json")
        notes = [x for x in as_json(out)["not_compared"] if "declarations were not read" in x]
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("In the old version"))


if __name__ == "__main__":
    unittest.main()
