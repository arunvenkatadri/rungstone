"""
linear_re.py - token patterns whose spans may be left unclosed, read in linear time.

A span is an opener, a body and a closer: a (* comment *), a 'string', CONFIGURATION ... END_CONFIGURATION. A plain
pattern such as \\(\\*.*?\\*\\) reads to the end of the text from every opener that is never closed, so a text of n
unclosed openers costs n * n. SpanRegex gives the same matches and reads on from an unclosed opener once: when a
span fails at one opener, every later opener of the same span before the place where that read stopped fails too
(the closer it needs is the one that was not found), so there the span is left out of the pattern.

Every function only reads the text it is given.
"""

import re

try:
    from re import _parser      # Python 3.11 and later
except ImportError:
    import sre_parse as _parser


class Span(object):
    """One span: opener, and rest = the pattern of everything after it, closer included. body is the pattern of the
    text without its closer when a span cannot run to the end of the text (a string that ends with its line);
    leave it out for a span that can. Only the span may match where its opener does, unless the span fails."""

    def __init__(self, opener, rest, body=None):
        self.opener, self.rest, self.body = opener, rest, body
        text = re.sub(r"\\(.)", r"\1", opener)
        self.text = text if re.escape(text) == opener else ""   # the opener itself, when it is one fixed text

    def first(self):
        """The span, or where it is never closed only its fixed opener (which keeps a search for it quick), or an
        empty match."""
        if self.text:
            return "%s(?:%s|)" % (self.opener, self.rest)
        return "(?:%s%s|(?=%s))" % (self.opener, self.rest, self.opener)


PAREN_COMMENT = Span(r"\(\*", r"(?s:.*?)\*\)")
SLASH_COMMENT = Span(r"/\*", r"(?s:.*?)\*/")
# strings with $ escapes ($' is a quote inside the string)
SINGLE_QUOTED = Span("'", r"(?:[^'$]|\$(?s:.))*'")
# the same on one line
SINGLE_QUOTED_LINE = Span("'", r"(?:[^'$\n]|\$[^\n])*'", body=r"(?:[^'$\n]|\$[^\n])*")
DOUBLE_QUOTED = Span('"', r'(?:[^"$]|\$(?s:.))*"')


def block_regex(words, name="", tail=""):
    """The SpanRegex of blocks written WORD name ... END_WORD, each keyword first on its line, for each of the words.
    name: the pattern after the word that every such block has. tail: a pattern of what may follow it."""
    spans = {}
    for w in words:
        end = r".*?^[^\S\n]*END_%s\b" % w
        # the end is looked for first: without one, no other way to read the tail is tried
        spans[w.lower()] = Span(r"^[^\S\n]*%s%s\b" % (w, name), ("(?=%s)%s" % (end, tail) if tail else "") + end)
    return SpanRegex("|".join("<<%s>>" % w.lower() for w in words), re.S | re.M | re.I, **spans)


def before_end(inner):
    """The text of a block up to the white space above its end keyword: to the end of its last line that is not
    blank."""
    cut = inner.find("\n", len(inner.rstrip()))
    return inner if cut < 0 else inner[:cut + 1]


def first_blank_line(text, pos):
    """The start of the first of the blank lines just above pos, where only white space stands before pos on its
    line; the start of that line when there are none."""
    i = pos
    while i and text[i - 1].isspace():
        i -= 1
    cut = text.find("\n", i, pos)
    return 0 if i == 0 else pos if cut < 0 else cut + 1


class SpanRegex(object):
    """A compiled pattern in which <<name>> stands for the span given as name=Span(...).

    match, search, finditer and sub work as those of re and give ordinary match objects. Give the pattern's groups
    names instead of counting them. A <<name>> has to be the whole of its alternative (only a look-around, \\b or the
    like may stand before it) and outside any repetition, it may be used once, and no alternative may match an empty
    text: check raises ValueError for any other pattern, because first would read an unclosed opener in it as a match.
    Every pattern check accepts gives the matches re gives. The time is linear in the text when the span is what
    matches at its opener; where another alternative or a look-around keeps a span that is closed from matching
    there, it is read again at each such opener.

    Most texts close every span they open. They are read with one compiled pattern, first, which differs from the
    plain pattern only at an opener that is never closed: there it matches one of the texts in unclosed (Span.first).
    From the first such opener on, a Scanner reads the rest. A loop over many tokens can call first.match or
    first.search itself, and go on with a Scanner when it gets a text in unclosed."""

    def __init__(self, pattern, flags=0, **spans):
        self.pattern, self.flags, self.spans = pattern, flags, spans
        self.check()
        self.first = re.compile(self.fill(lambda n, s: s.first()), flags)
        self.unclosed = frozenset(s.text for s in spans.values())
        self.openers, self.compiled = None, {}

    def check(self):
        """Raise ValueError for a pattern that first cannot read (see the class)."""
        def refuse(why):
            raise ValueError("SpanRegex cannot read the pattern %s: %s" % (self.pattern, why))
        for n, s in self.spans.items():
            if not _parser.parse(s.opener, self.flags).getwidth()[0]:
                refuse("the opener of <<%s>> can match an empty text" % n)
        marked = self.pattern
        for n in self.spans:    # a group for each place a span stands (a verbose pattern's notes may name it too)
            for k in range(marked.count("<<%s>>" % n)):
                marked = marked.replace("<<%s>>" % n, r"(?P<_%s_%d>\x00)" % (n, k), 1)
        tree = _parser.parse(marked, self.flags)
        names, met = {}, set()
        for g, i in tree.state.groupdict.items():
            n = re.sub(r"^_(\w+)_\d+$", r"\1", g)
            if n != g and n in self.spans:
                names[i] = n

        def walk(items, inside, before, after):
            """inside: what the items stand in that no span may; before, after: something is matched before them, or
            something follows them."""
            for i, (op, arg) in enumerate(items):
                op, before_it = str(op), before or items[:i].getwidth()[1] > 0
                after_it = after or i + 1 < len(items)
                if op == "SUBPATTERN" and arg[0] in names:
                    why = ("<<%s>> is inside " + inside if inside else "something follows <<%s>> in its alternative"
                           if after_it else "something is matched before <<%s>> in its alternative" if before_it else "")
                    if why:
                        refuse(why % names[arg[0]])
                    if names[arg[0]] in met:
                        refuse("<<%s>> is used more than once" % names[arg[0]])
                    met.add(names[arg[0]])
                    continue
                now = inside or ("a repetition" if "REPEAT" in op else "a look-around or a condition"
                                 if op in ("ASSERT", "ASSERT_NOT", "GROUPREF_EXISTS") else "")
                for part in parts(arg):
                    walk(part, now, before_it, after_it)

        def parts(arg):
            """The patterns inside one item of a parsed pattern."""
            if isinstance(arg, _parser.SubPattern):
                yield arg
            elif isinstance(arg, (tuple, list)):
                for x in arg:
                    for y in parts(x):
                        yield y
        walk(tree, "", False, False)
        if not tree.getwidth()[0]:
            refuse("an alternative of it can match an empty text")

    def fill(self, piece):
        """The pattern with piece(name, span) in place of each <<name>>."""
        p = self.pattern
        for n, s in self.spans.items():
            p = p.replace("<<%s>>" % n, piece(n, s))
        return p

    def without(self, names):
        """The compiled pattern in which the spans named never match, and each other span is a group called _name."""
        key = frozenset(names)
        if key not in self.compiled:
            p = self.fill(lambda n, s: "(?P<_%s>%s)" % (n, "(?!)" if n in key else s.opener + s.rest))
            # last alternative: an opener whose span failed and where nothing else matches; a search stops there, so
            # that one search never reads on from two openers of the same span
            lone = "|".join(self.spans[n].opener for n in sorted(self.spans))
            self.compiled[key] = re.compile("(?:%s)|(?P<_lone>%s)" % (p, lone), self.flags)
        return self.compiled[key]

    def prepare(self):
        """Compile what only a text with an unclosed opener needs."""
        if self.openers is None:
            self.alone = dict((n, re.compile(s.opener + s.rest, self.flags)) for n, s in self.spans.items())
            self.bodies = dict((n, re.compile(s.opener + s.body, self.flags)) for n, s in self.spans.items() if s.body)
            self.openers = re.compile("|".join("(?P<%s>%s)" % (n, self.spans[n].opener) for n in sorted(self.spans)),
                                      self.flags)

    def scanner(self, text):
        return Scanner(self, text)

    def match(self, text):
        return Scanner(self, text).match(0)

    def search(self, text):
        return Scanner(self, text).search(0)

    def finditer(self, text):
        unclosed = self.unclosed
        for m in self.first.finditer(text):
            if m.group() in unclosed:
                break
            yield m
        else:
            return
        sc, pos = Scanner(self, text), m.start()
        while True:
            m = sc.search(pos)
            if m is None:
                return
            yield m
            pos = m.end()

    def sub(self, repl, text):
        """repl: a plain text (no backslash references), or a function of the match (called once for each match)."""
        call = repl if callable(repl) else lambda m: repl
        unclosed, done = self.unclosed, []

        def one(m):
            if m.group() in unclosed:
                raise Unclosed
            r = call(m)
            done.append(r)
            return r
        try:
            return self.first.sub(one, text)
        except Unclosed:
            pass
        out, pos = [], 0
        for i, m in enumerate(self.finditer(text)):
            out.append(text[pos:m.start()])
            out.append(done[i] if i < len(done) else call(m))
            pos = m.end()
        out.append(text[pos:])
        return "".join(out)


class Unclosed(Exception):
    """An opener that is never closed was met by SpanRegex.first."""


class Scanner(object):
    """The scan of one text. Ask for positions in rising order: what is known about unclosed openers is kept."""

    def __init__(self, regex, text):
        self.regex, self.text = regex, text
        self.dead = {}      # span name -> the span fails at each of its openers before this offset
        self.rx = None      # until the first unclosed opener, regex.first is used

    def match(self, pos):
        if self.rx is None:
            m = self.regex.first.match(self.text, pos)
            if m is None or m.group() not in self.regex.unclosed:
                return m
            self.start()
        return self.at(pos, self.rx.match(self.text, pos))

    def search(self, pos):
        if self.rx is None:
            m = self.regex.first.search(self.text, pos)
            if m is None or m.group() not in self.regex.unclosed:
                return m
            pos = m.start()
            self.start()
        while True:
            m = self.rx.search(self.text, pos)
            if m is None:
                return None
            pos = m.start()
            m = self.at(pos, m)
            if m is not None:
                return m
            pos += 1

    def start(self):
        self.regex.prepare()
        self.rx = self.regex.without(())

    def at(self, pos, m):
        """The match the whole pattern has at pos, given m, the one self.rx has there (or None)."""
        o = self.regex.openers.match(self.text, pos)
        if o is None:
            return m
        name = o.lastgroup
        over = [n for n in self.dead if pos >= self.dead[n]]
        if over:
            for n in over:
                del self.dead[n]
            self.rx = self.regex.without(self.dead)
            m = self.rx.match(self.text, pos)
        if name not in self.dead and (m is None or m.group("_" + name) is None) and \
                not self.regex.alone[name].match(self.text, pos):
            # the span itself fails here, and not only the pattern (another alternative may have come first)
            body = self.regex.bodies.get(name)
            self.dead[name] = body.match(self.text, pos).end() if body else len(self.text)
            self.rx = self.regex.without(self.dead)
        return None if m is None or m.lastgroup == "_lone" else m
