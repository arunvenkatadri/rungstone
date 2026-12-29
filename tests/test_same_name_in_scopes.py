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

    def test_one_address_written_two_ways_is_one_tag(self):
        """An SLC address is held as written and in lower case: that is one tag, not two candidates."""
        slc = os.path.join(ROOT, "fixtures", "plc", "two_tank", "two_tank_slc.txt")
        asked = self.trace([slc], "O:2/15")[1]
        self.assertEqual(len(asked["writers"]), 1)
        for name, tag in (("I114", "I:1/14"), ("i114", "I:1/14"), ("i115", "I:1/15"), ("o215", "O:2/15")):
            with self.subTest(name):
                out, t = self.trace([slc], name)
                self.assertEqual((t.get("tag"), t["match"]), (tag, "inferred (normalised name match)"))
                self.assertEqual(out["coverage"]["status"], "complete")
                if tag == "O:2/15":
                    self.assertEqual(t["writers"], asked["writers"])
        self.assertEqual(self.trace([slc], "o:2/15")[1].get("writers"), asked["writers"])

    def test_a_name_no_file_declares_beside_scoped_tags(self):
        """Lines that use a name nothing declares may mean one of the scoped tags: not an exact, complete answer."""
        other = self.write("Aaa.st", "PROGRAM Aaa\nVAR\n  Other : REAL;\nEND_VAR\nLevel := 5.0;\nOther := Level;\n"
                                     "END_PROGRAM\n")
        out, t = self.trace([other, self.mixer], "Level")
        self.assertEqual((t["tag"], t["match"], t["also_named"]), ("level", "exact (not declared)", ["Mixer.Level"]))
        self.assertIn("no supplied file declares", t["also_named_note"])
        self.assertEqual([w["location"] for w in t["writers"]], ["Aaa line 5"])
        self.assertEqual(out["coverage"]["status"], "partial")
        self.assertEqual(out["coverage"]["tags_not_declared"], 1)
        # with nothing else of that name, nothing has changed
        out, t = self.trace([other], "Level")
        self.assertEqual((t["match"], out["coverage"]["status"]), ("exact", "complete"))

    def affects(self, gvl, old, new):
        """read_by of Level between two versions of the files {name: text}."""
        for d, files in (("old", old), ("new", new)):
            for name, text in list(files.items()) + ([("GVL.st", "VAR_GLOBAL\n  Level : REAL;\nEND_VAR\n")] if gvl else []):
                self.write(d + "/" + name, text)
        res = self.run_json(os.path.join(PLC, "diff_exports.py"), os.path.join(self.tmp, "old"),
                            os.path.join(self.tmp, "new"))
        return [x["read_by"] for x in res["affects"] if x["tag"] == "Level"]

    USES = "PROGRAM Filler\nVAR\n  Out : REAL;\nEND_VAR\nLevel := %s;\nOut := Level;\nEND_PROGRAM\n"

    def test_readers_of_a_global_and_a_local_of_one_name(self):
        both = [{"Mixer.st": POU % ("Mixer", a), "Filler.st": self.USES % b} for a, b in (("1.0", "2.0"), ("3.0", "4.0"))]
        self.assertEqual(self.affects(True, *both), [["Filler line 6", "Mixer line 7"]])

    def test_readers_of_the_local_only(self):
        """Only Mixer's own Level is written anew: Filler reads the global, which did not change."""
        only = [{"Mixer.st": POU % ("Mixer", a), "Filler.st": self.USES % "2.0"} for a in ("1.0", "3.0")]
        self.assertEqual(self.affects(True, *only), [["Mixer line 7"]])

    def test_readers_of_the_same_local_changed_in_two_programs(self):
        for d, a, b in (("old", "1.0", "2.0"), ("new", "3.0", "4.0")):
            self.write(d + "/Mixer.st", POU % ("Mixer", a))
            self.write(d + "/Filler.st", POU % ("Filler", b))
        res = self.run_json(os.path.join(PLC, "diff_exports.py"), os.path.join(self.tmp, "old"),
                            os.path.join(self.tmp, "new"))
        hit = [x for x in res["affects"] if x["tag"] == "Level"][0]
        self.assertEqual(hit["read_by"], ["Filler line 7", "Mixer line 7"])

    def test_a_removed_program_tag_whose_name_is_now_a_controller_tag(self):
        """The program's lines use the controller tag of that name now, so nothing still names the removed one."""
        rungs = {"Mixer": (["Level", "a"], ["XIC(Level)OTE(a);"])}
        new = l5x({"Mixer": (["a"], ["XIC(Level)OTE(a);"])})
        old, left = self.write("old.L5X", l5x(rungs)), self.write("left.L5X", new)
        moved = self.write("moved.L5X", new.replace(
            "<Tags/>", '<Tags><Tag Name="Level" TagType="Base" DataType="BOOL"/></Tags>', 1))
        report = os.path.join(PLC, "change_report.py")
        self.assertEqual(self.run_json(report, old, moved)["reach"]["removed_still_used"], [])
        self.assertEqual(len(self.run_json(report, old, left)["reach"]["removed_still_used"]), 1)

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
