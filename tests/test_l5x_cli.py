"""Command-line tests for the experimental L5X rung round trip (python3 -m rungstone experimental-l5x-rungs).

Kept apart from test_cli.py so that this command and the experimental PLCopen command can be merged in either
order."""

import hashlib
import os
import re
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_cli import FIX, CliBase, rs  # noqa: E402


class L5xCommandTests(CliBase):
    """No option may overwrite a file; names are escaped; the draft's sha256, the not-established names, the safety
    check paragraph and the draft marker are reported."""

    def copy(self, src, name):
        dst = os.path.join(self.tmp, name)
        shutil.copyfile(src, dst)
        return dst

    def sha(self, path):
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def src(self):
        return self.copy(os.path.join(FIX, "timers_hmi", "Fill_Station.L5X"), "Plant.L5X")

    def argv(self, src):
        return ["experimental-l5x-rungs", "roundtrip", src, "--routine", "MainProgram/MainRoutine"]

    def test_help(self):
        for argv in (["experimental-l5x-rungs"], ["experimental-l5x-rungs", "roundtrip"]):
            out, _ = self.ok(*(argv + ["--help"]))
            self.assertIn("usage: rungstone", out)

    def test_only_the_round_trip_is_offered(self):
        c, _, _ = rs("experimental-l5x-rungs", "new", "--help")
        self.assertEqual(c, 2)

    def test_doctor_runs_the_round_trip(self):
        out, _ = self.ok("doctor", "--json")
        import json
        names = [c["check"] for c in json.loads(out)["checks"]]
        self.assertIn("Self-test: experimental-l5x-rungs", names)

    def test_report_names_what_is_not_established_the_check_and_the_marker(self):
        src = os.path.join(self.tmp, "Rung.L5X")
        with open(os.path.join(FIX, "timers_hmi", "Fill_Station.L5X"), encoding="utf-8-sig") as f:
            text = f.read()
        text, n = re.subn(r"(<Text>\s*<!\[CDATA\[)", r"\1XIC(Rack:5:I.Data.0)", text, count=1)
        self.assertEqual(n, 1)
        with open(src, "w", encoding="utf-8") as f:
            f.write(text)
        c, out, err = rs(*(self.argv(src) + ["--out", os.path.join(self.tmp, "d.L5X")]))
        self.assertEqual(c, 0, err)
        self.assertIn("untested draft", out)
        self.assertIn("Not established", out)
        self.assertIn("Rack:5:I", out)
        self.assertIn("Safety I/O check:", out)
        self.assertIn("has not been shown to be free of safety data", out)
        self.assertIn("draft marker", out)

    def test_report_carries_the_sha256_and_escapes_names(self):
        src = self.src()
        out = os.path.join(self.tmp, "sha.L5X")
        c, md, err = rs(*(self.argv(src) + ["--out", out]))
        self.assertEqual(c, 0, err)
        self.assertIn("sha256 `%s`" % self.sha(out), md)
        c, _, err = rs("experimental-l5x-rungs", "roundtrip", src, "--routine", "Evil‮\x1b[31m/R",
                       "--out", os.path.join(self.tmp, "e.L5X"))
        self.assertEqual(c, 3)
        self.assertNotIn("\x1b", err)
        self.assertNotIn("‮", err)

    def test_a_safety_export_is_refused_whole(self):
        c, _, err = rs("experimental-l5x-rungs", "roundtrip", os.path.join(FIX, "estop", "Conveyor_Cell.L5X"),
                       "--routine", "MainProgram/MainRoutine", "--out", os.path.join(self.tmp, "s.L5X"))
        self.assertEqual(c, 3, err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "s.L5X")))

    def test_report_option_never_overwrites_the_source_export(self):
        src = self.src()
        before = self.sha(src)
        out = os.path.join(self.tmp, "draft_a.L5X")
        c, _, err = rs(*(self.argv(src) + ["--out", out, "-o", src]))
        self.assertEqual(c, 3, err)
        self.assertEqual(self.sha(src), before)
        self.assertFalse(os.path.exists(out))

    def test_report_option_never_overwrites_an_existing_file(self):
        report = os.path.join(self.tmp, "report.md")
        with open(report, "w") as f:
            f.write("keep")
        c, _, err = rs(*(self.argv(self.src()) + ["--out", os.path.join(self.tmp, "draft_b.L5X"), "-o", report]))
        self.assertEqual(c, 3, err)
        with open(report) as f:
            self.assertEqual(f.read(), "keep")

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks here")
    def test_report_option_never_follows_a_link(self):
        src = self.src()
        before = self.sha(src)
        link = os.path.join(self.tmp, "link.md")
        os.symlink(src, link)
        c, _, err = rs(*(self.argv(src) + ["--out", os.path.join(self.tmp, "draft_c.L5X"), "-o", link]))
        self.assertEqual(c, 3, err)
        self.assertEqual(self.sha(src), before)

    def test_report_cannot_be_the_draft(self):
        out = os.path.join(self.tmp, "same.L5X")
        c, _, err = rs(*(self.argv(self.src()) + ["--out", out, "-o", out]))
        self.assertEqual(c, 3, err)
        self.assertFalse(os.path.exists(out))

    def test_existing_draft_is_never_overwritten(self):
        out = os.path.join(self.tmp, "exists.L5X")
        with open(out, "w") as f:
            f.write("keep")
        c, _, err = rs(*(self.argv(self.src()) + ["--out", out]))
        self.assertEqual(c, 3, err)
        with open(out) as f:
            self.assertEqual(f.read(), "keep")

    def test_report_to_a_new_file_still_works(self):
        report = os.path.join(self.tmp, "fresh.md")
        self.ok(*(self.argv(self.src()) + ["--out", os.path.join(self.tmp, "draft_d.L5X"), "-o", report]))
        with open(report) as f:
            self.assertIn("untested draft", f.read())


if __name__ == "__main__":
    unittest.main()
