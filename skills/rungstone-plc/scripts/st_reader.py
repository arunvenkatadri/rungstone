"""
st_reader.py - the Structured Text / SCL tokeniser and statement reader.

One reader for both jobs: simulate.py runs what it reads, and parse_project.py analyses a text body as ST or
SCL only when this reader can read its statements (read_statements), so a body the reader can read is never
refused as "not ST".
"""

import functools
import re

from _shared import linear_re

REAL_TYPES = {"REAL", "LREAL"}

class NotRun(Exception):
    def __init__(self, reason, where=None):
        Exception.__init__(self, reason)
        self.reason = reason
        self.where = where


class NestedTooDeep(NotRun):
    """A statement or expression with more levels of nesting than this reader can follow."""


def nested_too_deep(parser):
    line = parser.peek().line
    return NestedTooDeep("nested too deeply for this reader to follow", line)


def parse_time_literal(s):
    body = s.split("#", 1)[1].replace("_", "").lower()
    neg = body.startswith("-")
    body = body.lstrip("+-")
    total = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)(ms|us|ns|d|h|m|s)", body):
        n = float(num)
        total += n * {"d": 86400000, "h": 3600000, "m": 60000, "s": 1000, "ms": 1, "us": 0.001, "ns": 1e-6}[unit]
    v = int(round(total))
    return -v if neg else v


def parse_number(s):
    s = s.replace("_", "")
    m = re.match(r"^(?:([A-Za-z_]+)#)?(?:(16|8|2)#([0-9A-Fa-f]+)|([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?))$", s)
    if not m:
        return None
    typ, base, digits, dec = m.groups()
    if base:
        v = int(digits, int(base))
    elif dec is not None:
        if typ and typ.upper() == "BOOL":
            return bool(int(float(dec)))
        v = float(dec) if ("." in dec or "e" in dec.lower()) else int(dec)
        if typ and typ.upper() in REAL_TYPES:
            v = float(v)
    else:
        return None
    return v

# --------------------------------------------------------------------------
# Tokenizer and parser for ST / SCL / CPT expressions
# --------------------------------------------------------------------------

KEYWORDS = {"IF", "THEN", "ELSIF", "ELSE", "END_IF", "CASE", "OF", "END_CASE", "FOR", "TO", "BY", "DO", "END_FOR",
            "WHILE", "END_WHILE", "REPEAT", "UNTIL", "END_REPEAT", "RETURN", "EXIT", "CONTINUE", "AND", "OR", "XOR",
            "NOT", "MOD", "TRUE", "FALSE", "AND_THEN", "OR_ELSE", "JMP", "GOTO", "__TRY", "__CATCH", "__FINALLY", "__ENDTRY"}

_TOK_SPANS = {"paren": linear_re.PAREN_COMMENT, "slash": linear_re.SLASH_COMMENT, "string": linear_re.SINGLE_QUOTED}

_TOK_RE_ST = linear_re.SpanRegex(r"""
 (?P<ws>\s+)
|(?P<comment><<paren>>|<<slash>>|//[^\n]*)
|(?P<dt>(?i:(?:LTOD|TOD|TIME_OF_DAY|LDT|DT|DATE_AND_TIME|LDATE|DATE|D)\#[0-9][0-9:._-]*))
|(?P<time>(?i:(?:LTIME|TIME|LT|T)\#[-+]?[0-9a-z_.]+))
|(?P<based>(?i:(?:[A-Z_]+\#)?(?:16\#[0-9A-F_]+|8\#[0-7_]+|2\#[01_]+)))
|(?P<typed>(?i:[A-Z_]+\#[-+]?[0-9][0-9._eE+-]*))
|(?P<enum>[A-Za-z_]\w*\#[A-Za-z_]\w*)
|(?P<num>\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][-+]?\d+)?)
|(?P<tstr>(?=[WwSs])(?:<<typed_single>>|<<typed_double>>))
|(?P<str><<string>>)
|(?P<qsym>\#?"[^"]+")
|(?P<addr>%[A-Za-z]{0,3}\d+(?:\.\d+)*)
|(?P<ident>\#?[A-Za-z_]\w*)
|(?P<op>:=|=>|<>|<=|>=|\*\*|\.\.|[()\[\],;:.+\-*/=<>&^])
""", re.X | re.S,
    typed_single=linear_re.Span(r"(?i:W?STRING)\#'", linear_re.SINGLE_QUOTED.rest),
    typed_double=linear_re.Span(r'(?i:W?STRING)\#"', linear_re.DOUBLE_QUOTED.rest), **_TOK_SPANS)

_TOK_RE_LOGIX = linear_re.SpanRegex(r"""
 (?P<ws>\s+)
|(?P<comment><<paren>>|<<slash>>|//[^\n]*)
|(?P<slc>(?:ST|MG|PD|[IOSBTCRNFLAD])\d{0,3}:\d+(?:\.\d+)?(?:/\d+)?(?:[./](?:ACC|PRE|DN|EN|TT|CU|CD|OV|UN|LEN|POS))?)
|(?P<based>(?:16\#[0-9A-Fa-f_]+|8\#[0-7_]+|2\#[01_]+))
|(?P<num>\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][-+]?\d+)?)
|(?P<str><<string>>)
|(?P<ident>\\?[A-Za-z_]\w*(?::\d+)?(?::[IOCS])?)
|(?P<op>:=|<>|<=|>=|\*\*|[()\[\],;:.+\-*/=<>&])
""", re.X | re.S, **_TOK_SPANS)


# what ends each block; UNTIL and the parts inside a block (ELSE, __CATCH) are the parser's
BLOCK_ENDS = {"IF": "END_IF", "CASE": "END_CASE", "FOR": "END_FOR", "WHILE": "END_WHILE", "REPEAT": "END_REPEAT",
              "__TRY": "__ENDTRY"}


# statement keywords that real code also uses as variable names (a member Exit, a variable Return)
NAME_LIKE_STATEMENTS = ("RETURN", "EXIT", "CONTINUE")


# Logix enumerated operands written as words in a motion instruction (MAM(..., Units per sec, ...))
LOGIX_WORD_OPERANDS = {"units per sec", "units per sec2", "units per sec3"}


class Tok(object):
    __slots__ = ("kind", "val", "line")

    def __init__(self, kind, val, line):
        self.kind, self.val, self.line = kind, val, line

    def __repr__(self):
        return "%s:%r" % (self.kind, self.val)


def tokenize(text, logix=False, tolerant=False):
    """Tokens of an ST/SCL (or, with logix, a Logix ST/CPT) text. A character no token starts with raises
    NotRun, or with tolerant becomes a "bad" token that no statement accepts (read_statements)."""
    rx = _TOK_RE_LOGIX if logix else _TOK_RE_ST
    match, unclosed = rx.first.match, rx.unclosed
    out = []
    pos, line = 0, 0
    n = len(text)
    while pos < n:
        m = match(text, pos)
        if not m and tolerant:
            out.append(Tok("bad", text[pos], line))
            line += text[pos] == "\n"
            pos += 1
            continue
        if not m:
            raise NotRun("cannot tokenize near %r" % text[pos:pos + 20], line)
        kind = m.lastgroup
        val = m.group(0)
        if val in unclosed:     # an opener that is never closed: a Scanner reads the rest
            scan = rx.scanner(text)
            match, unclosed = lambda _, at: scan.match(at), ()
            continue
        if kind not in ("ws", "comment"):
            if kind == "ident" and val.upper() in KEYWORDS:
                kind = "kw"
                val = val.upper()
            elif kind == "tstr":
                # a typed string literal, WSTRING#'text': the string
                kind, val = "str", "'%s'" % val[val.index("#") + 2:-1]
            out.append(Tok(kind, val, line))
        line += val.count("\n")
        pos = m.end()
    out.append(Tok("eof", None, line))
    return out


def unended_blocks(toks):
    """{position: (what, inner)} for the tokens that open a block that cannot be read whole, in order: nothing ends
    it before the block around it ends (what: "IF"), or it is a REPEAT ended with no UNTIL. inner: a block of the same
    kind inside it is ended, so the end that is missing may be that one's."""
    out, stack, last = {}, [], {}
    left = dict.fromkeys(BLOCK_ENDS.values(), 0)     # open blocks by the keyword that ends them
    for i, tk in enumerate(toks):
        if tk.kind != "kw" or (i and toks[i - 1].kind == "op" and toks[i - 1].val == "."):
            continue   # a member named like a keyword (x.For) is a name
        if tk.val in BLOCK_ENDS:
            stack.append([i, BLOCK_ENDS[tk.val], False])
            left[BLOCK_ENDS[tk.val]] += 1
        elif tk.val == "UNTIL":
            if stack:
                stack[-1][2] = True
        elif left.get(tk.val):
            while True:
                at, end, until = stack.pop()
                left[end] -= 1
                if end == tk.val:
                    break
                out[at] = (toks[at].val, last.get(end, -1) > at)
            if end == "END_REPEAT" and not until:
                out[at] = ("REPEAT with no UNTIL", False)
            last[end] = max(at, last.get(end, -1))
    out.update((at, (toks[at].val, last.get(end, -1) > at)) for at, end, _ in stack)
    return dict(sorted(out.items()))


class Parser(object):
    """Recursive-descent reader of ST/SCL statements. With recover, a statement it cannot read is counted
    (unknown, samples) and skipped to its ';' instead of stopping the read; known counts the statements read.

    A block that cannot be read is skipped only to its first ';', and the statements inside it are then read on
    their own, so with recover each statement is read once and remembered (seen): reading it again for every block
    around it doubled the time per block. A block nothing ends (unended) is not entered at all."""

    def __init__(self, toks, recover=False):
        self.t = toks
        self.n = len(toks)
        self.i = 0
        self.recover = recover
        self.known = 0
        self.unknown = 0
        self.samples = []
        self.unended = unended_blocks(toks) if recover else {}
        self.seen = {}   # position -> what reading the statement there gave (stmts)

    def peek(self, k=0):
        i = self.i + k
        return self.t[i] if i < self.n else self.t[-1]

    def next(self):
        tk = self.t[self.i]
        self.i += 1
        return tk

    def at(self, kind, val=None, k=0):
        i = self.i + k
        tk = self.t[i] if i < self.n else self.t[-1]
        return tk.kind == kind and (val is None or tk.val == val)

    def accept(self, kind, val=None):
        i = self.i
        tk = self.t[i] if i < self.n else self.t[-1]
        if tk.kind == kind and (val is None or tk.val == val):
            return self.next()
        return None

    def expect(self, kind, val=None):
        tk = self.next()
        if tk.kind != kind or (val is not None and tk.val != val):
            raise NotRun("parse error: expected %s %s, found %r" % (kind, val or "", tk.val), tk.line)
        return tk

    # ---- statements ----
    def stmts(self, stop):
        out = []
        while True:
            tk = self.peek()
            if tk.kind == "eof" or (tk.kind == "kw" and tk.val in stop):
                return out
            if "CASELABEL" in stop and self.is_case_label():
                return out
            if not self.recover:
                s = self.stmt()
            else:
                # what is counted inside a block counts only when the block itself is read; read here and not in a
                # method of its own, which would cost a call per level of nesting
                start = self.i
                if start not in self.seen:
                    outside = self.known, self.unknown, self.samples
                    self.known, self.unknown, self.samples = 0, 0, []
                    try:
                        if start in self.unended:
                            raise NotRun("%s is never ended" % tk.val, tk.line)
                        s = self.stmt()
                        self.seen[start] = (self.i, s, self.known, self.unknown, self.samples)
                    except NotRun:
                        self.seen[start] = None
                    self.known, self.unknown, self.samples = outside
                got = self.seen[start]
                if got is None:
                    self.skip_statement(start, stop)
                    continue
                self.i, s, known, unknown, samples = got
                self.known += known
                self.unknown += unknown
                self.samples = (self.samples + samples)[:3]
            if s is not None:
                out.append(s)
                self.known += 1

    def skip_statement(self, start, stop):
        """After a statement that could not be read: count it and skip to the end of it (its ';' at bracket
        depth 0, the enclosing block's end keyword, or the end of the text)."""
        self.i = start
        depth = 0
        while True:
            tk = self.peek()
            if tk.kind == "eof" or (depth == 0 and self.i > start and tk.kind == "kw" and tk.val in stop):
                break
            self.next()
            if tk.kind == "op" and tk.val in ("(", "["):
                depth += 1
            elif tk.kind == "op" and tk.val in (")", "]"):
                depth = max(0, depth - 1)
            elif depth == 0 and tk.kind == "op" and tk.val == ";":
                break
        self.unknown += 1
        if len(self.samples) < 3:
            self.samples.append(" ".join(str(x.val) for x in self.t[start:self.i])[:60])

    def is_case_label(self):
        k = 0
        seen = False
        while True:
            tk = self.peek(k)
            if tk.kind in ("num", "based", "typed", "ident", "qsym", "str", "enum") or (
                    tk.kind == "op" and tk.val in ("..", ",", "-", "+", ".")):
                seen = True
                k += 1
                continue
            return seen and tk.kind == "op" and tk.val == ":"

    def statement_word_as_name(self):
        """A variable named like a statement (Return := x;, Exit[1] := y;): RETURN, EXIT or CONTINUE followed
        by :=, '.' or '[' can only be a name, so it is read as one (the token becomes an identifier)."""
        tk, nxt = self.peek(), self.peek(1)
        if not (tk.kind == "kw" and tk.val in NAME_LIKE_STATEMENTS and nxt.kind == "op" and nxt.val in (":=", ".", "[")):
            return False
        self.t[self.i] = Tok("ident", tk.val, tk.line)
        return True

    def stmt(self):
        tk = self.peek()
        line = tk.line
        if tk.kind == "op" and tk.val == ";":
            self.next()
            return None
        if self.statement_word_as_name():
            tk = self.peek()
        if tk.kind == "kw":
            v = tk.val
            if v == "IF":
                self.next()
                arms = []
                cond = self.expr()
                self.expect("kw", "THEN")
                body = self.stmts({"ELSIF", "ELSE", "END_IF"})
                arms.append((cond, body))
                els = []
                while True:
                    if self.accept("kw", "ELSIF"):
                        c = self.expr()
                        self.expect("kw", "THEN")
                        arms.append((c, self.stmts({"ELSIF", "ELSE", "END_IF"})))
                    elif self.accept("kw", "ELSE"):
                        els = self.stmts({"END_IF"})
                    else:
                        break
                self.expect("kw", "END_IF")
                self.accept("op", ";")
                return ("if", line, arms, els)
            if v == "CASE":
                self.next()
                sel = self.expr()
                self.expect("kw", "OF")
                arms, els = [], []
                while True:
                    if self.accept("kw", "ELSE"):
                        els = self.stmts({"END_CASE"})
                        continue
                    if self.at("kw", "END_CASE"):
                        break
                    labels = []
                    while True:
                        lo = self.expr()
                        hi = None
                        if self.accept("op", ".."):
                            hi = self.expr()
                        labels.append((lo, hi))
                        if not self.accept("op", ","):
                            break
                    self.expect("op", ":")
                    arms.append((labels, self.stmts({"END_CASE", "ELSE", "CASELABEL"})))
                self.expect("kw", "END_CASE")
                self.accept("op", ";")
                return ("case", line, sel, arms, els)
            if v == "FOR":
                self.next()
                var = self.lvalue()
                self.expect("op", ":=")
                a = self.expr()
                self.expect("kw", "TO")
                b = self.expr()
                step = None
                if self.accept("kw", "BY"):
                    step = self.expr()
                self.expect("kw", "DO")
                body = self.stmts({"END_FOR"})
                self.expect("kw", "END_FOR")
                self.accept("op", ";")
                return ("for", line, var, a, b, step, body)
            if v == "WHILE":
                self.next()
                c = self.expr()
                self.expect("kw", "DO")
                body = self.stmts({"END_WHILE"})
                self.expect("kw", "END_WHILE")
                self.accept("op", ";")
                return ("while", line, c, body)
            if v == "REPEAT":
                self.next()
                body = self.stmts({"UNTIL"})
                self.expect("kw", "UNTIL")
                c = self.expr()
                self.expect("kw", "END_REPEAT")
                self.accept("op", ";")
                return ("repeat", line, body, c)
            if v in ("RETURN", "EXIT", "CONTINUE"):
                self.next()
                self.accept("op", ";")
                return (v.lower(), line)
            if v in ("JMP", "GOTO"):
                self.next()
                label = self.expect("ident").val
                self.accept("op", ";")
                return ("jmp", line, label)
            if v == "__TRY":
                # TwinCAT exception handling: __TRY ... [__CATCH(exc) ...] [__FINALLY ...] __ENDTRY
                self.next()
                body = self.stmts({"__CATCH", "__FINALLY", "__ENDTRY"})
                catch = fin = []
                if self.accept("kw", "__CATCH"):
                    if self.accept("op", "("):
                        self.expect("ident")
                        self.expect("op", ")")
                    catch = self.stmts({"__FINALLY", "__ENDTRY"})
                if self.accept("kw", "__FINALLY"):
                    fin = self.stmts({"__ENDTRY"})
                self.expect("kw", "__ENDTRY")
                self.accept("op", ";")
                return ("try", line, body, catch, fin)
            raise NotRun("unsupported statement %s" % v, line)
        if tk.kind == "ident" and self.at("op", ":", 1) and not tk.val.startswith("#"):
            # a jump label (label: statement)
            self.next()
            self.next()
            return ("label", line, tk.val)
        lv = self.lvalue()
        if self.accept("op", ":="):
            e = self.expr()
            if self.at("op", ":=") and e[0] == "var":
                # chained assignment a := b := e (SCL): both get e
                self.next()
                value = self.expr()
                self.accept("op", ";")
                return ("assign_chain", line, [lv, e], value)
            self.accept("op", ";")
            return ("assign", line, lv, e)
        if self.peek().kind == "op" and self.peek().val in ("+", "-", "*", "/") and self.at("op", "=", 1):
            # compound assignment x += e (and -=, *=, /=): x := x + e
            op = self.next().val
            self.next()
            e = self.expr()
            self.accept("op", ";")
            return ("assign", line, lv, ("bin", op, lv, e))
        if self.peek().kind == "ident" and self.peek().val.upper() in ("S", "R", "REF") and self.at("op", "=", 1):
            # set / reset assignment (S=, R=) and reference assignment (REF=)
            op = self.next().val.upper()
            self.next()
            e = self.expr()
            self.accept("op", ";")
            return ("refassign", line, lv, e) if op == "REF" else ("latch", line, op, lv, e)
        if self.at("op", "("):
            args = self.args()
            self.accept("op", ";")
            return ("call", line, lv, args)
        if self.accept("op", ";"):
            # a function block instance or an action called without parameters: name;
            return ("call", line, lv, [])
        raise NotRun("unsupported statement near %r" % self.peek().val, line)

    def lvalue(self):
        tk = self.next()
        if tk.kind not in ("ident", "qsym", "slc", "addr"):
            raise NotRun("parse error: expected a variable, found %r" % tk.val, tk.line)
        parts = [("addr" if tk.kind == "addr" else "n", tk.val)]
        if tk.kind == "ident" and self.at("op", "(") and self.peek(1).kind != "eof" and self.result_member():
            # a member of a function's result: WORD_TO_BLOCK_DB(x).DB[i]
            parts.append(("result", self.args()))
        while True:
            if self.at("op", ".") and self.peek(1).kind == "addr":
                # a bit, byte or word slice: x.%X0, x.%B1
                self.next()
                parts.append(("slice", self.next().val))
            elif self.accept("op", "^"):
                parts.append(("deref", "^"))
            elif self.at("op", ".") and self.peek(1).kind in ("ident", "qsym", "num", "kw"):
                self.next()
                parts.append(("n", self.next().val))
            elif self.at("op", "["):
                self.next()
                idx = [self.expr()]
                while self.accept("op", ","):
                    idx.append(self.expr())
                self.expect("op", "]")
                parts.append(("i", idx))
            else:
                return ("var", parts, tk.line)

    def result_member(self):
        """True when the bracketed arguments at the cursor are followed by '.' or '[' (a member of the result)."""
        depth, k = 0, 0
        while True:
            tk = self.peek(k)
            if tk.kind == "eof":
                return False
            if tk.kind == "op" and tk.val == "(":
                depth += 1
            elif tk.kind == "op" and tk.val == ")":
                depth -= 1
                if depth == 0:
                    nxt = self.peek(k + 1)
                    return nxt.kind == "op" and nxt.val in (".", "[")
            k += 1

    def enum_words(self):
        """True when the argument at the cursor is a Logix enumerated operand written as words (Units per sec,
        Units per sec2, Units per sec3) and nothing else, up to the ',' or ')' that ends it. Only those forms:
        any other run of words (prose, a typo, a DIV b) is not an operand."""
        k, words = 0, []
        while self.peek(k).kind == "ident" and not self.peek(k).val.startswith("#"):
            words.append(self.peek(k).val.lower())
            k += 1
        nxt = self.peek(k)
        return " ".join(words) in LOGIX_WORD_OPERANDS and nxt.kind == "op" and nxt.val in (",", ")")

    def args(self):
        self.expect("op", "(")
        out = []
        if self.accept("op", ")"):
            return out
        while True:
            if self.peek().kind in ("ident", "qsym") and self.peek(1).kind == "op" and self.peek(1).val in (":=", "=>"):
                name = self.next().val.strip('"')
                op = self.next().val
                if op == ":=":
                    out.append(("named", name.lstrip("#").lower(), self.expr()))
                elif self.at("op", ",") or self.at("op", ")"):
                    # an output bound to nothing (Error =>,), as in the real TwinCAT code of the PR #34 review: no write
                    out.append(("out", name.lstrip("#").lower(), None))
                else:
                    out.append(("out", name.lstrip("#").lower(), self.lvalue()))
            elif self.enum_words():
                # a Logix enumerated operand written as words (MAM(..., Units per sec, ...)): one operand
                words = []
                while self.peek().kind == "ident":
                    words.append(self.next().val)
                out.append(("pos", ("enumlit", " ".join(words))))
            else:
                out.append(("pos", self.expr()))
            if self.accept("op", ")"):
                return out
            self.expect("op", ",")

    # ---- expressions ----
    def expr(self):
        e = self.xor_()
        while self.at("kw", "OR") or self.at("kw", "OR_ELSE"):
            self.next()
            e = ("bin", "OR", e, self.xor_())
        return e

    def xor_(self):
        e = self.and_()
        while self.accept("kw", "XOR"):
            e = ("bin", "XOR", e, self.and_())
        return e

    def and_(self):
        e = self.cmp_()
        while self.at("kw", "AND") or self.at("kw", "AND_THEN") or self.at("op", "&"):
            self.next()
            e = ("bin", "AND", e, self.cmp_())
        return e

    def cmp_(self):
        e = self.rel_()
        while self.at("op", "=") or self.at("op", "<>"):
            op = self.next().val
            e = ("bin", op, e, self.rel_())
        return e

    def rel_(self):
        e = self.add_()
        while self.peek().kind == "op" and self.peek().val in ("<", ">", "<=", ">="):
            op = self.next().val
            e = ("bin", op, e, self.add_())
        return e

    def add_(self):
        e = self.mul_()
        while self.peek().kind == "op" and self.peek().val in ("+", "-"):
            op = self.next().val
            e = ("bin", op, e, self.mul_())
        return e

    def mul_(self):
        e = self.pow_()
        while (self.peek().kind == "op" and self.peek().val in ("*", "/")) or self.at("kw", "MOD") or self.at_div():
            op = self.next().val.upper()
            e = ("bin", op, e, self.pow_())
        return e

    def at_div(self):
        """SCL's integer division operator, a DIV b. After an operand, DIV can only be the operator (the IEC
        function DIV(a, b) starts an operand, and is read as a call)."""
        tk = self.peek()
        return tk.kind == "ident" and tk.val.upper() == "DIV"

    def pow_(self):
        e = self.unary()
        while self.accept("op", "**"):
            e = ("bin", "**", e, self.unary())
        return e

    def unary(self):
        if self.accept("kw", "NOT"):
            return ("not", self.unary())
        if self.accept("op", "-"):
            return ("neg", self.unary())
        if self.accept("op", "+"):
            return self.unary()
        return self.primary()

    def primary(self):
        tk = self.peek()
        if tk.kind == "op" and tk.val == "(":
            self.next()
            e = self.expr()
            self.expect("op", ")")
            return e
        if tk.kind == "kw" and tk.val in ("AND", "OR", "XOR", "MOD") and self.at("op", "(", 1):
            # the IEC functions AND(a, b), OR(...), XOR(...), MOD(...) called by name, as generated code does
            self.next()
            return ("call", tk.val, self.args(), tk.line)
        if tk.kind == "kw" and tk.val in ("TRUE", "FALSE"):
            self.next()
            return ("lit", tk.val == "TRUE")
        if tk.kind == "time":
            self.next()
            return ("lit", parse_time_literal(tk.val))
        if tk.kind in ("num", "based", "typed"):
            self.next()
            v = parse_number(tk.val)
            if v is None:
                raise NotRun("unsupported literal %s" % tk.val, tk.line)
            return ("lit", v)
        if tk.kind == "str":
            self.next()
            return ("lit", tk.val[1:-1])
        if tk.kind in ("enum", "dt"):
            # a typed enumeration value (E_State#Idle) or a date / time-of-day literal
            self.next()
            return (tk.kind + "lit", tk.val)
        if tk.kind == "kw" and tk.val in NAME_LIKE_STATEMENTS:
            # RETURN, EXIT or CONTINUE inside an expression can only be a variable of that name (x := Return;)
            self.t[self.i] = tk = Tok("ident", tk.val, tk.line)
        if tk.kind in ("ident", "qsym", "slc", "addr"):
            if tk.kind == "ident" and self.peek(1).kind == "op" and self.peek(1).val == "(":
                self.next()
                return ("call", tk.val.lstrip("#").upper(), self.args(), tk.line)
            lv = self.lvalue()
            if self.at("op", "("):
                # a method or a quoted function called in an expression: fb.Method(x), "FC_Scale"(x)
                return ("mcall", lv, self.args(), tk.line)
            return lv
        raise NotRun("parse error near %r" % tk.val, tk.line)


REGION_LINE_RE = re.compile(r"(?im)^[ \t]*(END_)?REGION\b[^\n]*$")


def blank_comments(text, unclosed=None, flat=False):
    """text with every comment and pragma (as strip_comments) replaced by spaces of the same length, line
    breaks kept: positions in the result are positions in text. unclosed, flat: as strip_comments."""
    return strip_comments(text, keep_length=True, unclosed=unclosed, flat=flat)


def nested_ends(text, two, close):
    """{position of each comment opener that is closed: where it ends}, with comments inside comments counted."""
    ends, stack = {}, []
    for m in re.finditer(re.escape(two) + "|" + re.escape(close), text):
        if m.group(0) == two:
            stack.append(m.start())
        elif stack:
            ends[stack.pop()] = m.end()
    return ends


# where text that is not plain code may start, for strip_comments: a string, a comment or a pragma
_NOT_CODE_RE = re.compile(r"['\"{]|\(\*|\(/\*|/\*|//")
_QUOTED_RE = dict((q, re.compile(r"[^$\n%s]*(?:\$[\s\S]?[^$\n%s]*)*" % (q, q))) for q in "'\"")
_COMMENT_MARK_RE = {"(*": re.compile(r"\(\*|\*\)"), "/*": re.compile(r"/\*|\*/")}


def strip_comments(text, keep_length=False, unclosed=None, flat=False):
    """text with (* *) and /* */ comments (nested, as CODESYS allows), (/* */) documentation comments, //
    line comments and {pragmas} blanked; line breaks are kept. Strings are skipped over. An unterminated
    comment runs to the end, as a compiler reads it; unclosed: a list, given where such a comment or pragma opens.
    flat: a comment that is closed only when comments do not nest, (* see (* here *), ends there."""
    ends = {}

    def blank(i, j):
        if keep_length:
            return re.sub(r"[^\n]", " ", text[i:j])
        return " " + "\n" * text.count("\n", i, j)
    out, i, n = [], 0, len(text)
    while i < n:
        m = _NOT_CODE_RE.search(text, i)
        if not m:
            out.append(text[i:])
            break
        if m.start() > i:
            out.append(text[i:m.start()])
            i = m.start()
        c, two = text[i], text[i:i + 2]
        if c in "'\"":
            j = _QUOTED_RE[c].match(text, i + 1).end()
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("(/*", i):
            # TIA Portal documentation comment (/* ... */)
            j = text.find("*/)", i + 3)
            if j < 0 and unclosed is not None:
                unclosed.append(i)
            j = n if j < 0 else j + 3
            out.append(blank(i, j))
            i = j
        elif two in ("(*", "/*"):
            close = "*)" if two == "(*" else "*/"
            depth, j = 1, i + 2
            if flat:
                if two not in ends:
                    ends[two] = nested_ends(text, two, close)
                end = ends[two].get(i)
                if end is None:   # a search that fails comes last: the comment then runs to the end
                    end = text.find(close, i + 2) + 2
                depth, j = (0, end) if end > 1 else (1, n)
            if depth and j < n:
                for m in _COMMENT_MARK_RE[two].finditer(text, j):
                    depth += 1 if m.group(0) == two else -1
                    if not depth:
                        break
                j = m.end() if not depth else n
            if depth and unclosed is not None:
                unclosed.append(i)
            out.append(blank(i, j))
            i = j
        elif two == "//":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(blank(i, j))
            i = j
        elif c == "{" and text[i + 1:i + 2] != "{":
            # a pragma; "{{" opens embedded C code (OpenPLC), which is not ST and is left for the reader to refuse
            j = text.find("}", i)
            if j < 0 and unclosed is not None:
                unclosed.append(i)
            j = n if j < 0 else j + 1
            out.append(blank(i, j))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def read_statements(text):
    """(known, unknown, samples) for an ST/SCL body read by this reader, the one simulate.py runs: known is
    the number of statements it read, unknown the number it could not read (each skipped to its ';'), samples
    the first few of those. This is the evidence parse_project.py uses to analyse a body as ST/SCL. Raises
    NestedTooDeep for a body nested too deeply to read."""
    known, unknown, samples, _ = _read_body(text)
    return known, unknown, list(samples)


@functools.lru_cache(maxsize=4096)
def _read_body(text):
    """(known, unknown, samples, unended_places) of a body, kept: a comparison asks several times for each body."""
    toks = body_tokens(text)
    lines = [tk.line for tk in toks]
    p = Parser(toks, recover=True)
    places = tuple((what, lines[i], inner) for i, (what, inner) in p.unended.items())
    try:
        p.stmts(set())
    except RecursionError:
        raise nested_too_deep(p) from None
    return p.known, p.unknown, tuple(p.samples), places


def body_tokens(text):
    """The tokens of an ST/SCL body, with what no token starts with as "bad" ones (read_statements)."""
    text = REGION_LINE_RE.sub("", strip_comments(text))
    return tokenize(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text), tolerant=True)


def unended_in(text):
    """[(keyword, line)] for the blocks of an ST/SCL body that nothing ends; the first line is 0."""
    return [(what, line) for what, line, _ in unended_places(text)]


def unended_places(text):
    """unended_in, each with whether the missing end may be that of a block inside it (unended_blocks)."""
    try:
        return list(_read_body(text)[3])
    except NestedTooDeep:
        toks = body_tokens(text)
    return [(what, toks[i].line, inner) for i, (what, inner) in unended_blocks(toks).items()]


def reads_as_st(text, max_unknown=0.1):
    """True when the reader reads an ST/SCL body: at most max_unknown of its statements unread, and a body
    with code has at least one statement read."""
    known, unknown, _ = read_statements(text)
    if known + unknown == 0:
        return True
    return known > 0 and unknown <= max_unknown * (known + unknown)


def parse_st(text, logix=False):
    # REGION / END_REGION carry free text; drop those lines
    text = REGION_LINE_RE.sub("", text)
    p = Parser(tokenize(text, logix))
    try:
        body = p.stmts(set())
    except RecursionError:
        raise nested_too_deep(p) from None
    if not p.at("eof"):
        raise NotRun("parse error near %r" % p.peek().val, p.peek().line)
    return body


def parse_expr(text, logix=True):
    p = Parser(tokenize(text, logix))
    try:
        e = p.expr()
    except RecursionError:
        raise nested_too_deep(p) from None
    if not p.at("eof"):
        raise NotRun("cannot parse expression %r" % text)
    return e
