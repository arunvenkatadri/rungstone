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
          " ", "​", "http://x.invalid", "www.x.invalid", "  ", "&#96;", "\\`", "$x$", "﻿", "===",
          # fence lines of their own, of several lengths, with backticks and tildes; the helper's own marks
          "\n```\n", "\n````\n", "\n~~~\n", "\n~~~~~\n", "\n```diff\n", "[escaped] ", " (escaped)", "\\x20",
          # characters Unicode draws as nothing: a variation selector, a joiner, fillers, the Braille blank
          "\ufe0f", "\u034f", "\u3164", "\u2800", "\u115f", "\uffa0"]
PAYLOAD = MARK + MARK.join(PIECES) + MARK
# for the commands that write code or XML drafts: what an XML 1.0 file and an IEC identifier list can hold (no
# control characters), so that they get as far as their report; still every markup character
GENTLE = MARK + MARK.join(x for x in PIECES if all((c >= " " or c in "\n\r\t") and c not in "\u202e\ufeff\u2028"
                                                  for c in x)) + MARK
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


# Each command's first run is run once more with the result filled (filled()): entries no fixture gives, added
# to the result its report is written from, so that every line that can show text from an export is run.
FILLED_COMMANDS = ("parse", "check", "lockin", "motion", "diff", "review", "what-changed", "changelog-draft", "deps",
                   "tests", "graphics", "migrate", "experimental-l5x-rungs", "experimental-plcopen")


# the input a command's filled run reads, where its first run's input gives a short report
FILLED_ON = {"parse": "Fill_Station.L5X", "check": "Fill_Station.L5X", "lockin": "Palletizer_PLCopen.xml",
             "migrate": "Sorter_PLCopen.xml"}


def graphs_filled(P):
    """Graph diff entries (graph_diff.py) with every kind of sentence the Markdown writes."""
    return [{"status": "moved", "kind": "rung", "old": 1, "new": 2, "moved_rung": {"from": 1, "to": 2, "passed": [3]},
             "elements": {"added": [], "removed": [], "changed": []}, "wires": {"added": [], "removed": []},
             "moved": []},
            {"status": "changed", "kind": "rung", "old": 1, "new": 1, "counts": {"elements": 1},
             "elements": {"added": [], "removed": [],
                          "changed": [{"element": P("e"), "changes": {"attached to": {"old": P("a"), "new": P("b")},
                                                                      "x": {"old": P("a"), "new": P("b")}}}]},
             "wires": {"added": [P("w")], "removed": [P("w")]}, "moved": [P("m")],
             "twins": [{"element": P("e"), "count": 2, "side": "new"}],
             "legs": [{"old": [[P("a")], []], "new": [[], [P("a")]]}],
             "run_order": {"moved": [{"text": P("t"), "after_old": P("a"), "after_new": None},
                                     {"text": P("t"), "after_old": None, "after_new": P("b")}]},
             "unexplained": [P("u")]}]


def tag_data_filled(P, sec):
    """A tag data section (tag_data.py) with each kind of entry its Markdown and its questions write."""
    sec = dict(sec or {})
    e = {"name": P("n"), "scope": P("s"), "data_type": P("t"), "where": "tag", "edits": [], "running": [],
         "counts": {"edits": 0, "running": 0}}
    sec["changed"] = list(sec.get("changed") or []) + [dict(e, usage="used", used_by=[P("u")]),
                                                         dict(e, usage="not determined", usage_note=P("n"))]
    sec["not_detailed"] = list(sec.get("not_detailed") or []) + [dict(e, why=P("w"), running_reason=P("r"),
                                                                      usage="none found", usage_note=P("n"))]
    sec["running_only"] = list(sec.get("running_only") or []) + [dict(
        e, running=[{"member": P("m"), "what": P("w"), "old": P("a"), "new": P("b"), "why_running": P("r")}],
        counts={"edits": 0, "running": 1}), dict(e, why=P("w"), running_reason=P("r"))]
    sec["only_in_one"] = list(sec.get("only_in_one") or []) + [{"name": P("n"), "scope": P("s"), "where": P("w"),
                                                                "side": "old"}]
    return sec


def question_filled(P):
    return {"id": P("Q"), "category": "data", "where": P("w"), "question": P("q"), "evidence": [P("e")]}


@contextlib.contextmanager
def filled(payload):
    import copy
    import json
    import change_report as cr
    import changelog_draft as cd
    import diff_exports as de
    import review_change as rc

    def P(x):
        return payload + x + payload

    def diff(res, *a):
        res = copy.deepcopy(res)
        res["files"] = res.get("files") or [{"status": "changed", "path": P("p")}]
        res["safety"] = list(res.get("safety") or []) + [{"name": P("n"), "change": "changed (content not compared)",
                                                          "files": [{"path": P("f"), "change": "changed"}]}]
        res["routines"]["changed"].append({"routine": P("r"), "language": "IL", "hunks": [], "interface": [],
                                           "meta": {"content_digest": {"old": P("a"), "new": P("b")},
                                                    P("k"): {"old": P("a"), "new": P("b")}},
                                           "graph": graphs_filled(P)})
        res["routines"]["changed"].append({"routine": P("r"), "language": "LD", "hunks": [], "interface": [],
                                           "meta": {"content_digest": {"old": P("a"), "new": P("b")}}})
        res["data_types"]["changed"].append({"name": P("d"), "members": [], "kind": {"old": P("a"), "new": P("b")}})
        res["third_party"] = list(res.get("third_party") or []) + [{"name": P("n"), "change": "changed"}]
        res["tag_data"] = tag_data_filled(P, res.get("tag_data"))
        return real["de"](res, *a)

    def report(r):
        r = copy.deepcopy(r)
        r["logic"]["graphical"].append({"routine": P("r"), "language": "LD", "graph": graphs_filled(P), "hunks": [],
                                        "interface": [], "graph_gaps": [P("g")],
                                        "meta": {P("k"): {"old": P("a"), "new": P("b")}}})
        r["data"]["third_party"] = list(r["data"].get("third_party") or []) + [{"name": P("n"), "change": "changed"}]
        r["reach"]["outputs_written"] = list(r["reach"].get("outputs_written") or []) + [
            {"tag": P("t"), "kind": "physical output"}]
        r["reach"]["removed_still_used"] = list(r["reach"].get("removed_still_used") or []) + [
            {"name": P("n"), "still_used_by": [P("a")]}]
        r["questions"] = list(r.get("questions") or []) + [question_filled(P)]
        return r

    def results(name, res, mig=None):
        """The results the command line writes its own reports from."""
        res = copy.deepcopy(res)
        if name == "parse_project" or name == "parse.json":
            for pr in res.get("projects") or []:
                pr["target"] = {P("k"): P("v")}
                pr["controller"] = P("c")
            res["third_party"] = [{"name": P("n"), "file": P("f")}]
        elif name == "make_tests":
            res["notes"] = [P("n")]
        elif name == "l5x_rungs":
            res["tags_not_in_source"] = [P("t")]
            res["not_established"] = [{"reference": P("r"), "why": P("w")}]
        elif name == "plcopen":
            res["copied"] = {"data_types": [P("d")]}
        elif name == "deps":
            res["target"] = P("t")
            res["excluded_safety"] = [{"name": P("n"), "kind": P("k"), "reason": P("r"), "confidence": P("c"),
                                       "file": P("f")}]
            for t in (res.get("tags") or [])[:1]:
                t["address"] = P("a")
        elif name == "motion":
            res["excluded_safety"] = [{"name": P("n")}]
            res["safety_functions_seen"] = [{"name": P("n"), "where": P("w")}]
        elif name == "migrate":
            # an id that is not Rungstone's M<n> numbering, as code (the items are sorted by the number after
            # the first letter, so X99 gets that far)
            res["items"] = list(res["items"]) + [dict(res["items"][0], id="X99", where=[P("w")], question=P("q"),
                                                      construct=migrate_codesys.Migration.CTRL_CONSTRUCT)]
            oc = res["openplc_check"]
            oc["first_errors"] = [{"line": 1, "rule": P("r"), "message": P("m")}]
            oc["errors"] = max(1, oc["errors"])
            hs = res["harness"]
            plain = [h for h in hs if not mig.flats.get(h["fb"], {}).get("base")]   # a block without EXTENDS
            if plain:
                h = dict(plain[0], compare={"error": P("e")})
                h2 = dict(plain[0], compare=dict(plain[0].get("compare") or {"match": 1}), runs=list(plain[0].get("runs") or []) + [
                    {"verdict": "not run", "reason": P("r")},
                    {"verdict": "differs", "first_divergence": {"signal": P("s"), "t_ms": 1, "source": P("a"),
                                                                "target": P("b")}}])
                res["harness"] = list(hs) + [h, h2]
        return res

    real = {"de": de.to_markdown, "cr": cr.to_markdown, "rc": rc.to_markdown, "cd": cd.draft, "read": cli.Scratch.read,
            "run": cli.run_main, "dm": dm.to_markdown, "mc": motion_check.to_markdown, "pt": portability.to_markdown,
            "mg": migrate_codesys.report_md, "collect": graphics.collect, "rtd": rc.review_tag_data}

    def read(self, name, as_json=False):
        v = real["read"](self, name, as_json)
        return results(name, v) if as_json and name == "parse.json" and v is not None else v

    def run_main(mod, name, argv):
        rv, out, err = real["run"](mod, name, argv)
        if name in ("make_tests", "l5x_rungs", "plcopen") and out.strip().startswith("{"):
            out = json.dumps(results(name, json.loads(out)))
        return rv, out, err

    def collect(*a, **k):
        items = real["collect"](*a, **k)
        for it in items[:1]:
            it["gaps"] = list(it["gaps"]) + [P("g")]
            for net in it["graphs"][:1]:
                net["gaps"] = list(net.get("gaps") or []) + [P("g")]
        return items

    de.to_markdown = diff
    cr.to_markdown = lambda r, link_base=None: real["cr"](report(r), link_base)
    rc.to_markdown = lambda rv, res: real["rc"](dict(rv, questions=list(rv["questions"]) + [question_filled(P)]), res)
    cd.draft = lambda r, date=None: real["cd"](report(r), date)
    cli.Scratch.read, cli.run_main = read, run_main
    dm.to_markdown = lambda res: real["dm"](results("deps", res))
    motion_check.to_markdown = lambda res, title=None: real["mc"](results("motion", res), title)
    portability.to_markdown = lambda res, title=None: real["pt"](res, title or P("t"))
    migrate_codesys.report_md = lambda res, mig: real["mg"](results("migrate", res, mig), mig)
    graphics.collect = collect
    rc.review_tag_data = lambda rv, res: real["rtd"](rv, dict(res, tag_data=tag_data_filled(P, res.get("tag_data"))))
    try:
        yield
    finally:
        de.to_markdown, cr.to_markdown, rc.to_markdown, cd.draft = real["de"], real["cr"], real["rc"], real["cd"]
        cli.Scratch.read, cli.run_main = real["read"], real["run"]
        dm.to_markdown, motion_check.to_markdown, portability.to_markdown = real["dm"], real["mc"], real["pt"]
        migrate_codesys.report_md, graphics.collect, rc.review_tag_data = real["mg"], real["collect"], real["rtd"]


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
    """The fixture tree under a folder whose name is hostile, so every path a report shows carries the marker,
    and the changes made from it by made_pairs()."""
    dst = os.path.join(tmp, HOSTILE_DIR)
    shutil.copytree(FIX, os.path.join(dst, "plc"))
    made_pairs(os.path.join(dst, "plc"))
    return os.path.join(dst, "plc")


def made_pairs(fx):
    """Changes no fixture pair has, made from the fixtures (under fx/made): a rung comment changed and nothing
    else; a data type and an Add-On Instruction definition removed; a file in a TwinCAT project folder that the
    project does not list."""
    j = os.path.join

    def write(path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def read(path):
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    fill = read(j(fx, "timers_hmi", "Fill_Station.L5X"))
    write(j(fx, "made", "comment", "a", "Fill_Station.L5X"), fill)
    write(j(fx, "made", "comment", "b", "Fill_Station.L5X"),
          fill.replace("Operator start latches the fill cycle", "Operator start latches the cycle", 1))
    mixer = read(j(fx, "tag_data", "v1", "Mixer.L5X"))
    cut = mixer
    for open_, close in (("<DataType Name=\"Recipe\"", "</DataType>"),
                         ("<AddOnInstructionDefinition Name=\"Valve_Ctl\"", "</AddOnInstructionDefinition>")):
        a = cut.index(open_)
        cut = cut[:a] + cut[cut.index(close, a) + len(close):]
    # and: a tag no logic uses, named like a bypass signal, with its value changed; a module's configuration and
    # a controller attribute named like a safety setting changed (parts Rungstone does not read; its value is not
    # shown)
    guard = ('<Tag Name="Guard_Bypass" TagType="Base" DataType="DINT" Radix="Decimal" Constant="false" '
             'ExternalAccess="Read/Write">\n<Data Format="L5K"><![CDATA[%d]]></Data>\n<Data Format="Decorated">'
             '<DataValue DataType="DINT" Radix="Decimal" Value="%d"/></Data>\n</Tag>\n')
    at = '<Tag Name="Gate_Closed"'
    cut = cut.replace(at, guard % (2, 2) + at, 1)
    cut = cut.replace('<Module Name="AI_Card" CatalogNumber="1769-IF4" Vendor="1" ProductType="10" ProductCode="12" '
                      'Major="1" Minor="1" ParentModule="Local" ParentModPortId="1" Inhibited="false"',
                      '<Module Name="AI_Card" CatalogNumber="1769-IF4" Vendor="1" ProductType="10" ProductCode="12" '
                      'Major="1" Minor="1" ParentModule="Local" ParentModPortId="1" Inhibited="true"', 1)
    ctl = '<Controller Use="Target" Name="Mixer"'
    cut = cut.replace(ctl, ctl + ' SafetyLevel="2"', 1)
    mixer = mixer.replace(ctl, ctl + ' SafetyLevel="1"', 1)
    write(j(fx, "made", "types", "a", "Mixer.L5X"), mixer.replace(at, guard % (1, 1) + at, 1))
    write(j(fx, "made", "types", "b", "Mixer.L5X"), cut)
    shutil.copytree(j(fx, "twincat_project", "v2"), j(fx, "made", "unlisted", "PickCell_v2"))
    pou = sorted(x for x in os.listdir(j(fx, "twincat_project", "v2", "PickCell", "POUs")) if x.endswith(".TcPOU"))[0]
    shutil.copy(j(fx, "twincat_project", "v2", "PickCell", "POUs", pou),
                j(fx, "made", "unlisted", "PickCell_v2", "PickCell", "POUs", "Unlisted_" + pou))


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
        (j(fx, "safety_types", "v1"), j(fx, "safety_types", "v2")),   # withheld data types, changed by member place
        (j(fx, "l5k", "Fill_Station.L5K"), j(fx, "timers_hmi", "Fill_Station.L5X")),
        (j(fx, "estop", "Conveyor_Cell.L5X"), j(fx, "estop", "Conveyor_Cell.L5X")),
        (j(fx, "motion", "rockwell", "Lift_Good.L5X"), j(fx, "motion", "rockwell", "Lift_Bad.L5X")),
        (j(fx, "not_read"), j(fx, "siemens_export_forms")),
        (j(fx, "made", "comment", "a"), j(fx, "made", "comment", "b")),
        (j(fx, "made", "types", "a"), j(fx, "made", "types", "b")),
        (j(fx, "twincat_project", "v2"), j(fx, "made", "unlisted", "PickCell_v2")),
    ]


def single_files(fx):
    out = []
    for d, _, files in os.walk(fx):
        if os.path.relpath(d, fx).split(os.sep)[0] == "made":   # copies, compared in pairs()
            continue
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
    # the side-by-side drawings a report links to
    mixer = (j(fx, "graphical", "rockwell", "Mixer_v1.L5X"), j(fx, "graphical", "rockwell", "Mixer_v2.L5X"))
    out.append(("diff", ["diff", mixer[0], mixer[1], "--svg-dir", j(tmp, "diff-drawings")]))
    out.append(("what-changed", ["what-changed", mixer[0], mixer[1], "-o", j(tmp, "wc.md")]))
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
    done = set()
    for label, argv in runs(fx, tmp, repo):
        if only and label not in only:
            continue
        variants = [(label, lambda: hostile(mode, GENTLE if label in GENTLE_COMMANDS else PAYLOAD))]
        if label in RESULT_COMMANDS:
            variants.append(("result:" + label, lambda: hostile_results(PAYLOAD)))
        if label in FILLED_COMMANDS and label not in done and argv[1].endswith(FILLED_ON.get(label, "")):
            done.add(label)
            variants.append(("filled:" + label, lambda: filled(PAYLOAD)))
        for name, patch in variants:
            before = written_md(tmp, fx)
            if name.startswith("filled:"):   # its own output files: the commands write only new ones
                argv = [os.path.join(os.path.dirname(x), "filled-" + os.path.basename(x))
                        if x.startswith(tmp) and not x.startswith((fx, repo)) else x for x in argv]
            with patch():
                code, out, err = rs(argv)
            if label == "graphics":   # its standard output is a JSON summary; its Markdown is index.md
                out = ""
            results.append((name, argv, code, ms.leaks(out, MARK) + ms.hidden(out), out, err))
            for f in sorted(written_md(tmp, fx) - before):   # a report written to a file (PORTABILITY.md, index.md)
                with open(f, encoding="utf-8") as fh:
                    text = fh.read()
                os.remove(f)
                results.append(("file:" + name, argv + [os.path.basename(f)], code, ms.leaks(text, MARK) + ms.hidden(text), text, ""))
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
