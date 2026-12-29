"""diff, review and what-changed put every file of a folder or a repository in one of three classes, the same in folder
mode and git mode (docs/no-ai-mode.md, "Which files count"): no control project file, one that is not taken, one that
is compared. The files are written here for Rungstone.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import input_files  # noqa: E402

ST = "PROGRAM Main\nVAR\n a : BOOL;\nEND_VAR\na := TRUE;\nEND_PROGRAM\n"
RUNG = "SOR 0 XIC(Start) OTE(Motor) EOR\n"
IO = "Name,Address,Comment\nStart,I0.0,start button\n"
TIA = "Name;Path;Data Type;Logical Address;Comment\nStart;Default tag table;Bool;%M0.0;start\n"
IO_DE = "Symbol;Adresse;Datentyp;Kommentar\nXV101;%A0.0;BOOL;Ventil\n"
XIC = "XIC I:1/0 XIO I:1/1 OTE O:2/0\n"
COMMANDS = ("diff", "review", "what-changed")


def cli(*args):
    p = subprocess.run([sys.executable, "-m", "rungstone"] + list(args), cwd=ROOT, timeout=120,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout.decode("utf-8")


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, root, files):
        for rel, text in files.items():
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def make(self, old, new):
        """([OLD, NEW], [--git ...]) for two states of a project given as {path: text}."""
        top = tempfile.mkdtemp(dir=self.tmp)
        a, b, g = (os.path.join(top, n) for n in ("old", "new", "repo"))
        for d in (a, b, g):
            os.makedirs(d)
        self.write(a, old)
        self.write(b, new)

        def git(*args):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com"] + list(args), cwd=g, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        git("init", "-q")
        for files in (old, new):
            for n in os.listdir(g):
                if n != ".git":
                    p = os.path.join(g, n)
                    shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
            self.write(g, files)
            git("add", "-Af", ".")
            git("commit", "-qm", "x", "--allow-empty")
        return [a, b], ["--git", "HEAD~1", "HEAD", "--repo", g]

    def codes(self, old, new, *options):
        """{exit code} over the three commands, each with two folders and with two revisions."""
        folder, git = self.make(old, new)
        with ThreadPoolExecutor(3) as ex:
            return set(ex.map(lambda x: cli(x[0], *(x[1] + list(options)))[0],
                              [(c, m) for c in COMMANDS for m in (folder, git)]))


class ExitCodes(Case):
    def test_a_file_that_is_no_project_file_changes_nothing(self):
        old = {"Main.st": ST, "README.md": "a", ".DS_Store": "a", ".gitignore": "a", "doc/x.pdf": "a", "Main.st.bak": ST,
               "notes.txt": "Add a TON and a MOV.", "ci/run.py": "a", "_Boot/x.bin": "a",
               "gone.png": "a", ".github/x.yml": "a", "empty.txt": "", "LICENSE": "words"}
        new = dict((k, v if k == "Main.st" else v + "z") for k, v in old.items() if k != "gone.png")
        self.assertEqual(self.codes(old, dict(new, **{"added.docx": "x"})), {0})

    def test_a_project_file_that_is_not_taken_is_listed_when_it_differs(self):
        for name, a, b in (("rungs.txt", RUNG, RUNG + RUNG), ("io.csv", IO, IO + "Stop,I0.1,x\n"), ("rungs.txt", None, RUNG),
                           ("table.csv", "a,b\n1,2\n", "a,b\n1,3\n"), ("tags.csv", TIA, TIA.replace("M0.0", "M0.1")),
                           ("io.csv", IO_DE, IO_DE.replace("Ventil", "Klappe")), ("rungs.txt", XIC, XIC.replace("O:2/0", "O:2/1")),
                           ("io.txt", IO_DE, IO_DE.replace("Ventil", "Klappe")), 
                          
                           ("odd.xml", "<a>1</a>", "<a>2</a>"), ("x.project", "a", "b"), ("_Libraries/x.st", ST, ST + "\n"), ("x.hmiscreen", "a", "b")):
            with self.subTest(name, old=a is not None):
                old = {"Main.st": ST} if a is None else {"Main.st": ST, name: a}
                self.assertEqual(self.codes(old, {"Main.st": ST, name: b}), {1})
                self.assertEqual(self.codes(old, {"Main.st": ST, name: b}, "--exit-zero"), {1})

    def test_plc_source_in_a_folder_with_rungstones_name(self):
        for name in (".rungstone/x.st", "sub/.rungstone/x.st"):
            self.assertEqual(self.codes({"Main.st": ST, name: ST}, {"Main.st": ST, name: ST.replace("TRUE", "FALSE")}), {1})

    def test_the_same_file_that_is_not_taken_changes_nothing(self):
        files = {"Main.st": ST, "rungs.txt": RUNG, "io.csv": IO, "x.project": "a", "README.md": "a"}
        self.assertEqual(self.codes(files, files), {0})

    def test_nothing_readable_on_either_side(self):
        for old, new in (({"README.md": "a"}, {"README.md": "b"}), ({"r.txt": RUNG}, {"r.txt": RUNG + RUNG}),
                         ({"r.txt": RUNG}, {"r.txt": RUNG}), ({}, {})):
            with self.subTest(sorted(old)):
                self.assertEqual(self.codes(old, new), {3})
                self.assertEqual(self.codes(old, new, "--exit-zero"), {3})

    def test_exit_zero_hides_a_change_only(self):
        a, b = {"Main.st": ST}, {"Main.st": ST.replace("TRUE", "FALSE")}
        self.assertEqual(self.codes(a, b, "--exit-zero"), {0})


class Reports(Case):
    def test_the_report_says_what_a_text_file_was_taken_as(self):
        for args in self.make({"Main.st": ST, "r.txt": RUNG, "n.txt": "hello"}, {"Main.st": ST, "r.txt": RUNG * 2, "n.txt": "bye"}):
            for cmd in COMMANDS:
                with self.subTest(cmd=cmd, mode=args[0] == "--git"):
                    md = cli(cmd, *args)[1]
                    self.assertIn("taken as ladder text", md)
                    self.assertRegex(md, r"no control project files[^\n]*n\.txt")

    def test_a_text_no_reader_knows_is_named_when_it_changed(self):
        a, b = {"Main.st": ST, "n.txt": "hello", "same.txt": "x"}, {"Main.st": ST, "n.txt": "bye", "same.txt": "x", "new.txt": "y"}
        for args in self.make(a, b):
            for cmd in COMMANDS:
                with self.subTest(cmd=cmd, mode=args[0] == "--git"):
                    md = cli(cmd, *args)[1]
                    line = next((x for x in md.splitlines() if "Text files that changed" in x), "")
                    self.assertIn("n.txt", line)
                    self.assertIn("new.txt", line)
                    self.assertNotIn("same.txt", line)

    def test_a_table_no_reader_takes_is_not_said_to_be_readable(self):
        for text, kind in ((TIA, "a PLC tag table"), (IO_DE, "an I/O list"), ("a,b\n1,2\n", "a table no reader recognises")):
            for cmd in COMMANDS:
                with self.subTest(cmd=cmd, kind=kind):
                    md = cli(cmd, *self.make({"Main.st": ST, "t.csv": text}, {"Main.st": ST, "t.csv": text + "x\n"})[0])[1]
                    self.assertIn("taken as " + kind, md)
                    self.assertNotIn("give the file itself", md)

    def test_a_long_list_of_ignored_files_is_short(self):
        args = self.make({"Main.st": ST}, dict({"Main.st": ST}, **dict(("d%02d.md" % i, "x") for i in range(40))))[0]
        res = json.loads(cli("diff", *(args + ["--json"]))[1])
        self.assertEqual(len(res["ignored_files"]), 40)
        self.assertIn("and 28 more", " ".join(res["not_compared"]))


class Exclude(Case):
    def test_a_path_left_out_is_named_and_not_compared(self):
        old = {"Main.st": ST, "sub/Other.st": ST.replace("Main", "Other"), "r.txt": RUNG}
        new = {"Main.st": ST, "sub/Other.st": ST.replace("Main", "Other").replace("TRUE", "FALSE"), "r.txt": RUNG * 2}
        self.assertEqual(self.codes(old, new), {1})
        self.assertEqual(self.codes(old, new, "--exclude", "sub", "--exclude", "*.txt"), {0})
        for args in self.make(old, new):
            for cmd in COMMANDS:
                with self.subTest(cmd=cmd, mode=args[0] == "--git"):
                    md = cli(cmd, *(args + ["--exclude", "sub/*", "--exclude", "*.txt"]))[1]
                    self.assertIn("left out with --exclude", md)
                    self.assertIn("sub/Other.st", md)
                    self.assertIn("matches no file", cli(cmd, *(args + ["--exclude", "nosuch"]))[1])

    def test_a_type_that_holds_a_safety_type_of_a_file_left_out_stays_withheld(self):
        types = {"Main.st": ST, "S.st": "TYPE T_Safe : STRUCT\n a : SAFEBOOL;\nEND_STRUCT;\nEND_TYPE\n",
                 "U.st": "TYPE T_Line : STRUCT\n s : T_Safe;\n secretMember : INT;\nEND_STRUCT;\nEND_TYPE\n"}
        new = dict(types, **{"U.st": types["U.st"].replace("secretMember : INT", "secretMember : DINT")})
        for args in self.make(types, new):
            for cmd in COMMANDS:
                with self.subTest(cmd=cmd, mode=args[0] == "--git"):
                    self.assertNotIn("secretMember", cli(cmd, *(args + ["--exclude", "S.st", "--json"]))[1])

    def test_patterns(self):
        for name, pattern, hit in (("a/b/c.st", "b", True), ("a/b/c.st", "a/b", True), ("a/b/c.st", "a/*.st", True),
                                   ("a/b/c.st", "**/c.st", True), ("c.st", "**/c.st", True), ("a/b/c.st", "*.st", True),
                                   ("a/b/c.st", "./a/", True), ("a/b/c.st", "b/c.st", False), ("ab/c.st", "a", False)):
            self.assertEqual(input_files.excluded(name, input_files.clean([pattern])), hit, (name, pattern))


if __name__ == "__main__":
    unittest.main()
