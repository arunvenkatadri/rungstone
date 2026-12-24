"""Twins in a graphical body: elements with the same kind, operand and connections. A network put in front of
(or between) copies of itself is what was added; the copies are not rewired.

Found by an independent review (December 2026); the fixtures in fixtures/plc/plcopen_twins/ were written for
Rungstone (README there)."""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F = os.path.join(ROOT, "fixtures", "plc", "plcopen_twins")


def cli(*args):
    p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone")] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=120)
    return p.returncode, p.stdout + p.stderr


def graph(after):
    rc, out = cli("diff", os.path.join(F, "Mix_before.xml"), os.path.join(F, after), "--json")
    res = json.loads(out[:out.rindex("}") + 1])
    (c,) = [c for c in res["routines"]["changed"] if c["routine"] == "Mix"]
    (d,) = c["graph"]
    return rc, d


class InsertedCopy(unittest.TestCase):
    def check(self, after):
        rc, d = graph(after)
        self.assertEqual(rc, 1)
        self.assertEqual(sorted(e["kind"] for e in d["elements"]["added"]), ["coil", "contact", "left_rail"])
        self.assertEqual(d["elements"]["removed"], [])
        self.assertEqual(d["elements"]["changed"], [])
        self.assertEqual(len(d["wires"]["added"]), 2, d["wires"])
        self.assertEqual(d["wires"]["removed"], [])
        self.assertEqual(d.get("moved") or [], [])
        # the two added wires join the added elements to each other
        added = set(e["element"] for e in d["elements"]["added"])
        for w in d["wires"]["added"]:
            src, dst = w.split(" -> ")
            self.assertIn(src.rsplit(".", 1)[0], added, w)
            self.assertIn(dst.rsplit(".", 1)[0], added, w)

    def test_in_front_ids_kept(self):
        self.check("Mix_inserted.xml")

    def test_between_ids_kept(self):
        self.check("Mix_inserted_middle.xml")

    def test_in_front_all_ids_renumbered(self):
        # the stored ids say nothing here (every one names another element now): twins are paired by where
        # they stand in the body
        self.check("Mix_inserted_renumbered.xml")

    def test_markdown_says_the_same(self):
        rc, out = cli("diff", os.path.join(F, "Mix_before.xml"), os.path.join(F, "Mix_inserted.xml"))
        self.assertEqual(out.count("  - added `"), 3)
        self.assertEqual(out.count("  - wire added"), 2)
        self.assertNotIn("wire removed", out)
        self.assertNotIn("moved only", out)


if __name__ == "__main__":
    unittest.main()
