"""The release version is recorded once, in .claude-plugin/plugin.json, and every place that names it agrees.

What reads or names the version, and what this test checks for each:
- .claude-plugin/plugin.json `version`: the one place it is set (semantic version, checked here and in test_layout).
- .github/workflows/directory.yml: the release gate reads plugin.json's version, compares the `v<version>` tag with
  it, and refuses changed content under a version the `directory` branch already has.
- tools/build_directory.py: the directory edition's manifest keeps plugin.json's version.
- tools/build_codex.py: the Codex manifest, its README and the zip name `rungstone-codex-<version>.zip`.
- tools/build_grok.py: the Grok README and the zip name `rungstone-grok-<version>.zip`; the package also ships
  docs/grok-bot.md as GROK_BOT.md, whose download link names a release by version.
- rungstone/cli.py: `--version` and `doctor` (Markdown heading and `--json`), checked here.
- docs/releases/<version>.md: the release notes of the version being released.
- Any text a user reads (README, docs, editions, skills, commands, examples, and the directory edition as built) that
  names a release by version, as a download link, a package name or plain text ("Rungstone 0.1.10", "version
  0.1.10"), must name this version; release notes of past versions and the benchmark reports aside.
The .skill packages (tools/build_skills.py) carry no version. The `full` branch keeps its own plugin.json and
historian server version; it is not on main, so it is not checked here.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def version():
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        return json.load(f)["version"]


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def build(tool):
    p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", tool)], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


class ReleaseVersionTests(unittest.TestCase):
    def test_version_is_semantic(self):
        self.assertRegex(version(), r"^\d+\.\d+\.\d+$")

    def test_release_gate_reads_plugin_json(self):
        wf = read(".github", "workflows", "directory.yml")
        self.assertIn('json.load(open(".claude-plugin/plugin.json"))["version"]', wf)
        self.assertIn('[ "$tag" = "v$version" ]', wf)
        self.assertIn('tags: ["v*"]', wf)

    def test_directory_manifest_keeps_the_version(self):
        spec = importlib.util.spec_from_file_location("build_directory", os.path.join(ROOT, "tools", "build_directory.py"))
        bd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bd)
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), "rb") as f:
            shipped = json.loads(bd.manifest(f.read()).decode("utf-8"))
        self.assertEqual(shipped["version"], version())

    def test_codex_package_names_the_version(self):
        out = build("build_codex.py")
        v = version()
        self.assertIn("rungstone-codex-%s.zip" % v, out)
        base = os.path.join(ROOT, "dist", "codex")
        with open(os.path.join(base, "rungstone", ".codex-plugin", "plugin.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["version"], v)
        with open(os.path.join(base, "rungstone", "README.md"), encoding="utf-8") as f:
            self.assertIn("Version %s." % v, f.read())
        self.assertEqual(sorted(n for n in os.listdir(base) if n.endswith(".zip")), ["rungstone-codex-%s.zip" % v])

    def test_grok_package_names_the_version(self):
        out = build("build_grok.py")
        v = version()
        self.assertIn("rungstone-grok-%s.zip" % v, out)
        z = zipfile.ZipFile(os.path.join(ROOT, "dist", "grok", "rungstone-grok-%s.zip" % v))
        self.assertIn("Version %s." % v, z.read("rungstone/README.md").decode("utf-8"))
        self.assertEqual(self.release_versions(z.read("rungstone/GROK_BOT.md").decode("utf-8")), {v})

    @staticmethod
    def release_versions(text):
        """Every Rungstone version `text` names: in a release download link, a package file name, or plain text
        ("Rungstone 0.1.10", "rungstone v0.1.10", "Version 0.1.10")."""
        v = r"v?(\d+\.\d+\.\d+)(?!\.?\d)"
        found = set(re.findall(r"/releases/download/" + v + "/", text))
        found.update(re.findall(r"rungstone-(?:grok|codex)-(\d+\.\d+\.\d+)\.zip", text))
        found.update(re.findall(r"(?i)\b(?:rungstone|version)[ :]+" + v, text))
        return found

    def test_version_text_is_found(self):
        self.assertEqual(self.release_versions("# Rungstone 0.1.10\n"), {"0.1.10"})
        self.assertEqual(self.release_versions("rungstone v0.1.9 and Version 0.1.8."), {"0.1.9", "0.1.8"})
        self.assertEqual(self.release_versions('TcPlcObject Version="1.1.0.1", Logix version 37'), set())

    def test_cli_names_the_version(self):
        v = version()
        for args in (["--version"], ["doctor"]):
            p = subprocess.run([sys.executable, "-m", "rungstone"] + args, cwd=ROOT, capture_output=True, text=True,
                               timeout=300)
            self.assertEqual(self.release_versions(p.stdout), {v}, (args, p.stdout[:200]))
        p = subprocess.run([sys.executable, "-m", "rungstone", "doctor", "--json"], cwd=ROOT, capture_output=True,
                           text=True, timeout=300)
        self.assertEqual(json.loads(p.stdout)["version"], v)

    def test_directory_edition_names_only_this_release(self):
        spec = importlib.util.spec_from_file_location("build_directory", os.path.join(ROOT, "tools", "build_directory.py"))
        bd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bd)
        for path, data in bd.contents().items():
            if path.endswith((".md", ".json", ".txt")):
                self.assertLessEqual(self.release_versions(data.decode("utf-8")), {version()}, path)

    def test_docs_name_only_this_release(self):
        """A download link or package name in the README, the docs (release notes of past versions aside) or an
        example must name the version being released, so no guide points at an older package."""
        v = version()
        self.assertEqual(self.release_versions(read("docs", "grok-bot.md")), {v})
        paths = [os.path.join(ROOT, f) for f in ("README.md", "PRIVACY.md", "CONTRIBUTING.md")]
        for top in ("docs", "examples", "commands", "skills", "editions"):
            for dp, dns, fns in os.walk(os.path.join(ROOT, top)):
                dns[:] = [d for d in dns if d not in ("releases", "benchmarks", "__pycache__")]
                paths += [os.path.join(dp, fn) for fn in fns if fn.endswith((".md", ".yml", ".yaml", ".txt"))]
        for p in paths:
            with open(p, encoding="utf-8") as f:
                found = self.release_versions(f.read())
            self.assertLessEqual(found, {v}, os.path.relpath(p, ROOT))

    def test_release_notes_for_this_version(self):
        v = version()
        notes = read("docs", "releases", "%s.md" % v)
        self.assertTrue(notes.startswith("# Rungstone %s\n" % v), notes[:80])
        index = read("docs", "releases", "README.md")
        self.assertIn("(%s.md)" % v, index)


WORKFLOW = os.path.join(ROOT, ".github", "workflows", "directory.yml")
HAVE_GIT = shutil.which("git") is not None and shutil.which("bash") is not None


def step_script(name):
    """The `run: |` block of the workflow step called `name`, as the runner gets it."""
    lines = read(".github", "workflows", "directory.yml").splitlines()
    start = lines.index("      - name: %s" % name)
    i = start + 1
    while lines[i].strip() != "run: |":
        i += 1
    body = []
    for line in lines[i + 1:]:
        if line.strip() and not line.startswith(" " * 10):
            break
        body.append(line[10:])
    return "\n".join(body) + "\n"


class WorkflowStructure(unittest.TestCase):
    """Release runs cannot be cancelled or displaced by branch runs, and a manual run builds the tag it names."""

    def test_each_release_run_has_a_group_of_its_own(self):
        # A pending run is cancelled only by a newer run in the same group; a group named by the run id has no
        # other member, so no tag run or manual run can be cancelled or displaced by any other run.
        wf = read(".github", "workflows", "directory.yml")
        self.assertIn("group: ${{ (github.event_name == 'workflow_dispatch' || startsWith(github.ref, 'refs/tags/v')) "
                      "&& format('directory-release-{0}', github.run_id) || format('directory-check-{0}', github.ref) }}",
                      wf)
        self.assertEqual(wf.count("group:"), 1)
        self.assertIn("cancel-in-progress: false", wf)
        self.assertNotIn("cancel-in-progress: true", wf)

    def test_manual_run_names_and_builds_a_tag(self):
        wf = read(".github", "workflows", "directory.yml")
        self.assertRegex(wf, r"workflow_dispatch:\n    inputs:\n      tag:\n")
        self.assertIn("required: true", wf)
        self.assertIn("ref: ${{ github.event_name == 'workflow_dispatch' && format('refs/tags/{0}', inputs.tag) || '' }}", wf)
        self.assertIn("INPUT_TAG: ${{ inputs.tag }}", wf)
        self.assertNotIn("${{ inputs.tag }}\n", step_script("Check the release before publishing"))

    def test_only_release_runs_reach_the_gate_and_the_push(self):
        wf = read(".github", "workflows", "directory.yml")
        cond = ("if: (github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')) || "
                "(github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main')")
        for name in ("Check the release before publishing", "Push the directory branch"):
            block = wf[wf.index("      - name: %s" % name):].split("\n")[1:]
            block = block[:next(i for i, l in enumerate(block) if l.startswith("      - ") or not l.strip())]
            self.assertEqual([l.strip() for l in block if l.strip().startswith("if:")], [cond], name)
        self.assertEqual(wf.count("git push"), 1)
        self.assertLess(wf.index("name: Check the release before publishing"), wf.index("name: Push the directory branch"))


@unittest.skipUnless(HAVE_GIT, "git and bash needed")
class WorkflowGate(unittest.TestCase):
    """The release gate, run as the workflow runs it, on a throwaway repository with an `origin`."""

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"] + list(args),
                              cwd=cwd or self.work, capture_output=True, text=True, check=True).stdout.strip()

    def commit_version(self, version, msg):
        with open(os.path.join(self.work, ".claude-plugin", "plugin.json"), "w") as f:
            json.dump({"version": version, "note": msg}, f)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD")

    def directory_branch(self, ref, version, extra):
        """An orphan commit holding an edition tree, written to `ref` without touching the work tree."""
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.work, input=json.dumps(
            {"version": version}), capture_output=True, text=True, check=True).stdout.strip()
        other = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.work, input=extra,
                               capture_output=True, text=True, check=True).stdout.strip()
        inner = subprocess.run(["git", "mktree"], cwd=self.work, input="100644 blob %s\tplugin.json\n" % blob,
                               capture_output=True, text=True, check=True).stdout.strip()
        tree = subprocess.run(["git", "mktree"], cwd=self.work, input="040000 tree %s\t.claude-plugin\n100644 blob %s"
                              "\tREADME.md\n" % (inner, other), capture_output=True, text=True, check=True).stdout.strip()
        c = self.git("commit-tree", tree, "-m", "edition")
        self.git("update-ref", ref, c)

    def setUp(self):
        self.top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.top)
        self.origin = os.path.join(self.top, "origin.git")
        self.work = os.path.join(self.top, "work")
        subprocess.run(["git", "init", "-q", "--bare", self.origin], check=True)
        os.makedirs(os.path.join(self.work, ".claude-plugin"))
        self.git("init", "-q", cwd=self.work)
        self.git("checkout", "-q", "-b", "main")
        self.git("remote", "add", "origin", self.origin)
        self.commit_version("0.1.10", "old release")
        self.tagged = self.commit_version("0.2.0", "release 0.2.0")
        self.git("tag", "v0.2.0")
        self.git("push", "-q", "origin", "main", "v0.2.0")
        self.directory_branch("refs/heads/directory", "0.2.0", "new edition")       # what this run built
        self.directory_branch("refs/remotes/origin/directory", "0.1.10", "published")  # what is published
        self.git("checkout", "-q", "--detach", "v0.2.0")
        self.script = step_script("Check the release before publishing")

    def gate(self, event="push", ref="refs/tags/v0.2.0", tag="v0.2.0"):
        env = dict(os.environ, GITHUB_EVENT_NAME=event, GITHUB_REF=ref, INPUT_TAG=tag if event != "push" else "",
                   GITHUB_REF_TYPE="tag" if ref.startswith("refs/tags/") else "branch",
                   GITHUB_REF_NAME=ref.split("/", 2)[2])
        p = subprocess.run(["bash", "-c", self.script], cwd=self.work, env=env, capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr

    def move_main(self):
        self.git("checkout", "-q", "main")
        self.commit_version("0.2.0", "a later change")
        self.git("push", "-q", "origin", "main")
        self.git("checkout", "-q", "--detach", "v0.2.0")

    def test_tag_run_publishes_the_tag(self):
        rc, out = self.gate()
        self.assertEqual(rc, 0, out)
        self.assertIn("publishing directory edition 0.2.0 from v0.2.0 (%s)" % self.tagged, out)

    def test_tag_run_still_publishes_after_main_moved(self):
        self.move_main()
        rc, out = self.gate()
        self.assertEqual(rc, 0, out)

    def test_tag_must_match_the_version(self):
        self.git("tag", "v0.2.1")
        rc, out = self.gate(ref="refs/tags/v0.2.1")
        self.assertEqual(rc, 1, out)
        self.assertIn("tag v0.2.1 does not match plugin.json version 0.2.0", out)

    def test_tag_must_be_on_main(self):
        self.git("checkout", "-q", "-b", "side", "v0.2.0")
        self.commit_version("0.2.0", "side change")
        self.git("tag", "-f", "v0.2.0")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("tag v0.2.0 is not on main", out)

    def test_run_must_have_built_the_tag(self):
        self.git("checkout", "-q", "main")
        self.commit_version("0.2.0", "not the tag")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("not v0.2.0", out)

    def test_changed_edition_needs_a_new_version(self):
        self.directory_branch("refs/remotes/origin/directory", "0.2.0", "published under the same version")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("already published", out)

    def release(self, version, published, on_main=True):
        """Tag `version` on a new main commit (or an older one), build it, and publish `published` before it."""
        self.git("checkout", "-q", "main")
        commit = self.commit_version(version, "release " + version)
        self.git("tag", "v" + version)
        self.git("push", "-q", "origin", "main", "v" + version)
        self.directory_branch("refs/heads/directory", version, "edition " + version)
        self.directory_branch("refs/remotes/origin/directory", published, "published " + published)
        self.git("checkout", "-q", "--detach", "v" + version)
        return commit

    def test_old_tag_rerun_cannot_publish_over_a_newer_version(self):
        self.directory_branch("refs/remotes/origin/directory", "0.2.1", "0.2.1 published since")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("version 0.2.0 is older than the published 0.2.1", out)
        self.assertNotIn("publishing", out)

    def test_new_tag_on_an_old_commit_cannot_publish_an_older_version(self):
        # v0.1.10 tagged now on the main commit that holds 0.1.10, while 0.2.0 is published.
        old = self.git("rev-list", "-n1", "main~1")
        self.git("tag", "v0.1.10", old)
        self.git("checkout", "-q", "--detach", "v0.1.10")
        self.directory_branch("refs/heads/directory", "0.1.10", "old edition")
        self.directory_branch("refs/remotes/origin/directory", "0.2.0", "published")
        rc, out = self.gate(ref="refs/tags/v0.1.10")
        self.assertEqual(rc, 1, out)
        self.assertIn("version 0.1.10 is older than the published 0.2.0", out)

    def test_versions_compare_as_numbers(self):
        self.release("0.10.0", "0.9.0")
        rc, out = self.gate(ref="refs/tags/v0.10.0")
        self.assertEqual(rc, 0, out)
        self.assertIn("publishing directory edition 0.10.0", out)

    def test_versions_compare_as_numbers_downwards(self):
        self.release("0.9.0", "0.10.0")
        rc, out = self.gate(ref="refs/tags/v0.9.0")
        self.assertEqual(rc, 1, out)
        self.assertIn("version 0.9.0 is older than the published 0.10.0", out)

    def test_same_version_same_edition_is_refused(self):
        self.git("update-ref", "refs/remotes/origin/directory", self.git("rev-parse", "refs/heads/directory"))
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("version 0.2.0 is already published: nothing new to publish", out)

    def test_malformed_version_is_refused(self):
        self.release("0.3", "0.2.0")
        rc, out = self.gate(ref="refs/tags/v0.3")
        self.assertEqual(rc, 1, out)
        self.assertIn("plugin.json version 0.3 is not MAJOR.MINOR.PATCH", out)

    def test_malformed_published_version_is_refused(self):
        self.directory_branch("refs/remotes/origin/directory", "0.2.0a", "published")
        rc, out = self.gate()
        self.assertEqual(rc, 1, out)
        self.assertIn("the published version 0.2.0a is not MAJOR.MINOR.PATCH", out)

    def test_manual_run_publishes_the_tag_main_points_at(self):
        rc, out = self.gate(event="workflow_dispatch", ref="refs/heads/main")
        self.assertEqual(rc, 0, out)
        self.assertIn("from v0.2.0 (%s)" % self.tagged, out)

    def test_manual_run_refused_once_main_moved_past_the_tag(self):
        self.move_main()
        rc, out = self.gate(event="workflow_dispatch", ref="refs/heads/main")
        self.assertEqual(rc, 1, out)
        self.assertIn("main has moved past v0.2.0", out)

    def test_manual_run_input_must_match_the_version(self):
        rc, out = self.gate(event="workflow_dispatch", ref="refs/heads/main", tag="v0.1.10")
        self.assertEqual(rc, 1, out)
        self.assertIn("does not match plugin.json version 0.2.0", out)

    def test_manual_run_must_start_from_main(self):
        rc, out = self.gate(event="workflow_dispatch", ref="refs/heads/side")
        self.assertEqual(rc, 1, out)
        self.assertIn("a manual run must start from main", out)

    def test_manual_run_input_must_be_a_tag(self):
        self.git("branch", "v0.2.0-branch")
        rc, out = self.gate(event="workflow_dispatch", ref="refs/heads/main", tag="v0.2.0; echo injected")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("\ninjected", out)


if __name__ == "__main__":
    unittest.main()
