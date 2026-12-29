"""change_report.py and `rungstone what-changed`: one review report of a change between two exports.

python3 -m unittest discover -s tests -p 'test_change_report.py'
"""
import contextlib
import hashlib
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
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
sys.path.insert(0, ROOT)
sys.path.insert(0, SCRIPTS)

from rungstone import cli, netguard  # noqa: E402
import change_report as cr  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
BEFORE = os.path.join(FIX, "ai_change", "before")
AFTER = os.path.join(FIX, "ai_change", "after")
ESTOP = os.path.join(FIX, "estop", "Conveyor_Cell.L5X")
HAS_GIT = shutil.which("git") is not None
# claims the report must never make about a change
CLAIMS = re.compile(r"(?i)\b(?:verified|certified|validated|approved|guaranteed|compliant|safe|looks good|"
                    r"production-ready|passe[sd])\b")


def tree_hashes(*folders):
    out = {}
    for folder in folders:
        for dp, _, fns in os.walk(folder):
            for f in fns:
                p = os.path.join(dp, f)
                with open(p, "rb") as fh:
                    out[p] = hashlib.sha256(fh.read()).hexdigest()
    return out


def script(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cr.main(list(argv))
    return out.getvalue()


def rs(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid")
    subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, env=env)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rungstone-change-test-")
        self.seen = len(netguard.attempts())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.assertEqual(netguard.attempts()[self.seen:], [])

    def report(self, *inputs, svg=True):
        md, js = os.path.join(self.tmp, "r.md"), os.path.join(self.tmp, "r.json")
        argv = list(inputs) + ["--md", md, "-o", js]
        if svg:
            argv += ["--svg-dir", os.path.join(self.tmp, "drawings")]
        script(*argv)
        with open(md, encoding="utf-8") as f:
            text = f.read()
        with open(js, encoding="utf-8") as f:
            return json.load(f), text


class MixedChange(Base):
    """The press-cell fixture: textual (ST) and graphical (LD) changes, tag and type changes, a binary project
    archive, an HMI file and a TwinCAT native ladder POU."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="rungstone-change-mixed-")
        cls.before_hashes = tree_hashes(BEFORE, AFTER)
        md, js = os.path.join(cls.dir, "r.md"), os.path.join(cls.dir, "r.json")
        script(BEFORE, AFTER, "--md", md, "-o", js, "--svg-dir", os.path.join(cls.dir, "drawings"))
        with open(js, encoding="utf-8") as f:
            cls.r = json.load(f)
        with open(md, encoding="utf-8") as f:
            cls.md = f.read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_inputs_not_modified(self):
        self.assertEqual(tree_hashes(BEFORE, AFTER), self.before_hashes)

    def test_attention_first_and_names_interlocks(self):
        att = " ".join(a["where"] + " " + a["why"] for a in self.r["attention"])
        for name in ("GVL.bGuardInterlock", "GVL.bDoorClosed", "GVL.bJogCmd"):
            self.assertIn(name, att)
        heads = [l for l in self.md.splitlines() if l.startswith("## ")]
        self.assertEqual(heads[:4], ["## Needs the engineer's attention", "## Could not read or compare",
                                     "## Textual logic changes", "## Graphical logic changes"])

    def test_textual_and_graphical(self):
        tx = [c["routine"] for c in self.r["logic"]["textual"]]
        gr = [c["routine"] for c in self.r["logic"]["graphical"]]
        self.assertEqual(tx, ["PRG_Press"])
        self.assertEqual(sorted(gr), ["FB_Lamp_LD", "LD_Infeed"])
        ld = next(c for c in self.r["logic"]["graphical"] if c["routine"] == "LD_Infeed")
        d = ld["graph"][0]
        self.assertEqual([e["element"] for e in d["elements"]["added"]], ["contact GVL.bJogCmd"])
        self.assertEqual([e["element"] for e in d["elements"]["removed"]], ["contact GVL.bGuardInterlock"])
        # the before and after drawing exists and the Markdown links it relative to the report
        self.assertTrue(os.path.isfile(d["svg"]))
        with open(d["svg"], encoding="utf-8") as f:
            self.assertIn("<svg", f.read(400))
        self.assertIn("](drawings/diff_LD_Infeed_1.svg)", self.md)
        self.assertIn("T#5S", self.md)
        self.assertIn("- 2: GVL.bPressDown := GVL.bCycleStart AND GVL.bDoorClosed", self.md)

    def test_tags_and_data(self):
        added = sorted(t["name"] for t in self.r["data"]["tags"]["added"])
        self.assertEqual(added, ["bAiTestMode", "bJogCmd"])
        members = self.r["data"]["data_types"]["changed"][0]["members"]
        self.assertEqual(members, [{"name": "iStrokes", "old": "INT", "new": "SINT"}])
        self.assertTrue(any("bAiTestMode : BOOL := TRUE" in l["text"] for d in self.r["data"]["declarations"]
                            for h in d["hunks"] for l in h["new"]))

    def test_reach(self):
        rr = self.r["reach"]
        self.assertEqual(sorted(o["tag"] for o in rr["outputs_written"]), ["GVL.bInfeedMotor", "GVL.bPressDown"])
        press = next(a for a in rr["affects"] if a["tag"] == "GVL.bPressDown")
        # readers of this GVL member only, not of every other member of the GVL. The dependency map files a
        # qualified global (GVL.bPressDown) under the variable itself (PR #30), so its readers are listed as they
        # are: line 1 (tDwell IN) and line 3 (NOT GVL.bPressDown), and not line 2, which only writes it
        self.assertEqual(press["read_by"], ["PRG_Press line 1", "PRG_Press line 3"])

    def test_gaps_never_silent(self):
        g = self.r["gaps"]
        not_read = dict((x["what"], x) for x in g if x["kind"] == "not_read")
        self.assertIn("Press_Cell.project", not_read)
        self.assertIn("Press_HMI_Screen.xml", not_read)
        self.assertEqual(not_read["Press_Cell.project"]["bytes"], "differ")
        self.assertIn("Export it from the vendor IDE", not_read["Press_Cell.project"]["why"])
        partly = [x for x in g if x["kind"] == "partly_read"]
        self.assertTrue(any(x["what"] == "FB_Lamp_LD" and "fingerprint" in x["why"] for x in partly))
        self.assertTrue(any(x["kind"] == "never_compared" for x in g))
        self.assertEqual(self.r["summary"]["gaps"]["not_read"], 2)
        # every gap is in the Markdown
        section = self.md.split("## Could not read or compare", 1)[1].split("## Textual logic changes", 1)[0]
        for x in g:   # as the report shows it: the reason whole, as a code span; a never-compared sentence of
            # Rungstone's own (mt.Own, which the JSON read here does not carry) as text
            if x["kind"] == "never_compared":
                self.assertTrue("- " + x["why"] in section or "- " + cr.mt.code(x["why"]) in section, x["why"])
            else:
                self.assertIn(cr.mt.code(x["why"]), section)
        # a never-compared sentence that quotes file names and a reader's reason (main #62) is not Rungstone's own
        # words: code
        quoting = [x["why"] for x in g if x["kind"] == "never_compared" and x["why"].startswith("Part of the project")]
        self.assertEqual(len(quoting), 1)
        self.assertIn("- " + cr.mt.code(quoting[0]) + "\n", section)
        status = dict((x["path"], x["status"]) for x in self.r["inputs"] if x["side"] == "after")
        self.assertEqual(status, {"FB_Lamp_LD.TcPOU": "partly read", "Press_Cell.project": "not read",
                                  "Press_Cell_PLCopen.xml": "read", "Press_HMI_Screen.xml": "not read"})

    def test_questions_and_no_claims(self):
        self.assertGreaterEqual(self.r["summary"]["questions"], 10)
        self.assertIn("traced by reading, not simulated or hardware-tested", self.md)
        hits = [l for l in self.md.splitlines() if CLAIMS.search(l)]
        self.assertEqual(hits, [])


class Unsupported(Base):
    def test_only_unreadable_files(self):
        b, a = os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a")
        os.makedirs(b)
        os.makedirs(a)
        for d, n in ((b, 1), (a, 2)):
            with open(os.path.join(d, "Line.ACD"), "w") as f:
                f.write("stand-in for a binary project, revision %d\n" % n)
            with open(os.path.join(d, "Screen.xml"), "w") as f:
                f.write("<Display rev='%d'/>\n" % n)
            with open(os.path.join(d, "notes.docx"), "w") as f:
                f.write("same\n")
        r, md = self.report(b, a)
        self.assertFalse(r["summary"]["changed"])
        nr = dict((x["what"], x) for x in r["gaps"] if x["kind"] == "not_read")
        self.assertEqual(sorted(nr), ["Line.ACD", "Screen.xml"])
        self.assertEqual([x["file"] for x in r["ignored_files"]], ["notes.docx"])
        self.assertEqual(nr["Line.ACD"]["bytes"], "differ")
        self.assertIn("No differences in what Rungstone compares", md)
        self.assertIn("Line.ACD", md)
        # the command line says so: nothing on either side could be read
        code, out, err = rs("what-changed", b, a)
        self.assertEqual(code, 3, err)
        self.assertIn("Nothing was analysed", out)
        self.assertIn("## Could not read or compare", out)

    def test_file_only_on_one_side(self):
        b, a = os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a")
        shutil.copytree(BEFORE, b)
        shutil.copytree(AFTER, a)
        os.remove(os.path.join(b, "Press_HMI_Screen.xml"))
        r, _ = self.report(b, a, svg=False)
        x = next(g for g in r["gaps"] if g["what"] == "Press_HMI_Screen.xml")
        self.assertEqual((x["side"], x["bytes"]), ("after", "only after"))
        self.assertFalse(r["drawings_written"])

    def test_iec61499_ecc_listed(self):
        def fbt(path, dest):
            with open(path, "w") as f:
                f.write('<?xml version="1.0"?>\n<FBType Name="FB_Fill"><InterfaceList><EventInputs><Event Name="REQ"/>'
                        '</EventInputs></InterfaceList><BasicFB><ECC><ECState Name="START"/><ECState Name="RUN"/>'
                        '<ECTransition Source="START" Destination="%s" Condition="REQ"/></ECC>'
                        '<Algorithm Name="ALG"><ST Text="Q := TRUE;"/></Algorithm></BasicFB></FBType>\n' % dest)
        b, a = os.path.join(self.tmp, "b.fbt"), os.path.join(self.tmp, "a.fbt")
        fbt(b, "RUN")
        fbt(a, "START")
        r, _ = self.report(b, a, svg=False)
        x = next(g for g in r["gaps"] if g["what"] == "FB_Fill")
        self.assertEqual(x["kind"], "partly_read")
        self.assertIn("differ between before and after", x["why"])


class Safety(Base):
    def test_safety_logic_excluded_and_called_out(self):
        r, md = self.report(ESTOP, ESTOP, svg=False)
        self.assertTrue(any(g["kind"] == "safety_excluded" and g["what"] == "SafetyProgram" for g in r["gaps"]))
        # the same file on both sides: the fingerprint says the safety program did not change
        self.assertFalse(any(a["where"] == "SafetyProgram" for a in r["attention"]))
        # nothing of the safety program's logic is in the report
        for text in ("DCS(", "S_EStop_Ctrl", "EStop_Ch_A", "Dual-channel"):
            self.assertNotIn(text, md)

    def test_changed_safety_logic_is_flagged_without_reading_it(self):
        with open(ESTOP, encoding="utf-8") as f:
            src = f.read()
        b, a = os.path.join(self.tmp, "b.L5X"), os.path.join(self.tmp, "a.L5X")
        with open(b, "w", encoding="utf-8") as f:
            f.write(src)
        with open(a, "w", encoding="utf-8") as f:
            f.write(src.replace("XIC(S_EStop_Ctrl.O1)OTE(S_EStop_OK);", "OTE(S_EStop_OK);"))
        r, md = self.report(b, a, svg=False)
        self.assertTrue(r["summary"]["changed"])
        why = " ".join(x["why"] for x in r["attention"] if x["where"] == "SafetyProgram")
        self.assertIn("fingerprint differs", why)
        for text in ("XIC(S_EStop_Ctrl.O1)", "OTE(S_EStop_OK)"):
            self.assertNotIn(text, md)

    def test_twinsafe_file_bytes(self):
        b, a = pair(self.tmp, {"Safety.sal": b"\x01\x02safety v1"}, {"Safety.sal": b"\x01\x02safety v2"})
        r, _ = self.report(b, a, svg=False)
        g = next(x for x in r["gaps"] if x["what"] == "Safety.sal")
        self.assertEqual((g["kind"], g["bytes"]), ("safety_excluded", "differ"))
        self.assertIn("Safety.sal", r["attention"][0]["why"])


def pair(tmp, before, after):
    """Write two export folders from {relative path: text or bytes}; returns (before, after)."""
    out = []
    for side, files in (("b", before), ("a", after)):
        root = os.path.join(tmp, side)
        os.makedirs(root, exist_ok=True)
        for rel, content in files.items():
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(content if isinstance(content, bytes) else content.encode("utf-8"))
        out.append(root)
    return tuple(out)


def st(body, decl=""):
    return ("PROGRAM Main\nVAR\n  xStart : BOOL;\n  xGuard : BOOL;\n  xILK_Ok : BOOL;\n  xEStp : BOOL;\n"
            "  xMotor : BOOL;\n%sEND_VAR\n%s\nEND_PROGRAM\n" % (decl, body))


# the parts of a real git directory: HEAD, objects and refs
GIT_DIR = {".git/HEAD": "ref: refs/heads/main\n", ".git/objects/info/packs": "", ".git/refs/heads/main": "0" * 40 + "\n"}
GUARDED = "xMotor := xStart AND xGuard AND NOT xEStp;\n"
UNGUARDED = "xMotor := xStart AND NOT xEStp;\n"


class NothingSkippedSilently(Base):
    """Every file in the inputs is compared, or listed as not compared with whether its bytes changed."""

    def attention_text(self, r):
        return " ".join("%s %s" % (x["where"], x["why"]) for x in r["attention"])

    def test_hidden_folder_and_hidden_file_are_compared(self):
        for rel in (".old/Main.st", ".Main.st"):
            b, a = pair(os.path.join(self.tmp, rel.replace("/", "_")), {rel: st(GUARDED)}, {rel: st(UNGUARDED)})
            r, _ = self.report(b, a, svg=False)
            self.assertIn("xGuard", self.attention_text(r), rel)
            self.assertEqual(r["summary"]["textual_routines_changed"], 1, rel)

    def test_library_and_boot_folders_are_listed_with_bytes(self):
        for rel in ("_Libraries/Main.st", "_Boot/Main.st"):
            b, a = pair(os.path.join(self.tmp, rel.split("/")[0]), {rel: st(GUARDED)}, {rel: st(UNGUARDED)})
            r, md = self.report(b, a, svg=False)
            g = next(x for x in r["gaps"] if x["what"] == rel)
            self.assertEqual((g["kind"], g["bytes"]), ("not_read", "differ"), rel)
            self.assertIn(rel, self.attention_text(r))
            self.assertTrue(cli.report_has_findings(r), rel)
            self.assertIn("did not compare", md)

    def test_git_folder_summarised_and_folder_links_listed(self):
        b, a = pair(self.tmp, dict(GIT_DIR, **{"Main.st": st(GUARDED), ".git/HEAD": "ref: a\n"}),
                    dict(GIT_DIR, **{"Main.st": st(GUARDED), ".git/HEAD": "ref: b\n"}))
        target = os.path.join(self.tmp, "elsewhere")
        os.makedirs(target)
        with open(os.path.join(target, "Other.st"), "w") as f:
            f.write(st(GUARDED))
        try:
            os.symlink(target, os.path.join(a, "linked"))
        except (OSError, NotImplementedError):
            self.skipTest("no folder links here")
        r, _ = self.report(b, a, svg=False)
        whats = dict((x["what"], x) for x in r["gaps"])
        self.assertEqual(whats[".git/"]["bytes"], "differ")
        self.assertIn("linked/", whats)
        self.assertIn("not followed", whats["linked/"]["why"])

    def test_unreadable_file_is_listed(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root reads every file")
        b, a = pair(self.tmp, {"Main.st": st(GUARDED)}, {"Main.st": st(GUARDED)})
        os.chmod(os.path.join(a, "Main.st"), 0)
        try:
            r, _ = self.report(b, a, svg=False)
        finally:
            os.chmod(os.path.join(a, "Main.st"), 0o644)
        g = next(x for x in r["gaps"] if x["what"] == "Main.st")
        self.assertEqual(g["bytes"], "unknown")
        self.assertRegex(g["why"], "(?i)could not be opened.*permission")

    def test_own_and_git_folders_stay_out_of_attention(self):
        b, a = pair(self.tmp, dict(GIT_DIR, **{"Main.st": st(GUARDED), ".git/HEAD": "ref: a\n"}),
                    dict(GIT_DIR, **{"Main.st": st(GUARDED), ".git/HEAD": "ref: b\n",
                                     ".rungstone/reports/r.md": "# old report\n", cr.STATE_MARKER: "{}\n"}))
        r, _ = self.report(b, a, svg=False)
        whats = dict((x["what"], x) for x in r["gaps"])
        self.assertEqual(whats[".git/"]["bytes"], "differ")
        self.assertIn(".rungstone/", whats)
        self.assertEqual(r["attention"], [])
        # a user's own file next to them still reaches attention
        with open(os.path.join(a, "notes.L5K"), "w") as f:
            f.write("x\n")
        r, _ = self.report(b, a, svg=False)
        self.assertIn("notes.L5K", " ".join(x["why"] for x in r["attention"]))
        self.assertNotIn(".rungstone/", " ".join(x["why"] for x in r["attention"]))

    def test_folders_named_like_state_or_git_are_user_content(self):
        for rel in (".rungstone/Main.st", "src/.rungstone/logic/Main.st", "lib/.git/Main.st"):
            b, a = pair(os.path.join(self.tmp, rel.replace("/", "_")), {rel: st(GUARDED)}, {rel: st(UNGUARDED)})
            r, _ = self.report(b, a, svg=False)
            self.assertIn("xGuard", " ".join(x["why"] for x in r["attention"]), rel)
            self.assertEqual(r["summary"]["textual_routines_changed"], 1, rel)

    def test_new_pou_writing_an_interlock_name(self):
        b, a = pair(self.tmp, {"Main.st": st(GUARDED)},
                    {"Main.st": st(GUARDED), "Extra.st": "PROGRAM Extra\nxGuard := TRUE;\nEND_PROGRAM\n"})
        r, _ = self.report(b, a, svg=False)
        self.assertIn("`Extra` was added; it writes `xGuard`", " ".join(x["why"] for x in r["attention"]))

    def test_plc_files_in_marked_or_git_folders_are_compared(self):
        marker = '{"schema": "rungstone/state-marker@1"}\n'
        for name, before, after in (
                ("marker", {".rungstone/Main.st": st(GUARDED), cr.STATE_MARKER: marker},
                 {".rungstone/Main.st": st(UNGUARDED), cr.STATE_MARKER: marker}),
                ("git", dict(GIT_DIR, **{".git/Main.st": st(GUARDED)}), dict(GIT_DIR, **{".git/Main.st": st(UNGUARDED)}))):
            b, a = pair(os.path.join(self.tmp, name), before, after)
            r, _ = self.report(b, a, svg=False)
            self.assertIn("xGuard", " ".join(x["why"] for x in r["attention"]), name)

    def test_report_written_under_state_folder_marks_it(self):
        b, a = pair(self.tmp, {"Main.st": st(GUARDED)}, {"Main.st": st(GUARDED)})
        md = os.path.join(a, ".rungstone", "reports", "r.md")
        script(b, a, "--md", md, "-o", os.path.join(a, ".rungstone", "r.json"))
        self.assertTrue(os.path.isfile(os.path.join(a, cr.STATE_MARKER)))
        # the rerun keeps its own earlier report out of the comparison and out of attention
        r, _ = self.report(b, a, svg=False)
        self.assertEqual(r["attention"], [])
        self.assertIn(".rungstone/", [x["what"] for x in r["gaps"]])
        # only the input's own top-level state folder may be written into
        with self.assertRaises(SystemExit):
            script(b, a, "--md", os.path.join(a, "src", ".rungstone", "r.md"))

    def test_dotfile_wording(self):
        b, a = pair(self.tmp, {".gitattributes": "*.st text\n"}, {".gitattributes": "*.st binary\n"})
        r, _ = self.report(b, a, svg=False)
        self.assertFalse([x for x in r["gaps"] if x["what"] == ".gitattributes"])   # no project file: named, no gap
        self.assertEqual([x["file"] for x in r["ignored_files"]], [".gitattributes"])
        self.assertEqual(r["attention"], [])

    def test_other_extensions_listed_with_bytes(self):
        b, a = pair(self.tmp, {"Main.L5K": "CONTROLLER a\n", ".hmi.csv": "Name,Address,Comment\na,I0.1,x\n"},
                    {"Main.L5K": "CONTROLLER b\n", ".hmi.csv": "Name,Address,Comment\na,I0.2,x\n"})
        r, _ = self.report(b, a, svg=False)
        for name in ("Main.L5K", ".hmi.csv"):
            g = next(x for x in r["gaps"] if x["what"] == name)
            self.assertEqual(g["bytes"], "differ", name)

    def test_latin1_source_is_compared(self):
        b, a = pair(self.tmp, {"Main.st": st("(* Fühler *)\n" + GUARDED).encode("cp1252")},
                    {"Main.st": st("(* Fühler *)\n" + UNGUARDED).encode("cp1252")})
        r, _ = self.report(b, a, svg=False)
        self.assertIn("xGuard", self.attention_text(r))

    def test_global_variable_list_as_text(self):
        b, a = pair(self.tmp, {"GVL.st": "VAR_GLOBAL\n  xBypass : BOOL := FALSE;\nEND_VAR\n"},
                    {"GVL.st": "VAR_GLOBAL\n  xBypass : BOOL := TRUE;\nEND_VAR\n"})
        r, _ = self.report(b, a, svg=False)
        self.assertEqual(r["summary"]["declarations_changed"], 1)
        self.assertIn("xBypass", self.attention_text(r))

    def test_same_name_in_two_files_is_kept_apart(self):
        b, a = pair(self.tmp, {"x/Main.st": st(GUARDED), "y/Main.st": st(GUARDED)},
                    {"x/Main.st": st(GUARDED), "y/Main.st": st(UNGUARDED)})
        r, _ = self.report(b, a, svg=False)
        self.assertEqual([c["routine"] for c in r["logic"]["textual"]], ["Main [y/Main.st]"])


class StructuredTextDeclarations(Base):
    def question_text(self, r):
        return " ".join(q["question"] for q in r["questions"])

    def test_initial_value_constant_and_timer_preset(self):
        cases = [
            ("  xBypass : BOOL := FALSE;\n", "  xBypass : BOOL := TRUE;\n", "`xBypass` changed (FALSE -> TRUE)"),
            ("END_VAR\nVAR CONSTANT\n  MAX_P : INT := 100;\n", "END_VAR\nVAR CONSTANT\n  MAX_P : INT := 900;\n",
             "`MAX_P` changed (100 -> 900)"),
            ("  tDelay : TON := (PT := T#2S);\n", "  tDelay : TON := (PT := T#200S);\n", "T#200S"),
        ]
        for i, (old, new, want) in enumerate(cases):
            b, a = pair(os.path.join(self.tmp, str(i)), {"Main.st": st(GUARDED, old)}, {"Main.st": st(GUARDED, new)})
            r, md = self.report(b, a, svg=False)
            self.assertTrue(r["summary"]["changed"], want)
            self.assertEqual(r["summary"]["declarations_changed"], 1, want)
            self.assertIn(want, self.question_text(r))


class StructuredTextAttention(Base):
    """Structured text gets the attention ladder gets: inversions, AND to OR, overriding and constant writes."""

    def check(self, before, after, *want):
        b, a = pair(self.tmp, {"Main.st": st(before)}, {"Main.st": st(after)})
        r, md = self.report(b, a, svg=False)
        text = " ".join(x["why"] for x in r["attention"])
        for w in want:
            self.assertIn(w, text)
        self.assertIn("This list comes from names and rules", md)
        return r

    def test_inversion(self):
        base = "xMotor := xStart AND xILK_Ok AND NOT xEStp;\n"
        self.check(base, base.replace("AND xILK_Ok", "AND NOT xILK_Ok"), "`xILK_Ok` is now read inverted")
        shutil.rmtree(self.tmp)
        os.makedirs(self.tmp)
        self.check(base, base.replace("NOT xEStp", "xEStp"), "`xEStp` is now read without NOT")

    def test_and_to_or(self):
        base = "xMotor := xStart AND xILK_Ok;\n"
        self.check(base, base.replace("AND xILK_Ok", "OR xILK_Ok"), "now joined with OR instead of AND", "`xILK_Ok`")

    def test_overriding_write(self):
        base = "xMotor := xStart AND xILK_Ok AND NOT xEStp;\n"
        self.check(base, base + "xMotor := xStart;\n", "`xMotor` is now assigned on more than one top-level line")

    def test_constant_write(self):
        base = "xMotor := xStart AND xILK_Ok;\n"
        self.check(base, "xILK_Ok := TRUE;\n" + base, "`xILK_Ok` is now set to the constant TRUE")

    def report_for(self, before, after, decl=""):
        b, a = pair(self.tmp, {"Main.st": st(before, decl)}, {"Main.st": st(after, decl)})
        return self.report(b, a, svg=False)

    def test_branch_code_does_not_bury_a_real_inversion(self):
        decl = "  iStep : INT;\n  iCnt : INT;\n  xV1 : BOOL;\n  xV2 : BOOL;\n  xK1 : BOOL;\n"
        before = "CASE iStep OF\n 0: IF xStart THEN iStep := 10; END_IF;\nEND_CASE;\nxMotor := xStart AND xK1;\n"
        after = ("CASE iStep OF\n 0: IF xStart THEN iStep := 10; END_IF;\n 10: xV1 := TRUE;\n     xV2 := FALSE;\n"
                 "     iCnt := 0;\n     IF xStart THEN iStep := 20; END_IF;\n 20: xV1 := FALSE;\n     xV2 := TRUE;\n"
                 "     iCnt := 1;\n     IF xStart THEN iStep := 0; END_IF;\nEND_CASE;\nxMotor := xStart AND NOT xK1;\n")
        r, _ = self.report_for(before, after, decl)
        self.assertIn("`xK1` is now read inverted", r["attention"][0]["why"])
        text = " ".join(x["why"] for x in r["attention"])
        self.assertNotIn("constant", text)
        self.assertNotIn("more than one line", text)

    def test_if_else_and_loop_assignments_are_not_overrides(self):
        decl = "  i : INT;\n  a : ARRAY[0..9] OF INT;\n"
        r, _ = self.report_for("xMotor := FALSE;\n", "IF i > 0 THEN\n  xMotor := TRUE;\nELSE\n  xMotor := FALSE;\n"
                               "END_IF;\nFOR i := 0 TO 9 DO\n  a[i] := 0;\nEND_FOR;\n", decl)
        qs = " ".join(q["question"] for q in r["questions"])
        self.assertNotIn("constant", qs)
        self.assertNotIn("more than one line", qs)

    def test_counter_reset_is_not_a_constant_condition(self):
        r, _ = self.report_for("xMotor := xStart;\n", "xMotor := xStart;\niCnt := 0;\n", "  iCnt : INT;\n")
        self.assertNotIn("constant", " ".join(q["question"] for q in r["questions"]))

    def test_inversion_on_two_lines_and_compare_with_false(self):
        decl = "  xK1 : BOOL;\n  xN : BOOL;\n"
        r, _ = self.report_for("xMotor := xStart AND xK1;\nxN := xK1;\n",
                               "xMotor := xStart AND NOT xK1;\nxN := NOT xK1;\n", decl)
        self.assertIn("`xK1` is now read inverted", " ".join(x["why"] for x in r["attention"]))
        shutil.rmtree(self.tmp)
        os.makedirs(self.tmp)
        r, _ = self.report_for("xMotor := xStart AND xK1;\n", "xMotor := xStart AND xK1 = FALSE;\n", decl)
        self.assertIn("`xK1` is now read inverted", " ".join(x["why"] for x in r["attention"]))

    def test_branch_write_after_a_guarded_write(self):
        decl = "  xMaint : BOOL;\n"
        for after in ("IF xMaint THEN\n  xMotor := TRUE;\nEND_IF;\n", "IF xMaint THEN xMotor := TRUE; END_IF;\n"):
            r, _ = self.report_for(GUARDED, GUARDED + after, decl)
            why = " ".join(x["why"] for x in r["attention"])
            self.assertIn("`xMotor` is now written again", why, after)
            shutil.rmtree(self.tmp)
            os.makedirs(self.tmp)

    def test_multi_line_comment_does_not_hide_top_level_writes(self):
        for cm in ("(* run it\n   if held *)\n", "(* runs\n   while held *)\n", "(* in\n   case of fault *)\n",
                   "(* outer (* nested\n if *) still comment\n for *)\n", "/* SCL\n   repeat */\n",
                   "{attribute 'if'}\n", "s := 'IF';\n", "// if\n"):
            r, _ = self.report_for(cm + GUARDED, cm + GUARDED + "xMotor := xStart;\n", "  s : STRING;\n")
            self.assertIn("more than one top-level line", " ".join(x["why"] for x in r["attention"]), cm)
            shutil.rmtree(self.tmp)
            os.makedirs(self.tmp)
            r, _ = self.report_for(cm + GUARDED, cm + "xILK_Ok := TRUE;\n" + GUARDED, "  s : STRING;\n")
            self.assertIn("set to the constant TRUE", " ".join(x["why"] for x in r["attention"]), cm)
            shutil.rmtree(self.tmp)
            os.makedirs(self.tmp)

    def test_short_names_match_words_not_letters(self):
        decl = "  rMilkFlow : REAL;\n  iLastPart : INT;\n  xFirstPass : BOOL;\n"
        r, _ = self.report_for("rMilkFlow := 1.0;\niLastPart := 1;\nxFirstPass := xStart;\n",
                               "rMilkFlow := 2.0;\niLastPart := 2;\nxFirstPass := xStart;\n", decl)
        self.assertEqual(r["attention"], [])

    def test_no_target_wording(self):
        r, _ = self.report_for("xMotor := xStart\n  AND xILK_Ok;\n", "xMotor := xStart\n  AND NOT xILK_Ok;\n")
        text = " ".join(q["question"] for q in r["questions"])
        self.assertIn("`xILK_Ok` is now read inverted", text)
        self.assertNotIn("writes the logic here", text)


class ReadOnly(Base):
    def test_refuses_to_write_into_an_input_folder(self):
        b, a = os.path.join(self.tmp, "b"), os.path.join(self.tmp, "a")
        shutil.copytree(BEFORE, b)
        shutil.copytree(AFTER, a)
        before = tree_hashes(b, a)
        for flag, target in (("--md", os.path.join(a, "r.md")), ("-o", os.path.join(b, "sub", "r.json")),
                             ("--svg-dir", os.path.join(a, "drawings")),
                             ("--md", os.path.join(a, "Press_Cell_PLCopen.xml"))):
            with self.assertRaises(SystemExit):
                script(b, a, flag, target)
        self.assertEqual(tree_hashes(b, a), before)
        code, _, err = rs("what-changed", b, a, "-o", os.path.join(a, "r.md"))
        self.assertEqual(code, 3)
        self.assertIn("inside the input folder", err)
        self.assertEqual(tree_hashes(b, a), before)
        # its own .rungstone/ folder inside a project folder is allowed
        script(b, a, "--md", os.path.join(a, ".rungstone", "reports", "r.md"), "-o", os.path.join(self.tmp, "r.json"))
        self.assertTrue(os.path.isfile(os.path.join(a, ".rungstone", "reports", "r.md")))


class SameOutput(Base):
    def test_cli_and_script_write_the_same_report(self):
        out_dir = os.path.join(self.tmp, "out")
        os.makedirs(out_dir)
        script(BEFORE, AFTER, "--md", os.path.join(out_dir, "script.md"), "-o", os.path.join(self.tmp, "s.json"),
               "--svg-dir", os.path.join(out_dir, "cli-drawings"))
        code, _, err = rs("what-changed", BEFORE, AFTER, "-o", os.path.join(out_dir, "cli.md"))
        self.assertEqual(code, 1, err)
        with open(os.path.join(out_dir, "script.md"), encoding="utf-8") as f:
            a = f.read()
        with open(os.path.join(out_dir, "cli.md"), encoding="utf-8") as f:
            b = f.read()
        self.assertEqual(a, b)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "cli-drawings", "diff_LD_Infeed_1.svg")))
        code, out, _ = rs("what-changed", BEFORE, AFTER, "--json")
        self.assertEqual(json.loads(out)["tool"], "rungstone/change_report")
        code, _, _ = rs("what-changed", BEFORE, AFTER, "--exit-zero")
        self.assertEqual(code, 1)   # ai_change holds parts not read: --exit-zero never hides them


@unittest.skipUnless(HAS_GIT, "git not installed")
class GitMode(Base):
    def test_two_revisions_and_working_tree(self):
        repo = os.path.join(self.tmp, "repo")
        shutil.copytree(BEFORE, repo)
        with open(os.path.join(repo, "notes.txt"), "w") as f:
            f.write("v1\n")
        git(repo, "init", "-q")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "before")
        for n in os.listdir(AFTER):
            shutil.copy(os.path.join(AFTER, n), os.path.join(repo, n))
        with open(os.path.join(repo, "notes.txt"), "w") as f:
            f.write("v2\n")
        head_before = tree_hashes(repo)
        # working tree against HEAD
        r, md = self.report("--git", "HEAD", "--repo", repo)
        self.assertEqual(r["mode"], "git")
        self.assertEqual(r["after"], "working tree")
        self.assertIn("GVL.bDoorClosed", " ".join(a["why"] for a in r["attention"]))
        nr = dict((x["what"], x["why"]) for x in r["gaps"] if x["kind"] == "not_read")
        self.assertNotIn("notes.txt", nr)   # a document: named as left out
        self.assertEqual([x["file"] for x in r["ignored_files"]], ["notes.txt"])
        self.assertIn("Press_Cell.project", nr)
        self.assertIn("Press_HMI_Screen.xml", nr)
        self.assertIn("changed between the revisions", nr["Press_HMI_Screen.xml"])
        self.assertEqual(tree_hashes(repo), head_before)
        # two commits, through the command line
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "after")
        code, out, err = rs("what-changed", "--git", "HEAD~1", "HEAD", "--repo", repo, "--json")
        self.assertEqual(code, 1, err)
        res = json.loads(out)
        self.assertEqual(sorted(c["routine"] for c in res["logic"]["graphical"]), ["FB_Lamp_LD", "LD_Infeed"])
        self.assertTrue(any("notes.txt" in g["why"] for g in res["gaps"] if g["kind"] == "never_compared"))


class Wiring(unittest.TestCase):
    def test_command_and_docs(self):
        with open(os.path.join(ROOT, "commands", "what-changed.md"), encoding="utf-8") as f:
            self.assertIn("Workflow 7c", f.read())
        with open(os.path.join(ROOT, "skills", "rungstone-plc", "SKILL.md"), encoding="utf-8") as f:
            self.assertIn("change_report.py", f.read())
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.assertIn("docs/review-ai-changes.md", f.read())
        self.assertIn("what-changed", [n for n, _ in cli.self_tests() for n in [n.split(" ")[0]]])


if __name__ == "__main__":
    unittest.main()


class BranchDepth(unittest.TestCase):
    """Nesting depth comes from code only: block keywords inside comments, strings and pragmas never count."""

    def lines(self, text):
        return [(i + 1, t, None) for i, t in enumerate(text.split("\n"))]

    def test_keywords_in_comments_strings_and_pragmas(self):
        import diff_exports as de
        words = "IF THEN END_IF CASE OF END_CASE FOR DO END_FOR WHILE END_WHILE REPEAT UNTIL END_REPEAT"
        for wrap in ("(* %s *)", "(*\n%s\n*)", "(* a (* %s *) b\n %s *)", "// %s", "/* %s\n */", "{%s}",
                     "{attribute '%s'}", "s := '%s';", 's := "%s";', "s := '$'%s';"):
            for w in words.split() + [words, words.lower()]:
                text = wrap.replace("%s", w) + "\nx := TRUE;\ny := FALSE;"
                self.assertEqual(de.branch_numbers(self.lines(text)), set(), text)

    def test_real_blocks_still_count(self):
        import diff_exports as de
        text = "IF a THEN\n  x := TRUE; (* END_IF *)\nEND_IF;\ny := FALSE;\nfor i := 0 to 9 do\n a[i] := 0;\nend_for;\nz := 1;"
        self.assertEqual(de.branch_numbers(self.lines(text)), {1, 2, 3, 5, 6, 7})


class AttentionNames(unittest.TestCase):
    def test_german_tag_list(self):
        hits = ["xNotAus", "bNotHalt", "xSchutztuerZu", "xSchutzgitterOk", "xLichtgitterFrei", "xLichtvorhang",
                "xZweiHand", "xVerriegelungOk", "xSicherheitskreis", "xSTO", "xPullCord", "xTwoHand", "xKillSw",
                "xEmgOff", "xCortinaLuz", "xBarrierePhoto"]
        misses = ["bMotorAus", "xLuftAus", "xPumpeAus", "xSchutzgas", "xFreigabeFoerderer", "xFreigabeHeizung",
                  "AU_Rate", "rAuMix", "xAutomatik", "rTemperaturIst", "xStoerung", "iStueckzahl", "xStore",
                  "xHandbetrieb_Aus", "xAusgangAktiv"]
        for n in hits:
            self.assertTrue(cr.attention_name(n), n)
        for n in misses:
            self.assertFalse(cr.attention_name(n), n)

    def test_names(self):
        hits = ["xILK_Ok", "xILKS", "Ilks", "ILKS_OK", "bILKOK", "ESTPPB", "STPPB", "xEStp", "INTLK", "xIntlk",
                "Interlck", "EMO_PB", "xESD", "NotAus", "NOT_AUS", "bNotHalt", "Schutztuer", "Verriegelung",
                "ArretUrgence", "Verrouillage", "Paro", "ParoEmergencia", "Enclavamiento",
                "xBypDoor", "bPermOk", "xLightCurtain"]
        misses = ["rMilkFlow", "iLastPart", "rLastPos", "xFirstPass", "xAuto", "rAuxTemp", "xDemo", "iParallel",
                  "xEmotion", "rDesDensity", "xAutomatic", "iStpt", "rSTPT", "TankSTPT_Hi"]
        for n in hits:
            self.assertTrue(cr.attention_name(n), n)
        for n in misses:
            self.assertFalse(cr.attention_name(n), n)


def scl(body, decl=""):
    return ('FUNCTION_BLOCK "FB_Press"\nVAR_INPUT\n  Start : Bool;\nEND_VAR\nVAR\n%s  Motor : Bool;\nEND_VAR\nBEGIN\n%s\n'
            'END_FUNCTION_BLOCK\n' % (decl, body))


SCL_BASE = '"Motor" := "Start" AND "Ilk";\n'


class SiemensSclQuotedNames(Base):
    """In SCL a double-quoted token is a name (a global tag, a DB, "DB".member), not a string literal."""

    def attention(self, before, after):
        b, a = pair(self.tmp, {"x.scl": before}, {"x.scl": after})
        r, _ = self.report(b, a, svg=False)
        shutil.rmtree(self.tmp)
        os.makedirs(self.tmp)
        return r, " ".join(x["why"] for x in r["attention"])

    def test_every_rule_on_quoted_names(self):
        cases = [
            (SCL_BASE + '"Motor" := "Start";\n', '`"Motor"` is now assigned on more than one top-level line'),
            (SCL_BASE + 'IF "Maint" THEN\n  "Motor" := TRUE;\nEND_IF;\n', '`"Motor"` is now written again inside'),
            ('"Ilk" := TRUE;\n' + SCL_BASE, '`"Ilk"` is now set to the constant TRUE'),
            ('"Motor" := "Start" AND NOT "Ilk";\n', '`"Ilk"` is now read inverted'),
            ('"Motor" := "Start" OR "Ilk";\n', 'now joined with OR instead of AND'),
            ('"Motor" := "Start" AND "Ilk";\n#Motor := #Start;\n"DB1".Motor := TRUE;\n', '`"DB1".Motor` is now set'),
        ]
        for after, want in cases:
            r, text = self.attention(scl(SCL_BASE), scl(after))
            self.assertIn(want, text, after)

    def test_db_member_override_and_quoted_keywords(self):
        before = '"DB1".Motor := "Start" AND "Ilk";\n'
        r, text = self.attention(scl(before), scl(before + '"DB1".Motor := "Start";\n'))
        self.assertIn('`"DB1".Motor` is now assigned on more than one top-level line', text)
        # a quoted name that reads like a keyword never opens a block
        r, text = self.attention(scl('"IF" := "Start";\n' + SCL_BASE), scl('"IF" := "Start";\n' + SCL_BASE + '"Motor" := "Start";\n'))
        self.assertIn("more than one top-level line", text)

    def test_diff_and_declarations_keep_quoted_names(self):
        r, _ = self.attention(scl(SCL_BASE, "  Ilk_Hold : Bool := FALSE;\n"),
                              scl('"Motor" := "Start";\n', "  Ilk_Hold : Bool := TRUE;\n"))
        h = r["logic"]["textual"][0]["hunks"][0]
        self.assertIn("Motor", " ".join(h["writes"]))
        self.assertEqual(r["summary"]["declarations_changed"], 1)
        self.assertIn("`Ilk_Hold` changed (FALSE -> TRUE)", " ".join(q["question"] for q in r["questions"]))

    def test_iec_double_quoted_strings_stay_strings(self):
        import diff_exports as de
        lines = [(1, 'ws := "IF x THEN";', None), (2, "x := TRUE;", None)]
        self.assertEqual(de.branch_numbers(lines), set())
        self.assertEqual(de.branch_numbers(lines, scl=True), set())


class WhereReportsGo(unittest.TestCase):
    def test_guide_and_command_say_where_the_report_is_written(self):
        with open(os.path.join(ROOT, "docs", "review-ai-changes.md"), encoding="utf-8") as f:
            guide = " ".join(f.read().split())
        self.assertIn("Export files are never modified", guide)
        self.assertIn("top-level `.rungstone/` folder", guide)
        self.assertIn(".gitignore", guide)
        with open(os.path.join(ROOT, "commands", "what-changed.md"), encoding="utf-8") as f:
            cmd = f.read()
        self.assertIn("the project's `.rungstone/` folder", cmd)
        self.assertIn("export files are never modified", cmd)


NOT_READ_FIX = os.path.join(FIX, "not_read")


class NotReadFromTheReader(Base):
    """Whether a file was read comes from what the reader reports for it (refused, or nothing in it read), not
    from a list kept here, so a format the reader refuses now or later is listed under Not read and counted."""

    def refused(self, path):
        pp = cr.pp
        pr = pp.parse_file(path, pp.Ctx([]))
        whole = any(n.get("item") in (None, os.path.basename(path)) for n in pr.get("not_read") or [])
        return pr.get("format") in pp.NOT_READ_FORMATS or (whole and pp.coverage([pr])["status"] == "none")

    def check_refused(self, r, md, name):
        mine = [g for g in r["gaps"] if g["what"] == name]
        self.assertEqual([g["kind"] for g in mine], ["not_read"], mine)
        self.assertGreaterEqual(r["summary"]["gaps"]["not_read"], 1)
        self.assertNotRegex(md, r"\(0 file\(s\) not read")
        row = [x for x in r["inputs"] if x["path"] == name]
        self.assertTrue(row and all(x["status"] == "not read" for x in row), row)

    def test_refused_fixtures_are_not_read_and_counted(self):
        # holds whichever of these the readers refuse: the STL and L5K readers (PR #35) turn two of them read
        names = sorted(f for f in os.listdir(NOT_READ_FIX) if f != "README.md")
        self.assertTrue(names)
        for name in names:
            with self.subTest(name=name):
                src = os.path.join(NOT_READ_FIX, name)
                with open(src, "rb") as f:
                    data = f.read()
                tmp = os.path.join(self.tmp, name + ".d")
                b, a = pair(tmp, {"Main.st": st(GUARDED), name: data}, {"Main.st": st(GUARDED), name: data + b"\n"})
                r, md = self.report(b, a, svg=False)
                if self.refused(src):
                    self.check_refused(r, md, name)
                    self.assertTrue(any(name in x["why"] for x in r["attention"] if x["where"] == "files not compared"))
                else:
                    self.assertFalse([g for g in r["gaps"] if g["what"] == name and g["kind"] == "not_read"])

    def test_a_format_added_later_cannot_fall_through(self):
        pp = cr.pp
        real = pp.parse_file

        def parse(p, ctx):
            if os.path.basename(p) == "Future.st":
                return pp.not_read_project(p, "some-future-format", "A format the reader refuses.")
            return real(p, ctx)

        b, a = pair(self.tmp, {"Main.st": st(GUARDED), "Future.st": "one\n"},
                    {"Main.st": st(GUARDED), "Future.st": "two\n"})
        pp.parse_file = parse
        try:
            r, md = self.report(b, a, svg=False)
        finally:
            pp.parse_file = real
        self.check_refused(r, md, "Future.st")
        why = next(g["why"] for g in r["gaps"] if g["what"] == "Future.st")
        self.assertTrue(why.startswith("A format the reader refuses."), why)

    def test_skipped_preamble_is_not_the_whole_file(self):
        pre = "dateTimeComponents : CLASS\n  TYPE x\nEND_CLASS\n\n"
        b, a = pair(self.tmp, {"Main.st": pre + st(GUARDED)}, {"Main.st": pre + st(UNGUARDED)})
        r, _ = self.report(b, a, svg=False)
        self.assertFalse([g for g in r["gaps"] if g["what"] == "Main.st" and g["kind"] == "not_read"], r["gaps"])
        part = [g for g in r["gaps"] if g["kind"] == "partly_read" and "Text before the first block header" in g["why"]]
        self.assertTrue(part and all(g["what"] != "Main.st" and g["what"].startswith("Main.st") for g in part), part)
        self.assertEqual(r["summary"]["gaps"]["not_read"], 0)
        self.assertEqual(r["summary"]["textual_routines_changed"], 1)
        # whether that text changed is known only from the file's bytes, so a changed file stays in attention
        self.assertEqual(part[0]["bytes"], "differ")
        self.assertTrue(any("Main.st" in x["why"] for x in r["attention"] if x["where"] == "files not compared"))

    def test_a_file_named_once_in_attention(self):
        # sniffed as a mnemonic list on one side and not identified on the other: two gaps, one name
        b, a = pair(self.tmp, {"Main.il": "LD xStart\nAND xGuard\nST xMotor\n"}, {"Main.il": "LD xStart\nST xMotor\n"})
        r, _ = self.report(b, a, svg=False)
        att = next(x for x in r["attention"] if x["where"] == "files not compared")
        self.assertEqual(att["why"].count("`Main.il`"), 1, att["why"])

    def test_no_missing_fingerprint_printed(self):
        il = ("PROGRAM Main\nVAR\n  xStart : BOOL;\n  xGuard : BOOL;\n  xMotor : BOOL;\nEND_VAR\n"
              "LD xStart\nST xMotor\nEND_PROGRAM\n")
        b, a = pair(self.tmp, {"Main.st": st(GUARDED)}, {"Main.st": il})
        r, md = self.report(b, a, svg=False)
        self.assertNotIn("None", " ".join(g["why"] for g in r["gaps"]))
        self.assertNotIn("fingerprint None", md)
        self.assertNotIn("-> None", md)

    def test_cr_only_line_endings_read_like_lf(self):
        b, a = pair(self.tmp, {"Main.st": st(GUARDED)}, {"Main.st": st(UNGUARDED).replace("\n", "\r")})
        r, _ = self.report(b, a, svg=False)
        self.assertFalse([x for x in r["attention"] if "interface" in x["why"]], r["attention"])
        self.assertFalse(r["summary"]["declarations_changed"])
        self.assertTrue(any("xGuard" in x["why"] for x in r["attention"]), r["attention"])
