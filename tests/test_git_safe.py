"""A repository cannot make Rungstone's git reads run its own commands or reach a network (git_safe.py).

Each test builds a repository whose config names a command for one git hook point (fsmonitor, clean/smudge/
process filters, textconv and diff drivers, external diff, pager, hooks), runs diff --git and review --git
(the scripts and the rungstone command line) in both modes, and checks that the command never ran. Config
includes, alternates and network gitdir paths are refused. git is never looked up in the current folder.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import contextlib
import io
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
FIX = os.path.join(ROOT, "fixtures", "plc", "codesys_diff")
sys.path.insert(0, ROOT)
sys.path.insert(0, SCRIPTS)

import git_safe  # noqa: E402
from rungstone import cli  # noqa: E402

HAVE_GIT = shutil.which("git") is not None
POSIX = os.name != "nt"


def git(repo, *args, env=None):
    e = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
             GIT_COMMITTER_EMAIL="t@example.invalid")
    e.update(env or {})
    return subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, env=e).stdout


def marker_cmd(path, port=None):
    """A shell command that creates path and, given a port, connects to 127.0.0.1:port."""
    code = "open(%r, 'a').close()" % path
    if port:
        code += "\nimport socket\ntry:\n socket.create_connection(('127.0.0.1', %d), timeout=2).close()\nexcept OSError:\n pass" % port
    return "%s -c %s" % (shlex.quote(sys.executable), shlex.quote(code))


def script(name, *args, cwd=None, env=None):
    return subprocess.run([sys.executable, "-I", os.path.join(SCRIPTS, name)] + list(args), capture_output=True,
                          text=True, cwd=cwd, timeout=120, env=env)


class Listener(object):
    """A 127.0.0.1 listener that counts connections (a stand-in for any network peer)."""

    def __enter__(self):
        self.s = socket.socket()
        self.s.bind(("127.0.0.1", 0))
        self.s.listen(5)
        self.s.settimeout(0.2)
        self.port = self.s.getsockname()[1]
        self.hits = 0
        self.stop = False
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()
        return self

    def _run(self):
        while not self.stop:
            try:
                c, _ = self.s.accept()
                self.hits += 1
                c.close()
            except OSError:
                pass

    def __exit__(self, *exc):
        self.stop = True
        self.t.join(2)
        self.s.close()


@unittest.skipUnless(HAVE_GIT and POSIX, "needs git and a POSIX shell for the planted commands")
class HostileRepoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-hostile-")
        self.repo = os.path.join(self.tmp, "repo")
        self.marks = os.path.join(self.tmp, "marks")
        os.makedirs(os.path.join(self.repo, "plc"))
        os.makedirs(self.marks)
        shutil.copy(os.path.join(FIX, "Dosing_v1_PLCopen.xml"), os.path.join(self.repo, "plc", "Dosing.xml"))
        git(self.repo, "init", "-q")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "v1")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plant(self, port=None):
        """Every command hook point git has, in the repository's own config and .gitattributes."""
        m = lambda n: marker_cmd(os.path.join(self.marks, n), port)  # noqa: E731
        cfg = [("core.fsmonitor", m("fsmonitor")), ("filter.evil.clean", m("clean")),
               ("filter.evil.smudge", m("smudge")), ("filter.evil.process", m("process")),
               ("diff.evil.textconv", m("textconv")), ("diff.evil.command", m("diffcmd")),
               ("diff.external", m("external")), ("core.pager", m("pager")), ("pager.diff", m("pagerdiff")),
               ("core.hooksPath", os.path.join(self.tmp, "hooks"))]
        for k, v in cfg:
            git(self.repo, "config", k, v)
        hooks = os.path.join(self.tmp, "hooks")
        os.makedirs(hooks, exist_ok=True)
        for h in ("post-checkout", "post-index-change", "reference-transaction", "fsmonitor-watchman"):
            p = os.path.join(hooks, h)
            with open(p, "w") as f:
                f.write("#!/bin/sh\n%s\n" % m("hook-" + h))
            os.chmod(p, 0o755)
        with open(os.path.join(self.repo, ".gitattributes"), "w") as f:
            f.write("*.xml filter=evil diff=evil\n")
        os.utime(os.path.join(self.repo, "plc", "Dosing.xml"), (1, 1))

    def change(self, commit):
        shutil.copy(os.path.join(FIX, "Dosing_v2_PLCopen.xml"), os.path.join(self.repo, "plc", "Dosing.xml"))
        if commit:
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-qm", "v2")

    def ran(self):
        # (plant() comes after the commits; the file is then stat-dirtied so a git that looked at the working
        # tree would refresh it through fsmonitor and the clean filter)
        return sorted(os.listdir(self.marks))

    def test_reviewer_repro_working_tree(self):
        """diff --git HEAD / review --git HEAD with fsmonitor and a clean filter in .git/config: neither runs."""
        self.plant()
        self.change(commit=False)
        for name in ("diff_exports.py", "review_change.py"):
            p = script(name, "--git", "HEAD", "--repo", self.repo)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(self.ran(), [], name)
        res = json.loads(script("diff_exports.py", "--git", "HEAD", "--repo", self.repo).stdout)
        self.assertEqual(res["summary"]["routines_changed"], 1)   # the change is still found, from raw bytes
        self.assertEqual(res["files"], [{"status": "changed", "path": "plc/Dosing.xml"}])

    def test_every_vector_both_modes_scripts(self):
        self.change(commit=True)
        self.plant()
        for args in (["--git", "HEAD~1", "HEAD"], ["--git", "HEAD~1"], ["--git", "HEAD"]):
            for name in ("diff_exports.py", "review_change.py"):
                p = script(name, *(args + ["--repo", self.repo]))
                self.assertEqual(p.returncode, 0, (name, args, p.stderr))
        for args in ([], ["--check"], ["--write"], ["--check"], ["--remove", "--write"]):
            p = script("git_setup.py", "--repo", self.repo, *args)
            self.assertEqual(p.returncode, 0, (args, p.stderr))
        self.assertEqual(self.ran(), [])

    def test_cli_with_a_listener(self):
        """Through the command line: the planted commands would connect to a listener; none ran, none connected."""
        self.change(commit=True)
        with Listener() as lis:
            self.plant(lis.port)
            for argv in (["diff", "--git", "HEAD~1", "HEAD"], ["diff", "--git", "HEAD~1"], ["review", "--git", "HEAD"],
                         ["review", "--git", "HEAD~1", "HEAD"], ["git-setup", "--check"]):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                    code = cli.main(argv + ["--repo", self.repo])
                self.assertIn(code, (0, 1), (argv, err.getvalue()))
        self.assertEqual(lis.hits, 0)
        self.assertEqual(self.ran(), [])

    def test_global_config_filter_is_not_run(self):
        """A filter in the user's own config (git-lfs style process filter) is not run either."""
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        with open(os.path.join(home, ".gitconfig"), "w") as f:
            f.write("[filter \"lfs\"]\n\tprocess = %s\n\tclean = %s\n\tsmudge = %s\n" % (
                marker_cmd(os.path.join(self.marks, "lfs-process")), marker_cmd(os.path.join(self.marks, "lfs-clean")),
                marker_cmd(os.path.join(self.marks, "lfs-smudge"))))
        with open(os.path.join(self.repo, ".gitattributes"), "w") as f:
            f.write("*.xml filter=lfs\n")
        self.change(commit=False)
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"))
        for args in (["--git", "HEAD"],):
            p = script("diff_exports.py", *(args + ["--repo", self.repo]), env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.ran(), [])


@unittest.skipUnless(HAVE_GIT, "git not installed")
class RefusedRepoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-refused-")
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        shutil.copy(os.path.join(FIX, "Dosing_v1_PLCopen.xml"), os.path.join(self.repo, "Dosing.xml"))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "v1")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def refused(self, needle):
        for name in ("diff_exports.py", "review_change.py", "git_setup.py"):
            args = ["--repo", self.repo] + ([] if name == "git_setup.py" else ["--git", "HEAD"])
            p = script(name, *args)
            self.assertNotEqual(p.returncode, 0, name)
            self.assertIn(needle, p.stderr, name)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["diff", "--git", "HEAD", "--repo", self.repo]), 3)
        self.assertIn(needle, err.getvalue())

    def test_include(self):
        with open(os.path.join(self.repo, ".git", "config"), "a") as f:
            f.write("[include]\n\tpath = //fileserver/share/evil.gitconfig\n")
        self.refused("includes other config files")

    def test_include_if(self):
        with open(os.path.join(self.repo, ".git", "config"), "a") as f:
            f.write("[includeIf \"gitdir:/\"]\n\tpath = /net/fileserver/evil.gitconfig\n")
        self.refused("includes other config files")

    def test_alternates(self):
        with open(os.path.join(self.repo, ".git", "objects", "info", "alternates"), "w") as f:
            f.write("//fileserver/share/objects\n")
        self.refused("borrows objects")

    def test_gitdir_file_on_network_path(self):
        wt = os.path.join(self.tmp, "wt")
        os.makedirs(wt)
        with open(os.path.join(wt, ".git"), "w") as f:
            f.write("gitdir: //fileserver/share/repo.git\n")
        with self.assertRaises(SystemExit) as cm:
            git_safe.check_repo(wt)
        self.assertIn("network path", str(cm.exception))


class GitBinaryTests(unittest.TestCase):
    def test_overrides_on_every_call(self):
        git_safe._GIT[:] = []
        done = subprocess.CompletedProcess([], 0, b"", b"")
        with mock.patch.object(git_safe, "find_git", return_value="/abs/git"), \
                mock.patch.object(git_safe.subprocess, "run", return_value=done) as run:
            git_safe.run("/r", "ls-files")
            git_safe.run("/r", "ls-files")
        git_safe._GIT[:] = []
        argv = run.call_args[0][0]
        self.assertEqual(argv[0], "/abs/git")
        for o in ("core.fsmonitor=false", "core.hooksPath=" + os.devnull, "diff.external=", "core.pager=",
                  "protocol.allow=never"):
            self.assertIn(o, argv)
            self.assertEqual(argv[argv.index(o) - 1], "-c")
        self.assertIn("--no-pager", argv)
        self.assertEqual(run.call_count, 3)   # one version probe, then two calls

    def test_no_lazy_fetch_probe(self):
        for rc, has in ((0, True), (129, False)):
            git_safe._GIT[:] = []
            done = subprocess.CompletedProcess([], rc, b"", b"")
            with mock.patch.object(git_safe, "find_git", return_value="/abs/git"), \
                    mock.patch.object(git_safe.subprocess, "run", return_value=done):
                self.assertEqual("--no-lazy-fetch" in git_safe.base(), has)
                self.assertIn("protocol.allow=never", git_safe.base())   # older git: transports still refused
        git_safe._GIT[:] = []

    @unittest.skipUnless(HAVE_GIT, "git not installed")
    def test_current_folder_is_not_searched(self):
        d = tempfile.mkdtemp(prefix="rungstone-planted-")
        old = os.getcwd()
        try:
            planted = os.path.join(d, "git.exe" if os.name == "nt" else "git")
            with open(planted, "w") as f:
                f.write("#!/bin/sh\necho planted\n")
            os.chmod(planted, 0o755)
            os.chdir(d)
            with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([".", "", os.environ.get("PATH", "")])}):
                found = git_safe.find_git()
            self.assertTrue(os.path.isabs(found))
            self.assertNotEqual(os.path.realpath(found), os.path.realpath(planted))
        finally:
            os.chdir(old)
            shutil.rmtree(d, ignore_errors=True)

    @unittest.skipUnless(HAVE_GIT, "git not installed")
    def test_transports_refused_without_the_cli_guard(self):
        d = tempfile.mkdtemp(prefix="rungstone-proto-")
        try:
            a, b = os.path.join(d, "a"), os.path.join(d, "b")
            for r in (a, b):
                os.makedirs(r)
                git(r, "init", "-q")
            git_safe._GIT[:] = []
            p = git_safe.run(a, "ls-remote", "file://" + b)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn(b"not allowed", p.stderr)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
