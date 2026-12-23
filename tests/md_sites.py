"""Every place a Markdown writer calls _shared/mdtext.py (or tag_data's code() and fmt(), which use it), found by
reading the source, and the places a run calls, so the sweep can fail when one is never run.

A site is a file and a line where such a call starts (Python reports a call at the line it starts on). The
calls are found in the source by name: a module imported as mdtext (import mdtext as mt, from _shared import
mdtext as mt, or mt = _mt() in rungstone/cli.py), a local name bound to one of its functions (C = mt.code), and
tag_data imported as td.
"""
import ast
import collections
import contextlib
import glob
import json
import os
import sys

# Sites no run can reach, each with the reason (keyed by file and the call's line as written, so they stay put
# when lines move). The test fails on a site here that is gone, as on a site not run.
NOT_RUN = {
    ("skills/rungstone-plc/scripts/migrate_codesys.py",
     'mid = lambda v: v if isinstance(v, str) and re.match(r"^M[0-9]+$", v) else C(v)  # noqa: E731'):
        "a guard: item ids are Rungstone's own numbering (M1, M2, ...), and the report sorts the items by that "
        "number, so a result with any other id stops the report before this line",
    ("skills/rungstone-plc/scripts/migrate_codesys.py",
     'mid_t = lambda v: v if isinstance(v, str) and re.match(r"^M[0-9]+$", v) else T(v)  # noqa: E731'):
        "the same guard, for the table",
}
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FUNCS = {"code", "cell", "codes", "cells", "block", "fence", "text", "word", "num", "key", "link", "shown"}
TD_FUNCS = {"code", "fmt"}


def sources():
    return sorted(glob.glob(os.path.join(ROOT, "skills", "*", "scripts", "*.py"))
                  + [os.path.join(ROOT, "rungstone", "cli.py")])


def rel(path):
    return os.path.relpath(os.path.abspath(path), ROOT).replace(os.sep, "/")


def line_of(site):
    """(file, the line as written, stripped) of a "file:line" site."""
    f, n = site.rsplit(":", 1)
    with open(os.path.join(ROOT, f), encoding="utf-8") as fh:
        return f, fh.read().split("\n")[int(n) - 1].strip()


def not_run(static, called):
    """(sites never run and not in NOT_RUN, NOT_RUN entries that match no site)."""
    never = sorted(x for x in static - set(called) if line_of(x) not in NOT_RUN)
    lines = set(line_of(x) for x in static)
    return never, sorted(k for k in NOT_RUN if k not in lines)


def static_sites(paths=None):
    """{"file:line"} of every call to an mdtext function (or td.code / td.fmt) in PATHS."""
    out = set()
    for path in paths or sources():
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        if os.path.basename(path) == "mdtext.py":
            continue
        mods, tds = set(), set()
        for n in ast.walk(tree):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    if a.name.split(".")[-1] == "mdtext":
                        mods.add(a.asname or a.name)
                    if a.name == "tag_data":
                        tds.add(a.asname or a.name)
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) \
                    and n.value.func.id == "_mt":
                mods.update(t.id for t in n.targets if isinstance(t, ast.Name))
        def helper(v):
            return isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name) and (
                (v.value.id in mods and v.attr in FUNCS) or (v.value.id in tds and v.attr in TD_FUNCS))

        aliases = set()
        for n in ast.walk(tree):
            if not isinstance(n, ast.Assign):
                continue
            for t in n.targets:   # C = mt.code, or C, T = mt.code, mt.cell
                if isinstance(t, ast.Name) and helper(n.value):
                    aliases.add(t.id)
                elif isinstance(t, ast.Tuple) and isinstance(n.value, ast.Tuple):
                    aliases.update(a.id for a, v in zip(t.elts, n.value.elts) if isinstance(a, ast.Name) and helper(v))
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            if helper(f) or (isinstance(f, ast.Name) and f.id in aliases):
                out.add("%s:%d" % (rel(path), n.lineno))
    return out


@contextlib.contextmanager
def record(called, marked=None, marker=None):
    """Within the block, count in CALLED ("file:line" -> calls) the sites that call a loaded mdtext module or
    tag_data's code() and fmt(); in MARKED the calls with MARKER in an argument."""
    real = []
    mods = [m for k, m in list(sys.modules.items()) if k.split(".")[-1] == "mdtext" and m is not None]
    tds = [m for k, m in list(sys.modules.items()) if k == "tag_data" and m is not None]
    inner = set()

    def wrap(mod, name):
        fn = getattr(mod, name)
        inner.add(os.path.abspath(mod.__file__))

        def f(*a, **k):
            fr = sys._getframe(1)
            site = "%s:%d" % (rel(fr.f_code.co_filename), fr.f_lineno)
            called[site] += 1
            if marked is not None and any(marker in str(x) for x in a):
                marked[site] += 1
            return fn(*a, **k)
        setattr(mod, name, f)
        real.append((mod, name, fn))

    for m in mods:
        for name in FUNCS:
            if hasattr(m, name):
                wrap(m, name)
    for m in tds:
        for name in TD_FUNCS:
            wrap(m, name)
    try:
        yield
    finally:
        for mod, name, fn in reversed(real):
            setattr(mod, name, fn)


def dump_if_asked(called, marked):
    """Write the counts to $RUNGSTONE_MD_SITES (a JSON file), adding to what is there."""
    path = os.environ.get("RUNGSTONE_MD_SITES")
    if not path:
        return
    old = {"called": {}, "marked": {}}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    for k, c in (("called", called), ("marked", marked)):
        for s, n in c.items():
            old[k][s] = old[k].get(s, 0) + n
    with open(path, "w", encoding="utf-8") as f:
        json.dump(old, f)


def load(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return collections.Counter(d["called"]), collections.Counter(d["marked"])
