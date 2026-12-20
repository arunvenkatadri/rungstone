#!/usr/bin/env python3
"""summary.py - count what one corpus run (or two, side by side) produced, per input format.

Reads DEST/runs/NAME/runs.jsonl and the JSON each run wrote. Prints a Markdown table to stdout: runs, crashes
(a Python traceback or exit code 5), timeouts, files Rungstone refused or could not tell the format of, parser
warnings, routines read, check findings by severity and by rule, graph gaps, and self-diffs that reported a
change (a file compared with itself should show none). With two run names it prints both and the difference.

Only counts and rule names are printed: no file content and no path from the fetched repositories.

Usage:
  python3 -I tools/corpus/summary.py DEST NAME [NAME2] [--json OUT]
"""
import argparse
import collections
import json
import os
import sys

REFUSED = {"unknown", "unknown-xml", "refused-xml", "binary-project", "not-read"}


def load(p):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def count(run_dir):
    c = collections.defaultdict(collections.Counter)
    rules = collections.Counter()
    with open(os.path.join(run_dir, "runs.jsonl"), encoding="utf-8") as f:
        recs = [json.loads(line) for line in f if line.strip()]
    for r in recs:
        k = c[r["format"]]
        k["runs"] += 1
        k["crashes"] += bool(r["traceback"])
        k["timeouts"] += bool(r["timeout"])
        if r["cmd"] in ("parse", "parse_dir") and r["rc"] == 3:
            k["refused"] += 1
        d = load(os.path.join(run_dir, r["out"])) if r["rc"] == 0 else None
        if not isinstance(d, dict):
            continue
        if r["cmd"] == "parse":
            k["files"] += 1
            for p in d.get("projects", []):
                if p.get("format") in REFUSED:
                    k["refused"] += 1
                k["warnings"] += len(p.get("warnings", []))
                k["routines"] += len(p.get("routines", []))
            k["safety_excluded"] += len(d.get("excluded_safety", []))
        elif r["cmd"] == "check":
            for sev, n in (d.get("summary") or {}).items():
                k["check_" + sev] += n
            for fd in d.get("findings", []):
                rules["%s %s" % (r["format"], fd.get("rule", "?"))] += 1
        elif r["cmd"] == "graphics":
            g = d.get("gaps") or 0
            k["graph_gaps"] += g if isinstance(g, int) else len(g)
        elif r["cmd"] in ("selfdiff", "selfdiff_dir"):
            s = d.get("summary") or {}
            # safety_items counts excluded safety logic, not a change
            k["selfdiff_changed"] += any(v for q, v in s.items() if isinstance(v, int) and q != "safety_items")
        elif r["cmd"] == "diff_prev":
            s = d.get("summary") or {}
            k["revision_pairs"] += 1
            k["pairs_no_change"] += not any(v for v in s.values() if isinstance(v, int))
    return c, rules


COLS = ["files", "runs", "crashes", "timeouts", "refused", "warnings", "routines", "safety_excluded",
        "check_high", "check_medium", "check_low", "graph_gaps", "selfdiff_changed", "revision_pairs",
        "pairs_no_change"]


def table(runs):
    names = list(runs)
    fmts = sorted(set().union(*[set(runs[n][0]) for n in names]))
    out = ["| Format | Count | " + " | ".join(names) + (" | Change |" if len(names) == 2 else " |"),
           "|---|---|" + "---|" * len(names) + ("---|" if len(names) == 2 else "")]
    for f in fmts:
        for col in COLS:
            vals = [runs[n][0].get(f, {}).get(col, 0) for n in names]
            if not any(vals):
                continue
            row = "| %s | %s | %s |" % (f, col, " | ".join(str(v) for v in vals))
            if len(names) == 2:
                row += " %+d |" % (vals[1] - vals[0])
            out.append(row)
    out += ["", "| Check rule | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for rule in sorted(set().union(*[set(runs[n][1]) for n in names])):
        out.append("| %s | %s |" % (rule, " | ".join(str(runs[n][1].get(rule, 0)) for n in names)))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dest")
    ap.add_argument("names", nargs="+")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    if len(a.names) > 2:
        ap.error("give one or two run names")
    runs = {n: count(os.path.join(a.dest, "runs", n)) for n in a.names}
    print(table(runs))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({n: {"formats": runs[n][0], "rules": runs[n][1]} for n in runs}, f, indent=1, sort_keys=True)


if __name__ == "__main__":
    sys.exit(main())
