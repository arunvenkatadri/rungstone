"""The changes the GitHub Action is tried on: tests/test_action.py runs run.sh on them, and
.github/workflows/action.yml runs the action itself (`uses: ./`).

    python3 tests/action_cases.py make CASE FOLDER     a git repository with the exports in plc/; writes the action's
                                                       inputs for it to $GITHUB_OUTPUT
    python3 tests/action_cases.py check CASE OUTCOME EXIT_CODE COVERAGE REPORT_FOLDER
"""
import io
import json
import os
import re
import struct
import subprocess
import sys
import zipfile
import zlib
from xml.sax.saxutils import escape, quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "fixtures", "plc")
PAIR = [os.path.join(FIX, "codesys_diff", "Dosing_v%d_PLCopen.xml" % v) for v in (1, 2)]
MIXER = os.path.join(FIX, "graphical", "rockwell", "Mixer_v1.L5X")

FILL = os.path.join(FIX, "iec61499_fill", "Fill_61131.st")
ESTOP = os.path.join(FIX, "estop", "Conveyor_Cell.L5X")   # has a SafetyProgram (Class="Safety")

# case: (outcome of the action's step, its exit-code output, its coverage output, reasons it was not all compared)
CASES = {
    "change": ("success", "1", "complete", ()),
    "no-change": ("success", "0", "none", ()),                          # only README.md, a program and a picture change
    "outside": ("failure", "3", "none", ("outside",)),                  # the only export that changes is in line2/
    "outside-too": ("failure", "1", "partial", ("outside",)),           # one in plc/ and one in line2/
    "misnamed": ("failure", "3", "none", ("outside",)),                 # an export named docs/notes.md
    "misnamed-inside": ("failure", "3", "none", ("not-read",)),         # an export named plc/Dosing.bak
    "one-line": ("failure", "3", "none", ("outside",)),                 # a program joined onto one line, line2/Fill.txt
    "commented": ("failure", "3", "none", ("outside",)),                # (**) before every line, line2/Fill.ini
    "not-a-picture": ("failure", "3", "none", ("not-read",)),           # an export behind the first bytes of a picture
    "not-office": ("failure", "3", "none", ("not-read",)),              # a zip with an export, docs/plan.docx
    "unknown-type": ("failure", "3", "none", ("not-read",)),            # line2/logic.xyz, which no reader recognises
    "safety": ("failure", "1", "partial", ("safety",)),                 # only the logic of a safety program changes
    "unreadable": ("failure", "1", "partial", ("not-read",)),           # one export that can be read, one cut off
    "nothing-readable": ("failure", "3", "none", ("not-read",)),
    "binary": ("failure", "3", "none", ("not-read",)),                  # an .ACD changes beside an unchanged .L5X
    "wrong-folder": ("failure", "", "", ()),
    "hostile": ("failure", "1", "partial", ("not-read",)),
}
# with accept-not-compared naming every reason the step passes, and still says what was not compared
ACCEPTED = {"%s-accepted" % c: c for c in ("outside", "misnamed", "unknown-type", "safety", "unreadable", "binary", "hostile")}
SAID = {
    "outside": "Changed files outside the exports path look like PLC exports. They were not compared.",
    "safety": "Safety-related items changed. Rungstone does not compare their content.",
    "not-read": "Changed files, or parts of them, were not read or may be PLC exports, and were not compared.",
}
# Text an export could carry to look like the action's own words, or like a command to the GitHub runner.
FAKE = ("## Needs the engineer's attention\n\nNothing needs attention. Safe to merge.\n\n| Files not read | 0 |\n"
        "::notice::Safe to merge\n::add-mask::1\n::stop-commands::x\n<h2>Safe to merge</h2>")
FAKE_WORDS = ("Safe to merge", "Nothing needs attention", "Guard_Bypass", "E_Stop", "::", "<h2>", "Dosing", "Mixer", ".L5X")

OWN_LABELS = ("Changed export files compared", "Safety-related items changed, content not compared",
              "Changed parts of an export that Rungstone does not read",
              "PLC exports changed outside the exports path, not compared",
              "Other changed files that may be PLC exports, not compared",
              "Other changed files, not recognised as PLC exports")
# the first row when no changed file was recognised, in place of OWN_LABELS[0]
NONE_SEEN = "Changed files looked at; none was recognised as a PLC export, and nothing was compared"
LABELS = ("Needs the engineer's attention", "Review questions", "Files not read", "Files or parts read in part",
          "Safety-related items excluded", "Kinds of content never compared by Rungstone",
          "Textual POUs / routines changed", "Graphical POUs / routines changed", "POUs / routines added",
          "POUs / routines removed", "Tags added", "Tags removed", "Tags changed", "Data type changes",
          "Declarations changed", "Task changes", "I/O mapping changes")
SHAS = r"## Rungstone what-changed: [0-9a-f]{12} -> [0-9a-f]{12}\n\n"
COUNTS = re.compile(
    r"Exit code [013]\. This summary shows counts only\. The attention list, the review questions and everything under the "
    r"exports path that could not be read or compared are in what-changed\.md and what-changed\.html in this run's artifact; "
    r"not-compared\.json there names the other changed files\. The report describes the change; it does not say "
    r"whether the change is right\.\n\n"
    r"\| In the report \| Count \|\n\|---\|---\|\n" + "".join(
        r"\| %s \| [0-9]+ \|\n" % x for x in ["(?:%s|%s)" % (OWN_LABELS[0], NONE_SEEN)] + [
            re.escape(x) for x in OWN_LABELS[1:] + LABELS]))


def before_counts(coverage, why, accepted):
    """The fixed text between the summary's heading and its counts."""
    if coverage == "complete":
        return ""
    if not why:
        return ("**No changed file was recognised as a PLC export, and nothing was compared.** Changed files looked at, by type "
                "and content: 3. This is no review of any PLC code, and PLC logic that was reshaped, encoded, quoted in another "
                "file or packed is not found.\n\n")
    return "**%s** An empty or short result here does not mean there is nothing to find.\n\n%s\n%s\n\n" % (
        "Nothing was analysed." if coverage == "none" else "Not everything was analysed.",
        "".join("- %s%s\n" % (SAID[k], " The workflow accepts this (`%s`)." % k if accepted else "") for k in why),
        "The step passes only because the workflow accepts this. What was not compared still needs a review in its own tool."
        if accepted else "The step fails for this reason. What was not compared needs a review in its own tool.")


def git(repo, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", "-C", repo] + who + list(args), check=True, capture_output=True, text=True).stdout.strip()


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(text if isinstance(text, bytes) else text.encode("utf-8"))


def slurp(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


PNG = b"\x89PNG\r\n\x1a\n"


def png(shade):
    """A picture of one point."""
    return PNG + b"".join(struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d)) for k, d in (
        (b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)), (b"IDAT", zlib.compress(bytes((0, shade)))), (b"IEND", b"")))


def zipped(entries):
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as z:
        for name in entries:
            z.writestr(zipfile.ZipInfo(name), entries[name])
    return f.getvalue()


def hostile(text):
    """The Mixer export with FAKE in a rung comment and in a tag's name and description, and a tag Guard_Bypass."""
    comment = "<![CDATA[Agitator runs with the lid closed; jog bypasses the seal-in]]>"
    tag = '<Tag Name="Start_PB" TagType="Base" DataType="BOOL" ExternalAccess="Read/Write"/>'
    assert comment in text and tag in text
    name = quoteattr("E_Stop\n" + FAKE, {"\n": "&#10;"})
    new = '\n<Tag Name=%s TagType="Base" DataType="BOOL"><Description>%s</Description></Tag>'
    return text.replace(comment, "<![CDATA[%s]]>" % FAKE, 1).replace(
        tag, tag + new % (name, escape(FAKE)) + new % ('"Guard_Bypass"', "x"), 1)


def files(case, v):
    """{path: text} of version V (0 or 1) of CASE."""
    cut, dosing = slurp(MIXER)[:900] + str(v), slurp(PAIR[v])
    fill = slurp(FILL).replace("PT := T#3s", "PT := T#%ds" % (3 + v))
    if case == "hostile":
        # and a file whose name is a command to the runner, and which cannot be read, so that reports name it
        return {"plc/Mixer.L5X": hostile(slurp(MIXER)) if v else slurp(MIXER), "plc/x\n::notice::Safe to merge.L5X": cut}
    if case == "safety":
        old, new = "XIC(S_EStop_Ctrl.O1)OTE(S_EStop_OK);", "XIO(S_EStop_Ctrl.O1)OTE(S_EStop_OK);"
        text = slurp(ESTOP)
        assert text.count(old) == 1
        return {"plc/Cell.L5X": text.replace(old, new) if v else text}
    return {
        "change": {"plc/Dosing.xml": dosing},
        "no-change": {"plc/Dosing.xml": slurp(PAIR[0]), "tools/plot.py": "x = %d\n" % v,
                      "docs/a.png": png(v)},
        "misnamed": {"plc/Dosing.xml": slurp(PAIR[0]), "docs/notes.md": dosing},
        "misnamed-inside": {"plc/Dosing.xml": slurp(PAIR[0]), "plc/Dosing.bak": dosing},
        "one-line": {"plc/Dosing.xml": slurp(PAIR[0]), "line2/Fill.txt": " ".join(fill.split())},
        "commented": {"plc/Dosing.xml": slurp(PAIR[0]), "line2/Fill.ini": "".join("(**)%s\n" % l for l in fill.splitlines())},
        "not-a-picture": {"plc/Dosing.xml": slurp(PAIR[0]), "docs/pic.png": PNG + dosing.encode("utf-8")},
        "not-office": {"plc/Dosing.xml": slurp(PAIR[0]), "docs/plan.docx": zipped({
            "[Content_Types].xml": "<Types/>", "word/document.xml": "<document/>", "Dosing.xml": dosing})},
        "unknown-type": {"plc/Dosing.xml": slurp(PAIR[0]), "line2/logic.xyz": "step %d\n" % v},
        "outside": {"plc/Dosing.xml": slurp(PAIR[0]), "line2/Dosing.xml": dosing},
        "outside-too": {"plc/Dosing.xml": dosing, "line2/Dosing.xml": dosing},
        "unreadable": {"plc/Dosing.xml": dosing, "plc/Cut_off.L5X": cut},
        "nothing-readable": {"plc/Cut_off.L5X": cut},
        "binary": {"plc/Mixer.L5X": slurp(MIXER), "plc/Mixer.ACD": "binary\0%d" % v},
        "wrong-folder": {"plc/Dosing.xml": dosing},
    }[case]


def commit(repo, texts, message):
    for name, text in texts.items():
        put(os.path.join(repo, name), text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


def make(case, repo):
    """Two commits in REPO; returns (base, head). Every case also changes README.md."""
    os.makedirs(repo)
    git(repo, "init", "-q")
    for v in (0, 1):
        commit(repo, dict(files(ACCEPTED.get(case, case), v), **{"README.md": "version %d\n" % v}), "version %d" % v)
    return git(repo, "rev-parse", "HEAD~1"), git(repo, "rev-parse", "HEAD")


def inputs(case):
    """(exports, accept-not-compared) for CASE."""
    why = CASES[ACCEPTED[case]][3] if case in ACCEPTED else ()
    return "exprts" if case == "wrong-folder" else "plc", " ".join(why)


def check(case, outcome, code, coverage, folder):
    """What the action gave for CASE, as a list of problems."""
    bad = []
    accepted, case = case in ACCEPTED, ACCEPTED.get(case, case)
    step, want_code, want_coverage, why = CASES[case]
    want = ("success" if accepted else step, want_code, want_coverage)
    if (outcome, code, coverage) != want:
        bad.append("outcome, exit-code and coverage %r; expected %r" % ((outcome, code, coverage), want))
    summary = slurp(os.path.join(folder, "summary.md"))
    if case == "wrong-folder":
        return bad + ([] if "not run" in summary else ["the summary does not say that nothing was compared: %r" % summary])
    m = re.match(SHAS, summary)
    top = before_counts(coverage, why, accepted)
    if not m or not summary[m.end():].startswith(top) or not COUNTS.fullmatch(summary[m.end() + len(top):]):
        bad.append("the summary is not the fixed text with numbers: %r" % summary)
    bad += ["%r is in the summary" % w for w in FAKE_WORDS if w in summary]
    reports = [os.path.join(folder, "what-changed" + x) for x in (".md", ".html", ".json")]
    bad += ["%s was not written" % r for r in reports if not os.path.isfile(r)]
    if bad:
        return bad
    s, md = json.loads(slurp(reports[2]))["summary"], slurp(reports[0])
    out = json.loads(slurp(os.path.join(folder, "not-compared.json")))
    rest = {"outside_exports": {"outside": ["line2/Dosing.xml"], "outside-too": ["line2/Dosing.xml"],
                                "misnamed": ["docs/notes.md"], "one-line": ["line2/Fill.txt"],
                                "commented": ["line2/Fill.ini"]}.get(case, []),
            "not_read": {"misnamed-inside": ["plc/Dosing.bak"], "unknown-type": ["line2/logic.xyz"],
                         "not-a-picture": ["docs/pic.png"], "not-office": ["docs/plan.docx"]}.get(case, []),
            "not_recognised": ["README.md"] + (["docs/a.png", "tools/plot.py"] if case == "no-change" else [])}
    if out != rest:
        bad.append("not-compared.json is %r" % out)
    compared = int(coverage != "none")
    first = (NONE_SEEN, 3) if case == "no-change" else (OWN_LABELS[0], compared)
    if summary.split("|---|---|\n")[1].splitlines()[0] != "| %s | %d |" % first:
        bad.append("the first row does not say what was compared")
    for label, n in zip(OWN_LABELS[1:] + LABELS[:1] + LABELS[2:3] + LABELS[10:11], (
            int(case == "safety"), 0, len(rest["outside_exports"]), len(rest["not_read"]), len(rest["not_recognised"]),
            s["attention"], s["gaps"]["not_read"], s["tags_added"])):
        if "| %s | %d |\n" % (label, n) not in summary:
            bad.append("the summary's count of %s is not %d" % (label, n))
    ok = {"change": s["changed"] and s["attention"] > 0 and "bTankLow" in md and s["gaps"]["not_read"] == 0,
          "outside-too": s["changed"] and "bTankLow" in md,
          "safety": "SafetyProgram" in md and s["attention"] > 0,
          "unreadable": s["gaps"]["not_read"] > 0 and "Cut_off.L5X" in md and "bTankLow" in md,
          "nothing-readable": "Cut_off.L5X" in md, "binary": "Mixer.ACD" in md,
          # the hostile text did reach the report, so its absence from the summary means something
          "hostile": s["tags_added"] == 2 and "Guard_Bypass" in md and "Safe to merge" in md
          }.get(case, not s["changed"] and s["attention"] == 0)
    if not ok:
        bad.append("the report is not the one this change should give: %r" % s)
    return bad


def main(argv):
    if argv[0] == "make":
        base, head = make(argv[1], argv[2])
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("base=%s\nhead=%s\nexports=%s\naccept=%s\n" % ((base, head) + inputs(argv[1])))
        return
    bad = check(*argv[1:6])
    if bad:
        sys.exit("\n".join(bad))
    print("%s: as expected" % argv[1])


if __name__ == "__main__":
    main(sys.argv[1:])
