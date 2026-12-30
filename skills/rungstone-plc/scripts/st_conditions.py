"""
st_conditions.py - the condition each write of a structured text body runs under, and whether a change altered it.

For every write (and call) st_guards.py finds, the way to it is kept: the IF, ELSIF, ELSE, CASE label, WHILE and FOR
around it, and the RETURN, EXIT, CONTINUE or JMP before it that skips it. The two versions of a write are compared by
what the conditions mean as text: every comparison and name is a value that is TRUE or FALSE on its own, and two
conditions are the same when they give the same result for all of them. So brackets, the order of the terms, nested
IFs for an AND, or an early RETURN for an IF around the write change nothing, and a term added, another operator, a
NOT, another branch, another number or CASE label do. A pragma that decides whether code is compiled ({IF defined (SIM)})
is a condition like an IF.

Not followed: whether two comparisons can both be true, the values of variables, and the order of the statements.
More than MAX_ATOMS different terms are compared as written.
"""
import functools
import re
from collections import Counter

MAX_ATOMS = 14
MAX_DEPTH = 100          # brackets in brackets: a deeper expression is compared as written
MAX_STEPS = 100          # of the steps that differ, the nearest to the write are kept
MAX_TOGETHER = 12        # writes of one value to one target that are weighed together
MAX_WALK = 400000        # steps walked back in one body before only the nearest are looked at
COMPARES = ("=", "<>", "<", ">", "<=", ">=")
BOOL_WORDS = frozenset(("AND", "&", "AND_THEN", "OR", "OR_ELSE", "XOR", "NOT"))
LEVELS = ((("OR", "OR_ELSE"), "|"), (("XOR",), "^"), (("AND", "&", "AND_THEN"), "&"))
TRUE, FALSE = ("1",), ("0",)
NONE = frozenset()
TEXT = r"'(?:\$.|[^'$])*'"
WORD_RE = re.compile(r"[\w\"\]]\Z")
PIECE_RE = re.compile(TEXT + r"""|\{[^{}]*\}|"[^"]*"|[A-Za-z_]+\#[-+]?[\w.\-]+(?::\d[\w.\-]*)*|\d[\w\#]*(?:\.\d\w*)?|\w+|\.\.|:=|=>|<>|<=|>=|\S""")
QUOTED_RE = re.compile(r'"([A-Za-z_]\w*)"\Z')
# how strongly an operator binds; a bracket around something that binds more strongly changes nothing
BINDS = {"OR": 0, "OR_ELSE": 0, "XOR": 0, "AND": 0, "AND_THEN": 0, "&": 0, "NOT": 0, "=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1,
         ">=": 1, "+": 2, "-": 2, "*": 3, "/": 3, "MOD": 3, "**": 4}
APART = (",", "[", "]", ":=", "..")
PRAGMA_WORDS = {"IFDEF": "IF", "IFNDEF": "IF", "ELSEIF": "ELSIF", "ENDIF": "END_IF", "UNDEF": "UNDEFINE", "DEF": "DEFINE"}


@functools.lru_cache(1 << 16)
def pieces(tok):
    """One token of st_guards.py as its smallest parts: Out[ 3 ].Q is Out [ 3 ] . Q. Without SCL's # and quotes."""
    if tok[:1] == "{" and len(tok) > 1:
        return ("{%s}" % key(sum(pragma(tok), [])),)
    out = []
    for p in PIECE_RE.findall(tok):
        m = QUOTED_RE.match(p)
        if m and m.group(1).upper() not in BINDS:
            p = m.group(1)
        if p != "#":
            out.append(p)
    return tuple(out)


def pragma(tok):
    """([its word], the parts after it) of a pragma that decides whether code is compiled. {$IFDEF X}: as {IF defined (X)}."""
    parts = [p for p in fine([tok[1:-1].strip(" \t$") or ";"]) if p != ";"] or [""]
    word, parts = parts[0].upper(), parts[1:]
    if word in ("IFDEF", "IFNDEF"):
        parts = ["NOT"] * (word == "IFNDEF") + ["defined", "("] + parts + [")"]
    return [PRAGMA_WORDS.get(word, word)], parts


def fine(toks):
    """The smallest parts of a run of tokens, so that spaces and line breaks make no difference."""
    out = []
    for t in toks:
        for p in pieces(t):
            if p == "." and out and out[-1] == ".":
                out[-1] = ".."
            elif p == "*" and out and out[-1] == "*":
                out[-1] = "**"
            else:
                out.append(p)
    return out


def upper(p):
    return p if p[:1] in ("'", "{") else p.upper()


def key(parts):
    """The parts as one text to compare by: letter case counts only in a text constant."""
    return " ".join(map(upper, parts))


def show(parts):
    """The parts as a question shows them."""
    out, before, last = [], "", ""
    for t in parts:
        sign = last in ("-", "+") and (before.upper() in BINDS or before in ("", "(") + APART)
        if last and t not in (")", ",", ";", "]", ".", "..") and last not in ("(", "[", ".", "..", "%") and not sign and not (
                t in ("(", "[") and WORD_RE.search(last) and last.upper() not in BINDS):
            out.append(" ")
        out.append(t)
        before, last = last, t
    return "".join(out)


# ---- an expression as a list in postfix form: ("a", text) for a term, "1", "0", "N" (not), "&", "|", "^" ----------

def negated(rpn):
    return FALSE if rpn == TRUE else TRUE if rpn == FALSE else rpn + ("N",)


def joined(rpns, op):
    if not rpns:
        return TRUE
    out = list(rpns[0])
    for r in rpns[1:]:
        out += r
        out.append(op)
    return tuple(out)


def split(units, words):
    out = [[]]
    for u in units:
        if u[1] is None and u[0] in words:
            out.append([])
        else:
            out[-1].append(u)
    return out


def binds(units, i, side):
    """How strongly the token at i holds the bracket on its right (side 1) or left (0). Nothing there: not at all."""
    if not 0 <= i < len(units):
        return -1
    t = units[i][0]
    if units[i][1] is not None or t not in BINDS:
        return -1 if t in APART else 9
    if t in ("-", "+") and side and (i == 0 or units[i - 1][1] is None and (units[i - 1][0] in BINDS or units[i - 1][0] in APART)):
        return 5       # a sign
    return BINDS[t]


def text_of(units):
    """Units as text, without the brackets that change nothing."""
    out = []
    for i, (t, rpn, least) in enumerate(units):
        if rpn is not None and not (least > binds(units, i - 1, 1) and least >= binds(units, i + 1, 0)):
            t = "( %s )" % t
        out.append(t)
    return " ".join(out)


def weakest(units):
    """How strongly the operator that joins the units binds; 8 for a single operand."""
    return min([BINDS[u[0]] for i, u in enumerate(units) if u[1] is None and u[0] in BINDS] +
               [-1 if u[1] is None and u[0] == "," else 8 for u in units])


def compared(units, at):
    """The term of one comparison. > and >= are written with < so that both ways round are one term."""
    op = units[at][0]
    a, b = units[:at], units[at + 1:]
    left, right = text_of(a), text_of(b)
    if op in ("=", "<>"):
        for one, other, text in ((left, b, right), (right, a, left)):
            if one in ("TRUE", "FALSE"):
                r = reduce(other)
                return r if (one == "TRUE") == (op == "=") else negated(r)
        r = TRUE if left == right else (("a", " = ".join(sorted((left, right)))),)
        return r if op == "=" else negated(r)
    if op in (">", "<="):
        left, right = right, left
    r = FALSE if left == right else (("a", "%s < %s" % (left, right)),)
    return r if op in ("<", ">") else negated(r)


def reduce(units):
    """The postfix form of units: (text, None, 0) for a token, (text inside, postfix, weakest()) for a bracket."""
    for words, op in LEVELS:
        parts = split(units, words)
        if len(parts) > 1:
            return joined([reduce(p) for p in parts], op)
    at = [i for i, u in enumerate(units) if u[1] is None and u[0] in COMPARES]
    if len(at) == 1:
        return compared(units, at[0])
    n = 0
    while n < len(units) and units[n][1] is None and units[n][0] == "NOT":
        n += 1
    rest = units[n:]
    if len(rest) == 1 and rest[0][1] is not None:
        r = rest[0][1]
    else:
        text = text_of(rest)
        r = TRUE if text == "TRUE" else FALSE if text == "FALSE" else (("a", text),)
    return negated(r) if n % 2 else r


def parse(toks):
    """The postfix form of an expression given as parts."""
    toks = [upper(t) for t in toks]
    depth = deepest = 0
    for t in toks:
        depth += (t == "(") - (t == ")")
        deepest = max(deepest, depth)
    if deepest > MAX_DEPTH or depth:
        return (("a", " ".join(toks)),)
    stack = [[]]
    for i, t in enumerate(toks):
        if t == "(":
            stack.append([])
        elif t == ")" and len(stack) > 1:
            inner = stack.pop()
            text = text_of(inner)
            last = stack[-1][-1] if stack[-1] else None
            if last and last[1] is None and WORD_RE.search(last[0]) and last[0] not in BINDS:
                stack[-1][-1] = ("%s( %s )" % (last[0], text), None, 0)     # a function and its inputs
            else:
                stack[-1].append((text, reduce(inner), weakest(inner)))
        else:
            stack[-1].append((t, None, 0))
    return reduce(stack[0])


def is_condition(toks):
    """Whether an expression is TRUE or FALSE by its look: it joins or compares something, or is a constant."""
    return any(t.upper() in BOOL_WORDS or t in COMPARES for t in toks) or \
        len(toks) == 1 and toks[0].upper() in ("TRUE", "FALSE")


def atoms(rpns):
    return set(x[1] for r in rpns for x in r if isinstance(x, tuple))


_COLUMNS = {}


def column(k, n):
    """Value k of n in a truth table, as the bits of a number."""
    if (k, n) not in _COLUMNS:
        block, width = ((1 << (1 << k)) - 1) << (1 << k), 1 << (k + 1)
        while width < 1 << n:
            block |= block << width
            width *= 2
        _COLUMNS[k, n] = block
    return _COLUMNS[k, n]


def table(rpn, names, n):
    full = (1 << (1 << n)) - 1
    st = []
    for x in rpn:
        if isinstance(x, tuple):
            st.append(column(names[x[1]], n))
        elif x == "N":
            st.append(full ^ st.pop())
        elif x in ("1", "0"):
            st.append(full if x == "1" else 0)
        else:
            b, a = st.pop(), st.pop()
            st.append(a & b if x == "&" else a | b if x == "|" else a ^ b)
    return st[-1]


def relation(old, new):
    """"same", "more" (the new one holds whenever the old one does, and in other cases), "fewer", "other", or "" when
    there are too many terms to tell."""
    names = atoms([old, new])
    if len(names) > MAX_ATOMS:
        return "same" if old == new else ""
    names = dict((a, i) for i, a in enumerate(sorted(names)))
    n = len(names)
    a, b = (table(r, names, n) for r in (old, new))
    return "same" if a == b else "more" if a & b == a else "fewer" if a & b == b else "other"


# ---- the way to a write: a chain of steps, each known by a number both versions share ------------------------------

class Steps(object):
    """The steps of both versions. A step is (kind, text, postfix form, label); a chain is the number of a pair
    (chain before, step), 0 when empty, so equal chains have equal numbers."""

    def __init__(self):
        self.ids, self.steps, self.chains, self.diffs, self.walked = {}, [], [(0, None)], {}, 0

    def step(self, kind, text, rpn, label=""):
        k = (kind, text.upper(), rpn, label.upper())
        if k not in self.ids:
            self.ids[k] = len(self.steps)
            self.steps.append((kind, text, rpn, label))
        return self.ids[k]

    def add(self, chain, step):
        k = (chain, step)
        if k not in self.ids:
            self.ids[k] = len(self.chains)
            self.chains.append(k)
        return self.ids[k]

    def of(self, chain):
        out = []
        while chain:
            chain, s = self.chains[chain]
            out.append(s)
        return out[::-1]

    def without(self, chain, label):
        steps = [s for s in self.of(chain) if self.steps[s][3].upper() != label]
        out = 0
        for s in steps:
            out = self.add(out, s)
        return out

    def diff(self, a, b):
        """(steps only in chain a, steps only in chain b)"""
        todo = []
        while (a, b) not in self.diffs and a != b and a and b and self.chains[a][1] == self.chains[b][1]:
            todo.append((a, b))
            a, b = self.chains[a][0], self.chains[b][0]
        if (a, b) not in self.diffs:
            la, lb, x, y = [], [], a, b
            # a chain has a higher number than the chains it grew from
            while x != y and (self.walked < MAX_WALK or len(la) + len(lb) < 2 * MAX_STEPS):
                self.walked += 1
                if x > y:
                    x, s = self.chains[x]
                    la.append(s)
                else:
                    y, s = self.chains[y]
                    lb.append(s)
            self.diffs[a, b] = tuple(d[-MAX_STEPS:] for d in minus(la[::-1], lb[::-1]))
        out = self.diffs[a, b]
        for k in todo:
            self.diffs[k] = out
        return out


def minus(a, b):
    both = Counter(a) & Counter(b)
    out = []
    for side in (a, b):
        left, keep = Counter(both), []
        for s in side:
            if left[s] > 0:
                left[s] -= 1
            else:
                keep.append(s)
        out.append(keep)
    return tuple(out)


class Level(object):
    """An open {IF}: the steps of the branch now read, its last condition, and how much was read when the branch began."""
    __slots__ = ("steps", "last", "count", "hollow")


class Loop(object):
    __slots__ = ("chain",)

    def __init__(self):
        self.chain = 0


class Frame(object):
    """An open IF, CASE or loop. base: the chain in front of the branch now read; now: the chain at this place."""
    __slots__ = ("kind", "base", "now", "last", "head", "chosen", "labels", "loop", "loops", "own", "count",
                 "outer", "marks", "every")

    def __init__(self, kind, now, loops, count=0, marks=NONE):
        # the {IF}s that the start of the block or branch stands in: of the block around it, of this branch, of all branches
        self.outer = self.marks = self.every = marks
        self.count = count      # how much was read when the branch began
        self.kind, self.base, self.now, self.loops = kind, now, now, loops
        self.last, self.head, self.chosen, self.labels, self.loop, self.own = None, "", "", [], None, ()


class Way(object):
    """Follows the blocks and jumps of one body, told by st_guards.writes_of."""

    def __init__(self, steps):
        self.steps, self.frames = steps, [Frame("", 0, ())]
        self.pending, self.seen = Counter(), {}   # labels jumped to and not met yet; label: writes before it
        self.lines, self.writes, self.empty, self.count = {}, [], [], 0
        self.levels, self.active, self.defined, self.hollow = [], [], {}, []      # the open {IF}s, their steps

    def _step(self, kind, text, rpn, line, label=""):
        s = self.steps.step(kind, text, rpn, label)
        self.lines.setdefault(s, []).append(line)
        return s

    def _enter(self, f, step):
        f.now, f.count = self.steps.add(f.base, step), self.count
        f.own = f.own + (step,)

    def pragma(self, tok, line, spare=()):
        """{IF}, {ELSIF}, {ELSE}, {END_IF}, {define} or {undefine}. spare: two Writes for a branch with nothing in it, left
        out for a pragma inside a statement."""
        (word,), toks = pragma(tok)
        if word in ("DEFINE", "UNDEFINE"):
            if toks:
                self.defined[toks[0].upper()] = " ".join(["{%s %s}" % (word.lower(), show(toks))] + [
                    "in " + self.steps.steps[s][1] for s in self.active[-1:]])
            return
        if word == "IF":
            level = Level()
            level.steps, level.last, level.hollow = [], None, []
            self.levels.append(level)
        elif not self.levels:
            return
        else:
            level = self.levels[-1]
            if level.count != len(self.writes):
                level.hollow = []
            elif spare:     # nothing in it: it is compared all the same, unless a later branch holds something
                w, bare = spare
                w.bare = bare
                for x in spare:
                    x.path, x.loops, x.again, x.toks = 0, (), 0, []
                for s in self.active:
                    w.path = self.steps.add(w.path, s)
                level.hollow.append(w)
                self.count += 1
            if word == "END_IF":
                self.hollow += level.hollow
                self.levels.pop()
            level.steps = level.steps[:-1] if level.last else level.steps
            if level.last:
                text, rpn = level.last
                level.steps.append(self._step("on", "ELSE of " + text, negated(rpn), line))
        level.last, level.count = None, len(self.writes)
        if word in ("IF", "ELSIF"):
            text, rpn = "{%s %s}" % (word, show(toks)), parse(toks)
            told = [self.defined[t.upper()] for t in toks if t.upper() in self.defined]
            if told:        # what it says depends on the {define} before it
                told = " after " + ", ".join(told)
                text, rpn = text + told, tuple(("a", x[1] + told.upper()) if isinstance(x, tuple) else x for x in rpn)
            level.last = (text, rpn)
            level.steps.append(self._step("on", text, rpn, line))
        self.active = [s for v in self.levels[-MAX_STEPS:] for s in v.steps[-MAX_STEPS:]][-MAX_STEPS:]

    def compiled(self, f):
        """The steps of the {IF}s around this place, and of those that only hold the start of a block around it."""
        out = list(self.active)
        for m in sorted(f.marks.difference(out)):
            text = "part of a block around it only in " + self.steps.steps[m][1]
            s = self.steps.step("part", text, (("a", text.upper()),))
            self.lines[s] = self.lines[m]
            out.append(s)
        return out

    def open(self, kind, toks, line):
        top, toks = self.frames[-1], fine(toks)
        f = Frame(kind, top.now, top.loops, self.count, top.marks.union(self.active))
        text = show(toks)
        if kind in ("FOR", "WHILE", "REPEAT"):
            f.loop = Loop()
            f.loops = top.loops + (f.loop,)
        if kind == "IF":
            f.last = ("IF " + text, parse(toks))
            self._enter(f, self._step("on", f.last[0], f.last[1], line))
        elif kind == "WHILE":
            self._enter(f, self._step("on", "WHILE " + text, parse(toks), line))
        elif kind == "FOR":
            self._enter(f, self._step("on", "FOR " + text, (("a", "FOR " + key(toks)),), line))
        elif kind == "CASE":
            f.head, f.chosen = text, key(toks)
        self.frames.append(f)

    def _not_last(self, f, line):
        """The branch before did not run."""
        if f.last:
            f.base = self.steps.add(f.base, self._step("on", "ELSE of " + f.last[0], negated(f.last[1]), line))
            f.last = None

    def elsif(self, toks, line):
        f, toks = self.frames[-1], fine(toks)
        self._not_last(f, line)
        f.last, f.own = ("ELSIF " + show(toks), parse(toks)), ()
        f.marks = f.every = f.every.union(self.active)
        self._enter(f, self._step("on", f.last[0], f.last[1], line))

    def other(self, line):
        """ELSE"""
        f = self.frames[-1]
        f.marks = f.every = f.every.union(self.active)
        if f.kind == "IF":
            self._not_last(f, line)
            f.now, f.count, f.own = f.base, self.count, (self.steps.chains[f.base][1],) if f.base else ()
        elif f.kind == "CASE":
            f.own = ()
            self._enter(f, self._step("on", "ELSE of CASE %s after %s" % (f.head, ", ".join(t for t, _ in f.labels)),
                                      joined([negated(r) for _, r in f.labels], "&"), line))

    def label(self, toks, line):
        f, toks = self.frames[-1], fine(toks)
        if f.kind == "CASE":
            parts, sel = [[]], f.chosen
            for t in toks:
                if t == ",":
                    parts.append([])
                else:
                    parts[-1].append(t)
            values = sorted(key(p) for p in parts if p)
            rpn = joined([(("a", " = ".join(sorted((sel, v)))),) for v in values], "|") if values else TRUE
            f.labels.append((show(toks), rpn))
            f.marks, f.every = f.outer.union(self.active), f.every.union(self.active)
            f.own = ()
            self._enter(f, self._step("on", "CASE %s OF %s" % (f.head, show(toks)), rpn, line))
            return
        name = show(toks).upper()
        if self.pending.pop(name, 0):
            for g in self.frames:
                g.base, g.now = self.steps.without(g.base, name), self.steps.without(g.now, name)
        self.seen[name] = len(self.writes)

    def close(self):
        self.frames.pop()

    def is_empty(self):
        return self.count == self.frames[-1].count

    def nothing(self, w):
        """A branch without a write, call or jump: its condition is compared all the same."""
        self.write(w, [])
        self.empty.append(self.writes.pop())

    def until(self, toks, line):
        f = next((g for g in reversed(self.frames) if g.kind == "REPEAT"), None)
        if f:
            toks = fine(toks)
            f.loop.chain = self.steps.add(f.loop.chain, self._step("on", "UNTIL " + show(toks), negated(parse(toks)), line))
            for s in self.active:
                if s not in f.marks:
                    f.loop.chain = self.steps.add(f.loop.chain, s)

    def jump(self, word, target, line):
        """RETURN, EXIT, CONTINUE, JMP or GOTO: what follows runs only when the way to the jump is not taken."""
        first, self.count = 0, self.count + 1
        if word in ("EXIT", "CONTINUE"):
            loops = [i for i, f in enumerate(self.frames) if f.loop]
            if not loops:
                return
            first = loops[-1]
        inside = self.frames[first + 1:] if word in ("EXIT", "CONTINUE") else self.frames[1:]
        way = [self.steps.steps[s] for f in inside[-MAX_STEPS:] for s in f.own]
        way += [self.steps.steps[s] for s in self.compiled(self.frames[-1])]
        if len(inside) > MAX_STEPS:     # the rest as one term, known by its number
            way.insert(0, ("on", "...", (("a", "@%d" % inside[-MAX_STEPS].base),), ""))
        texts = [re.sub(r"^(?:IF|ELSIF|WHILE) ", "", t) for _, t, _, _ in way]
        text = texts[0] if len(texts) == 1 else " AND ".join("(%s)" % t if " " in t else t for t in texts)
        target = show(fine([target]))
        name = (word + " " + target).strip()
        s = self._step("skip", "%s when %s" % (name, text) if text else name, negated(joined([w[2] for w in way], "&")),
                       line, target)
        if target and target.upper() in self.seen:      # back to a label: the writes in between run again
            for w in self.writes[self.seen[target.upper()]:]:
                w.again = self.steps.add(w.again, s)
            return
        for f in self.frames[first:]:
            f.now = self.steps.add(f.now, s)
        if target:
            self.pending[target.upper()] += 1
        for loop in self.frames[-1].loops if word == "RETURN" else self.frames[-1].loops[-1:] if word == "EXIT" else ():
            loop.chain = self.steps.add(loop.chain, s)

    def write(self, w, toks):
        """Keeps the way to w. toks: its expression, or the inputs of a call."""
        w.path, w.loops, w.again, w.toks = self.frames[-1].now, self.frames[-1].loops, 0, fine(toks)
        for s in self.compiled(self.frames[-1]) if self.active or self.frames[-1].marks else ():
            w.path = self.steps.add(w.path, s)
        self.writes.append(w)
        self.count += 1


# ---- two versions ------------------------------------------------------------------------------------------------

def inputs(toks):
    """{name of an input: tokens} of a call's brackets; one without a name by its place. Outputs are left out."""
    parts, depth = [[]], 0
    for t in toks[1:-1] if toks[-1:] == [")"] else toks[1:]:
        depth += (t == "(") - (t == ")")
        if t == "," and not depth:
            parts.append([])
        else:
            parts[-1].append(t)
    out = {}
    for i, p in enumerate(parts):
        if "=>" in p or not p:
            continue
        name, value = (p[0], p[2:]) if len(p) > 1 and p[1] == ":=" else ("", p)
        out[(name or "%d" % i).upper()] = (name, value)
    return out


class Compared(object):
    def __init__(self, steps, old, new):
        """old, new: {(target, is a call): [Write]} of the two versions."""
        self.steps, self.loops = steps, {}
        self.sides = [dict((key(fine([name])), ws) for (name, call), ws in side.items() if not call) for side in (old, new)]

    def own_name(self, name, side):
        """The expression of a variable written once in that version, on every scan; None otherwise."""
        ws = self.sides[side].get(name, [])
        return parse(ws[0].toks) if len(ws) == 1 and ws[0].path == 0 and ws[0].toks else None

    def relation(self, a, b):
        """relation() of two conditions; a variable only one version reads is replaced by what it is set to."""
        r = relation(a, b)
        for _ in range(3):
            if r == "same":
                break
            forms, changed = [a, b], False
            seen = [atoms([a]), atoms([b])]
            for side in (0, 1):
                put = dict((n, self.own_name(n, side)) for n in seen[side] - seen[1 - side])
                put = dict((n, v) for n, v in put.items() if v)
                if put:
                    changed = True
                    forms[side] = tuple(y for x in forms[side]
                                        for y in (put.get(x[1], (x,)) if isinstance(x, tuple) else (x,)))
            if not changed or max(map(len, forms)) > 5000:
                break
            a, b = forms
            if relation(a, b) == "same":
                r = "same"
        return r

    def path(self, x, y):
        """(steps gone, steps new, relation) of the way to a write; None when it is the same."""
        gone, new = whole = self.steps.diff(x.path, y.path)
        form = lambda ss: joined([self.steps.steps[s][2] for s in ss], "&")  # noqa: E731
        r = "same"
        if gone or new:
            r = self.relation(form(gone), form(new))
            if r == "same":
                gone, new = [], []
        ends = tuple(tuple(l.chain for l in w.loops) + (w.again,) for w in (x, y))
        if ends[0] != ends[1]:
            if ends not in self.loops:
                la, lb = minus(*(sum(map(self.steps.of, e), []) for e in ends))
                same = self.relation(form(la), form(lb)) == "same"
                self.loops[ends] = None if same else (la[-MAX_STEPS:], lb[-MAX_STEPS:])
            if self.loops[ends]:
                la, lb = self.loops[ends]
                if r == "same":      # an EXIT that is a CONTINUE now: the same for what follows it, not for the loop
                    gone, new = whole
                gone, new = (list(p) + [s for s in q if s not in p] for p, q in ((gone, la), (new, lb)))
                r = r if r != "same" else ""
        if r != "same" and any(self.steps.steps[s][0] == "part" for s in list(gone) + list(new)):
            r = ""          # whether that is more cases or fewer is not known
        return None if r == "same" else (gone, new, r)

    def own(self, x, y):
        """(old text, new text, relation) of what a write is given, or of the inputs of a call; None when the same."""
        if x.call is None:
            return None
        if not x.call:
            if not (x.always or y.always or is_condition(x.toks) or is_condition(y.toks)):
                # a value: only its text constants, and what of it is compiled
                a, b = ([t for t in w.toks if t[0] in "'{"] for w in (x, y))
                return None if a == b else ([show(x.toks)], [show(y.toks)], "")
            r = self.relation(parse(x.toks), parse(y.toks))
            return None if r == "same" else ([show(x.toks)], [show(y.toks)], r)
        a, b = inputs(x.toks), inputs(y.toks)
        old, new, rs = [], [], []
        for k in list(a) + [k for k in b if k not in a]:
            p, q = a.get(k), b.get(k)
            r = self.relation(parse(p[1]), parse(q[1])) if p and q else ""
            if r != "same":
                rs.append(r)
                for side, v in ((old, p), (new, q)):
                    if v:
                        side.append(("%s := " % v[0] if v[0] else "") + show(v[1]))
        return (old, new, "") if rs else None


    def same_together(self, before, after):
        """Whether the writes of one value to one target run in the same cases in both versions, taken together: one
        write split in two, two joined, or a copy that adds nothing."""
        every = before + after
        if not before or len(every) > MAX_TOGETHER or len(set((w.loops and tuple(l.chain for l in w.loops), w.again) for w in every)) > 1:
            return False
        ways = [Counter(self.steps.of(w.path)) for w in every]
        shared = functools.reduce(lambda a, b: a & b, ways)
        forms = [joined([self.steps.steps[s][2] for s in (w - shared).elements()], "&") for w in ways]
        n = len(before)
        return relation(joined(forms[:n], "|"), joined(forms[n:], "|")) == "same"


def compare(steps, old, new, lines, changed):
    """[{"writes": [{"target", "call", "line", "lost", "cases"}], "old", "new", "old_value", "new_value", "lines"}]:
    the writes whose condition or expression changed, together when the same change did it. old, new: the steps of the
    way that differ, as text; *_value: the expression, when that differs; cases: "more", "fewer" or "" (not known);
    lost: the names it no longer depends on; lines: the old and new lines of the steps. lines: for each version
    {step: its lines}. changed: the numbers of the lines that differ.
    A write of a target the old version wrote too, but not here, is in a group with "added": True, where "new" is the
    way to it."""
    c = Compared(steps, old, new)
    # of a step that stands in several places, the places the change touched
    lines = [dict((s, [n for n in ns if n in nums] or ns[:1]) for s, ns in side.items()) for side, nums in zip(lines, changed)]
    groups = {}
    for name, before in old.items():
        after = new.get(name, [])
        same_key = lambda w: (w.text, w.path, tuple(l.chain for l in w.loops), w.again)  # noqa: E731
        same = Counter(map(same_key, before)) & Counter(map(same_key, after))
        rest = []
        for ws, nums in ((before, changed[0]), (after, changed[1])):
            left, keep = Counter(same), set()
            for i, w in sorted(enumerate(ws), key=lambda p: p[1].line in nums):
                if left[same_key(w)] > 0:
                    left[same_key(w)] -= 1
                else:
                    keep.add(i)
            rest.append([w for i, w in enumerate(ws) if i in keep])
        by_text = {}
        for w in reversed(rest[1]):
            by_text.setdefault(w.text, []).append(w)
        pairs, open_ = [], []
        for w in rest[0]:
            if by_text.get(w.text):
                pairs.append((w, by_text[w.text].pop()))
            else:
                open_.append(w)
        used = set(id(y) for _, y in pairs)
        free = [w for w in rest[1] if id(w) not in used]
        pairs += zip(open_, free)
        if name[0] == "{}":
            pairs += [(w, w.bare) for w in open_[len(free):]] + [(w.bare, w) for w in free[len(open_):]]
            told = "\n".join(t for h in groups.values() for t in h["old"] + h["new"])     # by the writes, which came first
        more = [] if name[1] is not False else free[len(open_):]
        if more:
            told = {}
            for t in set(w.text for w in more):
                told[t] = c.same_together([w for w in before if w.text == t], [w for w in after if w.text == t])
            pairs = [(x, y) for x, y in pairs if x.text != y.text or not told.get(x.text)]
            more = [w for w in more if not told[w.text]]
        for w in more:
            way = [steps.steps[s] for s in steps.of(w.path)[-MAX_STEPS:]]
            way = [s[1] for s in way if s[0] == "on"]
            g = groups.setdefault(("added", w.path, w.loops), {"writes": [], "old": [], "new": way, "lines": [set(), set()], "added": True})
            g["lines"][1].add(w.line)
            g["writes"].append({"target": w.target, "call": False, "line": w.line, "lost": [], "cases": ""})
        for x, y in pairs:
            way = c.path(x, y)
            own = c.own(x, y) if x.text != y.text else None
            if not way and not own:
                continue
            gone, came, r = way or ((), (), "")
            text = lambda ss: list(dict.fromkeys(steps.steps[s][1] for s in ss))  # noqa: E731
            was, now = text(gone), text(came)
            # the condition itself, whichever of its branches the write stands in
            raw = tuple(frozenset(re.sub(r"^ELSE of ", "", t) for t in ts) for ts in (was, now))
            if x.call is None and (raw[0] == raw[1] or (raw, repr(own)) in groups):
                continue        # an empty branch says nothing its condition's other branches do not
            if name[0] == "{}" and any(t in told for t in was + now):
                continue
            if raw[0] == raw[1]:
                raw = (tuple(was), tuple(now))
            g = groups.setdefault((raw, repr(own)), {"writes": [], "old": was, "new": now, "lines": [set(), set()]})
            if own:
                g["old_value"], g["new_value"] = own[0], own[1]
                g["lines"][0].add(x.line)
                g["lines"][1].add(y.line)
            for i, ss in ((0, gone), (1, came)):
                g["lines"][i].update(n for s in ss for n in lines[i].get(s, ()))
            seen = set(v.upper() for v in y.guards.union(y.own))
            lost = sorted(v for v in x.guards.union(x.own) if v.upper() not in seen and v.upper() != name[0])
            cases = r if way and not own else own[2] if own and not way else ""
            g["writes"].append({"target": y.target, "call": x.call, "line": y.line, "lost": lost,
                                "cases": cases if cases in ("more", "fewer") else ""})
    for g in groups.values():
        g["writes"].sort(key=lambda w: (w["line"], w["target"]))
        g["lines"] = [sorted(x) for x in g["lines"]]
    return sorted(groups.values(), key=lambda g: (g["writes"][0]["line"], g["writes"][0]["target"]))
