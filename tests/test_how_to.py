"""The how-to pages (docs/how-to/) answer one question each with commands and their real output. This test keeps
them from rotting:

- every `python3 -m rungstone ...` line in a ```sh block is run exactly as written, from the repository root,
  and must exit with the code the page states ("Output (exit code N ...)");
- the output pasted under it must be what the command prints now (stdout, then stderr; this repository's
  absolute path is written `<repo>`), line by line and in order, where each trim marker "[... N lines
  trimmed ...]" stands for exactly N lines; trailing spaces are ignored, indentation is not;
- a line starting with `python3 -m rungstone` in any fence other than ```sh fails the test, so a command
  cannot silently stop being run;
- files a command is told to write (`-o`, `--html`, `--out`) must exist after it ran, and so must every
  `.rungstone/examples/...` path the page's text names once the page's commands have run;
- every `/rungstone:NAME` plugin command a page names exists in commands/;
- each page has its question as the title and the sections the index promises, every relative link resolves
  (files and Markdown heading anchors), the index lists every page, and the README links the index.

The pages write their example output under .rungstone/examples/ (ignored by git); this test removes that folder
before and after it runs. Commands that read git revisions of this repository are skipped when the clone does
not hold those commits (a shallow clone).

python3 -m unittest discover -s tests -p 'test_how_to.py'
"""
import os
import re
import shlex
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
HOWTO = os.path.join(ROOT, "docs", "how-to")
EXAMPLES = os.path.join(ROOT, ".rungstone", "examples")
FENCE = re.compile(r"^(`{3,}|~{3,})(\S*)\s*$")
TRIM = re.compile(r"^\[\.\.\. (\d+) lines? trimmed \.\.\.\]$")
EXIT = re.compile(r"\bexit code (\d)\b")
PLUGIN = re.compile(r"/rungstone:([a-z-]+)")
LINK = re.compile(r"\]\(([^)\s]+)\)")
SECTIONS = ("## Answer", "## Command line (no AI model)", "## In Claude Code or Codex",
            "## What Rungstone does not read or do here", "## Next")


def pages():
    return sorted(os.path.join(HOWTO, n) for n in os.listdir(HOWTO) if n.endswith(".md") and n != "README.md")


def blocks(text):
    """(info, body lines, text since the previous block) for each fenced block."""
    out, lines, i, prose = [], text.splitlines(), 0, []
    while i < len(lines):
        m = FENCE.match(lines[i])
        if not m:
            prose.append(lines[i])
            i += 1
            continue
        fence, info, body = m.group(1), m.group(2), []
        i += 1
        while i < len(lines) and lines[i].rstrip() != fence:
            body.append(lines[i])
            i += 1
        out.append((info, body, "\n".join(prose)))
        prose = []
        i += 1
    return out


def runs(path):
    """(command, expected exit code, pasted output lines) for each command on a page."""
    with open(path, encoding="utf-8") as f:
        bl = blocks(f.read())
    out = []
    for k, (info, body, _) in enumerate(bl):
        if info != "sh":
            continue
        cmds = [l for l in body if l.strip()]
        assert len(cmds) == 1 and cmds[0].startswith("python3 -m rungstone "), (path, cmds)
        assert k + 1 < len(bl) and bl[k + 1][0] == "text", "%s: %s has no output block after it" % (path, cmds[0])
        m = EXIT.search(bl[k + 1][2])
        assert m, "%s: no 'exit code N' before the output of %s" % (path, cmds[0])
        out.append((cmds[0], int(m.group(1)), bl[k + 1][1]))
    return out


def mismatch(pasted, actual):
    """None when the pasted block is the actual output with each trim marker standing for exactly its N lines;
    otherwise a description of the first difference."""
    i = 0
    for n, line in enumerate(pasted, 1):
        m = TRIM.match(line.strip())
        if m:
            i += int(m.group(1))
            if i > len(actual):
                return "pasted line %d: the trim marker skips past the end of the output (%d lines)" % (n, len(actual))
            continue
        if i >= len(actual):
            return "pasted line %d: %r is past the end of the output" % (n, line)
        if line.rstrip() != actual[i].rstrip():
            return "pasted line %d: %r, but output line %d is %r" % (n, line, i + 1, actual[i])
        i += 1
    if i != len(actual):
        return "the pasted block ends at output line %d of %d with no trim marker for the rest" % (i, len(actual))
    return None


WRITES = ("-o", "--output", "--html", "--out")
NAMED = re.compile(r"`(\.rungstone/examples/[^`\s]+)`")


def git_setup_done():
    p = subprocess.run(["git", "-C", ROOT, "config", "--get", "diff.rungstone.textconv"], capture_output=True)
    return p.returncode == 0


def slug(heading):
    s = heading.strip().lower()
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def anchors(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    found = set()
    in_code = False
    for line in text.splitlines():
        if FENCE.match(line):
            in_code = not in_code
        elif not in_code and line.startswith("#"):
            found.add(slug(line.lstrip("#")))
    return found


def has_commit(rev):
    p = subprocess.run(["git", "-C", ROOT, "cat-file", "-e", rev + "^{commit}"], capture_output=True)
    return p.returncode == 0


class HowToPages(unittest.TestCase):

    def setUp(self):
        shutil.rmtree(EXAMPLES, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(EXAMPLES, ignore_errors=True)

    def test_commands_run_as_written(self):
        count = 0
        for path in pages():
            for cmd, code, pasted in runs(path):
                with self.subTest(page=os.path.basename(path), command=cmd):
                    argv = shlex.split(cmd)
                    for i, a in enumerate(argv):
                        if a == "--git" and not all(has_commit(r.split("~")[0]) for r in argv[i + 1:i + 3]):
                            self.skipTest("this clone does not hold the commits the page reads")
                    if argv[3:4] == ["git-setup"] and git_setup_done():
                        self.skipTest("this clone already has the git-setup textconv filter (the page shows a clone without it)")
                    p = subprocess.run([sys.executable] + argv[1:], cwd=ROOT, capture_output=True, text=True,
                                       timeout=300)
                    got = (p.stdout + p.stderr).replace(ROOT, "<repo>")
                    self.assertEqual(p.returncode, code, got[-2000:])
                    self.assertIsNone(mismatch(pasted, got.splitlines()), "pasted output differs for: " + cmd)
                    for i, a in enumerate(argv[:-1]):
                        if a in WRITES:
                            self.assertTrue(os.path.exists(os.path.join(ROOT, argv[i + 1])),
                                            "%s promised by: %s" % (argv[i + 1], cmd))
                    count += 1
            with open(path, encoding="utf-8") as f:
                for named in sorted(set(NAMED.findall(f.read()))):
                    self.assertTrue(os.path.exists(os.path.join(ROOT, named)),
                                    "%s names %s, which its commands did not write" % (os.path.basename(path), named))
        self.assertGreaterEqual(count, 18)

    def test_no_command_outside_sh_fences(self):
        for path in pages() + [os.path.join(HOWTO, "README.md")]:
            with open(path, encoding="utf-8") as f:
                for info, body, _ in blocks(f.read()):
                    if info != "sh":
                        cmds = [l for l in body if l.strip().startswith("python3 -m rungstone")]
                        self.assertEqual(cmds, [], "%s: a command in a ```%s fence is not run" %
                                         (os.path.basename(path), info))

    def test_matcher_catches_order_and_counts(self):
        out = ["a", "b", "c", "d"]
        self.assertIsNone(mismatch(["a", "[... 2 lines trimmed ...]", "d"], out))
        self.assertIsNone(mismatch(["[... 1 line trimmed ...]", "b", "[... 2 lines trimmed ...]"], out))
        self.assertIsNotNone(mismatch(["a", "[... 1 line trimmed ...]", "d"], out))
        self.assertIsNotNone(mismatch(["b", "a", "[... 2 lines trimmed ...]"], out))
        self.assertIsNotNone(mismatch(["a", "b", "c"], out))
        self.assertIsNotNone(mismatch(["  a", "b", "c", "d"], out))

    def test_plugin_commands_exist(self):
        for path in pages():
            with open(path, encoding="utf-8") as f:
                for name in PLUGIN.findall(f.read()):
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, "commands", name + ".md")),
                                    "%s names /rungstone:%s" % (os.path.basename(path), name))

    def test_page_shape(self):
        for path in pages():
            with open(path, encoding="utf-8") as f:
                text = f.read()
            first = text.splitlines()[0]
            self.assertTrue(first.startswith("# How do I ") and first.endswith("?"), path)
            pos = [text.find(s) for s in SECTIONS]
            self.assertNotIn(-1, pos, "%s lacks one of %s" % (path, SECTIONS))
            self.assertEqual(pos, sorted(pos), path)
            self.assertTrue(runs(path), path)

    def test_links_resolve(self):
        files = pages() + [os.path.join(HOWTO, "README.md")]
        for path in files:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for target in LINK.findall(text):
                if re.match(r"[a-z]+:", target):
                    continue
                file_part, _, anchor = target.partition("#")
                dest = os.path.normpath(os.path.join(os.path.dirname(path), file_part)) if file_part else path
                with self.subTest(page=os.path.basename(path), link=target):
                    self.assertTrue(os.path.exists(dest))
                    if anchor and dest.endswith(".md"):
                        self.assertIn(anchor, anchors(dest))

    def test_index_lists_every_page_and_readme_links_it(self):
        with open(os.path.join(HOWTO, "README.md"), encoding="utf-8") as f:
            index = f.read()
        for path in pages():
            with open(path, encoding="utf-8") as f:
                title = f.readline().lstrip("# ").strip()
            self.assertIn("](%s)" % os.path.basename(path), index)
            self.assertIn(title, index)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.assertIn("](docs/how-to/README.md)", f.read())

    def test_trim_markers_are_recognised(self):
        self.assertTrue(TRIM.match("[... 40 lines trimmed ...]"))
        self.assertTrue(TRIM.match("[... 1 line trimmed ...]"))
        self.assertFalse(TRIM.match("[XIC(Start_PB) ,XIC(Agitator) ]"))


def skipped(cmd):
    """Why the test skips CMD in this clone (see test_commands_run_as_written), or None."""
    argv = shlex.split(cmd)
    for i, a in enumerate(argv):
        if a == "--git" and not all(has_commit(r.split("~")[0]) for r in argv[i + 1:i + 3]):
            return "this clone does not hold the commits the page reads"
    if argv[3:4] == ["git-setup"] and git_setup_done():
        return "this clone already has the git-setup textconv filter (the page shows a clone without it)"
    return None


def run_page_command(cmd):
    """(exit code, output lines) of one page command, run as the test runs it."""
    argv = shlex.split(cmd)
    p = subprocess.run([sys.executable] + argv[1:], cwd=ROOT, capture_output=True, text=True, timeout=300)
    return p.returncode, (p.stdout + p.stderr).replace(ROOT, "<repo>").splitlines()


def _shown(line):
    """A line compared with its backticks, table-cell escapes and "(escaped)" marks left out: how the re-paste
    finds the line a page showed in output whose values are now code spans."""
    return re.sub(r"\s+", " ", line.replace("`", "").replace("\\|", "|").replace(" (escaped)", "")).strip()


def repaste_block(pasted, actual):
    """The output block for ACTUAL that shows the lines PASTED showed and trims the rest, with a trim marker for
    each run of lines not shown. The lines are matched by difflib on _shown(); a pasted line with no match is
    dropped from what is shown (its place is trimmed), and new lines next to shown ones are shown."""
    import difflib
    old = []
    for line in pasted:
        m = TRIM.match(line.strip())
        old += [None] * int(m.group(1)) if m else [line]
    keys_old = [_shown(x) if x is not None else "\x00%d" % k for k, x in enumerate(old)]
    keep = [False] * len(actual)
    sm = difflib.SequenceMatcher(None, keys_old, [_shown(x) for x in actual], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op in ("equal", "replace") and i2 - i1 == j2 - j1:
            for k in range(i2 - i1):
                keep[j1 + k] = old[i1 + k] is not None
        elif op in ("replace", "insert"):
            shown_before = i1 > 0 and old[i1 - 1] is not None
            shown_after = i2 < len(old) and old[i2] is not None
            shown_in = any(old[i] is not None for i in range(i1, i2))
            for j in range(j1, j2):
                keep[j] = shown_in or (shown_before and shown_after)
    out, run = [], 0
    for line, k in zip(actual, keep):
        if k:
            if run:
                out.append("[... %d line%s trimmed ...]" % (run, "" if run == 1 else "s"))
                run = 0
            out.append(line)
        else:
            run += 1
    if run:
        out.append("[... %d line%s trimmed ...]" % (run, "" if run == 1 else "s"))
    return out


def repaste(paths=None):
    """Re-run every command on the pages and paste its output where the page shows it (see repaste_block). The
    stated exit codes are not changed: a command whose exit code differs stops the re-paste."""
    shutil.rmtree(EXAMPLES, ignore_errors=True)
    changed = []
    try:
        for path in paths or pages():
            with open(path, encoding="utf-8") as f:
                lines = f.read().split("\n")
            i, cmd, out = 0, None, []
            while i < len(lines):
                m = FENCE.match(lines[i])
                if not m:
                    out.append(lines[i])
                    i += 1
                    continue
                fence, info = m.group(1), m.group(2)
                j = i + 1
                while j < len(lines) and lines[j].rstrip() != fence:
                    j += 1
                body = lines[i + 1:j]
                if info == "sh":
                    cmd = [l for l in body if l.strip()][0]
                elif info == "text" and cmd and not skipped(cmd):
                    code, actual = run_page_command(cmd)
                    stated = EXIT.findall("\n".join(out[-12:]))
                    if not stated or int(stated[-1]) != code:
                        raise SystemExit("%s: %s exits %d, not as the page states" % (path, cmd, code))
                    if mismatch(body, actual) is not None:
                        body = repaste_block(body, actual)
                    cmd = None
                out += [lines[i]] + body + ([lines[j]] if j < len(lines) else [])
                i = j + 1
            text = "\n".join(out)
            with open(path, encoding="utf-8") as f:
                if f.read() != text:
                    changed.append(path)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
    finally:
        shutil.rmtree(EXAMPLES, ignore_errors=True)
    return changed


if __name__ == "__main__":
    if sys.argv[1:2] == ["--repaste"]:
        # python3 tests/test_how_to.py --repaste [PAGE ...]: paste the current output into the pages
        for p in repaste([os.path.abspath(x) for x in sys.argv[2:]] or None):
            print("re-pasted", os.path.relpath(p, ROOT))
    else:
        unittest.main()
