#!/usr/bin/env python3
"""reclone.py DEST - fetch the public repositories in tools/corpus/manifest.json into DEST/repos.

Each repository is fetched at the commit the manifest names, with the 20 commits before it (the corpus run
compares some files with an earlier revision), as a sparse checkout of PLC, HMI and SCADA file types only.
DEST must be outside the Rungstone checkout. Nothing in a fetched repository is ever run: git hooks, LFS
filters, fsmonitor and symlinks are switched off, only https is allowed, and the files are read by
select_files.py and run.py as data.

Usage: python3 -I tools/corpus/reclone.py DEST [--manifest FILE] [--only GROUP ...] [--repo OWNER/NAME ...]
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
DEPTH = 20
# file types checked out (git sparse-checkout patterns); everything else in a repository is never written
PLC_PATTERNS = ["*.[Ll]5[XxKk]", "*.[Xx][Mm][Ll]", "*.[Ss][Cc][Ll]", "*.[Aa][Ww][Ll]", "*.[Ss][Tt]", "*.[Ee][Xx][Pp]",
                "*.[Tt][Cc][Pp][Oo][Uu]", "*.[Tt][Cc][Gg][Vv][Ll]", "*.[Tt][Cc][Dd][Uu][Tt]", "*.[Tt][Cc][Tt][Tt][Oo]",
                "*.[Tt][Cc][Ii][Oo]", "*.plcproj", "*.tsproj", "*.xti", "*.[Ff][Bb][Tt]", "*.[Ss][Yy][Ss]", "*.res",
                "*.adp", "*.[Dd][Bb]", "*.[Uu][Dd][Tt]", "*.lad", "*.rll", "*.csv"]
IGNITION_PATTERNS = ["*.json", "*.py", "*.xml", "*.csv"]
GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
       "-c", "core.symlinks=false", "-c", "core.fsmonitor=false", "-c", "filter.lfs.smudge=",
       "-c", "filter.lfs.process=", "-c", "filter.lfs.required=false"]
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1", GIT_CONFIG_NOSYSTEM="1")


def git(*args, cwd=None):
    return subprocess.run(GIT + list(args), cwd=cwd, env=ENV, capture_output=True, text=True, timeout=1800)


def inside(path, parent):
    path, parent = os.path.realpath(path), os.path.realpath(parent)
    return path == parent or path.startswith(parent + os.sep)


def fetch(entry, dest):
    """Fetch one repository at its commit. Returns a status string."""
    repo, commit = entry["repo"], entry["commit"]
    if not entry["url"].startswith("https://github.com/") or "/" not in repo or ".." in repo:
        return "skipped: not a github.com https URL"
    d = os.path.join(dest, "repos", repo.replace("/", "__"))
    if os.path.isdir(os.path.join(d, ".git")):
        head = git("rev-parse", "HEAD", cwd=d).stdout.strip()
        return "present" if head == commit else "present at %s, not %s: remove the folder to fetch again" % (head[:10], commit[:10])
    os.makedirs(d)
    for args in (["init", "-q"], ["remote", "add", "origin", entry["url"] + ".git"],
                 ["sparse-checkout", "set", "--no-cone"] + (IGNITION_PATTERNS if entry.get("group") == "IGNITION"
                                                              else PLC_PATTERNS),
                 ["fetch", "-q", "--no-tags", "--depth", str(DEPTH), "--filter=blob:none", "origin", commit],
                 ["checkout", "-q", "FETCH_HEAD"]):
        r = git(*args, cwd=d)
        if r.returncode:
            return "failed at git %s: %s" % (args[0], (r.stderr.strip().splitlines() or [""])[-1][:200])
    head = git("rev-parse", "HEAD", cwd=d).stdout.strip()
    return "fetched" if head == commit else "fetched, but HEAD is %s" % head


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dest", help="folder to fetch into (outside the Rungstone checkout)")
    ap.add_argument("--manifest", default=os.path.join(HERE, "manifest.json"))
    ap.add_argument("--only", action="append", default=[], metavar="GROUP", help="only this format group")
    ap.add_argument("--repo", action="append", default=[], metavar="OWNER/NAME", help="only this repository")
    a = ap.parse_args(argv)
    if inside(a.dest, ROOT):
        raise SystemExit("%s is inside the Rungstone checkout; use a folder outside it" % a.dest)
    with open(a.manifest, encoding="utf-8") as f:
        repos = json.load(f)["repositories"]
    os.makedirs(os.path.join(a.dest, "repos"), exist_ok=True)
    ok = 0
    for e in repos:
        if (a.only and e.get("group") not in a.only) or (a.repo and e["repo"] not in a.repo):
            continue
        st = fetch(e, a.dest)
        ok += st in ("fetched", "present")
        print("%-10s %-55s %s" % (e.get("group", ""), e["repo"], st), flush=True)
    print("%d repositories ready in %s" % (ok, os.path.join(a.dest, "repos")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
