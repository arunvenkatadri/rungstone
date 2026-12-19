"""Round 3 entry script (experimental, unsupported): Francesco Nobili's claude-plc-benchmark at commit c76be86,
driven by the recorded wrappers (../scripts/round3/run_plain.sh, run_plugin.sh, run3.py, env3.sh) with the
model on Ollama and the two monitors on. See LOCAL_MODELS.md at the top of the branch local-models.

  python3 -I round3.py --check                 preflight checks only
  python3 -I round3.py                         plain variant: his protocol, 5 attempts per level, up to 3 fix rounds
  python3 -I round3.py --variant plugin [--n 2]   plugin variant, first tries only (outside his protocol)

Nothing is downloaded: fetch his benchmark and the STruC++ release asset yourself, then run prepare_round3.sh.
His runners resume from result files that exist, so a stopped run can be started again.
"""
import argparse
import csv
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lm_common as lm  # noqa: E402
import to_csv  # noqa: E402
import check  # noqa: E402

BASE = "/tmp/rs-r3"                       # fixed in run_plain.sh, run_plugin.sh and env3.sh
STRUCPP = "/tmp/rs-r3-strucpp/strucpp/strucpp"


def main(argv):
    ap = argparse.ArgumentParser(prog="round3.py", description=__doc__.splitlines()[0])
    ap.add_argument("--variant", choices=("plain", "plugin"), default="plain")
    ap.add_argument("--n", type=int, default=2, help="plugin variant: attempts per level (default 2, as recorded)")
    ap.add_argument("--rs", default="/tmp/rs-main",
                    help="plugin variant: the plugin is read from RS-r3, made with prepare_rungstone.sh a66a90f /tmp/rs-main-r3 --read-only")
    ap.add_argument("--run-dir", help="output folder (default /tmp/rs-lm-runs/round3-<variant>-<time>)")
    ap.add_argument("--resume", action="store_true", help="continue from result files already in the work copy")
    ap.add_argument("--socket-control", action="store_true",
                    help="also run the socket positive control (opens a real TCP connection to 1.1.1.1:443)")
    ap.add_argument("--check", action="store_true", help="run every preflight check and stop")
    a = ap.parse_args(argv)

    lm.check_environment()
    check.server(3)
    work = os.path.join(BASE, "work" if a.variant == "plain" else "work-plugin")
    bench = os.path.join(BASE, "bench")
    for path, what in ((bench, "benchmark clone"), (os.path.join(work, "harness"), "work copy (prepare_round3.sh)"),
                       (STRUCPP, "STruC++ (prepare_round3.sh)")):
        if not os.path.exists(path):
            raise lm.Refused("%s not found: %s" % (what, path))
    head = subprocess.run(["git", "-C", bench, "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != lm.RECORDED["benchmark_commit"]:
        raise lm.Refused("%s is at %s, not %s" % (bench, head, lm.RECORDED["benchmark_commit"]))
    results = os.path.join(work, "results")
    existing = [os.path.join(d, x) for d in (results, *(os.path.join(results, "level%d" % n) for n in (2, 3, 4)))
                if os.path.isdir(d) for x in os.listdir(d) if x.startswith("attempt_0")]
    if existing and not a.resume:
        raise lm.Refused("%s already holds %d attempt folders; use --resume to continue them, or prepare a fresh work copy"
                         % (results, len(existing)))
    env = dict(os.environ)
    if a.variant == "plugin":
        plugin = os.path.abspath(a.rs) + "-r3"
        try:
            with open(os.path.join(plugin, ".rungstone-commit")) as f:
                got = f.read().strip()
        except OSError:
            raise lm.Refused("%s was not made by prepare_rungstone.sh" % plugin)
        if got != lm.RECORDED["rounds"][3]["rungstone_commit"]:
            raise lm.Refused("%s holds Rungstone %s, not %s" % (plugin, got, lm.RECORDED["rounds"][3]["rungstone_commit"]))
        env.update(RS=os.path.abspath(a.rs), N=str(a.n))
    if a.check:
        print("checks passed")
        return 0

    run_dir = lm.make_run_dir(a.run_dir, "round3-" + a.variant)
    lm.copy_scripts(run_dir, ["round3"])
    os.makedirs(os.path.join(run_dir, "claude-home"), exist_ok=True)
    script = os.path.join(run_dir, "run_plain.sh" if a.variant == "plain" else "run_plugin.sh")
    lm.start_monitors(run_dir, "round3")
    controls = {}
    try:
        controls = lm.run_controls(run_dir, "pids_harness.txt", a.socket_control)
        if not controls["proxy"] or controls["socket"] is False:
            raise lm.Refused("a positive control was not caught; see %s/controls.log" % run_dir)
        with open(os.path.join(run_dir, "run.log"), "a") as log:
            p = subprocess.Popen(["bash", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for line in p.stdout:
                sys.stdout.write(line)
                log.write(line)
            p.wait()
    finally:
        lm.stop_monitors(run_dir)
        rounds, tests = to_csv.r3(results, a.variant, run_dir)
        net = lm.network_row(run_dir, 3, "round 3 %s variant: %d model calls" % (a.variant, len(rounds)), len(rounds), controls)
        with open(os.path.join(run_dir, "network.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(net), lineterminator="\n")
            w.writeheader()
            w.writerow(net)
    print("results: %s/round3_rounds.csv, %s/round3_tests.csv, %s/network.csv" % (run_dir, run_dir, run_dir))
    print("network: %s proxy entries, %s non-loopback sockets" % (net["proxy_tripwire_entries"], net["non_loopback_sockets"]))
    print("compare: python3 -I %s/to_csv.py compare %s/round3_rounds.csv docs/benchmarks/local-models/round3_rounds.csv"
          % (os.path.relpath(lm.HERE, lm.ROOT), run_dir))
    print("summary: python3 -I %s/summarize.py %s" % (run_dir, results))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
