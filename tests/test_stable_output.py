"""The same inputs give the same bytes whatever PYTHONHASHSEED is.

Python orders a set of strings differently in each process, so a set that decides the order of a report, or which of
several names a sentence uses, made two runs on the same files differ. Each command here runs in its own process
under several hash seeds.

python3 -m unittest discover -s tests -p 'test_stable_output.py'
"""
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "fixtures", "plc")
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
OPS = os.path.join(ROOT, "skills", "rungstone-ops", "scripts")
SEEDS = range(8)

TWO_SCOPES = "".join("""PROGRAM %s
VAR
  Level : REAL;
  Raw%d : REAL;
END_VAR
Level := Raw%d * 2.0;
END_PROGRAM
""" % (name, i, i) for i, name in enumerate(("Mixer", "Filler", "Washer", "Dryer")))

NEVER_CALLED = """PROGRAM Main
VAR
  tFill : TON; tDrain : TON; tRinse : TOF; tHeat : TP; bOk : BOOL;
END_VAR
bOk := tFill.Q AND tDrain.Q AND tRinse.Q AND tHeat.Q;
END_PROGRAM
"""


def read(*parts):
    with open(os.path.join(FIX, *parts), encoding="utf-8") as f:
        return f.read()


class SameBytes(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def check(self, script, args, outputs=()):
        """Standard output and the files given for the options in outputs, compared between the seeds."""
        def run(seed):
            cwd = tempfile.mkdtemp(dir=self.dir)     # the same output names for each seed: a report may name them
            files = [os.path.join(cwd, "out" + o) for o in outputs]
            opts = [x for o in outputs for x in (o, "out" + o)]
            p = subprocess.run([sys.executable, script] + args + opts, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               cwd=cwd, env=dict(os.environ, PYTHONHASHSEED=str(seed)))
            out = [] if outputs else [p.stdout]
            for f in files:
                with open(f, "rb") as h:
                    out.append(h.read())
            return p.returncode, out, p.stderr
        with ThreadPoolExecutor(4) as ex:
            runs = list(ex.map(run, SEEDS))
        self.assertIn(runs[0][0], (0, 1), runs[0][2].decode("utf-8", "replace")[-800:])
        self.assertTrue(all(runs[0][1]))
        for seed, r in zip(SEEDS, runs):
            self.assertEqual(r[0], runs[0][0])
            for name, x, y in zip(outputs or ("standard output",), r[1], runs[0][1]):
                self.assertTrue(x == y, "%s: %s differs between hash seeds 0 and %d" % (
                    os.path.basename(script), name, seed))
        return runs[0][1]

    def test_connection_named_by_a_bypass(self):
        text = read("graphical", "siemens", "FB_Wash_GRAPH.xml")
        old = self.write("old/FB_Wash_GRAPH.xml", text)
        new = self.write("new/FB_Wash_GRAPH.xml", text.replace("<LinkType>Direct<", "<LinkType>irect<", 2))
        out = self.check(os.path.join(PLC, "change_report.py"), [old, new], ("--html", "--md", "-o"))
        self.assertIn(b"no longer bypassed", out[0])

    def test_fields_of_a_changed_global(self):
        text = read("twincat_diff", "v1", "GVL_IO.TcGVL")
        old = self.write("old/GVL_IO.TcGVL", text)
        new = self.write("new/GVL_IO.TcGVL", text.replace("bJamEye AT %I* : BOOL; // Transfer", "bJamEye AT %Q* : INT; // Other")
                         .replace("nPartCount : INT; // Parts", "nPartCount AT %M* : DINT := 3; // Pieces"))
        for script in ("diff_exports.py", "change_report.py", "review_change.py"):
            with self.subTest(script=script):
                self.check(os.path.join(PLC, script), [old, new], ("-o",))

    def test_tag_found_in_several_scopes(self):
        p = self.write("Plant.st", TWO_SCOPES)
        out = self.check(os.path.join(OPS, "logic_trace.py"), ["--plc", p, "--tag", "Level"])
        self.assertIn(b'"match":"ambiguous","candidates":["Dryer.Level","Filler.Level","Mixer.Level","Washer.Level"]', out[0])

    def test_findings_on_one_line(self):
        p = self.write("Main.st", NEVER_CALLED)
        out = self.check(os.path.join(PLC, "lint.py"), [p])
        for name in (b"tFill", b"tDrain", b"tRinse", b"tHeat"):
            self.assertIn(name.lower() + b" is never called", out[0])


if __name__ == "__main__":
    unittest.main()
