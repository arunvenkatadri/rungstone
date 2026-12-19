"""Ignition tag JSON (UDT parameters, reference tags, tag event scripts) and the Ignition project export (.zip or
project folder): read as text, in memory, into the shared tag, alarm, screen and script records.

The fixtures in fixtures/hmi/ignition_project/ were written for these tests by hand from the Ignition 8.1 and 8.3
user manual; they are not exports from a real gateway.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HMI = os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts")
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
FIX = os.path.join(ROOT, "fixtures", "hmi", "ignition_project")
TAGS = os.path.join(FIX, "tags_udt.json")
PROJECT = os.path.join(FIX, "FillLine")
OLD_FIX = os.path.join(ROOT, "fixtures", "hmi", "ignition")
FILL_L5X = os.path.join(ROOT, "fixtures", "plc", "timers_hmi", "Fill_Station.L5X")
sys.path.insert(0, os.path.join(ROOT, "shared", "py"))
import ignition  # noqa: E402

# The JSON export example from the manual's Exporting and Importing Tags page (8.1), shortened: members of a UDT
# definition whose OPC item path is bound to the {MotorNumber} parameter.
MANUAL_EXAMPLE = {"tags": [
    {"opcItemPath": {"bindType": "parameter", "binding": "ns=1;s=[Dairy]_Meta:Overview/Motor {MotorNumber}/Amps"},
     "valueSource": "opc", "name": "Amps", "tagType": "AtomicTag", "opcServer": "Ignition OPC UA Server",
     "alarms": [{"mode": "BelowValue", "setpointA": 25.0, "name": "Low Amps", "priority": "Critical",
                 "displayPath": {"bindType": "Expression", "value": "Motor{MotorNumber}"}},
                {"mode": "AboveValue", "name": "High Amps", "priority": "Critical",
                 "setpointA": {"bindType": "Expression", "value": "{[.]HI SP}"}}]},
    {"valueSource": "memory", "name": "HI SP", "value": 90, "tagType": "AtomicTag"}]}


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def tree_hashes(root):
    out = {}
    for dp, _, fns in os.walk(root):
        for fn in fns:
            out[os.path.join(dp, fn)] = sha(os.path.join(dp, fn))
    return out


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise AssertionError("%s failed: %s" % (os.path.basename(script), p.stderr[-2000:]))
    return p.stdout


def zip_project(dest):
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, _, fns in os.walk(PROJECT):
            for fn in sorted(fns):
                full = os.path.join(dp, fn)
                z.write(full, os.path.relpath(full, PROJECT).replace(os.sep, "/"))
    return dest


class TagJson(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.got = ignition.read_tags(TAGS, load(TAGS))
        cls.tags = dict((t["name"], t) for t in cls.got["tags"])

    def test_udt_parameters_resolve_with_instance_overriding_the_definition(self):
        self.assertEqual(self.tags["Line3/Fill/Active"]["opc_item_path"], "ns=1;s=[FILL_PLC]Fill_Active")
        self.assertEqual(self.tags["Line3/Fill/TimerPreset"]["opc_item_path"], "ns=1;s=[FILL_PLC]Fill_Timer.PRE")
        self.assertEqual(self.tags["Line3/Fill/Active"]["opc_item_path_binding"], "ns=1;s=[{Device}]{Prefix}_Active")
        self.assertEqual(self.tags["Line3/Fill/Active"]["udt_instance"], "Line3/Fill")
        self.assertNotIn("_types_/FillStation/Active", self.tags)

    def test_missing_parameter_is_a_gap_not_a_guess(self):
        t = self.tags["Line3/Fill/Station"]
        self.assertNotIn("opc_item_path", t)
        self.assertIn("{StationTag}", t["opc_unresolved"])
        self.assertTrue(any("Line3/Fill/Station" in g for g in self.got["gaps"]))

    def test_missing_definition_is_a_gap_and_instance_members_are_still_read(self):
        self.assertTrue(any("Pumps/Transfer" in g and "not in this export" in g for g in self.got["gaps"]))
        self.assertEqual(self.tags["Line3/Pump/Running"]["opc_item_path"], "ns=1;s=[PUMP_PLC]Pump_Run")

    def test_bound_alarm_properties(self):
        a = self.tags["Line3/Fill/TimerPreset"]["alarms"][0]
        self.assertIsNone(a["setpoint"])
        self.assertEqual(a["bound"]["setpoint"], "expression binding: {[.]PresetLimit}")
        self.assertEqual(a["display_path"], "Fill preset")

    def test_value_sources_and_source_tags(self):
        self.assertEqual(self.tags["Line3/BatchRate"]["value_source"], "expr")
        self.assertEqual(self.tags["Line3/LastBatch"]["value_source"], "db")
        self.assertEqual(self.tags["Line3/BatchCountRef"]["source_tag"], "Line3/BatchCount")
        self.assertEqual(self.tags["Line3/Starter"]["source_tag"], "Line4/StarterRaw")
        got = ignition.read_tags("x.json", {"tags": [{"name": "A", "tagType": "AtomicTag", "valueSource": "weird"}]})
        self.assertTrue(any("not one of the documented codes" in g for g in got["gaps"]))

    def test_tag_event_scripts(self):
        ev = self.tags["Line3/Fill/Done"]["event_scripts"]
        self.assertEqual(ev[0]["event"], "valueChanged")
        self.assertIn("writeBlocking", ev[0]["script"])

    def test_relative_paths(self):
        self.assertEqual(ignition.relative_path("[.]../ResetCmd", ["Line3", "Fill"]), "Line3/ResetCmd")
        self.assertEqual(ignition.relative_path("[.]Valve", ["Line3"]), "Line3/Valve")
        self.assertEqual(ignition.relative_path("[~]Line3/Valve", ["X"]), "Line3/Valve")
        self.assertEqual(ignition.relative_path("[default]Line3/Valve", []), "Line3/Valve")
        self.assertIsNone(ignition.relative_path("[.]../../x", ["Line3"]))

    def test_escaped_braces(self):
        self.assertEqual(ignition.bound_value({"bindType": "parameter", "binding": "{{a}}{P}"}, {"P": "x"}),
                         ("{a}x", None))

    def test_manual_example_bound_path_is_not_stringified(self):
        got = ignition.read_tags("manual.json", MANUAL_EXAMPLE)
        amps = got["tags"][0]
        self.assertNotIn("opc_item_path", amps)
        self.assertIn("{MotorNumber}", amps["opc_unresolved"])
        self.assertEqual(amps["alarms"][0]["setpoint"], 25.0)
        self.assertIn("{[.]HI SP}", amps["alarms"][1]["bound"]["setpoint"])

    def test_alarm_enabled_state_never_read_as_more_enabled(self):
        al = dict((a["name"], a) for a in self.tags["Line3/Overflow"]["alarms"])
        self.assertTrue(al["OverZero"]["disabled"])
        self.assertEqual(al["OverZero"]["setpoint"], 0)
        self.assertIn("expression binding: {[.]AlarmsOn}", al["WhenAllowed"]["disabled_state"])
        self.assertNotIn("disabled", al["Odd"])
        quiet = self.tags["Line3/Quiet"]["alarms"][0]
        self.assertEqual(quiet["disabled_basis"], "alarm evaluation on the tag is false")

    def test_undocumented_mode_and_unread_properties_are_gaps(self):
        gaps = "\n".join(self.got["gaps"])
        self.assertIn("mode 'Sideways' is not one of the documented modes", gaps)
        self.assertIn("tag properties not read", gaps)
        self.assertIn("historyEnabled (1)", gaps)
        self.assertIn("alarm properties not read", gaps)
        self.assertIn("ackMode (1)", gaps)

    def test_duplicate_tag_path_is_a_gap(self):
        got = ignition.read_tags("d.json", {"tags": [{"name": "A", "tagType": "AtomicTag", "valueSource": "memory"},
                                                     {"name": "A", "tagType": "AtomicTag", "valueSource": "memory"}]})
        self.assertTrue(any("appears more than once" in g for g in got["gaps"]))

    def test_existing_tag_fixture_unchanged(self):
        inv = json.loads(run(os.path.join(HMI, "parse_hmi.py"), OLD_FIX))
        sm = inv["summary"]
        self.assertEqual((sm["tags"], sm["alarms"], sm["screens"], sm["objects"], sm["plc_refs"], sm["gaps"]),
                         (8, 2, 1, 7, 7, 0))
        refs = dict((r["norm"], r) for r in inv["refs"])
        self.assertEqual(refs["hmi_reset_count"]["writers"], ["ignition:btnReset (script)"])


class ProjectExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rungstone-ign-")
        cls.zip = zip_project(os.path.join(cls.tmp, "FillLine_2026-12-18_0930.zip"))
        cls.zip_hash = sha(cls.zip)
        cls.folder = ignition.read_project(PROJECT)
        cls.zipped = ignition.read_project(cls.zip)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_detection(self):
        self.assertTrue(ignition.is_project(PROJECT))
        self.assertTrue(ignition.is_project(self.zip))
        self.assertFalse(ignition.is_project(FIX))
        other = os.path.join(self.tmp, "other.zip")
        with zipfile.ZipFile(other, "w") as z:
            z.writestr("notes.txt", "not a project")
        self.assertFalse(ignition.is_project(other))

    def test_project_metadata_and_resources(self):
        p = self.folder
        self.assertEqual(p["project"]["title"], "Fill Line")
        self.assertFalse(p["project"]["inheritable"])
        res = dict((r["path"], r) for r in p["resources"])
        view = res["com.inductiveautomation.perspective/views/Fill/Overview"]
        self.assertEqual((view["module"], view["type"], view["name"], view["scope"]),
                         ("com.inductiveautomation.perspective", "views", "Fill/Overview", "A"))
        self.assertEqual(view["last_modification"]["actor"], "designer")
        self.assertEqual([v[0] for v in p["views"]], ["Fill/Overview"])

    def test_named_queries(self):
        q = dict((n["name"], n) for n in self.folder["named_queries"])
        self.assertEqual(q["Batches/Insert"]["parameters"], ["count", "line"])
        self.assertTrue(q["Batches/Insert"]["writes_database"])
        self.assertEqual(q["Batches/Recent"]["tables"], ["batches", "lines"])
        self.assertFalse(q["Batches/Recent"]["writes_database"])
        self.assertIn("not a SQL parser", q["Batches/Recent"]["reading"])

    def test_every_unread_file_is_a_gap(self):
        gaps = "\n".join(self.folder["gaps"])
        for f in ("thumbnail.png: binary", "window.bin: binary", "data.bin: binary", "lists layout.bin",
                  "README.txt: text resource", "timer-scripts/config.json: JSON resource",
                  "session-props/props.json: JSON resource"):
            self.assertIn(f, gaps)

    def test_undocumented_json_is_experimental(self):
        exp = self.folder["experimental"]
        self.assertEqual([e["value"] for e in exp], ["[default]Line3/Fill/Active"])
        self.assertTrue(all(e["status"].startswith("experimental") for e in exp))
        scripts = dict((s["name"], s) for s in self.folder["scripts"])
        self.assertEqual(scripts["fill/util"]["status"], "documented")
        self.assertEqual(scripts["ignition/timer-scripts/config.json/scripts/0/script"]["status"], "experimental")

    def test_zip_reads_the_same_as_the_folder_and_is_unchanged(self):
        strip = lambda r: (r["project"], [v[0] for v in r["views"]], sorted(s["name"] for s in r["scripts"]),
                           r["named_queries"] and sorted(n["name"] for n in r["named_queries"]),
                           len(r["gaps"]), [e["value"] for e in r["experimental"]])
        self.assertEqual(strip(self.zipped), strip(self.folder))
        self.assertEqual(sha(self.zip), self.zip_hash)
        self.assertTrue(set(os.listdir(self.tmp)) <= {"FillLine_2026-12-18_0930.zip", "other.zip", "odd.zip",
                                                     "damaged.zip"})

    def test_size_limit_is_a_gap(self):
        old = ignition.MAX_FILE_BYTES
        ignition.MAX_FILE_BYTES = 100
        try:
            got = ignition.read_project(self.zip)
        finally:
            ignition.MAX_FILE_BYTES = old
        self.assertTrue(any("larger than the size limit" in g for g in got["gaps"]))

    def test_damaged_archive_entry_is_a_gap(self):
        z = os.path.join(self.tmp, "damaged.zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zz:
            zz.writestr("project.json", json.dumps({"title": "damaged"}))
            zz.writestr("ignition/x/resource.json", json.dumps({"files": ["config.json"]}))
            zz.writestr("ignition/x/config.json", json.dumps({"script": " ".join(str(n * 7919 % 10007) for n in range(3000))}))
        with open(z, "rb") as f:
            b = bytearray(f.read())
        i = b.find(b"ignition/x/config.json") + 40
        b[i:i + 20] = b"\xff" * 20
        with open(z, "wb") as f:
            f.write(bytes(b))
        try:
            got = ignition.read_project(z)
            self.assertEqual(got["project"]["title"], "damaged")
            self.assertTrue(any("could not be read from the archive" in g for g in got["gaps"]))
        finally:
            os.remove(z)

    def test_entry_names_are_never_used_as_paths(self):
        z = os.path.join(self.tmp, "odd.zip")
        with zipfile.ZipFile(z, "w") as zz:
            zz.writestr("project.json", json.dumps({"title": "odd"}))
            zz.writestr("../outside/resource.json", "{}")
        try:
            got = ignition.read_project(z)
            self.assertEqual(got["project"]["title"], "odd")
            self.assertFalse(os.path.exists(os.path.join(self.tmp, "..", "outside")))
        finally:
            os.remove(z)


class CommandsOnIgnition(unittest.TestCase):
    """The inventory, binding check, dependency map and no-AI deps command run on the project, which stays unchanged."""

    @classmethod
    def setUpClass(cls):
        cls.before = tree_hashes(FIX)
        cls.tmp = tempfile.mkdtemp(prefix="rungstone-ign-cmd-")
        cls.zip = zip_project(os.path.join(cls.tmp, "FillLine.zip"))
        inv = os.path.join(cls.tmp, "inv.json")
        run(os.path.join(HMI, "parse_hmi.py"), TAGS, cls.zip, "-o", inv)
        cls.inv = load(inv)
        vb = os.path.join(cls.tmp, "v.json")
        run(os.path.join(HMI, "verify_bindings.py"), "--hmi", FIX, "--plc", FILL_L5X, "-o", vb)
        cls.vb = load(vb)
        dm = os.path.join(cls.tmp, "d.json")
        run(os.path.join(PLC, "dependency_map.py"), "--plc", FILL_L5X, "--hmi", TAGS, cls.zip, "-o", dm)
        cls.dm = load(dm)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_inputs_unchanged(self):
        self.assertEqual(tree_hashes(FIX), self.before)

    def test_inventory(self):
        sm = self.inv["summary"]
        self.assertEqual((sm["screens"], sm["tags"], sm["alarms"], sm["gaps"]), (1, 16, 5, 13))
        kinds = dict((os.path.basename(f["file"]), f["kind"]) for f in self.inv["files"])
        self.assertEqual(kinds["FillLine.zip"], "ignition-project")
        tags = dict((t["name"], t) for t in self.inv["tags"])
        self.assertEqual(tags["Line3/BatchCountRef"]["plc_ref"]["path"], "Batch_Count.ACC")
        self.assertEqual(tags["Line3/BatchCountRef"]["plc_ref_via"], "Line3/BatchCount")
        self.assertIn("not in the supplied tag exports", tags["Line3/Starter"]["source_unresolved"])
        refs = dict((r["norm"], r) for r in self.inv["refs"])
        writers = refs["hmi_reset_count"]["writers"]
        self.assertIn("script tags_udt.json:tag Line3/Fill/Done valueChanged", writers)
        self.assertIn("Fill/Overview:btnReset (script)", writers)
        self.assertIn("script code.py:reset_batches", writers)
        exp = [s for s in self.inv["scripts"] if s.get("status") == "experimental"]
        self.assertEqual(len(exp), 1)
        self.assertTrue(all(r["status"] == "experimental" for r in exp[0]["plc_writes"]))
        documented = [s for s in self.inv["scripts"] if s["name"] == "reset_batches"][0]
        self.assertNotIn("status", documented["plc_writes"][0])
        self.assertEqual(self.inv["experimental"][0]["plc_ref"]["path"], "Fill_Active")

    def test_binding_check(self):
        status = dict((b["where"], b) for b in self.vb["bindings"])
        self.assertEqual(status["Fill/Overview:nefPreset"]["status"], "resolved")
        self.assertEqual(status["tag Line3/BatchCountRef"]["status"], "resolved")
        self.assertEqual(status["tag Line3/BatchRate"]["status"], "not_plc")
        self.assertEqual(status["tag Line3/LastBatch"]["status"], "not_plc")
        self.assertEqual(status["tag Line3/Fill/Station"]["status"], "broken")
        self.assertIn("{StationTag}", status["tag Line3/Fill/Station"]["why"])
        self.assertEqual(status["tag Line3/Pump/Running"]["status"], "broken")
        self.assertEqual(status["tag Line3/Quiet"]["status"], "resolved")
        exp = [b for b in self.vb["bindings"] if b.get("experimental")]
        self.assertEqual(len(exp), 1)

    def test_dependency_map(self):
        tags = dict((t["tag"], t) for t in self.dm["tags"])
        w = tags["HMI_Reset_Count"]["writers"]
        self.assertIn("tags_udt.json tag Line3/Fill/Done valueChanged script line 3 [hmi]", w)
        self.assertIn("view.json script line 1 [hmi]", w)
        self.assertTrue(any("experimental" in x for x in w))
        self.assertTrue(any("experimental" in x for x in tags["Fill_Active"]["readers"]))
        warn = "\n".join(self.dm["warnings"])
        self.assertIn("window.bin: binary or serialized resource", warn)
        self.assertIn("{StationTag}", warn)
        self.assertNotIn("Line3/ResetCmd", tags)

    def test_no_ai_deps_command(self):
        p = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "rungstone"), "deps", "--plc", FILL_L5X,
                            "--hmi", TAGS, self.zip], capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
