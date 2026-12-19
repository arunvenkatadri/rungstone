"""Tests for the no-AI command line (rungstone/, docs/no-ai-mode.md): every subcommand on the fixtures, exit
codes, --json and Markdown output, --help, errors, and proof that no command makes a network call.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import contextlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rungstone import cli, netguard  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
PAL = os.path.join(FIX, "codesys_palletizer", "Palletizer_PLCopen.xml")
DOSE1 = os.path.join(FIX, "codesys_diff", "Dosing_v1_PLCopen.xml")
DOSE2 = os.path.join(FIX, "codesys_diff", "Dosing_v2_PLCopen.xml")
ESTOP = os.path.join(FIX, "estop", "Conveyor_Cell.L5X")
HAS_GIT = shutil.which("git") is not None


def rs(*argv):
    """Run the CLI in this process; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid")
    subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, env=env)


class CliBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-cli-test-")
        self.seen = len(netguard.attempts())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        # no command in any test attempted a network call
        self.assertEqual(netguard.attempts()[self.seen:], [])

    def ok(self, *argv, code=0):
        c, out, err = rs(*argv)
        self.assertEqual(c, code, "exit %d for %s\nstdout: %s\nstderr: %s" % (c, argv, out[-2000:], err[-2000:]))
        return out, err

    def js(self, *argv, code=0):
        out, _ = self.ok(*(argv + ("--json",)), code=code)
        return json.loads(out)


class ParseTests(CliBase):
    def test_markdown_summary_lists_safety_exclusions_but_not_their_logic(self):
        out, _ = self.ok("parse", ESTOP)
        self.assertIn("# Parse summary", out)
        self.assertIn("Safety-related logic excluded", out)
        self.assertIn("SafetyProgram", out)
        self.assertIn("vendor-flagged", out)
        self.assertNotIn("XIC(EStop_PB_1)", out)   # the excluded routine's rung is never shown

    def test_json_and_output_file(self):
        res = self.js("parse", ESTOP)
        self.assertEqual(res["tool"], "rungstone/parse_project")
        self.assertEqual(len(res["excluded_safety"]), 2)
        self.assertNotIn("XIC(EStop_PB_1)", json.dumps(res))
        target = os.path.join(self.tmp, "sub", "parse.md")
        out, err = self.ok("parse", ESTOP, "-o", target)
        self.assertEqual(out, "")
        self.assertIn("wrote", err)
        with open(target, encoding="utf-8") as f:
            self.assertIn("# Parse summary", f.read())


class CheckTests(CliBase):
    def test_fail_on_levels(self):
        out, _ = self.ok("check", PAL)                       # 0 high findings -> 0
        self.assertIn("Static analysis", out)
        self.ok("check", PAL, "--fail-on", "medium", code=1)  # 1 medium finding -> 1
        self.ok("check", PAL, "--fail-on", "low", code=1)
        self.ok("check", PAL, "--fail-on", "none")

    def test_folder(self):
        res = self.js("check", os.path.join(FIX, "twincat_diff", "v2"), "--fail-on", "none")
        self.assertIn("FB_EStopMonitor", json.dumps(res["not_assessed"]))
        _, err = self.ok("check", os.path.join(ROOT, "docs", "assets"), code=3)
        self.assertIn("no PLC project files", err)

    def test_unsupported_file_is_an_input_error(self):
        for f in (os.path.join(ROOT, "README.md"), os.path.join(ROOT, "LICENSE")):
            _, err = self.ok("check", f, code=3)
            self.assertIn("not a supported PLC file", err)
        self.ok("lockin", os.path.join(ROOT, "LICENSE"), code=3)
        self.ok("deps", "--plc", os.path.join(ROOT, "README.md"), code=3)
        self.ok("check", os.path.join(FIX, "two_tank", "two_tank_slc.txt"), "--fail-on", "none")

    def test_json(self):
        res = self.js("check", PAL, "--fail-on", "none")
        self.assertEqual(res["summary"], {"high": 0, "medium": 1, "low": 1})
        self.assertTrue(all({"severity", "where", "why", "fix"} <= set(f) for f in res["findings"]))


class DiffTests(CliBase):
    def test_identical_and_changed(self):
        self.ok("diff", DOSE1, DOSE1)
        out, _ = self.ok("diff", DOSE1, DOSE2, code=1)
        self.assertIn("# Changes:", out)
        self.ok("diff", DOSE1, DOSE2, "--exit-zero")
        res = self.js("diff", DOSE1, DOSE2, code=1)
        self.assertEqual(res["summary"]["routines_changed"], 1)

    def test_folders(self):
        res = self.js("diff", os.path.join(FIX, "twincat_diff", "v1"), os.path.join(FIX, "twincat_diff", "v2"), code=1)
        self.assertEqual(res["summary"]["routines_added"], 1)
        self.assertEqual(res["safety"][0]["change"], "changed (content not compared)")

    def test_graphical_svg(self):
        g = os.path.join(FIX, "graphical", "plcopen")
        svg = os.path.join(self.tmp, "svg")
        res = self.js("diff", os.path.join(g, "Batch_v1.xml"), os.path.join(g, "Batch_v2.xml"), "--svg-dir", svg, code=1)
        self.assertTrue(res["summary"]["graph_changes"])
        files = os.listdir(svg)
        self.assertTrue(files and all(f.endswith(".svg") for f in files), files)

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_git_revisions_and_working_tree(self):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(repo, "plc"))
        shutil.copy(DOSE1, os.path.join(repo, "plc", "Dosing.xml"))
        git(repo, "init", "-q")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "v1")
        shutil.copy(DOSE2, os.path.join(repo, "plc", "Dosing.xml"))
        res = self.js("diff", "--git", "HEAD", "--repo", repo, code=1)   # HEAD vs working tree
        self.assertEqual(res["new"], "working tree")
        git(repo, "commit", "-qam", "v2")
        res = self.js("diff", "--git", "HEAD~1", "HEAD", "--repo", repo, "--path", "plc", code=1)
        self.assertEqual(res["summary"]["routines_changed"], 1)
        self.ok("diff", "--git", "HEAD", "HEAD", "--repo", repo)
        _, err = self.ok("diff", "--git", "nosuchrev", "--repo", repo, code=3)
        self.assertIn("unknown revision", err)
        rv = self.js("review", "--git", "HEAD~1", "HEAD", "--repo", repo, code=1)
        self.assertTrue(rv["questions"])

    def test_usage_errors(self):
        self.ok("diff", DOSE1, code=2)
        self.ok("diff", DOSE1, DOSE2, "--git", "HEAD", code=2)
        self.ok("diff", "--git", "a", "b", "c", code=2)


class ReviewTests(CliBase):
    def test_questions(self):
        out, _ = self.ok("review", DOSE1, DOSE2, code=1)
        self.assertIn("Review questions", out)
        self.assertIn("bTankLow", out)
        self.ok("review", DOSE1, DOSE2, "--exit-zero")
        self.ok("review", DOSE1, DOSE1)   # no change, no questions

    def test_from_saved_diff(self):
        saved = os.path.join(self.tmp, "diff.json")
        self.ok("diff", DOSE1, DOSE2, "--json", "-o", saved, code=1)
        rv = self.js("review", "--diff", saved, code=1)
        self.assertEqual(rv["summary"]["questions"], len(rv["questions"]))
        self.ok("review", "--diff", saved, DOSE1, DOSE2, code=2)


class DepsTests(CliBase):
    def test_dependency_map(self):
        args = ("deps", "--plc", os.path.join(FIX, "timers_hmi", "Fill_Station.L5X"),
                "--hmi", os.path.join(FIX, "timers_hmi", "FTView_Fill_tags.csv"))
        res = self.js(*args)
        self.assertEqual(res["summary"]["tags"], 11)
        out, _ = self.ok(*args)
        self.assertIn("#", out)
        self.js("dependencies", "--plc", ESTOP)   # alias


class SimulateTests(CliBase):
    def test_run(self):
        sim = os.path.join(FIX, "timers_hmi", "sim")
        args = ("simulate", "run", "--program", os.path.join(sim, "Fill_Station.st"),
                "--scenarios", os.path.join(sim, "scenarios.json"))
        out, _ = self.ok(*args)
        self.assertIn("simulated, not hardware-tested", out)
        res = self.js(*args)
        self.assertTrue(all(s["verdict"] == "ran" for s in res["scenarios"]))

    def test_compare(self):
        d = os.path.join(FIX, "iec61499_fill")
        args = ("simulate", "compare", "--source", os.path.join(d, "Fill_61131.st"), "--target",
                os.path.join(d, "Fill_61499.st"), "--mapping", os.path.join(d, "mapping.csv"),
                "--scenarios", os.path.join(d, "scenarios.json"))
        res = self.js(*args)
        self.assertEqual(res["summary"], {"match": 3, "differs": 0, "not run": 0})
        out, _ = self.ok(*args)
        self.assertIn("3 match", out)

    def test_compare_differs_exits_1(self):
        d = os.path.join(FIX, "iec61499_fill")
        bad = os.path.join(self.tmp, "Fill_bad.st")
        with open(os.path.join(d, "Fill_61499.st"), encoding="utf-8") as f:
            text = f.read()
        with open(bad, "w", encoding="utf-8") as f:
            f.write(text.replace("T#5S", "T#4S", 1) if "T#5S" in text else text.replace(":= TRUE", ":= FALSE", 1))
        args = ("simulate", "compare", "--source", os.path.join(d, "Fill_61131.st"), "--target", bad,
                "--mapping", os.path.join(d, "mapping.csv"), "--scenarios", os.path.join(d, "scenarios.json"))
        res = self.js(*args, code=1)
        self.assertGreater(res["summary"]["differs"] + res["summary"]["not run"], 0)
        self.ok(*(args + ("--exit-zero",)))

    def test_mode_required(self):
        self.ok("simulate", code=2)
        self.ok("simulate", "run", "--program", "nope.st", "--scenarios", "nope.json", code=3)


class TestsTests(CliBase):
    def test_frameworks(self):
        sc = os.path.join(FIX, "codesys_palletizer", "tests", "scenarios_layercounter.json")
        for fw, names in (("plain", ["FB_LayerCounter_tests.st"]), ("cfunit", None), ("tcunit", None)):
            out = os.path.join(self.tmp, fw)
            res = self.js("tests", "--program", PAL, "--entry", "FB_LayerCounter", "--scenarios", sc,
                          "--framework", fw, "--out", out)
            self.assertEqual(res["fb"], "FB_LayerCounter")
            self.assertTrue(res["tests"])
            for p in res["written"]:
                self.assertTrue(os.path.isfile(p), p)
            if names:
                self.assertEqual(sorted(os.listdir(out)), names)
        self.ok("tests", "--program", PAL, "--entry", "FB_LayerCounter", "--scenarios", sc, "--framework", "cfunit",
                "--openplc", "--out", self.tmp, code=2)
        _, err = self.ok("tests", "--program", PAL, "--entry", "NoSuchFB", "--scenarios", sc, "--framework", "plain",
                         "--out", self.tmp, code=3)
        self.assertIn("NoSuchFB", err)


class LockinTests(CliBase):
    def test_report(self):
        res = self.js("lockin", PAL)
        self.assertEqual(res["source_platform"], "codesys")
        self.assertIn("openplc", res["summary"])
        out, _ = self.ok("portability", PAL, "--targets", "openplc")
        self.assertIn("OpenPLC", out)
        self.ok("lockin", PAL, "--targets", "nowhere", code=2)


class MigrateTests(CliBase):
    def test_migrate_and_refuse_non_empty_folder(self):
        out_dir = os.path.join(self.tmp, "mig")
        res = self.js("migrate", PAL, "--out", out_dir)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "PORTABILITY.md")))
        self.assertIn({"name": "PRG_SafetyMonitor", "kind": "program", "result": "not migrated (safety)"}, res["pous"])
        _, err = self.ok("migrate", PAL, "--out", out_dir, code=3)
        self.assertIn("not empty", err)
        out, _ = self.ok("migrate", PAL, "--out", os.path.join(self.tmp, "mig2"))
        self.assertIn("CODESYS migration draft", out)

    def test_not_plcopen(self):
        _, err = self.ok("migrate", ESTOP, "--out", os.path.join(self.tmp, "m"), code=3)
        self.assertIn("not a PLCopen XML export", err)


@unittest.skipUnless(HAS_GIT, "git not installed")
class GitSetupTests(CliBase):
    def test_plan_check_write_remove(self):
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(repo)
        git(repo, "init", "-q")
        res = self.js("git-setup", "--repo", repo)
        self.assertFalse(res["written"])
        self.assertFalse(os.path.exists(os.path.join(repo, ".gitattributes")))
        self.ok("git-setup", "--repo", repo, "--check", code=1)
        self.ok("git-setup", "--repo", repo, "--write")
        self.assertTrue(os.path.isfile(os.path.join(repo, ".gitattributes")))
        self.assertTrue(self.js("git-setup", "--repo", repo, "--check")["ready"])
        self.ok("git-diff", "--repo", repo, "--remove", "--write")
        self.ok("git-setup", "--repo", repo, "--check", code=1)
        self.ok("git-setup", "--repo", os.path.join(self.tmp, "nope"), code=3)


class WorkbenchTests(CliBase):
    def test_needs_state_or_init(self):
        _, err = self.ok("workbench", self.tmp, code=3)
        self.assertIn("--init", err)
        page = os.path.join(self.tmp, "wb.html")
        self.ok("workbench", self.tmp, "--init", "--static", page)
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, ".rungstone")))
        with open(page, encoding="utf-8") as f:
            self.assertIn("<html", f.read().lower())

    def test_serves_on_loopback_only(self):
        """python3 -m rungstone workbench serves on 127.0.0.1 with the network guard on, and answers locally."""
        p = subprocess.Popen([sys.executable, "-m", "rungstone", "workbench", self.tmp, "--init"], cwd=ROOT,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            line = p.stdout.readline()
            info = json.loads(line)
            self.assertEqual(info["bind"], "127.0.0.1")
            self.assertTrue(info["url"].startswith("http://127.0.0.1:"), info)
            with urllib.request.urlopen(info["url"], timeout=10) as r:
                self.assertEqual(r.status, 200)
                self.assertIn(b"<html", r.read().lower())
        finally:
            p.terminate()
            p.communicate(timeout=10)


class UsageTests(CliBase):
    def test_help_everywhere(self):
        for argv in ([], ["parse"], ["check"], ["diff"], ["review"], ["deps"], ["simulate"], ["simulate", "run"],
                     ["simulate", "compare"], ["tests"], ["lockin"], ["migrate"], ["git-setup"], ["workbench"],
                     ["experimental-l5x-rungs"], ["experimental-l5x-rungs", "roundtrip"], ["experimental-l5x-rungs", "new"],
                     ["experimental-plcopen"], ["experimental-plcopen", "roundtrip"], ["experimental-plcopen", "new"],
                     ["doctor"]):
            out, _ = self.ok(*(argv + ["--help"]))
            self.assertIn("usage: rungstone", out)
            if argv:
                self.assertIn("exit codes:", out)

    def test_errors(self):
        self.ok(code=2)
        self.ok("frobnicate", code=2)
        self.ok("check", code=2)
        self.ok("check", PAL, "--no-such-flag", code=2)
        _, err = self.ok("check", "no/such/file.L5X", code=3)
        self.assertIn("no such file", err)

    def test_version(self):
        out, _ = self.ok("--version")
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            self.assertIn(json.load(f)["version"], out)

    def test_entry_points(self):
        """python3 -m rungstone (from the folder) and python3 <folder>/rungstone (from anywhere)."""
        for argv, cwd in (([sys.executable, "-m", "rungstone", "check", PAL], ROOT),
                          ([sys.executable, "-I", os.path.join(ROOT, "rungstone"), "check", PAL], self.tmp)):
            p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("Static analysis", p.stdout)


class DoctorTests(CliBase):
    def test_doctor(self):
        res = self.js("doctor")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["network_attempts"], [])
        names = [c["check"] for c in res["checks"]]
        for want in ("parse", "check", "diff", "review", "deps", "simulate run", "simulate compare", "tests",
                     "lockin", "migrate", "experimental-l5x-rungs", "experimental-plcopen"):
            self.assertIn("Self-test: %s" % want, names)
        self.assertIn("Workbench binds to 127.0.0.1 only", names)


class NetworkTests(unittest.TestCase):
    """The claim in docs/no-ai-mode.md: every command runs with network calls refused, and none makes one."""

    def test_guard_refuses_connections_lookups_and_wide_binds(self):
        with netguard.blocked() as refused:
            with self.assertRaises(netguard.NetworkBlocked):
                socket.create_connection(("127.0.0.1", 9), timeout=1)
            with self.assertRaises(netguard.NetworkBlocked):
                socket.getaddrinfo("example.com", 443)
            with self.assertRaises(netguard.NetworkBlocked):
                urllib.request.urlopen("http://example.com/", timeout=1)
            s = socket.socket()
            try:
                with self.assertRaises(netguard.NetworkBlocked):
                    s.bind(("0.0.0.0", 0))
            finally:
                s.close()
            s = socket.socket()
            try:
                s.bind(("127.0.0.1", 0))     # loopback bind (the workbench) is allowed
            finally:
                s.close()
        self.assertEqual(len(refused), 4, refused)
        # off again outside the block
        socket.socket().close()

    def test_a_command_that_connects_exits_4(self):
        def leaky(a):
            try:
                socket.create_connection(("127.0.0.1", 9), timeout=1)
            except OSError:
                pass   # even a swallowed attempt is caught
            return 0
        saved = cli.cmd_lockin
        cli.cmd_lockin = leaky
        try:
            code, _, err = rs("lockin", PAL)
        finally:
            cli.cmd_lockin = saved
        self.assertEqual(code, 4)
        self.assertIn("network call refused", err)

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_git_children_cannot_use_a_transport(self):
        src = tempfile.mkdtemp(prefix="rungstone-git-")
        try:
            git(src, "init", "-q")
            with netguard.blocked():
                p = subprocess.run(["git", "ls-remote", "file://" + src], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("not allowed", p.stderr)
            p = subprocess.run(["git", "ls-remote", "file://" + src], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
        finally:
            shutil.rmtree(src, ignore_errors=True)

    def test_every_command_with_an_independent_audit_hook(self):
        """Run every command in a fresh Python with its own audit hook (not the CLI's guard) recording every
        socket event: the fixtures' commands, diff --git and review --git (both modes) on a repository that plants
        a command for each git hook point, git-setup --check, and the workbench (static page, and the live server
        answering one request). The commands' own code may make no socket call; the live workbench's thread may
        only create and bind its socket on 127.0.0.1. The planted git commands (child processes, which the hook
        cannot see) would write a marker and connect to a listener in this test: neither may happen."""
        code = r"""
import contextlib, io, json, os, sys, tempfile, threading, time, urllib.request
events = []
sys.addaudithook(lambda e, a: events.append((e, threading.get_ident(), repr(a[1:])[:120]))
                 if e.startswith("socket.") else None)
root, repo = sys.argv[1], sys.argv[2]
sys.path.insert(0, root)
from rungstone import cli
tmp = tempfile.mkdtemp()
runs = [(n, [x.replace("{tmp}", tmp) for x in argv]) for n, argv in cli.self_tests()]
if repo:
    runs += [("diff --git A B", ["diff", "--git", "HEAD~1", "HEAD", "--repo", repo]),
             ("diff --git A", ["diff", "--git", "HEAD~1", "--repo", repo]),
             ("review --git A", ["review", "--git", "HEAD", "--repo", repo]),
             ("review --git A B", ["review", "--git", "HEAD~1", "HEAD", "--repo", repo]),
             ("git-setup --check repo", ["git-setup", "--check", "--repo", repo])]
wb = os.path.join(tmp, "wb")
os.makedirs(wb)
runs.append(("workbench --static", ["workbench", wb, "--init", "--static", os.path.join(tmp, "wb.html")]))
codes = {}
for name, argv in runs:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        codes[name] = cli.run(argv)
before = list(events)
# live workbench in a thread
class Out(io.StringIO):
    pass
out = Out()
real = sys.stdout
sys.stdout = out
t = threading.Thread(target=cli.run, args=(["workbench", wb, "--port", "0"],), daemon=True)
t.start()
for _ in range(200):
    if out.getvalue():
        break
    time.sleep(0.05)
sys.stdout = real
url = json.loads(out.getvalue().splitlines()[0])["url"]
# the browser is another process: the guard is process-wide, so a client in this process would be refused
import subprocess
status = int(subprocess.run([sys.executable, "-I", "-c",
    "import sys, urllib.request; print(urllib.request.urlopen(sys.argv[1], timeout=10).status)", url],
    capture_output=True, text=True, timeout=60).stdout.strip() or 0)
server = [e for e in events[len(before):] if e[1] == t.ident]
print(json.dumps({"events": before, "server": server, "codes": codes, "status": status, "url": url}))
sys.stdout.flush()
os._exit(0)
"""
        tmp = tempfile.mkdtemp(prefix="rungstone-indep-")
        try:
            repo, marks = "", os.path.join(tmp, "marks")
            os.makedirs(marks)
            with contextlib.ExitStack() as stack:
                lis = None
                if HAS_GIT and os.name != "nt":
                    import test_git_safe as tgs
                    lis = stack.enter_context(tgs.Listener())
                    repo = os.path.join(tmp, "repo")
                    os.makedirs(os.path.join(repo, "plc"))
                    shutil.copy(DOSE1, os.path.join(repo, "plc", "Dosing.xml"))
                    git(repo, "init", "-q")
                    git(repo, "add", ".")
                    git(repo, "commit", "-qm", "v1")
                    shutil.copy(DOSE2, os.path.join(repo, "plc", "Dosing.xml"))
                    git(repo, "commit", "-qam", "v2")
                    for k, v in (("core.fsmonitor", "fsmonitor"), ("filter.evil.clean", "clean"),
                                 ("filter.evil.smudge", "smudge"), ("filter.evil.process", "process"),
                                 ("diff.evil.textconv", "textconv"), ("diff.evil.command", "diffcmd"),
                                 ("diff.external", "external"), ("core.pager", "pager")):
                        git(repo, "config", k, tgs.marker_cmd(os.path.join(marks, v), lis.port))
                    with open(os.path.join(repo, ".gitattributes"), "w") as f:
                        f.write("*.xml filter=evil diff=evil\n")
                    os.utime(os.path.join(repo, "plc", "Dosing.xml"), (1, 1))
                p = subprocess.run([sys.executable, "-I", "-c", code, ROOT, repo], capture_output=True, text=True,
                                   timeout=600)
            self.assertEqual(p.returncode, 0, p.stderr)
            res = json.loads(p.stdout.strip().splitlines()[-1])
            self.assertEqual(res["events"], [])
            self.assertTrue(len(res["codes"]) >= 12, res["codes"])
            self.assertTrue(all(c in (0, 1) for c in res["codes"].values()), res["codes"])
            self.assertEqual(res["status"], 200)
            self.assertTrue(res["url"].startswith("http://127.0.0.1:"))
            self.assertTrue(any(e[0] == "socket.bind" for e in res["server"]), res["server"])
            kinds = {e[0] for e in res["server"]}
            self.assertLessEqual(kinds, {"socket.__new__", "socket.bind"}, res["server"])
            self.assertTrue(all("127.0.0.1" in e[2] for e in res["server"] if e[0] == "socket.bind"), res["server"])
            self.assertEqual(os.listdir(marks), [])
            if lis is not None:
                self.assertEqual(lis.hits, 0)
                self.assertIn("diff --git A", res["codes"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ExperimentalWriterTests(CliBase):
    """The experimental draft writers: no option may overwrite a file, and a release without the draft-only
    modules offers no `new` mode."""

    def copy(self, src, name):
        dst = os.path.join(self.tmp, name)
        shutil.copyfile(src, dst)
        return dst

    def sha(self, path):
        import hashlib
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def cases(self):
        l5x = self.copy(os.path.join(FIX, "timers_hmi", "Fill_Station.L5X"), "Plant.L5X")
        xml = self.copy(os.path.join(FIX, "graphical", "plcopen", "Batch_v1.xml"), "Plant.xml")
        return [(["experimental-l5x-rungs", "roundtrip", l5x, "--routine", "MainProgram/MainRoutine"], l5x, ".L5X"),
                (["experimental-plcopen", "roundtrip", xml, "--pou", "LD_Motor"], xml, ".xml")]

    def test_rereview_report_names_module_uncertainty_and_the_draft_marker(self):
        """N1: a module reference the export does not establish is named in the report; m3: the report says where the
        draft marker is."""
        src = os.path.join(self.tmp, "Rung.L5X")
        with open(os.path.join(FIX, "timers_hmi", "Fill_Station.L5X"), encoding="utf-8-sig") as f:
            text = f.read()
        import re
        text, n = re.subn(r"(<Text>\s*<!\[CDATA\[)", r"\1XIC(Rack:5:I.Data.0)", text, count=1)
        self.assertEqual(n, 1)
        with open(src, "w", encoding="utf-8") as f:
            f.write(text)
        c, out, err = rs("experimental-l5x-rungs", "roundtrip", src, "--routine", "MainProgram/MainRoutine",
                         "--out", os.path.join(self.tmp, "d.L5X"))
        self.assertEqual(c, 0, err)
        self.assertIn("Not established", out)
        self.assertIn("Rack:5:I", out)
        # round 4: the report says in one paragraph what the check does and does not establish
        self.assertIn("Safety I/O check:", out)
        self.assertIn("has not been shown to be free of safety data", out)
        self.assertIn("draft marker", out)
        xml = self.copy(os.path.join(FIX, "graphical", "plcopen", "Batch_v1.xml"), "Plant.xml")
        c, out, err = rs("experimental-plcopen", "roundtrip", xml, "--pou", "LD_Motor",
                         "--out", os.path.join(self.tmp, "d.xml"))
        self.assertEqual(c, 0, err)
        self.assertIn("draft marker", out)

    def test_round3_report_carries_the_sha256_and_escapes_names(self):
        for argv, src, ext in self.cases():
            out = os.path.join(self.tmp, "sha" + ext)
            c, md, err = rs(*(argv + ["--out", out]))
            self.assertEqual(c, 0, err)
            self.assertIn("sha256 `%s`" % self.sha(out), md)
        l5x = self.cases()[0][1]
        c, _, err = rs("experimental-l5x-rungs", "roundtrip", l5x, "--routine", "Evil\u202e\x1b[31m/R",
                       "--out", os.path.join(self.tmp, "e.L5X"))
        self.assertEqual(c, 3)
        self.assertNotIn("\x1b", err)
        self.assertNotIn("\u202e", err)

    def test_round3_diff_of_a_draft_files_marker_comments_apart_from_logic(self):
        l5x = self.cases()[0][1]
        out = os.path.join(self.tmp, "cmp.L5X")
        c, _, err = rs("experimental-l5x-rungs", "roundtrip", l5x, "--routine", "MainProgram/MainRoutine", "--out", out)
        self.assertEqual(c, 0, err)
        c, md, err = rs("diff", l5x, out)
        self.assertIn("UNTESTED DRAFT produced by Rungstone", md)
        self.assertNotIn("## Logic changes", md)
        self.assertIn("## Comment-only changes", md)

    def test_report_option_never_overwrites_the_source_export(self):
        for argv, src, ext in self.cases():
            before = self.sha(src)
            out = os.path.join(self.tmp, "draft_a" + ext)
            c, _, err = rs(*(argv + ["--out", out, "-o", src]))
            self.assertEqual(c, 3, err)
            self.assertEqual(self.sha(src), before)
            self.assertFalse(os.path.exists(out))

    def test_report_option_never_overwrites_an_existing_file(self):
        for argv, src, ext in self.cases():
            report = os.path.join(self.tmp, "report.md")
            with open(report, "w") as f:
                f.write("keep")
            c, _, err = rs(*(argv + ["--out", os.path.join(self.tmp, "draft_b" + ext), "-o", report]))
            self.assertEqual(c, 3, err)
            with open(report) as f:
                self.assertEqual(f.read(), "keep")
            os.remove(report)

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks here")
    def test_report_option_never_follows_a_link(self):
        for argv, src, ext in self.cases():
            before = self.sha(src)
            link = os.path.join(self.tmp, "link_%s.md" % ext[1:])
            os.symlink(src, link)
            c, _, err = rs(*(argv + ["--out", os.path.join(self.tmp, "draft_c" + ext), "-o", link]))
            self.assertEqual(c, 3, err)
            self.assertEqual(self.sha(src), before)

    def test_report_cannot_be_the_draft(self):
        for argv, src, ext in self.cases():
            out = os.path.join(self.tmp, "same" + ext)
            c, _, err = rs(*(argv + ["--out", out, "-o", out]))
            self.assertEqual(c, 3, err)
            self.assertFalse(os.path.exists(out))

    def test_report_to_a_new_file_still_works(self):
        for argv, src, ext in self.cases():
            report = os.path.join(self.tmp, "fresh_%s.md" % ext[1:])
            self.ok(*(argv + ["--out", os.path.join(self.tmp, "draft_d" + ext), "-o", report]))
            with open(report) as f:
                self.assertIn("untested draft", f.read())

    def test_a_release_without_the_draft_only_modules_has_no_new_mode(self):
        import rungstone.experimental as ex
        saved = dict((m, sys.modules.get("rungstone.experimental." + m)) for m in ex.DRAFT_ONLY)
        try:
            for m in ex.DRAFT_ONLY:
                sys.modules["rungstone.experimental." + m] = None   # as if the file were left out
            for cmd in ("experimental-l5x-rungs", "experimental-plcopen"):
                c, _, _ = rs(cmd, "new", "--help")
                self.assertEqual(c, 2)
                self.ok(cmd, "roundtrip", "--help")
        finally:
            for m, mod in saved.items():
                if mod is None:
                    sys.modules.pop("rungstone.experimental." + m, None)
                else:
                    sys.modules["rungstone.experimental." + m] = mod


if __name__ == "__main__":
    unittest.main()
