"""Milestone 0, integrity: review decisions bound to file hashes, honest approval provenance, and a
hash-chained decisions.log.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_SHARED = os.path.join(ROOT, "skills", "rungstone-plc", "scripts", "_shared")
ST = os.path.join(SKILL_SHARED, "state.py")  # the copy the skill runs
REPO_ST = os.path.join(ROOT, "shared", "py", "state.py")  # the copy a person runs (defaults to cli)
HMI = os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts")
sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
import state  # noqa: E402


def run(script, *args, cwd=None):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, cwd=cwd,
                       timeout=120)
    return p.returncode, p.stdout, p.stderr


def log_rows(d):
    with open(os.path.join(d, "decisions.log"), encoding="utf-8") as f:
        return [l.rstrip("\n").split("\t") for l in f if l.strip() and not l.startswith("#")]


SCHEMAS = os.path.join(ROOT, "shared", "schemas")


def schema_errors(value, schema, where="$"):
    """The subset of JSON Schema the shared/schemas files use (no dependency needed)."""
    errs = []
    types = schema.get("type")
    if types is not None:
        types = types if isinstance(types, list) else [types]
        pytypes = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
                   "boolean": bool, "null": type(None)}
        if not any(isinstance(value, pytypes[t]) and not (t in ("integer", "number") and isinstance(value, bool))
                   for t in types):
            return ["%s: %r is not %s" % (where, value, types)]
    if "const" in schema and value != schema["const"]:
        errs.append("%s: %r != %r" % (where, value, schema["const"]))
    if "enum" in schema and value not in schema["enum"]:
        errs.append("%s: %r not in %r" % (where, value, schema["enum"]))
    if isinstance(value, dict):
        errs += ["%s: missing %s" % (where, k) for k in schema.get("required", []) if k not in value]
        for k, sub in schema.get("properties", {}).items():
            if k in value:
                errs += schema_errors(value[k], sub, "%s.%s" % (where, k))
    if isinstance(value, list) and "items" in schema:
        for n, v in enumerate(value):
            errs += schema_errors(v, schema["items"], "%s[%d]" % (where, n))
    return errs


def load_schema(name):
    with open(os.path.join(SCHEMAS, name), encoding="utf-8") as f:
        return json.load(f)


class Project(unittest.TestCase):
    """A project folder with a recorded source, a recorded output and one high-risk item bound to both."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.d = os.path.join(self.root, ".rungstone")
        self.assertEqual(run(ST, "init", "--name", "t", cwd=self.root)[0], 0)
        self.src = self.write("Line.L5X", "<RSLogix5000Content/>\n")
        self.out = self.write(os.path.join("out", "FB_Line.scl"), "FUNCTION_BLOCK FB_Line\nEND_FUNCTION_BLOCK\n")
        self.cli("source", self.src)
        self.cli("output", self.out)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def cli(self, *args, ok=True):
        code, out, err = run(ST, *args, cwd=self.root)
        if ok:
            self.assertEqual(code, 0, out + err)
        return code, out, err

    def add_item(self, risk="high", *artifacts):
        args = ["queue", "add", "--risk", risk, "--location", "rung 3", "--issue", "analog scaling",
                "--fix", "SCALE_X 0..27648"]
        for a in artifacts:
            args += ["--artifact", a]
        return json.loads(self.cli(*args)[1])


class ProvenanceTests(Project):
    def test_chat_approval_via_skill_records_instruction(self):
        """Acceptance: approve in chat via the skill -> actor_kind=assistant_on_instruction + the words."""
        self.add_item()
        said = 'approve 1; "keep\tthe INT" for now\nthanks'
        self.cli("queue", "approve", "R1", "--instruction", said)
        item = state.queue(self.d)["items"][0]
        self.assertEqual((item["status"], item["actor_kind"], item["instruction"]),
                         ("approved", "assistant_on_instruction", said))
        row = [r for r in log_rows(self.d) if r[2] == "queue.approved"][-1]
        self.assertEqual(row[5], "assistant_on_instruction")
        self.assertEqual(state.unescape_field(row[6]), said)
        with open(os.path.join(self.d, "decisions.log"), encoding="utf-8") as f:
            self.assertIn("actor_kind", f.readline())

    def test_skill_copy_refuses_decision_without_instruction(self):
        self.add_item()
        code, out, _ = self.cli("queue", "approve", "R1", ok=False)
        self.assertEqual(code, 1)
        self.assertIn("--instruction", json.loads(out)["error"])
        self.assertEqual(state.queue(self.d)["items"][0]["status"], "open")
        self.assertFalse([r for r in log_rows(self.d) if r[2] == "queue.approved"])

    def test_person_at_the_cli(self):
        self.add_item()
        self.add_item("low")
        code, out, _ = self.cli("queue", "reject", "R1", "--note", "keep INT", "--actor-kind", "cli", ok=False)
        self.assertEqual(code, 1)  # the skills' copy, run without a terminal: not a person typing
        self.assertIn("terminal", json.loads(out)["error"])
        code, out, err = run(REPO_ST, "queue", "reject", "R1", "--note", "keep INT", "--by", "J. Smith", cwd=self.root)
        self.assertEqual(code, 0, out + err)
        self.cli("queue", "edit", "R2", "--fix", "rename later", "--instruction", "edit 2: rename later")
        r1, r2 = state.queue(self.d)["items"]
        self.assertEqual((r1["actor_kind"], r1["decided_by"]), ("cli", "J. Smith"))
        self.assertNotIn("instruction", r1)
        self.assertEqual((r2["actor_kind"], r2["instruction"]), ("assistant_on_instruction", "edit 2: rename later"))
        self.assertEqual(self.cli("queue", "approve", "R1", "--actor-kind", "human_ui", ok=False)[0], 2)

    def test_python_api_kinds(self):
        state.queue_add(self.d, "low", "x", "y", "z")
        with self.assertRaises(ValueError):
            state.queue_decide(self.d, {"R1"}, "approved", actor_kind="assistant_on_instruction")
        with self.assertRaises(ValueError):
            state.queue_decide(self.d, {"R1"}, "approved", actor_kind="robot")
        state.queue_decide(self.d, {"R1"}, "approved", actor_kind="human_ui")
        self.assertEqual(state.queue(self.d)["items"][0]["actor_kind"], "human_ui")


class StaleDecisionTests(Project):
    def test_item_binds_named_artifacts(self):
        item = self.add_item("high", self.out)
        self.assertEqual(item["artifacts"], [{"path": os.path.join("out", "FB_Line.scl"),
                                              "sha256": state.sha256(self.out)}])

    def test_item_defaults_to_selected_sources_and_outputs(self):
        item = self.add_item()
        self.assertEqual(sorted(a["path"] for a in item["artifacts"]),
                         sorted(["Line.L5X", os.path.join("out", "FB_Line.scl")]))

    def test_decision_goes_stale_when_an_artifact_changes(self):
        self.add_item("high", self.out, self.src)
        self.cli("queue", "approve", "R1", "--instruction", "approve 1")
        item = state.queue(self.d)["items"][0]
        self.assertEqual(item["hashes_seen"], item["artifacts"])
        self.assertEqual(state.stale_items(self.d), [])
        with open(self.out, "a") as f:
            f.write("// edited after approval\n")
        stale = state.stale_items(self.d, "high")
        self.assertEqual([i["id"] for i in stale], ["R1"])
        self.assertEqual(stale[0]["stale"][0]["path"], os.path.join("out", "FB_Line.scl"))
        self.assertEqual(stale[0]["stale"][0]["now"], state.sha256(self.out))
        self.assertEqual(state.queue(self.d)["items"][0]["status"], "approved")  # computed, not stored
        listed = json.loads(self.cli("queue", "stale")[1])
        self.assertEqual([i["id"] for i in listed], ["R1"])
        code, out, _ = self.cli("gate-export", ok=False)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["stale_high"][0]["id"], "R1")
        # the engineer looks at the new bytes and confirms again: no longer stale
        self.cli("queue", "approve", "R1", "--instruction", "R1 still fine after the edit")
        self.assertEqual(state.stale_items(self.d), [])
        self.assertEqual(self.cli("gate-export")[0], 0)

    def test_missing_artifact_is_stale(self):
        self.add_item("high", self.out)
        self.cli("queue", "approve", "R1", "--instruction", "approve 1")
        os.remove(self.out)
        self.assertEqual(state.stale_items(self.d)[0]["stale"][0]["now"], None)

    def test_queue_v1_migrates_on_load(self):
        state.save(self.d, "review_queue.json", {"schema": "rungstone/review_queue@1", "items": [
            {"id": "R1", "risk": "high", "location": "a", "issue": "b", "proposed_fix": "c", "status": "approved",
             "decided_by": "engineer", "decided_at": "2026-11-01T10:00:00+00:00"},
            {"id": "R2", "risk": "low", "location": "a", "issue": "b", "proposed_fix": "c", "status": "open"}]})
        q = state.queue(self.d)
        self.assertEqual(q["schema"], "rungstone/review_queue@2")
        bound = sorted(["Line.L5X", os.path.join("out", "FB_Line.scl")])
        self.assertEqual([sorted(a["path"] for a in i["artifacts"]) for i in q["items"]], [bound, bound])
        self.assertEqual(q["items"][0]["artifacts"][0]["sha256"],
                         state.load(self.d, "project.json")["sources"][0]["sha256"])  # recorded, not current
        self.assertEqual((q["items"][0]["hashes_seen"], q["items"][0]["legacy_decision"]), ([], True))
        self.assertEqual([i["id"] for i in state.stale_items(self.d)], ["R1"])
        self.add_item("low")
        self.assertEqual(state.load(self.d, "review_queue.json")["schema"], "rungstone/review_queue@2")

    def test_written_queue_matches_schema(self):
        self.add_item("high", self.out)
        self.add_item("low")
        self.cli("queue", "approve", "R1", "--instruction", "approve 1")
        q = state.load(self.d, "review_queue.json")
        self.assertEqual(q["schema"], "rungstone/review_queue@2")
        self.assertEqual(schema_errors(q, load_schema("review_queue.schema.json")), [])


class LogChainTests(Project):
    def test_clean_log_verifies(self):
        self.add_item()
        self.cli("queue", "approve", "R1", "--instruction", "approve 1")
        code, out, _ = self.cli("log-verify")
        res = json.loads(out)
        self.assertTrue(res["ok"])
        self.assertGreater(res["chained_lines"], 4)

    def test_deleted_middle_line_is_reported(self):
        """Acceptance: delete a middle line of decisions.log -> log-verify reports the break."""
        for _ in range(3):
            self.add_item("low")
        p = os.path.join(self.d, "decisions.log")
        with open(p, encoding="utf-8") as f:
            lines = f.readlines()
        del lines[3]
        with open(p, "w", encoding="utf-8") as f:
            f.writelines(lines)
        code, out, _ = self.cli("log-verify", ok=False)
        self.assertEqual(code, 1)
        res = json.loads(out)
        self.assertFalse(res["ok"])
        self.assertEqual(res["first_break"]["line"], 4)

    def test_edited_line_is_reported(self):
        self.add_item("low")
        self.add_item("low")
        p = os.path.join(self.d, "decisions.log")
        with open(p, encoding="utf-8") as f:
            text = f.read()
        with open(p, "w", encoding="utf-8") as f:
            f.write(text.replace("analog scaling", "analog scalinG", 1))
        res = json.loads(self.cli("log-verify", ok=False)[1])
        self.assertFalse(res["ok"])

    def test_legacy_log_then_chain(self):
        p = os.path.join(self.d, "decisions.log")
        with open(p, "w", encoding="utf-8") as f:
            f.write("# time\tactor\taction\titem\tdetail\n2026-11-01T10:00:00+00:00\tengineer\tinit\t\tstate initialised\n")
        self.add_item("low")
        self.add_item("low")
        res = json.loads(self.cli("log-verify")[1])
        self.assertTrue(res["ok"])
        self.assertEqual((res["legacy_lines"], res["chained_lines"]), (1, 2))


class ReviewFindingTests(Project):
    """Reproductions of the Milestone 0 review findings, each failing before its fix."""

    def v1_project(self):
        """A queue written by the old state.py: R1 high open, R2 high decided, no hashes anywhere."""
        state.save(self.d, "review_queue.json", {"schema": "rungstone/review_queue@1", "items": [
            {"id": "R1", "risk": "high", "location": "a", "issue": "b", "proposed_fix": "c", "status": "open"},
            {"id": "R2", "risk": "high", "location": "a", "issue": "b", "proposed_fix": "c", "status": "approved",
             "decided_by": "engineer", "decided_at": "2026-11-01T10:00:00+00:00"}]})

    def test_b1_v1_open_item_approved_after_upgrade_goes_stale(self):
        self.v1_project()
        self.cli("queue", "reject", "R2", "--note", "n/a", "--instruction", "reject 2")
        self.cli("queue", "approve", "R1", "--instruction", "approve 1")
        r1 = state.queue(self.d)["items"][0]
        self.assertIn(os.path.join("out", "FB_Line.scl"), [a["path"] for a in r1["hashes_seen"]])
        with open(self.out, "a") as f:
            f.write("// regenerated\n")
        self.cli("output", self.out)
        self.assertEqual([i["id"] for i in json.loads(self.cli("queue", "stale")[1])], ["R1", "R2"])
        self.assertEqual(self.cli("gate-export", ok=False)[0], 2)

    def test_b1_v1_decision_needs_a_fresh_one(self):
        self.v1_project()
        self.cli("queue", "approve", "R1", "--instruction", "approve 1")
        stale = state.stale_items(self.d, "high")
        self.assertEqual([i["id"] for i in stale], ["R2"])
        self.assertIn("before", stale[0]["stale"][0]["reason"])
        self.assertEqual(self.cli("gate-export", ok=False)[0], 2)
        self.assertTrue(json.loads(self.cli("status")[1])["export_blocked"])
        self.cli("queue", "approve", "R2", "--instruction", "R2 is still right, I checked the file")
        self.assertEqual(self.cli("gate-export")[0], 0)

    def test_b2_retarget_binds_the_rewritten_files(self):
        hmi = self.write("Fill_Overview.xml", open(os.path.join(ROOT, "fixtures", "hmi", "factorytalk",
                                                                "Fill_Overview.xml"), encoding="utf-8").read())
        self.cli("source", hmi)
        code, out, err = run(os.path.join(HMI, "retarget.py"), "--mapping",
                             os.path.join(ROOT, "fixtures", "hmi", "retarget", "mapping.csv"), "--hmi", hmi,
                             "--out", "hmi_out", "--target", "iec-st", cwd=self.root)
        self.assertEqual(code, 0, out + err)
        written = os.path.join("hmi_out", "Fill_Overview.xml")
        items = [i for i in state.queue(self.d)["items"] if i["workflow"] == "hmi-retarget"]
        self.assertTrue([i for i in items if i["risk"] == "high"])
        for i in items:
            paths = [a["path"] for a in i["artifacts"]]
            self.assertIn(written, paths)
            self.assertIn("Fill_Overview.xml", paths)
        self.assertIn(written, [o["path"] for o in state.load(self.d, "project.json")["outputs"]])
        self.cli("queue", "approve", *[i["id"] for i in items], "--instruction", "approve all four")
        with open(os.path.join(self.root, written), "a") as f:
            f.write("<!-- edited -->\n")
        self.cli("output", os.path.join(self.root, written))
        self.assertTrue(state.stale_items(self.d, "high"))
        self.assertEqual(self.cli("gate-export", ok=False)[0], 2)

    def test_m1_carriage_return_in_note_keeps_the_chain(self):
        self.add_item()
        self.cli("queue", "reject", "R1", "--note", "line1\r\nline2\ttab", "--instruction", "reject 1")
        self.cli("log", "ops.finding", "a\rb")
        self.assertTrue(json.loads(self.cli("log-verify")[1])["ok"])
        row = [r for r in log_rows(self.d) if r[2] == "queue.rejected"][0]
        self.assertEqual(state.unescape_field(row[4]), "line1\r\nline2\ttab")

    def test_m1_crlf_checkout_keeps_the_chain(self):
        self.add_item()
        p = os.path.join(self.d, "decisions.log")
        with open(p, "rb") as f:
            data = f.read()
        with open(p, "wb") as f:
            f.write(data.replace(b"\n", b"\r\n"))
        self.assertTrue(json.loads(self.cli("log-verify")[1])["ok"])
        self.add_item("low")
        self.assertTrue(json.loads(self.cli("log-verify")[1])["ok"])
        with open(os.path.join(self.d, ".gitattributes")) as f:
            self.assertIn("decisions.log -text", f.read())

    def test_m2_truncation_back_past_the_last_decision_is_reported(self):
        self.add_item()
        self.cli("queue", "approve", "R1", "--instruction", "approve 1")
        p = os.path.join(self.d, "decisions.log")
        with open(p, encoding="utf-8") as f:
            lines = f.readlines()
        with open(p, "w", encoding="utf-8") as f:
            f.writelines(lines[:-1])  # drop the queue.approved line
        res = json.loads(self.cli("log-verify", ok=False)[1])
        self.assertFalse(res["ok"])
        self.assertIn("truncated", res["first_break"]["reason"])

    def test_m3_every_line_has_an_actor_kind(self):
        self.add_item()
        self.cli("log", "ops.finding", "pump tripped")
        for r in log_rows(self.d):
            self.assertIn(r[5], ("assistant", "assistant_on_instruction", "cli", "human_ui"), r)
        self.assertEqual([r[1] for r in log_rows(self.d) if r[2] == "ops.finding"], ["assistant"])

    def test_m3_log_command_cannot_write_decisions(self):
        for action in ("queue.approved", "queue.add", "export", "export.check", "verify", "output.added"):
            code, out, _ = self.cli("log", action, "R1", ok=False)
            self.assertEqual(code, 1, action)
        self.assertFalse([r for r in log_rows(self.d) if r[2].startswith("queue.")])

    def test_m6_status_counts_stale_decisions(self):
        self.add_item("high", self.out)
        self.cli("queue", "approve", "R1", "--instruction", "approve 1")
        self.assertFalse(json.loads(self.cli("status")[1])["export_blocked"])
        with open(self.out, "a") as f:
            f.write("// x\n")
        self.assertTrue(json.loads(self.cli("status")[1])["export_blocked"])


if __name__ == "__main__":
    unittest.main()
