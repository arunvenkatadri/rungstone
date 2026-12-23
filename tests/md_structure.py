"""Where Markdown can carry markup: a small reader of CommonMark and GitHub's table rule, for the sweep test.

It splits a Markdown document into the text that a CommonMark/GFM renderer reads as Markdown ("live" text) and the
text it shows literally (the content of code spans and of fenced code blocks). It follows the rules that decide
those boundaries, and where it is unsure it errs on the side of calling text live:

- Lines end at \\r\\n, \\r or \\n (CommonMark's line endings).
- A fenced code block opens at a line of 3 or more backticks or tildes (indented 0-3 spaces; a backtick fence's
  info string holds no backtick) and closes at a line of the same character, at least as long, and nothing else.
  Only fences that start a line are recognised; a fence inside a list item is read as live text (stricter).
- A table is a line followed by a delimiter row (|---|:--:|); its rows run to the first blank line. A row is split
  into cells at every | that is not preceded by a backslash (GitHub's cell scanner takes \\| as one escaped
  character), and \\| inside a cell is turned back into | before the cell is read, as GitHub does.
- Within a line or a cell, a code span is a run of N backticks, not escaped by a backslash, closed by the next run
  of exactly N backticks on the same line (a span across lines is read as live text: stricter).
- Everything else is live: headings, list markers, emphasis, links, HTML, all of it.
"""
import re
import unicodedata

LINE_END_RE = re.compile(r"\r\n|\r|\n")
FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
DELIM_RE = re.compile(r"^ {0,3}\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
PUNCT = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def spans(text):
    """(live parts, literal parts) of one line or cell by CommonMark's code span rule."""
    live, lit, buf = [], [], []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in PUNCT:
            buf.append(text[i:i + 2])
            i += 2
            continue
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            run = j - i
            k = j
            close = -1
            while k < n:
                if text[k] == "`":
                    m = k
                    while m < n and text[m] == "`":
                        m += 1
                    if m - k == run:
                        close = k
                        break
                    k = m
                else:
                    k += 1
            if close >= 0:
                live.append("".join(buf))
                buf = []
                lit.append(text[j:close])
                i = close + run
                continue
            buf.append(text[i:j])
            i = j
            continue
        buf.append(ch)
        i += 1
    live.append("".join(buf))
    return live, lit


def split_row(line):
    """A table row's cells (pipes preceded by a backslash do not split), with \\| turned back into |."""
    cells, buf = [], []
    for i, ch in enumerate(line):
        if ch == "|" and not (i > 0 and line[i - 1] == "\\"):
            cells.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    cells.append("".join(buf))
    return [c.replace("\\|", "|") for c in cells]


def regions(md):
    """[(line number, live text, literal text)] for the whole document."""
    lines = LINE_END_RE.split(md)
    out = []
    fence = None
    table = False
    for i, line in enumerate(lines):
        if fence:
            m = re.match(r"^ {0,3}(`{3,}|~{3,})\s*$", line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
                out.append((i + 1, line, ""))
            else:
                out.append((i + 1, "", line))
            continue
        m = FENCE_OPEN_RE.match(line)
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence = m.group(1)
            out.append((i + 1, line, ""))
            continue
        if not line.strip():
            table = False
            out.append((i + 1, line, ""))
            continue
        if not table and "|" in line and i + 1 < len(lines) and DELIM_RE.match(lines[i + 1]) and "-" in lines[i + 1]:
            table = True
        if table:
            live, lit = [], []
            for c in split_row(line):
                a, b = spans(c)
                live += a
                lit += b
            out.append((i + 1, "|".join(live), "\u00a7".join(lit)))
            continue
        a, b = spans(line)
        out.append((i + 1, "\u00a7".join(a), "\u00a7".join(b)))
    return out


HTML_RE = re.compile(r"<[A-Za-z/!?]")


# a link destination of only letters, digits, -._~/ and percent escapes (what mdtext.link writes): it ends at the
# closing parenthesis and holds no markup, so a name in it is not live text
SAFE_DEST_RE = re.compile(r"\]\([A-Za-z0-9\-._~/%]*\)")


def leaks(md, marker):
    """Lines where MARKER (any letter case) is in live text, or where live text opens an HTML tag or autolink."""
    bad = []
    mk = marker.lower()
    for n, live, _ in regions(md):
        live = SAFE_DEST_RE.sub("](%)", live)
        if mk in live.lower():
            bad.append((n, "export text outside a code span", live[:300]))
        elif HTML_RE.search(live):
            bad.append((n, "HTML or an angle-bracket link in live text", live[:300]))
    return bad


def unseen(ch):
    """True for a character a reader of the rendered report cannot see, by a rule of this checker's own (not
    mdtext's): Unicode category C or Z other than the space, or a name that says it is drawn as nothing."""
    if ch == " ":
        return False
    name = unicodedata.name(ch, "")
    return (unicodedata.category(ch)[0] in "CZ" or "FILLER" in name or "VARIATION SELECTOR" in name
            or "GRAPHEME JOINER" in name or name.startswith("BRAILLE PATTERN BLANK") or name.startswith("TAG "))


def hidden(md):
    """Lines that hold a character a reader cannot see, code spans and blocks included (a tab is allowed)."""
    return [(n + 1, "a character a reader cannot see: U+%04X" % ord(c), ln[:300])
            for n, ln in enumerate(LINE_END_RE.split(md)) for c in sorted(set(ln)) if c != "\t" and unseen(c)][:50]


SPAN_RE = re.compile(r"(?<![`\\])(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def plain(md):
    """MD with every code span shown as its content (one space of padding dropped, \\| in a span read as |): the
    words a reader sees, for tests that check what a report says rather than how it is marked up."""
    def span(m):
        t = m.group(2)
        if t.startswith(" ") and t.endswith(" ") and t.strip(" "):
            t = t[1:-1]
        return t.replace("\\|", "|")
    return "\n".join(SPAN_RE.sub(span, line) for line in md.split("\n"))

