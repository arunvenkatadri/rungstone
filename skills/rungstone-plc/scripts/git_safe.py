"""git_safe.py - run git so that a repository cannot make it run the repository's own commands or reach a network.

A repository folder that arrives as a zip, on a USB stick or on a share carries its own .git/config, and every
clone carries .gitattributes. Both can name commands git would run: core.fsmonitor, filter drivers (clean,
smudge, process), diff drivers (textconv, command), an external diff, a pager. Config can also pull in other
files (include.path, includeIf) and objects/info/alternates can point git at another object store, both of which
may be on a network path. Rungstone's git reads (diff_exports.py, review_change.py, git_setup.py) go through
run() here:

- git is found by absolute path on PATH, never in the current folder (a planted git.exe there is not run).
- Every call gets -c overrides that come after, and so win over, every config file: core.fsmonitor=false,
  core.hooksPath set to the null device, diff.external and core.pager emptied, protocol.allow=never (git refuses
  every transport, so a partial clone's missing objects cannot be fetched with any git version, and no remote
  helper or login prompt is reached), core.untrackedCache=false; plus --no-pager, and --no-lazy-fetch on git
  2.44 or later.
- Only commands that run no filter or driver are used: rev-parse, ls-tree, ls-files, cat-file blob,
  diff --name-status between two commits (with --no-ext-diff --no-textconv), config. The working tree is read
  as plain files by Python, never through git, so clean filters and fsmonitor are never asked.
- check_repo() refuses a repository whose own config includes other files (include.path, includeIf) or whose
  object store borrows from another (objects/info/alternates), and a .git file or alternates entry that names a
  network path (\\\\host\\share, //host/share, /net/...). Those are read before any git command runs.

Not covered: the user's own global and system git config (their includes and excludes files), and input paths
the user chooses on a network share.
"""

import hashlib
import os
import re
import subprocess

OVERRIDES = ("core.fsmonitor=false", "core.hooksPath=" + os.devnull, "diff.external=", "core.pager=",
             "protocol.allow=never", "core.untrackedCache=false")
NETWORK_PATH = re.compile(r"^(?:\\\\|//|/net/|/Network/|[a-z][a-z0-9+.-]*://)", re.I)
_GIT = []


class GitRefused(SystemExit):
    pass


def find_git():
    """Absolute path of git from PATH, skipping relative entries (".", "") so the current folder is never searched."""
    names = ("git.exe",) if os.name == "nt" else ("git",)
    for d in os.get_exec_path():
        if not d or not os.path.isabs(d):
            continue
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    raise SystemExit("git not found on PATH (relative PATH entries such as '.' are not searched)")


def base():
    if not _GIT:
        exe = find_git()
        cmd = [exe, "--no-pager"]
        for o in OVERRIDES:
            cmd += ["-c", o]
        r = subprocess.run(cmd + ["--no-lazy-fetch", "version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        _GIT.append(cmd + (["--no-lazy-fetch"] if r.returncode == 0 else []))
    return list(_GIT[0])


def run(repo, *args):
    """subprocess.CompletedProcess of git -C repo ARGS, hardened."""
    return subprocess.run(base() + ["-C", repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL)


def _git_dir(start):
    """The .git folder for start (searching upward, as git does), following a "gitdir:" file. None if none."""
    d = os.path.abspath(start)
    while True:
        cand = os.path.join(d, ".git")
        if os.path.isdir(cand):
            return cand
        if os.path.isfile(cand):
            with open(cand, encoding="utf-8", errors="replace") as f:
                line = f.readline().strip()
            target = line[len("gitdir:"):].strip() if line.startswith("gitdir:") else ""
            if NETWORK_PATH.match(target):
                raise GitRefused("refused: %s points git at a network path (%s)" % (cand, target))
            return os.path.normpath(os.path.join(d, target)) if target else None
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


INCLUDE = re.compile(r"^\s*\[\s*include(?:if)?\b", re.I)


def check_repo(repo):
    """Refuse a repository whose config pulls in other files or whose objects come from elsewhere."""
    gd = _git_dir(repo)
    if not gd:
        return
    dirs = [gd]
    common = os.path.join(gd, "commondir")
    if os.path.isfile(common):
        with open(common, encoding="utf-8", errors="replace") as f:
            c = f.read().strip()
        if NETWORK_PATH.match(c):
            raise GitRefused("refused: %s points git at a network path (%s)" % (common, c))
        dirs.append(os.path.normpath(os.path.join(gd, c)))
    for d in dirs:
        for name in ("config", "config.worktree"):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                with open(p, encoding="utf-8", errors="replace") as f:
                    if any(INCLUDE.match(line) for line in f):
                        raise GitRefused("refused: %s includes other config files (include/includeIf); Rungstone "
                                         "does not read such a repository" % p)
        alt = os.path.join(d, "objects", "info", "alternates")
        if os.path.isfile(alt):
            with open(alt, encoding="utf-8", errors="replace") as f:
                entries = [l.strip() for l in f if l.strip() and not l.startswith("#")]
            if entries:
                raise GitRefused("refused: %s borrows objects from another store (%s); Rungstone does not read "
                                 "such a repository" % (alt, ", ".join(entries)))


def object_format(repo):
    r = run(repo, "rev-parse", "--show-object-format")
    fmt = r.stdout.decode().strip() if r.returncode == 0 else ""
    return fmt or "sha1"


def blob_id(data, fmt="sha1"):
    """git's object id of a blob with exactly these bytes (no filters, no line-ending conversion)."""
    h = hashlib.new("sha256" if fmt == "sha256" else "sha1")
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()
