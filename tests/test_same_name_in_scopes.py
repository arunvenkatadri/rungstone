"""A tag name that several scopes declare (two programs each with a Level) must not be answered for one of them
as if it were the only one: logic_trace, and the readers and removed names that diff_exports and change_report list."""

import itertools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
TRACE = os.path.join(ROOT, "skills", "rungstone-ops", "scripts", "logic_trace.py")

POU = "PROGRAM %s\nVAR\n  Level : REAL;\n  Out : REAL;\nEND_VAR\nLevel := %s;\nOut := Level;\nEND_PROGRAM\n"


def l5x(programs):
    """A minimal L5X: {program: (tags, rungs)}."""
    out = []
    for name, (tags, rungs) in sorted(programs.items()):
        out.append('<Program Name="%s" MainRoutineName="Main"><Tags>%s</Tags><Routines><Routine Name="Main" Type="RLL">'
                   '<RLLContent>%s</RLLContent></Routine></Routines></Program>' % (
                       name, "".join('<Tag Name="%s" TagType="Base" DataType="BOOL"/>' % t for t in tags),
                       "".join('<Rung Number="%d" Type="N"><Text><![CDATA[%s]]></Text></Rung>' % x
                               for x in enumerate(rungs))))
    return ('<?xml version="1.0" encoding="UTF-8"?><RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.00" '
            'TargetName="C" TargetType="Controller"><Controller Use="Target" Name="C" ProcessorType="1756-L83E">'
            '<DataTypes/><Tags/><Programs>%s</Programs></Controller></RSLogix5000Content>' % "".join(out))


class SameNameInScopes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.mixer = self.write("Mixer.st", POU % ("Mixer", "1.0"))
        self.filler = self.write("Filler.st", POU % ("Filler", "2.0"))

    def write(self, name, text):
        p = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def run_json(self, script, *args):
        r = subprocess.run([sys.executable, script] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=120)
        self.assertNotIn("Traceback", r.stderr)
        return json.loads(r.stdout)

    def trace(self, files, tag):
        out = self.run_json(TRACE, "--plc", *(list(files) + ["--tag", tag]))
        return out, out["traces"][0]

    def test_no_tag_is_picked_in_any_order(self):
        third = self.write("Aaa.st", "PROGRAM Aaa\nVAR\n  Other : REAL;\nEND_VAR\nOther := Mixer.Level;\nEND_PROGRAM\n")
        inputs = list(itertools.permutations([self.mixer, self.filler])) + [[self.tmp]] + \
            list(itertools.permutations([self.mixer, self.filler, third]))
        for files in inputs:
            for tag in ("Level", "LEVEL", "lev el"):
                with self.subTest(files=files, tag=tag):
                    out, t = self.trace(files, tag)
                    self.assertEqual(t["match"], "ambiguous")
                    self.assertEqual(t["candidates"], ["Filler.Level", "Mixer.Level"])
                    self.assertIn('--tag "Filler.Level"', t["hint"])
                    self.assertNotIn("writers", t)
                    self.assertNotIn("tag", t)
                    self.assertEqual(out["coverage"]["status"], "partial")
                    self.assertEqual(out["coverage"]["tags_ambiguous"], 1)

    def test_each_candidate_can_be_asked_for(self):
        for name in ("Filler.Level", "Mixer.Level"):
            out, t = self.trace([self.mixer, self.filler], name)
            self.assertEqual((t["tag"], t["match"], out["coverage"]["status"]), (name, "exact", "complete"))
            self.assertEqual(len(t["writers"]), 1)

    def test_one_scope_only_is_unchanged(self):
        out, t = self.trace([self.mixer], "Level")
        self.assertEqual((t["tag"], t["match"], out["coverage"]["status"]), ("Mixer.Level", "exact (scoped)", "complete"))
        self.assertNotIn("also_named", t)

    def test_a_global_tag_names_the_scoped_ones(self):
        gvl = self.write("GVL.st", "VAR_GLOBAL\n  Level : REAL;\nEND_VAR\n")
        out, t = self.trace([gvl, self.mixer], "Level")
        self.assertEqual((t["tag"], t["match"], t["also_named"]), ("Level", "exact", ["Mixer.Level"]))

    def test_readers_of_the_same_local_changed_in_two_programs(self):
        for d, a, b in (("old", "1.0", "2.0"), ("new", "3.0", "4.0")):
            self.write(d + "/Mixer.st", POU % ("Mixer", a))
            self.write(d + "/Filler.st", POU % ("Filler", b))
        res = self.run_json(os.path.join(PLC, "diff_exports.py"), os.path.join(self.tmp, "old"),
                            os.path.join(self.tmp, "new"))
        hit = [x for x in res["affects"] if x["tag"] == "Level"][0]
        self.assertEqual(hit["read_by"], ["Filler line 7", "Mixer line 7"])

    def test_a_removed_program_tag_is_not_still_used_by_another_program(self):
        filler = (["Level", "b"], ["XIC(Level)OTE(b);"])
        old = self.write("old.L5X", l5x({"Filler": filler, "Mixer": (["Level", "a"], ["XIC(Level)OTE(a);"])}))
        clean = self.write("clean.L5X", l5x({"Filler": filler, "Mixer": (["a"], ["OTE(a);"])}))
        left = self.write("left.L5X", l5x({"Filler": filler, "Mixer": (["a"], ["XIC(Level)OTE(a);"])}))
        report = os.path.join(PLC, "change_report.py")
        self.assertEqual(self.run_json(report, old, clean)["reach"]["removed_still_used"], [])
        self.assertEqual(self.run_json(report, old, left)["reach"]["removed_still_used"],
                         [{"name": "Level", "scope": "program:Mixer", "still_used_by": ["Mixer/Main rung 0"]}])


if __name__ == "__main__":
    unittest.main()
