"""Text from a PLC, HMI or historian export, put into Markdown so that Markdown never reads it as markup and so that
two different values are never shown as the same text.

Every report that writes Markdown inserts each value that comes from an export (a name, comment, description,
value, rung or code line, file path, or a sentence of Rungstone's that quotes any of these) through this module,
at the point where it is inserted. Headings, lists, tables, links and emphasis are written only by the reports'
own code.

code(v)        a code span whose backtick fence is one longer than the longest run of backticks in the value, with
               a space of padding where CommonMark needs it. Nothing inside a code span is markup.
cell(v)        the same for a table cell: a | inside the span is written \\| (GitHub splits table rows at a pipe
               even inside a code span, and turns \\| back into | inside the cell).
block(rows)    a fenced code block of (Rungstone's own prefix, export text) rows, with its notes after the block.
link(path)     a link destination: every character other than letters, digits and -._~/ is percent-encoded.

The escaped form (shown()) is injective: two different values never give the same text.

- A backslash is always written as two backslashes, so every other backslash in the shown text starts an escape.
- A character is written as it is only when it is visible: it is not in Unicode general category C (control,
  format, surrogate, private use, unassigned) or Z (separators; the plain space U+0020 is kept), it is not a
  Default_Ignorable_Code_Point (variation selectors, the combining grapheme joiner, Hangul fillers, tag characters
  and the other characters Unicode says to show as nothing), and it is not one of the BLANK characters (symbols
  drawn as an empty cell: the Braille blank U+2800 and the object replacement character U+FFFC). Any other
  character is written \\n, \\r, \\t (in a code span), \\xHH, \\uHHHH or \\UHHHHHHHH.
- In a code span a space at the start or end is written \\x20; in a code block, where leading spaces show, only
  trailing spaces are.
- When any of this changed the text, the words "(escaped)" follow the code span, outside it, or the note after a
  code block names the line. The marks are never inside a code span or block, so export text cannot copy them.
- A value longer than LIMIT characters is cut, and the words after the span (or the note after the block) give its
  full length and the first 12 hex digits of its SHA-256.
- None and the empty string are Rungstone's words "(none)" and "(empty)", outside any code span.

Out of scope: letters that look alike (Latin and Cyrillic, or a letter and the same letter built from a combining
mark), a combining mark on its own (it is drawn on the character before it), runs of spaces inside a value, and a
tab against spaces inside a code block (a tab is kept there: code is indented with tabs, and the comparisons fold
runs of spaces and tabs). How these look depends on the viewer.
"""
import hashlib
import re
import unicodedata

LIMIT = 2000
ESCAPED = " (escaped)"
TICKS_RE = re.compile(r"`+")

# Default_Ignorable_Code_Point (Unicode DerivedCoreProperties.txt, 15.1)
DEFAULT_IGNORABLE = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
                     (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164),
                     (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3),
                     (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))
# graphic characters drawn as an empty cell: the Braille blank, and the object replacement character (a
# placeholder for an embedded object, drawn as a blank advance by common fonts)
BLANK = frozenset("\u2800\ufffc")


def visible(ch):
    """True when CH is written as it is (see the module's rule); the plain space counts as visible here."""
    if ch == " ":
        return True
    if unicodedata.category(ch)[0] in "CZ" or ch in BLANK:
        return False
    o = ord(ch)
    return not any(a <= o <= b for a, b in DEFAULT_IGNORABLE)


def _escape(ch):
    if ch == "\\":
        return "\\\\"
    if ch in "\n\r\t":
        return {"\n": "\\n", "\r": "\\r", "\t": "\\t"}[ch]
    o = ord(ch)
    if o < 0x100:
        return "\\x%02x" % o
    if o < 0x10000:
        return "\\u%04x" % o
    return "\\U%08x" % o


def shown(v, block=False):
    """(text, escaped): V in its escaped form (see the module's rule), and whether that differs from V. BLOCK=True is
    the form for a line of a code block: tabs and leading spaces are kept."""
    s = v if isinstance(v, str) else str(v)
    out = []
    for ch in s:
        if ch == "\\" or not (visible(ch) or (block and ch == "\t")):
            out.append(_escape(ch))
        else:
            out.append(ch)
    trail = len(s) - len(s.rstrip(" "))
    lead = 0 if block or trail == len(s) else len(s) - len(s.lstrip(" "))
    body = out[lead:len(out) - trail]
    text = "\\x20" * lead + "".join(body) + "\\x20" * trail
    return text, text != s


def _cut(s, limit):
    """(S cut to LIMIT characters, words that say so or "")."""
    if limit is None or len(s) <= limit:
        return s, ""
    digest = hashlib.sha256(s.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return s[:limit], "cut: first %d of %d characters shown; SHA-256 %s" % (limit, len(s), digest)


def _span(s, table):
    if table:
        s = s.replace("|", "\\|")
    run = max([len(x) for x in TICKS_RE.findall(s)] or [0])
    tick = "`" * (run + 1)
    pad = " " if s[0] == "`" or s[-1] == "`" or (s[0] == " " and s[-1] == " ") else ""
    return tick + pad + s + pad + tick


def code(v, limit=LIMIT, table=False):
    """V as an inline code span, with the words "(escaped)" or a cut note after it when they apply."""
    if v is None:
        return "(none)"
    s = v if isinstance(v, str) else str(v)
    if s == "":
        return "(empty)"
    s, cut = _cut(s, limit)
    s, esc = shown(s)
    return _span(s, table) + (ESCAPED if esc else "") + (" (%s)" % cut if cut else "")


def cell(v, limit=LIMIT):
    """V as a code span for a table cell."""
    return code(v, limit, table=True)


def codes(values, sep=", ", table=False, limit=LIMIT):
    return sep.join(code(v, limit, table) for v in values)


def cells(values, sep=", ", limit=LIMIT):
    return codes(values, sep, True, limit)


def fence(lines, info=""):
    """LINES between fences longer than any run of backticks in them (at least three). Each line must already be
    one line of Rungstone's prefix and escaped text: use block()."""
    run = max([len(x) for ln in lines for x in TICKS_RE.findall(ln)] or [0])
    tick = "`" * max(3, run + 1)
    return [tick + info] + list(lines) + [tick]


def block(rows, info="", limit=LIMIT * 2):
    """A fenced code block of ROWS, each (prefix, text): PREFIX is Rungstone's own (a diff sign, a line number, an
    indentation it chose) and is written as it is; TEXT is from the export and is written in its escaped form for a
    code block (cut at LIMIT characters). The lines whose text was escaped or cut are named in notes after the
    block, outside it, counted from 1 at the block's first line. Returns the lines to add."""
    lines, escaped, cuts = [], [], []
    for n, (prefix, text) in enumerate(rows, 1):
        t = "" if text is None else (text if isinstance(text, str) else str(text))
        t, cut = _cut(t, limit)
        t, esc = shown(t, block=True)
        lines.append((prefix or "") + t)
        if esc:
            escaped.append(n)
        if cut:
            cuts.append("line %d (%s)" % (n, cut))
    out = fence(lines, info)
    if escaped:
        out.append("Shown with escapes (\\\\ for a backslash, \\xHH, \\uHHHH or \\UHHHHHHHH for an invisible "
                   "character, \\x20 for a space at the end) in the block above: line%s %s." % (
                       "" if len(escaped) == 1 else "s", ", ".join(str(n) for n in escaped)))
    if cuts:
        out.append("Cut in the block above: %s." % "; ".join(cuts))
    return out


NUMBER_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")


def num(v, table=False):
    """A number (a rung, line or network number): as it is when it is digits and dots, which cannot make markup in
    the middle of a line; otherwise as code."""
    if isinstance(v, int) and not isinstance(v, bool):
        return str(v)
    if isinstance(v, str) and NUMBER_RE.match(v):
        return v
    return code(v, table=table)


class Own(str):
    """Words Rungstone itself wrote (a fixed sentence in its own code, with no text from an export in it). Only
    such strings are put into Markdown as they are; see text(). Wrap a string literal, never a value built from
    an export: a string made from an Own by formatting or joining is a plain str again, and is shown as code."""


class Said(str):
    """A sentence of Rungstone's own words (FORM, a literal in its code with a %s for each value) around values from
    an export. As a string (in the JSON, on the page) it is FORM with each value as a code span, never cut; text()
    writes the words as text and only the values as code. A value that is a Said is put in as its own sentence; an
    Own as it is; a Raw as it is in the string form and as code by text(); a list or tuple as its items joined by
    ", ". Formatting or joining a Said gives a plain str
    again, which text() shows whole as code."""
    def __new__(cls, form, *values):
        o = str.__new__(cls, form % tuple(_said(v, False, False) for v in values))
        o.form, o.values = form, values
        return o

    def md(self, table=False):
        return self.form % tuple(_said(v, True, table) for v in self.values)


class Raw(str):
    """A value of a Said that its string form (the JSON) holds as it is, as Rungstone has always written it there;
    text() shows it as code like any other value."""


def _said(v, md, table):
    if isinstance(v, Raw):
        return code(v, table=table) if md else str(v)
    if isinstance(v, Said):
        return v.md(table) if md else str(v)
    if isinstance(v, Own):
        return v
    if isinstance(v, (list, tuple)):
        return ", ".join(_said(x, md, table) for x in v)
    return code(v, table=table) if md else code(v, None)


def joined(values, sep=", ", tail=""):
    """VALUES as one Said: each a value (a code span, or a Said or Own as it is) with SEP between them, then TAIL
    (Rungstone's own words: " and 3 more"). SEP and TAIL hold no %."""
    return Said(sep.join(["%s"] * len(values)) + tail, *values)


def word(v, allowed, table=False):
    """V as it is when it is one of ALLOWED (Rungstone's own words for a kind of thing, given as literals by the
    caller), its words as text when it is a Said, otherwise as code."""
    if isinstance(v, Said):
        return v.md(table)
    return v if isinstance(v, str) and v in allowed else code(v, table=table)


KEY_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


def key(v, table=False):
    """A field name from Rungstone's own data (data_type, rate): as it is when it is lower-case letters and digits
    joined by single underscores, which cannot make markup; otherwise as code."""
    return v if isinstance(v, str) and KEY_RE.match(v) else code(v, table=table)


def text(v, table=False):
    """V as it is when it is Rungstone's own words (Own), with its words as text and its values as code when it is
    a Said, otherwise as code."""
    if isinstance(v, Said):
        return v.md(table)
    return v if isinstance(v, Own) else code(v, table=table)


SAFE_URL_RE = re.compile(r"[^A-Za-z0-9\-._~/]")


def link(path):
    """PATH as a Markdown link destination: nothing in it can end the link or start markup."""
    p = path if isinstance(path, str) else str(path)
    return SAFE_URL_RE.sub(lambda m: "".join("%%%02X" % b for b in m.group(0).encode("utf-8", "surrogatepass")), p)
