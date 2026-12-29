"""
st_guards.py - what each write of a structured text body depends on, and which conditions a change took away.

A guard can go without a change to the line it guards: its IF and END_IF are deleted or commented out, the write is
moved out of the block, or IF NOT Guard THEN RETURN; END_IF; before it goes. So the two versions of a whole body are
compared: for every write (and call) the names in the conditions around it, in the conditions of an early RETURN before
it, and in the statement itself. diff_exports.py puts the result in the routine's entry, review_change.py asks.

Textual: names are compared, not logic. A write moved from THEN to ELSE depends on the same names.
"""
import re
from collections import Counter

import plc_text

NAME = plc_text.ST_NAME + r"(?:\.(?:\d+|%[XBWD]\d+)\b)?"   # with one bit or byte of it: wStatus.0, #w.%X3
TOKEN_RE = re.compile(r"\d[\w#.]*|[A-Za-z_]+#[-+]?[\w.:\-]+|%s|\[:=\]|:=|=>|[<>=+\-*/:]=|<>|\S" % NAME)
NAME_RE = re.compile(NAME + r"\Z")
WORDS = frozenset("""IF THEN ELSE ELSIF END_IF AND OR XOR NOT MOD CASE OF END_CASE FOR TO BY DO END_FOR WHILE END_WHILE
    REPEAT UNTIL END_REPEAT RETURN EXIT CONTINUE TRUE FALSE AND_THEN OR_ELSE THIS SUPER BEGIN GOTO JMP""".split())
INDEX_RE = re.compile(r"\[[^\]]*\]")
OPENS = {"IF": "THEN", "CASE": "OF", "FOR": "DO", "WHILE": "DO", "REPEAT": None}
ASSIGNS = (":=", "[:=]", "+=", "-=", "*=", "/=")
REGION_RE = re.compile(r"^\s*(END_)?REGION\b.*$", re.I)
NONE = frozenset()


def plain(name):
    """A name as the questions show it: without SCL's # and quotes."""
    return name.replace("#", "").replace('"', "")


class Write(object):
    """One write or call: its target, its text, the names it depends on (guards: around it; own: in it), its line."""
    __slots__ = ("target", "call", "text", "guards", "own", "line")

    def __init__(self, target, call, text, guards, own, line):
        self.target, self.call, self.text = target, call, text
        self.guards, self.own, self.line = guards, own, line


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


def writes_of(items, scl=False):
    """[Write] of a body given as (line number, text, ...) items."""
    toks = []
    for x, code in zip(items, plc_text.st_code_lines([x[1] for x in items], scl)):
        if not REGION_RE.match(code):
            toks += [(m.group(0), x[0]) for m in TOKEN_RE.finditer(code)]
    out, stack, early, i, n = [], [], NONE, 0, len(toks)
    ends = {"END_IF": "IF", "END_CASE": "CASE", "END_FOR": "FOR", "END_WHILE": "WHILE", "END_REPEAT": "REPEAT"}

    def until(j, words):
        while j < n and toks[j][0].upper() not in words:
            j += 1
        return j
    while i < n:
        w, line = toks[i][0].upper(), toks[i][1]
        around = stack[-1][1] if stack else NONE
        if w in OPENS:
            j = until(i + 1, (OPENS[w], ";")) if OPENS[w] else i
            cond = names_of(toks[i + 1:j]) if w != "FOR" and OPENS[w] else NONE
            stack.append((w, around.union(cond)))
            i = j + 1
        elif w == "ELSIF":
            j = until(i + 1, ("THEN", ";"))
            if stack and stack[-1][0] == "IF":
                stack[-1] = ("IF", around.union(names_of(toks[i + 1:j])))
            i = j + 1
        elif w in ends:
            # an end whose start is commented out closes nothing
            if any(k == ends[w] for k, _ in stack):
                while stack.pop()[0] != ends[w]:
                    pass
            i += 1
        elif w == "RETURN":
            early = early.union(around)
            i += 1
        elif w in WORDS or w == ";" or not NAME_RE.match(toks[i][0]):
            i = until(i, (";",)) + 1 if w == "UNTIL" else i + 1
        else:
            after = toks[i + 1][0] if i + 1 < n else ""
            if after == "(" or after in ASSIGNS or after.upper() in ("S", "R", "REF") and i + 2 < n and toks[i + 2][0] == "=":
                # a statement ends at its ; or, when that is missing, before the next block word
                j = i + 1
                while j < n and toks[j][0] != ";" and toks[j][0].upper() not in OPENS and toks[j][0].upper() not in ends:
                    j += 1
                call = after == "("
                own = names_of(toks[i + 1 if call else i + 2:j])
                out.append(Write(plain(toks[i][0]), call, " ".join(t for t, _ in toks[i:j]).upper(),
                                 around.union(early), own, line))
                i = j
            else:
                i += 1   # a case label, a jump label, text that is no statement
    return out


def compare(old_items, new_items, scl=False, changed=((), ())):
    """What the change took from the writes: {"unguarded": [{"target", "call", "names", "old_line", "new_line"}],
    "writes_gone": [{"target", "line"}]}; keys with nothing in them are left out.
    unguarded: a write both versions have that no longer depends on names. writes_gone: an assignment that is
    not in the new version, nor changed into another one of the same target. changed: the numbers of the old and of the new
    lines that differ: of several equal writes, one on such a line is the one that went."""
    old, new = {}, {}
    for side, items in ((old, old_items), (new, new_items)):
        for w in writes_of(items, scl):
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
    return out
