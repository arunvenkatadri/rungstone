"""STEP 7 Classic STL source (.awl) and Rockwell .L5K readers.

All fixtures are authored for Rungstone (fixtures/plc/stl, fixtures/plc/l5k); none is a real project file.
The L5K transcription of fixtures/plc/timers_hmi/Fill_Station.L5X is the main check of the L5K reader: both
must give the same model, the same cross-reference and the same simulation.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import contextlib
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
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
FIX = os.path.join(ROOT, "fixtures", "plc")
CONVEYOR = os.path.join(FIX, "stl", "Conveyor_STL.awl")
MIXER_V1 = os.path.join(FIX, "stl", "v1", "Mixer.awl")
MIXER_V2 = os.path.join(FIX, "stl", "v2", "Mixer.awl")
FILL_L5X = os.path.join(FIX, "timers_hmi", "Fill_Station.L5X")
FILL_L5K = os.path.join(FIX, "l5k", "Fill_Station.L5K")
PACKER = os.path.join(FIX, "l5k", "Packer.L5K")
GUARD = os.path.join(FIX, "l5k", "Guard_Cell.L5K")
sys.path.insert(0, ROOT)


def run(script, *args):
    p = subprocess.run([sys.executable, "-I", os.path.join(PLC, script)] + list(args), capture_output=True,
                       text=True, cwd=ROOT, timeout=180)
    return p.returncode, p.stdout, p.stderr


def parse(*paths):
    code, out, err = run("parse_project.py", *paths)
    assert code == 0, err
    return json.loads(out)


def project(path):
    return parse(path)["projects"][0]


def write(d, name, text):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


def refs(net):
    return [(r["tag"], r["access"]) for r in net.get("refs", [])]


class StlReaderTests(unittest.TestCase):

    def test_blocks_networks_and_statements(self):
        pr = project(MIXER_V1)
        self.assertEqual(pr["format"], "siemens-stl")
        r = dict((x["id"], x) for x in pr["routines"])
        self.assertEqual(sorted(r), ["FB30", "FC20", "OB1"])
        self.assertEqual({x["kind"] for x in r.values()}, {"function", "function_block", "organization_block"})
        fb = r["FB30"]
        self.assertEqual(fb["language"], "STL")
        self.assertEqual([n["title"] for n in fb["networks"]], ["Start and stop", "Motor and speed", "Count starts"])
        self.assertEqual(fb["networks"][0]["comment"], "Seal-in on start, drop out on stop or open lid.")
        self.assertEqual([s["section"] for s in fb["interface"]], ["VAR_INPUT", "VAR_OUTPUT", "VAR"])
        # several statements on one line, a label and a compare: one statement per line in the network text
        fc = r["FC20"]["networks"][0]
        self.assertEqual(fc["text"].split("\n")[:4], ["L #sp_in;", "L 1500;", "> I;", "JC HIGH;"])
        self.assertIn("HIGH: L 1500;", fc["text"])
        self.assertEqual(refs(fc), [("#sp_in", "read"), ("#sp_in", "read"), ("#RET_VAL", "write"), ("#RET_VAL", "write")])

    def test_operand_access(self):
        fb = dict((x["id"], x) for x in project(MIXER_V1)["routines"])["FB30"]
        self.assertEqual(refs(fb["networks"][0]), [("#start", "read"), ("#running", "read"), ("#stop", "read"),
                                                   ("#lid_closed", "read"), ("#running", "write")])
        # FP: the edge memory bit is read and written; absolute word address in the SimaticML form
        self.assertEqual(refs(fb["networks"][2]), [("#running", "read"), ("#edge_mem", "read"), ("#edge_mem", "write"),
                                                   ("%MW20", "read"), ("%MW20", "write")])

    def test_calls_take_direction_from_the_called_block(self):
        r = dict((x["id"], x) for x in project(MIXER_V1)["routines"])
        ob = r["OB1"]["networks"][0]
        self.assertEqual(ob["calls"][0]["block"], "FB30")
        self.assertEqual(ob["calls"][0]["instance"], "DB30")
        self.assertEqual(refs(ob), [("DB30", "write"), ("%I0.0", "read"), ("%I0.1", "read"), ("%I0.2", "read"),
                                    ("%DB40.DBW0", "read"), ("%Q4.0", "write"), ("%QW256", "write")])
        # RET_VAL of a function is an output of the call
        self.assertIn(("#speed_out", "write"), refs(r["FB30"]["networks"][1]))
        # a block that is not in the file (SFB 4 behind a multi-instance): direction unknown, never guessed
        conv = dict((x["id"], x) for x in project(CONVEYOR)["routines"])
        net = conv["FB10"]["networks"][1]
        self.assertIn(("#Fault", "unknown"), refs(net))
        self.assertIs(net["calls"][0]["interface_known"], False)

    def test_block_numbers_with_a_space(self):
        r = dict((x["id"], x) for x in project(CONVEYOR)["routines"])
        self.assertEqual(sorted(r), ["FB10", "OB1"])
        self.assertEqual(r["OB1"]["networks"][0]["calls"][0], {
            "block": "FB10", "instance": "DB10",
            "params": [{"name": "Start", "actual": "%I0.0"}, {"name": "Stop", "actual": "%I0.1"},
                       {"name": "Feedback", "actual": "%I0.2"}, {"name": "Run", "actual": "%Q4.0"},
                       {"name": "Fault", "actual": "%Q4.1"}]})

    def test_udt_and_data_block(self):
        pr = project(MIXER_V1)
        self.assertEqual(pr["data_types"], [{"name": "UDT20", "kind": "struct", "members": [
            {"name": "speed_sp", "data_type": "INT", "description": "speed setpoint, rpm"},
            {"name": "run_time", "data_type": "TIME", "description": "mixing time"}]}])
        with tempfile.TemporaryDirectory() as d:
            p = write(d, "db.awl", "DATA_BLOCK DB10\nSTRUCT\n aa : BOOL;\n bb : INT;\nEND_STRUCT;\nBEGIN\n aa := TRUE;\n"
                                   "END_DATA_BLOCK\nFUNCTION FC1 : VOID\nBEGIN\nNETWORK\n A DB10.DBX 0.0;\n = M 1.0;\n"
                                   "END_FUNCTION\n")
            pr = project(p)
            self.assertEqual([(t["name"], t["scope"]) for t in pr["tags"]], [('"DB10".aa', "db:DB10"), ('"DB10".bb', "db:DB10")])
            self.assertEqual(refs(pr["routines"][0]["networks"][0]), [("%DB10.DBX0.0", "read"), ("%M1.0", "write")])

    def test_german_mnemonics_and_indirect_addressing(self):
        with tempfile.TemporaryDirectory() as d:
            p = write(d, "de.awl", "FUNCTION FC 3 : VOID\nBEGIN\nNETWORK\nTITLE = Deutsch\n      U     E 0.0;\n"
                                   "      UN    M 2.1;\n      =     A 4.0;\n      L     MW [AR1, P#0.0];\n"
                                   "      T     MW 30;\nEND_FUNCTION\n")
            pr = project(p)
            net = pr["routines"][0]["networks"][0]
            self.assertEqual(refs(net), [("%E0.0", "read"), ("%M2.1", "read"), ("%A4.0", "write"), ("%MW30", "write")])
            self.assertTrue(any("indirect addressing" in w for w in pr["warnings"]), pr["warnings"])

    def test_know_how_protect_is_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            p = write(d, "khp.awl", "FUNCTION_BLOCK FB 5\nKNOW_HOW_PROTECT\nVERSION : 0.1\nVAR_INPUT\n  x : BOOL ;\n"
                                    "END_VAR\nBEGIN\nNETWORK\n      A     #x;\n      =     Q 0.0;\nEND_FUNCTION_BLOCK\n")
            pr = project(p)
            r = pr["routines"][0]
            self.assertTrue(r["protected"])
            self.assertNotIn("networks", r)
            self.assertIn("KNOW_HOW_PROTECT", pr["not_read"][0]["reason"])

    def test_safety_block_is_excluded(self):
        with tempfile.TemporaryDirectory() as d:
            p = write(d, "f.awl", "FUNCTION_BLOCK FB 7\nBEGIN\nNETWORK\n      CALL \"ESTOP1\" , DB 70 (E_STOP := I 1.0);\n"
                                  "END_FUNCTION_BLOCK\nFUNCTION FC 8 : VOID\nBEGIN\nNETWORK\n      A I 0.0;\n      = Q 0.0;\n"
                                  "END_FUNCTION\n")
            pr = parse(p)
            self.assertEqual([e["name"] for e in pr["excluded_safety"]], ["FB7"])
            self.assertEqual([r["id"] for r in pr["projects"][0]["routines"]], ["FC8"])


class StlCommandTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-stl-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def p(self, name):
        return os.path.join(self.tmp, name)

    def test_dependency_map(self):
        code, out, err = run("dependency_map.py", "--plc", MIXER_V1, "--md", self.p("d.md"))
        self.assertEqual(code, 0, err)
        tags = dict((t["tag"], t) for t in json.loads(out)["tags"])
        # each absolute bit is its own signal, not a member of a byte
        for a in ("%I0.0", "%I0.1", "%I0.2", "%Q4.0", "%Q4.1"):
            self.assertIn(a, tags)
        self.assertEqual(tags["%Q4.1"]["writers"], ["OB1 network 2 [=]"])
        self.assertEqual(tags["%Q4.0"]["readers"], ["OB1 network 2"])

    def test_diff_and_review(self):
        code, out, err = run("diff_exports.py", MIXER_V1, MIXER_V2, "-o", self.p("diff.json"), "--md", self.p("diff.md"))
        self.assertEqual(code, 0, err)
        res = json.load(open(self.p("diff.json")))
        self.assertEqual(sorted(c["routine"] for c in res["routines"]["changed"]), ["FB30", "FC20", "OB1"])
        self.assertEqual({o["tag"] for o in res["outputs_written"]}, {"%Q4.1", "%Q4.2"})
        code, out, err = run("review_change.py", "--diff", self.p("diff.json"), "--md", self.p("r.md"), "-o", self.p("r.json"))
        self.assertEqual(code, 0, err)
        rv = json.load(open(self.p("r.json")))
        self.assertTrue(any("Physical output `%Q4.2` is now written" in q["question"] for q in rv["questions"]))
        self.assertTrue(any("STEP 7 STL blocks" in x for x in rv["not_looked_at"]))
        # a condition removed from an STL network is asked about by operand, never by mnemonic
        with open(MIXER_V1, encoding="utf-8") as f:
            v3 = f.read().replace("      A #lid_closed;\n", "")
        write(self.tmp, "Mixer.awl", v3)
        run("diff_exports.py", MIXER_V1, self.p("Mixer.awl"), "-o", self.p("d3.json"))
        run("review_change.py", "--diff", self.p("d3.json"), "-o", self.p("r3.json"))
        qs = [q["question"] for q in json.load(open(self.p("r3.json")))["questions"]]
        self.assertEqual(len(qs), 1, qs)
        self.assertIn("`lid_closed` no longer appears in the logic that writes `running`", qs[0])

    def test_what_is_not_done_on_stl(self):
        code, out, err = run("lint.py", MIXER_V1, "-o", self.p("l.json"))
        self.assertEqual(code, 0, err)
        self.assertTrue(any("STEP 7 STL blocks are not checked" in x for x in json.load(open(self.p("l.json")))["limits"]))
        sc = write(self.tmp, "sc.json", json.dumps({"scenarios": [{"name": "s", "scan_ms": 10, "duration_ms": 20,
                                                                     "observe": ["Q4.0"]}]}))
        code, out, err = run("simulate.py", "run", "--program", MIXER_V1, "--scenarios", sc, "-o", self.p("s.json"))
        self.assertIn("does not run STEP 7 STL", json.load(open(self.p("s.json")))["scenarios"][0]["reason"])
        code, out, err = run("make_tests.py", "--program", MIXER_V1, "--entry", "FB30", "--scenarios", sc,
                             "--framework", "plain", "-o", self.p("t"))
        self.assertNotEqual(code, 0)
        self.assertIn("is STEP 7 STL", err)

    def test_command_line_reads_stl(self):
        from rungstone import cli
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            c = cli.main(["deps", "--plc", MIXER_V1])
        self.assertEqual(c, 0, e.getvalue())
        self.assertIn("%Q4.1", o.getvalue())


# --------------------------------------------------------------------------
# L5K
# --------------------------------------------------------------------------

OPERAND_PLACEHOLDER = re.compile(r"\b(TON|TOF|RTO|CTU|CTD)\(([^,()]+),[^,()]+,[^,()]+\)")


def same_rung(text):
    """TON(t,30000,0) in L5K neutral text (1756-RM014E p.221: TON(timer,preset,accum)) is TON(t,?,?) in the L5X."""
    return OPERAND_PLACEHOLDER.sub(r"\1(\2,?,?)", text)


class L5kReaderTests(unittest.TestCase):

    def test_same_model_as_the_l5x(self):
        x, k = project(FILL_L5X), project(FILL_L5K)
        self.assertEqual(k["format"], "rockwell-l5k")
        for key in ("tasks", "data_types", "aois", "excluded_safety", "third_party", "io_links"):
            self.assertEqual(x.get(key), k.get(key), key)
        # not written in Fill_Station.L5K, and never filled in by the reader: minor revision, module I/O point
        # comments, ExternalAccess (RM014E p.129 documents it but gives no default)
        self.assertEqual(k["controller"], dict(x["controller"], revision="33"))
        self.assertEqual(k["io_modules"], [dict((a, b) for a, b in m.items() if a != "io_comments") for m in x["io_modules"]])
        drop = ("external_access", "source")
        self.assertEqual([dict((a, b) for a, b in t.items() if a not in drop) for t in k["tags"]],
                         [dict((a, b) for a, b in t.items() if a not in drop) for t in x["tags"]])
        self.assertEqual({t["source"] for t in k["tags"]}, {"l5k"})
        for rx, rk in zip(x["routines"], k["routines"]):
            for gx, gk in zip(rx["rungs"], rk["rungs"]):
                self.assertEqual(dict(gk, text=same_rung(gk["text"])), gx)
            self.assertEqual(dict(rk, rungs=None), dict(rx, rungs=None))

    def test_same_cross_reference_and_simulation(self):
        outs = []
        for f in (FILL_L5X, FILL_L5K):
            code, out, err = run("dependency_map.py", "--plc", f)
            self.assertEqual(code, 0, err)
            outs.append(sorted((t["tag"], tuple(t.get("readers") or []), tuple(t.get("writers") or []))
                               for t in json.loads(out)["tags"]))
        self.assertEqual(outs[0], outs[1])
        sims = []
        with tempfile.TemporaryDirectory() as d:
            for f in (FILL_L5X, FILL_L5K):
                o = os.path.join(d, os.path.basename(f) + ".json")
                code, out, err = run("simulate.py", "run", "--program", f, "--scenarios",
                                     os.path.join(FIX, "timers_hmi", "sim", "scenarios.json"), "-o", o)
                with open(o) as fh:
                    sims.append(json.load(fh)["scenarios"])
        self.assertEqual(sims[0], sims[1])
        self.assertTrue(all(s["verdict"] == "ran" for s in sims[1]))

    def test_packer(self):
        pr = project(PACKER)
        self.assertEqual(pr["controller"]["description"], "Case packer\nline 2")  # $N: CR LF (p.41), LF as in .L5X
        self.assertEqual(pr["tasks"], [{"name": "Main", "type": "PERIODIC", "priority": "10", "programs": ["Packing"],
                                        "rate_raw": "10000"}])     # kept as written: the unit is not confirmed
        dt = pr["data_types"][0]
        self.assertEqual([m["name"] for m in dt["members"]], ["Full", "Rejected", "Count", "Dwell"])  # host hidden
        self.assertEqual(dt["members"][3]["dimension"], "2")
        tags = dict((t["name"], t) for t in pr["tags"])
        self.assertEqual(tags["Pusher"]["alias_for"], "Local:2:O.Data.0")
        self.assertEqual(tags["Case"]["member_comments"], {".Count": "Reset by the pusher"})
        self.assertEqual(tags["Max_Count"]["description"], 'Products per case"12"')     # $Q
        self.assertEqual(tags["Line_Speed"]["description"], "Speed\tm/min")            # $T
        self.assertEqual(tags["Count_OS"]["scope"], "program:Packing")
        r = dict((x["name"], x) for x in pr["routines"])
        rungs = r["Count_Products"]["rungs"]
        self.assertEqual(rungs[0]["comment"], "Count each product; the comment has a ; semicolon and a second string.")
        self.assertEqual(rungs[2]["text"], "XIC(Case.Full)[XIC(Case_Present) ,XIO(Case_Present) XIC(Case.Rejected) ]OTE(Pusher);")
        self.assertTrue(r["Count_Products"]["main"])
        self.assertEqual([l["text"] for l in r["Speed_Calc"]["lines"]],
                         ["IF Case.Full THEN", "    Line_Speed := Line_Speed * 0.9;", "END_IF;"])
        self.assertNotIn("rungs", r["Trim"])
        self.assertEqual(sorted(x["item"] for x in pr["not_read"]), ["AOI Valve_2Pos", "Packing/Trim"])

    def test_guardlogix_programs_are_excluded(self):
        out = parse(GUARD)
        pr = out["projects"][0]
        self.assertFalse(pr.get("routines"))
        self.assertFalse(pr.get("tags"))
        self.assertEqual([(e["kind"], e["name"]) for e in out["excluded_safety"]], [("program", "Cell"), ("tags", "Controller tags")])
        self.assertIn("GuardLogix", out["excluded_safety"][0]["reason"])

    def test_safety_instruction_in_a_rung_is_withheld(self):
        with tempfile.TemporaryDirectory() as d:
            p = write(d, "s.L5K", "IE_VER := 2.6;\nCONTROLLER C (ProcessorType := 1756-L61, Major := 15)\n"
                                  "PROGRAM P (Main := R)\nROUTINE R\nN: XIC(a)ESTOP(e1,b,c);\nN: XIC(a)OTE(b);\n"
                                  "END_ROUTINE\nEND_PROGRAM\nEND_CONTROLLER\n")
            out = parse(p)
            rungs = out["projects"][0]["routines"][0]["rungs"]
            self.assertTrue(rungs[0]["withheld"])
            self.assertEqual(rungs[1]["text"], "XIC(a)OTE(b);")

    def test_online_edits_rate_units_and_broken_files(self):
        with tempfile.TemporaryDirectory() as d:
            p = write(d, "o.L5K", "IE_VER := 2.9;\nCONTROLLER C (ProcessorType := 1756-L61)\n"
                                  "PROGRAM P (Main := R)\nST_ROUTINE R\nLOGIC (Online_Edit_Type := Orig)\n'a := 1;\n"
                                  "END_LOGIC\nLOGIC (Online_Edit_Type := Pend)\n'a := 2;\nEND_LOGIC\nEND_ST_ROUTINE\n"
                                  "END_PROGRAM\nTASK T (Type := PERIODIC, Rate := 10)\nP;\nEND_TASK\nEND_CONTROLLER\n")
            pr = project(p)
            self.assertIn("online edits", pr["not_read"][0]["reason"])
            self.assertEqual(pr["tasks"][0].get("rate_raw"), "10")
            self.assertNotIn("rate_ms", pr["tasks"][0])
            self.assertTrue(any("unit is not confirmed for IE_VER 2.9" in w for w in pr["warnings"]))
            b = write(d, "b.L5K", "IE_VER := 2.6;\nCONTROLLER C (ProcessorType := 1756-L61)\nPROGRAM P\nROUTINE R\n"
                                  "N: XIC(a)OTE(b);\n")
            pr = project(b)
            self.assertEqual(pr["format"], "rockwell-l5k-unread")
            self.assertIn("could not be read", pr["not_read"][0]["reason"])

    def test_diff_of_two_l5k_versions(self):
        with tempfile.TemporaryDirectory() as d:
            with open(FILL_L5K, encoding="utf-8") as f:
                text = f.read()
            old = write(d, "old.L5K", text)
            new = write(d, "Fill_Station.L5K", text.replace("XIO(Tank_Full)OTE(Fill_Valve)", "OTE(Fill_Valve)"))
            os.rename(old, os.path.join(d, "old_dir_Fill_Station.L5K"))
            od, nd = os.path.join(d, "o"), os.path.join(d, "n")
            os.makedirs(od)
            os.makedirs(nd)
            shutil.copy(os.path.join(d, "old_dir_Fill_Station.L5K"), os.path.join(od, "Fill_Station.L5K"))
            shutil.copy(new, os.path.join(nd, "Fill_Station.L5K"))
            o = os.path.join(d, "r.json")
            code, out, err = run("review_change.py", od, nd, "-o", o)
            self.assertEqual(code, 0, err)
            qs = [q["question"] for q in json.load(open(o))["questions"]]
            self.assertTrue(any("`Tank_Full` no longer appear" in q for q in qs), qs)


if __name__ == "__main__":
    unittest.main()
