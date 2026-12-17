"""
git_setup.py - make plain `git diff` show TwinCAT and CODESYS project files as readable text.

git can run a "textconv" filter on chosen files before it diffs them. This helper writes the two
pieces that turn that on for one repository:

  .gitattributes                 *.TcPOU diff=rungstone   (one line per file pattern)
  .git/config (this repo only)   diff.rungstone.textconv = '<python>' '<path to plc_text.py>'

After that, `git diff`, `git log -p`, `git show` and most git GUIs show POUs, GVLs, DUTs, tasks and
I/O links as text without GUIDs or line-id tables. The files in the repository are not changed:
textconv only affects what diffs display, and `git diff --no-textconv` shows the raw XML.

Default patterns: TwinCAT .TcPOU .TcGVL .TcDUT .TcTTO .TcIO .tsproj .xti. CODESYS projects are
binary; commit their PLCopen XML export and add its pattern with --pattern (for example
--pattern "plc/*.xml"), since a bare *.xml would catch unrelated files.

Without --write nothing is changed: it prints what it would do. With --write it edits only
.gitattributes in the repository root and the repository's own git config (never the global
one). --remove --write undoes both (and deletes a .gitattributes left empty that git does not track,
and any textconv cache an older setup left under refs/notes/textconv/rungstone); --remove alone shows
what it would undo. The textconv setting names this copy of plc_text.py, so after Rungstone moves (a
new version), run it again. Text views are not cached, so an updated plc_text.py takes effect at once.

The command is written with forward slashes and each part in single quotes, because git runs it
through a POSIX shell (also on Windows, where TwinCAT runs): backslashes, spaces, $ and backticks in
the paths stay as they are.

Usage:
  python3 git_setup.py [--repo DIR] [--pattern GLOB ...]            show what would change
  python3 git_setup.py [--repo DIR] [--pattern GLOB ...] --write    make the change
  python3 git_setup.py [--repo DIR] --check                          report the current setup
  python3 git_setup.py [--repo DIR] --remove [--write]               show what it would undo / undo it
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DRIVER = "rungstone"
DEFAULT_PATTERNS = ("*.TcPOU", "*.TcGVL", "*.TcDUT", "*.TcTTO", "*.TcIO", "*.tsproj", "*.xti")
MARK = "# Rungstone: readable diffs of PLC project files (git_setup.py)"


_GIT = []


def git_cmd():
    """git, with --no-lazy-fetch when this git has it (2.44+), so a read in a partial clone never fetches missing
    objects from the remote. Older git has no way to turn that off; the README says so."""
    if not _GIT:
        r = subprocess.run(["git", "--no-lazy-fetch", "version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        _GIT.append(["git", "--no-lazy-fetch"] if r.returncode == 0 else ["git"])
    return list(_GIT[0])


def git(repo, *args, check=True):
    r = subprocess.run(git_cmd() + ["-C", repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and r.returncode:
        raise SystemExit("git %s: %s" % (" ".join(args[:2]), r.stderr.decode("utf-8", "replace").strip()))
    return r.returncode, r.stdout.decode("utf-8", "replace").strip()


NOTES_REF = "refs/notes/textconv/%s" % DRIVER


def posix_path(p):
    """Windows paths with forward slashes (git's shell eats backslashes); other paths unchanged."""
    if os.name == "nt" or re.match(r"^[A-Za-z]:\\", p):
        return p.replace("\\", "/")
    return p


def textconv_command(python=None, script=None):
    """The textconv command, safe for git's POSIX shell: forward slashes, each part single-quoted."""
    python = posix_path(python or sys.executable or "python3")
    script = posix_path(script or os.path.join(HERE, "plc_text.py"))
    return "%s %s" % (shlex.quote(python), shlex.quote(script))


def command_script(cmd):
    """The script path named by a textconv command, or None."""
    try:
        parts = shlex.split(cmd or "")
    except ValueError:
        return None
    return parts[1] if len(parts) >= 2 else None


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
    # no cachetextconv: the cache is keyed by the command string, so an updated plc_text.py at the same
    # path would keep showing old views, and the cache itself is a new ref in the repository
    git(p["repo"], "config", "--local", "--unset-all", "diff.%s.cachetextconv" % DRIVER, check=False)


def remove(repo, do_it):
    top = git(repo, "rev-parse", "--show-toplevel")[1]
    attrs = os.path.join(top, ".gitattributes")
    have = read_attributes(attrs)
    keep = [l for l in have if l != MARK and not l.rstrip().endswith(" diff=%s" % DRIVER)]
    removed = len(have) - len(keep)
    tracked = git(top, "ls-files", "--error-unmatch", "--", ".gitattributes", check=False)[0] == 0
    delete_file = os.path.isfile(attrs) and removed > 0 and not any(l.strip() for l in keep) and not tracked
    section = git(top, "config", "--local", "--get-regexp", r"^diff\.%s\." % DRIVER, check=False)[1]
    notes = git(top, "rev-parse", "--verify", "--quiet", NOTES_REF, check=False)[0] == 0
    out = {"repo": top, "gitattributes_lines_to_remove": removed, "delete_empty_gitattributes": delete_file,
           "config_section": "diff.%s" % DRIVER if section else None, "notes_ref": NOTES_REF if notes else None,
           "written": bool(do_it)}
    if not do_it:
        out["note"] = "Nothing changed. Run again with --remove --write to undo the setup."
        return out
    if delete_file:
        os.remove(attrs)
    elif removed:
        with open(attrs, "w", encoding="utf-8") as f:
            f.write("\n".join(keep).rstrip("\n") + ("\n" if keep else ""))
    if section:
        git(top, "config", "--local", "--remove-section", "diff.%s" % DRIVER, check=False)
    if notes:
        git(top, "update-ref", "-d", NOTES_REF)
    return out


def check(repo):
    top = git(repo, "rev-parse", "--show-toplevel")[1]
    lines = [l for l in read_attributes(os.path.join(top, ".gitattributes")) if l.rstrip().endswith(" diff=%s" % DRIVER)]
    cmd = git(top, "config", "--local", "--get", "diff.%s.textconv" % DRIVER, check=False)[1]
    script = command_script(cmd) or ""
    return {"repo": top, "patterns": [l.split()[0] for l in lines], "textconv": cmd or None,
            "textconv_script_found": bool(script) and os.path.isfile(script),
            "matches_this_copy": cmd == textconv_command(),
            "ready": bool(lines) and bool(script) and os.path.isfile(script)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--pattern", action="append", default=[], help="extra file pattern, e.g. plc/*.xml for PLCopen exports")
    ap.add_argument("--no-defaults", action="store_true", help="use only the --pattern patterns")
    ap.add_argument("--write", action="store_true", help="make the change (setup, or undo with --remove)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true")
    g.add_argument("--remove", action="store_true")
    a = ap.parse_args(argv)
    if a.check:
        if a.write:
            ap.error("--check changes nothing; leave out --write")
        print(json.dumps(check(a.repo), indent=1))
        return
    if a.remove:
        print(json.dumps(remove(a.repo, a.write), indent=1))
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
