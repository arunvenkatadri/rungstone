"""Tests for TwinCAT 3 project folders read natively: the .plcproj listing, POUs with methods, properties,
actions and transitions, GVLs, DUTs, interfaces and tasks, graphical bodies reported as gaps (never guessed,
never left out), and every command that takes a folder (parse, check, deps, diff, review, the git text view).

The fixture in fixtures/plc/twincat_project was written for Rungstone from the documented file layout; it is not
a real customer project, and its graphical archives are placeholders (Rungstone does not read their content).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, ROOT)

import dependency_map as dm  # noqa: E402
import diff_exports as de  # noqa: E402
import lint  # noqa: E402
import parse_project as pp  # noqa: E402
import plc_text  # noqa: E402
import review_change as rc  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc", "twincat_project")
V1 = os.path.join(FIX, "v1")
V2 = os.path.join(FIX, "v2")
CELL1 = os.path.join(V1, "PickCell")
HAVE_GIT = shutil.which("git") is not None
VERDICT_RE = re.compile(r"(?i)\b(verified|certified|validated|guaranteed|safe to|is safe|approved|compliant|"
                        r"looks good|no issues|correct change|production-ready)\b")


def load(*paths, allow=()):
    return dm.load_projects(pp.expand_inputs(list(paths)), list(allow))


def by_file(projects, name):
    return [p for p in projects if os.path.basename(p["file"]) == name][0]


def routines(projects):
    return {r["id"]: r for p in projects for r in p.get("routines", [])}


def tree_digest(folder):
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(folder):
        dns.sort()
        for f in sorted(fns):
            p = os.path.join(dp, f)
            h.update(os.path.relpath(p, folder).encode())
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


def copy_cell(dest):
    shutil.copytree(CELL1, dest)
    return dest


class ListingTests(unittest.TestCase):
    def test_folder_mode_reads_only_listed_files(self):
        files = [os.path.relpath(f, CELL1).replace(os.sep, "/") for f in pp.expand_inputs([V1])]
        self.assertIn("PickCell.plcproj", files)
        self.assertIn("POUs/MAIN.TcPOU", files)
        self.assertIn("VISUs/Visu_Cell.TcVIS", files)       # listed: read far enough to report it as not read
        self.assertNotIn("POUs/FB_Spare.TcPOU", files)       # in the folder, not in the project
        self.assertFalse(any(f.startswith("_CompileInfo") for f in files))

    def test_named_plcproj_stands_for_its_project(self):
        p = os.path.join(CELL1, "PickCell.plcproj")
        files = pp.expand_inputs([p])
        self.assertEqual(files[0], p)
        names = {os.path.basename(f) for f in files}
        self.assertEqual(len(files), 11)
        self.assertIn("Visu_Cell.TcVIS", names)
        self.assertNotIn("FB_Spare.TcPOU", names)
        self.assertEqual(set(files), set(pp.expand_inputs([V1])))

    def test_include_lists_and_wildcards(self):
        d = tempfile.mkdtemp()
        try:
            cell = copy_cell(os.path.join(d, "PickCell"))
            p = os.path.join(cell, "PickCell.plcproj")
            with open(p) as f:
                s = f.read()
            with open(p, "w") as f:
                f.write(s.replace('<Compile Include="PlcTask.TcTTO">',
                                  '<Compile Include="POUs\\FB_Spare.TcPOU;POUs\\*.TcPOU" />\n'
                                  '    <Compile Include="PlcTask.TcTTO">'))
            pr = by_file(load(cell), "PickCell.plcproj")
            status = {f["path"]: f["status"] for f in pr["project_listing"]["files"]}
            self.assertEqual(status["POUs/FB_Spare.TcPOU"], "read")
            self.assertIn("wildcard", status["POUs/*.TcPOU"])
            self.assertTrue(any("does not expand" in w for w in pr["warnings"]))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_named_file_is_always_read(self):
        f = os.path.join(CELL1, "POUs", "FB_Spare.TcPOU")
        self.assertEqual(pp.expand_inputs([f]), [f])
        self.assertIn("FB_Spare", routines(load(f)))

    def test_plcproj(self):
        pr = by_file(load(V1), "PickCell.plcproj")
        self.assertEqual(pr["format"], "beckhoff-twincat-plcproj")
        pl = pr["project_listing"]
        self.assertEqual(pl["name"], "PickCell")
        status = {f["path"]: f["status"] for f in pl["files"]}
        self.assertEqual(status["POUs/FB_AxisMove.TcPOU"], "read")
        self.assertEqual(status["VISUs/Visu_Cell.TcVIS"], "not read: visualization")
        self.assertEqual(len(status), 10)                    # Folder items are not files
        libs = {x["name"]: x for x in pl["libraries"]}
        self.assertEqual(libs["Tc2_MC2"]["resolution_set"], "Tc2_MC2, 3.3.48.0 (Beckhoff Automation GmbH)")
        self.assertEqual(libs["Tc2_Standard"]["resolution"], "Tc2_Standard, * (Beckhoff Automation GmbH)")
        self.assertEqual(pl["not_listed"], ["POUs/FB_Spare.TcPOU"])
        w = " ".join(pr["warnings"])
        self.assertIn("FB_Spare.TcPOU is in the project folder but PickCell.plcproj does not list it", w)
        self.assertIn("Visu_Cell.TcVIS: visualization object, not read", w)

    def test_missing_outside_escaped_and_twinsafe_items(self):
        d = tempfile.mkdtemp()
        try:
            cell = copy_cell(os.path.join(d, "PickCell"))
            os.remove(os.path.join(cell, "POUs", "MAIN.TcPOU"))
            os.makedirs(os.path.join(cell, "My POUs"))
            shutil.copy(os.path.join(CELL1, "POUs", "FB_Spare.TcPOU"), os.path.join(cell, "My POUs", "FB_Spare.TcPOU"))
            with open(os.path.join(cell, "Cell.splcproj"), "w") as f:
                f.write("<Project/>")
            p = os.path.join(cell, "PickCell.plcproj")
            with open(p) as f:
                s = f.read()
            s = s.replace('    <Compile Include="PlcTask.TcTTO">',
                          '    <Compile Include="..\\Shared\\FB_Outside.TcPOU" />\n'
                          '    <Compile Include="My%20POUs\\FB_Spare.TcPOU" />\n'
                          '    <None Include="Cell.splcproj" />\n'
                          '    <Compile Include="PlcTask.TcTTO">')
            with open(p, "w") as f:
                f.write(s)
            projects = load(cell)
            pr = by_file(projects, "PickCell.plcproj")
            status = {f["path"]: f["status"] for f in pr["project_listing"]["files"]}
            self.assertEqual(status["POUs/MAIN.TcPOU"], "missing")
            self.assertEqual(status["../Shared/FB_Outside.TcPOU"], "not read: outside the project folder")
            self.assertEqual(status["My POUs/FB_Spare.TcPOU"], "read")
            self.assertIn("TwinSAFE", status["Cell.splcproj"])
            self.assertEqual(pr["excluded_safety"][0]["confidence"], "vendor-flagged")
            w = " ".join(pr["warnings"])
            self.assertIn("lists POUs/MAIN.TcPOU, but the file is not in the folder given", w)
            self.assertIn("outside the project folder", w)
            self.assertIn("FB_Spare", routines(projects))            # listed under its escaped path
            self.assertEqual(pr["project_listing"]["not_listed"], ["POUs/FB_Spare.TcPOU"])   # the other copy
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_listing_only_does_not_look_at_the_folder(self):
        root = pp.safe_xml.fromstring(pp.read_text(os.path.join(CELL1, "PickCell.plcproj")))
        pr = pp.parse_plcproj(os.path.join(CELL1, "PickCell.plcproj"), root, pp.Ctx(listing_only=True))
        self.assertNotIn("not_listed", pr["project_listing"])
        self.assertFalse(any("missing" == f["status"] for f in pr["project_listing"]["files"]))
        self.assertTrue(any("read on its own" in w for w in pr["warnings"]))


class ObjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.projects = load(V1)
        cls.r = routines(cls.projects)

    def test_methods_properties_actions_transitions(self):
        r = self.r
        for rid in ("FB_AxisMove", "FB_AxisMove.M_Start", "FB_AxisMove.M_Reset", "FB_AxisMove.P_Busy.Get",
                    "FB_AxisMove.P_Velocity.Get", "FB_AxisMove.P_Velocity.Set", "FB_AxisMove.A_Stop",
                    "PRG_Sequence.A_Grip", "PRG_Sequence.T_Gripped", "FB_StackLamp.M_LampTest"):
            self.assertEqual(r[rid]["language"], "ST", rid)
            self.assertTrue(r[rid]["lines"], rid)
        self.assertEqual(r["FB_AxisMove.M_Start"]["kind"], "method")
        self.assertEqual(r["FB_AxisMove.M_Start"]["program"], "FB_AxisMove")
        self.assertEqual(r["FB_AxisMove.P_Velocity.Set"]["property_type"], "LREAL")
        self.assertEqual(r["FB_AxisMove.A_Stop"]["kind"], "action")
        self.assertEqual(r["PRG_Sequence.T_Gripped"]["kind"], "transition")
        self.assertEqual(r["FB_AxisMove"]["implements"], ["I_Resettable"])
        self.assertEqual(r["I_Resettable"]["methods"], ["M_Reset"])
        self.assertEqual(r["I_Resettable"]["properties"], ["P_Busy"])
        main = [l["text"] for l in r["MAIN"]["lines"]]
        self.assertIn("PRG_Sequence();", main)

    def test_gvl_dut_task(self):
        tags = {t["name"]: t for p in self.projects for t in p.get("tags", [])}
        self.assertEqual(tags["bStartPB"]["scope"], "global:GVL_IO")
        self.assertEqual(tags["bStartPB"]["address"], "%I*")
        dts = {d["name"]: d for p in self.projects for d in p.get("data_types", [])}
        self.assertEqual(dts["E_CellState"]["kind"], "enum")
        # [name, value] pairs, as every reader gives enum values since #39
        self.assertEqual(dts["E_CellState"]["values"], [["IDLE", "0"], ["PICK", "10"], ["PLACE", "20"], ["FAULT", "99"]])
        self.assertEqual([m["name"] for m in dts["ST_AxisCmd"]["members"]], ["rTarget", "rVelocity", "bExecute"])
        task = by_file(self.projects, "PlcTask.TcTTO")["tasks"][0]
        self.assertEqual((task["interval"], task["programs"]), ("2 ms", ["MAIN"]))

    def test_graphical_bodies_are_gaps_per_language(self):
        r = self.r
        self.assertEqual(r["FB_StackLamp"]["language"], "NWL")
        self.assertIn("LD/FBD/IL network", r["FB_StackLamp"]["graph_gaps"][0])
        self.assertIn("SFC", r["PRG_Sequence"]["graph_gaps"][0])
        self.assertIn("step actions and transitions kept as their own objects are read", r["PRG_Sequence"]["graph_gaps"][0])
        self.assertIn("CFC", r["PRG_Sequence.A_Release"]["graph_gaps"][0])
        for rid in ("FB_StackLamp", "PRG_Sequence", "PRG_Sequence.A_Release"):
            self.assertNotIn("networks", r[rid])                   # nothing guessed from the archive
            self.assertTrue(r[rid]["content_digest"])
        seq = by_file(self.projects, "PRG_Sequence.TcPOU")
        self.assertEqual(seq["language_support"]["ST"], "full")
        self.assertEqual(seq["language_support"]["CFC"], "not read")
        self.assertTrue(seq["language_support"]["SFC"].startswith("partly"))
        self.assertEqual(by_file(self.projects, "FB_StackLamp.TcPOU")["language_support"]["NWL"], "not read")
        visu = by_file(self.projects, "Visu_Cell.TcVIS")
        self.assertIn("<Visu> object, not read", visu["warnings"][0])

    def test_unknown_parts_are_reported(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "FB_Odd.TcPOU")
            with open(p, "w") as f:
                f.write("""<?xml version="1.0" encoding="utf-8"?>
<TcPlcObject Version="1.1.0.1" ProductVersion="3.1.4024.35">
  <POU Name="FB_Odd" Id="{00000000-0000-0000-0000-00000000000a}" SpecialFunc="None">
    <Declaration><![CDATA[FUNCTION_BLOCK FB_Odd
VAR_OUTPUT
	bQ : BOOL;
END_VAR]]></Declaration>
    <Implementation><LD2><Data/></LD2></Implementation>
    <Method Name="M_Draw" Id="{00000000-0000-0000-0000-00000000000b}">
      <Declaration><![CDATA[METHOD M_Draw : BOOL]]></Declaration>
      <Implementation><NWL><XmlArchive/></NWL></Implementation>
    </Method>
    <Gadget Name="X"><Data/></Gadget>
    <Folder Name="Odd"><Data/></Folder>
  </POU>
</TcPlcObject>""")
            pr = pp.parse_file(p, pp.Ctx())
            r = {x["id"]: x for x in pr["routines"]}
            self.assertIn("<LD2> is not one Rungstone knows", r["FB_Odd"]["graph_gaps"][0])
            self.assertIn("LD/FBD/IL network", r["FB_Odd.M_Draw"]["graph_gaps"][0])
            w = " ".join(pr["warnings"])
            self.assertIn("POU part <Gadget>, not read", w)
            self.assertIn("POU part <Folder>, not read", w)          # a folder that holds something
            self.assertEqual(pr["language_support"]["LD2"], "not read")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_safety_named_pou_is_excluded(self):
        d = tempfile.mkdtemp()
        try:
            cell = copy_cell(os.path.join(d, "PickCell"))
            src = os.path.join(cell, "POUs", "FB_JamCheck.TcPOU")
            shutil.copy(os.path.join(V2, "PickCell", "POUs", "FB_JamCheck.TcPOU"), src)
            with open(src) as f:
                s = f.read().replace("FB_JamCheck", "FB_EStopChain")
            os.remove(src)
            with open(os.path.join(cell, "POUs", "FB_EStopChain.TcPOU"), "w") as f:
                f.write(s)
            p = os.path.join(cell, "PickCell.plcproj")
            with open(p) as f:
                s = f.read().replace('<Compile Include="PlcTask.TcTTO">',
                                     '<Compile Include="POUs\\FB_EStopChain.TcPOU" />\n    <Compile Include="PlcTask.TcTTO">')
            with open(p, "w") as f:
                f.write(s)
            projects = load(cell)
            self.assertNotIn("FB_EStopChain", routines(projects))
            ex = [e for pr in projects for e in pr.get("excluded_safety", [])]
            self.assertEqual(ex[0]["name"], "FB_EStopChain")
            out = json.dumps(projects)
            self.assertNotIn("bEye AND bRunning", out)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class CommandTests(unittest.TestCase):
    def test_dependency_map(self):
        res = dm.analyse(load(V1), [])
        tags = {t["tag"]: t for t in res["tags"]}
        # a qualified global (GVL_IO.bGripValve) is the global itself, not a member of a tag called GVL_IO
        self.assertIn("PRG_Sequence.A_Grip line 2", " ".join(tags["bGripValve"]["writers"]))
        self.assertIn("MAIN line 17", " ".join(tags["bLampGreen"]["writers"]))
        self.assertNotIn("GVL_IO", tags)
        # enumeration values are constants; %I* inputs are linked in the I/O mapping
        conflicted = {c["tag"] for c in res["conflicts"]}
        for t in ("E_CellState", "bStartPB", "bPartPresent", "bGripClosed"):
            self.assertNotIn(t, conflicted)
        # a method, property or function assigning its own name is its return value, not a global tag
        self.assertIn("FB_AxisMove.M_Start (return value)", tags)
        self.assertIn("FB_AxisMove.P_Velocity (property value)", tags)
        self.assertNotIn("M_Start", tags)
        # what was not read is listed, so no reader or writer goes missing silently
        unread = {x["item"] for x in res["not_read"]}
        self.assertTrue({"FB_StackLamp", "PRG_Sequence", "PRG_Sequence.A_Release", "Visu_Cell"} <= unread)
        self.assertEqual(res["summary"]["not_read"], len(res["not_read"]))
        md = dm.to_markdown(res)
        self.assertIn("## Not read (readers and writers in these are missing from this map)", md)

    def test_check(self):
        res = lint.analyse(load(V1))
        rules = {(f["rule"], f["where"].split(" ")[0]) for f in res["findings"]}
        # tGrip is called in action A_Grip and read in transition T_Gripped; fbReset is used in method M_Reset
        self.assertNotIn(("fb_never_called", "PRG_Sequence.T_Gripped"), rules)
        self.assertFalse(any(f["rule"] == "unused_variable" and "fbReset" in f["detail"] for f in res["findings"]))
        grip = [f for f in res["findings"] if f["rule"] == "set_never_cleared"][0]
        self.assertIn("Part of PRG_Sequence was not read (PRG_Sequence, PRG_Sequence.A_Release)", grip["detail"])
        why = {x["name"]: x["why"] for x in res["not_assessed"]}
        self.assertEqual(why["FB_StackLamp"], "not read")
        self.assertEqual(why["Visu_Cell"], "not read")
        self.assertEqual(why["PickCell.plcproj"], "not read")
        self.assertTrue(all(w == "not read" for w in why.values()))
        md = lint.to_markdown(res, "v1")
        self.assertNotIn("safety logic, excluded", md)              # nothing here is safety logic
        # every part not read is listed once, under Not read (main's list), the unlisted file included
        self.assertIn("## Not read", md)
        self.assertIn("FB_Spare.TcPOU", md)

    def test_check_counts_every_unread_part_once(self):
        res = lint.analyse(load(CELL1))
        md = lint.to_markdown(res, "x")
        items = " ".join("%s %s" % (x["item"], x["reason"]) for x in res["not_read"])
        self.assertIn("Visu_Cell", items)          # the visualization
        self.assertIn("FB_Spare.TcPOU", items)     # the file the .plcproj does not list
        self.assertEqual(res["coverage"]["items_not_read"], len(res["not_read"]))
        for body in ("LD/FBD/IL network", "SFC implementation", "CFC implementation"):
            self.assertEqual(md.count("TwinCAT stores this %s" % body), 1, body)

    def test_check_keeps_safety_and_unread_apart(self):
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "FB_EStopLatch.TcPOU")
            with open(os.path.join(CELL1, "POUs", "FB_StackLamp.TcPOU")) as fh:
                s = fh.read().replace("FB_StackLamp", "FB_EStopLatch")
            with open(f, "w") as fh:
                fh.write(s)
            res = lint.analyse(load(f, os.path.join(CELL1, "POUs", "FB_StackLamp.TcPOU")))
            md = lint.to_markdown(res, "x")
            self.assertIn("**Not assessed (safety logic, excluded):** `FB_EStopLatch`", md)
            # the unread LD body is listed once, under Not read (not also under Not assessed)
            self.assertIn("- **`FB_StackLamp.TcPOU`: `FB_StackLamp`**: `TwinCAT stores this LD/FBD/IL", md)
            self.assertEqual(md.count("TwinCAT stores this LD/FBD/IL"), 1)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_diff(self):
        res = de.run(de.expand([V1]), de.expand([V2]), [], 1)
        pl = res["project_listing"]
        self.assertEqual([x["path"] for x in pl["files_added"]], ["POUs/FB_JamCheck.TcPOU"])
        self.assertEqual([x["name"] for x in pl["libraries_added"]], ["Tc3_EventLogger"])
        ch = pl["libraries_changed"][0]
        self.assertEqual(ch["name"], "Tc2_MC2")
        self.assertIn("3.3.52.0", ch["changes"]["resolution_set"]["new"])
        self.assertEqual(res["summary"]["project_listing_changed"], 3)
        changed = {c["routine"]: c for c in res["routines"]["changed"]}
        self.assertIn("graph_gaps", changed["FB_StackLamp"])
        self.assertIn("content_digest", changed["FB_StackLamp"]["meta"])
        self.assertIn("PRG_Sequence/A_Release", changed)
        self.assertIn("FB_AxisMove/M_Start", changed)
        self.assertIn("PRG_Sequence/T_Gripped", changed)
        self.assertEqual([r["routine"] for r in res["routines"]["added"]], ["FB_JamCheck"])
        self.assertEqual(res["tasks"][0]["name"], "PlcTask (PLC task object)")
        md = de.to_markdown(res, "v1", "v2")
        self.assertIn("## TwinCAT project file", md)
        self.assertIn("- Library `Tc2_MC2`: resolution set", md)
        self.assertIn("Graphical (LD/FBD/IL) content changed", md)
        self.assertNotIn("FB_Spare", json.dumps(res["routines"]))   # not in the project: not compared

    def test_review(self):
        res = de.run(de.expand([V1]), de.expand([V2]), [], 1)
        rv = rc.review(res)
        qs = {q["where"].split(" ")[0]: q for q in rv["questions"]}
        self.assertEqual(qs["Tc2_MC2"]["category"], "library")
        self.assertIn("release notes", qs["Tc2_MC2"]["question"])
        self.assertEqual(qs["Tc3_EventLogger"]["category"], "library")
        cond = [q for q in rv["questions"] if q["category"] == "interlock"]
        self.assertTrue(any("`bError` no longer appears in a condition" in q["question"] for q in cond))
        graphical = {q["where"] for q in rv["questions"] if q["category"] == "graphical"}
        self.assertEqual(graphical, {"FB_StackLamp", "PRG_Sequence/A_Release"})
        md = rc.to_markdown(rv, res)
        self.assertIsNone(VERDICT_RE.search(md), VERDICT_RE.search(md))

    def test_inputs_are_never_modified(self):
        before = tree_digest(FIX)
        projects = load(V1)
        dm.analyse(projects, [])
        lint.analyse(projects)
        rc.review(de.run(de.expand([V1]), de.expand([V2]), [], 1))
        for f in pp.expand_inputs([V1]):
            plc_text.objects(f)
        self.assertEqual(tree_digest(FIX), before)


class TextViewTests(unittest.TestCase):
    def test_plcproj_view(self):
        fmt, objs = plc_text.objects(os.path.join(V2, "PickCell", "PickCell.plcproj"))
        self.assertEqual(fmt, "beckhoff-twincat-plcproj")
        text = plc_text.render(objs)
        self.assertIn("POUs/FB_JamCheck.TcPOU (read)", text)
        self.assertIn("Tc2_MC2: Tc2_MC2, * (Beckhoff Automation GmbH); set to Tc2_MC2, 3.3.52.0", text)
        self.assertNotIn("a3c1e7d0", text)                           # no GUIDs

    def test_unread_object_view(self):
        _, objs = plc_text.objects(os.path.join(CELL1, "VISUs", "Visu_Cell.TcVIS"))
        text = plc_text.render(objs)
        self.assertIn("not read by Rungstone", text)
        self.assertIn("content digest:", text)

    @unittest.skipUnless(HAVE_GIT, "git not installed")
    def test_git_mode_reads_the_listing_without_folder_checks(self):
        repo = tempfile.mkdtemp()
        try:
            def git(*args):
                return subprocess.run(["git", "-C", repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                                       "-c", "commit.gpgsign=false"] + list(args), stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, check=True).stdout.decode()
            git("init", "-q")
            shutil.copytree(CELL1, os.path.join(repo, "PickCell"))
            git("add", "-A")
            git("commit", "-qm", "v1")
            for dp, _, fns in os.walk(os.path.join(V2, "PickCell")):
                for fn in fns:
                    src = os.path.join(dp, fn)
                    dst = os.path.join(repo, "PickCell", os.path.relpath(src, os.path.join(V2, "PickCell")))
                    shutil.copy(src, dst)
            git("add", "-A")
            git("commit", "-qm", "v2")
            out = os.path.join(repo, "..", os.path.basename(repo) + "-diff.json")
            r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "diff_exports.py"), "--git", "HEAD~1", "HEAD",
                                "--repo", repo, "-o", out], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(r.returncode, 0, r.stderr.decode())
            with open(out) as f:
                res = json.load(f)
            os.remove(out)
            pl = res["project_listing"]
            self.assertEqual([x["path"] for x in pl["files_added"]], ["POUs/FB_JamCheck.TcPOU"])
            self.assertNotIn("missing", json.dumps(pl))           # only changed files were copied out of git
            self.assertIn("FB_AxisMove/M_Start", {c["routine"] for c in res["routines"]["changed"]})
        finally:
            shutil.rmtree(repo, ignore_errors=True)

    @unittest.skipUnless(HAVE_GIT, "git not installed")
    def test_git_mode_applies_the_project_file_list(self):
        repo = tempfile.mkdtemp()
        try:
            def git(*args):
                return subprocess.run(["git", "-C", repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                                       "-c", "commit.gpgsign=false"] + list(args), stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, check=True).stdout.decode()

            def diff(*revs):
                out = os.path.join(tempfile.gettempdir(), os.path.basename(repo) + "-diff.json")
                r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "diff_exports.py"), "--git"] + list(revs) +
                                   ["--repo", repo, "-o", out], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self.assertEqual(r.returncode, 0, r.stderr.decode())
                with open(out) as f:
                    res = json.load(f)
                os.remove(out)
                return res
            cell = os.path.join(repo, "PickCell")
            git("init", "-q")
            shutil.copytree(CELL1, cell)
            git("add", "-A")
            git("commit", "-qm", "v1")
            spare = os.path.join(cell, "POUs", "FB_Spare.TcPOU")
            with open(spare) as f:
                s = f.read()
            with open(spare, "w") as f:
                f.write(s.replace("bOut := TRUE;", "bOut := FALSE;"))
            # working tree: an unlisted file that changed is skipped, and named as skipped
            res = diff("HEAD")
            self.assertIn({"status": "skipped (not listed in PickCell/PickCell.plcproj: TwinCAT does not compile it, "
                                     "not read)", "path": "PickCell/POUs/FB_Spare.TcPOU"}, res["files"])
            self.assertNotIn("FB_Spare", json.dumps(res["routines"]))
            git("commit", "-qam", "spare edited")
            # the project starts listing it, unchanged: it enters the build and is compared as added
            p = os.path.join(cell, "PickCell.plcproj")
            with open(p) as f:
                s = f.read()
            with open(p, "w") as f:
                f.write(s.replace('<Compile Include="PlcTask.TcTTO">',
                                  '<Compile Include="POUs\\FB_Spare.TcPOU" />\n    <Compile Include="PlcTask.TcTTO">'))
            git("commit", "-qam", "spare listed")
            res = diff("HEAD~1", "HEAD")
            st = {f["path"]: f["status"] for f in res["files"]}
            self.assertEqual(st["PickCell/POUs/FB_Spare.TcPOU"],
                             "added to the build (now listed in PickCell/PickCell.plcproj)")
            self.assertEqual([r["routine"] for r in res["routines"]["added"]], ["FB_Spare"])
            self.assertEqual([x["path"] for x in res["project_listing"]["files_added"]], ["POUs/FB_Spare.TcPOU"])
            # and leaves it again
            res = diff("HEAD", "HEAD~1")
            self.assertEqual([r["routine"] for r in res["routines"]["removed"]], ["FB_Spare"])
        finally:
            shutil.rmtree(repo, ignore_errors=True)


class CliTests(unittest.TestCase):
    def run_cli(self, *argv):
        r = subprocess.run([sys.executable, "-m", "rungstone"] + list(argv), cwd=ROOT, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8")

    def test_parse_folder(self):
        code, out, err = self.run_cli("parse", V1)
        # exit 1: the folder holds graphical bodies and a visualization that are not read (main's exit codes count
        # what was not read: 1 when some input was not read)
        self.assertEqual(code, 1, err)
        self.assertIn("not everything was analysed", err)
        self.assertIn("| Language in this file | Read |", out)
        self.assertIn("| `NWL` | `not read` |", out)
        self.assertIn("| `VISUs/Visu_Cell.TcVIS` | `not read: visualization` |", out)
        self.assertIn("| `Tc2_MC2` | `placeholder` | `Tc2_MC2, 3.3.48.0 (Beckhoff Automation GmbH)` |", out)
        self.assertNotIn("FB_Spare.TcPOU\n", out.split("Warning")[0])

    def test_folder_commands(self):
        for argv in (("check", V1, "--fail-on", "none"), ("deps", "--plc", V1), ("diff", V1, V2, "--exit-zero"),
                     ("review", V1, V2, "--exit-zero"), ("lockin", V1)):
            code, out, err = self.run_cli(*argv)
            self.assertIn(code, (0, 1), (argv, err))
            self.assertTrue(out.strip(), argv)


if __name__ == "__main__":
    unittest.main()
