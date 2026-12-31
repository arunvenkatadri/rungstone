"""Check the built pip package (wheel and sdist) before anyone installs it.

    python -m build && python tools/check_package.py dist

1. The files: every file in the wheel and the sdist is one pyproject.toml names, tracked in git and byte for byte the
   same; none is missing; and the sample files are only those `rungstone doctor` reads, each from a folder the README
   lists as written for this repository.
2. No text in them looks like a key, a token, a private key or an e-mail address.
3. Each installs into a new, empty environment, and there `rungstone --version`, `diff` on a sample pair and `doctor`
   give what they should. The commands run outside the repository, so nothing can come from this copy.

Exits 1 with the reasons. Installing the sdist fetches the build tool (hatchling) from PyPI.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLE = "rungstone/_bundle/"
SCRIPTS = "skills/rungstone-plc/scripts/"
MANIFEST = ".claude-plugin/plugin.json"
SDIST_ONLY = ("LICENSE", "PYPI.md", "pyproject.toml", ".gitignore")
# written by the build, not copied from the repository
GENERATED = re.compile(r"^(?:PKG-INFO|rungstone-[^/]+\.dist-info/(?:METADATA|WHEEL|RECORD|entry_points\.txt|"
                       r"licenses/LICENSE))$")
SECRETS = {
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}",
    "API key": r"\bsk-[A-Za-z0-9_-]{20,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{30,}|\bxox[abprs]-[\w-]{10,}",
    "PyPI token": r"\bpypi-[A-Za-z0-9_-]{20,}",
    "assigned password": r"(?i)\b(?:password|passwd|secret|api_?key|token)\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']",
    "e-mail address": r"\b[\w.+-]+@(?!example\.)[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|ai|dev|edu|gov)\b",
}


def version():
    with open(os.path.join(ROOT, MANIFEST), encoding="utf-8") as f:
        return json.load(f)["version"]


def doctor_fixtures():
    """The sample files and folders `rungstone doctor` names, as paths in the repository."""
    sys.path.insert(0, ROOT)
    from rungstone import cli
    base = os.path.join(ROOT, "fixtures")
    return sorted({os.path.relpath(a, ROOT).replace(os.sep, "/") for _, argv in cli.self_tests() for a in argv
                   if a.startswith(base + os.sep)})


def authored_folders():
    """The folders the README's "Fixtures and rights" table lists as written for this repository."""
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        return re.findall(r"^\| `(fixtures/[^`*]+)` \|.*\| authored for Rungstone \|$", f.read(), re.M)


def expected(tracked, fixtures):
    """What the package takes from the repository: the command line, the scripts, the version and the samples."""
    def wanted(f):
        return (f.startswith(("rungstone/", SCRIPTS)) or f == MANIFEST
                or any(f == x or f.startswith(x + "/") for x in fixtures))
    return {f for f in tracked if wanted(f)}


def package_fixtures():
    """The fixture paths pyproject.toml puts in the package (read as text: Python 3.9 has no TOML reader)."""
    with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
        text = f.read()
    sdist = set(re.findall(r'^  "(fixtures/[^"]+)",$', text, re.M))
    wheel = dict(re.findall(r'^"(fixtures/[^"]+)" = "([^"]+)"$', text, re.M))
    if sdist != set(wheel) or any(v != BUNDLE + k for k, v in wheel.items()):
        raise SystemExit("pyproject.toml: the sdist and the wheel list different fixtures")
    return sorted(sdist)


def contents(path):
    """{name: bytes} of a wheel or an sdist (without the sdist's top folder)."""
    if path.endswith(".whl"):
        with zipfile.ZipFile(path) as z:
            return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}
    out = {}
    with tarfile.open(path) as t:
        for m in t.getmembers():
            if m.isdir():
                continue
            if not m.isfile():
                raise SystemExit("%s: %s is not a plain file" % (path, m.name))
            out[m.name.split("/", 1)[1]] = t.extractfile(m).read()
    return out


def source_of(name):
    """The repository path a packaged file comes from."""
    return name[len(BUNDLE):] if name.startswith(BUNDLE) else name


def file_problems(label, files, want, read):
    """want: repository paths that must be there; read(path) gives the repository's bytes."""
    bad, seen = [], set()
    for name, data in sorted(files.items()):
        if GENERATED.match(name):
            continue
        src = source_of(name)
        if src not in want:
            bad.append("%s: %s does not belong in the package" % (label, name))
            continue
        seen.add(src)
        if data != read(src):
            bad.append("%s: %s differs from the repository's file" % (label, name))
    bad += ["%s: %s is missing" % (label, f) for f in sorted(want - seen)]
    return bad


def secret_problems(label, files):
    bad = []
    for name, data in sorted(files.items()):
        text = data.decode("utf-8", "replace")
        for what, rx in SECRETS.items():
            m = re.search(rx, text)
            if m:   # say where, not what
                bad.append("%s: %s line %d looks like it holds a %s" % (label, name, text.count("\n", 0, m.start()) + 1, what))
    return bad


def install_problems(label, path, tmp):
    env_dir = os.path.join(tmp, "env")
    venv.create(env_dir, with_pip=True)
    bin_dir = os.path.join(env_dir, "Scripts" if os.name == "nt" else "bin")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    work = os.path.join(tmp, "work")
    os.makedirs(work)
    for v in ("v1", "v2"):
        shutil.copy(os.path.join(ROOT, "fixtures", "plc", "codesys_diff", "Dosing_%s_PLCopen.xml" % v), work)

    def run(*argv):
        p = subprocess.run([os.path.join(bin_dir, argv[0])] + list(argv[1:]), cwd=work, env=env, capture_output=True,
                           text=True, encoding="utf-8", timeout=600)
        return p.returncode, p.stdout, p.stderr

    rc, out, err = run("python", "-m", "pip", "install", "--quiet", "--disable-pip-version-check", os.path.abspath(path))
    if rc:
        return ["%s: pip install failed: %s" % (label, err.strip()[-800:])]
    bad = []
    rc, out, err = run("rungstone", "--version")
    if rc or version() not in out.split():
        bad.append("%s: --version gave %d %r" % (label, rc, (out + err)[-300:]))
    rc, out, err = run("rungstone", "diff", "Dosing_v1_PLCopen.xml", "Dosing_v2_PLCopen.xml")
    # the six changes fixtures/plc/codesys_diff/README.md names
    missing = [w for w in ("bTankLow", "T#20S", "40.0", "DINT", "PT0.02S", "%IX0.2") if w not in out]
    if rc != 1 or missing:
        bad.append("%s: diff on the sample pair gave exit %d, without %s %s" % (label, rc, missing, err[-300:]))
    rc, out, err = run("rungstone", "diff", "Dosing_v1_PLCopen.xml", "Dosing_v1_PLCopen.xml")
    if rc != 0:
        bad.append("%s: diff of a file with itself gave exit %d %s" % (label, rc, err[-300:]))
    rc, out, err = run("rungstone", "doctor", "--json")
    try:
        res = json.loads(out)
    except ValueError:
        return bad + ["%s: doctor gave exit %d %s" % (label, rc, err[-500:])]
    checks = {c["check"]: c["result"] for c in res["checks"]}
    failed = {k: v for k, v in checks.items() if v not in ("ok", "none")}
    if rc or not res["ok"] or failed or not any(k.startswith("Self-test: ") for k in checks):
        bad.append("%s: doctor gave exit %d %s" % (label, rc, failed or checks))
    if os.path.realpath(ROOT) in os.path.realpath(res["root"]):
        bad.append("%s: the installed command ran from the repository, not from the package" % label)
    return bad


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        sys.exit("usage: python tools/check_package.py DIST_FOLDER")
    names = sorted(n for n in os.listdir(argv[0]) if n.startswith("rungstone-") and n.endswith((".whl", ".tar.gz")))
    want_names = ["rungstone-%s-py3-none-any.whl" % version(), "rungstone-%s.tar.gz" % version()]
    if names != want_names:
        sys.exit("%s holds %s, not %s" % (argv[0], names, want_names))
    tracked = set(subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], check=True, capture_output=True, text=True)
                  .stdout.split("\0")) - {""}
    fixtures, authored, bad = package_fixtures(), authored_folders(), []
    if fixtures != minimal(doctor_fixtures(), fixtures):
        bad.append("pyproject.toml's fixtures are not the ones rungstone doctor reads")
    bad += ["%s is not in a folder the README lists as written for this repository" % x for x in fixtures
            if not any(x == a or x.startswith(a + "/") for a in authored)]
    want = expected(tracked, fixtures)

    def read(f):
        with open(os.path.join(ROOT, f), "rb") as fh:
            return fh.read()

    for n in names:
        files = contents(os.path.join(argv[0], n))
        bad += file_problems(n, files, want | (set(SDIST_ONLY) if n.endswith(".gz") else set()), read)
        bad += secret_problems(n, files)
        print("read %s: %d files" % (n, len(files)))
    for n in names:
        tmp = tempfile.mkdtemp(prefix="rungstone-package-")
        try:
            found = install_problems(n, os.path.join(argv[0], n), tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        bad += found
        print("installed %s: --version, diff and doctor %s" % (n, "failed" if found else "ok"))
    if bad:
        sys.exit("\n".join(bad))
    print("ok   rungstone %s, Python %s" % (version(), sys.version.split()[0]))


def minimal(needed, listed):
    """The entries of LISTED that hold something NEEDED, plus anything needed that no entry holds."""
    held = {x for x in listed for n in needed if n == x or n.startswith(x + "/")}
    return sorted(held | {n for n in needed if not any(n == x or n.startswith(x + "/") for x in listed)})


if __name__ == "__main__":
    main()
