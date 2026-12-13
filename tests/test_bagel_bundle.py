"""Tests for the Bagel bundle writer (skills/rungstone-ops/scripts/bagel_bundle.py, docs/bagel-bundle.md).

The golden bundle in fixtures/ops/pump_station/bagel_bundle_golden/ is the pump station example written
with GOLDEN_ARGS below. After an intended format change, rewrite it with the same arguments (see
regen_golden() in this file) and review the diff before committing.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import ast
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OPS = os.path.join(ROOT, "skills", "rungstone-ops", "scripts")
SCRIPT = os.path.join(OPS, "bagel_bundle.py")
PUMP = os.path.join(ROOT, "fixtures", "ops", "pump_station")
STATE = os.path.join(PUMP, "rungstone_state")
L5X = os.path.join(PUMP, "Pump_Station.L5X")
HIST = os.path.join(PUMP, "historian_2025-06-12.csv")
ALM = os.path.join(PUMP, "alarms_2025-06-12.csv")
GOLDEN = os.path.join(PUMP, "bagel_bundle_golden")
CREATED = "2026-12-12T00:00:00+00:00"
GOLDEN_ARGS = ["--state", STATE, "--historian", HIST, "--alarms", ALM, "--trip-signal", "P101_Run",
               "--lookback", "2m", "--baseline", "5m", "--post", "30s",
               "--around", "2025-06-12T02:28:08", "--before", "30s", "--after", "30s", "--created-at", CREATED]

TABLES = ("tags", "logic_citations", "historian", "alarms", "trips")
TYPES = ("string", "int", "float", "bool", "timestamp", "json")
COLUMNS = {
    "tags": ["name", "meaning", "meaning_basis", "units", "data_type", "scope", "alias_for", "source_file", "safety",
             "in_historian"],
    "logic_citations": ["tag", "member", "program", "routine", "kind", "number", "role", "instruction", "operand",
                        "source_file", "logic"],
    "historian": ["window", "ts", "tag", "value", "value_text", "quality"],
    "alarms": ["window", "ts", "source", "message", "priority", "state"],
    "trips": ["trip", "signal", "direction", "ts", "window", "nearest_precursor_tag", "nearest_precursor_dt_s",
              "nearest_precursor_detail", "earliest_change_tag", "earliest_change_dt_s", "earliest_analog_tag",
              "earliest_analog_dt_s", "simultaneous", "before", "after", "alarms_in_window"],
}


def run(*args, cwd=None):
    p = subprocess.run([sys.executable, "-I", SCRIPT] + list(args), capture_output=True, text=True, cwd=cwd,
                       timeout=120)
    return p.returncode, p.stdout, p.stderr


def write(out, *args, **kw):
    code, so, se = run("--out", out, *args, **kw)
    if code:
        raise AssertionError("bagel_bundle.py exit %d: %s %s" % (code, so, se))
    return json.loads(so)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def read_table(bundle, name, spec):
    """A stdlib stand-in for Bagel's reader: header must equal the declared columns, row count must
    match, and every cell must parse as its declared type."""
    path = os.path.realpath(os.path.join(bundle, spec["file"]))
    assert path.startswith(os.path.realpath(bundle) + os.sep), name
    with open(path, encoding="utf-8", newline="") as f:
        raw = f.read()
    assert not raw.startswith("\ufeff"), "BOM in %s" % name
    assert "\r" not in raw.replace('"\r', ""), "CR line ends in %s" % name
    rows = list(csv.reader(io.StringIO(raw)))
    header, body = rows[0], rows[1:]
    assert header == list(spec["columns"]), (name, header)
    assert len(body) == spec["rows"], (name, len(body), spec["rows"])
    out = []
    for r in body:
        assert len(r) == len(header), (name, r)
        rec = {}
        for col, cell in zip(header, r):
            kind = spec["columns"][col]
            if kind == "int":
                rec[col] = int(cell) if cell else None
            elif kind == "float":
                rec[col] = float(cell) if cell else None
            elif kind == "bool":
                assert cell in ("true", "false", ""), (name, col, cell)
                rec[col] = {"true": True, "false": False}.get(cell)
            elif kind == "json":
                rec[col] = json.loads(cell)
            elif kind == "timestamp":
                assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?([+-]\d\d:\d\d|Z)?$", cell), (name, col, cell)
                rec[col] = cell
            else:
                rec[col] = cell
        out.append(rec)
    return out


def load_bundle(bundle):
    with open(os.path.join(bundle, "manifest.json"), encoding="utf-8") as f:
        m = json.load(f)
    return m, {n: read_table(bundle, n, s) for n, s in m["tables"].items()}


def regen_golden():  # pragma: no cover - maintainer helper, not a test
    shutil.rmtree(GOLDEN, ignore_errors=True)
    write(GOLDEN, *GOLDEN_ARGS)


class FormatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.out = os.path.join(cls.tmp, "bundle")
        cls.summary = write(cls.out, *GOLDEN_ARGS)
        cls.m, cls.t = load_bundle(cls.out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_folder(self):
        self.assertEqual(sorted(os.listdir(self.out)), sorted(["manifest.json"] + [t + ".csv" for t in TABLES]))

    def test_manifest_header(self):
        m = self.m
        self.assertEqual(m["magic"], "rungstone-bundle")
        self.assertEqual(m["format_version"], 1)
        self.assertEqual(m["generator"], "rungstone/bagel_bundle")
        self.assertEqual(m["created_at"], CREATED)
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            self.assertEqual(m["rungstone_version"], json.load(f)["version"])
        self.assertEqual(m["project"], {"name": "Pump Station", "target": None})
        self.assertTrue(m["notes"])
        self.assertIn("time zone", m["time_note"])

    def test_tables_declared_like_gantry(self):
        self.assertEqual(list(self.m["tables"]), list(TABLES))
        for name, spec in self.m["tables"].items():
            self.assertEqual(spec["file"], name + ".csv")
            self.assertEqual(list(spec["columns"]), COLUMNS[name], name)
            self.assertTrue(all(k in TYPES for k in spec["columns"].values()), name)
            self.assertIs(type(spec["rows"]), int)
        self.assertEqual(self.summary["tables"], {n: s["rows"] for n, s in self.m["tables"].items()})

    def test_sources_hashed(self):
        by_path = {s["path"]: s for s in self.m["sources"]}
        self.assertEqual({s["role"] for s in self.m["sources"]}, {"project", "tagmap", "plc", "historian", "alarms"})
        for path, full in (("Pump_Station.L5X", L5X), ("historian_2025-06-12.csv", HIST),
                           ("alarms_2025-06-12.csv", ALM), ("rungstone_state/tagmap.json", os.path.join(STATE, "tagmap.json"))):
            self.assertEqual(by_path[path]["sha256"], sha(full), path)
        self.assertIs(by_path["Pump_Station.L5X"]["changed_since_recorded"], False)
        self.assertEqual(by_path["Pump_Station.L5X"]["recorded_sha256"], sha(L5X))
        self.assertNotIn("recorded_sha256", by_path["rungstone_state/tagmap.json"])

    def test_tags(self):
        tags = {r["name"]: r for r in self.t["tags"]}
        pt = tags["PT_101"]
        self.assertEqual((pt["meaning"], pt["meaning_basis"], pt["units"], pt["data_type"]),
                         ("P-101 suction pressure", "confirmed", "kPa", "REAL"))
        self.assertEqual(pt["source_file"], "Pump_Station.L5X")
        self.assertIs(pt["in_historian"], True)
        # PLC description when the tag map has no entry
        self.assertEqual(tags["PSL_Debounce"]["meaning"], "Low suction pressure debounce, 5 s")
        self.assertEqual(tags["PSL_Debounce"]["meaning_basis"], "comment")
        self.assertIs(tags["PSL_Debounce"]["in_historian"], False)
        self.assertEqual(tags["P101_Run"]["alias_for"], "Local:2:O.Data.0")
        self.assertIs(tags["SR_EStop_OK"]["safety"], True)
        self.assertIs(tags["PT_101"]["safety"], False)
        # historian-only signals appear, defined by the tag map or the historian file
        self.assertEqual(tags["FT_101"]["source_file"], "tagmap.json")
        self.assertEqual(tags["FT_101"]["units"], "m3/h")
        self.assertEqual(len(tags), len({n.lower() for n in tags}), "one row per signal")

    def test_logic_citations(self):
        cites = self.t["logic_citations"]
        writes = [(c["routine"], c["number"], c["instruction"]) for c in cites
                  if c["tag"] == "P101_LowSuct_Trip" and c["role"] == "write"]
        self.assertEqual(writes, [("P101_Control", 2, "OTL"), ("P101_Control", 3, "OTU")])
        dn = [c for c in cites if c["tag"] == "PSL_Debounce" and c["member"] == "DN"]
        self.assertEqual(len(dn), 1)
        self.assertEqual((dn[0]["role"], dn[0]["program"], dn[0]["kind"]), ("read", "Pumps", "rung"))
        self.assertEqual(dn[0]["source_file"], "Pump_Station.L5X")
        self.assertIn("OTL(P101_LowSuct_Trip)", dn[0]["logic"])
        self.assertTrue({c["role"] for c in cites} <= {"read", "write", "unknown"})

    def test_windows_merged(self):
        self.assertEqual(self.m["windows"], [{"window": 1, "start": "2025-06-12T02:27:38", "end": "2025-06-12T02:30:14",
                                              "reasons": ["requested", "trip 1"]}])

    def test_historian_raw_samples(self):
        h = self.t["historian"]
        self.assertTrue(h)
        self.assertTrue(all(r["window"] == 1 for r in h))
        self.assertTrue(all("2025-06-12T02:27:38" <= r["ts"] <= "2025-06-12T02:30:14" for r in h))
        run_ = [(r["ts"], r["value"]) for r in h if r["tag"] == "P101_Run"]
        self.assertIn(("2025-06-12T02:29:42", 1.0), run_)
        self.assertIn(("2025-06-12T02:29:44", 0.0), run_)
        self.assertEqual(len(run_), 79, "every 2 s sample from 02:27:38 to 02:30:14, no downsampling")
        self.assertEqual(len({(r["tag"], r["ts"]) for r in h}), len(h), "no duplicate samples")

    def test_alarms_inside_windows(self):
        a = self.t["alarms"]
        self.assertEqual([(r["ts"], r["source"], r["state"]) for r in a], [
            ("2025-06-12T02:28:08", "PT_101", "ACT"), ("2025-06-12T02:28:52", "LT_100", "ACT"),
            ("2025-06-12T02:29:38", "PSL_101", "ACT"), ("2025-06-12T02:29:44", "P101_FAULT", "ACT"),
            ("2025-06-12T02:29:44", "P101_RUN", "EVT")])
        self.assertTrue(all(r["window"] == 1 for r in a))

    def test_trips(self):
        self.assertEqual(self.m["trip_search"], {"signal": "P101_Run", "direction": "falling", "level": None,
                                                 "lookback_s": 120.0, "baseline_s": 300.0, "post_s": 30.0})
        (t,) = self.t["trips"]
        self.assertEqual((t["trip"], t["signal"], t["ts"], t["window"]), (1, "P101_Run", "2025-06-12T02:29:44", 1))
        self.assertEqual((t["nearest_precursor_tag"], t["nearest_precursor_dt_s"], t["nearest_precursor_detail"]),
                         ("PSL_101", -6.0, "1 -> 0"))
        self.assertEqual([e["tag"] for e in t["simultaneous"]], ["P101_LowSuct_Trip"])
        self.assertIsInstance(t["before"], list)
        self.assertIsInstance(t["after"], list)
        self.assertEqual(t["alarms_in_window"], 5)

    def test_no_promise_words(self):
        with open(os.path.join(self.out, "manifest.json"), encoding="utf-8") as f:
            text = f.read()
        self.assertIsNone(re.search(r"(?i)\b(verified|certified|validated|guaranteed|compliant)\b", text))


class GoldenTests(unittest.TestCase):
    def test_matches_golden(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "bundle")
            write(out, *GOLDEN_ARGS)
            self.assertEqual(sorted(os.listdir(out)), sorted(os.listdir(GOLDEN)))
            for fn in sorted(os.listdir(GOLDEN)):
                with open(os.path.join(GOLDEN, fn), encoding="utf-8", newline="") as f:
                    want = f.read()
                with open(os.path.join(out, fn), encoding="utf-8", newline="") as f:
                    got = f.read()
                if fn == "manifest.json":
                    # the release number moves with every version bump; everything else is fixed
                    want, got = json.loads(want), json.loads(got)
                    want.pop("rungstone_version")
                    got.pop("rungstone_version")
                self.assertEqual(got, want, "%s differs from the golden bundle" % fn)

    def test_golden_reads_back(self):
        m, t = load_bundle(GOLDEN)
        self.assertEqual(m["magic"], "rungstone-bundle")
        self.assertTrue(all(t[n] for n in TABLES), "every golden table has rows")


class BehaviourTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_refuses_non_empty_out(self):
        out = os.path.join(self.d, "b")
        os.makedirs(out)
        with open(os.path.join(out, "keep.txt"), "w") as f:
            f.write("x")
        code, so, se = run("--out", out, "--plc", L5X)
        self.assertEqual(code, 2)
        self.assertIn("not empty", so + se)
        self.assertEqual(os.listdir(out), ["keep.txt"])

    def test_historian_needs_a_window(self):
        code, so, se = run("--out", os.path.join(self.d, "b"), "--plc", L5X, "--historian", HIST)
        self.assertEqual(code, 2)
        self.assertIn("window", so + se)
        self.assertFalse(os.path.exists(os.path.join(self.d, "b")))

    def test_max_rows(self):
        code, so, se = run("--out", os.path.join(self.d, "b"), "--plc", L5X, "--historian", HIST,
                           "--window", "2025-06-12T02:00:00,2025-06-12T03:00:00", "--max-rows", "100")
        self.assertEqual(code, 2)
        self.assertIn("max-rows", so + se)
        self.assertFalse(os.path.exists(os.path.join(self.d, "b")))

    def test_plc_only_without_state(self):
        out = os.path.join(self.d, "b")
        write(out, "--plc", L5X, "--created-at", CREATED, cwd=self.d)
        m, t = load_bundle(out)
        self.assertEqual(m["project"]["name"], "Pump_Station")
        self.assertEqual([s["role"] for s in m["sources"]], ["plc"])
        self.assertEqual(m["windows"], [])
        self.assertIsNone(m["trip_search"])
        self.assertEqual((m["tables"]["historian"]["rows"], m["tables"]["alarms"]["rows"],
                          m["tables"]["trips"]["rows"]), (0, 0, 0))
        self.assertTrue(t["tags"] and t["logic_citations"])

    def test_state_found_from_cwd_and_plc_from_project(self):
        proj = os.path.join(self.d, "site")
        os.makedirs(proj)
        for f in (L5X, HIST, ALM):
            shutil.copy(f, proj)
        shutil.copytree(STATE, os.path.join(proj, ".rungstone"))
        with open(os.path.join(proj, "Pump_Station.L5X"), "a", encoding="utf-8") as f:
            f.write("\n")
        out = os.path.join(self.d, "b")
        write(out, "--alarms", "alarms_2025-06-12.csv", cwd=proj)
        m, t = load_bundle(out)
        src = {s["path"]: s for s in m["sources"]}
        self.assertIs(src["Pump_Station.L5X"]["changed_since_recorded"], True)
        self.assertIs(src["alarms_2025-06-12.csv"]["changed_since_recorded"], False)
        self.assertTrue(any("changed" in n for n in m["notes"]))
        # no windows: every alarm row, window null
        self.assertEqual(len(t["alarms"]), 13)
        self.assertTrue(all(r["window"] is None for r in t["alarms"]))

    def test_trip_level_analog(self):
        out = os.path.join(self.d, "b")
        write(out, "--plc", L5X, "--historian", HIST, "--trip-signal", "PT_101", "--level", "100",
              "--lookback", "1m", "--post", "10s", "--created-at", CREATED)
        m, t = load_bundle(out)
        self.assertEqual(m["trip_search"]["level"], 100.0)
        self.assertTrue(t["trips"])
        self.assertTrue(m["windows"])
        self.assertEqual(m["windows"][0]["reasons"][0], "trip 1")
        for r in t["trips"]:
            self.assertIsNotNone(r["window"])

    def test_unknown_trip_signal(self):
        code, so, se = run("--out", os.path.join(self.d, "b"), "--plc", L5X, "--historian", HIST,
                           "--trip-signal", "No_Such_Tag")
        self.assertEqual(code, 2)
        self.assertIn("No_Such_Tag", so + se)


class ReadOnlyTests(unittest.TestCase):
    """The writer only reads the files it is given: no network, device or process access."""

    ALLOWED = {"argparse", "csv", "datetime", "hashlib", "io", "json", "os", "re", "sys",
               "ops_csv", "historian", "logic_trace", "dependency_map", "parse_project"}

    def test_imports(self):
        with open(SCRIPT, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                mods.add((node.module or "").split(".")[0])
        self.assertTrue(mods <= self.ALLOWED, sorted(mods - self.ALLOWED))

    def test_no_process_or_socket_calls(self):
        with open(SCRIPT, encoding="utf-8") as f:
            text = f.read()
        self.assertIsNone(re.search(r"subprocess|socket|urlopen|os\.system|os\.popen|serial|pycomm|opcua|snap7", text))


class DirectoryEditionTests(unittest.TestCase):
    """The skills-only directory edition must not change: no script, CSV or bundle file ships there."""

    def test_nothing_ships(self):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        try:
            import build_directory
        finally:
            sys.path.pop(0)
        files = build_directory.contents()
        self.assertFalse([p for p in files if "bagel" in p.lower() or p.endswith(".csv")])


if __name__ == "__main__":
    unittest.main()
