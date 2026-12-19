"""Rounds 1 and 2: Rungstone's own eval-style tasks through Claude Code and the Codex CLI, model on Ollama.

Used by round1.py and round2.py. The runs, their prompts and their task labels come from the published data
(docs/benchmarks/local-models/round{1,2}_runs.csv and tools/benchmarks/local-models/outputs/*.jsonl), so the
same runs are repeated with the same prompts. Each run goes through the recorded run scripts
(../scripts/round1_2/run_claude.sh and run_codex.sh, copied unchanged into the run folder except for the one
line noted in LOCAL_MODELS.md), with the two monitors on.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lm_common as lm  # noqa: E402
import to_csv  # noqa: E402
import check  # noqa: E402

SOURCES = {1: ("round1_runs.csv", None, "round1.jsonl"), 2: ("round2_runs.csv", "B", "round2_batch_B.jsonl")}
SMOKE_PROMPT = ("List the files in fixtures/plc/codesys_diff and say in one sentence what that folder holds. "
                "Do not change any file.")
# Codex --oss: point it at the loopback address explicitly (the recorded runs used Codex's built-in default).
CODEX_LINE = "export CODEX_OSS_BASE_URL=%s/v1   # added by repro/round12.py: loopback address made explicit\n" % lm.RECORDED_SERVER


def published_runs(round_no):
    csv_name, batch, jsonl = SOURCES[round_no]
    with open(os.path.join(lm.DOCS, csv_name), encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if (batch is None or r["batch"] == batch) and r["outcome"] != "smoke"]
    prompts, order = {}, []
    with open(os.path.join(lm.BENCH, "outputs", jsonl), encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            prompts[d["run_id"]] = d["prompt"]
            order.append(d["run_id"])
    by_id = {r["run_id"]: r for r in rows}
    runs = []
    for rid in order:
        if rid in by_id:
            r = dict(by_id[rid])
            r["prompt"] = prompts[rid]
            runs.append(r)
    return runs


def smoke_runs(round_no, harnesses):
    model = lm.RECORDED["rounds"][round_no]["model"]
    out = []
    for h in harnesses:
        out.append({"run_id": ("cc" if h == "Claude Code" else "cx") + "_smoke", "harness": h, "model": model,
                    "task": "smoke", "graded_against": "", "prompt_variant": "smoke", "max_score": "",
                    "prompt": SMOKE_PROMPT})
    return out


def prepare_run_dir(run_dir):
    lm.copy_scripts(run_dir, ["round1_2"])
    os.makedirs(os.path.join(run_dir, "claude-home"), exist_ok=True)
    os.makedirs(os.path.join(run_dir, "codex-home"), exist_ok=True)
    os.replace(os.path.join(run_dir, "codex_config.toml"), os.path.join(run_dir, "codex-home", "config.toml"))
    p = os.path.join(run_dir, "run_codex.sh")
    with open(p, encoding="utf-8") as f:
        lines = f.readlines()
    i = next(n for n, l in enumerate(lines) if l.startswith("for v in $(env"))
    lines.insert(i + 1, CODEX_LINE)
    with open(p, "w", encoding="utf-8") as f:
        f.writelines(lines)


def main(round_no, argv):
    ap = argparse.ArgumentParser(prog="round%d.py" % round_no, description=__doc__.splitlines()[0])
    ap.add_argument("--rs", default="/tmp/rs-main", help="Rungstone export made with prepare_rungstone.sh (default /tmp/rs-main)")
    ap.add_argument("--run-dir", help="output folder (default /tmp/rs-lm-runs/round%d-<time>)" % round_no)
    ap.add_argument("--only", action="append", default=[], metavar="RUN_ID", help="run only these run_ids (repeatable)")
    ap.add_argument("--harness", choices=("both", "claude", "codex"), default="both")
    ap.add_argument("--smoke", action="store_true", help="one short task instead of the published runs (not part of the data)")
    ap.add_argument("--socket-control", action="store_true",
                    help="also run the socket positive control (opens a real TCP connection to 1.1.1.1:443)")
    ap.add_argument("--list", action="store_true", help="print the runs and stop")
    ap.add_argument("--check", action="store_true", help="run every preflight check and stop")
    a = ap.parse_args(argv)

    lm.check_environment()
    rec = lm.RECORDED["rounds"][round_no]
    harnesses = {"both": ("Codex", "Claude Code"), "claude": ("Claude Code",), "codex": ("Codex",)}[a.harness]
    runs = smoke_runs(round_no, harnesses) if a.smoke else published_runs(round_no)
    runs = [r for r in runs if r["harness"] in harnesses and (not a.only or r["run_id"] in a.only)]
    if a.list:
        for r in runs:
            print("%-22s %-12s %-16s %s" % (r["run_id"], r["harness"], r["task"], r["prompt"][:70]))
        return 0
    if not runs:
        raise lm.Refused("no runs selected")

    check.server(round_no)
    rs = os.path.abspath(a.rs)
    commit_file = os.path.join(rs, ".rungstone-commit")
    if not os.path.exists(commit_file):
        raise lm.Refused("%s was not made by prepare_rungstone.sh" % rs)
    with open(commit_file) as f:
        got = f.read().strip()
    if got != rec["rungstone_commit"]:
        raise lm.Refused("%s holds Rungstone %s; round %d used %s (prepare_rungstone.sh %s DEST)"
                         % (rs, got, round_no, rec["rungstone_commit"], rec["rungstone_commit"]))
    if not os.path.isdir(os.path.join(rs, "dist", "codex", "rungstone", "skills")):
        raise lm.Refused("%s has no Codex edition (dist/codex/rungstone/skills)" % rs)
    if a.check:
        print("checks passed; %d runs would run" % len(runs))
        return 0

    run_dir = lm.make_run_dir(a.run_dir, "round%d%s" % (round_no, "-smoke" if a.smoke else ""))
    prepare_run_dir(run_dir)
    manifest = {"round": round_no, "batch": SOURCES[round_no][1] or "", "model": rec["model"], "rungstone": got,
                "started": time.strftime("%Y-%m-%d %H:%M:%S"), "runs": runs}
    with open(os.path.join(run_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1)
    env = dict(os.environ, RS=rs)
    lm.start_monitors(run_dir, "round12")
    controls = {}
    try:
        controls = lm.run_controls(run_dir, "pids_codex.txt", a.socket_control)
        if not controls["proxy"] or controls["socket"] is False:
            raise lm.Refused("a positive control was not caught; see %s/controls.log" % run_dir)
        for n, r in enumerate(runs, 1):
            script = "run_claude.sh" if r["harness"] == "Claude Code" else "run_codex.sh"
            print("%s [%d/%d] %s %s" % (time.strftime("%H:%M:%S"), n, len(runs), r["run_id"], r["harness"]), flush=True)
            subprocess.run(["bash", os.path.join(run_dir, script), r["run_id"], rec["model"], r["prompt"]], env=env)
    finally:
        lm.stop_monitors(run_dir)
        rows = to_csv.r12(run_dir)
        net = lm.network_row(run_dir, round_no, "%d run(s), %s" % (len(rows), ", ".join(sorted({r["harness"] for r in runs}))),
                             len(rows), controls)
        with open(os.path.join(run_dir, "network.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(net), lineterminator="\n")
            w.writeheader()
            w.writerow(net)
    print("results: %s/round%d_runs.csv, %s/round%d.jsonl, %s/network.csv" % (run_dir, round_no, run_dir, round_no, run_dir))
    print("network: %s proxy entries, %s non-loopback sockets" % (net["proxy_tripwire_entries"], net["non_loopback_sockets"]))
    print("grade the answers against docs/benchmarks/local-models/rubrics.md, then compare:")
    print("  python3 -I %s/to_csv.py compare %s/round%d_runs.csv docs/benchmarks/local-models/round%d_runs.csv"
          % (os.path.relpath(lm.HERE, lm.ROOT), run_dir, round_no, round_no))
    return 0
