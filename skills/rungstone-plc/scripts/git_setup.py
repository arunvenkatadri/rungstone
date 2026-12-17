"""
git_setup.py - make plain `git diff` show TwinCAT and CODESYS project files as readable text.

git can run a "textconv" filter on chosen files before it diffs them. This helper writes the two
pieces that turn that on for one repository:

  .gitattributes                 *.TcPOU diff=rungstone   (one line per file pattern)
  .git/config (this repo only)   diff.rungstone.textconv = <python> <path to plc_text.py>
                                 diff.rungstone.cachetextconv = true

After that, `git diff`, `git log -p`, `git show` and most git GUIs show POUs, GVLs, DUTs, tasks and
I/O links as text without GUIDs or line-id tables. The files in the repository are not changed:
textconv only affects what diffs display, and `git diff --no-textconv` shows the raw XML.

Default patterns: TwinCAT .TcPOU .TcGVL .TcDUT .TcTTO .TcIO .tsproj .xti. CODESYS projects are
binary; commit their PLCopen XML export and add its pattern with --pattern (for example
--pattern "plc/*.xml"), since a bare *.xml would catch unrelated files.

Without --write nothing is changed: it prints what it would do. With --write it edits only
.gitattributes in the repository root and the repository's own git config (never the global
one). --remove undoes both. The textconv setting names this copy of plc_text.py, so after Rungstone
moves (a new version), run it again.

Usage:
  python3 git_setup.py [--repo DIR] [--pattern GLOB ...]            show what would change
  python3 git_setup.py [--repo DIR] [--pattern GLOB ...] --write    make the change
  python3 git_setup.py [--repo DIR] --check                          report the current setup
  python3 git_setup.py [--repo DIR] --remove                         undo it
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DRIVER = "rungstone"
DEFAULT_PATTERNS = ("*.TcPOU", "*.TcGVL", "*.TcDUT", "*.TcTTO", "*.TcIO", "*.tsproj", "*.xti")
MARK = "# Rungstone: readable diffs of PLC project files (git_setup.py)"


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and r.returncode:
        raise SystemExit("git %s: %s" % (" ".join(args[:2]), r.stderr.decode("utf-8", "replace").strip()))
    return r.returncode, r.stdout.decode("utf-8", "replace").strip()


def textconv_command():
    def q(p):
        return '"%s"' % p if " " in p else p
    return "%s %s" % (q(sys.executable or "python3"), q(os.path.join(HERE, "plc_text.py")))


def read_attributes(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        return f.read().splitlines()


def wanted_lines(patterns):
    return ["%s diff=%s" % (p, DRIVER) for p in patterns]


def plan(repo, patterns):
    top = git(repo, "rev-parse", "--show-toplevel")[1]
    attrs = os.path.join(top, ".gitattributes")
    have = read_attributes(attrs)
    missing = [l for l in wanted_lines(patterns) if l not in have]
    cmd = textconv_command()
    current = git(top, "config", "--local", "--get", "diff.%s.textconv" % DRIVER, check=False)[1]
    return {"repo": top, "gitattributes": attrs, "add_lines": missing, "textconv": cmd,
            "textconv_now": current or None, "config_change": current != cmd}


def write(p):
    if p["add_lines"]:
        have = read_attributes(p["gitattributes"])
        block = ([MARK] if MARK not in have else []) + p["add_lines"]
        with open(p["gitattributes"], "a", encoding="utf-8") as f:
            if have and have[-1].strip():
                f.write("\n")
            f.write("\n".join(block) + "\n")
    git(p["repo"], "config", "--local", "diff.%s.textconv" % DRIVER, p["textconv"])
    git(p["repo"], "config", "--local", "diff.%s.cachetextconv" % DRIVER, "true")


def remove(repo):
    top = git(repo, "rev-parse", "--show-toplevel")[1]
    attrs = os.path.join(top, ".gitattributes")
    have = read_attributes(attrs)
    keep = [l for l in have if l != MARK and not l.rstrip().endswith(" diff=%s" % DRIVER)]
    removed = len(have) - len(keep)
    if removed:
        with open(attrs, "w", encoding="utf-8") as f:
            f.write("\n".join(keep).rstrip("\n") + ("\n" if keep else ""))
    git(top, "config", "--local", "--remove-section", "diff.%s" % DRIVER, check=False)
    return {"repo": top, "gitattributes_lines_removed": removed, "config_section_removed": "diff.%s" % DRIVER}


def check(repo):
    top = git(repo, "rev-parse", "--show-toplevel")[1]
    lines = [l for l in read_attributes(os.path.join(top, ".gitattributes")) if l.rstrip().endswith(" diff=%s" % DRIVER)]
    cmd = git(top, "config", "--local", "--get", "diff.%s.textconv" % DRIVER, check=False)[1]
    script = cmd.split(" ", 1)[1].strip('"') if " " in cmd else ""
    return {"repo": top, "patterns": [l.split()[0] for l in lines], "textconv": cmd or None,
            "textconv_script_found": bool(script) and os.path.isfile(script),
            "matches_this_copy": cmd == textconv_command(),
            "ready": bool(lines) and bool(script) and os.path.isfile(script)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--pattern", action="append", default=[], help="extra file pattern, e.g. plc/*.xml for PLCopen exports")
    ap.add_argument("--no-defaults", action="store_true", help="use only the --pattern patterns")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--write", action="store_true", help="change .gitattributes and this repository's git config")
    g.add_argument("--check", action="store_true")
    g.add_argument("--remove", action="store_true")
    a = ap.parse_args(argv)
    if a.check:
        print(json.dumps(check(a.repo), indent=1))
        return
    if a.remove:
        print(json.dumps(remove(a.repo), indent=1))
        return
    patterns = ([] if a.no_defaults else list(DEFAULT_PATTERNS)) + a.pattern
    p = plan(a.repo, patterns)
    if a.write:
        write(p)
        p["written"] = True
    else:
        p["written"] = False
        p["note"] = "Nothing changed. Run again with --write to make these changes."
    print(json.dumps(p, indent=1))


if __name__ == "__main__":
    main()
