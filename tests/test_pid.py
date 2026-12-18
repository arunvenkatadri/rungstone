"""PID loop analysis (skills/rungstone-ops/scripts/pid_*.py) against simulated loops with known truth.

The fixtures in fixtures/ops/pid/ come from fixtures/ops/gen/make_pid_fixtures.py: FOPDT processes with known
gain, time constant and dead time under a discrete PID, and truth.json holds those parameters and the reference
metrics from a noise-free run of each loop. The tests check the metrics and fitted models against that truth
within stated tolerances, the vendor unit conversions exactly, the safety exclusion, and the wording rules.

python3 -m unittest discover -s tests -p 'test_pid.py'
"""
import json
import math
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


BUMP_ARGS = ("--block", os.path.join(FIX, "TIC_101_PIDE.L5X"), "--block-name", "TIC_101", "--pv-range", "0,200",
             "--op-range", "0,100")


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
        # Rockwell 1756-RM006: DependIndepend set = dependent form, cleared (default) = independent form
        kc, ti, td, d = self.isa({"type": "PIDE", "params": {"PGain": 2.0, "IGain": 0.5, "DGain": 0.1,
                                                             "DependIndepend": 1, "ControlAction": 0}})
        self.close((kc, ti, td), (2.0, 30.0, 6.0))
        self.assertEqual((d["form"], d["basis"], d["action"]), ("isa", "percent_of_span", "reverse"))
        kc, ti, td, d = self.isa({"type": "PIDE", "params": {"PGain": 2.0, "IGain": 4.0, "DGain": 0.2,
                                                             "DependIndepend": 0, "ControlAction": 1}})
        self.close((kc, ti, td), (2.0, 30.0, 6.0))
        self.assertEqual((d["form"], d["action"]), ("parallel", "direct"))
        vals = {n: v for n, v, _ in pf.block_values("rockwell_pide", "parallel", 2.0, 30.0, 6.0)}
        self.close((vals["PGain"], vals["IGain"], vals["DGain"]), (2.0, 4.0, 0.2))
        vals = {n: v for n, v, _ in pf.block_values("rockwell_pide", "isa", 2.0, 30.0, 6.0)}
        self.close((vals["PGain"], vals["IGain"], vals["DGain"]), (2.0, 0.5, 0.1))

    def test_rockwell_pid(self):
        # Rockwell PID instruction: CA 0 = E = SP - PV (reverse), CA 1 = E = PV - SP (direct)
        kc, ti, td, d = self.isa({"type": "rockwell_pid", "params": {"KP": 1.5, "KI": 0.25, "KD": 0.05, "PE": 1, "CA": 0}})
        self.close((kc, ti, td), (1.5, 15.0, 3.0))
        self.assertEqual(d["action"], "reverse")
        kc, ti, td, d = self.isa({"type": "rockwell_pid", "params": {"KP": 1.5, "KI": 0.1, "KD": 0.6, "PE": 0, "CA": 1}})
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
        rep, text, svg = Cache.get("bump_test", *BUMP_ARGS)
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
        rep, text, svg = Cache.get("bump_test", *BUMP_ARGS)
        t = TRUTH["loops"]["bump_test"]
        sr = rep["starting_ranges"]
        self.assertTrue(sr["given"])
        methods = {m["id"]: m for m in sr["methods"]}
        self.assertEqual(set(methods), set(md.ORDER))
        K, tau, th = t["K"], t["tau"], t["theta"]
        checks = {"lambda": md.method_values("lambda", K, tau, th, tau),
                  "simc": md.method_values("simc", K, tau, th, th)}
        for mid, (kc, ti, td) in checks.items():
            isa = methods[mid]["isa"]
            for (lo, hi), v, what in ((isa["Kc"], kc, "Kc"), (isa["Ti_s"], ti, "Ti"), (isa["Td_s"], td, "Td")):
                self.assertTrue(lo * 0.97 - 1e-9 <= v <= hi * 1.03 + 1e-9, "%s %s %r not in %r" % (mid, what, v, (lo, hi)))
        # PIDE dependent: PGain is % per % (PV span 200, output span 100), IGain minutes per repeat, DGain minutes
        lam = methods["lambda"]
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
        self.close3(md.method_values("simc", K, tau, th, 10.0), (50.0 / (2.0 * 20.0), 50.0, 0.0))
        self.close3(md.method_values("simc", K, 200.0, th, 10.0), (200.0 / 40.0, 80.0, 0.0))
        # quarter-amplitude-decay rules and IMC PID are not offered (round 2 review: oscillatory upper ends)
        self.assertEqual(md.ORDER, ("lambda", "simc"))
        for gone in ("zn_pi", "zn_pid", "cc_pi", "cc_pid", "imc_pid"):
            self.assertNotIn(gone, md.METHODS)
            with self.assertRaises(ValueError):
                md.method_values(gone, K, tau, th, 1.0)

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
        outs = [Cache.get("bump_test", *BUMP_ARGS),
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

def _gen():
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_pid_fixtures",
                                                  os.path.join(ROOT, "fixtures", "ops", "gen", "make_pid_fixtures.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _gen()


def write_rows(path, rows, mode=True, times=None, op_scale=1.0):
    """rows (t, sp, pv, op, mode) -> a wide CSV with tags X_SP, X_PV, X_OP (and X_MODE)."""
    import datetime as dt
    t0 = dt.datetime(2026, 5, 4, 9, 0, 0)
    with open(path, "w") as f:
        f.write("Timestamp,X_SP,X_PV,X_OP%s\n" % (",X_MODE" if mode else ""))
        for i, (t, sp, pv, op, m) in enumerate(rows):
            stamp = times[i] if times else (t0 + dt.timedelta(seconds=t)).strftime("%Y-%m-%dT%H:%M:%S")
            f.write("%s,%.4f,%.4f,%.4f%s\n" % (stamp, sp, pv, op * op_scale, ("," + m) if mode else ""))


def run_csv(path, *extra, mode=True):
    d = tempfile.mkdtemp()
    args = [path, "--sp", "X_SP", "--pv", "X_PV", "--op", "X_OP"] + (["--mode", "X_MODE"] if mode else [])
    p = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "pid_loop.py")] + args + list(extra) + ["--out", d],
                       capture_output=True, text=True, timeout=300)
    if p.returncode != 0:
        raise AssertionError(p.stdout + p.stderr)
    summary = json.loads(p.stdout)
    with open(summary["json"]) as f:
        rep = json.load(f)
    with open(summary["report"]) as f:
        return rep, f.read()


def bump_rows(K, tau, theta, n=1600, noise=0.0, seed=4, y0=50.0, op=((0, 40.0), (200, 50.0), (900, 45.0))):
    p = {"K": K, "tau": tau, "theta": theta, "dt": 1.0, "y0": y0, "op_range": [0.0, 100.0]}
    return GEN.simulate(p, n, lambda t: 60.0, mode=lambda t: "MAN", manual_op=GEN.step_fn(*op), noise=noise,
                        seed=seed, op0=40.0)


def block_file(d, blocks):
    path = os.path.join(d, "blocks.json")
    with open(path, "w") as f:
        json.dump({"blocks": blocks}, f)
    return path


def given_methods(rep):
    return {m["id"]: m for m in rep["starting_ranges"].get("methods", []) if "isa" in m}


class ReviewRegressionTests(unittest.TestCase):
    """Cases from the independent review of PR #27: each one gave a wrong value or a range it should not have."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    # B1 / B2: vendor flags
    def test_b1_pide_depend_independ_set_is_dependent(self):
        d = pf.interpret({"type": "PIDE", "params": {"PGain": 1.0, "IGain": 1.5, "DGain": 0.0, "DependIndepend": 1,
                                                     "ControlAction": 0}})
        self.assertEqual((d["form"], d["units"]["integral"]), ("isa", "min_per_repeat"))
        self.assertAlmostEqual(d["ti_s"], 90.0, places=12)   # 1.5 minutes per repeat
        vals = {n: (v, u) for n, v, u in pf.block_values("rockwell_pide", d["form"], 1.0, 90.0, 0.0)}
        self.assertAlmostEqual(vals["IGain"][0], 1.5, places=12)
        self.assertEqual(vals["IGain"][1], "min per repeat")
        d = pf.interpret({"type": "PIDE", "params": {"PGain": 1.0, "IGain": 1.5, "DependIndepend": 0, "ControlAction": 0}})
        self.assertEqual(d["form"], "parallel")
        self.assertAlmostEqual(d["ti_s"], 40.0, places=12)   # Ki 1.5 per minute, Kp 1

    def test_b2_logix_pid_ca(self):
        for ca, action in ((0, "reverse"), (1, "direct")):
            d = pf.interpret({"type": "rockwell_pid", "params": {"KP": 1.0, "KI": 1.5, "PE": 1, "CA": ca}})
            self.assertEqual(d["action"], action, "CA=%d" % ca)

    # B3: output limits are not the output span
    def test_b3_output_limits_do_not_scale_the_gain(self):
        path = os.path.join(self.d, "b3.csv")
        write_rows(path, bump_rows(2.0, 80.0, 15.0))
        gains = []
        for hi in (80.0, 100.0):
            blk = block_file(self.d, [{"type": "PID_Compact", "name": "PC", "params": {
                "Retain.CtrlParams.Gain": 1.0, "Retain.CtrlParams.Ti": 90, "Retain.CtrlParams.Td": 0,
                "Config.OutputLowerLimit": 0, "Config.OutputUpperLimit": hi, "Config.InvertControl": False,
                "Config.InputScaling.LowerPointOut": 0, "Config.InputScaling.UpperPointOut": 200}}])
            rep, _ = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100", "--block-io", "data")
            self.assertTrue(rep["starting_ranges"]["given"], rep["starting_ranges"].get("reason"))
            lam = given_methods(rep)["lambda"]
            gains.append({p["parameter"]: (p["low"], p["high"]) for p in lam["block"]}["Retain.CtrlParams.Gain"])
            # Gain is % per PV unit: Kc in data units x 100 / output span 100
            self.assertAlmostEqual(gains[-1][0], lam["isa"]["Kc"][0], places=9)
        self.assertEqual(gains[0], gains[1])

    # B4: near-zero dead time in the band must not inflate the 1/theta methods
    def test_b4_noisy_fast_process_gives_no_inflated_ranges(self):
        path = os.path.join(self.d, "b4.csv")
        write_rows(path, bump_rows(-0.8, 30.0, 4.0, noise=0.2))
        blk = block_file(self.d, [{"type": "isa", "name": "G", "gain_basis": "percent_of_span",
                                   "params": {"Kc": 1.0, "Ti": 30, "action": "direct"}}])
        rep, text = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100")
        K, tau, th = 0.8, 30.0, 4.0
        for mid, m in given_methods(rep).items():
            ps = md.method_params(mid, tau, th, 1.0)
            top = max(md.method_values(mid, K, tau, th, q)[0] for q in ps)
            self.assertLessEqual(m["isa"]["Kc"][1], 1.5 * top, "%s: %r against %r at the true model" % (mid, m["isa"]["Kc"], top))
            self.assertLessEqual(K * m["isa"]["Kc"][1], md.MAX_LOOP_GAIN)
        if not rep["starting_ranges"]["given"]:
            self.assertNotIn("| ISA standard | Kc", text)

    def test_b4_trust_rejects_a_band_reaching_zero_dead_time(self):
        fit = {"K": 1.0, "tau_s": 30.0, "theta_s": 4.0, "_band": [{"K": 1.0, "tau": 30.0, "theta": 4.0},
                                                                  {"K": 1.0, "tau": 31.0, "theta": 0.2}]}
        for mid in ("simc",):
            self.assertIsNotNone(md.trust(fit, mid, 1.0), mid)

    # B5: closed-loop data without a mode tag
    def closed_loop_rows(self):
        p = {"K": 2.0, "tau": 80.0, "theta": 15.0, "dt": 1.0, "y0": 50.0, "op_range": [0.0, 100.0]}
        return GEN.simulate(p, 2400, GEN.step_fn((0, 60.0), (600, 66.0), (1500, 62.0)), kc=0.5, ti=80.0, noise=0.05)

    def test_b5_closed_loop_without_mode_is_not_a_bump_test(self):
        path = os.path.join(self.d, "b5.csv")
        write_rows(path, self.closed_loop_rows(), mode=False)
        blk = block_file(self.d, [{"type": "isa", "name": "G", "gain_basis": "percent_of_span",
                                   "params": {"Kc": 1.0, "Ti": 80, "action": "reverse"}}])
        rep, text = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100", mode=False)
        self.assertEqual(rep["models"], [])
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertIn("no mode tag", rep["starting_ranges"]["reason"])
        self.assertIn("--open-loop", text)
        # stated open loop, but the set point moved inside the window: still no ranges
        rep, _ = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100", "--open-loop", mode=False)
        self.assertFalse(rep["starting_ranges"]["given"])

    # B6: OP in counts against a percent block
    def test_b6_scale_mismatch_and_unstated_scaling_give_no_ranges(self):
        path = os.path.join(self.d, "b6.csv")
        write_rows(path, bump_rows(2.0, 80.0, 15.0), op_scale=40.95)
        blk = block_file(self.d, [{"type": "PID_Compact", "name": "PC", "params": {
            "Retain.CtrlParams.Gain": 1.0, "Retain.CtrlParams.Ti": 90, "Config.OutputLowerLimit": 0,
            "Config.OutputUpperLimit": 100, "Config.InputScaling.LowerPointOut": 0,
            "Config.InputScaling.UpperPointOut": 200}}])
        rep, text = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100")
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertTrue(any("outside the stated --op-range" in x for x in rep["starting_ranges"]["needed"]))
        rep, text = run_csv(path, "--block", blk)
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertTrue(any("--pv-range" in x for x in rep["starting_ranges"]["needed"]))
        self.assertTrue(any("--op-range" in x for x in rep["starting_ranges"]["needed"]))
        # stated correctly (0-4095 counts = 0-100 %), the block values match the percent export exactly
        rep, _ = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,4095")
        self.assertTrue(rep["starting_ranges"]["given"], rep["starting_ranges"].get("reason"))
        pct_path = os.path.join(self.d, "b6pct.csv")
        write_rows(pct_path, bump_rows(2.0, 80.0, 15.0))
        rep2, _ = run_csv(pct_path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100")
        g1 = {p["parameter"]: p for p in given_methods(rep)["lambda"]["block"]}["Retain.CtrlParams.Gain"]
        g2 = {p["parameter"]: p for p in given_methods(rep2)["lambda"]["block"]}["Retain.CtrlParams.Gain"]
        self.assertAlmostEqual(g1["low"], g2["low"], places=3)

    def test_missing_block_or_action_gives_no_ranges(self):
        path = os.path.join(self.d, "nb.csv")
        write_rows(path, bump_rows(2.0, 80.0, 15.0))
        rep, text = run_csv(path, "--pv-range", "0,200", "--op-range", "0,100")
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertTrue(any("PID block" in x for x in rep["starting_ranges"]["needed"]))
        self.assertNotIn("| ISA standard | Kc", text)
        blk = block_file(self.d, [{"type": "isa", "name": "G", "params": {"Kc": 1.0}}])
        io = ("--pv-range", "0,200", "--op-range", "0,100", "--block-io", "data")
        rep, _ = run_csv(path, "--block", blk, *io)
        self.assertTrue(any("control action" in x for x in rep["starting_ranges"]["needed"]))
        rep, _ = run_csv(path, "--block", blk, *io, "--action", "reverse")
        self.assertTrue(rep["starting_ranges"]["given"], rep["starting_ranges"].get("reason"))
        self.assertIn("stated by the user", rep["starting_ranges"]["inputs"]["control action"])
        rep, _ = run_csv(path, "--block", blk, *io, "--action", "direct")
        self.assertTrue(any("consistent sign" in x for x in rep["starting_ranges"]["needed"]))

    # M1: a gap across the step response
    def test_m1_gap_is_not_squeezed_out(self):
        rows = [r for r in bump_rows(2.0, 80.0, 15.0) if not (250 <= r[0] < 330)]
        path = os.path.join(self.d, "m1.csv")
        write_rows(path, rows)
        blk = block_file(self.d, [{"type": "isa", "name": "G", "gain_basis": "percent_of_span",
                                   "params": {"Kc": 1.0, "Ti": 80, "action": "reverse"}}])
        rep, _ = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100")
        self.assertTrue(rep["models"])
        for m in rep["models"]:
            self.assertFalse(m["window"][0] <= "2026-05-04 09:04:10" <= m["window"][1] or
                             m["window"][0] <= "2026-05-04T09:04:10" <= m["window"][1], m["window"])
            if m["quality"] == "good":
                near(self, m["tau_s"], 80.0, rel=0.1, what="time constant after the gap")

    # M2: daylight-saving fall-back in naive local time
    def dst_times(self, rows):
        import datetime as dt
        t0 = dt.datetime(2026, 10, 25, 1, 50, 0)
        return [(t0 + dt.timedelta(seconds=r[0] - (3600 if r[0] >= 600 else 0))).strftime("%Y-%m-%dT%H:%M:%S")
                for r in rows]

    def test_m2_time_stepping_back_refuses_the_model(self):
        # the record runs on past the repeated hour: the rest is reviewed, the model is refused
        rows = bump_rows(2.0, 80.0, 15.0, n=6000, op=((0, 40.0), (200, 50.0), (900, 45.0)))
        path = os.path.join(self.d, "m2.csv")
        write_rows(path, rows, times=self.dst_times(rows))
        rep, text = run_csv(path, "--pv-range", "0,200", "--op-range", "0,100")
        self.assertEqual(rep["support"]["process model (FOPDT)"]["status"], "refused")
        self.assertEqual(rep["support"]["time order"]["status"], "refused")
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertIn("steps back", text)

    def test_r3_dst_with_nothing_left_is_refused_without_a_traceback(self):
        # every sample falls in the repeated hour: no PV range given, so nothing could set a scale
        rows = bump_rows(2.0, 80.0, 15.0, n=2600)
        path = os.path.join(self.d, "dst.csv")
        write_rows(path, rows, times=self.dst_times(rows))
        p = subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, "pid_loop.py"), path, "--sp", "X_SP", "--pv",
                            "X_PV", "--op", "X_OP", "--mode", "X_MODE", "--out", tempfile.mkdtemp()],
                           capture_output=True, text=True, timeout=300)
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("Traceback", p.stderr)
        self.assertIn("steps back", p.stderr)
        self.assertIn("UTC", p.stderr)

    # round 3: numbers are shown only for a good fit, and good needs a clean test
    def assert_withheld(self, rep, text):
        self.assertTrue(rep["models"])
        for m in rep["models"]:
            self.assertNotEqual(m["quality"], "good")
            for k in ("K", "tau_s", "theta_s", "band", "r2"):
                self.assertNotIn(k, m)
            self.assertTrue(m["withheld"] and m["needed"])
        self.assertNotIn("Apparent values", text)
        self.assertIn("Values withheld", text)
        self.assertIn("Data needed for values", text)

    def test_r3_integrating_process_gives_no_numbers(self):
        rows, y = [], 50.0
        for k in range(1600):
            u = 40.0 if k < 200 else 50.0 if k < 900 else 45.0
            rows.append((float(k), 60.0, y, u, "MAN"))
            y += 0.004 * (u - 40.0)  # PV ramps while the output is off its balance point
        path = os.path.join(self.d, "int.csv")
        write_rows(path, rows)
        rep, text = run_csv(path)
        self.assert_withheld(rep, text)
        self.assertIn("integrating", text)

    def test_r3_load_disturbance_during_the_bump_is_not_good(self):
        p = {"K": 1.5, "tau": 60.0, "theta": 10.0, "dt": 1.0, "y0": 50.0, "op_range": [0.0, 100.0]}
        rows = GEN.simulate(p, 1600, lambda t: 60.0, mode=lambda t: "MAN", noise=0.05, seed=7, op0=40.0,
                            manual_op=GEN.step_fn((0, 40.0), (200, 50.0), (900, 45.0)),
                            load=lambda t: 4.0 if t >= 500 else 0.0)
        path = os.path.join(self.d, "dist.csv")
        write_rows(path, rows)
        rep, text = run_csv(path)
        self.assert_withheld(rep, text)
        self.assertIn("unmeasured disturbance during the test cannot be ruled out", text)

    def test_r3_clean_bump_is_good_and_says_a_disturbance_cannot_be_ruled_out(self):
        p = {"K": 1.5, "tau": 60.0, "theta": 10.0, "dt": 1.0, "y0": 50.0, "op_range": [0.0, 100.0]}
        rows = GEN.simulate(p, 1600, lambda t: 60.0, mode=lambda t: "MAN", noise=0.05, seed=7, op0=40.0,
                            manual_op=GEN.step_fn((0, 40.0), (200, 50.0), (900, 45.0)))
        path = os.path.join(self.d, "clean.csv")
        write_rows(path, rows)
        rep, text = run_csv(path)
        good = [m for m in rep["models"] if m["quality"] == "good"]
        self.assertTrue(good, [m["problems"] for m in rep["models"]])
        near(self, good[0]["tau_s"], 60.0, rel=0.1, what="time constant")
        self.assertIn("Apparent values", text)
        self.assertIn("unmeasured disturbance during the test cannot be ruled out", text)

    def test_r3_nonlinear_valve_gives_up_and_down_gains(self):
        p = {"K": 1.5, "tau": 60.0, "theta": 10.0, "dt": 1.0, "y0": 0.0, "op_range": [0.0, 100.0]}
        valve = lambda u: 100.0 * 30.0 ** (u / 100.0 - 1.0)  # equal-percentage characteristic  # noqa: E731
        rows = GEN.simulate(p, 3600, lambda t: 60.0, mode=lambda t: "MAN", noise=0.02, seed=3, op0=50.0, valve=valve,
                            manual_op=GEN.step_fn((0, 50.0), (200, 65.0), (1400, 35.0), (2600, 50.0)))
        path = os.path.join(self.d, "nl.csv")
        write_rows(path, rows)
        rep, text = run_csv(path)
        self.assert_withheld(rep, text)
        steps = [s for m in rep["models"] for s in m["per_step"] if s["quality"] == "good"]
        ups = [s["K"] for s in steps if s["direction"] == "up"]
        downs = [s["K"] for s in steps if s["direction"] == "down"]
        self.assertTrue(ups and downs, steps)
        self.assertGreater(abs(ups[0] - downs[0]), 0.15 * max(ups[0], downs[0]))
        self.assertIn("do not answer alike", text)
        self.assertIn("nonlinear valve or process", text)

    def test_r3_steps_that_never_rise_are_not_called_not_sluggish(self):
        p = {"K": 2.0, "tau": 80.0, "theta": 15.0, "dt": 1.0, "y0": 50.0, "op_range": [0.0, 100.0]}
        rows = GEN.simulate(p, 3400, GEN.step_fn((0, 60.0), (600, 70.0), (2400, 64.0)), kc=0.15, ti=4000.0,
                            noise=0.05)
        path = os.path.join(self.d, "slug.csv")
        write_rows(path, rows)
        rep, text = run_csv(path, "--pv-range", "0,200")
        st = {c["cause"].split(" (")[0]: c for c in rep["possible_causes"]}["sluggish tuning"]
        self.assertIn(st["status"], ("possible", "not assessed"))
        self.assertNotEqual(st["status"], "not indicated")

    # N4: a stated PV range on a percent-gain block without its own scaling
    def test_n4_no_ranges_without_the_blocks_own_scaling(self):
        path = os.path.join(self.d, "n4.csv")
        write_rows(path, bump_rows(2.0, 80.0, 15.0))
        pide = {"PGain": 1.0, "IGain": 1.5, "DependIndepend": 1, "ControlAction": 0, "CVEUMin": 0, "CVEUMax": 100}
        blk = block_file(self.d, [{"type": "PIDE", "name": "P", "params": pide}])
        rep, _ = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100")
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertTrue(any("own PV scaling" in x for x in rep["starting_ranges"]["needed"]))
        blk = block_file(self.d, [{"type": "PIDE", "name": "P", "params": dict(pide, PVEUMin=0, PVEUMax=200)}])
        rep, _ = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100")
        self.assertTrue(rep["starting_ranges"]["given"], rep["starting_ranges"].get("reason"))
        # a raw-gain block told it works in percent has no scaling of its own either
        blk = block_file(self.d, [{"type": "CONT_C", "name": "C", "params": {"GAIN": 1.0, "TI": "T#90S"}}])
        rep, _ = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100", "--block-io", "percent")
        self.assertFalse(rep["starting_ranges"]["given"])

    # N2: no ranges on an inverse response
    def test_n2_inverse_response_gives_no_ranges(self):
        path = os.path.join(self.d, "n2.csv")
        rows = []
        for k in range(1600):
            t = float(k)
            u = 40.0 if t < 200 else 50.0 if t < 900 else 45.0
            y = 50.0
            for t_step, du in ((200, 10.0), (900, -5.0)):
                if t >= t_step + 5:
                    s_ = t - t_step - 5
                    y += du * (3.0 * (1 - math.exp(-s_ / 60.0)) - 1.5 * (1 - math.exp(-s_ / 8.0)))
            rows.append((t, 60.0, y, u, "MAN"))
        write_rows(path, rows)
        blk = block_file(self.d, [{"type": "isa", "name": "G", "params": {"Kc": 1.0, "Ti": 80, "action": "reverse"}}])
        rep, text = run_csv(path, "--block", blk, "--pv-range", "0,200", "--op-range", "0,100", "--block-io", "data")
        self.assertFalse(rep["starting_ranges"]["given"])
        self.assertNotIn("| ISA standard | Kc", text)

    # minors
    def test_m_derivative_on_and_time_numbers_and_pb(self):
        d = pf.interpret({"type": "rockwell_pid", "params": {"KP": 1, "KI": 1, "PE": 1, "CA": 0, "DOE": 1}})
        self.assertEqual(d["derivative_on"], "error")
        d = pf.interpret({"type": "PIDE", "params": {"PGain": 1, "IGain": 1, "DependIndepend": 1, "ControlAction": 0,
                                                     "PVEDerivative": 1}})
        self.assertEqual(d["derivative_on"], "PV")
        d = pf.interpret({"type": "CONT_C", "params": {"GAIN": 1.0, "TI": 60000, "TD": "T#8S", "D_SEL": True}})
        self.assertEqual((d["ti_s"], d["td_s"], d["derivative_on"]), (60.0, 8.0, "error"))
        d = pf.interpret({"type": "isa", "gain_unit": "pb", "params": {"Kc": 200.0, "Ti": 60, "action": "reverse"}})
        self.assertEqual((d["kc_block_isa"], d["basis"]), (0.5, "percent_of_span"))

    def test_m_noise_free_data_is_not_called_compressed(self):
        rows = bump_rows(2.0, 80.0, 15.0)
        for digits in (12, 4, 3):  # also rounded as an export writes it
            q = pm.tag_quality([(r[0], round(r[2], digits)) for r in rows])
            self.assertEqual(pm.compression_signs(q), [], digits)

    def test_m_inverse_response_is_noted(self):
        path = os.path.join(self.d, "inv.csv")
        rows = []
        for k in range(1600):
            t = float(k)
            u = 40.0 if t < 200 else 50.0 if t < 900 else 45.0
            y = 50.0
            for t_step, du in ((200, 10.0), (900, -5.0)):
                if t >= t_step + 5:
                    s = t - t_step - 5
                    y += du * (3.0 * (1 - math.exp(-s / 60.0)) - 1.5 * (1 - math.exp(-s / 8.0)))
            rows.append((t, 60.0, y, u, "MAN"))
        write_rows(path, rows)
        rep, _ = run_csv(path)
        self.assertTrue(rep["models"])
        for m in rep["models"]:  # an inverse response is not first order: never a "good" FOPDT fit
            if m["window"][0].endswith("09:00:00"):
                self.assertTrue(any("inverse response" in n for n in m["problems"]), m["problems"])
                self.assertEqual(m["quality"], "poor")

    def test_n3_unknown_mode_values_are_not_manual(self):
        rows = [(t, sp, pv, op, "0") for t, sp, pv, op, _ in bump_rows(2.0, 80.0, 15.0)]
        path = os.path.join(self.d, "n3.csv")
        write_rows(path, rows)
        rep, text = run_csv(path)
        self.assertEqual(rep["models"], [])
        self.assertEqual(rep["behaviour"]["unknown_mode_values"], ["0"])
        self.assertEqual(rep["behaviour"]["time_in_manual_s"], 0)
        self.assertIn("counted as neither automatic nor manual", text)
        rep, _ = run_csv(path, "--manual-values", "0")
        self.assertTrue(rep["models"])

    def test_n3_set_point_moving_under_a_manual_mode_tag_is_refused(self):
        # closed-loop data with the mode tag wrongly reading MAN throughout
        rows = [(t, sp, pv, op, "MAN") for t, sp, pv, op, _ in self.closed_loop_rows()]
        path = os.path.join(self.d, "n3b.csv")
        write_rows(path, rows)
        rep, _ = run_csv(path)
        for m in rep["models"]:
            self.assertEqual(m["quality"], "poor")
            self.assertTrue(any("set point changed" in x for x in m["problems"]), m["problems"])

    def test_m_long_records_are_capped(self):
        raw = {"pv": [(float(k), 1.0 * (k % 7)) for k in range(5000)], "op": [(float(k), 1.0) for k in range(5000)],
               "sp": [(0.0, 1.0)]}
        quality = {r: pm.tag_quality(raw[r]) for r in raw}
        loop = pm.Loop(raw, quality, max_points=1000)
        self.assertLessEqual(len(loop.t), 1000)
        self.assertEqual(loop.decimated, 5)
        self.assertAlmostEqual(loop.h, 5.0)


class ClosedLoopCrossCheck(unittest.TestCase):
    """The middle of every printed range, run in closed loop on the known process, settles (no growing oscillation)."""

    def settles(self, p, kc, ti, td):
        p = dict(p, op_range=[-1e9, 1e9])
        rows = GEN.simulate(p, 4000, GEN.step_fn((0, 80.0), (100, 86.0)), kc, ti, td)
        e = [abs(r[1] - r[2]) for r in rows]
        late = max(e[3000:])
        mid = max(e[1500:2500])
        return late < 0.02 * 6.0 and late <= mid + 1e-9, (late, mid)

    def test_middle_of_each_range_is_stable_on_the_true_process(self):
        rep, text, svg = Cache.get("bump_test", *BUMP_ARGS)
        sr = rep["starting_ranges"]
        self.assertTrue(sr["given"])
        t = TRUTH["loops"]["bump_test"]
        p = dict(GEN.PA, K=t["K"], tau=t["tau"], theta=t["theta"])
        block = pf.interpret(pb.pick(pb.read_blocks(os.path.join(FIX, "TIC_101_PIDE.L5X")), "TIC_101"))
        checked = 0
        for m in sr["methods"]:
            if "isa" not in m:
                continue
            mid = lambda r: 0.5 * (r[0] + r[1])
            isa = m["isa"]
            ok, why = self.settles(p, mid(isa["Kc"]), mid(isa["Ti_s"]), mid(isa["Td_s"]))
            self.assertTrue(ok, "%s ISA middle: %r" % (m["id"], why))
            # the block's own values, read back through the vendor conversion
            vals = {x["parameter"]: mid((x["low"], x["high"])) for x in m["block"]}
            back = pf.interpret({"type": "PIDE", "params": dict(vals, DependIndepend=1, ControlAction=0)})
            kc_raw = back["kc_block_isa"] * 100.0 / 200.0   # % per % -> output % per kPa
            ok, why = self.settles(p, kc_raw, back["ti_s"], back["td_s"])
            self.assertTrue(ok, "%s block middle: %r" % (m["id"], why))
            checked += 1
        self.assertEqual(block["form"], "isa")
        self.assertEqual(checked, 2)


if __name__ == "__main__":
    unittest.main()
