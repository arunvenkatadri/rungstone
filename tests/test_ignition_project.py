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
        d = self.tags["_types_/FillStation/Active"]  # the definition itself, bindings unfilled
        self.assertEqual(d["udt_definition"], "FillStation")
        self.assertNotIn("opc_item_path", d)

    def test_missing_parameter_is_a_gap_not_a_guess(self):
        t = self.tags["Line3/Fill/Station"]
        self.assertNotIn("opc_item_path", t)
        self.assertIn("{StationTag}", t["opc_unresolved"])
        self.assertTrue(any("Line3/Fill/Station" in g for g in self.got["gaps"]))

    def test_missing_definition_is_a_gap_and_instance_members_are_still_read(self):
        self.assertTrue(any("Pumps/Transfer" in g and "not in the supplied tag exports" in g for g in self.got["gaps"]))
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
                  "not project resources (no resource.json), not read: README.txt", "timer-scripts/config.json: JSON resource",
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
        # the FillStation definition (its record and 5 members, one with an alarm) is not counted as tags
        self.assertEqual(sm["udt_definitions"], 6)
        self.assertEqual(sum(len(d.get("alarms", [])) for d in self.inv["udt_definitions"]), 1)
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


REV = os.path.join(ROOT, "fixtures", "hmi", "ignition_review")


def parse(*paths):
    return json.loads(run(os.path.join(HMI, "parse_hmi.py"), *paths))


def by_name(items, key="name"):
    return dict((x[key], x) for x in items)


class ReviewFixesPR36(unittest.TestCase):
    """Review of PR #36 on real open-licence Ignition exports; fixtures in fixtures/hmi/ignition_review reproduce
    the shapes found there (none is copied). Each test failed on bd96ee6."""

    @classmethod
    def setUpClass(cls):
        cls.nested = parse(os.path.join(REV, "tags_nested.json"))
        cls.tags = by_name(cls.nested["tags"])

    # B1: a nested instance's parameter bound to the parent's parameter, through every level
    def test_nested_parameter_chain(self):
        self.assertEqual(self.tags["Area1/Skid7/V1/Open"]["plc_ref"]["path"], "DB50,X120.0")
        # the instance overrides one parameter of the member: the definition's other values stay
        self.assertEqual(self.tags["Area1/Skid8/V1/Open"]["plc_ref"]["path"], "DB51,X200.0")
        # a null parameter: not resolved, never a wrong address
        t = self.tags["Area1/Skid9/V1/Open"]
        self.assertNotIn("plc_ref", t)
        self.assertIn("BaseOffset", t["opc_unresolved"])
        self.assertTrue(any("Skid9/V1/Open" in g for g in self.nested["gaps"]))

    # M4: offsets, the expression language, formats and the built-in parameters (UDT Parameters page)
    def test_offsets_formats_builtins(self):
        self.assertEqual(self.tags["Area1/Skid7/V1/Position"]["plc_ref"]["path"], "DB50,INT122")
        self.assertEqual(self.tags["Area1/Skid7/Speed"]["plc_ref"]["path"], "DB60,REAL012")
        self.assertEqual(ignition._resolve("DataPoint{BaseAddress+2|000}", {"BaseAddress": "98"}), ("DataPoint100", []))
        self.assertEqual(ignition._resolve("tag{B+(P*M)|0000}", {"B": "5", "P": "8", "M": "2"})[0], "tag0021")
        doc = {"tags": [{"name": "_types_", "tagType": "Folder", "tags": [
            {"name": "T", "tagType": "UdtType", "tags": [
                {"name": "M", "tagType": "AtomicTag", "valueSource": "opc",
                 "opcItemPath": {"bindType": "parameter", "binding": "[D]{RootInstanceName}.{TagName}@{PathToTag}"}}]}]},
            {"name": "F", "tagType": "Folder", "tags": [{"name": "I", "tagType": "UdtInstance", "typeId": "T"}]}]}
        got = dict((t["name"], t) for t in ignition.read_tags("x.json", doc)["tags"])
        self.assertEqual(got["F/I/M"]["opc_item_path"], "[D]I.M@F/I/M")

    # B2: an alarm override on an instance member is merged onto the definition's alarm, property by property
    def test_alarm_override_merged(self):
        al = dict(((a["tag"], a["name"]), a) for a in self.nested["alarms"])
        hi = al[("Area1/Skid7/Speed", "HiSpeed")]
        self.assertEqual((hi["condition"], hi["setpoint"], hi["priority"], hi.get("disabled")),
                         ("AboveValue", 1800, "High", True))
        self.assertIn(("Area1/Skid7/Speed", "LoSpeed"), al)
        tmp = tempfile.mkdtemp()
        try:
            run(os.path.join(HMI, "migrate_tags.py"), "--hmi", os.path.join(REV, "tags_nested.json"), "--to",
                "ignition-json", "--out", tmp, "-o", os.path.join(tmp, "r.json"))
            found = {}

            def walk(o, path):
                for a in o.get("alarms", []):
                    found[(path, a["name"])] = a
                for c in o.get("tags", []):
                    walk(c, path + "/" + c["name"])
            walk(load(os.path.join(tmp, "DRAFT_tags_ignition.json")), "")
            self.assertIs(found[("/Area1/Skid7/Speed", "HiSpeed")]["enabled"], False)
            self.assertFalse([k for k in found if "_types_" in k[0]])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # B3: a file holding only definitions is read, and definitions in another file of the run are used
    def test_definitions_only_and_split_files(self):
        d = parse(os.path.join(REV, "udt_split", "line_udts.json"))
        defs = by_name(d["udt_definitions"])
        self.assertIn("_types_/line_core/Line/Pressure", defs)
        self.assertEqual([a["name"] for a in defs["_types_/line_core/Line/Pressure"]["alarms"]], ["High pressure"])
        both = parse(os.path.join(REV, "udt_split"))
        t = by_name(both["tags"])
        self.assertEqual(t["Line2/Running"]["plc_ref"]["path"], "Line[2].Running")
        self.assertFalse([g for g in both["gaps"] if "not in the supplied tag exports" in g])

    # M1: named-query metadata in resource.json, QueryString parameters, stored procedures
    def test_named_query_metadata(self):
        d = parse(os.path.join(REV, "Packer"))
        q = by_name(d["ignition_projects"][0]["named_queries"])
        self.assertEqual(q["Packing/ByColumn"]["querystring_parameters"], ["column"])
        self.assertEqual(q["Packing/ByColumn"]["metadata"]["type"], "Query")
        self.assertIn("experimental", q["Packing/ByColumn"]["metadata"]["status"])
        self.assertIs(q["Packing/Archive"]["writes_database"], True)
        self.assertEqual(q["Packing/Purge"]["sql"], "not in the export")
        self.assertEqual(ignition.named_query("p", "EXEC dbo.x")["writes_database"], "unknown")
        self.assertEqual(ignition.named_query("c", "WITH new_u AS (SELECT 1) SELECT * FROM new_u JOIN users u ON 1=1")
                         ["tables"], ["users"])

    # M2: a project on positive evidence only; tag exports inside a project are read; other files one gap a folder
    def test_project_detection(self):
        self.assertFalse(ignition.is_project(os.path.join(REV, "web")))
        self.assertTrue(ignition.is_project(os.path.join(REV, "Packer")))
        d = parse(os.path.join(REV, "web"))
        self.assertEqual(sorted(t["name"] for t in d["tags"]), ["Boiler/Run", "Boiler/Temp"])
        self.assertFalse([s for s in d["scripts"] if "tsconfig" in s.get("file", "")])
        d = parse(os.path.join(REV, "Packer"))
        self.assertIn("Packer/Rate", set(t["name"] for t in d["tags"]))
        docker = [g for g in d["gaps"] if "docker/" in g]
        self.assertEqual(len(docker), 1)
        self.assertIn("2 file(s)", docker[0])

    # M3: Perspective scripts outside component events are read (experimental), with their tag writes
    def test_view_scripts(self):
        d = parse(os.path.join(REV, "Packer"))
        sc = [s for s in d["scripts"] if s.get("pointer")]
        kinds = sorted(s["kind"] for s in sc)
        self.assertEqual(kinds, ["custom method", "message handler", "property change script", "script transform"])
        self.assertTrue(all(s["status"] == "experimental" for s in sc))
        writes = sorted(r["path"] for s in sc for r in s.get("plc_writes", []))
        self.assertEqual(writes, ["Pack_Count", "Pack_Mode", "Pack_Stop"])

    # minors
    def test_minor_cases(self):
        self.assertFalse([g for g in self.nested["gaps"] if "Label" in g])  # memory tag, opcItemPath ""
        doc = {"tags": [{"name": "I", "tagType": "UdtInstance", "typeId": "Gone",
                         "tags": [{"name": "Sp", "tagType": "AtomicTag", "documentation": "x"}]},
                        {"name": "_types_", "tagType": "Folder", "tags": [
                            {"name": "P", "tagType": "UdtType", "tags": [
                                {"name": "A", "tagType": "AtomicTag", "valueSource": "opc",
                                 "opcItemPath": "ns=1;s=[{DeviceName}]Tag"}]}]},
                        {"name": "J", "tagType": "UdtInstance", "typeId": "P"}]}
        got = ignition.read_tags("m.json", doc)
        t = dict((x["name"], x) for x in got["tags"])
        self.assertEqual(t["I/Sp"]["value_source"], "not stated")
        self.assertIn("not as a parameter binding", t["J/A"]["opc_unresolved"])


    # Corpus run: a view whose propConfig, events and children hold plain strings stopped the whole run
    def test_view_with_string_entries(self):
        out = parse(os.path.join(REV, "odd_view"))
        self.assertEqual(len(out["screens"]), 1)
        refs = [b.get("tag") or b.get("path") or json.dumps(b) for s in out["screens"] for o in s["objects"]
                for b in o.get("bindings", [])]
        self.assertTrue(any("Area/Level" in r for r in refs), refs)



def _tag_nodes(node, out):
    """Every dict inside a tag export (tags, alarms, parameters, event scripts, bound values)."""
    if isinstance(node, dict):
        out.append(node)
        for v in node.values():
            _tag_nodes(v, out)
    elif isinstance(node, list):
        for v in node:
            _tag_nodes(v, out)
    return out


class ReviewFixesPR36Round2(unittest.TestCase):
    """Re-review of PR #36 at 7bdda43 on real exports. Each test failed on 7bdda43."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, HMI)
        import parse_hmi
        import verify_bindings
        cls.ph, cls.vb = parse_hmi, verify_bindings

    def run_inv(self, docs):
        """parse_hmi's tag path, in process: tags, reference resolution, cross-references, binding records."""
        ph = self.ph
        types = {}
        for _, d in docs:
            ignition.collect_types(d, types)
        res = {"files": [], "screens": [], "tags": [], "alarms": [], "scripts": [], "gaps": [], "warnings": [],
               "udt_definitions": []}
        tag_map = {}
        for f, d in docs:
            got = ph.ign_tags_json(f, d, tag_map, res["warnings"], types)
            res["tags"].extend(got[0])
            res["alarms"].extend(got[1])
            res["scripts"].extend(got[2])
            res["gaps"].extend(got[3])
            res["udt_definitions"].extend(got[4])
        ph.resolve_reference_tags(res, tag_map)
        res["refs"] = ph.aggregate(res)
        res["bindings"] = self.vb.hmi_bindings(res)
        json.dumps(res)
        return res

    # Major 1: gw-resources nodeconfig.json holds a single tag node with no name (Flintium, pidbot-manager)
    def test_nameless_node(self):
        p = os.path.join(tempfile.mkdtemp(), "nodeconfig.json")
        with open(p, "w") as f:
            json.dump({"tagType": "AtomicTag", "valueSource": "memory", "dataType": "Int4"}, f)
        out = parse(p)
        self.assertEqual(out["summary"]["tags"], 0)
        self.assertTrue(any("no name" in g and "not read" in g for g in out["gaps"]), out["gaps"])
        p2 = os.path.join(tempfile.mkdtemp(), "inv.json")
        with open(p2, "w") as f:
            json.dump({"tags": [{"tagType": "UdtInstance", "typeId": "X"},
                                {"name": "F", "tagType": "Folder", "tags": [{"tagType": "Folder", "tags": []}]}]}, f)
        out = parse(p2)
        self.assertGreaterEqual(sum("no name" in g for g in out["gaps"]), 2, out["gaps"])

    # Major 1: no input may crash the reader; every key of every node removed, or given a value of another type
    def test_malformed_nodes_never_crash(self):
        bases = [(os.path.basename(f), load(f)) for f in (
            TAGS, os.path.join(REV, "tags_nested.json"), os.path.join(REV, "udt_split", "line_udts.json"),
            os.path.join(REV, "udt_split", "line_tags.json"))]
        odd = (None, "x", 7, True, [], {}, [None, "x"], {"bindType": "parameter"}, {"bindType": "Expression"})
        runs = 0
        for i, (fname, base) in enumerate(bases):
            others = [b for j, b in enumerate(bases) if j != i]
            nodes = _tag_nodes(base, [])
            for n_idx in range(len(nodes)):
                for key in list(nodes[n_idx].keys()):
                    for val in (KeyError,) + odd:
                        doc = json.loads(json.dumps(base))
                        node = _tag_nodes(doc, [])[n_idx]
                        if val is KeyError:
                            del node[key]
                        else:
                            node[key] = val
                        try:
                            self.run_inv([(fname, doc)] + others)
                        except Exception as e:  # noqa: BLE001 - the point of the test
                            self.fail("%s: node %d key %r = %r: %s: %s" % (fname, n_idx, key, val,
                                                                           type(e).__name__, e))
                        runs += 1
        self.assertGreater(runs, 1000)

    # Major 2: a UDT definition member is not a live tag
    def test_definitions_are_not_live_tags(self):
        out = parse(os.path.join(REV, "tags_nested.json"))
        self.assertTrue(out["udt_definitions"])
        self.assertEqual(out["summary"]["udt_definitions"], len(out["udt_definitions"]))
        self.assertFalse([t["name"] for t in out["tags"] if t.get("udt_definition") or t.get("tag_type") == "UdtType"])
        self.assertFalse([t for t in out["tags"] if t["name"].startswith("_types_/")])
        self.assertFalse([a for a in out["alarms"] if a.get("udt_definition")])
        for r in out["refs"]:
            self.assertFalse([w for w in r.get("readers", []) + r.get("writers", []) if "_types_/" in w], r)
        self.assertEqual(out["summary"]["tags"], len(out["tags"]))
        # definition alarms and event scripts stay with their definition
        defs = by_name(out["udt_definitions"])
        self.assertTrue(any(d.get("alarms") for d in defs.values()))
        # definitions-only file: no tags, no bindings
        only = parse(os.path.join(REV, "udt_split", "line_udts.json"))
        self.assertEqual(only["summary"]["tags"], 0)
        self.assertGreater(only["summary"]["udt_definitions"], 0)
        for inv in (out, only):
            self.assertFalse([b["where"] for b in self.vb.hmi_bindings(inv) if "_types_/" in b["where"]])
        self.assertEqual(self.vb.hmi_bindings(only), [])

    # The alarm-override merge is checked on the reproduction only (no real export has instance alarm overrides)
    def test_alarm_override_labelled_experimental(self):
        out = parse(os.path.join(REV, "tags_nested.json"))
        al = dict(((a["tag"], a["name"]), a) for a in out["alarms"])
        hi = al[("Area1/Skid7/Speed", "HiSpeed")]
        self.assertEqual(hi.get("status"), "experimental")
        self.assertIn("not checked against a real export", hi.get("reading", ""))
        self.assertIsNone(al[("Area1/Skid8/Speed", "HiSpeed")].get("status"))
        rep = json.loads(run(os.path.join(HMI, "migrate_tags.py"), "--hmi", os.path.join(REV, "tags_nested.json"),
                             "--to", "ignition-json", "--out", tempfile.mkdtemp()))
        merged = [r for r in rep["review"] if r.get("issue") == "override merged"]
        self.assertEqual(merged[0]["alarms"], ["HiSpeed"])
        # Skid8/Speed and Skid9/Speed read one address: each keeps its own two alarms, not the other's
        per_tag = {}
        for a in rep["alarms"]:
            per_tag.setdefault(a["tag"], []).append(a["alarm"])
        self.assertEqual(per_tag["Area1/Skid8/Speed"], ["HiSpeed", "LoSpeed"])
        self.assertEqual(per_tag["Area1/Skid9/Speed"], ["HiSpeed", "LoSpeed"])

    # Round 3: two Ignition tags on one address keep their own alarms, in every target; the disabled one stays off
    def test_shared_address_alarms(self):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import test_aveva
        doc = {"name": "", "tagType": "Provider", "tags": [{"name": "Area", "tagType": "Folder", "tags": [
            {"name": "Level", "tagType": "AtomicTag", "valueSource": "opc", "dataType": "Float4",
             "opcServer": "Ignition OPC UA Server", "opcItemPath": "ns=1;s=[PLC1]Tank.Level",
             "alarms": [{"name": "HiLevel", "mode": "AboveValue", "setpointA": 90, "priority": "High"}]},
            {"name": "LevelDisplay", "tagType": "AtomicTag", "valueSource": "opc", "dataType": "Float4",
             "opcServer": "Ignition OPC UA Server", "opcItemPath": "ns=1;s=[PLC1]Tank.Level",
             "alarms": [{"name": "LoLevel", "mode": "BelowValue", "setpointA": 10, "priority": "Low",
                         "enabled": False}]}]}]}
        tmp = tempfile.mkdtemp()
        src = os.path.join(tmp, "shared.json")
        with open(src, "w") as f:
            json.dump(doc, f)
        for to in test_aveva.TARGETS:
            out, rep = test_aveva.migrate_paths([src], to, tmp)
            got = sorted(test_aveva.placed_alarms(out, to))
            if to == "ignition-json":
                self.assertEqual(got, [("Area/Level", "HiLevel", True), ("Area/LevelDisplay", "LoLevel", False)], to)
            else:
                self.assertEqual([(t.replace(".", "/").replace("_", "/"), a) for t, a, _ in got], [("Area/Level", "HiLevel")], to)

    # Minor: a plain-text {Param} OPC path gives no PLC address
    def test_plain_text_param_gives_no_address(self):
        doc = {"tags": [{"name": "_types_", "tagType": "Folder", "tags": [
            {"name": "P", "tagType": "UdtType", "tags": [
                {"name": "A", "tagType": "AtomicTag", "valueSource": "opc", "opcItemPath": "ns=1;s=[{DeviceName}]Tag",
                 "alarms": [{"name": "Hi", "mode": "AboveValue", "setpointA": 5}]}]}]},
            {"name": "J", "tagType": "UdtInstance", "typeId": "P"}]}
        res = self.run_inv([("m.json", doc)])
        t = by_name(res["tags"])["J/A"]
        self.assertIsNone(t.get("plc_ref"))
        self.assertTrue(t.get("opc_unresolved"))
        self.assertFalse([a for a in res["alarms"] if a.get("plc_ref")])
        p = os.path.join(tempfile.mkdtemp(), "plain.json")
        with open(p, "w") as f:
            json.dump(doc, f)
        out = os.path.join(tempfile.mkdtemp(), "deps.json")
        run(os.path.join(PLC, "dependency_map.py"), "--plc", FILL_L5X, "--hmi", p, "-o", out)
        self.assertNotIn('"plain.json tag J/A"', open(out).read())  # not a reference to PLC tag "Tag"

    # Minor: members of a nested stub whose definition is missing are not "memory"
    def test_nested_stub_without_definition(self):
        doc = {"tags": [{"name": "I", "tagType": "UdtInstance", "typeId": "Gone", "tags": [
            {"name": "Sub", "tagType": "UdtInstance", "tags": [{"name": "Tag", "tagType": "AtomicTag"}]},
            {"name": "Meta", "tags": [{"name": "Tag", "tagType": "AtomicTag"}]}]}]}
        got = ignition.read_tags("m.json", doc)
        t = by_name(got["tags"])
        self.assertEqual(t["I/Sub/Tag"]["value_source"], "not stated")
        self.assertEqual(t["I/Meta/Tag"]["value_source"], "not stated")

    # Minor: JSON that is neither a tag export nor a view, outside a project, is named in a warning
    def test_other_json_named(self):
        out = parse(os.path.join(REV, "web"))
        kinds = dict((os.path.basename(f["file"]), f["kind"]) for f in out["files"])
        self.assertEqual(kinds.get("tsconfig.json"), "unknown")
        self.assertTrue(any("tsconfig.json" in w and "not read" in w for w in out["warnings"] + out["gaps"]),
                        out["warnings"] + out["gaps"])


class ReviewFixesPR36Round5(unittest.TestCase):
    """Re-review 5 of PR #36 (e4ca3d2). Each test failed on e4ca3d2."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, HMI)
        import migrate_tags
        cls.mt = migrate_tags

    # M1: migrate_tags stopped on project scripts (virtual Project!resource paths) and tag event scripts (no line)
    def test_migrate_ignition_inputs(self):
        odd = os.path.join(tempfile.mkdtemp(), "view.json")  # a script event with no action kind, a text position
        with open(odd, "w") as f:
            json.dump({"root": {"type": "ia.container.coord", "meta": {"name": "root"}, "children": [
                {"type": "ia.input.button", "meta": {"name": "Btn"}, "position": {"x": "50%", "y": 10},
                 "events": {"onClick": {"script": {"value": "x = 1"}, "other": "text"}}}]}},
                f)
        inputs = [[PROJECT], [TAGS], [PROJECT, TAGS], [os.path.join(ROOT, "fixtures", "hmi", "ignition_project")],
                  [REV], [os.path.join(REV, "Packer")], [OLD_FIX], [odd]]
        got = parse(odd)
        self.assertEqual(len(got["screens"]), 1)  # read, not turned into a gap
        self.assertEqual(sum("event other is not in the handler layout" in w for w in got["warnings"]), 1, got["warnings"])
        for paths in inputs:
            for to in ("ignition-json", "wincc-csv", "factorytalk-csv"):
                out = tempfile.mkdtemp()
                rep = json.loads(run(os.path.join(HMI, "migrate_tags.py"), "--hmi", *paths, "--to", to,
                                     "--out", out, "--screens"))
                stubs = [f for f in rep["files"] if os.sep + "DRAFT_scripts" + os.sep in f]
                self.assertTrue(stubs or not os.path.isdir(os.path.join(out, "DRAFT_scripts")), paths)
                self.assertFalse([r for r in rep["review"] if r.get("issue") == "script source not found"],
                                 (paths, to))
        # the original text is in each stub, for a project library script and a tag event script
        out = tempfile.mkdtemp()
        rep = json.loads(run(os.path.join(HMI, "migrate_tags.py"), "--hmi", PROJECT, TAGS, "--to", "ignition-json",
                             "--out", out))
        texts = [open(f, encoding="utf-8").read() for f in rep["files"] if "DRAFT_scripts" in f]
        self.assertTrue(any("def reset_batches" in t for t in texts))
        self.assertTrue(any("valueChanged" in t and "---- original (not executed) ----\n" in t
                            and t.split("---- original (not executed) ----\n")[1].strip() for t in texts))

    # M1: a script whose source cannot be found gives a stub and a review item, not a traceback
    def test_script_source_not_found(self):
        got, why = self.mt.script_source({"file": "/nowhere/x.py", "line": 3, "lines": 2, "name": "f"})
        self.assertIsNone(got)
        self.assertIn("/nowhere/x.py", why)
        got, why = self.mt.script_source({"file": TAGS, "name": "tag x valueChanged"})
        self.assertIsNone(got)
        self.assertIn("line", why)
        got, why = self.mt.script_source({"file": "P!a/b.py", "text": "x = 1\n", "name": "f"})
        self.assertEqual((got, why), ("x = 1", None))

    def migrate_inv(self, inv, to):
        import contextlib
        import io
        real = self.mt.parse_hmi.parse_paths
        self.mt.parse_hmi.parse_paths = lambda paths: json.loads(json.dumps(inv))
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                self.mt.main(["--hmi", "x", "--to", to, "--out", tempfile.mkdtemp()])
        finally:
            self.mt.parse_hmi.parse_paths = real
        return json.loads(buf.getvalue())

    # m1: alarm owners come from the tags that are written, not from UDT records
    def test_owners_from_written_tags(self):
        alarm = {"condition": "AboveValue", "setpoint": 5, "priority": "High", "platform": "WinCC", "file": "a.csv"}
        inv = {"files": [], "screens": [], "scripts": [], "warnings": [], "gaps": [], "udt_definitions": [],
               "tags": [{"name": "_types_/Valve/Cmd", "udt_definition": "Valve", "platform": "Ignition", "file": "t",
                         "plc_ref": {"path": "V1", "norm": "v1"}},
                        {"name": "Area/V1", "tag_type": "UdtInstance", "platform": "Ignition", "file": "t"},
                        {"name": "Real", "platform": "Ignition", "file": "t", "plc_ref": {"path": "R", "norm": "r"},
                         "access": "read"}],
               "alarms": [dict(alarm, name="A1", tag="Gone", plc_ref={"path": "V1", "norm": "v1"}),
                          dict(alarm, name="A2", tag="Area/V1")]}
        for to in ("ignition-json", "wincc-csv", "factorytalk-csv"):
            rep = self.migrate_inv(inv, to)
            self.assertFalse([r for r in rep["review"] if r.get("issue") == "matched by address"], to)
            self.assertFalse([a for a in rep["alarms"] if a["tag"].startswith("_types_")], to)
            if to == "ignition-json":
                a2 = [r for r in rep["review"] if r.get("alarm") == "A2" and r.get("issue") == "not written"]
                self.assertTrue(a2 and "UDT" in a2[0]["detail"], rep["review"])


class ReviewFixesPR36Round6(unittest.TestCase):
    """Re-review 6 of PR #36 (086111f). Each test failed on 086111f."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, HMI)
        import migrate_tags
        cls.mt = migrate_tags

    migrate_inv = ReviewFixesPR36Round5.migrate_inv

    # n1: stub names differing only in case must not overwrite each other on a case-insensitive file system
    def test_stub_names_case_insensitive(self):
        scr = {"file": "/x/lib.py", "language": "python", "reads": [], "writes": [], "side_effects": [], "lines": 1}
        inv = {"files": [], "screens": [], "warnings": [], "gaps": [], "tags": [], "alarms": [],
               "scripts": [dict(scr, name="Foo", text="first = 1"), dict(scr, name="foo", text="second = 2"),
                           dict(scr, name="FOO", text="third = 3")]}
        rep = self.migrate_inv(inv, "ignition-json")
        stubs = [f for f in rep["files"] if "DRAFT_scripts" in f]
        self.assertEqual(len(stubs), 3)
        self.assertEqual(len(set(f.lower() for f in stubs)), 3, stubs)
        texts = sorted(open(f, encoding="utf-8").read().split("(not executed) ----\n")[1].strip() for f in stubs)
        self.assertEqual(texts, ["first = 1", "second = 2", "third = 3"])
        rep2 = self.migrate_inv(inv, "ignition-json")  # same names on every run
        self.assertEqual([os.path.basename(f) for f in stubs],
                         [os.path.basename(f) for f in rep2["files"] if "DRAFT_scripts" in f])

    # n2: an event handler that is not read is a review item, not only a warning
    def test_unread_handler_is_review_item(self):
        view = os.path.join(tempfile.mkdtemp(), "view.json")
        with open(view, "w") as f:
            json.dump({"root": {"type": "ia.container.coord", "meta": {"name": "root"}, "children": [
                {"type": "ia.input.button", "meta": {"name": "Btn"},
                 "events": {"onClick": {"script": {"value": "system.tag.writeBlocking(['[default]A'], [1])"}}}}]}}, f)
        for to in ("ignition-json", "wincc-csv", "factorytalk-csv"):
            rep = json.loads(run(os.path.join(HMI, "migrate_tags.py"), "--hmi", view, "--to", to,
                                 "--out", tempfile.mkdtemp()))
            items = [r for r in rep["review"] if r.get("issue") == "event handler not read"]
            self.assertEqual(len(items), 1, (to, rep["review"]))
            self.assertIn("Btn", items[0]["detail"])
            self.assertEqual(items[0]["risk"], "high")


if __name__ == "__main__":
    unittest.main()
