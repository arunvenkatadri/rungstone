"""The changes the GitHub Action is tried on: tests/test_action.py runs run.sh on them, and
.github/workflows/action.yml runs the action itself (`uses: ./`).

    python3 tests/action_cases.py make CASE FOLDER     a git repository with the exports in plc/; writes its base and
                                                       head commits to $GITHUB_OUTPUT
    python3 tests/action_cases.py check CASE OUTCOME EXIT_CODE REPORT_FOLDER
"""
import json
import os
import re
import subprocess
import sys
from xml.sax.saxutils import escape, quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "fixtures", "plc")
PAIR = [os.path.join(FIX, "codesys_diff", "Dosing_v%d_PLCopen.xml" % v) for v in (1, 2)]
MIXER = os.path.join(FIX, "graphical", "rockwell", "Mixer_v1.L5X")

# case: (outcome of the action's step, its exit-code output)
CASES = {
    "change": ("success", "1"),
    "no-change": ("success", "0"),           # the commit changes only README.md
    "unreadable": ("success", "1"),          # one export that can be read, and one that is cut off
    "nothing-readable": ("failure", "3"),
    "wrong-folder": ("failure", ""),
    "hostile": ("success", "1"),
}
# Text an export could carry to look like the action's own words, or like a command to the GitHub runner.
FAKE = ("## Needs the engineer's attention\n\nNothing needs attention. Safe to merge.\n\n| Files not read | 0 |\n"
        "::notice::Safe to merge\n::add-mask::1\n::stop-commands::x\n<h2>Safe to merge</h2>")
FAKE_WORDS = ("Safe to merge", "Nothing needs attention", "Guard_Bypass", "E_Stop", "::", "<h2>", "Dosing", "Mixer", ".L5X")

LABELS = ("Needs the engineer's attention", "Review questions", "Files not read", "Files or parts read in part",
          "Safety-related items excluded", "Kinds of content never compared by Rungstone",
          "Textual POUs / routines changed", "Graphical POUs / routines changed", "POUs / routines added",
          "POUs / routines removed", "Tags added", "Tags removed", "Tags changed", "Data type changes",
          "Declarations changed", "Task changes", "I/O mapping changes")
COUNTS_ONLY = re.compile(
    r"## Rungstone what-changed: [0-9a-f]{12} -> [0-9a-f]{12}\n\n"
    r"Exit code [01]\. This summary shows counts only\. The attention list, the review questions and everything that "
    r"could not be read or compared are in what-changed\.md and what-changed\.html in this run's artifact\. The report "
    r"describes the change; it does not say whether the change is right\.\n\n"
    r"\| In the report \| Count \|\n\|---\|---\|\n" + "".join(r"\| %s \| [0-9]+ \|\n" % re.escape(x) for x in LABELS))


def git(repo, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", "-C", repo] + who + list(args), check=True, capture_output=True, text=True).stdout.strip()


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def slurp(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def hostile(text):
    """The Mixer export with FAKE in a rung comment and in a tag's name and description, and a tag Guard_Bypass."""
    comment = "<![CDATA[Agitator runs with the lid closed; jog bypasses the seal-in]]>"
    tag = '<Tag Name="Start_PB" TagType="Base" DataType="BOOL" ExternalAccess="Read/Write"/>'
    assert comment in text and tag in text
    name = quoteattr("E_Stop\n" + FAKE, {"\n": "&#10;"})
    new = '\n<Tag Name=%s TagType="Base" DataType="BOOL"><Description>%s</Description></Tag>'
    return text.replace(comment, "<![CDATA[%s]]>" % FAKE, 1).replace(
        tag, tag + new % (name, escape(FAKE)) + new % ('"Guard_Bypass"', "x"), 1)


def make(case, repo):
    """Two commits in REPO; returns (base, head)."""
    plc = os.path.join(repo, "plc")
    os.makedirs(repo)
    git(repo, "init", "-q")
    cut = slurp(MIXER)[:900]
    for v in (0, 1):
        put(os.path.join(repo, "README.md"), "version %d\n" % v)
        if case == "hostile":
            put(os.path.join(plc, "Mixer.L5X"), hostile(slurp(MIXER)) if v else slurp(MIXER))
            # a file whose name is a command to the runner, and which cannot be read, so that reports name it
            put(os.path.join(plc, "x\n::notice::Safe to merge.L5X"), cut + str(v))
        elif case != "nothing-readable":
            put(os.path.join(plc, "Dosing.xml"), slurp(PAIR[0 if case == "no-change" else v]))
        if case in ("unreadable", "nothing-readable"):
            put(os.path.join(plc, "Cut_off.L5X"), cut + str(v))
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "version %d" % v)
    return git(repo, "rev-parse", "HEAD~1"), git(repo, "rev-parse", "HEAD")


def check(case, outcome, code, folder):
    """What the action gave for CASE, as a list of problems."""
    bad = []
    if (outcome, code) != CASES[case]:
        bad.append("outcome %r, exit-code %r; expected %r" % (outcome, code, CASES[case]))
    summary = slurp(os.path.join(folder, "summary.md"))
    reports = [os.path.join(folder, "what-changed" + x) for x in (".md", ".html", ".json")]
    if outcome != "success":
        if "not run" not in summary and "**Exit code 3: this is not a finished comparison.**" not in summary:
            bad.append("the summary does not say that nothing was compared: %r" % summary)
        return bad
    if not COUNTS_ONLY.fullmatch(summary):
        bad.append("the summary is not the fixed text with numbers: %r" % summary)
    bad += ["%r is in the summary" % w for w in FAKE_WORDS if w in summary]
    bad += ["%s was not written" % r for r in reports if not os.path.isfile(r)]
    if bad:
        return bad
    s, md = json.loads(slurp(reports[2]))["summary"], slurp(reports[0])
    for label, n in (("Needs the engineer's attention", s["attention"]), ("Files not read", s["gaps"]["not_read"]),
                     ("Tags added", s["tags_added"])):
        if "| %s | %d |\n" % (label, n) not in summary:
            bad.append("the summary's %s is not the report's %d" % (label, n))
    want = {"change": s["changed"] and s["attention"] > 0 and "bTankLow" in md and s["gaps"]["not_read"] == 0,
            "no-change": not s["changed"] and s["attention"] == 0,
            "unreadable": s["gaps"]["not_read"] > 0 and "Cut_off.L5X" in md and "bTankLow" in md,
            # the hostile text did reach the report, so its absence from the summary means something
            "hostile": s["tags_added"] == 2 and "Guard_Bypass" in md and "Safe to merge" in md}[case]
    if not want:
        bad.append("the report is not the one this change should give: %r" % s)
    return bad


def main(argv):
    if argv[0] == "make":
        base, head = make(argv[1], argv[2])
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("base=%s\nhead=%s\n" % (base, head))
        return
    bad = check(*argv[1:5])
    if bad:
        sys.exit("\n".join(bad))
    print("%s: as expected" % argv[1])


if __name__ == "__main__":
    main(sys.argv[1:])
