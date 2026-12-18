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

    def test_inherited_git_environment_is_dropped(self):
        """GIT_* variables in the caller's environment cannot redirect git or name commands for it."""
        self.change(commit=False)
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        git(other, "init", "-q")
        env = dict(os.environ, GIT_DIR=os.path.join(other, ".git"), GIT_WORK_TREE=other, GIT_CONFIG_COUNT="1",
                   GIT_CONFIG_KEY_0="core.fsmonitor", GIT_CONFIG_VALUE_0=marker_cmd(os.path.join(self.marks, "envfsm")),
                   GIT_EXTERNAL_DIFF=marker_cmd(os.path.join(self.marks, "envext")),
                   GIT_PAGER=marker_cmd(os.path.join(self.marks, "envpager")))
        p = script("diff_exports.py", "--git", "HEAD", "--repo", self.repo, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["files"], [{"status": "changed", "path": "plc/Dosing.xml"}])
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
class WorkingTreeModeTests(unittest.TestCase):
    """Working-tree mode reports what `git diff -M REV` reported, without asking git to look at the files."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-wt-")
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.repo, "plc"))
        shutil.copy(os.path.join(FIX, "Dosing_v1_PLCopen.xml"), os.path.join(self.repo, "plc", "Dosing.xml"))
        git(self.repo, "init", "-q")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "v1")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def files(self, *extra):
        p = script("diff_exports.py", "--git", "HEAD", "--repo", self.repo, *extra)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["files"]

    def test_rename_with_edits(self):
        git(self.repo, "mv", "plc/Dosing.xml", "plc/Dosing2.xml")
        shutil.copy(os.path.join(FIX, "Dosing_v2_PLCopen.xml"), os.path.join(self.repo, "plc", "Dosing2.xml"))
        self.assertEqual(self.files(), [{"status": "renamed", "path": "plc/Dosing2.xml", "old_path": "plc/Dosing.xml"}])

    def test_untracked_copy_is_not_a_rename(self):
        os.rename(os.path.join(self.repo, "plc", "Dosing.xml"), os.path.join(self.repo, "plc", "Other.xml"))
        got = sorted((f["status"], f["path"]) for f in self.files())
        self.assertEqual(got, [("added (untracked)", "plc/Other.xml"), ("removed", "plc/Dosing.xml")])

    @unittest.skipUnless(POSIX, "file modes")
    def test_mode_only_change(self):
        os.chmod(os.path.join(self.repo, "plc", "Dosing.xml"), 0o755)
        self.assertEqual(self.files(), [{"status": "changed", "path": "plc/Dosing.xml"}])
        git(self.repo, "config", "core.fileMode", "false")
        self.assertEqual(self.files(), [])

    def test_crlf_only_change_is_unchanged(self):
        p = os.path.join(self.repo, "plc", "Dosing.xml")
        with open(p, "rb") as f:
            data = f.read()
        with open(p, "wb") as f:
            f.write(data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual(self.files(), [])

    def test_size_cap(self):
        import diff_exports as de
        shutil.copy(os.path.join(FIX, "Dosing_v2_PLCopen.xml"), os.path.join(self.repo, "plc", "Dosing.xml"))
        out = tempfile.mkdtemp(dir=self.tmp)
        with mock.patch.object(de, "MAX_WORKTREE_BYTES", 100):
            of, nf, cf, listing = de.git_sides(self.repo, "HEAD", None, [], out)
        self.assertEqual(listing, [{"status": "skipped (larger than 100 bytes)", "path": "plc/Dosing.xml"}])
        self.assertEqual(nf, [])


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

    def test_include_on_the_same_line_as_another_section(self):
        with open(os.path.join(self.repo, ".git", "config"), "a") as f:
            f.write("[core][include]path = //fileserver/share/evil.gitconfig\n")
        self.refused("includes other config files")

    def test_core_worktree(self):
        git(self.repo, "config", "core.worktree", "/net/fileserver/share")
        self.refused("core.worktree")

    def test_partial_clone(self):
        git(self.repo, "config", "core.repositoryformatversion", "1")
        git(self.repo, "config", "extensions.partialClone", "origin")
        self.refused("partial clone")

    def test_promisor_remote(self):
        git(self.repo, "config", "remote.origin.promisor", "true")
        self.refused("partial clone")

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


@unittest.skipUnless(HAVE_GIT and POSIX, "needs git and a POSIX shell")
class LazyFetchTests(unittest.TestCase):
    """A partial clone whose promisor remote is an ext:: command, allowed by the repository's own
    protocol.ext.allow=always, with a blob missing: reading that blob would run the command (re-review N1)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-lazy-")
        self.repo = os.path.join(self.tmp, "repo")
        self.mark = os.path.join(self.tmp, "pwn")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        shutil.copy(os.path.join(FIX, "Dosing_v1_PLCopen.xml"), os.path.join(self.repo, "Dosing.xml"))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "v1")
        shutil.copy(os.path.join(FIX, "Dosing_v2_PLCopen.xml"), os.path.join(self.repo, "Dosing.xml"))
        git(self.repo, "commit", "-qam", "v2")
        self.oid = git(self.repo, "rev-parse", "HEAD:Dosing.xml").decode().strip()
        os.remove(os.path.join(self.repo, ".git", "objects", self.oid[:2], self.oid[2:]))
        for k, v in (("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                     ("remote.origin.promisor", "true"), ("remote.origin.url", "ext::sh -c touch%% %s" % self.mark),
                     ("protocol.ext.allow", "always")):
            git(self.repo, "config", k, v)

    def tearDown(self):
        git_safe._GIT[:] = []
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_control_plain_git_runs_the_command(self):
        subprocess.run(["git", "-C", self.repo, "cat-file", "blob", self.oid], capture_output=True)
        self.assertTrue(os.path.exists(self.mark), "the setup must reproduce the issue with plain git")

    def test_direct_script_refuses_partial_clone(self):
        for args in (["--git", "HEAD~1", "HEAD"], ["--git", "HEAD~1"]):
            p = script("diff_exports.py", *(args + ["--repo", self.repo]))
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("partial clone", p.stderr)
        self.assertFalse(os.path.exists(self.mark))

    def _old_git(self, env_drop=(), no_overrides=False):
        """git_safe.run as on git older than 2.44 (no --no-lazy-fetch), check_repo bypassed, with parts of the
        lock removed, to show each remaining layer holds on its own."""
        exe = git_safe.find_git()
        cmd = [exe, "--no-pager"]
        if not no_overrides:
            for o in git_safe.OVERRIDES:
                cmd += ["-c", o]
        git_safe._GIT[:] = [cmd]
        env = {k: v for k, v in git_safe.child_env().items() if k not in env_drop}
        with mock.patch.object(git_safe, "child_env", return_value=env):
            return git_safe.run(self.repo, "cat-file", "blob", self.oid)

    def test_environment_alone_holds_on_old_git(self):
        p = self._old_git(env_drop=("GIT_NO_LAZY_FETCH",), no_overrides=True)   # only GIT_ALLOW_PROTOCOL left
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(self.mark))

    def test_overrides_alone_hold_on_old_git(self):
        p = self._old_git(env_drop=("GIT_NO_LAZY_FETCH", "GIT_ALLOW_PROTOCOL"))   # only the -c overrides left
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(self.mark))


@unittest.skipUnless(HAVE_GIT, "git not installed")
class OwnershipAndSubmoduleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-own-")
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        shutil.copy(os.path.join(FIX, "Dosing_v1_PLCopen.xml"), os.path.join(self.repo, "Dosing.xml"))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "v1")
        git_safe._GIT[:] = []

    def tearDown(self):
        git_safe._GIT[:] = []
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sides(self, home, gitconfig):
        """git_sides as if another user owned the repository (git's own test switch), with this HOME."""
        import diff_exports as de
        os.makedirs(home, exist_ok=True)
        with open(os.path.join(home, ".gitconfig"), "w") as f:
            f.write(gitconfig)
        env = dict(git_safe.child_env(), GIT_TEST_ASSUME_DIFFERENT_OWNER="1")
        git_safe._GIT[:] = []
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}), \
                mock.patch.object(git_safe, "child_env", return_value=env):
            return de.git_sides(self.repo, "HEAD", None, [], tempfile.mkdtemp(dir=self.tmp))

    def test_other_owner_refused_with_a_clear_message(self):
        with self.assertRaises(SystemExit) as cm:
            self._sides(os.path.join(self.tmp, "home1"), "[user]\n\tname = x\n")
        msg = str(cm.exception)
        self.assertIn("another user owns it", msg)
        self.assertIn("safe.directory", msg)

    def test_users_own_safe_directory_is_honoured(self):
        for entry in (os.path.realpath(self.repo), "*"):
            of, nf, cf, listing = self._sides(os.path.join(self.tmp, "home2"),
                                              "[safe]\n\tdirectory = %s\n" % entry)
            self.assertEqual(listing, [])

    def test_only_safe_directory_is_read_from_the_user_config(self):
        home = os.path.join(self.tmp, "home3")
        os.makedirs(home)
        with open(os.path.join(home, ".gitconfig"), "w") as f:
            f.write("[safe]\n\tdirectory = /some/share\n[core]\n\tfsmonitor = touch-me\n[include]\n\tpath = /x\n")
        with mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home}):
            argv = git_safe.base()
        self.assertIn("safe.directory=/some/share", argv)
        self.assertNotIn("touch-me", " ".join(argv))
        self.assertNotIn("core.fsmonitor=touch-me", argv)

    @unittest.skipUnless(POSIX, "submodule paths")
    def test_absorbed_submodule_is_read(self):
        sup = os.path.join(self.tmp, "super")
        os.makedirs(sup)
        git(sup, "init", "-q")
        git(sup, "-c", "protocol.file.allow=always", "submodule", "add", "-q", self.repo, "sub")
        git(sup, "commit", "-qm", "add sub")
        sub = os.path.join(sup, "sub")
        self.assertTrue(os.path.isfile(os.path.join(sub, ".git")))
        shutil.copy(os.path.join(FIX, "Dosing_v2_PLCopen.xml"), os.path.join(sub, "Dosing.xml"))
        p = script("diff_exports.py", "--git", "HEAD", "--repo", sub)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["files"], [{"status": "changed", "path": "Dosing.xml"}])
        # the superproject's diff skips the gitlink
        p = script("diff_exports.py", "--git", "HEAD", "--repo", sup)
        self.assertEqual(p.returncode, 0, p.stderr)
        # a submodule git dir whose core.worktree points elsewhere is refused, and the message says submodule
        git(sub, "config", "core.worktree", os.path.join(self.tmp, "elsewhere"))
        p = script("diff_exports.py", "--git", "HEAD", "--repo", sub)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("is a submodule", p.stderr)

    def test_revision_reads_are_capped(self):
        import diff_exports as de
        shutil.copy(os.path.join(FIX, "Dosing_v2_PLCopen.xml"), os.path.join(self.repo, "Dosing.xml"))
        git(self.repo, "commit", "-qam", "v2")
        with mock.patch.object(de, "MAX_WORKTREE_BYTES", 100):
            of, nf, cf, listing = de.git_sides(self.repo, "HEAD~1", "HEAD", [], tempfile.mkdtemp(dir=self.tmp))
        self.assertEqual(listing, [{"status": "skipped (larger than 100 bytes)", "path": "Dosing.xml"}])
        self.assertEqual((of, nf, cf), ([], [], []))


class GitBinaryTests(unittest.TestCase):
    def test_systemroot_passed_only_on_windows_and_only_when_set(self):
        with mock.patch.object(git_safe.os, "name", "nt"):
            with mock.patch.dict(os.environ, {"SYSTEMROOT": "C:\\Windows"}):
                self.assertEqual(git_safe.child_env()["SYSTEMROOT"], "C:\\Windows")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("SYSTEMROOT", None)
                self.assertNotIn("SYSTEMROOT", git_safe.child_env())

    def test_overrides_on_every_call(self):
        git_safe._GIT[:] = []
        done = subprocess.CompletedProcess([], 0, b"", b"")
        with mock.patch.object(git_safe, "find_git", return_value="/abs/git"), \
                mock.patch.object(git_safe, "user_safe_directories", return_value=[]), \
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
        for t in git_safe.TRANSPORTS:
            self.assertIn("protocol.%s.allow=never" % t, argv)
        self.assertEqual(run.call_count, 3)   # one version probe, then two calls
        env = run.call_args[1]["env"]
        self.assertEqual(env, git_safe.child_env())

    def test_child_env_is_built_not_inherited(self):
        planted = {"GIT_DIR": "/elsewhere", "GIT_WORK_TREE": "/elsewhere", "GIT_CONFIG_COUNT": "1",
                   "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "x", "GIT_SSH_COMMAND": "x",
                   "GIT_ASKPASS": "x", "GIT_EXTERNAL_DIFF": "x", "GIT_CONFIG_PARAMETERS": "'core.pager=x'",
                   "GIT_ALLOW_PROTOCOL": "ext", "HOME": "/somewhere"}
        with mock.patch.dict(os.environ, planted):
            env = git_safe.child_env()
        want = {"PATH", "GIT_ALLOW_PROTOCOL", "GIT_NO_LAZY_FETCH", "GIT_TERMINAL_PROMPT", "GIT_CONFIG_NOSYSTEM",
                "GIT_CONFIG_GLOBAL", "GIT_ATTR_NOSYSTEM", "HOME", "XDG_CONFIG_HOME", "LC_ALL"}
        self.assertEqual(set(env) - {"SYSTEMROOT"}, want)
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "")
        self.assertEqual(env["GIT_NO_LAZY_FETCH"], "1")
        self.assertEqual(env["HOME"], os.devnull)
        self.assertFalse([d for d in env["PATH"].split(os.pathsep) if not os.path.isabs(d)])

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
