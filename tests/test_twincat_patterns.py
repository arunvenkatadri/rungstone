"""Regression tests for what an independent review of the TwinCAT reader found on 16 real, open-licence TwinCAT 3
projects (PR #30). fixtures/plc/twincat_patterns reproduces those patterns in authored files (no third-party code):
UTF-8 BOM and CRLF line endings, a TwinSAFE project in a sibling folder that only the .tsproj references, library
parameters and compiler defines in the .plcproj, the F_GetVersion family of functions every TwinCAT project has,
methods that set a default return value and RETURN early, and bit writes to a qualified global.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from md_structure import plain  # noqa: E402  (a report's words with code spans shown as their content)

import dependency_map as dm  # noqa: E402
import diff_exports as de  # noqa: E402
import lint  # noqa: E402
import parse_project as pp  # noqa: E402
import review_change as rc  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
PAT = os.path.join(FIX, "twincat_patterns")
V1, V2 = os.path.join(PAT, "v1"), os.path.join(PAT, "v2")
SORTER = os.path.join(FIX, "codesys_sorter", "Sorter_PLCopen.xml")


def load(*paths):
    return dm.load_projects(pp.expand_inputs(list(paths)), [])


def findings(projects):
    return lint.analyse(projects)["findings"]


def read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class FixtureShapeTests(unittest.TestCase):
    def test_fixture_has_real_file_habits(self):
        with open(os.path.join(V1, "Cell", "PLC1", "POUs", "MAIN.TcPOU"), "rb") as f:
            data = f.read()
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", data)

    def test_bom_and_crlf_read_like_plain_files(self):
        r = {x["id"]: x for p in load(V1) for x in p.get("routines", [])}
        self.assertEqual(r["MAIN"]["lines"][0]["text"], "fbComm(bExecute := GVL_IO.bStart);")
        self.assertFalse(any("\r" in l["text"] for x in r.values() for l in x.get("lines", [])))


class LibraryParameterTests(unittest.TestCase):
    """B1: library parameters and compiler defines change compiled behaviour, so they are compared."""

    def test_parsed(self):
        pr = [p for p in load(V1) if p["format"] == "beckhoff-twincat-plcproj"][0]
        pl = pr["project_listing"]
        lib = {x["name"]: x for x in pl["libraries"]}["TestLib"]
        self.assertEqual(lib["parameters"], {"Param.MaxSuites": "500", "Param.MaxTests": "100"})
        self.assertEqual(pl["compiler_defines"], ["SIM_MODE"])

    def test_diff_and_review(self):
        res = de.run(de.expand([V1]), de.expand([V2]), [], 1)
        pl = res["project_listing"]
        ch = {x["name"]: x["changes"] for x in pl["libraries_changed"]}["TestLib"]
        self.assertEqual(ch["parameters"], {"Param.MaxSuites": {"old": "500", "new": None},
                                            "Param.MaxTests": {"old": "100", "new": "200"}})
        self.assertEqual(pl["compiler_defines"], {"added": ["HAS_ROBOT"], "removed": []})
        # anything else in the project file that changed is named, not dropped
        self.assertIn("project_settings_changed", pl)
        self.assertGreater(res["summary"]["project_listing_changed"], 0)
        md = de.to_markdown(res, "v1", "v2")
        self.assertIn("`Param.MaxSuites` `500` -> (removed)", md)
        self.assertIn("Compiler defines added: HAS_ROBOT", plain(md))
        self.assertIn("Other project settings changed", md)
        qs = rc.review(res)["questions"]
        text = " ".join(q["question"] for q in qs)
        self.assertIn("MaxSuites", text)
        self.assertIn("HAS_ROBOT", text)
        self.assertTrue(any("project settings" in q["question"] for q in qs))

    def test_not_compared_names_the_rest(self):
        res = de.run(de.expand([V1]), de.expand([V1]), [], 1)
        self.assertTrue(any("project options" in x for x in res["not_compared"]))


class TwinSafeSiblingTests(unittest.TestCase):
    """B2: a TwinSAFE project next to the PLC project, referenced only by the .tsproj, is reported as excluded and
    none of its files is read."""

    def test_folder_mode_reports_the_safety_project(self):
        projects = load(V1)
        ex = [e for p in projects for e in p.get("excluded_safety", [])]
        names = {e["name"] for e in ex}
        self.assertIn("CellSafety/CellSafety.splcProj", names)
        self.assertTrue(all(e["confidence"] == "vendor-flagged" for e in ex if "CellSafety" in e["name"]))
        self.assertFalse(any(p["format"] == "unknown-xml" for p in projects))
        self.assertFalse(any("TargetSystemConfig" in p["file"] and p["format"] != "twinsafe" for p in projects))
        reasons = " ".join(e["reason"] for e in ex)
        self.assertIn("TwinSAFE", reasons)
        self.assertIn("3 files", reasons)

    def test_tsproj_names_its_safety_project(self):
        pr = pp.parse_file(os.path.join(V1, "Cell", "Cell.tsproj"), pp.Ctx())
        self.assertEqual(pr["excluded_safety"][0]["name"], "CellSafety\\CellSafety.splcProj")
        self.assertIn("TwinSAFE project referenced by the system project", pr["excluded_safety"][0]["reason"])

    def test_cli_parse_lists_it(self):
        import subprocess
        r = subprocess.run([sys.executable, "-m", "rungstone", "parse", V1], cwd=ROOT, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        out = r.stdout.decode()
        self.assertIn("## Safety-related logic excluded", out)
        self.assertIn("CellSafety", out)
        self.assertNotIn("SafetyGroup", out)


@unittest.skipUnless(shutil.which("git"), "git not installed")
class TwinSafeGitTests(unittest.TestCase):
    """B2 in git mode: a changed file inside the TwinSAFE folder is named as skipped safety logic, never read."""

    def test_git_mode(self):
        import subprocess
        repo = tempfile.mkdtemp()
        try:
            def git(*a):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                "-c", "core.autocrlf=false"] + list(a), cwd=repo, check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            git("init", "-q")
            shutil.copytree(os.path.join(V1, "Cell"), os.path.join(repo, "Cell"))
            git("add", "-A")
            git("commit", "-qm", "v1")
            shutil.rmtree(os.path.join(repo, "Cell"))
            shutil.copytree(os.path.join(V2, "Cell"), os.path.join(repo, "Cell"))
            tsc = os.path.join(repo, "Cell", "CellSafety", "TargetSystemConfig.xml")
            write(tsc, read(tsc).replace("</", "<!-- changed --></", 1))
            git("add", "-A")
            git("commit", "-qm", "v2")
            r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "diff_exports.py"), "--git", "HEAD~1", "HEAD",
                                "--repo", repo], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(r.returncode, 0, r.stderr.decode())
            res = json.loads(r.stdout.decode())
            st = {f["path"]: f["status"] for f in res["files"]}
            self.assertIn("TwinSAFE", st["Cell/CellSafety/TargetSystemConfig.xml"])
            self.assertNotIn("SafetyGroup", r.stdout.decode())
            pl = res["project_listing"]
            self.assertEqual(pl["compiler_defines"], {"added": ["HAS_ROBOT"], "removed": []})
        finally:
            shutil.rmtree(repo, ignore_errors=True)


def cli(*args):
    import subprocess
    r = subprocess.run([sys.executable, "-m", "rungstone"] + list(args), cwd=ROOT, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    return r.returncode, r.stdout.decode(), r.stderr.decode()


class SafetyChangeTests(unittest.TestCase):
    """B2 (re-review): a change only to excluded TwinSAFE content is never reported as no differences. diff and
    review name the files, say whether their bytes differ, and exit 1; the content is never read or shown."""

    SAL = os.path.join("Cell", "CellSafety", "SafetyLogic.sal")

    def edit_sal(self, root):
        p = os.path.join(root, self.SAL)
        with open(p, "ab") as f:
            f.write(b"<!-- changed -->\r\n")

    def check_outputs(self, args, names, expect=1):
        """expect: the exit code, pinned per case (1: a change was found). Never 0."""
        rc, out, err = cli("diff", "--json", *args)
        res = json.loads(out)
        self.assertGreater(res["summary"]["safety_changed"], 0)
        self.assertEqual(rc, expect, err)
        self.assertNotEqual(res["coverage"]["status"], "none")
        rc, out, err = cli("diff", *args)
        self.assertEqual(rc, expect, out + err)
        self.assertNotIn("Nothing was analysed", out)
        for n in names:
            self.assertIn(n, out)
        self.assertIn("bytes differ", out)
        self.assertNotIn("SafetyGroup", out)
        rc, out, err = cli("review", *args)
        self.assertEqual(rc, expect, out + err)
        for n in names:
            self.assertIn(n, out)
        self.assertNotIn("No questions came up", out)
        self.assertNotIn("no differences", out)
        self.assertNotIn("asks nothing", out)
        self.assertIn("safety-related content changed", out)

    def test_folder_mode(self):
        d = tempfile.mkdtemp()
        try:
            a, b = os.path.join(d, "a"), os.path.join(d, "b")
            shutil.copytree(V1, a)
            shutil.copytree(V1, b)
            self.edit_sal(b)
            self.check_outputs([a, b], ["CellSafety/SafetyLogic.sal"], expect=1)
            # unchanged safety content is said to be unchanged, and nothing else differs: exit 0
            rc, out, err = cli("diff", a, a)
            self.assertEqual(rc, 0, out + err)
            self.assertIn("same bytes", out)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_unchanged_twinsafe_only_folder(self):
        # a folder holding only the TwinSAFE project, unchanged: compared by fingerprint, nothing differs: exit 0
        # (not 3, "nothing analysed", which could not be told apart from a changed one)
        d = tempfile.mkdtemp()
        try:
            a, b = os.path.join(d, "a", "CellSafety"), os.path.join(d, "b", "CellSafety")
            shutil.copytree(os.path.join(V1, "Cell", "CellSafety"), a)
            shutil.copytree(os.path.join(V1, "Cell", "CellSafety"), b)
            rc, out, err = cli("diff", a, b)
            self.assertEqual(rc, 0, out + err)
            self.assertIn("same bytes", out)
            with open(os.path.join(b, "SafetyLogic.sal"), "ab") as f:
                f.write(b"<!-- changed -->\r\n")
            self.check_outputs([a, b], ["CellSafety/SafetyLogic.sal"], expect=1)   # and changed: exit 1
        finally:
            shutil.rmtree(d, ignore_errors=True)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_git_mode(self):
        import subprocess
        repo = tempfile.mkdtemp()
        try:
            def git(*a):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                "-c", "core.autocrlf=false"] + list(a), cwd=repo, check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            git("init", "-q")
            shutil.copytree(os.path.join(V1, "Cell"), os.path.join(repo, "Cell"))
            git("add", "-A")
            git("commit", "-qm", "v1")
            self.edit_sal(repo)
            git("commit", "-qam", "safety logic only")
            self.check_outputs(["--git", "HEAD~1", "HEAD", "--repo", repo], ["Cell/CellSafety/SafetyLogic.sal"], expect=1)
            # an alias-device file (.sds) added in the safety folder
            write(os.path.join(repo, "Cell", "CellSafety", "Alias.sds"), "<Alias/>\n")
            git("add", "-A")
            git("commit", "-qm", "alias device")
            self.check_outputs(["--git", "HEAD~1", "HEAD", "--repo", repo], ["Cell/CellSafety/Alias.sds"], expect=1)
            # the .splcproj itself
            p = os.path.join(repo, "Cell", "CellSafety", "CellSafety.splcProj")
            with open(p, "ab") as f:
                f.write(b"<!-- x -->")
            git("commit", "-qam", "safety project file")
            self.check_outputs(["--git", "HEAD~1", "HEAD", "--repo", repo], ["CellSafety.splcProj"], expect=1)
        finally:
            shutil.rmtree(repo, ignore_errors=True)


@unittest.skipUnless(shutil.which("git"), "git not installed")
class PlcprojOnlyChangeTests(unittest.TestCase):
    """A commit that changes only the .plcproj (a library version) is a change found: exit 1 on diff and review,
    the change shown and asked about, never "nothing was analysed"."""

    def test_library_version_only(self):
        import subprocess
        repo = tempfile.mkdtemp()
        try:
            def git(*a):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                "-c", "core.autocrlf=false"] + list(a), cwd=repo, check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            git("init", "-q")
            shutil.copytree(os.path.join(FIX, "twincat_project", "v1", "PickCell"), os.path.join(repo, "PickCell"))
            git("add", "-A")
            git("commit", "-qm", "v1")
            p = os.path.join(repo, "PickCell", "PickCell.plcproj")
            write(p, read(p).replace("Tc2_MC2, 3.3.48.0", "Tc2_MC2, 3.3.52.0"))
            git("commit", "-qam", "library version only")
            args = ["--git", "HEAD~1", "HEAD", "--repo", repo]
            rc, out, err = cli("diff", *args)
            self.assertEqual(rc, 1, out + err)
            self.assertIn("3.3.52.0", out)
            self.assertNotIn("Nothing was analysed", out)
            self.assertNotIn("nothing was analysed", err)
            rc, out, err = cli("review", *args)
            self.assertEqual(rc, 1, out + err)
            self.assertIn("Tc2_MC2", out)
            self.assertNotIn("asks nothing", out)
            self.assertNotIn("Nothing was analysed", out)
        finally:
            shutil.rmtree(repo, ignore_errors=True)


class MethodLocalTests(unittest.TestCase):
    """M1: the POU-wide view (a POU variable used in another method) applies to POU variables only; a method's own
    locals are judged in that method."""

    def test_method_locals_are_not_hidden_by_siblings(self):
        got = {(f["rule"], f["where"].split(" ")[0], f["detail"].split(" ")[0]) for f in findings(load(V1))}
        self.assertIn(("unused_variable", "FB_Comm.M_Send", "i"), got)
        self.assertIn(("set_never_cleared", "FB_Comm.M_Send", "bLatch"), got)

    def test_pou_variables_still_use_the_whole_pou(self):
        got = [f for f in findings(load(V1)) if "nHandle" in f["detail"] or "bOpen" in f["detail"]]
        self.assertEqual(got, [])


class BitWriteTests(unittest.TestCase):
    """M2: GVL.word.0 := x writes the word; it is not a read."""

    def test_refs(self):
        got = dm.refs_from_st("GVL_IO.wStatus.0 := TRUE;\nw.1 := x;\nIF GVL_IO.wStatus.1 THEN y := 1; END_IF",
                              False, set())
        self.assertIn(("GVL_IO.wStatus.0", "write", "assign"), got)
        self.assertIn(("w.1", "write", "assign"), got)
        self.assertIn(("GVL_IO.wStatus.1", "read", "expr"), got)

    def test_no_read_never_written_for_bit_writes(self):
        for projects in (load(V1), load(SORTER)):
            bad = [f for f in findings(projects) if f["rule"] == "read_never_written" and "wStatus" in f["detail"]]
            self.assertEqual(bad, [])

    def test_codesys_sorter_back_to_main(self):
        self.assertEqual(sorted(f["rule"] for f in findings(load(SORTER))), ["case_without_else"])


class FunctionPrefixTests(unittest.TestCase):
    """M3: F_ is TwinCAT's and CODESYS's ordinary function prefix; it marks a fail-safe block only in Siemens code."""

    def test_twincat_functions_are_read(self):
        projects = load(V1)
        ids = {r["id"] for p in projects for r in p.get("routines", [])}
        self.assertTrue({"F_GetVersion", "F_GetTitle", "F_GetCompany", "F_Scale"} <= ids)
        self.assertFalse(any(e["name"].startswith("F_") for p in projects for e in p.get("excluded_safety", [])))

    def test_codesys_and_iec_text_functions_are_read(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "lib.st")
            write(p, "FUNCTION F_Scale : REAL\nVAR_INPUT\n\tx : REAL;\nEND_VAR\nF_Scale := x * 2.0;\nEND_FUNCTION\n")
            pr = pp.parse_file(p, pp.Ctx())
            self.assertEqual([r["name"] for r in pr["routines"]], ["F_Scale"])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_siemens_f_blocks_stay_suspected(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "F_Main.scl")
            write(p, 'FUNCTION_BLOCK "F_Main"\nVAR_INPUT\n\tx : BOOL;\nEND_VAR\nBEGIN\n\t#x := #x;\nEND_FUNCTION_BLOCK\n')
            pr = pp.parse_file(p, pp.Ctx())
            self.assertEqual(pr["format"], "siemens-scl")
            self.assertEqual(pr.get("routines"), [])
            self.assertEqual(pr["excluded_safety"][0]["confidence"], "suspected")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_other_safety_names_still_excluded_in_twincat(self):
        pr = pp.parse_file(os.path.join(FIX, "twincat_diff", "v1", "FB_EStopMonitor.TcPOU"), pp.Ctx())
        self.assertEqual(pr["excluded_safety"][0]["name"], "FB_EStopMonitor")


class ReturnPathTests(unittest.TestCase):
    """M4: a value set, then RETURN on some path, then set again was returned on that path: not overwritten."""

    def test_return_between_assignments(self):
        got = [f for f in findings(load(V1)) if f["rule"] == "overwritten_assignment"]
        self.assertEqual([f["where"] for f in got], ["FB_Comm.M_Close line 6"])   # the real one stays

    def test_real_overwrites_still_found_for_other_vendors(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "fb.st")
            write(p, "FUNCTION_BLOCK FB_A\nVAR_OUTPUT\n\tq : INT;\nEND_VAR\nq := 1;\nq := 2;\nEND_FUNCTION_BLOCK\n")
            got = [f["rule"] for f in findings([pp.parse_file(p, pp.Ctx())])]
            self.assertIn("overwritten_assignment", got)
            write(p, "FUNCTION_BLOCK FB_A\nVAR_OUTPUT\n\tq : INT;\nEND_VAR\nq := 1;\nIF q > 0 THEN\n\tRETURN;\n"
                     "END_IF\nq := 2;\nEND_FUNCTION_BLOCK\n")
            got = [f["rule"] for f in findings([pp.parse_file(p, pp.Ctx())])]
            self.assertNotIn("overwritten_assignment", got)
            # a RETURN in a comment or a name does not count
            write(p, "FUNCTION_BLOCK FB_A\nVAR_OUTPUT\n\tq : INT;\n\tbReturnOk : BOOL;\nEND_VAR\nq := 1;\n"
                     "// RETURN here once\nbReturnOk := TRUE;\nq := 2;\nEND_FUNCTION_BLOCK\n")
            got = [f["rule"] for f in findings([pp.parse_file(p, pp.Ctx())])]
            self.assertIn("overwritten_assignment", got)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class MinorTests(unittest.TestCase):
    def test_subobject_and_none_items_are_not_missing_files(self):
        pr = [p for p in load(V1) if p["format"] == "beckhoff-twincat-plcproj"][0]
        st = {f["path"]: f["status"] for f in pr["project_listing"]["files"]}
        self.assertEqual(st["FB_Comm.M_Send"], "not read: SubObject item, not a file")
        self.assertEqual(st["PLC1.tmc"], "not read: None item, not PLC code")

    def test_listed_link_leaving_the_project_is_refused(self):
        d = tempfile.mkdtemp()
        try:
            shutil.copytree(os.path.join(V1, "Cell", "PLC1"), os.path.join(d, "PLC1"))
            write(os.path.join(d, "outside", "FB_Out.TcPOU"), read(os.path.join(V1, "Cell", "PLC1", "POUs", "F_Scale.TcPOU")).replace("F_Scale", "FB_Out"))
            link = os.path.join(d, "PLC1", "POUs", "F_Scale.TcPOU")
            os.remove(link)
            os.symlink(os.path.join(d, "outside", "FB_Out.TcPOU"), link)
            projects = load(os.path.join(d, "PLC1"))
            pr = [p for p in projects if p["format"] == "beckhoff-twincat-plcproj"][0]
            st = {f["path"]: f["status"] for f in pr["project_listing"]["files"]}
            self.assertEqual(st["POUs/F_Scale.TcPOU"], "not read: a link that leads outside the project folder")
            self.assertNotIn("FB_Out", {r["id"] for p in projects for r in p.get("routines", [])})
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_condition_is_reported(self):
        d = tempfile.mkdtemp()
        try:
            shutil.copytree(os.path.join(V1, "Cell", "PLC1"), os.path.join(d, "PLC1"))
            p = os.path.join(d, "PLC1", "PLC1.plcproj")
            s = read(p).replace("<ItemGroup>", "<ItemGroup Condition=\"'$(X)'=='1'\">", 1)
            write(p, s)
            pr = [x for x in load(os.path.join(d, "PLC1")) if x["format"] == "beckhoff-twincat-plcproj"][0]
            self.assertTrue(any("Condition" in w and "not evaluated" in w for w in pr["warnings"]))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_subfolder_of_a_project_uses_its_list(self):
        d = tempfile.mkdtemp()
        try:
            shutil.copytree(os.path.join(V1, "Cell", "PLC1"), os.path.join(d, "PLC1"))
            write(os.path.join(d, "PLC1", "POUs", "FB_Unlisted.TcPOU"),
                  read(os.path.join(V1, "Cell", "PLC1", "POUs", "F_Scale.TcPOU")))
            files = [os.path.basename(f) for f in pp.expand_inputs([os.path.join(d, "PLC1", "POUs")])]
            self.assertIn("MAIN.TcPOU", files)
            self.assertNotIn("FB_Unlisted.TcPOU", files)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_object_types_seen_in_real_projects_are_reported_when_unlisted(self):
        for ext in (".TcTLO", ".TcIPO", ".TcTLEO", ".TcCD"):
            self.assertTrue(("x" + ext).lower().endswith(pp.TC_OBJECT_EXT), ext)

    def test_gvl_nonzero_constant_does_not_trigger_division_unguarded(self):
        d = tempfile.mkdtemp()
        try:
            gvl_path = os.path.join(d, "GVL_Constants.TcGVL")
            pou_path = os.path.join(d, "F_Calc.TcPOU")
            write(gvl_path, """<?xml version="1.0" encoding="utf-8"?>
<TcPlcObject Version="1.1.0.1">
  <GVL Name="GVL_Constants" Id="{11111111-1111-1111-1111-111111111111}">
    <Declaration><![CDATA[{attribute 'qualified_only'}
VAR_GLOBAL CONSTANT
    CNST_NonZero : LREAL := 7.5;
    CNST_Zero    : LREAL := 0.0;
END_VAR
]]></Declaration>
  </GVL>
</TcPlcObject>
""")
            write(pou_path, """<?xml version="1.0" encoding="utf-8"?>
<TcPlcObject Version="1.1.0.1">
  <POU Name="F_Calc" Id="{22222222-2222-2222-2222-222222222222}" SpecialFunc="None">
    <Declaration><![CDATA[FUNCTION F_Calc : LREAL
VAR_INPUT
    x : LREAL;
END_VAR
]]></Declaration>
    <Implementation>
      <ST><![CDATA[F_Calc := (x / GVL_Constants.CNST_NonZero) + (x / GVL_Constants.CNST_Zero);
]]></ST>
    </Implementation>
  </POU>
</TcPlcObject>
""")
            projs = [pp.parse_file(gvl_path, pp.Ctx()), pp.parse_file(pou_path, pp.Ctx())]
            divs = [f for f in findings(projs) if f["rule"] == "division_unguarded"]
            self.assertEqual(len(divs), 1, divs)
            self.assertIn("CNST_Zero", divs[0]["detail"])
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
