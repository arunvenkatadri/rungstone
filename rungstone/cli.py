"""rungstone - Rungstone's exact tools from the command line, with no AI model and no network calls of its own.

Every subcommand runs one of the plugin's own scripts (skills/rungstone-plc/scripts/) in this process, with
the same inputs the assistant would give it, and prints its result as Markdown (default) or JSON (--json).
The logic lives in those scripts; this module only builds their arguments, collects their output and turns
the result into an exit code. Every command runs with this process's network calls refused
(rungstone/netguard.py); git children go through skills/rungstone-plc/scripts/git_safe.py. docs/no-ai-mode.md
says what that covers and what it does not (files on network shares).

Exit codes (the same for every command):
  0  ran; everything given was analysed and there is nothing to flag
  1  ran; the result needs attention (see each command's --help: check findings at or above --fail-on, a diff
     with changes, review questions, simulation scenarios that differ or did not run, a migration whose
     harness differs or whose output fails the OpenPLC check, a git setup check that is not ready), or some
     of the input was not read (the report starts by saying so and lists it under Not read). --exit-zero and
     --fail-on none do not hide input that was not read.
  2  usage error: unknown command or option, missing argument
  3  input error: a file is missing or unreadable, the script refused the input, or nothing given could be
     read, so nothing was analysed (the report starts by saying so)
  4  a network call was attempted and refused (should never happen; please report it)
  5  internal error (a bug; run again with --debug for the traceback)
"""

import argparse
import contextlib
import datetime
import importlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import traceback

from rungstone import netguard

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
WORKBENCH = os.path.join(SCRIPTS, "_shared", "workbench")
SHARED = os.path.join(SCRIPTS, "_shared")
LABEL = "simulated, not hardware-tested"
SEVERITIES = ("high", "medium", "low")

OK, ATTENTION, USAGE, INPUT, NETWORK, INTERNAL = 0, 1, 2, 3, 4, 5

EPILOG = """exit codes: 0 everything analysed, nothing to flag; 1 result needs attention or some input was not
read; 2 usage error; 3 input error or nothing analysed; 4 network call refused; 5 internal error.
See docs/no-ai-mode.md."""


class CliError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


def version():
    try:
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            return json.load(f).get("version", "unknown")
    except (OSError, ValueError):
        return "unknown"


# ---------------------------------------------------------------- running the scripts

def _module(name, folder=SCRIPTS):
    if not os.path.isfile(os.path.join(folder, name + ".py")):
        raise CliError(INTERNAL, "%s.py not found in %s; run rungstone from a full copy of the repository" %
                       (name, folder))
    if folder not in sys.path:
        sys.path.insert(0, folder)
    if folder == SCRIPTS:
        return importlib.import_module(name)
    # workbench and state modules have generic names (server, static, state): load them by path, under a
    # name no other module can take
    key = "rungstone_shared_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, os.path.join(folder, name + ".py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


def call(name, argv, folder=SCRIPTS):
    """Run script NAME's main(argv) in this process. Returns (return value, stdout text, stderr text)."""
    return run_main(_module(name, folder), name, argv)


def experimental(name):
    """An experimental draft writer from rungstone/experimental/, or None when this copy does not have it."""
    full = "rungstone.experimental." + name
    try:
        if importlib.util.find_spec(full) is None:
            return None
    except ImportError:
        return None
    return importlib.import_module(full)


def call_experimental(name, argv):
    mod = experimental(name)
    if mod is None:
        raise CliError(INTERNAL, "rungstone/experimental/%s.py is not in this copy of Rungstone" % name)
    return run_main(mod, name, argv)


def run_main(mod, name, argv):
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rv = mod.main(argv)
    except SystemExit as e:
        if e.code in (None, 0):
            return 0, out.getvalue(), err.getvalue()
        if isinstance(e.code, int):
            msg = err.getvalue().strip().splitlines()
            raise CliError(USAGE if e.code == 2 else INPUT, msg[-1] if msg else "%s.py stopped (%d)" % (name, e.code))
        raise CliError(INPUT, str(e.code))
    return rv, out.getvalue(), err.getvalue()


def need_files(paths, dirs_ok=True):
    for p in paths:
        if not os.path.exists(p):
            raise CliError(INPUT, "no such file or folder: %s" % p)
        if os.path.isdir(p) and not dirs_ok:
            raise CliError(INPUT, "%s is a folder; give a file" % p)


NOT_PLC_EXT = (".md", ".markdown", ".pdf", ".doc", ".docx", ".odt", ".rtf", ".htm", ".html", ".png", ".jpg",
               ".jpeg", ".gif", ".svg", ".zip", ".7z", ".py", ".js", ".exe", ".dll")


def plc_files(paths, json_ok=False):
    """Files as given; folders searched for PLC project files the same way diff_exports.py does. A named file
    that is not a PLC file (by extension, or because parse_project.py cannot identify its format at all) is an
    input error. A file recognised as a PLC export that Rungstone has no reader for is run like any other: the
    report lists it under Not read and the exit code says so (covered())."""
    need_files(paths)
    pp = _module("parse_project")
    for p in paths:
        if os.path.isdir(p) or (json_ok and p.lower().endswith(".json")):
            continue
        if p.lower().endswith(NOT_PLC_EXT):
            raise CliError(INPUT, "%s is not a supported PLC file" % p)
        if pp.parse_file(p, pp.Ctx([])).get("format") == "unknown":
            raise CliError(INPUT, "%s is not a supported PLC file: its format could not be identified" % p)
    files = _module("diff_exports").expand(paths)
    if not files:
        raise CliError(INPUT, "no PLC project files found in %s" % ", ".join(paths))
    return files


def covered(rc, res):
    """The exit code once what was not read is counted: 3 when nothing was analysed, at least 1 when some
    input was not read. Every command's result carries parse_project.coverage() as "coverage"."""
    cov = (res or {}).get("coverage") or {}
    if cov.get("status") == "none":
        sys.stderr.write("rungstone: nothing was analysed: no logic or tags in the input given could be read (see Not read)\n")
        return INPUT
    if cov.get("status") == "partial":
        sys.stderr.write("rungstone: not everything was analysed: %d file(s) or object(s) were not read "
                         "(see Not read)\n" % cov.get("items_not_read", 0))
        return max(rc, ATTENTION)
    return rc


def emit(args, md, data):
    """Print (or write to -o) the Markdown or, with --json, the JSON form of a result."""
    text = _module("page_text").json_text(data) + "\n" if args.json else md.rstrip("\n") + "\n"
    if args.output:
        d = os.path.dirname(os.path.abspath(args.output))
        os.makedirs(d, exist_ok=True)
        with open(args.output, "x" if getattr(args, "_no_overwrite", False) else "w", encoding="utf-8") as f:
            f.write(text)
        sys.stderr.write("wrote %s\n" % args.output)
    else:
        sys.stdout.write(text)


class Scratch(object):
    """A temporary folder for a script's -o/--md files, removed afterwards."""

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="rungstone-cli-")
        return self

    def path(self, name):
        return os.path.join(self.dir, name)

    def read(self, name, as_json=False):
        p = self.path(name)
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8") as f:
            return json.load(f) if as_json else f.read()

    def __exit__(self, *exc):
        shutil.rmtree(self.dir, ignore_errors=True)


def suspected(args):
    out = []
    for n in getattr(args, "allow_suspected", None) or []:
        out += ["--allow-suspected", n]
    return out


def _mt():
    """_shared/mdtext.py: every value from an export or a user's file goes into Markdown through it."""
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    return importlib.import_module("_shared.mdtext")


def label(k, table=False):
    """A field name of Rungstone's own data as words (data_type -> data type); anything else as code."""
    mt = _mt()
    return k.replace("_", " ") if isinstance(k, str) and mt.KEY_RE.match(k) else mt.code(k, table=table)


# ---------------------------------------------------------------- commands

def cmd_parse(a):
    need_files(a.files)
    with Scratch() as s:
        call("parse_project", a.files + ["-o", s.path("parse.json")] + suspected(a))
        res = s.read("parse.json", True)
    mt = _mt()
    C, T = mt.code, mt.cell
    lines = ["# Parse summary", ""] + _module("parse_project").coverage_md(res.get("coverage"))
    for pr in res.get("projects", []):
        st = pr.get("stats", {})
        lines += ["## %s" % C(pr.get("file")), "", "- Format: %s" % mt.key(pr.get("format", "?"))]
        for key in ("target", "controller"):
            v = pr.get(key)
            if isinstance(v, dict):
                v = ", ".join("%s %s" % (label(k), C(x)) for k, x in v.items() if x not in (None, ""))
            elif v:
                v = C(v)
            if v:
                lines.append("- %s: %s" % (key.capitalize(), v))
        lines.append("")
        if st:
            lines += ["| Item | Count |", "|---|---|"] + ["| %s | %s |" % (label(k, True), T(v)) for k, v in st.items()] + [""]
        if pr.get("language_support"):
            lines += ["| Language in this file | Read |", "|---|---|"] + \
                     ["| %s | %s |" % (T(k), T(v)) for k, v in pr["language_support"].items()] + [""]
        pl = pr.get("project_listing") or {}
        if pl.get("files"):
            lines += ["| Listed file | Status |", "|---|---|"] + \
                     ["| %s | %s |" % (T(f["path"]), T(f.get("status"))) for f in pl["files"]] + [""]
        if pl.get("libraries"):
            lines += ["| Library | Kind | Resolution |", "|---|---|---|"] + \
                     ["| %s | %s | %s |" % (T(x["name"]), T(x.get("kind")),
                                           T(x.get("resolution_set") or x.get("resolution") or "")) for x in pl["libraries"]] + [""]
        for w in pr.get("warnings", []) or []:
            lines.append("- Warning: %s" % C(w if isinstance(w, str) else json.dumps(w)))
        if pr.get("warnings"):
            lines.append("")
    if res.get("excluded_safety"):
        lines += ["## Safety-related logic excluded", "",
                  "These items were not read, shown or analysed. Review safety logic in the vendor's safety tools.", "",
                  "| Item | Kind | Why | Confidence |", "|---|---|---|---|"]
        lines += ["| %s | %s | %s | %s |" % (T(e.get("name")), T(e.get("kind")), T(e.get("reason")),
                                             T(e.get("confidence"))) for e in res["excluded_safety"]]
        lines.append("")
    if res.get("not_read"):
        lines += ["## Not read", "", "These were not read or analysed.", "",
                  "| File | Item | Why |", "|---|---|---|"]
        lines += ["| %s | %s | %s |" % (T(e.get("file")), T(e.get("item")), T(e.get("reason")))
                  for e in res["not_read"]]
        lines.append("")
    if res.get("third_party"):
        lines += ["## Looks like library, vendor or OEM code", ""]
        lines += ["- %s (%s)" % (C(e.get("name")), C(e.get("file"))) for e in res["third_party"]] + [""]
    lines += ["Tag data values are intentionally left out. `--json` gives the full parse."]
    emit(a, "\n".join(lines), res)
    return covered(OK, res)


def cmd_check(a):
    files = plc_files(a.files)
    with Scratch() as s:
        call("lint", files + ["-o", s.path("check.json"), "--md", s.path("check.md")] +
             ["--title", a.title or ", ".join(os.path.basename(os.path.normpath(x)) for x in a.files)] +
             suspected(a))
        res, md = s.read("check.json", True), s.read("check.md")
    emit(a, md, res)
    if a.fail_on == "none":
        return covered(OK, res)
    levels = SEVERITIES[:SEVERITIES.index(a.fail_on) + 1]
    return covered(ATTENTION if any(res.get("summary", {}).get(l, 0) for l in levels) else OK, res)


def cmd_motion(a):
    files = plc_files(a.files)
    with Scratch() as s:
        call("motion_check", files + ["-o", s.path("motion.json"), "--md", s.path("motion.md")] +
             ["--title", a.title or ", ".join(os.path.basename(os.path.normpath(x)) for x in a.files)] +
             suspected(a))
        res, md = s.read("motion.json", True), s.read("motion.md")
    emit(a, md, res)
    if a.fail_on == "none":
        return OK
    levels = SEVERITIES[:SEVERITIES.index(a.fail_on) + 1]
    return ATTENTION if any(res.get("summary", {}).get(l, 0) for l in levels) else OK


def diff_has_changes(res):
    sm = res.get("summary", {})
    if any(v for k, v in sm.items() if k != "safety_items" and isinstance(v, int) and not isinstance(v, bool)):
        return True
    if sm.get("graph_changes"):
        return True
    if any(x.get("change") in ("added", "removed") or str(x.get("change", "")).startswith("changed")
           for x in res.get("safety", [])):
        return True
    return bool(res.get("third_party"))


def diff_inputs(a, ap_error):
    argv = []
    if a.git:
        if a.old or a.new:
            ap_error("--git takes one or two revisions and no OLD/NEW paths")
        if len(a.git) > 2:
            ap_error("--git takes one or two revisions")
        if not os.path.isdir(a.repo):
            raise CliError(INPUT, "no such folder: %s" % a.repo)
        argv += ["--git"] + a.git + ["--repo", a.repo]
        for p in a.path:
            argv += ["--path", p]
    else:
        if not (a.old and a.new):
            ap_error("give OLD and NEW (files or folders), or --git REV [REV]")
        need_files([a.old, a.new])
        argv += [a.old, a.new]
    for g in a.exclude:
        argv += ["--exclude", g]
    if getattr(a, "acd_untested", False):
        argv.append("--acd-untested")
    return argv + suspected(a)


def open_page(a, path, what):
    """Before anything else of a run that writes an HTML page at PATH: check that it is not inside an input, and
    replace a page an earlier run left there, so that a run that fails in any way leaves no page to misread."""
    try:
        _module("change_report").outside_inputs(path, [a.repo] if a.git else [x for x in (a.old, a.new) if x], what)
    except SystemExit as e:
        raise CliError(INPUT, str(e.code))
    _module("page_text").open_page(path)


def page_failed(command, page):
    """The comparison is out in full and the page is not: say why. Returns the exit code."""
    sys.stderr.write("rungstone %s: %s%s\n" % (command, "" if page.get("built") else "internal error: ", page["error"]))
    return INTERNAL


def cmd_diff(a):
    if a.ladder_html:
        open_page(a, a.ladder_html, "--ladder-html")
    argv = diff_inputs(a, a._error)
    if a.svg_dir:
        argv += ["--svg-dir", a.svg_dir]
    if a.ladder_html:
        argv += ["--ladder-html", a.ladder_html]
    with Scratch() as s:
        call("diff_exports", argv + ["--context", str(a.context), "-o", s.path("diff.json"), "--md", s.path("diff.md")])
        res, md = s.read("diff.json", True), s.read("diff.md")
    emit(a, md, res)
    if (res.get("ladder_page") or {}).get("error"):
        return page_failed("diff", res["ladder_page"])
    return covered(ATTENTION if diff_has_changes(res) and not a.exit_zero else OK, res)


def cmd_review(a):
    if a.diff:
        if a.git or a.old or a.new:
            a._error("--diff takes no other inputs")
        need_files([a.diff], dirs_ok=False)
        argv = ["--diff", a.diff]
    else:
        argv = diff_inputs(a, a._error)
    with Scratch() as s:
        call("review_change", argv + ["-o", s.path("review.json"), "--md", s.path("review.md")])
        res, md = s.read("review.json", True), s.read("review.md")
    emit(a, md, res)
    return covered(ATTENTION if res.get("questions") and not a.exit_zero else OK, res)


def report_not_read(rc, res):
    """A what-changed report's exit code once what was not read is counted: at least 1 when any input, or any
    part of it, was not read, also with --exit-zero (the exit code contract: --exit-zero never hides input that
    was not read)."""
    g = (res or {}).get("summary", {}).get("gaps", {})
    n = (g.get("not_read") or 0) + (g.get("partly_read") or 0)
    if ((res or {}).get("coverage") or {}).get("status") == "none":
        return covered(rc, res)   # 3: neither side held anything that could be read
    return max(rc, ATTENTION) if n else rc   # the report lists them under Could not read or compare


def report_has_findings(res):
    """A what-changed report needs a person when anything changed, anything needs attention, or anything could
    not be read or compared."""
    sm = res.get("summary", {})
    g = sm.get("gaps", {})
    return bool(sm.get("changed") or sm.get("attention") or g.get("not_read") or g.get("partly_read")
                or g.get("safety_excluded"))


def cmd_what_changed(a):
    if a.html:
        open_page(a, a.html, "--html")
    argv = diff_inputs(a, a._error)
    inputs = [a.repo] if a.git else [a.old, a.new]
    cr = _module("change_report")
    svg = a.svg_dir
    if not svg and a.output:
        svg = os.path.splitext(a.output)[0] + "-drawings"
    try:
        for what, p in (("-o", a.output), ("--svg-dir", svg)):
            if p:
                cr.outside_inputs(p, inputs, what)
    except SystemExit as e:
        raise CliError(INPUT, str(e.code))
    if svg:
        argv += ["--svg-dir", svg]
    if a.html:
        argv += ["--html", a.html]
    link_base = os.path.dirname(os.path.abspath(a.output)) if a.output else os.getcwd()
    with Scratch() as s:
        call("change_report", argv + ["--context", str(a.context), "-o", s.path("report.json"),
                                      "--md", s.path("report.md"), "--link-base", link_base])
        res, md = s.read("report.json", True), s.read("report.md")
    emit(a, md, res)
    if (res.get("page") or {}).get("error"):
        return page_failed("what-changed", res["page"])
    return report_not_read(ATTENTION if report_has_findings(res) and not a.exit_zero else OK, res)


def cmd_changelog_draft(a):
    """The same comparison what-changed runs (or a saved what-changed --json report), drafted as a changelog
    entry by changelog_draft.py. No second comparison: the draft is made from that one report. -o is only ever a
    new file, never inside an input (except its .rungstone/ folder) or a git directory."""
    cd = _module("changelog_draft")
    if a.date and not cd.DATE_RE.match(a.date):
        a._error("--date must be YYYY-MM-DD")
    if a.report:
        if a.git or a.old or a.new:
            a._error("--report takes no other inputs")
        need_files([a.report], dirs_ok=False)
    else:
        argv = diff_inputs(a, a._error)
    date = a.date or datetime.date.today().isoformat()
    try:
        if a.report:
            try:
                with open(a.report, encoding="utf-8") as f:
                    res = json.load(f)
            except ValueError as e:
                raise CliError(INPUT, "%s is not a JSON report: %s" % (a.report, e))
            cd.check_report(res)
            if a.output:
                check = lambda: cd.check_output(a.output, a.report, res)
                check()
        else:
            if a.output:
                inputs = [cd.work_tree_top(a.repo)] if a.git else [a.old, a.new]
                check = lambda: cd.check_output(a.output, inputs=inputs)
                check()
                _module("change_report").outside_inputs(a.output, [a.repo] if a.git else [a.old, a.new], "-o")
            with Scratch() as s:
                call("change_report", argv + ["--context", str(a.context), "-o", s.path("report.json")])
                res = s.read("report.json", True)
        md = cd.draft(res, date)
    except SystemExit as e:
        raise CliError(INPUT, str(e.code))
    data = {"tool": "rungstone/changelog_draft", "date": date, "draft": md, "report_summary": res["summary"]}
    if a.output:
        text = _module("page_text").json_text(data) + "\n" if a.json else md.rstrip("\n") + "\n"
        try:
            cd.write(a.output, text, check)
        except SystemExit as e:
            raise CliError(INPUT, str(e.code))
        sys.stderr.write("wrote %s\n" % a.output)
    else:
        emit(a, md, data)
    return report_not_read(ATTENTION if report_has_findings(res) and not a.exit_zero else OK, res)


def cmd_deps(a):
    need_files(a.hmi + ([a.mapping] if a.mapping else []))
    argv = ["--plc"] + plc_files(a.plc, json_ok=True)
    if a.hmi:
        argv += ["--hmi"] + a.hmi
    if a.target:
        argv += ["--target", a.target]
    if a.mapping:
        argv += ["--mapping", a.mapping]
    with Scratch() as s:
        call("dependency_map", argv + suspected(a) + ["-o", s.path("deps.json"), "--md", s.path("deps.md")])
        res, md = s.read("deps.json", True), s.read("deps.md")
    emit(a, md, res)
    return covered(OK, res)


def _sim_md_run(res):
    mt = _mt()
    C, T = mt.code, mt.cell
    lines = ["# Simulation: %s" % C(res.get("program")), ""] + _module("parse_project").coverage_md(res.get("coverage")) + [
             "Results are %s." % LABEL, "",
             "| Scenario | Name | Result | Final values |", "|---|---|---|---|"]
    for sc in res.get("scenarios", []):
        fin = ", ".join("%s=%s" % (k, json.dumps(v)) for k, v in (sc.get("final") or {}).items())
        lines.append("| %s | %s | %s | %s |" % (T(sc.get("id")), T(sc.get("name", "")),
                                                mt.word(sc.get("verdict"), ("ran", "error", "match", "differs"), True)
                                                + (": " + T(sc["reason"]) if sc.get("reason") else ""),
                                                T(fin) if fin else ""))
    lines += ["", "## Approximations", ""] + ["- %s" % C(x) for x in res.get("approximations", [])]
    return "\n".join(lines)


def _sim_md_compare(res):
    mt = _mt()
    C, T = mt.code, mt.cell
    sm = res.get("summary", {})
    lines = ["# Simulation compare: %s vs %s" % (C(res.get("source")), C(res.get("target"))), ""] + \
        _module("parse_project").coverage_md(res.get("coverage")) + ["Results are %s." % LABEL, "",
             "Summary: %s" % ", ".join("%s %s" % (v, label(k)) for k, v in sm.items()), "",
             "| Scenario | Name | Result | Detail |", "|---|---|---|---|"]
    for r in res.get("runs", []):
        detail = r.get("reason") or ""
        if r.get("differences"):
            detail = "; ".join(json.dumps(d, ensure_ascii=False) for d in r["differences"][:5])
        lines.append("| %s | %s | %s | %s |" % (T(r.get("id")), T(r.get("name") or ""),
                                                mt.word(r.get("verdict"), ("match", "differs", "error", "ran"), True),
                                                T(detail) if detail else ""))
    lines += ["", "## Approximations", ""] + ["- %s" % C(x) for x in res.get("approximations", [])]
    return "\n".join(lines)


def cmd_simulate(a):
    with Scratch() as s:
        if a.sim == "run":
            need_files([a.program, a.scenarios], dirs_ok=False)
            argv = ["run", "--program", a.program, "--scenarios", a.scenarios] + (["--entry", a.entry] if a.entry else [])
        else:
            need_files([a.source, a.target, a.mapping, a.scenarios], dirs_ok=False)
            argv = ["compare", "--source", a.source, "--target", a.target, "--mapping", a.mapping,
                    "--scenarios", a.scenarios, "--tolerance", str(a.tolerance)]
            for flag, v in (("--source-entry", a.source_entry), ("--target-entry", a.target_entry),
                            ("--state-dir", a.state_dir)):
                if v:
                    argv += [flag, v]
        rv, _, err = call("simulate", argv + ["-o", s.path("sim.json")])
        res = s.read("sim.json", True)
    if res is None:
        raise CliError(INPUT, (err.strip().splitlines() or ["the simulator produced no result"])[-1])
    if a.sim == "run":
        emit(a, _sim_md_run(res), res)
        bad = [x for x in res.get("scenarios", []) if x.get("verdict") != "ran"]
    else:
        emit(a, _sim_md_compare(res), res)
        bad = [x for x in res.get("runs", []) if x.get("verdict") != "match"]
    return covered(ATTENTION if bad and not a.exit_zero else OK, res)


def cmd_tests(a):
    need_files([a.program, a.scenarios], dirs_ok=False)
    argv = ["--program", a.program, "--entry", a.entry, "--scenarios", a.scenarios, "--framework", a.framework,
            "-o", a.out]
    if (a.openplc or a.with_source) and a.framework != "plain":
        a._error("--openplc and --with-source work with --framework plain only")
    if a.openplc:
        argv.append("--openplc")
    if a.with_source:
        argv.append("--with-source")
    _, out, _ = call("make_tests", argv)
    res = json.loads(out)
    mt = _mt()
    lines = ["# Unit tests for %s (%s)" % (mt.code(res.get("fb")), a.framework), "",
             "Expected values come from the scan-cycle simulator: %s." % LABEL, "", "Files written:", ""]
    lines += ["- %s" % mt.code(p) for p in res.get("written", [])] + ["", "| Test | Cycles | Asserts |", "|---|---|---|"]
    lines += ["| %s | %s | %s |" % (mt.cell(t["id"]), mt.cell(t["cycles"]), mt.cell(t["asserts"]))
              for t in res.get("tests", [])]
    if res.get("notes"):
        lines += ["", "Notes:", ""] + ["- %s" % mt.code(n) for n in res["notes"]]
    emit(a, "\n".join(lines), res)
    return OK


def cmd_lockin(a):
    argv = plc_files(a.files)
    if a.targets:
        argv += ["--targets", a.targets]
    if a.title:
        argv += ["--title", a.title]
    with Scratch() as s:
        call("portability", argv + suspected(a) + ["-o", s.path("lockin.json"), "--md", s.path("lockin.md")])
        res, md = s.read("lockin.json", True), s.read("lockin.md")
    emit(a, md, res)
    return covered(OK, res)


def cmd_migrate(a):
    need_files(a.files, dirs_ok=False)
    argv = list(a.files) + ["--out", a.out, "--scan-ms", str(a.scan_ms)]
    if a.name:
        argv += ["--name", a.name]
    for sc in a.scenarios:
        if "=" not in sc:
            a._error("--scenarios takes FB=FILE")
        need_files([sc.split("=", 1)[1]], dirs_ok=False)
        argv += ["--scenarios", sc]
    _, out, _ = call("migrate_codesys", argv + suspected(a))
    res = json.loads(out)
    c = res.get("counts", {})
    mt = _mt()
    C, T = mt.code, mt.cell
    lines = ["# CODESYS migration draft", ""] + _module("parse_project").coverage_md(res.get("coverage")) + [
             "Output folder: %s. Full report: %s." % (C(res.get("written")), C(res.get("report"))),
             "", "This is a draft for an engineer to review. Harness results are %s." % LABEL, "",
             "| Result | Count |", "|---|---|"] + ["| %s | %s |" % (label(k, True), T(v)) for k, v in c.items()]
    lines += ["", "- TODO markers left for an engineer: %s" % C(res.get("todo_markers")),
              "- OpenPLC check errors: %s" % C(res.get("openplc_check")), "",
              "| POU | Kind | Result |", "|---|---|---|"]
    lines += ["| %s | %s | %s |" % (T(p.get("name")), T(p.get("kind")), T(p.get("result"))) for p in res.get("pous", [])]
    if res.get("harness"):
        lines += ["", "| Harness block | Status | Compare |", "|---|---|---|"]
        lines += ["| %s | %s | %s |" % (T(h.get("fb")), T(h.get("status")), T(json.dumps(h.get("compare"))))
                  for h in res["harness"]]
    if res.get("not_read"):
        lines += [""] + _module("parse_project").not_read_md(res["not_read"], "## Not read: not migrated, interface only")
    emit(a, "\n".join(lines), res)
    differs = any(isinstance(h.get("compare"), dict) and h["compare"].get("differs")
                  for h in res.get("harness", []))
    return covered(ATTENTION if (differs or res.get("openplc_check")) and not a.exit_zero else OK, res)


def cmd_git_setup(a):
    if not os.path.isdir(a.repo):
        raise CliError(INPUT, "no such folder: %s" % a.repo)
    argv = ["--repo", a.repo]
    for p in a.pattern:
        argv += ["--pattern", p]
    for flag in ("no_defaults", "write", "check", "remove"):
        if getattr(a, flag):
            argv.append("--" + flag.replace("_", "-"))
    _, out, _ = call("git_setup", argv)
    res = json.loads(out)
    title = "check" if a.check else ("remove" if a.remove else "setup")
    mt = _mt()
    gs = _module("git_setup")
    notes = (gs.NOTE_REMOVE, gs.NOTE_SETUP)
    lines = ["# git textconv %s: %s" % (title, mt.code(res.get("repo"))), ""]
    for k, v in res.items():
        if k == "repo":
            continue
        if isinstance(v, list):
            lines += ["- %s:" % label(k)] + ["  - %s" % mt.code(x) for x in v] if v else ["- %s: none" % label(k)]
        elif isinstance(v, bool) or v is None or (isinstance(v, int)):
            lines.append("- %s: %s" % (label(k), v))
        else:
            lines.append("- %s: %s" % (label(k), v if k == "note" and v in notes else mt.code(v)))
    emit(a, "\n".join(lines), res)
    if a.check and not res.get("ready"):
        return ATTENTION
    return OK


def cmd_workbench(a):
    folder = os.path.abspath(a.folder)
    if not os.path.isdir(folder):
        raise CliError(INPUT, "no such folder: %s" % folder)
    sd = os.path.join(folder, ".rungstone")
    if not os.path.isdir(sd):
        if not a.init:
            raise CliError(INPUT, "%s has no .rungstone/ folder; add --init to create one" % folder)
        call("state", ["--dir", folder, "init"], folder=SHARED)
    if a.static:
        call("static", ["--state-dir", sd, "-o", a.static], folder=WORKBENCH)
        sys.stderr.write("wrote %s (a single page; record decisions with the live workbench)\n" % a.static)
        return OK
    srv_mod = _module("server", WORKBENCH)
    try:
        srv = srv_mod.Workbench(sd, "127.0.0.1", a.port)
    except OSError as e:
        raise CliError(INPUT, "cannot listen on 127.0.0.1:%d: %s" % (a.port, e))
    sys.stdout.write(json.dumps({"url": srv.url, "state_dir": srv.state_dir, "bind": "127.0.0.1",
                                 "stop": "Ctrl+C"}) + "\n")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return OK


DRAFT_WARNING = ("EXPERIMENTAL. This is an untested draft: it has not been imported into Studio 5000 Logix Designer and "
                 "Logix Designer has not checked it. For an engineer to review; the engineer owns every decision "
                 "about it.")


def cmd_l5x_rungs(a):
    from rungstone.experimental import printable
    guard_report(a, a.export, a.out)
    need_files([a.export], dirs_ok=False)
    _, out, _ = call_experimental("l5x_rungs", [a.export, "--routine", a.routine, "--out", a.out])
    res = json.loads(out)
    mt = _mt()
    C = mt.code
    lines = ["# Ladder rungs as a rung-level .L5X draft (experimental)", "", "**%s**" % DRAFT_WARNING, "",
             "- Written: %s (a new file; the input was only read)" % C(res["written"]),
             "- Draft file sha256 %s (the file as checked; compare it with the file in hand before review)"
             % C(res.get("sha256")),
             "- Routine: %s, %d rungs" % (C(res["routine"]), res["rungs"]),
             "- Each rung's graph, re-read from the written file, is identical to the graph written: %s"
             % ("yes" if res.get("graphs_identical") else "no"),
             "- Rung text identical to the export's, ignoring spaces: %d of %d"
             % (res["text_identical_ignoring_spaces"], res["rungs"])]
    if res.get("rungs_with_placeholder_operands"):
        lines.append("- Rungs with a ? operand (an unset value; real Studio 5000 exports carry these, the "
                     "import/export manual does not describe them), written as the export had them: %s"
                     % ", ".join(mt.num(x) for x in res["rungs_with_placeholder_operands"]))
    lines += ["", C(res["notice"])]
    ctx = res.get("context") or {}
    if any(ctx.values()):
        lines.append("Copied from the source export: %s." % "; ".join(
            "%s: %s" % (label(k), mt.codes(v)) for k, v in ctx.items() if v))
    if res.get("tags_not_in_source"):
        lines.append("Names the rungs use that the source export does not define as tags, data types, add-on "
                     "instructions, routines or programs, so nothing was copied for them (they must already exist in "
                     "the project): %s." % mt.codes(res["tags_not_in_source"]))
    for x in res.get("not_established") or []:
        lines.append("Not established: %s: %s." % (C(x["reference"]), C(x["why"])))
    if res.get("safety_check"):
        lines += ["", C(res["safety_check"])]
    if res.get("draft_marker"):
        lines.append("Every rung comment opens with the draft marker line %s, so that the draft stays marked "
                     "after import; the rung logic is unchanged. Delete the line once the rung has been reviewed."
                     % C(res["draft_marker"]))
    emit(a, printable("\n".join(lines)), dict(res, warning=DRAFT_WARNING))
    return OK


# ---------------------------------------------------------------- doctor

FIX = os.path.join(ROOT, "fixtures", "plc")


def _printable(text):
    """Names in a report come from the export: control and format characters are written as escapes."""
    import unicodedata
    return "".join(ch if ch in "\n\t" or not unicodedata.category(ch).startswith("C")
                   else ch.encode("unicode_escape").decode("ascii") for ch in text)


PLCOPEN_WARNING = ("EXPERIMENTAL. This is an untested draft: it has not been imported into any PLC editor (CODESYS, "
                   "OpenPLC Editor, Beremiz or another) and no editor or compiler has checked it. For an engineer to "
                   "review; the engineer owns every decision about it.")


def cmd_plcopen(a):
    guard_report(a, a.export, a.out, a.schema)
    need_files([a.export], dirs_ok=False)
    name, argv = "plcopen", [a.export, "--pou", a.pou, "--out", a.out]
    if a.schema:
        need_files([a.schema], dirs_ok=False)
        argv += ["--schema", a.schema]
    _, out, _ = call_experimental(name, argv)
    res = json.loads(out)
    mt = _mt()
    C = mt.code
    lines = ["# %s POU as a PLCopen TC6 2.01 XML draft (experimental)" % mt.word(res["language"], ("LD", "FBD")), "",
             "**%s**" % PLCOPEN_WARNING, "",
             "- Written: %s (a new file; the input was only read)" % C(res["written"]),
             "- Draft file sha256 %s (the file as checked; compare it with the file in hand before review)"
             % C(res.get("sha256")),
             "- POU: %s, %d elements, %d wires" % (C(res["pou"]), res["elements"], res["wires"]),
             "- Re-read from the written file, the body gives the same graph: %s"
             % ("yes" if res.get("graph_identical") else "no"),
             "- Schema check: %s" % C(res["schema_check"])]
    copied = res.get("copied") or {}
    if any(copied.values()):
        lines.append("- Copied unchanged from the source export: %s" % "; ".join(
            "%s: %s" % (label(k), mt.codes(v)) for k, v in copied.items() if v))
    lines += ["", C(res["notice"])]
    if res.get("draft_marker"):
        lines.append("The POU's documentation opens with the draft marker line %s, so that the draft stays marked "
                     "after import; the logic is unchanged. Copied data types and POUs carry no marker. Delete the "
                     "line once the POU has been reviewed." % C(res["draft_marker"]))
    emit(a, _printable("\n".join(lines)), dict(res, warning=PLCOPEN_WARNING))
    return OK


def self_tests():
    """(name, argv) pairs: one run of every command on the repository's fixtures."""
    f = lambda *p: os.path.join(FIX, *p)  # noqa: E731
    pal = f("codesys_palletizer", "Palletizer_PLCopen.xml")
    return [
        ("parse", ["parse", f("estop", "Conveyor_Cell.L5X")]),
        ("check", ["check", pal, "--fail-on", "none"]),
        ("motion", ["motion", f("motion", "st", "Axis_Good.st"), f("motion", "rockwell", "Lift_Bad.L5X"),
                    "--fail-on", "none"]),
        ("diff", ["diff", f("codesys_diff", "Dosing_v1_PLCopen.xml"), f("codesys_diff", "Dosing_v2_PLCopen.xml"),
                  "--exit-zero"]),
        ("diff (graphical, SVG)", ["diff", f("graphical", "plcopen", "Batch_v1.xml"), f("graphical", "plcopen", "Batch_v2.xml"),
                                   "--svg-dir", "{tmp}/svg", "--exit-zero"]),
        ("diff (ladder page)", ["diff", f("ladder_page", "v1", "Filler.L5X"), f("ladder_page", "v2", "Filler.L5X"),
                                "--ladder-html", "{tmp}/ladder.html", "--exit-zero"]),
        ("review", ["review", f("codesys_diff", "Dosing_v1_PLCopen.xml"), f("codesys_diff", "Dosing_v2_PLCopen.xml"),
                    "--exit-zero"]),
        ("what-changed (mixed, with gaps)", ["what-changed", os.path.join(ROOT, "fixtures", "plc", "ai_change", "before"),
                                             os.path.join(ROOT, "fixtures", "plc", "ai_change", "after"),
                                             "--svg-dir", "{tmp}/what-changed", "--exit-zero"]),
        ("changelog-draft", ["changelog-draft", os.path.join(ROOT, "fixtures", "plc", "ai_change", "before"),
                             os.path.join(ROOT, "fixtures", "plc", "ai_change", "after"), "--exit-zero"]),
        ("deps", ["deps", "--plc", f("timers_hmi", "Fill_Station.L5X"), "--hmi", f("timers_hmi", "FTView_Fill_tags.csv")]),
        ("simulate run", ["simulate", "run", "--program", f("timers_hmi", "Fill_Station.L5X"),
                          "--scenarios", f("timers_hmi", "sim", "scenarios.json")]),
        ("simulate compare", ["simulate", "compare", "--source", f("iec61499_fill", "Fill_61131.st"),
                              "--target", f("iec61499_fill", "Fill_61499.st"), "--mapping", f("iec61499_fill", "mapping.csv"),
                              "--scenarios", f("iec61499_fill", "scenarios.json")]),
        ("tests", ["tests", "--program", pal, "--entry", "FB_LayerCounter", "--scenarios",
                   f("codesys_palletizer", "tests", "scenarios_layercounter.json"), "--framework", "plain",
                   "--out", "{tmp}/tests"]),
        ("lockin", ["lockin", pal]),
        ("experimental-l5x-rungs", ["experimental-l5x-rungs", "roundtrip", f("timers_hmi", "Fill_Station.L5X"),
                                    "--routine", "MainProgram/MainRoutine", "--out", "{tmp}/draft_rungs.L5X"]),
        ("migrate", ["migrate", pal, "--out", "{tmp}/migrated", "--exit-zero"]),
        ("experimental-plcopen", ["experimental-plcopen", "roundtrip", f("graphical", "plcopen", "Batch_v1.xml"),
                                  "--pou", "LD_Motor", "--out", "{tmp}/draft_pou.xml"]),
    ] + ([("git-setup --check", ["git-setup", "--check", "--repo", ROOT])]
         if os.path.exists(os.path.join(ROOT, ".git")) and shutil.which("git") else [])


def cmd_doctor(a):
    rows, worst, seen = [], OK, len(netguard.attempts())
    py_ok = sys.version_info >= (3, 9)
    rows.append(("Python 3.9 or later", "ok" if py_ok else "no", sys.version.split()[0]))
    scripts_ok = os.path.isdir(SCRIPTS)
    rows.append(("Rungstone scripts", "ok" if scripts_ok else "missing", SCRIPTS))
    if not (py_ok and scripts_ok):
        worst = INPUT
    # workbench: binds to 127.0.0.1 and refuses any other address
    if os.path.isdir(WORKBENCH):
        srv_mod = _module("server", WORKBENCH)
        tmp = tempfile.mkdtemp(prefix="rungstone-doctor-")
        try:
            os.makedirs(os.path.join(tmp, ".rungstone"))
            srv = srv_mod.Workbench(os.path.join(tmp, ".rungstone"), "127.0.0.1", 0)
            host = srv.server_address[0]
            srv.server_close()
            try:
                srv_mod.Workbench(os.path.join(tmp, ".rungstone"), "0.0.0.0", 0).server_close()
                refused = False
            except ValueError:
                refused = True
            good = host == "127.0.0.1" and refused
            rows.append(("Workbench binds to 127.0.0.1 only", "ok" if good else "no",
                         "listened on %s; 0.0.0.0 %s" % (host, "refused" if refused else "accepted")))
            worst = worst if good else INTERNAL
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    # every command on the fixtures, with the network guard on
    if os.path.isdir(FIX):
        tmp = tempfile.mkdtemp(prefix="rungstone-doctor-")
        try:
            for name, argv in self_tests():
                argv = [x.replace("{tmp}", tmp) for x in argv]
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    rc = run(argv)
                ok = rc in (OK, ATTENTION)
                rows.append(("Self-test: %s" % name, "ok" if ok else "failed", "exit %d" % rc))
                if not ok:
                    worst = max(worst, rc)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    else:
        rows.append(("Self-test", "skipped", "fixtures/ not found (they are in the repository and its source zip)"))
    refused = netguard.attempts()[seen:]
    rows.append(("Network calls attempted", "none" if not refused else "REFUSED: %d" % len(refused),
                 "every command above ran with network calls refused"))
    if refused:
        worst = NETWORK
    data = {"version": version(), "python": sys.version.split()[0], "root": ROOT,
            "checks": [{"check": r[0], "result": r[1], "detail": r[2]} for r in rows],
            "network_attempts": refused, "ok": worst == OK}
    md = ["# rungstone doctor (version %s)" % version(), "", "| Check | Result | Detail |", "|---|---|---|"]
    # the doctor's own checks on the repository's fixtures: no text from a user's export is in this table
    md += ["| %s | %s | %s |" % (r[0], r[1], str(r[2]).replace("|", "\\|").replace("\n", " ")) for r in rows]
    md += ["", "No AI model is used. Each command ran in this Python process with its socket calls refused; "
           "git children are covered by git_safe.py, not by this check (see docs/no-ai-mode.md)."]
    emit(a, "\n".join(md), data)
    return worst


# ---------------------------------------------------------------- parser

def _out_flags(p):
    g = p.add_argument_group("output")
    g.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    g.add_argument("-o", "--output", metavar="FILE", help="write the result to FILE instead of standard output")


def _draft_out_flags(p):
    """-o/--json for the experimental writers. Their -o report, like their draft, only ever goes to a new file."""
    _out_flags(p)
    p.set_defaults(_no_overwrite=True)


def guard_report(a, *others):
    """Refuse an -o report path that exists (a link counts) or is an input or the draft itself."""
    if not getattr(a, "output", None):
        return
    from rungstone.experimental._files import refuse_existing
    why = refuse_existing(a.output, [x for x in others if x], what="-o report")
    if why:
        raise CliError(INPUT, why)


def _suspected_flag(p):
    p.add_argument("--allow-suspected", action="append", default=[], metavar="NAME",
                   help="release a name-based safety exclusion for NAME after an engineer confirmed it is not "
                        "safety-rated (repeatable). Logic the vendor marks as safety is always excluded.")


def _exit_zero(p, what):
    p.add_argument("--exit-zero", action="store_true", help="exit 0 even when %s" % what)


def _acd_flag(p):
    p.add_argument("--acd-untested", action="store_true",
                   help="experimental .ACD input: also read a file whose Studio 5000 version or controller this reader "
                        "was not tested with; the report calls it untested. Safety content is refused all the same")


def _diff_inputs(p):
    p.add_argument("old", nargs="?", help="older export: a file or a project folder")
    p.add_argument("new", nargs="?", help="newer export: a file or a project folder")
    p.add_argument("--git", nargs="+", metavar="REV",
                   help="compare two git revisions, or one revision with the working tree (git is only read)")
    p.add_argument("--repo", default=".", help="repository for --git (default: current folder)")
    p.add_argument("--path", action="append", default=[], help="with --git: only these folders or files (repeatable)")
    p.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                   help="leave files out: a path or glob inside the folders or the repository (docs, '*.bak', "
                        "'archive/*'; repeatable). The report names what it left out")


def build_parser():
    ap = argparse.ArgumentParser(
        prog="rungstone",
        description="Rungstone's exact tools for PLC exports, from the command line. It runs on your machine, "
                    "needs no AI model and makes no network calls of its own: this process's network calls are refused, "
                    "and git runs no repository-configured command and uses no transport (docs/no-ai-mode.md says "
                    "what is not covered, such as files on network shares). Safety-rated logic it detects, by structural "
                    "marking or name, is left out with a visible notice; detection can miss a block.",
        epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version="rungstone %s" % version())
    ap.add_argument("--debug", action="store_true", help="show a traceback on internal errors")
    sub = ap.add_subparsers(dest="command", metavar="COMMAND")

    def add(name, help_, func, aliases=(), desc=None):
        p = sub.add_parser(name, help=help_, description=desc or help_, aliases=list(aliases), epilog=EPILOG,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
        p.set_defaults(func=func, _error=p.error)
        return p

    p = add("parse", "summarise what an export contains (routines, tags, tasks, safety exclusions)", cmd_parse,
            desc="Summarise PLC exports: format, controller, counts of routines, rungs, ST lines, networks, tags and "
                 "data types, and which items were excluded as safety-related. --json gives the full parse (tag data "
                 "values are never included). Exit 0.")
    p.add_argument("files", nargs="+", help="exports or project folders (.L5X, PLCopen .xml, .TcPOU, .st, .scl, ...)")
    _suspected_flag(p)
    _out_flags(p)

    p = add("check", "static analysis: likely bugs and risky patterns, with where, why and a fix", cmd_check,
            desc="Static analysis of PLC code. Exit 1 when a finding at or above --fail-on is found.")
    p.add_argument("files", nargs="+", help="exports or project folders")
    p.add_argument("--fail-on", choices=SEVERITIES + ("none",), default="high",
                   help="lowest severity that makes the exit code 1 (default: high)")
    p.add_argument("--title", help="report title")
    _suspected_flag(p)
    _out_flags(p)

    p = add("motion", "motion review: things to look at in code that commands servo axes", cmd_motion,
            desc="Motion review of standard control code (PLCopen MC_* blocks and vendor variants; Rockwell motion "
                 "instructions are experimental): motion block errors nobody reads, and hard-coded motion values. "
                 "Power-on, homing, stopping, sequencing and travel limits are not checked. Traced by reading, not "
                 "simulated or hardware-tested; safety motion functions are excluded. Findings are medium (an unread "
                 "motion error) or low (a hard-coded value), so this command's --fail-on default is medium. Exit 1 "
                 "when a finding at or above --fail-on is found.")
    p.add_argument("files", nargs="+", help="exports or project folders")
    p.add_argument("--fail-on", choices=SEVERITIES + ("none",), default="medium",
                   help="lowest severity that makes the exit code 1 (default: medium; this review raises no high "
                        "findings)")
    p.add_argument("--title", help="report title")
    _suspected_flag(p)
    _out_flags(p)

    p = add("diff", "what changed between two exports, two folders or two git revisions", cmd_diff,
            desc="Compare exports: POUs, rungs and ST lines, graphical networks (element by element and wire by "
                 "wire), declarations, data types, tasks and I/O links, and what else reads the changed tags. "
                 "Exit 1 when there are changes, like diff(1).")
    _diff_inputs(p)
    _acd_flag(p)
    p.add_argument("--svg-dir", metavar="DIR", help="write a side-by-side SVG redrawing of each changed graphical network here")
    p.add_argument("--ladder-html", metavar="FILE", help="also write one self-contained HTML page that draws every "
                                                         "changed ladder routine from its first rung to its last, "
                                                         "before and after, with the review questions beside the "
                                                         "rungs they are about; a rung it cannot draw is shown as "
                                                         "text and counted")
    p.add_argument("--context", type=int, default=1, help="lines of context around ST changes (default 1)")
    _suspected_flag(p)
    _exit_zero(p, "there are changes (never when input was not read)")
    _out_flags(p)

    p = add("review", "the questions an engineer should answer about a change", cmd_review,
            desc="Review questions for a PLC change: removed conditions, outputs, timers, tasks, I/O, types, "
                 "retained data, safety items. It never says a change is fine. Exit 1 when there are questions.")
    _diff_inputs(p)
    _acd_flag(p)
    p.add_argument("--diff", metavar="FILE", help="review a saved `rungstone diff --json` result")
    _suspected_flag(p)
    _exit_zero(p, "there are questions (never when input was not read)")
    _out_flags(p)

    p = add("what-changed", "one report of what changed between a before and an after export, for review",
            cmd_what_changed, aliases=("change-report",),
            desc="One review report for a change (by an AI assistant, a colleague or yourself) between two exports, "
                 "two project folders or two git revisions: what needs the engineer's attention first (interlocks, "
                 "permissives, stops, guards, safety-related items), textual and graphical logic changes with "
                 "before/after drawings, tags, types, declarations, tasks and I/O, what else the change can reach, "
                 "the review questions, and every file or part that could not be read or compared. It describes "
                 "the change and never says it is right. Inputs are only read; with -o and no --svg-dir, drawings "
                 "go to a folder next to the output. Exit 1 when anything changed, needs attention or could not be "
                 "read or compared.")
    _diff_inputs(p)
    p.add_argument("--svg-dir", metavar="DIR", help="write a side-by-side before/after SVG of each changed graphical "
                                                    "network here (default with -o: <output name>-drawings)")
    p.add_argument("--html", metavar="FILE", help="also write the visual page: one self-contained HTML file with each "
                                                 "changed ladder rung drawn before and after (L5X rungs and PLCopen "
                                                 "ladder; other networks as text), what could not be read or compared, "
                                                 "and text diffs of changed Structured Text")
    p.add_argument("--context", type=int, default=1, help="lines of context around ST changes (default 1)")
    _suspected_flag(p)
    _exit_zero(p, "something changed or needs attention (never when input was not read)")
    _out_flags(p)

    p = add("changelog-draft", "a short dated changelog entry drafted from what-changed, for the engineer to edit",
            cmd_changelog_draft,
            desc="A Markdown draft of a changelog entry for one change, made from the same comparison what-changed "
                 "runs (same inputs), or from a saved `what-changed --json` report with --report: what changed per "
                 "POU / routine and in tags and data in plain words, every attention item as a question, and "
                 "everything that was not read or not compared. It is a draft: the engineer edits it and copies what "
                 "they keep into the changelog. It writes only to a new file named with -o (or standard output): "
                 "never over an existing file or through a symbolic link, never inside an input folder (with --git, "
                 "the repository's working tree) except its top-level .rungstone/ folder, never inside a .git folder "
                 "or a bare repository, and never appends. Text from the exports is "
                 "shown on one line with its Markdown and HTML characters escaped. Exit 1 when anything changed, needs "
                 "attention or could not be read or compared.")
    _diff_inputs(p)
    p.add_argument("--report", metavar="FILE", help="draft from this saved `rungstone what-changed --json` report "
                                                    "instead of comparing again")
    p.add_argument("--date", metavar="YYYY-MM-DD", help="date of the entry (default: today)")
    p.add_argument("--context", type=int, default=1, help="lines of context around ST changes (default 1)")
    _suspected_flag(p)
    _exit_zero(p, "something changed or needs attention (never when input was not read)")
    _draft_out_flags(p)

    p = add("deps", "dependency map: readers, writers and conflicts for every tag across PLC and HMI files",
            cmd_deps, aliases=("dependencies",),
            desc="Cross-reference every tag and address across PLC code and HMI/SCADA files. Exit 0.")
    p.add_argument("--plc", nargs="+", required=True, help="PLC exports or project folders")
    p.add_argument("--hmi", nargs="+", default=[], help="HMI/SCADA files: tag CSV (including AVEVA InTouch DBDump and Galaxy dump), display XML, Ignition JSON or project export (.zip or folder), scripts")
    p.add_argument("--target", choices=["siemens-scl", "iec-st", "rockwell", "openplc", "iec61499"],
                   help="planned translation target")
    p.add_argument("--mapping", help="CSV with old,new columns (address mapping from a translation)")
    _suspected_flag(p)
    _out_flags(p)

    p = add("simulate", "scan-cycle simulator: run scenarios, or compare two programs", cmd_simulate,
            desc="Scan-cycle simulator. Results are %s." % LABEL)
    ss = p.add_subparsers(dest="sim", metavar="MODE")
    ss.required = True
    r = ss.add_parser("run", help="run scenarios against one program", epilog=EPILOG,
                      description="Run scenarios against one program. Exit 1 when a scenario did not run.")
    r.add_argument("--program", required=True)
    r.add_argument("--entry", help="program or block to run (default: picked from the file)")
    r.add_argument("--scenarios", required=True, help="scenario JSON")
    _exit_zero(r, "a scenario did not run")
    _out_flags(r)
    r.set_defaults(_error=r.error)
    c = ss.add_parser("compare", help="run the same scenarios on a source and a translation and compare outputs",
                      epilog=EPILOG, description="Compare a source program and its translation scenario by scenario. "
                                                 "Exit 1 when a scenario differs or did not run.")
    c.add_argument("--source", required=True)
    c.add_argument("--target", required=True)
    c.add_argument("--mapping", required=True, help="CSV with old,new names")
    c.add_argument("--scenarios", required=True)
    c.add_argument("--tolerance", type=float, default=0)
    c.add_argument("--source-entry")
    c.add_argument("--target-entry")
    c.add_argument("--state-dir", help="also record the result in this .rungstone folder")
    _exit_zero(c, "a scenario differs or did not run")
    _out_flags(c)
    c.set_defaults(_error=c.error)

    p = add("tests", "generate unit tests for a function block (CfUnit, TcUnit or plain ST)", cmd_tests,
            desc="Generate unit tests for a function block from scenarios; expected values come from the simulator "
                 "(%s). Exit 0." % LABEL)
    p.add_argument("--program", required=True)
    p.add_argument("--entry", required=True, help="function block name")
    p.add_argument("--scenarios", required=True)
    p.add_argument("--framework", choices=("cfunit", "tcunit", "plain"), required=True)
    p.add_argument("--openplc", action="store_true", help="plain only: add CONFIGURATION Config0 and %%MW counters")
    p.add_argument("--with-source", action="store_true", help="plain only: include the block itself, rebuilt as ST")
    p.add_argument("--out", required=True, metavar="DIR", help="folder for the test files")
    _out_flags(p)

    p = add("lockin", "lock-in report: what ties a project to its platform and what moving costs", cmd_lockin,
            aliases=("portability",), desc="Lock-in report per target platform. Exit 0.")
    p.add_argument("files", nargs="+", help="exports or project folders")
    p.add_argument("--targets", help="comma list from: openplc,iec-st,siemens-scl,rockwell,iec61499")
    p.add_argument("--title")
    _suspected_flag(p)
    _out_flags(p)

    p = add("experimental-l5x-rungs", "EXPERIMENTAL: write ladder rungs as a rung-level .L5X draft (untested in "
                                      "Studio 5000)", cmd_l5x_rungs,
            desc="EXPERIMENTAL. Write Logix ladder rungs into a new rung-level .L5X file, as an untested draft for an "
                 "engineer to review: it has not been imported into Studio 5000 Logix Designer. 'roundtrip' reads a "
                 "routine's rungs from an export and writes them back. Every rung is re-read from the written text "
                 "and must give the same graph, or nothing is written. An export that shows safety content anywhere "
                 "is refused whole, and safety-related logic is refused. Input files are only read; no file is ever "
                 "overwritten, including the -o report. Exit 0, or 3 when refused.")
    ls = p.add_subparsers(dest="mode", metavar="MODE")
    ls.required = True
    r = ls.add_parser("roundtrip", help="read a routine's rungs from an .L5X export and write them back", epilog=EPILOG,
                      description="Read PROGRAM/ROUTINE's rungs from an .L5X export as graphs and write them back as "
                                  "an untested rung-level .L5X draft.")
    r.add_argument("export", help=".L5X export (only read)")
    r.add_argument("--routine", required=True, metavar="PROGRAM/ROUTINE")
    r.add_argument("--out", required=True, metavar="FILE", help="new .L5X file (never overwritten)")
    _draft_out_flags(r)
    r.set_defaults(_error=r.error)

    p = add("migrate", "draft a CODESYS project as plain IEC 61131-3 for open runtimes", cmd_migrate,
            desc="Migrate CODESYS PLCopen XML exports to plain IEC 61131-3 in a new folder, with a report, TODO "
                 "markers and simulator harnesses. Safety-related POUs are not migrated. Exit 1 when a harness "
                 "differs or the OpenPLC check finds errors.")
    p.add_argument("files", nargs="+", help="CODESYS PLCopen XML export(s)")
    p.add_argument("--out", required=True, metavar="DIR", help="new folder for the output (must not exist, or be empty)")
    p.add_argument("--name", help="base name for the output files")
    p.add_argument("--scan-ms", type=int, default=10)
    p.add_argument("--scenarios", action="append", default=[], metavar="FB=FILE",
                   help="your own scenarios for a block's harness (repeatable)")
    _suspected_flag(p)
    _exit_zero(p, "a harness differs or the OpenPLC check finds errors")
    _out_flags(p)

    p = add("experimental-plcopen", "EXPERIMENTAL: write a ladder or function block POU as a PLCopen TC6 2.01 XML "
                                    "draft (untested in any editor)", cmd_plcopen,
            desc="EXPERIMENTAL. Write one LD or FBD POU into a new PLCopen TC6 2.01 XML file, as an untested draft for "
                 "an engineer to review: it has not been imported into any PLC editor. 'roundtrip' reads a POU from a "
                 "PLCopen export and writes it back. The written POU is re-read and compared with what it was written from, or nothing is "
                 "written. --schema checks the draft against a TC6 schema file you supply, with xmllint. "
                 "Safety-related logic is refused. Input files are only read; no file is ever overwritten, "
                 "including the -o report. Exit 0, or 3 when refused.")
    ls = p.add_subparsers(dest="mode", metavar="MODE")
    ls.required = True
    r = ls.add_parser("roundtrip", help="read one LD/FBD POU from a PLCopen export and write it back", epilog=EPILOG,
                      description="Read one LD or FBD POU from a PLCopen XML export as a graph and write it back as an "
                                  "untested TC6 2.01 draft, with its interface and the data types and POUs it uses.")
    r.add_argument("export", help="PLCopen XML export (only read)")
    r.add_argument("--pou", required=True, metavar="NAME")
    r.add_argument("--out", required=True, metavar="FILE", help="new .xml file (never overwritten)")
    r.add_argument("--schema", metavar="XSD", help="TC6 schema file you supply (e.g. tc6_xml_v201.xsd); needs xmllint")
    _draft_out_flags(r)
    r.set_defaults(_error=r.error)
    _more_commands(add)
    return ap


def _more_commands(add):
    p = add("git-setup", "make plain `git diff` show TwinCAT and CODESYS files as readable text", cmd_git_setup,
            aliases=("git-diff",),
            desc="Plan (default), make (--write), check (--check) or undo (--remove [--write]) a git textconv filter "
                 "in one repository. Nothing changes without --write. With --check, exit 1 when not ready.")
    p.add_argument("--repo", default=".")
    p.add_argument("--pattern", action="append", default=[], help="extra file pattern, e.g. plc/*.xml")
    p.add_argument("--no-defaults", action="store_true", help="use only the --pattern patterns")
    p.add_argument("--write", action="store_true", help="make the change")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true")
    g.add_argument("--remove", action="store_true")
    _out_flags(p)

    p = add("workbench", "open the review workbench on 127.0.0.1", cmd_workbench,
            desc="Serve the workbench for a project folder on 127.0.0.1 only and print its URL; Ctrl+C stops it.")
    p.add_argument("folder", nargs="?", default=".", help="project folder (default: current folder)")
    p.add_argument("--port", type=int, default=0, help="port on 127.0.0.1 (default: a free one)")
    p.add_argument("--init", action="store_true", help="create .rungstone/ in the folder if it is missing")
    p.add_argument("--static", metavar="FILE", help="write a single read-only HTML page instead of serving")

    p = add("doctor", "self-check: Python, scripts, workbench binding, and every command on the fixtures with "
                      "network calls refused", cmd_doctor,
            desc="Check this copy: Python version, scripts present, the workbench binds to 127.0.0.1 only, and every "
                 "command runs on the repository's fixtures with all network calls refused. Exit 0 when all pass.")
    _out_flags(p)


def run(argv):
    ap = build_parser()
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else USAGE
    if not getattr(a, "func", None):
        ap.print_help(sys.stderr)
        return USAGE
    with netguard.blocked() as refused:
        try:
            code = a.func(a)
        except SystemExit as e:   # an ap.error() inside a command
            code = e.code if isinstance(e.code, int) else USAGE
        except CliError as e:
            sys.stderr.write("rungstone %s: error: %s\n" % (a.command, e))
            code = e.code
        except netguard.NetworkBlocked as e:
            sys.stderr.write("rungstone %s: error: %s\n" % (a.command, e))
            code = NETWORK
        except (OSError, UnicodeDecodeError, ValueError) as e:
            sys.stderr.write("rungstone %s: error: could not read the input: %s\n" % (a.command, e))
            if a.debug:
                traceback.print_exc()
            code = INPUT
        except Exception as e:  # a bug in a script
            sys.stderr.write("rungstone %s: internal error: %s: %s%s\n" % (
                a.command, type(e).__name__, e, "" if a.debug else " (--debug shows the traceback)"))
            if a.debug:
                traceback.print_exc()
            code = INTERNAL
    if refused and code != NETWORK:
        sys.stderr.write("rungstone %s: error: network call refused: %s\n" % (a.command, "; ".join(refused)))
        code = NETWORK
    return code


def main(argv=None):
    return run(sys.argv[1:] if argv is None else argv)
