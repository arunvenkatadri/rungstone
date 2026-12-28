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


class Span(object):
    """One span: opener, and rest = the pattern of everything after it, closer included. body is the pattern of the
    text without its closer when a span cannot run to the end of the text (a string that ends with its line);
    leave it out for a span that can. Only the span may match where its opener does, unless the span fails."""

    def __init__(self, opener, rest, body=None):
        self.opener, self.rest, self.body = opener, rest, body


PAREN_COMMENT = Span(r"\(\*", r"(?s:.*?)\*\)")
SLASH_COMMENT = Span(r"/\*", r"(?s:.*?)\*/")
# strings with $ escapes ($' is a quote inside the string)
SINGLE_QUOTED = Span("'", r"(?:[^'$]|\$(?s:.))*'")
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

    match, search, finditer and sub work as those of re and give ordinary match objects. Each span is a group of
    its own, called _name, so give the pattern's other groups names instead of counting them."""

    def __init__(self, pattern, flags=0, **spans):
        self.pattern, self.flags, self.spans = pattern, flags, spans
        names = sorted(spans)
        self.openers = re.compile("|".join("(?P<%s>%s)" % (n, spans[n].opener) for n in names), flags)
        # last alternative: an opener whose span failed and where nothing else matches; a search stops there, so
        # that one search never reads on from two openers of the same span
        self.lone = "|(?P<_lone>%s)" % "|".join(spans[n].opener for n in names)
        self.bodies = dict((n, re.compile(spans[n].opener + spans[n].body, flags)) for n in names if spans[n].body)
        self.compiled = {}

    def without(self, names):
        """The compiled pattern in which the spans named never match."""
        key = frozenset(names)
        if key not in self.compiled:
            p = self.pattern
            for n, s in self.spans.items():
                p = p.replace("<<%s>>" % n, "(?P<_%s>%s)" % (n, "(?!)" if n in key else s.opener + s.rest))
            self.compiled[key] = re.compile("(?:%s)%s" % (p, self.lone), self.flags)
        return self.compiled[key]

    def scanner(self, text):
        return Scanner(self, text)

    def match(self, text):
        return Scanner(self, text).match(0)

    def search(self, text):
        return Scanner(self, text).search(0)

    def finditer(self, text):
        sc, pos = Scanner(self, text), 0
        while True:
            m = sc.search(pos)
            if m is None:
                return
            yield m
            pos = m.end()

    def sub(self, repl, text):
        """repl: a plain text (no backslash references), or a function of the match."""
        out, pos = [], 0
        for m in self.finditer(text):
            out.append(text[pos:m.start()])
            out.append(repl(m) if callable(repl) else repl)
            pos = m.end()
        out.append(text[pos:])
        return "".join(out)


class Scanner(object):
    """The scan of one text. Ask for positions in rising order: what is known about unclosed openers is kept."""

    def __init__(self, regex, text):
        self.regex, self.text = regex, text
        self.dead = {}      # span name -> the span fails at each of its openers before this offset
        self.rx = regex.without(())

    def match(self, pos):
        return self.at(pos, self.rx.match(self.text, pos))

    def search(self, pos):
        while True:
            m = self.rx.search(self.text, pos)
            if m is None:
                return None
            pos = m.start()
            m = self.at(pos, m)
            if m is not None:
                return m
            pos += 1

    def at(self, pos, m):
        """The match the whole pattern has at pos, given m, the one self.rx has there (or None)."""
        o = self.regex.openers.match(self.text, pos)
        if o is None:
            return m
        name = o.lastgroup
        if name in self.dead and pos >= self.dead[name]:
            del self.dead[name]
            self.rx = self.regex.without(self.dead)
            m = self.rx.match(self.text, pos)
        if name not in self.dead and (m is None or m.group("_" + name) is None):
            body = self.regex.bodies.get(name)
            self.dead[name] = body.match(self.text, pos).end() if body else len(self.text)
            self.rx = self.regex.without(self.dead)
        return None if m is None or m.lastgroup == "_lone" else m
