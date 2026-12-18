"""PID loop analysis (skills/rungstone-ops/scripts/pid_*.py) against simulated loops with known truth.

The fixtures in fixtures/ops/pid/ come from fixtures/ops/gen/make_pid_fixtures.py: FOPDT processes with known
gain, time constant and dead time under a discrete PID, and truth.json holds those parameters and the reference
metrics from a noise-free run of each loop. The tests check the metrics and fitted models against that truth
within stated tolerances, the vendor unit conversions exactly, the safety exclusion, and the wording rules.

python3 -m unittest discover -s tests -p 'test_pid.py'
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-ops", "scripts")
FIX = os.path.join(ROOT, "fixtures", "ops", "pid")
sys.path.insert(0, SCRIPTS)
import pid_block as pb  # noqa: E402
import pid_forms as pf  # noqa: E402
import pid_metrics as pm  # noqa: E402
import pid_model as md  # noqa: E402

with open(os.path.join(FIX, "truth.json")) as _f:
    TRUTH = json.load(_f)

# Words an output must never use about its own results (starting ranges are not settings).
BANNED = re.compile(r"(?i)\b(?:safe|safely|verified|validated|optimal|optimum|optimi[sz]ed|certified|guarantee[sd]?"
                    r"|recommend\w*)\b")
REQUIRED = ("The engineer decides whether to change anything, tests any change under the site's procedures",
            "owns the result", "was not checked on the process", "## Not assessed")


def run_loop(name, *extra, out=None):
    """Run pid_loop.py on one fixture loop; returns (report dict, markdown, svg text or None)."""
    loop = TRUTH["loops"][name]
    tag = loop["tags"]
    args = [os.path.join(FIX, loop["file"]), "--sp", tag + "_SP", "--pv", tag + "_PV", "--op", tag + "_OP"]
    if name != "compressed":
        args += ["--mode", tag + "_MODE"]
    d = out or tempfile.mkdtemp()
    p = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "pid_loop.py")] + args + list(extra) + ["--out", d],
                       capture_output=True, text=True, timeout=300)
    if p.returncode != 0:
        raise AssertionError(p.stdout + p.stderr)
    summary = json.loads(p.stdout)
    with open(summary["json"]) as f:
        rep = json.load(f)
    with open(summary["report"]) as f:
        text = f.read()
    svg = None
    if summary["chart"]:
        with open(summary["chart"]) as f:
            svg = f.read()
    return rep, text, svg


def possible(rep):
    return {c["cause"].split(" (")[0] for c in rep["possible_causes"] if c["status"] == "possible"}


def near(test, got, want, rel=None, abs_=None, what=""):
    tol = max(abs(want) * (rel or 0), abs_ or 0)
    test.assertLessEqual(abs(got - want), tol, "%s: got %r, truth %r (tolerance %r)" % (what, got, want, tol))


class Cache(object):
    reports = {}

    @classmethod
    def get(cls, name, *extra):
        key = (name,) + extra
        if key not in cls.reports:
            cls.reports[key] = run_loop(name, *extra)
        return cls.reports[key]


class ConversionTests(unittest.TestCase):
    """Vendor forms and units, exactly (to 12 decimal places)."""

    def isa(self, block):
        d = pf.interpret(block)
        self.assertEqual(d["problems"], [], d["problems"])
        return d["kc_block_isa"], d["ti_s"], d["td_s"], d

    def close(self, got, want):
        for g, w in zip(got, want):
            if w is None:
                self.assertIsNone(g)
            else:
                self.assertAlmostEqual(g, w, places=12)

    def test_pide_dependent_and_independent(self):
        kc, ti, td, d = self.isa({"type": "PIDE", "params": {"PGain": 2.0, "IGain": 0.5, "DGain": 0.1,
                                                             "DependIndepend": 0, "ControlAction": 0}})
        self.close((kc, ti, td), (2.0, 30.0, 6.0))
        self.assertEqual((d["form"], d["basis"], d["action"]), ("isa", "percent_of_span", "reverse"))
        kc, ti, td, d = self.isa({"type": "PIDE", "params": {"PGain": 2.0, "IGain": 4.0, "DGain": 0.2,
                                                             "DependIndepend": 1, "ControlAction": 1}})
        self.close((kc, ti, td), (2.0, 30.0, 6.0))
        self.assertEqual((d["form"], d["action"]), ("parallel", "direct"))
        vals = {n: v for n, v, _ in pf.block_values("rockwell_pide", "parallel", 2.0, 30.0, 6.0)}
        self.close((vals["PGain"], vals["IGain"], vals["DGain"]), (2.0, 4.0, 0.2))
        vals = {n: v for n, v, _ in pf.block_values("rockwell_pide", "isa", 2.0, 30.0, 6.0)}
        self.close((vals["PGain"], vals["IGain"], vals["DGain"]), (2.0, 0.5, 0.1))

    def test_rockwell_pid(self):
        kc, ti, td, d = self.isa({"type": "rockwell_pid", "params": {"KP": 1.5, "KI": 0.25, "KD": 0.05, "PE": 1, "CA": 1}})
        self.close((kc, ti, td), (1.5, 15.0, 3.0))
        self.assertEqual(d["action"], "reverse")
        kc, ti, td, d = self.isa({"type": "rockwell_pid", "params": {"KP": 1.5, "KI": 0.1, "KD": 0.6, "PE": 0, "CA": 0}})
        self.close((kc, ti, td), (1.5, 15.0, 0.4))
        self.assertEqual(d["action"], "direct")
        vals = {n: v for n, v, _ in pf.block_values("rockwell_pid", "parallel", 1.5, 15.0, 0.4)}
        self.close((vals["KP"], vals["KI"], vals["KD"]), (1.5, 0.1, 0.6))

    def test_siemens(self):
        kc, ti, td, d = self.isa({"type": "PID_Compact", "params": {"Retain.CtrlParams.Gain": 6.0, "Retain.CtrlParams.Ti": 60.0,
                                                                    "Retain.CtrlParams.Td": 5.0, "Config.InvertControl": "true"}})
        self.close((kc, ti, td), (6.0, 60.0, 5.0))
        self.assertEqual((d["basis"], d["action"]), ("percent_per_eu", "direct"))
        d = pf.interpret({"type": "PID_Compact", "params": {"Retain.CtrlParams.Gain": 1.0, "Retain.CtrlParams.Ti": 0.0}})
        self.assertIsNone(d["ti_s"])  # Ti = 0 switches integral action off
        self.assertEqual(d["action"], "reverse")  # vendor default, stated as an assumption
        self.assertTrue(any("vendor default" in x for x in d["assumptions"]))
        kc, ti, td, d = self.isa({"type": "CONT_C", "params": {"GAIN": -0.5, "TI": "T#1M30S", "TD": "T#500MS", "D_SEL": "TRUE"}})
        self.close((kc, ti, td), (-0.5, 90.0, 0.5))
        self.assertEqual((d["basis"], d["action"]), ("raw", "direct"))
        kc, ti, td, d = self.isa({"type": "CONT_C", "params": {"GAIN": 0.5, "TI": "T#20S", "TD": "T#5S"}})
        self.assertEqual(td, 0.0)  # D_SEL defaults to FALSE
        kc, ti, td, d = self.isa({"type": "CONT_C", "params": {"GAIN": 0.5, "TI": "T#20S", "I_SEL": False}})
        self.assertIsNone(ti)

    def test_codesys_and_twincat(self):
        kc, ti, td, d = self.isa({"type": "codesys_pid", "params": {"KP": 0.4, "TN": 1.6, "TV": 0.25}})
        self.close((kc, ti, td), (0.4, 1.6, 0.25))
        self.assertEqual((d["basis"], d["action"]), ("raw", "reverse"))
        kc, ti, td, d = self.isa({"type": "FB_CTRL_PID", "params": {"fKp": 0.25, "tTn": "T#2M30S", "tTv": "T#1S500MS",
                                                                    "tCtrlCycleTime": "T#100MS"}})
        self.close((kc, ti, td), (0.25, 150.0, 1.5))
        self.assertAlmostEqual(d["sample_time_s"], 0.1, places=12)

    def test_forms(self):
        self.close(pf.to_isa("series", 2.0, 40.0, 10.0), (2.5, 50.0, 8.0))
        self.close(pf.from_isa("series", 2.5, 50.0, 8.0), (2.0, 40.0, 10.0))
        self.close(pf.to_isa("parallel", 2.0, 0.05, 10.0), (2.0, 40.0, 5.0))
        self.close(pf.from_isa("parallel", 2.0, 40.0, 5.0), (2.0, 0.05, 10.0))
        with self.assertRaises(ValueError):
            pf.from_isa("series", 1.0, 10.0, 3.0)  # Ti < 4 Td
        self.close(pf.from_isa("series", 1.0, 20.0, 5.0), (0.5, 10.0, 10.0))  # Ti = 4 Td: the boundary

    def test_units_and_basis(self):
        self.assertAlmostEqual(pf.ti_to_unit(30.0, "repeats_per_min"), 2.0, places=12)
        self.assertAlmostEqual(pf.ti_from_unit(2.0, "repeats_per_min"), 30.0, places=12)
        self.assertAlmostEqual(pf.ti_to_unit(30.0, "min_per_repeat"), 0.5, places=12)
        self.assertAlmostEqual(pf.ti_to_unit(30.0, "repeats_per_s"), 1.0 / 30.0, places=12)
        self.assertIsNone(pf.ti_from_unit(0.0, "s"))
        self.assertAlmostEqual(pf.gain_from_raw(0.2, "percent_of_span", 200.0, 100.0), 0.4, places=12)
        self.assertAlmostEqual(pf.gain_to_raw(0.4, "percent_of_span", 200.0, 100.0), 0.2, places=12)
        self.assertAlmostEqual(pf.gain_from_raw(3.0, "percent_per_eu", None, 50.0), 6.0, places=12)
        self.assertAlmostEqual(pf.gain_to_raw(6.0, "percent_per_eu", None, 50.0), 3.0, places=12)
        self.assertEqual(pf.gain_from_raw(0.7, "raw"), 0.7)
        with self.assertRaises(pf.SpanNeeded):
            pf.gain_from_raw(0.2, "percent_of_span", None, 100.0)
        d = pf.interpret({"type": "isa", "gain_unit": "pb", "params": {"Kc": 250.0, "Ti": 60.0, "action": "reverse"}})
        self.assertAlmostEqual(d["kc_block_isa"], 0.4, places=12)
        d = pf.interpret({"type": "isa", "units": {"integral": "repeats_per_min", "derivative": "min"},
                          "params": {"Kc": 1.0, "Ti": 4.0, "Td": 0.1, "action": "reverse"}})
        self.close((d["ti_s"], d["td_s"]), (15.0, 6.0))

    def test_time_literals(self):
        self.assertAlmostEqual(pf.number("T#1h2m3s4ms"), 3723.004, places=9)
        self.assertAlmostEqual(pf.number("TIME#500ms"), 0.5, places=12)
        self.assertAlmostEqual(pf.number("t#1d_2h"), 93600.0, places=9)
        self.assertEqual(pf.number("1_000.5"), 1000.5)

    def test_missing_form_is_a_problem_not_a_guess(self):
        d = pf.interpret({"type": "PIDE", "params": {"PGain": 1.0, "IGain": 1.0}})
        self.assertIsNone(d["form"])
        self.assertTrue(any("DependIndepend" in p for p in d["problems"]))
        self.assertTrue(any("control action" in p for p in d["problems"]))


class BlockReaderTests(unittest.TestCase):
    def test_l5x(self):
        blocks = {b["name"]: b for b in pb.read_blocks(os.path.join(FIX, "TIC_101_PIDE.L5X"))}
        d = pf.interpret(blocks["TIC_101"])
        self.assertEqual((d["form"], d["kc_block_isa"], d["ti_s"], d["td_s"], d["action"]), ("isa", 0.4, 120.0, 0.0, "reverse"))
        self.assertEqual((d["pv_range"], d["op_limits"], d["sample_time_s"]), ([0.0, 200.0], [0.0, 100.0], 1.0))
        self.assertTrue(blocks["PIC_900"]["safety_related"])
        self.assertTrue(any("Class=Safety" in r for r in blocks["PIC_900"]["safety_reasons"]))

    def test_simaticml(self):
        (b,) = pb.read_blocks(os.path.join(FIX, "PIC_102_PID_Compact.xml"))
        d = pf.interpret(b)
        self.assertEqual((d["type"], d["kc_block_isa"], d["ti_s"], d["action"], d["pv_range"]),
                         ("siemens_pid_compact", 6.0, 60.0, "reverse", [0.0, 200.0]))

    def test_structured_text(self):
        (b,) = pb.read_blocks(os.path.join(FIX, "FIC_104_flow.st"))
        d = pf.interpret(b)
        self.assertEqual((d["type"], d["name"], d["kc_block_isa"], d["ti_s"], d["op_limits"]),
                         ("codesys_pid", "fbFIC104", 0.4, 1.6, [0.0, 100.0]))
        self.assertIn("ACTUAL", b["non_literal"])  # inputs wired to variables are listed, never guessed

    def test_json_and_safety_names(self):
        blocks = {b["name"]: b for b in pb.read_blocks(os.path.join(FIX, "blocks_other.json"))}
        self.assertTrue(blocks["BMS_FUEL_PIC"]["safety_related"])
        self.assertFalse(blocks["TIC_106"]["safety_related"])
        d = pf.interpret(blocks["TIC_103"])
        self.assertEqual((d["type"], d["ti_s"], d["sample_time_s"]), ("twincat_fb_ctrl_pid", 150.0, 2.0))
        for name in ("SIS_PIC_900", "ESD-FIC-3", "HIPPS_PT_1", "BMS_Fuel", "Burner_Management_PIC", "FIC_SAFETY_2"):
            self.assertTrue(pf.safety_named(name), name)
        for name in ("TIC_101", "FIC_trip_bypass_count", "PIC_interlock_status", "Basis_flow", "LIC_HiHi"):
            self.assertFalse(pf.safety_named(name), name)


class ModelTests(unittest.TestCase):
    def test_bump_test_fit_matches_truth(self):
        rep, text, svg = Cache.get("bump_test", "--block", os.path.join(FIX, "TIC_101_PIDE.L5X"), "--block-name", "TIC_101")
        t = TRUTH["loops"]["bump_test"]
        (m,) = rep["models"]
        self.assertEqual(m["quality"], "good")
        near(self, m["K"], t["K"], rel=0.03, what="process gain")
        near(self, m["tau_s"], t["tau"], rel=0.05, what="time constant")
        near(self, m["theta_s"], t["theta"], abs_=1.0, what="dead time")
        self.assertGreater(m["r2"], 0.99)
        self.assertLessEqual(m["band"]["K"][0], t["K"] * 1.01)
        self.assertGreaterEqual(m["band"]["K"][1], t["K"] * 0.99)
        self.assertEqual([s["t"][-8:] for s in m["steps"]], ["08:02:00", "08:12:00"])

    def test_ranges_hold_the_methods_at_the_true_model(self):
        rep, text, svg = Cache.get("bump_test", "--block", os.path.join(FIX, "TIC_101_PIDE.L5X"), "--block-name", "TIC_101")
        t = TRUTH["loops"]["bump_test"]
        sr = rep["starting_ranges"]
        self.assertTrue(sr["given"])
        methods = {m["id"]: m for m in sr["methods"]}
        self.assertEqual(set(methods), set(md.ORDER))
        K, tau, th = t["K"], t["tau"], t["theta"]
        checks = {"lambda": md.method_values("lambda", K, tau, th, tau),
                  "imc_pid": md.method_values("imc_pid", K, tau, th, tau),
                  "simc": md.method_values("simc", K, tau, th, th),
                  "zn_pid": md.method_values("zn_pid", K, tau, th, 1.0),
                  "cc_pi": md.method_values("cc_pi", K, tau, th, 1.0)}
        for mid, (kc, ti, td) in checks.items():
            isa = methods[mid]["isa"]
            for (lo, hi), v, what in ((isa["Kc"], kc, "Kc"), (isa["Ti_s"], ti, "Ti"), (isa["Td_s"], td, "Td")):
                self.assertTrue(lo * 0.97 - 1e-9 <= v <= hi * 1.03 + 1e-9, "%s %s %r not in %r" % (mid, what, v, (lo, hi)))
        # PIDE dependent: PGain is % per % (PV span 200, output span 100), IGain minutes per repeat, DGain minutes
        lam = methods["imc_pid"]
        blk = {p["parameter"]: p for p in lam["block"]}
        for i in (0, 1):
            self.assertAlmostEqual(blk["PGain"]["low" if i == 0 else "high"], lam["isa"]["Kc_percent_per_percent"][i], places=9)
            self.assertAlmostEqual(blk["IGain"]["low" if i == 0 else "high"], lam["isa"]["Ti_s"][i] / 60.0, places=9)
            self.assertAlmostEqual(blk["DGain"]["low" if i == 0 else "high"], lam["isa"]["Td_s"][i] / 60.0, places=9)
        self.assertAlmostEqual(lam["isa"]["Kc_percent_per_percent"][0], lam["isa"]["Kc"][0] * 2.0, places=9)
        # the saved settings (PGain 0.4 % per %, 2 min per repeat) read back as Kc 0.2 % per kPa, Ti 120 s
        self.assertAlmostEqual(sr["current"]["Kc_data_units"], 0.2, places=12)
        self.assertEqual(sr["current"]["Ti_s"], 120.0)
        self.assertIn("starting ranges to test", text.lower())

    def test_known_values_of_the_methods(self):
        K, tau, th = 2.0, 50.0, 10.0
        self.close3(md.method_values("lambda", K, tau, th, 50.0), (50.0 / (2.0 * 60.0), 50.0, 0.0))
        self.close3(md.method_values("imc_pid", K, tau, th, 10.0), (110.0 / (2.0 * 30.0), 55.0, 500.0 / 110.0))
        self.close3(md.method_values("simc", K, tau, th, 10.0), (50.0 / (2.0 * 20.0), 50.0, 0.0))
        self.close3(md.method_values("simc", K, 200.0, th, 10.0), (200.0 / 40.0, 80.0, 0.0))
        a = K * th / tau
        self.close3(md.method_values("zn_pi", K, tau, th, 1.0), (0.9 / a, th / 0.3, 0.0))
        self.close3(md.method_values("zn_pid", K, tau, th, 1.0), (1.2 / a, 2 * th, 0.5 * th))
        r = th / tau
        self.close3(md.method_values("cc_pi", K, tau, th, 1.0), ((0.9 + r / 12) / (K * r), th * (30 + 3 * r) / (9 + 20 * r), 0.0))
        self.close3(md.method_values("cc_pid", K, tau, th, 1.0),
                    ((4 / 3.0 + r / 4) / (K * r), th * (32 + 6 * r) / (13 + 8 * r), 4 * th / (11 + 2 * r)))

    def close3(self, got, want):
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, places=12)

    def test_dead_time_dominant_gives_no_ranges(self):
        rep, text, svg = Cache.get("bump_deadtime")
        t = TRUTH["loops"]["bump_deadtime"]
        (m,) = rep["models"]
        near(self, m["theta_s"], t["theta"], abs_=2.0, what="dead time")
        near(self, m["tau_s"], t["tau"], rel=0.1, what="time constant")
        self.assertTrue(m["dead_time_dominant"])
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertIn("dead time dominates", rep["starting_ranges"]["reason"])
        self.assertNotIn("methods", rep["starting_ranges"])
        self.assertIn("No starting ranges: dead time dominates", text)

    def test_poor_fit_gives_no_ranges(self):
        # output steps that the PV does not follow: noise only, so the model cannot be pinned down
        import random
        rnd = random.Random(7)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "poor.csv")
            with open(path, "w") as f:
                f.write("Timestamp,X_SP,X_PV,X_OP,X_MODE\n")
                for k in range(900):
                    op = 40.0 if k < 100 else 55.0 if k < 500 else 45.0
                    f.write("2026-03-02T09:%02d:%02d,50,%.3f,%.1f,MAN\n" % (k // 60, k % 60, 50 + rnd.gauss(0, 2.0), op))
            p = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "pid_loop.py"), path, "--sp", "X_SP",
                                "--pv", "X_PV", "--op", "X_OP", "--mode", "X_MODE", "--out", d],
                               capture_output=True, text=True, timeout=300)
            self.assertEqual(p.returncode, 0, p.stderr)
            with open(json.loads(p.stdout)["json"]) as f:
                rep = json.load(f)
        self.assertEqual(rep["models"][0]["quality"], "poor")
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertIn("not good enough", rep["starting_ranges"]["reason"])

    def test_fit_is_deterministic(self):
        a = run_loop("bump_test")[0]
        b = run_loop("bump_test")[0]
        self.assertEqual(json.dumps(a["models"], sort_keys=True), json.dumps(b["models"], sort_keys=True))
        self.assertEqual(json.dumps(a["starting_ranges"], sort_keys=True), json.dumps(b["starting_ranges"], sort_keys=True))


class MetricTests(unittest.TestCase):
    def steps_match(self, rep, truth, rel=0.10):
        got = [s for s in rep["behaviour"]["sp_steps"] if "refused" not in s]
        self.assertGreaterEqual(len(got), len(truth))
        for want in truth:
            s = next(x for x in got if abs(x["size"] - want["size"]) < 1e-6)
            near(self, s["rise_time_s"], want["rise_time_s"], rel=rel, what="rise time")
            near(self, s["settling_time_s"], want["settling_time_s"], rel=rel, what="settling time")
            near(self, s["overshoot_pct"], want["overshoot_pct"], abs_=max(2.0, s["overshoot_resolution_pct"]), what="overshoot")
            self.assertLess(abs(s["steady_state_error_pct_of_step"]), 2.0)

    def test_well_tuned(self):
        rep, text, svg = Cache.get("well_tuned", "--pv-range", "0,200")
        self.steps_match(rep, TRUTH["loops"]["well_tuned"]["steps"])
        self.assertEqual(possible(rep), set())
        self.assertFalse([o for o in rep["behaviour"]["oscillation"] if o.get("detected")])
        dist = rep["behaviour"]["disturbances"]
        self.assertEqual(len(dist), 1)
        self.assertTrue(dist[0]["t"].startswith("2026-03-02T08:40"))  # load step at 2400 s
        self.assertGreater(dist[0]["peak_deviation"], 0)  # SP - PV: the load pulled PV below SP
        near(self, rep["behaviour"]["noise"]["pv_noise_sd"], 0.15, rel=0.1, what="noise")
        self.assertFalse(rep["starting_ranges"]["given"])  # no bump test in closed-loop data
        self.assertIn("no bump test", rep["starting_ranges"]["reason"])

    def test_oscillating(self):
        rep, text, svg = Cache.get("oscillating", "--block", os.path.join(FIX, "PIC_102_PID_Compact.xml"))
        t = TRUTH["loops"]["oscillating"]
        (o,) = [o for o in rep["behaviour"]["oscillation"] if o.get("detected")]
        near(self, o["period_s"], t["period_s"], rel=0.05, what="period")
        near(self, o["amplitude"], t["amplitude"], rel=0.15, what="amplitude")
        self.assertGreater(o["regularity"], 1.0)
        causes = possible(rep)
        self.assertIn("aggressive tuning", causes)
        self.assertNotIn("valve stiction or hysteresis", causes)
        self.assertIn("oscillation, period", svg)

    def test_sluggish(self):
        rep, text, svg = Cache.get("sluggish", "--pv-range", "0,200")
        self.steps_match(rep, TRUTH["loops"]["sluggish"]["steps"])
        causes = possible(rep)
        self.assertIn("sluggish tuning", causes)
        self.assertNotIn("aggressive tuning", causes)

    def test_stiction(self):
        rep, text, svg = Cache.get("stiction", "--pv-range", "0,100", "--block", os.path.join(FIX, "FIC_104_flow.st"))
        t = TRUTH["loops"]["stiction"]
        (o,) = [o for o in rep["behaviour"]["oscillation"] if o.get("detected")]
        near(self, o["period_s"], t["period_s"], rel=0.05, what="period")
        near(self, o["amplitude"], t["amplitude"], rel=0.2, what="amplitude")
        causes = possible(rep)
        self.assertIn("valve stiction or hysteresis", causes)
        self.assertNotIn("aggressive tuning", causes)
        stick = next(c for c in rep["possible_causes"] if c["cause"].startswith("valve stiction"))
        self.assertEqual(stick["label"], "inferred")
        self.assertTrue(stick["also_consistent_with"])

    def test_saturated_and_windup(self):
        rep, text, svg = Cache.get("saturated", "--pv-range", "0,200")
        t = TRUTH["loops"]["saturated"]
        sat = rep["behaviour"]["saturation"]
        near(self, sat["time_at_high_s"], t["time_at_high_s"], rel=0.02, what="time at high limit")
        (w,) = sat["windup"]
        near(self, w["stayed_at_limit_s"], t["op_left_high_s"] - t["pv_above_sp_from_s"], abs_=5.0, what="windup")
        self.assertIn("output saturation or integral windup", possible(rep))
        self.assertIn('fill="#f28482"', svg)  # time at the limit shaded

    def test_noisy(self):
        rep, text, svg = Cache.get("noisy", "--pv-range", "0,200")
        near(self, rep["behaviour"]["noise"]["pv_noise_sd"], TRUTH["loops"]["noisy"]["noise_sd"], rel=0.1, what="noise")
        self.assertIn("measurement noise", possible(rep))
        ev = next(c for c in rep["possible_causes"] if c["cause"] == "measurement noise")["evidence"]
        self.assertTrue(any("passes measurement noise to the output" in e for e in ev))

    def test_compressed_data_refuses_what_it_cannot_support(self):
        rep, text, svg = Cache.get("compressed", "--pv-range", "0,200")
        self.assertTrue(rep["data_quality"]["compressed"])
        self.assertTrue(rep["data_quality"]["tags"]["pv"]["compression_signs"])
        sup = rep["support"]
        self.assertEqual(sup["noise level"]["status"], "refused")
        self.assertEqual(sup["process model (FOPDT)"]["status"], "refused")
        self.assertNotEqual(sup["valve stiction pattern"]["status"], "assessed")
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertTrue(rep["scope"]["resampled"])
        self.assertIn("| noise level | refused |", text)

    def test_time_in_manual(self):
        rep, text, svg = Cache.get("bump_test")
        self.assertEqual(rep["behaviour"]["fraction_manual"], 1.0)
        self.assertEqual(rep["support"]["IAE"]["status"], "refused")


class SafetyAndWordingTests(unittest.TestCase):
    def assert_excluded(self, rep, text, svg):
        self.assertTrue(rep["excluded"])
        for key in ("models", "starting_ranges", "behaviour", "possible_causes"):
            self.assertNotIn(key, rep)
        self.assertIsNone(svg)
        self.assertIn("## Excluded: safety-related", text)
        self.assertNotRegex(text, r"\d+\.\d+ s")

    def test_safety_related_loops_are_excluded(self):
        self.assert_excluded(*run_loop("bump_test", "--safety-related"))
        self.assert_excluded(*run_loop("bump_test", "--block", os.path.join(FIX, "TIC_101_PIDE.L5X"), "--block-name", "PIC_900"))
        self.assert_excluded(*run_loop("bump_test", "--loop", "SIS_TIC_101"))
        self.assert_excluded(*run_loop("bump_test", "--block", os.path.join(FIX, "blocks_other.json"), "--block-name", "BMS_FUEL_PIC"))

    def test_every_output_carries_the_responsibility_and_no_banned_words(self):
        outs = [Cache.get("bump_test", "--block", os.path.join(FIX, "TIC_101_PIDE.L5X"), "--block-name", "TIC_101"),
                Cache.get("well_tuned", "--pv-range", "0,200"), Cache.get("stiction", "--pv-range", "0,100", "--block",
                                                                         os.path.join(FIX, "FIC_104_flow.st")),
                Cache.get("compressed", "--pv-range", "0,200"), Cache.get("bump_deadtime"),
                run_loop("bump_test", "--safety-related")]
        for rep, text, svg in outs:
            for phrase in REQUIRED:
                self.assertIn(phrase, text)
            self.assertEqual(rep["responsibility"][1][:40], "The engineer decides whether to change a")
            blob = text + json.dumps(rep) + (svg or "")
            self.assertIsNone(BANNED.search(blob), BANNED.search(blob) and blob[BANNED.search(blob).start() - 60:
                                                                              BANNED.search(blob).end() + 60])
            if not rep.get("excluded"):
                self.assertTrue(rep["not_assessed"])
                self.assertIn("Valve, positioner, actuator and transmitter condition", " ".join(rep["not_assessed"]))

    def test_scripts_hold_no_banned_words(self):
        """Nothing the scripts can print uses a banned word (regular expressions that match names are not text)."""
        for name in os.listdir(SCRIPTS):
            if name.startswith("pid_") and name.endswith(".py"):
                with open(os.path.join(SCRIPTS, name)) as f:
                    text = "\n".join(line for line in f.read().splitlines() if "(?" not in line)
                m = BANNED.search(text)
                self.assertIsNone(m, "%s: %s" % (name, m and text[m.start() - 60:m.end() + 60]))

    def test_svg_is_plain(self):
        rep, text, svg = Cache.get("well_tuned", "--pv-range", "0,200")
        self.assertTrue(svg.startswith("<svg "))
        self.assertNotRegex(svg, r"(?i)<script|href=|<image|<foreignObject|on\w+=")
        self.assertLess(len(svg), 256 * 1024)

    def test_fixtures_regenerate(self):
        """The generator is seeded: running it again reproduces every CSV and truth.json. Numbers are compared to
        the last written digit (a different maths library may round the last digit the other way)."""
        gen = os.path.join(ROOT, "fixtures", "ops", "gen", "make_pid_fixtures.py")
        with tempfile.TemporaryDirectory() as d:
            with open(gen) as f:
                src = f.read()
            src = src.replace('OUT = os.path.join(os.path.dirname(HERE), "pid")', "OUT = %r" % d)
            script = os.path.join(d, "gen.py")
            with open(script, "w") as f:
                f.write(src)
            p = subprocess.run([sys.executable, "-I", script], capture_output=True, text=True, timeout=300)
            self.assertEqual(p.returncode, 0, p.stderr)
            names = sorted(n for n in os.listdir(d) if n.endswith((".csv", ".json")))
            self.assertEqual(len(names), 10)
            for name in names:
                with open(os.path.join(d, name)) as a, open(os.path.join(FIX, name)) as b:
                    new, old = a.read(), b.read()
                if name.endswith(".json"):
                    self.assert_close(json.loads(new), json.loads(old), name)
                    continue
                la, lb = new.splitlines(), old.splitlines()
                self.assertEqual(len(la), len(lb), name)
                for x, y in zip(la, lb):
                    for u, v in zip(x.split(","), y.split(",")):
                        if u != v:
                            self.assertAlmostEqual(float(u), float(v), delta=0.0011, msg="%s: %s / %s" % (name, x, y))

    def assert_close(self, a, b, where):
        if isinstance(a, dict):
            self.assertEqual(sorted(a), sorted(b), where)
            for k in a:
                self.assert_close(a[k], b[k], where + "." + k)
        elif isinstance(a, list):
            self.assertEqual(len(a), len(b), where)
            for i, (x, y) in enumerate(zip(a, b)):
                self.assert_close(x, y, "%s[%d]" % (where, i))
        elif isinstance(a, float):
            self.assertAlmostEqual(a, b, delta=1e-6 * max(1.0, abs(b)), msg=where)
        else:
            self.assertEqual(a, b, where)

if __name__ == "__main__":
    unittest.main()
