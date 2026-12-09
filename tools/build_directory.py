"""Build the Claude plugin directory edition: only the files the plugin needs at run time.

The directory scans every file in the submitted plugin folder (here the repository root of
the tracked branch). Fixtures, evals, tests, tools, the shared/ sources and maintainer docs
are not needed by anyone who installs the plugin, and some of them (PLC exports such as
.L5X, .TcPOU, .scl, .vbs, a Dockerfile, a .st file whose first bytes look like a binary
archive signature to libmagic) fall outside the directory's allowed file list. So the
directory tracks the generated `directory` branch instead of `main`.

    tools/build_directory.py              write the tree to dist/directory/
    tools/build_directory.py --branch     also commit that tree to the local `directory` branch

The branch commit uses a temporary index, so the working tree and the current branch are not
touched. Publishing the branch is a separate, explicit step (git push origin directory), done
by .github/workflows/directory.yml after the tests pass on main.

What ships: .claude-plugin/ (manifest, marketplace, icon), README.md, LICENSE, PRIVACY.md,
commands/, skills/ (each skill keeps its vendored scripts/_shared copy so it also works as a
standalone .skill package) and the README images. Relative README links to files that do not
ship are rewritten to the GitHub copy on main.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "dist", "directory")
BRANCH = "directory"
REPO_URL = "https://github.com/arunvenkatadri/rungstone/blob/main/"

SHIP_FILES = (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", ".claude-plugin/icon.png",
              "README.md", "LICENSE", "PRIVACY.md")
SHIP_DIRS = ("commands/", "skills/", "docs/images/")
# Never shipped in the directory edition, even if present (branch "full" adds them).
NEVER = ("hooks/", "mcp/", ".mcp.json")

# The directory's allowed list: text files, complete PNG/JPEG/GIF/WebP images, fonts.
TEXT_EXT = (".md", ".py", ".json", ".html", ".txt", ".csv", ".svg")
TEXT_NAMES = ("LICENSE",)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")
FONT_EXT = (".woff", ".woff2", ".ttf", ".otf")
MAX_TEXT_BYTES = 256 * 1024       # any non-image, non-font file over this is held
MAX_ANY_BYTES = 5 * 1024 * 1024   # any file over this stops validation
MAX_FILES = 512

LINK = re.compile(r"(\]\()([^)#\s]+)(\))")


def tracked():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def shipped_paths(paths=None):
    """Tracked files that ship in the directory edition, sorted."""
    keep = []
    for p in paths if paths is not None else tracked():
        if p.startswith(NEVER) or "__pycache__/" in p or p.endswith(".pyc"):
            continue
        if p in SHIP_FILES or p.startswith(SHIP_DIRS):
            keep.append(p)
    return sorted(keep)


def rewrite_links(text, shipped):
    """Point relative Markdown links at GitHub when their target does not ship."""
    def fix(m):
        target = m.group(2)
        if "://" in target or target.startswith("mailto:") or target in shipped:
            return m.group(0)
        return m.group(1) + REPO_URL + target + m.group(3)
    return LINK.sub(fix, text)


def contents():
    """{path: bytes} for every shipped file, as it is written to the directory edition."""
    paths = shipped_paths()
    shipped = set(paths)
    out = {}
    for p in paths:
        with open(os.path.join(ROOT, p), "rb") as f:
            data = f.read()
        if p == "README.md":
            data = rewrite_links(data.decode("utf-8"), shipped).encode("utf-8")
        out[p] = data
    return out


def write_tree(dest=OUT):
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    files = contents()
    for p, data in files.items():
        t = os.path.join(dest, p)
        os.makedirs(os.path.dirname(t), exist_ok=True)
        with open(t, "wb") as f:
            f.write(data)
        if os.access(os.path.join(ROOT, p), os.X_OK):
            os.chmod(t, 0o755)
    return files


def git(*args, env=None, inp=None, cwd=ROOT):
    p = subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, env=env, input=inp)
    if p.returncode:
        raise SystemExit("git %s failed: %s" % (" ".join(args), p.stderr.decode()))
    return p.stdout.decode().strip()


def commit_branch(dest=OUT):
    """Commit dest as the next commit on the local `directory` branch (temporary index)."""
    src = git("rev-parse", "HEAD")
    parent = subprocess.run(["git", "rev-parse", "--verify", "-q", "refs/heads/" + BRANCH],
                            cwd=ROOT, capture_output=True).stdout.decode().strip()
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"), GIT_WORK_TREE=dest,
                   GIT_DIR=git("rev-parse", "--absolute-git-dir"))
        git("add", "-A", "-f", ".", env=env, cwd=dest)
        tree = git("write-tree", env=env, cwd=dest)
    if parent and git("rev-parse", parent + "^{tree}") == tree:
        print("directory branch already up to date (%s)" % parent[:7])
        return parent
    msg = "Directory edition built from main %s\n" % src[:12]
    args = ["commit-tree", tree] + (["-p", parent] if parent else [])
    commit = git(*args, inp=msg.encode())
    git("update-ref", "refs/heads/" + BRANCH, commit)
    print("directory branch -> %s (from %s)" % (commit[:7], src[:7]))
    return commit


def main():
    files = write_tree()
    size = sum(len(d) for d in files.values())
    print("wrote %d files, %d bytes, to %s" % (len(files), size, os.path.relpath(OUT, ROOT)))
    if "--branch" in sys.argv:
        commit_branch()
    return 0


if __name__ == "__main__":
    sys.exit(main())
