#!/usr/bin/env python3
"""run.py - run Rungstone's no-AI command line over the corpus that reclone.py and select_files.py prepared.

Every fetched file is untrusted data. This script never runs anything from the corpus: it starts
`python3 -I <rungstone>/rungstone ...` (and graphics.py) with the corpus files as arguments, from a working
directory inside the output folder, and records for every run: exit code, crash/traceback, timeout, wall
time, peak memory (the child's max RSS from wait4) and the output.

Input: DEST/run.json from select_files.py, listing per project: id, format, files, and "prev" pairs (an
older revision of a file, taken from the fetched history into DEST/prev).

Runs per file:   parse, check, deps --plc, diff F F (self-diff), lockin, graphics.py (graph + SVG redraw)
Runs per pair:   diff PREV F, review PREV F
Runs per project (folder formats such as TwinCAT, or several files): parse, check, deps, diff DIR DIR

Output: DEST/runs/NAME/runs.jsonl (one record per run) and each run's output next to it. summary.py
counts the records; give it two run folders to compare two Rungstone versions.

Usage:
  python3 -I tools/corpus/run.py --rungstone ROOT --dest DEST --name NAME [--jobs 6] [--timeout 180]
                                 [--only FORMAT ...] [--project ID ...] [--max-files N]
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

GRAPHICS = os.path.join("skills", "rungstone-plc", "scripts", "graphics.py")


def run(argv, cwd, timeout, out_prefix):
    """Run argv; return a record. stdout/stderr go to files next to out_prefix."""
    t0 = time.time()
    with open(out_prefix + ".out", "wb") as fo, open(out_prefix + ".err", "wb") as fe:
        p = subprocess.Popen(argv, cwd=cwd, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL,
                             env={"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "HOME": cwd,
                                  "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"})
        timed_out, status, ru = False, None, None
        while True:
            pid, status, ru = os.wait4(p.pid, os.WNOHANG)
            if pid:
                break
            if time.time() - t0 > timeout:
                p.kill()
                pid, status, ru = os.wait4(p.pid, 0)
                timed_out = True
                break
            time.sleep(0.02)
    secs = time.time() - t0
    rc = os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (status >> 8)
    rss = ru.ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)  # MB
    with open(out_prefix + ".err", "rb") as f:
        err = f.read().decode("utf-8", "replace")
    return {"rc": rc, "secs": round(secs, 2), "rss_mb": round(rss, 1), "timeout": timed_out,
            "traceback": "Traceback (most recent call last)" in err or rc == 5,
            "err_tail": err.strip().splitlines()[-1][:300] if err.strip() else ""}


def slug(*parts):
    h = hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]
    base = os.path.basename(parts[-1])[:40].replace(" ", "_")
    return "%s_%s" % (base, h)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--rungstone", required=True, help="the Rungstone checkout to run")
    ap.add_argument("--dest", required=True, help="the folder reclone.py and select_files.py prepared")
    ap.add_argument("--name", required=True, help="a name for this run (a folder under DEST/runs)")
    ap.add_argument("--jobs", type=int, default=6, help="projects run at the same time")
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--project", action="append", default=[])
    ap.add_argument("--max-files", type=int, default=0)
    ap.add_argument("--python", default=sys.executable)
    a = ap.parse_args(argv)
    root = os.path.abspath(a.rungstone)
    cli = [a.python, "-I", os.path.join(root, "rungstone"), "--debug"]
    gfx = [a.python, "-I", os.path.join(root, GRAPHICS)]
    a.out = os.path.join(os.path.abspath(a.dest), "runs", a.name)
    here = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    out_real = os.path.realpath(a.out)
    for repo in (here, os.path.realpath(root)):
        if out_real == repo or out_real.startswith(repo + os.sep):
            sys.exit("run.py: the output must be outside the Rungstone checkout (got %s)" % a.out)
    with open(os.path.join(a.dest, "run.json"), encoding="utf-8") as f:
        man = json.load(f)
    os.makedirs(a.out, exist_ok=True)
    log = open(os.path.join(a.out, "runs.jsonl"), "a", encoding="utf-8")
    lock = threading.Lock()
    work = os.path.join(a.out, "_cwd")
    os.makedirs(work, exist_ok=True)

    def do(proj, target, cmd, argv_):
        key = slug(proj["id"], cmd, target)
        d = os.path.join(a.out, proj["id"])
        os.makedirs(d, exist_ok=True)
        prefix = os.path.join(d, cmd + "__" + key)
        rec = run(argv_, work, a.timeout, prefix)
        rec.update({"project": proj["id"], "format": proj["format"], "target": target, "cmd": cmd,
                    "out": os.path.relpath(prefix + ".out", a.out)})
        with lock:
            log.write(json.dumps(rec) + "\n")
            log.flush()
        flag = "TIMEOUT" if rec["timeout"] else ("CRASH" if rec["traceback"] else "rc=%d" % rec["rc"])
        print("%-10s %-28s %-14s %-8s %6.1fs %6.0fMB %s" % (proj["format"], proj["id"][:28], cmd, flag, rec["secs"],
                                                             rec["rss_mb"], os.path.basename(target)[:50]), flush=True)
        return rec

    def one(proj):
        files = proj["files"][:a.max_files] if a.max_files else proj["files"]
        hmi = proj.get("hmi") or []
        for f in files:
            do(proj, f, "parse", cli + ["parse", "--json", f])
            if proj["format"] == "IGNITION":
                continue
            do(proj, f, "check", cli + ["check", "--json", "--fail-on", "none", f])
            do(proj, f, "deps", cli + ["deps", "--json", "--plc", f])
            do(proj, f, "selfdiff", cli + ["diff", "--json", f, f])
            do(proj, f, "lockin", cli + ["lockin", "--json", f])
            gout = os.path.join(a.out, proj["id"], "gfx_" + slug(proj["id"], f))
            do(proj, f, "graphics", gfx + [f, "-o", gout])
        for old, new in proj.get("prev", []):
            do(proj, new, "diff_prev", cli + ["diff", "--json", old, new])
            do(proj, new, "review_prev", cli + ["review", "--json", old, new])
        for d in proj.get("folders", []):
            do(proj, d, "parse_dir", cli + ["parse", "--json", d])
            do(proj, d, "check_dir", cli + ["check", "--json", "--fail-on", "none", d])
            do(proj, d, "deps_dir", cli + ["deps", "--json", "--plc", d] + (["--hmi"] + hmi if hmi else []))
            do(proj, d, "selfdiff_dir", cli + ["diff", "--json", d, d])
            do(proj, d, "lockin_dir", cli + ["lockin", "--json", d])
        if proj["format"] == "IGNITION" and hmi:
            plc = proj.get("plc_for_hmi")
            if plc:
                do(proj, hmi[0], "deps_hmi", cli + ["deps", "--json", "--plc", plc, "--hmi"] + hmi)

    todo = [p for p in man["projects"] if (not a.only or p["format"] in a.only) and (not a.project or p["id"] in a.project)]
    with ThreadPoolExecutor(max(1, a.jobs)) as ex:
        list(ex.map(one, todo))
    log.close()
    print("runs written to %s" % os.path.join(a.out, "runs.jsonl"))


if __name__ == "__main__":
    sys.exit(main())
