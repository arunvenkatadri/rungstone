"""Unclosed comment openers and quotes are read in time that grows with the file, and give the same result.

A pattern such as \\(\\*.*?\\*\\) searches to the end of the text from every "(*" that is never closed, so a file of
unclosed openers took time that grew with the square of its size: comparing two 48 KB .st files took 35 s, and
parsing one 96 KB file did not finish in 25 s. The timed tests here build such texts in memory; each runs in a
child process with a time limit, because a search inside one re call cannot be interrupted. The limits are far
above what the linear scan needs (well under a second for each function). The other tests compare every scan with
the plain pattern it replaced, on thousands of short texts made of openers, closers, quotes and escapes.

python3 -m unittest discover -s tests -p 'test_unclosed_openers.py'
"""
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLC = os.path.join(ROOT, "skills", "rungstone-plc", "scripts")
OPS = os.path.join(ROOT, "skills", "rungstone-ops", "scripts")
sys.path.insert(0, OPS)
sys.path.insert(0, PLC)

import dependency_map  # noqa: E402
import diff_exports  # noqa: E402
import graph_model  # noqa: E402
import l5k_source  # noqa: E402
import motion_check  # noqa: E402
import parse_project  # noqa: E402
import pid_block  # noqa: E402
import st_reader  # noqa: E402
import st_to_plcopen  # noqa: E402
from _shared import ignition, linear_re, textsniff  # noqa: E402

HEAD = "FUNCTION_BLOCK FB_A\nVAR\n  a : BOOL;\nEND_VAR\n"
TAIL = "\nEND_FUNCTION_BLOCK\n"

# The patterns as they were before the linear scan (commit f553612): the reference for the results.
# /* */ is in it since code commented out with it is not read as code (test_commented_out_code.py).
OLD_COMMENT = re.compile(r"//[^\n]*|\(\*.*?\*\)|/\*.*?\*/", re.S)
OLD_SFC_COMMENT = re.compile(r"\(\*.*?\*\)|/\*.*?\*/|//[^\n]*|\{[^{}]*\}", re.S)
OLD_CODE_TOKEN = re.compile(r"(?P<comment>\(\*.*?\*\)|/\*.*?\*/|//[^\n]*)|(?P<pragma>\{[^{}]*\})"
                            r"|(?P<string>'(?:[^'$\n]|\$[^\n])*')|(?P<name>\"(?:[^\"$\n]|\$[^\n])*\")", re.S)
OLD_ST_TOKEN = re.compile(r"\(\*[\s\S]*?\*\)|//.*|'(?:\$.|[^'$])*'|\"(?:\$.|[^\"$])*\"|[A-Za-z_]\w*#[\w.:+\-#]+"
                          r"|\d+#[\w.]+|\d+(?:\.\d+)?(?:[eE][+\-]?\d+)?"
                          r"|#?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*|\[[^\]\[]*\])*|:=|<=|>=|<>|=>|\*\*|\S")
OLD_TOK_ST = re.compile(r"""
 (?P<ws>\s+)
|(?P<comment>\(\*.*?\*\)|/\*.*?\*/|//[^\n]*)
|(?P<dt>(?i:(?:LTOD|TOD|TIME_OF_DAY|LDT|DT|DATE_AND_TIME|LDATE|DATE|D)\#[0-9][0-9:._-]*))
|(?P<time>(?i:(?:LTIME|TIME|LT|T)\#[-+]?[0-9a-z_.]+))
|(?P<based>(?i:(?:[A-Z_]+\#)?(?:16\#[0-9A-F_]+|8\#[0-7_]+|2\#[01_]+)))
|(?P<typed>(?i:[A-Z_]+\#[-+]?[0-9][0-9._eE+-]*))
|(?P<enum>[A-Za-z_]\w*\#[A-Za-z_]\w*)
|(?P<num>\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][-+]?\d+)?)
|(?P<tstr>(?i:W?STRING)\#(?:'(?:[^'$]|\$.)*'|"(?:[^"$]|\$.)*"))
|(?P<str>'(?:[^'$]|\$.)*')
|(?P<qsym>\#?"[^"]+")
|(?P<addr>%[A-Za-z]{0,3}\d+(?:\.\d+)*)
|(?P<ident>\#?[A-Za-z_]\w*)
|(?P<op>:=|=>|<>|<=|>=|\*\*|\.\.|[()\[\],;:.+\-*/=<>&^])
""", re.X | re.S)
OLD_TOK_LOGIX = re.compile(r"""
 (?P<ws>\s+)
|(?P<comment>\(\*.*?\*\)|/\*.*?\*/|//[^\n]*)
|(?P<slc>(?:ST|MG|PD|[IOSBTCRNFLAD])\d{0,3}:\d+(?:\.\d+)?(?:/\d+)?(?:[./](?:ACC|PRE|DN|EN|TT|CU|CD|OV|UN|LEN|POS))?)
|(?P<based>(?:16\#[0-9A-Fa-f_]+|8\#[0-7_]+|2\#[01_]+))
|(?P<num>\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][-+]?\d+)?)
|(?P<str>'(?:[^'$]|\$.)*')
|(?P<ident>\\?[A-Za-z_]\w*(?::\d+)?(?::[IOCS])?)
|(?P<op>:=|<>|<=|>=|\*\*|[()\[\],;:.+\-*/=<>&])
""", re.X | re.S)


def blank(s):
    return re.sub(r"[^\n]", " ", s)


def old_mask_code(text, names):
    def one(m):
        if m.lastgroup == "name":
            return '"' + blank(m.group(0)[1:-1]) + '"' if names else m.group(0)
        if m.lastgroup == "string":
            return "'" + blank(m.group(0)[1:-1]) + "'"
        return blank(m.group(0))
    return OLD_CODE_TOKEN.sub(one, text)


def old_strip_comments(text, end, pragmas):
    def one(m):
        if m.lastgroup in ("string", "name") or (m.lastgroup == "pragma" and not pragmas) \
                or (end is not None and m.start() >= end):
            return m.group(0)
        return " "
    return OLD_CODE_TOKEN.sub(one, text)


def old_tokenize(text, logix):
    """(kind, value, line) of each token, "bad" for a character no token starts with."""
    rx, out, pos, line = (OLD_TOK_LOGIX if logix else OLD_TOK_ST), [], 0, 0
    while pos < len(text):
        m = rx.match(text, pos)
        if not m:
            out.append(("bad", text[pos], line))
            line += text[pos] == "\n"
            pos += 1
            continue
        kind, val = m.lastgroup, m.group(0)
        if kind not in ("ws", "comment"):
            if kind == "ident" and val.upper() in st_reader.KEYWORDS:
                kind, val = "kw", val.upper()
            elif kind == "tstr":
                kind, val = "str", "'%s'" % val[val.index("#") + 2:-1]
            out.append((kind, val, line))
        line += val.count("\n")
        pos = m.end()
    return out + [("eof", None, line)]


PLAIN_START = re.compile(r"//[^\n]*|'(?:[^'$\n]|\$[^\n])*'|\"[^\"\n]*\"|\(\*|/\*")


def plain_settle(text):
    """textsniff.settle_comments written the plain way, one character after another inside a comment."""
    chars, pos = list(text), 0
    while True:
        m = PLAIN_START.search(text, pos)
        if not m:
            return "".join(chars)
        start, pos = m.span()
        what = m.group(0)
        if what in ("(*", "/*"):
            opens, closes = ("(*", "*)") if what == "(*" else ("/*", "*/")
            depth, nested = 1, False
            while depth:
                if pos >= len(text):
                    return "".join(chars)
                two = text[pos:pos + 2]
                if two == opens:
                    depth, nested = depth + 1, True
                elif two == closes:
                    depth -= 1
                pos += 2 if two in (opens, closes) else 1
            if not nested and ("/*" if what == "(*" else "(*") not in text[start + 2:pos]:
                continue
            inside = range(start, pos)
        elif what[0] == '"' or not ("(*" in what or "/*" in what):
            continue
        else:
            inside = range(start + 1, pos - 1) if what[0] == "'" else range(start, pos)
        for i in inside:
            if chars[i] != "\n":
                chars[i] = " "


def old_motion_strip(text):
    text = plain_settle(text)
    text = re.sub(r"\(\*.*?\*\)", lambda m: blank(m.group(0)), text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", lambda m: blank(m.group(0)), text, flags=re.S)
    text = re.sub(r"//[^\n]*", lambda m: " " * len(m.group(0)), text)
    return re.sub(r"'(?:[^'$]|\$.)*'", lambda m: "''" + " " * (len(m.group(0)) - 2), text)


def old_strip_st(text, siemens):
    def empty(m):
        return m.group(0)[0] * 2 + " " * (len(m.group(0)) - 2)
    text = re.sub(r"\(\*.*?\*\)", lambda m: blank(m.group(0)), plain_settle(text), flags=re.S)
    text = re.sub(r"/\*.*?\*/", lambda m: blank(m.group(0)), text, flags=re.S)
    text = re.sub(r"//[^\n]*", lambda m: blank(m.group(0)), text)
    text = re.sub(r"'(?:[^'$]|\$.)*'", empty, text)
    return text if siemens else re.sub(r'"(?:[^"$]|\$.)*"', empty, text)


def old_pid_strip(text):
    text = re.sub(r"(?s)\(\*.*?\*\)", " ", text)
    text = re.sub(r"(?s)/\*.*?\*/", " ", text)
    return re.sub(r"//[^\n]*", " ", text)


def old_split_comment(line):
    m = re.search(r"\(\*(.*?)\*\)\s*$", line)
    return (line[:m.start()].rstrip(), m.group(1).strip()) if m else (line.rstrip(), None)


def old_header(header):
    return re.sub(r"\s*(//.*|\(\*.*?\*\))\s*$", "", header)


def samples(pieces, count, longest=14, seed=1):
    """count short texts made of the pieces, the same ones on every run."""
    rnd = random.Random(seed)
    for _ in range(count):
        yield "".join(rnd.choice(pieces) for _ in range(rnd.randint(0, longest)))


PIECES = ["(*", "*)", "/*", "*/", "(", ")", "*", "/", "//", "'", "'", '"', '"', "$", "$'", '$"', "{", "}", "\n", " ",
          "a", "x1", ";", ":=", "STRING#", "wstring#", "#", "7"]


class SameResult(unittest.TestCase):
    """Each scan gives what the plain pattern gave."""

    def check(self, new, old, pieces=PIECES, count=6000):
        for text in samples(pieces, count):
            self.assertEqual(new(text), old(text), "on %r" % text)

    def test_code_lines(self):
        def old(t):
            t = OLD_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), plain_settle(t))
            return [l.strip() for l in t.splitlines() if l.strip()]
        self.check(lambda t: textsniff._code_lines([t]), old)

    def test_settle_comments(self):
        self.check(textsniff.settle_comments, plain_settle)

    def test_comment_patterns(self):
        self.check(lambda t: textsniff.COMMENT_RE.sub("", t), lambda t: OLD_COMMENT.sub("", t))
        self.check(lambda t: textsniff._ST_COMMENTS_RE.sub(" ", t), lambda t: OLD_SFC_COMMENT.sub(" ", t))

    def test_mask_code(self):
        for names in (False, True):
            self.check(lambda t: parse_project.mask_code(t, names), lambda t: old_mask_code(t, names))

    def test_strip_comments(self):
        for end, pragmas in ((None, True), (None, False), (6, True)):
            self.check(lambda t: parse_project.strip_comments(t, end, pragmas),
                       lambda t: old_strip_comments(t, end, pragmas))

    def test_tokenize(self):
        for logix in (False, True):
            self.check(lambda t: [(k.kind, k.val, k.line) for k in st_reader.tokenize(t, logix, tolerant=True)],
                       lambda t: old_tokenize(t, logix))

    def test_line_tokens(self):
        self.check(lambda t: [(m.start(), m.group(0)) for m in diff_exports.ST_TOKEN_RE.finditer(t)],
                   lambda t: [(m.start(), m.group(0)) for m in OLD_ST_TOKEN.finditer(t)])

    def test_other_strippers(self):
        self.check(motion_check.strip_comments, old_motion_strip)
        self.check(pid_block._strip_comments, old_pid_strip)
        # no typed literals here: strip_st zeroes those in a later step that is not a scan for a closer
        plain = [p for p in PIECES if "#" not in p]
        for siemens in (False, True):
            self.check(lambda t: dependency_map.strip_st(t, siemens), lambda t: old_strip_st(t, siemens), plain)

    def test_line_ends(self):
        one_line = [p for p in PIECES if p != "\n"]
        self.check(st_to_plcopen.split_comment, old_split_comment, one_line)
        self.check(lambda t: parse_project.strip_end_comment(t.strip()), lambda t: old_header(t.strip()), one_line)

    def test_unchanged_lines_opcodes(self):
        import difflib
        for n in range(6):
            for same in (True, False):
                a = ["x" if same else "x%d" % i for i in range(n)]
                self.assertEqual(diff_exports.line_opcodes(a, list(a)),
                                 difflib.SequenceMatcher(a=a, b=a, autojunk=False).get_opcodes())
        for text in samples("abc", 2000, longest=7):
            a, b = text[:len(text) // 2], text[len(text) // 2:]
            self.assertEqual(diff_exports.line_opcodes(a, b),
                             difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes())

    def test_l5k_strings(self):
        old = re.compile(r'"((?:\$.|[^"$])*)"|\'((?:\$.|[^\'$])*)\'', re.S)

        def spans(rx):
            return lambda t: [(m.start(), m.group(0)) for m in rx.finditer(t)]
        self.check(spans(l5k_source.QUOTED_RE), spans(old))
        self.assertEqual(l5k_source.unquote("\"a$Qb\" 'c$'d' \"open"), "a\"bc'd")

    def test_blocks(self):
        config = re.compile(r"^[ \t]*CONFIGURATION\b.*?^[ \t]*END_CONFIGURATION\b[^\n]*", re.I | re.M | re.S)
        resource = re.compile(r"^[ \t]*RESOURCE\s+(\w+)\b.*?^[ \t]*END_RESOURCE\b[^\n]*", re.I | re.M | re.S)
        aoi = re.compile(r"^[ \t]*ADD_ON_INSTRUCTION_DEFINITION\b.*?^[ \t]*END_ADD_ON_INSTRUCTION_DEFINITION\b",
                         re.M | re.S)
        for word, new, old in (("CONFIGURATION", parse_project.CONFIG_RE, config),
                               ("RESOURCE", parse_project.RESOURCE_RE, resource),
                               ("ADD_ON_INSTRUCTION_DEFINITION", l5k_source.AOI_BLOCK_RE, aoi)):
            pieces = [word, word, "END_" + word, "END_" + word, " ", "\n", "\n", "C", "x;"]
            self.check(lambda t: [m.group(0) for m in new.finditer(t)], lambda t: [m.group(0) for m in old.finditer(t)],
                       pieces)
            self.check(lambda t: new.sub("<>", t), lambda t: old.sub("<>", t), pieces)
        pieces = ["RESOURCE R1\n", "RESOURCE R2 ON PLC\n", "END_RESOURCE\n", "x\n"]
        self.check(lambda t: [parse_project.RESOURCE_NAME_RE.match(m.group(0)).group(1) for m in parse_project.RESOURCE_RE.finditer(t)],
                   lambda t: [m.group(1) for m in resource.finditer(t)], pieces)

    def test_var_sections(self):
        var = re.compile(r"^\s*VAR\w*\b[\s\S]*?^\s*END_VAR\b", re.I | re.M)
        glob = re.compile(r"^\s*VAR_GLOBAL\b(?:.|\n)*?^\s*END_VAR\b", re.I | re.M)
        pieces = ["VAR", "VAR_GLOBAL", "END_VAR", "\n", "\n", " ", "x", "_INPUT"]
        self.check(lambda t: bool(parse_project.VAR_SECTION_RE.search(t)), lambda t: bool(var.search(t)), pieces)
        self.check(lambda t: bool(parse_project.VAR_GLOBAL_SECTION_RE.search(t)), lambda t: bool(glob.search(t)), pieces)


class WellFormed(unittest.TestCase):
    """A text that closes what it opens is read with one compiled pattern, without the scan kept for unclosed
    openers: that scan asks for each token twice, which made large files 14 to 27 percent slower to read."""
    TEXT = ("x := 1; (* one (* two *) y := 'a$'b'; /* three */ // four\n{attribute 'q'} \"n m\" := STRING#'s';\n"
            "s : STRING := 'a;b'; w := WSTRING#\"t\";\n")

    def scanned(self, call):
        """The number of times the slower scan starts while call runs."""
        started, start = [], linear_re.Scanner.start
        linear_re.Scanner.start = lambda self: (started.append(1), start(self))
        try:
            call()
        finally:
            linear_re.Scanner.start = start
        return len(started)

    def test_first_pattern_is_enough(self):
        for name, call in (("tokenize", lambda t: st_reader.tokenize(t, tolerant=True)),
                           ("mask_code", parse_project.mask_code),
                           ("strip_comments", parse_project.strip_comments),
                           ("DeclScan", lambda t: parse_project.DeclScan().feed(t)),
                           ("strip_st", lambda t: dependency_map.strip_st(t, False)),
                           ("motion", motion_check.strip_comments),
                           ("is_sfc_text", textsniff.is_sfc_text),
                           ("line tokens", lambda t: list(diff_exports.ST_TOKEN_RE.finditer(t)))):
            with self.subTest(scan=name):
                self.assertEqual(self.scanned(lambda: call(self.TEXT * 3)), 0)
        self.assertEqual(self.scanned(lambda: st_reader.tokenize(self.TEXT + "(* open", tolerant=True)), 1)

    def test_sub_calls_once_for_each_match(self):
        for tail in ("", "(* open (* open // end"):
            seen = []
            out = parse_project.CODE_TOKEN_RE.sub(lambda m: seen.append(m.group()) or "-", "a (*1*) b (*2*) " + tail)
            self.assertEqual(seen, ["(*1*)", "(*2*)"] + (["// end"] if tail else []))
            self.assertEqual(out, "a - b - " + tail.replace("// end", "-"))


FUNCTION_LIMIT = 10      # seconds for all the openers together, start of Python included

# (name, expression on t): each reads one 200 KB text for each opener below
FUNCTIONS = [
    ("is_il_body", "textsniff.is_il_body([t])"),
    ("is_sfc_text", "textsniff.is_sfc_text(t)"),
    ("is_stl_source", "textsniff.is_stl_source('FUNCTION F\\nBEGIN\\n' + t + '\\nEND_FUNCTION\\n')"),
    ("mask_code", "parse_project.mask_code(t)"),
    ("strip_comments", "parse_project.strip_comments(t)"),
    ("strip_end_comment", "parse_project.strip_end_comment(t)"),
    ("DeclScan", "parse_project.DeclScan().feed(t)"),
    ("tokenize", "st_reader.tokenize(t, tolerant=True)"),
    ("tokenize logix", "st_reader.tokenize(t, logix=True, tolerant=True)"),
    ("line tokens", "list(diff_exports.ST_TOKEN_RE.finditer(t))"),
    ("motion strip_comments", "motion_check.strip_comments(t)"),
    ("strip_st", "dependency_map.strip_st(t, False)"),
    ("condition_reads", "graph_model.condition_reads(t)"),
    ("idents", "review_change.idents([{'text': t}])"),
    ("operand_forms", "review_change.operand_forms([{'text': t}])"),
    ("split_comment", "st_to_plcopen.split_comment(t)"),
    ("pid _strip_comments", "pid_block._strip_comments(t)"),
    ("named_query", "ignition.named_query('q', t)"),
    ("unquote", "l5k_source.unquote(t)"),
]
OPENERS = ["(*", "/* ", "'$", '"$', "STRING#'$", 'STRING#"$']
CHILD = """
import sys, time
sys.path[:0] = [%r, %r]
import dependency_map, diff_exports, graph_model, l5k_source, motion_check, parse_project, pid_block, review_change
import st_reader, st_to_plcopen
from _shared import ignition, textsniff
for opener in %r:
    t = opener * (200000 // len(opener))
    %s
"""


class LinearTime(unittest.TestCase):
    def timed(self, args, limit, what):
        try:
            p = subprocess.run([sys.executable] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=limit)
        except subprocess.TimeoutExpired:
            self.fail("%s did not finish in %d s" % (what, limit))
        self.assertEqual(p.returncode, 0, "%s: %s" % (what, p.stderr.decode("utf-8", "replace")[-800:]))
        return p.stdout.decode("utf-8")

    def test_each_scan(self):
        for name, call in FUNCTIONS:
            with self.subTest(scan=name):
                self.timed(["-c", CHILD % (PLC, OPS, OPENERS, call)], FUNCTION_LIMIT, name)

    def parse(self, text, limit):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "Open.st")
            with open(p, "w") as f:
                f.write(text)
            return json.loads(self.timed([os.path.join(PLC, "parse_project.py"), p], limit, "parse"))

    @staticmethod
    def shape(out):
        """What was read, apart from the text of the body."""
        pr = out["projects"][0]
        # an unclosed comment is listed with its lines, which the size of the text sets
        listed = [(n["item"], re.sub(r"\d+", "N", n["reason"])) for n in pr.get("not_read") or []]
        listed = [(re.sub(r"\d+-\d+", "N", i), why) for i, why in listed]
        return ([(r["name"], r["kind"], r["language"], r["interface"]) for r in pr["routines"]], listed,
                pr.get("warnings"), out["coverage"])

    def test_parse_96_kb(self):
        for opener in ("(*", "(* x\n", "/* ", "'$"):
            with self.subTest(opener=opener):
                body = opener * (96000 // len(opener))
                got = self.parse(HEAD + body + TAIL, 20)
                small = self.parse(HEAD + opener * 40 + TAIL, 20)
                self.assertEqual(self.shape(got), self.shape(small))

    def test_compare_48_kb(self):
        with tempfile.TemporaryDirectory() as d:
            for opener in ("(*", "(* x\n", "'$"):
                with self.subTest(opener=opener):
                    paths = []
                    for name, typ in (("old", "BOOL"), ("new", "INT")):
                        paths.append(os.path.join(d, name + ".st"))
                        with open(paths[-1], "w") as f:
                            f.write(HEAD.replace("BOOL", typ) + opener * (48000 // len(opener)) + TAIL)
                    self.timed([os.path.join(PLC, "diff_exports.py")] + paths + ["-o", os.path.join(d, "o.json")], 10,
                               "compare")


if __name__ == "__main__":
    unittest.main()
