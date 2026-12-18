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


class ReviewFindingTests(ExportProject):
    """Reproductions of the Milestone 0 review findings for export, each failing before its fix."""

    def other_output(self):
        f = os.path.join(self.root, "out", "Tags.csv")
        with open(f, "w") as fh:
            fh.write("name,type\nLevel,REAL\n")
        return f

    def test_b2_output_no_decision_saw_is_refused(self):
        """An item bound to the source only is approved; a later output is edited, recorded, exported."""
        self.cli(ST, "queue", "add", "--risk", "medium", "--location", "tags", "--issue", "REAL vs INT",
                 "--fix", "REAL", "--artifact", self.src)
        self.cli(ST, "queue", "approve", "R2", "--instruction", "approve 2")
        tags = self.other_output()
        self.cli(ST, "output", tags)
        code, res = self.export(self.out, tags, ok=False)
        self.assertEqual(code, 2)
        self.assertIn("Tags.csv", res["reason"])
        self.assertIn("no review decision saw", res["reason"])
        # deciding again with the file in front of the engineer binds it
        self.cli(ST, "queue", "approve", "R2", "--instruction", "R2 fine, tags look right")
        self.cli(ST, "queue", "approve", "R1", "--instruction", "R1 fine too")
        self.assertEqual(self.export(self.out, tags)[0], 0)

    def test_b3_each_file_checked_against_its_own_latest_run(self):
        """Two files each simulated in their own run: neither is reported as not simulated."""
        self.compare()
        other = self.copy(os.path.join(TANK, "sim", "FB_TwoTank.scl"), os.path.join("out2", "FB_TwoTank_b.scl"))
        self.append(other, "// second copy, different bytes\n")
        self.cli(ST, "output", other)
        self.cli(SIM, "compare", "--source", self.src, "--target", other, "--mapping", self.mapping,
                 "--scenarios", self.scen, "--tolerance", "1", "--state-dir", self.d)
        self.cli(ST, "queue", "approve", "R1", "--instruction", "approve R1 with both files")
        code, res = self.export(self.out, other)
        self.assertEqual(code, 0, res)
        self.assertNotIn("Not simulated against these exact files", self.manifest(res))

    def test_b3_warning_names_exactly_the_unsimulated_files(self):
        self.compare()
        tags = self.other_output()
        self.cli(ST, "output", tags)
        self.cli(ST, "queue", "approve", "R1", "--instruction", "approve R1 with the tag table")
        code, res = self.export(self.out, tags)
        self.assertEqual(code, 0, res)
        section = self.manifest(res).split("## Not simulated against these exact files", 1)[1].split("\n## ", 1)[0]
        self.assertIn(os.path.join("out", "Tags.csv"), section)
        self.assertNotIn("FB_TwoTank.scl", section)

    def test_b3_hmi_binding_runs_are_hash_bound(self):
        hmi = self.copy(os.path.join(ROOT, "fixtures", "hmi", "factorytalk", "Fill_Overview.xml"), "Fill_Overview.xml")
        plc = self.copy(os.path.join(ROOT, "fixtures", "plc", "timers_hmi", "Fill_Station.L5X"), "Fill_Station.L5X")
        code, out, err = run(os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts", "verify_bindings.py"),
                             "--hmi", hmi, "--plc", plc, "--simulate", "--state", self.root, cwd=self.root)
        self.assertEqual(code, 0, out + err)
        with open(os.path.join(self.d, "verify_history.jsonl"), encoding="utf-8") as f:
            last = [json.loads(l) for l in f if l.strip()][-1]
        self.assertEqual(last["engine"], "rungstone-hmi-bindings")
        self.assertEqual(last["source_sha256"], state.sha256(plc))
        self.assertEqual(last["targets"], [{"path": "Fill_Overview.xml", "sha256": state.sha256(hmi)}])
        self.assertEqual(schema_errors(last, load_schema("verify_history.schema.json")), [])

    def test_m5_two_files_with_one_name_refused(self):
        other = self.copy(os.path.join(TANK, "sim", "FB_TwoTank.scl"), os.path.join("out2", "FB_TwoTank.scl"))
        with open(other, "a") as f:
            f.write("// variant\n")
        self.cli(ST, "output", other)
        code, res = self.export(self.out, other, ok=False)
        self.assertEqual(code, 2)
        self.assertIn("same name", res["reason"])

    def test_m6_exported_bytes_match_checked_bytes(self):
        import export as exp  # the shared module, patched to change the file between check and copy
        real = exp.shutil.copy2

        def tampered(src, dst):
            real(src, dst)
            with open(dst, "a") as f:
                f.write("// changed in flight\n")
        exp.shutil.copy2 = tampered
        try:
            cwd = os.getcwd()
            os.chdir(self.root)
            try:
                code = exp.main([self.out])
            finally:
                os.chdir(cwd)
        finally:
            exp.shutil.copy2 = real
        self.assertEqual(code, 2)
        self.assertFalse(os.listdir(os.path.join(self.root, "export")))
        self.assertIn("export.refused", self.log_text())

    def test_m6_simulate_refuses_inputs_changed_during_run(self):
        sys.path.insert(0, SCRIPTS)
        import simulate as sim
        hashes = [sim.run_set_header]
        calls = []

        def header(args, root=None):
            calls.append(1)
            if len(calls) == 2:
                with open(self.out, "a") as f:
                    f.write("// changed while simulating\n")
            return hashes[0](args, root)
        sim.run_set_header = header
        try:
            with self.assertRaises(SystemExit):
                sim.main(["compare", "--source", self.src, "--target", self.out, "--mapping", self.mapping,
                          "--scenarios", self.scen, "--state-dir", self.d, "-o", os.path.join(self.root, "r.json")])
        finally:
            sim.run_set_header = hashes[0]
        self.assertFalse(os.path.exists(os.path.join(self.d, "verify_history.jsonl")))

    def test_m6_skipped_source_check_is_said(self):
        self.compare()
        vr = state.load(self.d, "verify_results.json")
        vr["source_path"] = os.path.join(self.root, "elsewhere", "gone.txt")
        state.save(self.d, "verify_results.json", vr)
        os.remove(os.path.join(self.d, "verify_history.jsonl"))
        code, res = self.export()
        self.assertEqual(code, 0, res)
        self.assertTrue([w for w in res["warnings"] if "source check skipped" in w], res["warnings"])

    def test_m3_export_lines_name_rungstone(self):
        self.export()
        rows = [l.split("\t") for l in self.log_text().splitlines() if not l.startswith("#")]
        self.assertTrue(all(r[1] == "rungstone" for r in rows if r[2].startswith("export")))


if __name__ == "__main__":
    unittest.main()
