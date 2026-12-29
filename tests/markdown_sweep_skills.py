"""The HMI and operations side of the Markdown sweep (tests/test_markdown_sweep.py): each Markdown writer of
skills/rungstone-hmi-scada and skills/rungstone-ops, on its repository fixture, with the payload of
markdown_sweep.py around every string of the result it writes from.

Run as `python3 tests/markdown_sweep_skills.py TOOL SCRATCH`: prints the Markdown the tool wrote. Each tool runs
in its own process because each skill folder carries its own copy of _shared.

The results are changed after the tool has read its input (the readers of these tools refuse or skip a history,
mapping or tag export with control characters in it, so a hostile file would not get as far as the report). The
fields named in KEEP are Rungstone's own words for a kind of result (a fit quality, a direction, a status) and
are kept as computed, so the report takes its usual paths.
"""
import glob
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from markdown_sweep import MARK, PAYLOAD  # noqa: E402

HMI = os.path.join(ROOT, "skills", "rungstone-hmi-scada", "scripts")
OPS = os.path.join(ROOT, "skills", "rungstone-ops", "scripts")
FIX = os.path.join(ROOT, "fixtures")
TOOLS = ("alarm_analysis", "verify_bindings", "retarget", "pid_loop", "migrate_tags")
KEEP = {"quality", "status", "direction", "kind", "side", "role", "access", "platform", "type", "issue", "risk",
        "action", "result", "verdict", "state", "severity"}
# Fields each tool fills with its own fixed words or its own sentences about numbers it computed (the report
# shows them as its own text): kept as computed. Nothing in them comes from the input files.
OWN = {
    "alarm_analysis": {"rate_assessment", "isa_18_2_rate_target", "isa_18_2_flood_target", "isa_18_2_top10_target",
                       "priority_guidance"},
}
# pid_loop: most of its report is its own sentences about numbers it computed from the samples (times are its
# own formatting, the chart file name is its own slug), so only the fields it fills from the input are changed:
# the loop and tag names, file names, mode values and the PID block as read from the PLC export.
PID_FROM_INPUT = {"loop", "files", "tags", "excluded_reasons", "mode_values", "unknown_mode_values", "tag", "block"}
PID_BLOCK_OWN = {"values_note", "assumptions"}
# migrate_tags names each draft screen file after the screen, so its payload is short enough for a file name
SHORT = MARK + MARK.join(["`", "``", "|", "<b>", "\n", "# h", "*", "[", "\\", "\x00", "\u202e"]) + MARK
# dicts whose keys are names from the input, not field names
DATA_KEYS = {"priority_mix"}
# Entries the fixtures give none of, added to the result (where it has none) so that every line of each report
# that can show text from the input is run: (path to a list or a field, what to put there).
FILL = {
    "retarget": [(("manual",), [{"where": "w", "old": "o", "new": "n", "reason": "r"}]),
                 (("internal",), [{"where": "w", "ref": "r"}])],
    "verify_bindings": [(("plc_source",), "p"),
                        (("excluded_safety",), [{"name": "n", "reason": "r", "confidence": "c"}]),
                        (("simulation",), [{"scenario": "s", "verdict": "v", "reason": "r"}])],
    "pid_loop": [(("behaviour", "unknown_mode_values"), ["3"]), (("behaviour", "time_mode_unknown_s"), 1.0),
                 (("block", "problems"), ["p"]), (("block", "non_literal"), ["n"])],
}


def fill(res, tool):
    for path, v in FILL.get(tool, ()):
        d = res
        for k in path[:-1]:
            d = d[k]
        if not d.get(path[-1]):
            d[path[-1]] = v
    return res


def mutate(o, key=None, own=(), payload=PAYLOAD):
    if isinstance(o, str):
        return o if key in KEEP or key in own else payload + o + payload
    if isinstance(o, list):
        return [mutate(x, key, own, payload) for x in o]
    if isinstance(o, dict):
        if key in DATA_KEYS:
            return {payload + k + payload: mutate(v, None, own, payload) for k, v in o.items()}
        return {k: mutate(v, k, own, payload) for k, v in o.items()}
    return o


def mutate_pid(o, key=None, inside=False):
    if isinstance(o, str):
        return PAYLOAD + o + PAYLOAD if inside and key not in PID_BLOCK_OWN else o
    if isinstance(o, list):
        return [mutate_pid(x, key, inside) for x in o]
    if isinstance(o, dict):
        return {k: mutate_pid(v, k, inside or k in PID_FROM_INPUT) for k, v in o.items()}
    return o


def tool_json(script, args, tmp):
    out = os.path.join(tmp, "r.json")
    p = subprocess.run([sys.executable, script] + args + ["-o", out], capture_output=True, text=True, cwd=tmp)
    if p.returncode != 0:
        raise SystemExit(p.stdout + p.stderr)
    with open(out, encoding="utf-8") as f:
        return json.load(f)


def report(tool, tmp):
    tmp = os.path.abspath(tmp)
    os.makedirs(tmp, exist_ok=True)
    if tool == "pid_loop":
        sys.path.insert(0, OPS)
        import pid_loop
        out = os.path.join(tmp, "pid")
        p = subprocess.run([sys.executable, os.path.join(OPS, "pid_loop.py"),
                            os.path.join(FIX, "ops", "pid", "bump_test.csv"), "--sp", "TIC_101_SP", "--pv", "TIC_101_PV",
                            "--op", "TIC_101_OP", "--mode", "TIC_101_MODE", "--block",
                            os.path.join(FIX, "ops", "pid", "TIC_101_PIDE.L5X"), "--out", out],
                           capture_output=True, text=True)
        if p.returncode != 0:
            raise SystemExit(p.stdout + p.stderr)
        with open(json.loads(p.stdout)["json"], encoding="utf-8") as f:
            rep = json.load(f)
        # and the report of a loop excluded as safety-related, from the same result
        excluded = dict(rep, excluded=True, excluded_reasons=["r"])
        return (pid_loop.md_report(mutate_pid(fill(rep, tool)), "pid-chart.svg")
                + pid_loop.md_report(mutate_pid(excluded), "pid-chart.svg"))
    sys.path.insert(0, HMI)
    if tool == "alarm_analysis":
        import alarm_analysis
        res = tool_json(os.path.join(HMI, "alarm_analysis.py"),
                        [os.path.join(FIX, "hmi", "alarms", "alarm_history.csv"), "--full"], tmp)
        return alarm_analysis.to_md(mutate(res, own=OWN[tool]))
    if tool == "verify_bindings":
        import verify_bindings
        res = tool_json(os.path.join(HMI, "verify_bindings.py"),
                        ["--hmi", os.path.join(FIX, "hmi", "aveva"), "--plc",
                         os.path.join(FIX, "plc", "timers_hmi", "Fill_Station.L5X")], tmp)
        res = mutate(fill(res, tool))
        # and the report on a folder where nothing was read: the reason names the files
        return verify_bindings.to_md(res) + "\n" + verify_bindings.to_md(dict(res, nothing_read="nothing was read: " + PAYLOAD))
    if tool == "retarget":
        import retarget
        res = tool_json(os.path.join(HMI, "retarget.py"),
                        ["--mapping", os.path.join(FIX, "hmi", "retarget", "mapping.csv"), "--hmi",
                         os.path.join(FIX, "hmi", "factorytalk", "Fill_Overview.xml"), "--out",
                         os.path.join(tmp, "out"), "--target", "iec-st", "--no-queue"], tmp)
        return retarget.to_md(mutate(fill(res, tool)))
    if tool == "migrate_tags":
        import migrate_tags
        import parse_hmi
        real = parse_hmi.parse_paths

        def hostile(paths):
            return mutate(real(paths), payload=SHORT)
        migrate_tags.parse_hmi.parse_paths = hostile
        out = os.path.join(tmp, "mig")
        migrate_tags.main(["--hmi", os.path.join(FIX, "hmi", "factorytalk"), "--to", "ignition-json", "--out", out,
                           "--screens", "-o", os.path.join(tmp, "mig.json")])
        return "\n".join(open(p, encoding="utf-8").read() for p in sorted(glob.glob(os.path.join(out, "*.md"))))
    raise SystemExit("unknown tool " + tool)


if __name__ == "__main__":
    if os.environ.get("RUNGSTONE_MD_SITES"):
        # which mdtext calls the run makes (md_sites.py): the tool is imported first, from its own skill folder
        # as report() does, so that its copy of _shared is loaded and can be watched
        import collections
        import md_sites
        sys.path.insert(0, OPS if sys.argv[1] == "pid_loop" else HMI)
        __import__(sys.argv[1])
        called, marked = collections.Counter(), collections.Counter()
        with md_sites.record(called, marked, MARK):
            md = report(sys.argv[1], sys.argv[2])
        md_sites.dump_if_asked(called, marked)
    else:
        md = report(sys.argv[1], sys.argv[2])
    sys.stdout.write(md)
