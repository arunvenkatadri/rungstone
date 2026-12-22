"""The sweep behind tests/test_markdown_sweep.py: every Markdown report, on every fixture format, with a marker
payload in every string the reader returns.

The payload is wrapped around every string of every parsed project (names, comments, descriptions, values, rung
and code lines, file paths, warnings: every string value and every dict key parse_project returns, and the
names of the input files and folders). It holds the characters Markdown and HTML read as markup, line breaks,
a tab, control, format and direction characters, and the marker QZXQ between every two of them. A report that
inserts any of that text other than through _shared/mdtext.py leaves a QZXQ in live Markdown (md_structure.py),
because whatever the text breaks out of, the next marker is outside with it.

Two modes: "fields" keeps the fields whose values are Rungstone's own words for a kind of thing (format,
language, kind, ...) as read, so the readers and comparisons take their usual paths and more of each report is
reached; "all" changes those too.

What the sweep cannot see: text a report takes from an export and then breaks into pieces that hold no marker
(a word cut out of a rung by a reader's own rules is plain letters and digits and has none).
"""
import contextlib
import io
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rungstone import cli  # noqa: E402

SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import parse_project as pp  # noqa: E402
import dependency_map as dm  # noqa: E402
import graphics  # noqa: E402
import lint  # noqa: E402
import migrate_codesys  # noqa: E402
import motion_check  # noqa: E402
import portability  # noqa: E402
import plc_text  # noqa: E402

FIX = os.path.join(ROOT, "fixtures", "plc")
MARK = "QZXQ"
PIECES = ["`", "``", "```", "|", "\\|", "<b>", "</b>", "<!--", "\n", "# h", "\r\n", "\r", "- [x] ", "*", "_", "\\",
          "[", "](x)", "&amp;", "@user", ":smile:", "‮", "\x00", "\x07", "\t", "~~", "> q", "1. ", " ",
          " ", "​", "http://x.invalid", "www.x.invalid", "  ", "&#96;", "\\`", "$x$", "﻿", "==="]
PAYLOAD = MARK + MARK.join(PIECES) + MARK
# for the commands that write code or XML drafts: what an XML 1.0 file and an IEC identifier list can hold (no
# control characters), so that they get as far as their report; still every markup character
GENTLE = MARK + MARK.join(x for x in PIECES if all(c >= " " and c not in "\u202e\ufeff\u2028" for c in x)
                          or x in ("\n", "\r\n", "\t")) + MARK
RESULT_COMMANDS = ("parse", "simulate", "tests", "migrate", "git-setup", "experimental-l5x-rungs",
                   "experimental-plcopen", "check", "motion", "lockin")
GENTLE_COMMANDS = ("tests", "migrate", "experimental-l5x-rungs", "experimental-plcopen", "simulate")
# a folder name with what a file name can hold on every system the tests run on
HOSTILE_DIR = MARK + MARK.join(["`", "|", "<i>", "*", "[", "]", "#", "_", "&", "@x", " "]) + MARK
ENUMS = {"format", "formats", "kind", "language", "dir", "access", "where", "derived", "source", "tag_type",
         "external_access", "section", "type", "values_format", "change", "status", "op", "radix", "class", "usage", "side",
         "encoding", "scope_kind", "role", "category", "confidence", "resolution", "state", "mode"}
# dicts in a parsed project whose keys are names or values from the export
DATA_KEYS = {"controller", "target", "settings", "defines", "parameters_set", "values", "attributes"}


def mutate(o, keep=(), payload=None):
    """O with the payload around every string. Dict keys are parse_project's field names and are kept, except in
    the dicts listed in DATA_KEYS, whose keys are names from the export; the values of fields named in KEEP are
    kept as read."""
    payload = payload or PAYLOAD
    if isinstance(o, str):
        return payload + o + payload
    if isinstance(o, dict):
        return dict((k, v if k in keep else (mutate_keys(v, keep, payload) if k in DATA_KEYS
                                             else mutate(v, keep, payload)))
                    for k, v in o.items())
    if isinstance(o, (list, tuple)):
        return type(o)(mutate(v, keep, payload) for v in o)
    return o


def mutate_keys(o, keep, payload):
    if isinstance(o, dict):
        return dict((mutate(k, (), payload), mutate(v, keep, payload)) for k, v in o.items())
    return mutate(o, keep, payload)


@contextlib.contextmanager
def hostile(mode, payload=None):
    """parse_project returns every string with the payload around it while this is active."""
    real = pp._parse_file
    keep = ENUMS if mode == "fields" else ()

    def fake(p, ctx):
        return mutate(real(p, ctx), keep, payload)

    # the other readers: the declaration view of diff (plc_text.py) and the HMI files of deps (dependency_map.py)
    real_objects, real_text_objects, real_hmi = plc_text.objects, plc_text.text_objects, dm.scan_hmi_files

    def objects(p, ctx=None):
        fmt, objs = real_objects(p, ctx)
        return fmt, (None if objs is None else mutate(objs, keep, payload))

    def text_objects(p, ctx=None):
        got = real_text_objects(p, ctx)
        return None if got is None else mutate(got, keep, payload)

    def scan_hmi_files(files, known):
        refs, errors, not_read = real_hmi(files, known)
        return mutate(refs, keep, payload), mutate(errors, keep, payload), mutate(not_read, keep, payload)
    pp._parse_file, plc_text.objects, plc_text.text_objects, dm.scan_hmi_files = (fake, objects, text_objects,
                                                                                 scan_hmi_files)
    try:
        yield
    finally:
        pp._parse_file, plc_text.objects, plc_text.text_objects, dm.scan_hmi_files = (real, real_objects,
                                                                                     real_text_objects, real_hmi)


# commands whose Markdown the command line builds from a script's JSON result: the payload also goes into every
# string of that result (the code and XML writers refuse names that no PLC accepts, so the parsed project alone
# does not reach their report)
RESULT_SCRIPTS = ("parse_project", "simulate", "make_tests", "migrate_codesys", "git_setup", "l5x_rungs", "plcopen")


@contextlib.contextmanager
def hostile_results(payload):
    import json
    real_read, real_run = cli.Scratch.read, cli.run_main

    def read(self, name, as_json=False):
        v = real_read(self, name, as_json)
        return mutate(v, (), payload) if as_json and v is not None else v

    real_report = migrate_codesys.report_md

    def report_md(res, mig):
        # the migration report (PORTABILITY.md) from a result with the payload in every string; the risk and
        # status words, the item ids (M1, M2, ...: Rungstone's numbering) and the result's own keys are kept, and the flattened blocks are looked up by the payload
        # name (none found: the report's optional line about a base block is left out)
        class Mig:
            flats = {}

            def __getattr__(self, k):
                return getattr(mig, k)
        return real_report(mutate(res, ("risk", "status", "id"), payload), Mig())

    # check, motion and lockin: their reports from results with the payload in every string (an axis or tag
    # name these take out of a rung's text is plain letters and digits, so the parsed project alone does not put
    # the marker in it); the words each report looks up in its own tables are kept
    reports = {lint: ("severity", "rule", "id"), motion_check: ("severity", "confidence", "id", "rule", "kind"),
               portability: ("severity", "rule", "id", "platform", "target", "kind", "targets", "ratings")}
    real_md = dict((m, m.to_markdown) for m in reports)

    def report_of(m):
        def to_markdown(res, title=None):
            return real_md[m](mutate(res, reports[m], payload), mutate(title, (), payload) if title else title)
        return to_markdown

    def run_main(mod, name, argv):
        rv, out, err = real_run(mod, name, argv)
        if name in RESULT_SCRIPTS and out.strip().startswith("{"):
            out = json.dumps(mutate(json.loads(out), (), payload))
        return rv, out, err
    cli.Scratch.read, cli.run_main, migrate_codesys.report_md = read, run_main, report_md
    for m in reports:
        m.to_markdown = report_of(m)
    try:
        yield
    finally:
        cli.Scratch.read, cli.run_main, migrate_codesys.report_md = real_read, real_run, real_report
        for m in reports:
            m.to_markdown = real_md[m]


def rs(argv):
    """Run one command; graphics (skills/rungstone-plc/scripts/graphics.py, no command of its own) is run through
    its main(). Returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        if argv[0] == "graphics":
            try:
                code = graphics.main(list(argv[1:])) or 0
            except SystemExit as e:
                code = e.code
        else:
            code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def written_md(tmp, skip):
    """The Markdown files under TMP, other than in the fixture copy SKIP."""
    found = set()
    for d, dns, fns in os.walk(tmp):
        if d == skip or d.startswith(skip + os.sep):
            dns[:] = []
            continue
        found |= set(os.path.join(d, f) for f in fns if f.lower().endswith(".md"))
    return found


def copy_fixtures(tmp):
    """The fixture tree under a folder whose name is hostile, so every path a report shows carries the marker."""
    dst = os.path.join(tmp, HOSTILE_DIR)
    shutil.copytree(FIX, os.path.join(dst, "plc"))
    return os.path.join(dst, "plc")


def pairs(fx):
    j = os.path.join
    return [
        (j(fx, "ai_change", "before"), j(fx, "ai_change", "after")),
        (j(fx, "codesys_diff", "Dosing_v1_PLCopen.xml"), j(fx, "codesys_diff", "Dosing_v2_PLCopen.xml")),
        (j(fx, "graphical", "plcopen", "Batch_v1.xml"), j(fx, "graphical", "plcopen", "Batch_v2.xml")),
        (j(fx, "graphical", "rockwell", "Mixer_v1.L5X"), j(fx, "graphical", "rockwell", "Mixer_v2.L5X")),
        (j(fx, "graphical", "siemens", "FB_Conveyor_LAD_v1.xml"), j(fx, "graphical", "siemens", "FB_Conveyor_LAD_v2.xml")),
        (j(fx, "declaration_changes", "v1"), j(fx, "declaration_changes", "v2")),
        (j(fx, "twincat_diff", "v1"), j(fx, "twincat_diff", "v2")),
        (j(fx, "twincat_patterns", "v1"), j(fx, "twincat_patterns", "v2")),
        (j(fx, "twincat_project", "v1"), j(fx, "twincat_project", "v2")),
        (j(fx, "stl", "v1"), j(fx, "stl", "v2")),
        (j(fx, "tag_data", "v1"), j(fx, "tag_data", "v2")),
        (j(fx, "tag_data", "v1"), j(fx, "tag_data", "running")),
        (j(fx, "l5k", "Fill_Station.L5K"), j(fx, "timers_hmi", "Fill_Station.L5X")),
        (j(fx, "estop", "Conveyor_Cell.L5X"), j(fx, "estop", "Conveyor_Cell.L5X")),
        (j(fx, "motion", "rockwell", "Lift_Good.L5X"), j(fx, "motion", "rockwell", "Lift_Bad.L5X")),
        (j(fx, "not_read"), j(fx, "siemens_export_forms")),
    ]


def single_files(fx):
    out = []
    for d, _, files in os.walk(fx):
        for f in sorted(files):
            if not f.lower().endswith((".md", ".json", ".csv")) and "sim" not in d.split(os.sep)[-1:]:
                out.append(os.path.join(d, f))
    return sorted(out)


def runs(fx, tmp, repo=None):
    """(label, argv) for every command that writes Markdown."""
    j = os.path.join
    out = []
    files = single_files(fx)
    for f in files:
        out.append(("parse", ["parse", f]))
        out.append(("check", ["check", f]))
        out.append(("lockin", ["lockin", f]))
    out.append(("motion", ["motion", j(fx, "motion")]))
    for f in files:
        if "motion" in f:
            out.append(("motion", ["motion", f]))
    for a, b in pairs(fx):
        for cmd in ("diff", "review", "what-changed", "changelog-draft"):
            out.append((cmd, [cmd, a, b, "--date", "2026-01-01"] if cmd == "changelog-draft" else [cmd, a, b]))
        out.append(("diff", ["diff", b, a]))
        out.append(("what-changed", ["what-changed", b, a]))
    out.append(("deps", ["deps", "--plc", j(fx, "timers_hmi", "Fill_Station.L5X"), "--hmi",
                         j(fx, "timers_hmi", "FTView_Fill_tags.csv")]))
    out.append(("deps", ["deps", "--plc", j(fx, "ai_change", "after")]))
    pal = j(fx, "codesys_palletizer", "Palletizer_PLCopen.xml")
    sc = sorted(os.listdir(j(fx, "codesys_palletizer", "tests")))
    for entry in ("FB_LayerCounter",):
        out.append(("tests", ["tests", "--program", pal, "--entry", entry, "--scenarios",
                              j(fx, "codesys_palletizer", "tests", "scenarios_layercounter.json"), "--framework",
                              "plain", "--out", j(tmp, "tests-out-%d" % len(entry))]))
    out.append(("simulate", ["simulate", "run", "--program", j(fx, "timers_hmi", "sim", "Fill_Station.st"),
                             "--scenarios", j(fx, "timers_hmi", "sim", "scenarios.json")]))
    out.append(("simulate", ["simulate", "compare", "--source", j(fx, "iec61499_fill", "Fill_61131.st"),
                             "--target", j(fx, "iec61499_fill", "Fill_61499.st"), "--mapping",
                             j(fx, "iec61499_fill", "mapping.csv"), "--scenarios", j(fx, "iec61499_fill", "scenarios.json")]))
    for routine in ("MainProgram/MainRoutine",):
        out.append(("experimental-l5x-rungs", ["experimental-l5x-rungs", "roundtrip",
                                               j(fx, "timers_hmi", "Fill_Station.L5X"), "--routine", routine,
                                               "--out", j(tmp, "rungs-%d.L5X" % len(routine))]))
    for pou in ("LD_Motor",):
        out.append(("experimental-plcopen", ["experimental-plcopen", "roundtrip", j(fx, "graphical", "plcopen",
                                                                                   "Batch_v1.xml"),
                                             "--pou", pou, "--out", j(tmp, "pou-%d.xml" % len(pou))]))
    if repo:
        out.append(("git-setup", ["git-setup", "--repo", repo]))
        out.append(("git-setup", ["git-setup", "--repo", repo, "--check"]))
    for f in (j(fx, "graphical", "rockwell", "Mixer_v2.L5X"), j(fx, "graphical", "plcopen", "Batch_v2.xml"),
              j(fx, "graphical", "siemens", "FB_Conveyor_LAD_v2.xml"), j(fx, "twincat_patterns", "v2")):
        out.append(("graphics", ["graphics", f, "-o", j(tmp, "drawings-%d" % len(out))]))
    out.append(("migrate", ["migrate", pal, "--out", j(tmp, "mig")]))
    out.append(("migrate", ["migrate", j(fx, "codesys_sorter", "Sorter_PLCopen.xml"), "--out", j(tmp, "mig2")]))
    return out


def sweep(mode, tmp, only=None):
    """[(label, argv, exit code, [leaks])]."""
    import md_structure as ms
    fx = copy_fixtures(tmp)
    repo = os.path.join(tmp, HOSTILE_DIR + "repo")
    os.makedirs(repo)
    import subprocess
    subprocess.run(["git", "init", "-q", repo], check=True, capture_output=True)
    results = []
    for label, argv in runs(fx, tmp, repo):
        if only and label not in only:
            continue
        variants = [(label, lambda: hostile(mode, GENTLE if label in GENTLE_COMMANDS else PAYLOAD))]
        if label in RESULT_COMMANDS:
            variants.append(("result:" + label, lambda: hostile_results(PAYLOAD)))
        for name, patch in variants:
            before = written_md(tmp, fx)
            with patch():
                code, out, err = rs(argv)
            if label == "graphics":   # its standard output is a JSON summary; its Markdown is index.md
                out = ""
            results.append((name, argv, code, ms.leaks(out, MARK), out, err))
            for f in sorted(written_md(tmp, fx) - before):   # a report written to a file (PORTABILITY.md, index.md)
                with open(f, encoding="utf-8") as fh:
                    text = fh.read()
                os.remove(f)
                results.append(("file:" + name, argv + [os.path.basename(f)], code, ms.leaks(text, MARK), text, ""))
    return results


if __name__ == "__main__":
    import tempfile
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    mode = sys.argv[1] if len(sys.argv) > 1 else "fields"
    only = set(sys.argv[2:]) or None
    tmp = tempfile.mkdtemp(prefix="md-sweep-", dir=os.path.join(ROOT, ".scratch"))
    for label, argv, code, bad, out, err in sweep(mode, tmp, only):
        rel = [a.replace(tmp, "T") for a in argv]
        print("%s %d leaks=%d out=%d %s" % (label, code, len(bad), len(out), " ".join(x[-40:] for x in rel[1:3])))
        if code == 5:
            print("   ERR", err[-500:])
        for n, why, live in bad[:5]:
            print("   L%d %s: %r" % (n, why, live[:160]))
    shutil.rmtree(tmp, ignore_errors=True)
