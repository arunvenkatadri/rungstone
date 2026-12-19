#!/usr/bin/env python3
"""select_files.py DEST - choose the files the corpus run uses, from the repositories reclone.py fetched.

Walks DEST/repos/<owner>__<name>, reads the start of every candidate file as data (nothing is run) to tell
its format, and picks a varied sample per (repository, format): graphical content first, then spread over
folders. For up to six chosen files per project it takes the previous revision from the fetched history (the
older copy is written to DEST/prev). The result is DEST/run.json, the input of run.py. The choice depends
only on the fetched files, so the same manifest gives the same run list.

Usage: python3 -I tools/corpus/select_files.py DEST [--per-project N] [--manifest FILE]
"""
import argparse
import collections
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_BYTES = 40 * 1024 * 1024
GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never", "-c", "core.fsmonitor=false",
       "-c", "filter.lfs.smudge=", "-c", "filter.lfs.process="]
ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1", GIT_CONFIG_NOSYSTEM="1")


def head(p, n=65536):
    with open(p, "rb") as f:
        b = f.read(n)
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("latin-1")


def sniff(p):
    """(format, graphical-tags) by content; None if not a PLC file of interest."""
    ext = os.path.splitext(p)[1].lower()
    base = os.path.basename(p).lower()
    try:
        t = head(p)
    except OSError:
        return None, ()
    s = t.lstrip()[:3000]
    g = []
    if s.startswith("<"):
        if "RSLogix5000Content" in s:
            for k in ("RLL", "ST", "FBD", "SFC"):
                if 'Type="%s"' % k in t:
                    g.append(k)
            return "L5X", g
        if re.search(r"<Document\b", s) and "SW." in t:
            for k, pat in (("LAD", r"<ProgrammingLanguage>\s*(F_)?LAD"), ("FBD", r"<ProgrammingLanguage>\s*(F_)?FBD"),
                           ("GRAPH", r"<ProgrammingLanguage>\s*GRAPH"), ("SCL", r"<ProgrammingLanguage>\s*SCL"),
                           ("STL", r"<ProgrammingLanguage>\s*STL")):
                if re.search(pat, t):
                    g.append(k)
            return "SIMATICML", g
        if "plcopen.org" in s.lower() or re.search(r"<project\b[^>]*plcopen", s, re.I):
            for k, pat in (("LD", "<LD>"), ("FBD", "<FBD>"), ("SFC", "<SFC>"), ("CFC", "CFC"), ("ST", "<ST>"), ("IL", "<IL>")):
                if pat in t:
                    g.append(k)
            return ("OPENPLC" if base == "plc.xml" else "PLCOPEN"), g
        if "<TcPlcObject" in s:
            m = re.findall(r'<Implementation>\s*<(\w+)', t)
            return "TWINCAT", sorted(set(m))
        if "<TcSmProject" in s or "<TcSmItem" in s:
            return "TWINCAT", ["system"]
        if ext == ".plcproj":
            return "TWINCAT", ["plcproj"]
        if re.search(r"<FBType\b", s):
            return "FBT", [x for x in ("BasicFB", "FBNetwork", "SimpleFB") if x in t]
        if re.search(r"<System\b", s) and ext == ".sys":
            return "FBT", ["system"]
        if ext == ".xml" and re.search(r"<Tags?\b|tagType", s):
            return "IGNITION", ["tags-xml"]
        return None, ()
    if ext in (".l5k",) or s.startswith("IE_VER"):
        return "L5K", ["RLL"] if re.search(r"\bN:\s", t) else []
    if ext == ".awl":
        return "AWL", []
    if ext in (".scl", ".db", ".udt"):
        return ("SCL", []) if re.search(r"(?i)\bEND_(FUNCTION_BLOCK|FUNCTION|ORGANIZATION_BLOCK|DATA_BLOCK|TYPE)\b", t) else (None, ())
    if ext in (".st", ".exp", ".iecst"):
        if re.search(r"(?i)\bEND_(FUNCTION_BLOCK|FUNCTION|PROGRAM|TYPE|VAR)\b", t):
            return "ST", []
        return "ST-OTHER", []  # e.g. Smalltalk: a negative control
    if ext == ".json" and re.search(r'"tagType"|"(root|custom)"\s*:\s*\{|"meta"\s*:\s*\{\s*"name"|"scope"\s*:', t[:20000]):
        return "IGNITION", []
    if ext == ".py" and "/script-python/" in p.replace(os.sep, "/"):
        return "IGNITION", ["script"]
    return None, ()


def git(repo, *a):
    r = subprocess.run(GIT + ["-C", repo] + list(a), capture_output=True, env=ENV, timeout=300)
    return r.returncode, r.stdout


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dest")
    ap.add_argument("--per-project", type=int, default=12)
    ap.add_argument("--manifest", default=os.path.join(HERE, "manifest.json"))
    a = ap.parse_args(argv)
    S, PER_PROJECT = os.path.abspath(a.dest), a.per_project
    root = os.path.realpath(os.path.join(HERE, "..", ".."))
    if os.path.realpath(S) == root or os.path.realpath(S).startswith(root + os.sep):
        raise SystemExit("%s is inside the Rungstone checkout; use a folder outside it" % a.dest)
    with open(a.manifest, encoding="utf-8") as f:
        clones = [{"group": e.get("group"), "repo": e["repo"], "licence": e.get("licence"), "sha": e["commit"]}
                  for e in json.load(f)["repositories"]]
    projects = []
    for c in clones:
        rdir = os.path.join(S, "repos", c["repo"].replace("/", "__"))
        if not os.path.isdir(rdir):
            continue
        found = collections.defaultdict(list)
        for dp, dns, fns in os.walk(rdir):
            dns[:] = [d for d in dns if d != ".git"]
            for f in fns:
                p = os.path.join(dp, f)
                if os.path.islink(p) or not os.path.isfile(p) or os.path.getsize(p) > MAX_BYTES or os.path.getsize(p) == 0:
                    continue
                fmt, g = sniff(p)
                if fmt:
                    found[fmt].append((p, g, os.path.getsize(p)))
        for fmt, items in found.items():
            # variety: graphical first, then spread over sizes and folders
            items.sort(key=lambda x: (-len([k for k in x[1] if k not in ("ST", "SCL", "system", "plcproj")]), x[0]))
            chosen, dirs = [], collections.Counter()
            for it in items:
                d = os.path.dirname(it[0])
                if dirs[d] >= max(3, PER_PROJECT // 3):
                    continue
                chosen.append(it)
                dirs[d] += 1
                if len(chosen) >= PER_PROJECT:
                    break
            if len(chosen) < PER_PROJECT:
                for it in items:
                    if it not in chosen:
                        chosen.append(it)
                    if len(chosen) >= PER_PROJECT:
                        break
            files = [x[0] for x in chosen]
            proj = {"id": "%s__%s" % (c["repo"].replace("/", "__"), fmt), "format": fmt, "group": c["group"],
                    "repo": c["repo"], "sha": c["sha"], "licence": c["licence"], "dir": rdir,
                    "files": files if fmt != "IGNITION" else [], "graphical": {x[0]: list(x[1]) for x in chosen},
                    "all_count": len(items), "prev": [], "folders": []}
            if fmt == "IGNITION":
                proj["hmi"] = files
                proj["plc_for_hmi"] = os.environ.get("RUNGSTONE_HMI_PLC", "")
            if fmt == "TWINCAT":
                pdirs = sorted({os.path.dirname(x[0]) for x in items if x[0].lower().endswith(".plcproj")})
                proj["folders"] = pdirs[:2]
            elif fmt in ("SIMATICML", "SCL", "PLCOPEN") and len(items) > 1:
                top = collections.Counter(os.path.dirname(x[0]) for x in items).most_common(1)[0][0]
                proj["folders"] = [top]
            # neighbouring revisions from the shallow history
            for f in files[:6]:
                rel = os.path.relpath(f, rdir)
                rc, out = git(rdir, "log", "--format=%H", "-n", "2", "--", rel)
                revs = out.decode().split()
                if rc or len(revs) < 2:
                    continue
                rc, blob = git(rdir, "cat-file", "-p", "%s:%s" % (revs[1], rel))
                if rc:
                    continue
                dest = os.path.join(S, "prev", proj["id"], revs[1][:10], os.path.basename(f))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as fo:
                    fo.write(blob)
                proj["prev"].append([dest, f])
                proj.setdefault("prev_revs", {})[f] = revs[1]
            projects.append(proj)
    with open(os.path.join(S, "run.json"), "w", encoding="utf-8") as f:
        json.dump({"dest": S, "projects": projects}, f, indent=1)
    cnt = collections.Counter(p["format"] for p in projects)
    nf = collections.Counter()
    for p in projects:
        nf[p["format"]] += len(p["files"]) + len(p.get("hmi", []))
    for k in sorted(cnt):
        print("%-10s projects %3d files %4d prev-pairs %3d" % (k, cnt[k], nf[k], sum(len(p["prev"]) for p in projects if p["format"] == k)))


if __name__ == "__main__":
    sys.exit(main())
