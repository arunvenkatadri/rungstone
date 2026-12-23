"""git_safe.py - run git so that a repository cannot make it run the repository's own commands or reach a network.

A repository folder that arrives as a zip, on a USB stick or on a share carries its own .git/config, and every
clone carries .gitattributes. Both can name commands git would run: core.fsmonitor, filter drivers (clean,
smudge, process), diff drivers (textconv, command), an external diff, a pager, a remote's URL (ext::, a remote
helper) reached by a partial clone's lazy fetch. Config can also pull in other files (include, includeIf), move
the work tree (core.worktree) and objects/info/alternates can point git at another object store, any of which
may be a network path. Rungstone's git reads (diff_exports.py, review_change.py, git_setup.py) go through run()
here, whether the scripts run from the plugin or from the rungstone command line:

- git is found by absolute path on PATH, never in the current folder (a planted git.exe there is not run).
- Every git child gets an environment built here, not inherited: PATH, GIT_ALLOW_PROTOCOL empty (git refuses
  every transport; this beats any protocol.*.allow in any config), GIT_NO_LAZY_FETCH=1, GIT_TERMINAL_PROMPT=0,
  GIT_CONFIG_NOSYSTEM=1, GIT_CONFIG_GLOBAL and HOME pointing nowhere (no system or user config is read), and
  nothing else (no inherited GIT_DIR, GIT_WORK_TREE, GIT_CONFIG_*, GIT_SSH*, GIT_ASKPASS...). On Windows only
  SYSTEMROOT is passed through, which Windows programs need.
- Every call also gets -c overrides that win over the repository's config: core.fsmonitor=false, core.hooksPath
  set to the null device, diff.external and core.pager emptied, protocol.allow=never and
  protocol.<name>.allow=never for file, git, http, https, ext and fd, core.untrackedCache=false; plus
  --no-pager, and --no-lazy-fetch on git 2.44 or later.
- Only commands that run no filter or driver are used: rev-parse, ls-tree, ls-files, cat-file, diff
  --name-status between two commits (with --no-ext-diff --no-textconv), config. The working tree is read as
  plain files by Python, never through git, so clean filters and fsmonitor are never asked.
- check_repo() reads the repository's own config files with git's parser (git config --file, includes off)
  before any other git command, and refuses a repository whose config includes other files, sets
  core.worktree, or is a partial clone (extensions.partialClone, a promisor remote), or whose object store
  borrows from another (objects/info/alternates), and a .git or commondir file that names a network path.

- safe.directory entries (and only those) are read from the user's global git config, so a repository another
  user owns (a share, another drive) is read when the user listed it there; git's refusal otherwise is explained.

Not covered: input paths the user chooses on a network share.
"""

import hashlib
import os
import re
import subprocess
import tempfile

# per-transport overrides as a second lock behind the empty GIT_ALLOW_PROTOCOL in child_env(): a repository's own
# protocol.<name>.allow=always would otherwise beat the plain protocol.allow=never
TRANSPORTS = ("file", "git", "http", "https", "ssh", "ext", "fd")
OVERRIDES = ("core.fsmonitor=false", "core.hooksPath=" + os.devnull, "diff.external=", "core.pager=",
             "protocol.allow=never", "core.untrackedCache=false") + \
    tuple("protocol.%s.allow=never" % t for t in TRANSPORTS)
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


def child_env():
    """The whole environment a git child gets. Nothing is inherited except PATH (and SYSTEMROOT on Windows)."""
    env = {"PATH": os.pathsep.join(d for d in os.get_exec_path() if d and os.path.isabs(d)),
           "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1",
           # HOME and XDG_CONFIG_HOME on the null device: git older than 2.32 (no GIT_CONFIG_GLOBAL) finds no
           # user config there either
           "HOME": os.devnull, "XDG_CONFIG_HOME": os.devnull, "LC_ALL": "C"}
    if os.name == "nt":
        sysroot = os.environ.get("SYSTEMROOT")
        if sysroot:
            env["SYSTEMROOT"] = sysroot
    return env


def user_safe_directories(cmd):
    """The safe.directory entries of the user's own global git config (~/.gitconfig, ~/.config/git/config), and
    nothing else from it: git checks who owns a repository, and a repository on a share or another user's folder
    is only read if the user listed it there (git config --global --add safe.directory PATH)."""
    out = []
    for p in (os.path.expanduser("~/.gitconfig"), os.path.expanduser("~/.config/git/config")):
        if os.path.isfile(p):
            r = subprocess.run(cmd + ["config", "--file", p, "--no-includes", "--get-all", "safe.directory"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                               env=child_env(), cwd=tempfile.gettempdir())
            out += [v for v in r.stdout.decode("utf-8", "replace").splitlines() if v.strip()]
    return out


def explain(stderr):
    """git's error text, with a Rungstone-specific note when git refused a repository another user owns."""
    text = stderr.decode("utf-8", "replace").strip() if isinstance(stderr, bytes) else stderr.strip()
    if "dubious ownership" in text:
        return ("git refuses this repository because another user owns it. Rungstone reads only the safe.directory "
                "entries of your global git config: add the repository there (git config --global --add "
                "safe.directory <path>) and run again. git said: " + text.splitlines()[0])
    return text


def base():
    if not _GIT:
        exe = find_git()
        cmd = [exe, "--no-pager"]
        for o in OVERRIDES:
            cmd += ["-c", o]
        r = subprocess.run(cmd + ["--no-lazy-fetch", "version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, env=child_env())
        for d in user_safe_directories(cmd):
            cmd += ["-c", "safe.directory=" + d]
        _GIT.append(cmd + (["--no-lazy-fetch"] if r.returncode == 0 else []))
    return list(_GIT[0])


def run(repo, *args):
    """subprocess.CompletedProcess of git -C repo ARGS, hardened (repo None: no -C, run from the temp folder)."""
    where = ["-C", repo] if repo else []
    return subprocess.run(base() + where + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, env=child_env(), cwd=None if repo else tempfile.gettempdir())


def run_input(repo, data, *args):
    """run, with data (bytes) given to git on its standard input (git cat-file --batch)."""
    where = ["-C", repo] if repo else []
    return subprocess.run(base() + where + list(args), input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=child_env(), cwd=None if repo else tempfile.gettempdir())


def _git_dir(start):
    """(.git folder, the folder holding it, whether it was reached through a "gitdir:" file) for start, searching
    upward as git does. None if none."""
    d = os.path.abspath(start)
    while True:
        cand = os.path.join(d, ".git")
        if os.path.isdir(cand):
            return cand, d, False
        if os.path.isfile(cand):
            with open(cand, encoding="utf-8", errors="replace") as f:
                line = f.readline().strip()
            target = line[len("gitdir:"):].strip() if line.startswith("gitdir:") else ""
            if NETWORK_PATH.match(target):
                raise GitRefused("refused: %s points git at a network path (%s)" % (cand, target))
            return (os.path.normpath(os.path.join(d, target)), d, True) if target else None
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


def config_entries(path):
    """[(key, value)] of one config file, read by git's own parser with includes off (git config --file)."""
    r = run(None, "config", "--file", path, "--no-includes", "--null", "--list")
    if r.returncode:
        raise GitRefused("refused: git could not read %s: %s" % (path, r.stderr.decode("utf-8", "replace").strip()))
    out = []
    for item in r.stdout.decode("utf-8", "replace").split("\0"):
        if item:
            k, _, v = item.partition("\n")
            out.append((k.lower(), v))
    return out


def refusal(key, value):
    """Why a repository config entry makes the repository unreadable for Rungstone, or None."""
    if key.startswith(("include.", "includeif.")):
        return "includes other config files (%s)" % key
    if key == "core.worktree":
        return "moves its work tree elsewhere (core.worktree = %s)" % value
    if key == "extensions.partialclone" or (key.startswith("remote.") and (
            key.endswith(".partialclonefilter") or (key.endswith(".promisor") and value.lower() in ("true", "yes", "on", "1", "")))):
        return "is a partial clone (%s); its missing objects would have to be fetched" % key
    return None


def check_repo(repo):
    """Refuse a repository whose config pulls in other files, moves the work tree, or needs fetching, or whose
    objects come from elsewhere. Reads only the repository's own files; runs no git command inside it.
    A submodule (or linked work tree) whose core.worktree names the very folder whose .git file points at it
    is the usual layout and is read."""
    found = _git_dir(repo)
    if not found:
        return
    gd, top, via_file = found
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
                for k, v in config_entries(p):
                    if k == "core.worktree" and via_file and \
                            os.path.realpath(os.path.join(d, v)) == os.path.realpath(top):
                        continue   # an absorbed submodule's git dir pointing back at its own folder
                    why = refusal(k, v)
                    if why and k == "core.worktree" and "%smodules%s" % (os.sep, os.sep) in d + os.sep:
                        why = ("is a submodule whose core.worktree (%s) is not the folder %s" % (v, top))
                    if why:
                        raise GitRefused("refused: the repository %s; Rungstone does not read such a repository "
                                         "(%s)" % (why, p))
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
