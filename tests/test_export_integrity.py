"""Milestone 0, export: nothing exports unless the bytes that were reviewed and simulated are the bytes
being exported, and the MANIFEST and decisions.log say what was checked.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
ST = os.path.join(SCRIPTS, "_shared", "state.py")
EX = os.path.join(SCRIPTS, "_shared", "export.py")
SIM = os.path.join(SCRIPTS, "simulate.py")
TANK = os.path.join(ROOT, "fixtures", "plc", "two_tank")
sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import state  # noqa: E402
from test_integrity import load_schema, schema_errors  # noqa: E402


def run(script, *args, cwd=None):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, cwd=cwd,
                       timeout=180)
    return p.returncode, p.stdout, p.stderr


class ExportProject(unittest.TestCase):
    """Two-tank translation: source recorded, FB_TwoTank.scl recorded as output, R1 (high) bound to both."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.d = os.path.join(self.root, ".rungstone")
        self.src = self.copy(os.path.join(TANK, "two_tank_slc.txt"), "two_tank_slc.txt")
        self.out = self.copy(os.path.join(TANK, "sim", "FB_TwoTank.scl"), os.path.join("out", "FB_TwoTank.scl"))
        self.mapping = self.copy(os.path.join(TANK, "sim", "mapping_scaled.csv"), "mapping_scaled.csv")
        self.scen = self.copy(os.path.join(TANK, "sim", "scenarios.json"), "scenarios.json")
        self.cli(ST, "init", "--name", "tank")
        self.cli(ST, "source", self.src)
        self.cli(ST, "output", self.out)
        self.cli(ST, "queue", "add", "--risk", "high", "--location", "rung 2", "--issue", "analog scaling",
                 "--fix", "scale 0..32767 to 0..100", "--artifact", self.out, "--artifact", self.src)
        self.cli(ST, "queue", "approve", "R1", "--instruction", "approve R1: NI4 module, 0-10 V")

    def tearDown(self):
        self.tmp.cleanup()

    def copy(self, src, rel):
        dst = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        return dst

    def cli(self, script, *args, ok=True):
        code, out, err = run(script, *args, cwd=self.root)
        if ok:
            self.assertEqual(code, 0, out + err)
        return code, out, err

    def compare(self):
        return self.cli(SIM, "compare", "--source", self.src, "--target", self.out, "--mapping", self.mapping,
                        "--scenarios", self.scen, "--tolerance", "1", "--state-dir", self.d)

    def append(self, path, text="// edited by hand\n"):
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)

    def export(self, *files, ok=True):
        code, out, err = self.cli(EX, *(files or (self.out,)), ok=ok)
        return code, json.loads(out)

    def manifest(self, res):
        with open(os.path.join(res["folder"], "MANIFEST.md"), encoding="utf-8") as f:
            return f.read()

    def log_text(self):
        with open(os.path.join(self.d, "decisions.log"), encoding="utf-8") as f:
            return f.read()


class RefusalTests(ExportProject):
    def test_edited_output_after_approval_refused(self):
        """Acceptance: edit a translated .scl after approval, export: refused, naming the file and both hashes."""
        recorded = state.sha256(self.out)
        self.append(self.out)
        now = state.sha256(self.out)
        code, res = self.export(ok=False)
        self.assertEqual(code, 2)
        self.assertFalse(res["exported"])
        self.assertIn(os.path.join("out", "FB_TwoTank.scl"), res["reason"])
        self.assertIn(recorded, res["reason"])
        self.assertIn(now, res["reason"])
        self.assertIn("export.check", self.log_text())
        self.assertIn("export.refused", self.log_text())
        self.assertFalse(os.path.isdir(os.path.join(self.root, "export")))

    def test_changed_source_refused(self):
        """Acceptance: change the source after translation: export refused."""
        self.append(self.src, "# changed after translation\n")
        code, res = self.export(ok=False)
        self.assertEqual(code, 2)
        self.assertIn("two_tank_slc.txt", res["reason"])
        self.assertIn("source", res["reason"])

    def test_unrecorded_file_refused(self):
        """Acceptance: export a file never recorded with state.py output: refused."""
        extra = os.path.join(self.root, "out", "Tags.csv")
        with open(extra, "w") as f:
            f.write("name,type\n")
        code, res = self.export(self.out, extra, ok=False)
        self.assertEqual(code, 2)
        self.assertIn("Tags.csv", res["reason"])
        self.assertIn("state.py output", res["reason"])

    def test_allow_unrecorded_warns_in_manifest(self):
        extra = os.path.join(self.root, "notes.txt")
        with open(extra, "w") as f:
            f.write("x\n")
        code, res = self.export(extra, "--allow-unrecorded")
        self.assertEqual(code, 0)
        m = self.manifest(res)
        self.assertIn("## Unrecorded files exported (--allow-unrecorded)", m)
        self.assertIn("notes.txt", m)

    def test_stale_high_decision_refused(self):
        """The output is edited and recorded again, so its own hash matches, but R1 was decided on the old bytes."""
        self.append(self.out)
        self.cli(ST, "output", self.out)
        code, res = self.export(ok=False)
        self.assertEqual(code, 2)
        self.assertIn("R1", res["reason"])
        self.assertIn("stale", res["reason"])
        self.cli(ST, "queue", "approve", "R1", "--instruction", "R1 still right after the hand edit")
        self.assertEqual(self.export()[0], 0)

    def test_safety_calls_still_refused(self):
        f = os.path.join(self.root, "out", "Guard.scl")
        with open(f, "w") as fh:
            fh.write("SF_EmergencyStop(S_EStopIn := E1);\n")
        self.cli(ST, "output", f)
        code, res = self.export(f, ok=False)
        self.assertEqual(code, 2)
        self.assertEqual(res["files"][0]["instruction"], "SF_EmergencyStop")

    def test_open_high_still_refused(self):
        self.cli(ST, "queue", "add", "--risk", "high", "--location", "rung 4", "--issue", "x", "--fix", "y")
        code, res = self.export(ok=False)
        self.assertEqual(code, 2)
        self.assertEqual(res["open_high"][0]["id"], "R2")


class ManifestTests(ExportProject):
    def test_clean_export_manifest_and_log(self):
        self.compare()
        code, res = self.export()
        self.assertEqual(code, 0, res)
        m = self.manifest(res)
        self.assertIn("## Export checks", m)
        for check in ("recorded outputs", "outputs unchanged", "sources unchanged", "no stale high-risk decisions",
                      "simulated against these files"):
            self.assertIn(check, m)
        self.assertNotIn("Not simulated against these exact files", m)
        self.assertIn("assistant_on_instruction", m)
        self.assertIn("approve R1: NI4 module, 0-10 V", m)
        self.assertIn(state.sha256(self.out), m)
        log = self.log_text()
        self.assertGreaterEqual(log.count("\texport.check\t"), 5)
        self.assertTrue(state.log_verify(self.d)["ok"])

    def test_edit_after_compare_warns(self):
        """Acceptance: run compare, edit the target, export: MANIFEST has "Not simulated against these exact files".
        The edited target is recorded again and R1 re-decided, so the integrity checks pass and only the
        simulation is out of date."""
        self.compare()
        self.append(self.out)
        self.cli(ST, "output", self.out)
        self.cli(ST, "queue", "approve", "R1", "--instruction", "approve R1 again after my edit")
        code, res = self.export()
        self.assertEqual(code, 0, res)
        m = self.manifest(res)
        self.assertIn("## Not simulated against these exact files", m)
        self.assertIn("FB_TwoTank.scl", m.split("## Not simulated against these exact files", 1)[1])
        self.assertIn("\texport.check\tsimulated against these files\twarn", self.log_text())

    def test_no_simulation_warns(self):
        code, res = self.export()
        self.assertEqual(code, 0)
        self.assertIn("## Not simulated against these exact files", self.manifest(res))


class VerifyHistoryTests(ExportProject):
    def test_run_set_is_hash_bound_and_appended(self):
        self.compare()
        self.compare()
        vr = state.verify_results(self.d)
        self.assertEqual(vr["schema"], "rungstone/verify_results@2")
        self.assertEqual(vr["source_sha256"], state.sha256(self.src))
        self.assertEqual(vr["target_sha256"], state.sha256(self.out))
        self.assertEqual(vr["scenarios_sha256"], state.sha256(self.scen))
        self.assertEqual(vr["mapping_sha256"], state.sha256(self.mapping))
        self.assertEqual(vr["engine"], "rungstone-sim")
        self.assertTrue(vr["engine_version"])
        self.assertTrue(vr["run_at"])
        self.assertEqual(vr["target_path"], os.path.join("out", "FB_TwoTank.scl"))
        self.assertEqual(schema_errors(vr, load_schema("verify_results.schema.json")), [])
        with open(os.path.join(self.d, "verify_history.jsonl"), encoding="utf-8") as f:
            hist = [json.loads(l) for l in f if l.strip()]
        self.assertEqual(len(hist), 2)
        hs = load_schema("verify_history.schema.json")
        for h in hist:
            self.assertEqual(h["schema"], "rungstone/verify_history@1")
            self.assertEqual(schema_errors(h, hs), [])
            self.assertEqual(h["target_sha256"], vr["target_sha256"])
        self.assertEqual(hist[-1]["run_at"], vr["run_at"])

    def test_verify_results_v1_migrates(self):
        state.save(self.d, "verify_results.json", {"schema": "rungstone/verify_results@1",
                                                   "label": "simulated, not hardware-tested",
                                                   "runs": [{"id": "S1", "verdict": "match"}]})
        vr = state.verify_results(self.d)
        self.assertEqual(vr["schema"], "rungstone/verify_results@2")
        self.assertIsNone(vr["target_sha256"])
        code, res = self.export()
        self.assertEqual(code, 0)
        self.assertIn("## Not simulated against these exact files", self.manifest(res))


if __name__ == "__main__":
    unittest.main()
