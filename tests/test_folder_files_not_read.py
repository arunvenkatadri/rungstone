"""diff and review of two folders name every file they did not compare, and never read a comparison of nothing as
"no differences". The folders are written here for Rungstone.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ST = "PROGRAM Main\nVAR\n a : BOOL;\nEND_VAR\na := TRUE;\nEND_PROGRAM\n"
RUNG = "SOR 0 XIC(Start) OTE(Motor) EOR\nSOR 1 XIC(Stop) OTE(Lamp) EOR\n"


class FolderCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def folder(self, name, files):
        root = os.path.join(self.tmp, name)
        os.makedirs(root)
        for rel, text in files.items():
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
        return root

    def cli(self, *args):
        p = subprocess.run([sys.executable, "-m", "rungstone"] + list(args), cwd=ROOT, timeout=120,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.returncode, p.stdout.decode("utf-8")

    def both(self, old, new):
        """{command: (exit code, result, report)} for two folders given as {path: text}."""
        n = len(os.listdir(self.tmp))
        a, b = self.folder("old%d" % n, old), self.folder("new%d" % n, new)
        out = {}
        for cmd in ("diff", "review"):
            code, js = self.cli(cmd, a, b, "--json")
            out[cmd] = (code, json.loads(js), self.cli(cmd, a, b)[1])
        return out

    def named(self, res):
        return sorted((side, x["file"]) for side in ("old", "new") for x in (res.get("not_read") or {}).get(side) or [])


class NothingRead(FolderCase):
    def test_a_folder_that_holds_only_a_ladder_text_file(self):
        for cmd, (code, res, md) in self.both({"rungs.txt": RUNG}, {"rungs.txt": RUNG.replace("OTE(M", "OTL(M")}).items():
            with self.subTest(cmd):
                self.assertEqual((code, res["coverage"]["status"]), (3, "none"))
                self.assertEqual(self.named(res), [("new", "rungs.txt"), ("old", "rungs.txt")])
                self.assertIn("Nothing was analysed", md)
                self.assertIn("rungs.txt", md)
                self.assertIn("give the file itself", md)

    def test_two_empty_folders(self):
        for cmd, (code, res, md) in self.both({}, {}).items():
            with self.subTest(cmd):
                self.assertEqual((code, res["coverage"]["status"]), (3, "none"))
                self.assertIn("no file Rungstone reads", md)

    def test_the_same_unread_file_on_both_sides_is_still_nothing_read(self):
        for cmd, (code, res, md) in self.both({"rungs.txt": RUNG}, {"rungs.txt": RUNG}).items():
            with self.subTest(cmd):
                self.assertEqual((code, res["coverage"]["status"]), (3, "none"))
                self.assertIn("rungs.txt", md)


class FilesBesideTheProject(FolderCase):
    def test_a_changed_file_that_is_not_taken_is_named_and_coverage_is_partial(self):
        for cmd, (code, res, md) in self.both({"Main.st": ST, "sub/rungs.txt": RUNG, "Notes.md": "x"},
                                              {"Main.st": ST, "sub/rungs.txt": RUNG + "\n", "Notes.md": "x"}).items():
            with self.subTest(cmd):
                self.assertEqual((code, res["coverage"]["status"]), (1, "partial"))
                self.assertEqual(self.named(res), [("new", "sub/rungs.txt"), ("old", "sub/rungs.txt")])
                self.assertIn("sub/rungs.txt", md)

    def test_an_added_and_a_removed_file_are_named_on_their_side(self):
        for cmd, (code, res, _) in self.both({"Main.st": ST, "a.txt": RUNG}, {"Main.st": ST, "b.project": "y"}).items():
            with self.subTest(cmd):
                self.assertEqual((code, res["coverage"]["status"]), (1, "partial"))
                self.assertEqual(self.named(res), [("new", "b.project"), ("old", "a.txt")])

    def test_files_with_the_same_bytes_are_named_and_coverage_stays_complete(self):
        files = {"Main.st": ST, "rungs.txt": RUNG, "Notes.md": "x"}
        for cmd, (code, res, md) in self.both(files, files).items():
            with self.subTest(cmd):
                self.assertEqual((code, res["coverage"]["status"]), (0, "complete"))
                self.assertIn("Notes.md", md)
                self.assertIn("rungs.txt", md)

    def test_a_folder_that_is_never_searched_is_named(self):
        for cmd, (code, res, md) in self.both({"Main.st": ST, "_Libraries/x.library": "1"},
                                              {"Main.st": ST, "_Libraries/x.library": "2"}).items():
            with self.subTest(cmd):
                self.assertEqual((code, res["coverage"]["status"]), (0, "complete"))
                self.assertIn("_Libraries", md)

    def test_a_folder_with_only_plc_files_gives_no_new_words(self):
        for cmd, (code, res, md) in self.both({"Main.st": ST}, {"Main.st": ST}).items():
            with self.subTest(cmd):
                self.assertEqual((code, res["coverage"]["status"], res.get("not_read")), (0, "complete", None))
                self.assertNotIn("same bytes", md)
                self.assertNotIn("not searched", md)

    def test_a_new_project_against_an_empty_folder_is_all_added(self):
        for cmd, (code, res, md) in self.both({}, {"Main.st": ST}).items():
            with self.subTest(cmd):
                self.assertEqual(res["coverage"]["status"], "complete")
                self.assertIn("old folder holds no file Rungstone reads", md)


class GitMode(FolderCase):
    def test_a_changed_text_file_in_a_commit_is_named(self):
        root = self.folder("repo", {"Main.st": ST, "rungs.txt": RUNG})

        def git(*a):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com"] + list(a), cwd=root, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "a")
        with open(os.path.join(root, "rungs.txt"), "a") as f:
            f.write("SOR 2 XIC(a) OTE(b) EOR\n")
        for rev in (["HEAD"], None):
            if rev is None:
                git("commit", "-qam", "b")
                rev = ["HEAD~1", "HEAD"]
            for cmd in ("diff", "review"):
                with self.subTest(cmd=cmd, rev=rev):
                    code, md = self.cli(cmd, "--git", *(rev + ["--repo", root]))
                    self.assertEqual(code, 1)
                    self.assertIn("rungs.txt", md)


if __name__ == "__main__":
    unittest.main()
