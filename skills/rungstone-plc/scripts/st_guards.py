"""
st_guards.py - what each write of a structured text body depends on, and which conditions a change took away.

A guard can go without a change to the line it guards: its IF and END_IF are deleted or commented out, the write is
moved out of the block, or IF NOT Guard THEN RETURN; END_IF; before it goes. So the two versions of a whole body are
compared: for every write (and call) the names in the conditions around it, in the conditions of an early RETURN before
it, and in the statement itself. diff_exports.py puts the result in the routine's entry, review_change.py asks.

Here names are compared, not logic. Whether the condition itself changed, with the same names or with more, is found by
st_conditions.py from the way to each write that is kept on the walk.
"""
import re
from collections import Counter

import plc_text
import st_conditions

NAME = plc_text.ST_NAME + r"(?:\.(?:\d+|%[XBWD]\d+)\b)?"   # with one bit or byte of it: wStatus.0, #w.%X3
TOKEN_RE = re.compile(st_conditions.TEXT + r"|\{[^{}]*\}|\d[\w#.]*|[A-Za-z_]+#[-+]?[\w.\-]+(?::\d[\w.\-]*)*|%s|\[:=\]|:=|=>|[<>=+\-*/:]=|<>|\S" % NAME)
NAME_RE = re.compile(NAME + r"\Z")
WORDS = frozenset("""IF THEN ELSE ELSIF END_IF AND OR XOR NOT MOD CASE OF END_CASE FOR TO BY DO END_FOR WHILE END_WHILE
    REPEAT UNTIL END_REPEAT RETURN EXIT CONTINUE TRUE FALSE AND_THEN OR_ELSE THIS SUPER BEGIN GOTO JMP""".split())
INDEX_RE = re.compile(r"\[[^\]]*\]")
OPENS = {"IF": "THEN", "CASE": "OF", "FOR": "DO", "WHILE": "DO", "REPEAT": None}
ASSIGNS = (":=", "[:=]", "+=", "-=", "*=", "/=")
SPACE_RE = re.compile(r"\s*([\[\],.+\-*/])\s*")
REGION_RE = re.compile(r"^\s*(END_)?REGION\b.*$", re.I)
NONE = frozenset()


def plain(name):
    """A name as the questions show it: without SCL's # and quotes, and without spaces around an index."""
    name = name.replace("#", "").replace('"', "")
    return SPACE_RE.sub(r"\1", name) if "[" in name else name


class Write(object):
    """One write or call: its target, its text, the names it depends on (guards: around it; own: in it), its line."""
    __slots__ = ("target", "call", "text", "guards", "own", "line", "always", "path", "loops", "again", "toks", "bare")

    def __init__(self, target, call, text, guards, own, line):
        self.target, self.call, self.text = target, call, text
        self.guards, self.own, self.line = guards, own, line
        self.always = False     # S= and R=: what follows is a condition whatever it looks like


def names_of(toks):
    """The names a run of tokens reads: no keyword, no called function, no parameter name of a call."""
    out = set()
    for i, (t, _) in enumerate(toks):
        if t.upper() in WORDS or not NAME_RE.match(t) or "#" in t[1:] and "." not in t:
            continue
        after = toks[i + 1][0] if i + 1 < len(toks) else ""
        if after not in ("(", ":=", "=>"):
            out.add(plain(INDEX_RE.sub("", t)))
    return frozenset(out)


def label_end(toks, i):
    """Where the : of a CASE label that starts at token i is; None when no label starts there."""
    for j in range(i, len(toks)):
        t = toks[j][0]
        if t == ":":
            return j if j > i else None
        if t == ";" or t in ASSIGNS or t in "()" or t.upper() in WORDS and t.upper() not in ("TRUE", "FALSE"):
            return None
    return None


def writes_of(items, scl=False, way=None):
    """[Write] of a body given as (line number, text, ...) items. way: a st_conditions.Way that follows the walk."""
    way = way or st_conditions.Way(st_conditions.Steps())
    toks = []
    for x, code in zip(items, plc_text.st_code_lines([x[1] for x in items], scl, strings=True)):
        if not REGION_RE.match(code):
            toks += [(m.group(0), x[0]) for m in TOKEN_RE.finditer(code)]
    out, stack, early, i, n = [], [], NONE, 0, len(toks)
    ends = {"END_IF": "IF", "END_CASE": "CASE", "END_FOR": "FOR", "END_WHILE": "WHILE", "END_REPEAT": "REPEAT"}

    def until(j, words):
        while j < n and toks[j][0].upper() not in words:
            j += 1
        return j

    def nothing():
        """A branch ends in which no write, call or jump was read."""
        if stack and way.is_empty():
            way.nothing(Write("", None, "", stack[-1][1].union(early), NONE, line))
    pragmas = [k for k, (t, _) in enumerate(toks) if t[0] == "{" and t[-1] == "}"][::-1]
    while i < n or pragmas:
        while pragmas and pragmas[-1] < i:      # inside the statement just read
            way.pragma(*toks[pragmas.pop()])
        if i >= n:
            break
        w, line = toks[i][0].upper(), toks[i][1]
        around = stack[-1][1] if stack else NONE
        if w in OPENS:
            j = until(i + 1, (OPENS[w], ";")) if OPENS[w] else i
            cond = names_of(toks[i + 1:j]) if w != "FOR" and OPENS[w] else NONE
            stack.append((w, around.union(cond)))
            way.open(w, [t for t, _ in toks[i + 1:j]] if OPENS[w] else [], line)
            i = j + 1
        elif w == "ELSIF":
            j = until(i + 1, ("THEN", ";"))
            if stack and stack[-1][0] == "IF":
                nothing()
                stack[-1] = ("IF", around.union(names_of(toks[i + 1:j])))
                way.elsif([t for t, _ in toks[i + 1:j]], line)
            i = j + 1
        elif w == "ELSE":
            nothing()
            way.other(line)
            i += 1
        elif w in ends:
            # an end whose start is commented out closes nothing
            if any(k == ends[w] for k, _ in stack):
                while True:
                    nothing()
                    way.close()
                    if stack.pop()[0] == ends[w]:
                        break
            i += 1
        elif w == "RETURN":
            early = early.union(around)
            way.jump(w, "", line)
            i += 1
        elif w in ("EXIT", "CONTINUE"):
            way.jump(w, "", line)
            i += 1
        elif w in ("JMP", "GOTO") and i + 1 < n and NAME_RE.match(toks[i + 1][0]):
            way.jump(w, toks[i + 1][0], line)
            i += 2
        elif w == "UNTIL":
            j = until(i, (";", "END_REPEAT"))
            way.until([t for t, _ in toks[i + 1:j]], line)
            i = until(i, (";",)) + 1
        elif pragmas and pragmas[-1] == i:
            pragmas.pop()
            way.pragma(toks[i][0], line, [Write("", None, "", NONE, NONE, line) for _ in "ab"])
            i += 1
        elif stack and stack[-1][0] == "CASE" and label_end(toks, i):
            j = label_end(toks, i)
            way.label([t for t, _ in toks[i:j]], line)
            i = j + 1
        elif w in WORDS or w == ";" or not NAME_RE.match(toks[i][0]):
            i += 1
        else:
            start = i
            while i + 1 < n and toks[i + 1][0] in ("^", "]"):     # p^ := x, a[b[1]] := x
                i += 1
            after = toks[i + 1][0] if i + 1 < n else ""
            if after == "(" or after in ASSIGNS or after.upper() in ("S", "R", "REF") and i + 2 < n and toks[i + 2][0] == "=":
                # a statement ends at its ; or, when that is missing, before the next block word
                j = i + 1
                while j < n and toks[j][0] != ";" and toks[j][0].upper() not in OPENS and toks[j][0].upper() not in ends:
                    j += 1
                call = after == "("
                own = names_of(toks[i + 1 if call else i + 2:j])
                out.append(Write(plain("".join(t for t, _ in toks[start:i + 1])), call,
                                 st_conditions.key(st_conditions.fine([t for t, _ in toks[start:j]])),
                                 around.union(early), own, line))
                out[-1].always = not call and after not in ASSIGNS
                way.write(out[-1], [t for t, _ in toks[i + (1 if call else 3 if out[-1].always else 2):j]])
                i = j
            else:
                if after == ":":
                    way.label([toks[i][0]], line)
                i += 1   # a jump label, text that is no statement
    return out


def compare(old_items, new_items, scl=False, changed=((), ())):
    """What the change took from the writes: {"unguarded": [{"target", "call", "names", "old_line", "new_line"}],
    "writes_gone": [{"target", "line"}], "conditions": see st_conditions.compare}; keys with nothing in them are left out.
    unguarded: a write both versions have that no longer depends on names. writes_gone: an assignment that is
    not in the new version, nor changed into another one of the same target. changed: the numbers of the old and of the new
    lines that differ: of several equal writes, one on such a line is the one that went."""
    old, new = {}, {}
    steps = st_conditions.Steps()
    ways = [st_conditions.Way(steps), st_conditions.Way(steps)]
    for side, items, way in ((old, old_items, ways[0]), (new, new_items, ways[1])):
        for w in writes_of(items, scl, way):
            side.setdefault((w.target.upper(), w.call), []).append(w)
    unguarded, gone = [], []
    for key, before in old.items():
        after = new.get(key, [])
        key_of = lambda w: (w.text, w.guards)  # noqa: E731
        same = Counter(map(key_of, before)) & Counter(map(key_of, after))
        rest = []
        for ws, lines in ((before, changed[0]), (after, changed[1])):
            left, keep, place = Counter(same), [], dict((id(w), i) for i, w in enumerate(ws))
            for w in sorted(ws, key=lambda w: w.line in lines):
                if left[key_of(w)] > 0:
                    left[key_of(w)] -= 1
                else:
                    keep.append(w)
            rest.append(sorted(keep, key=lambda w: place[id(w)]))
        a, b = rest
        # the same statement first, then what is left in order
        by_text = {}
        for w in b:
            by_text.setdefault(w.text, []).append(w)
        pairs, open_ = [], []
        for w in a:
            if by_text.get(w.text):
                pairs.append((w, by_text[w.text].pop(0)))
            else:
                open_.append(w)
        used = set(id(y) for _, y in pairs)
        free = [w for w in b if id(w) not in used]
        pairs += zip(open_, free)
        if not key[1]:
            gone += [{"target": w.target, "line": w.line} for w in open_[len(free):]]
        for x, y in pairs:
            was, now = x.guards.union(x.own), y.guards.union(y.own)
            lost = {}
            for v in was:
                lost.setdefault(v.upper(), v)
            seen = set(v.upper() for v in now)
            # a condition put into a variable of its own is still there: read through the names that are new here
            todo = [v for v in seen if v not in lost and v != key[0]]
            while todo:
                for w in new.get((todo.pop(), False), []):
                    for v in w.guards.union(w.own):
                        if v.upper() not in seen:
                            seen.add(v.upper())
                            if v.upper() not in lost and v.upper() != key[0]:
                                todo.append(v.upper())
            names = sorted(lost[v] for v in lost if v not in seen and v != key[0])
            if names:
                unguarded.append({"target": x.target, "call": x.call, "names": names, "old_line": x.line, "new_line": y.line})
    out = {}
    if unguarded:
        out["unguarded"] = sorted(unguarded, key=lambda x: (x["new_line"], x["target"]))
    if gone:
        out["writes_gone"] = sorted(gone, key=lambda x: (x["line"], x["target"]))
    for side, way in ((old, ways[0]), (new, ways[1])):
        if way.empty:
            side["", None] = way.empty
        if ways[0].hollow or ways[1].hollow:
            side["{}", None] = way.hollow
    conditions = st_conditions.compare(steps, old, new, [w.lines for w in ways], changed)
    if conditions:
        out["conditions"] = conditions
    return out
