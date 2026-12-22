"""Text from a PLC, HMI or historian export, put into Markdown so that Markdown never reads it as markup.

Every report that writes Markdown inserts each value that comes from an export (a name, comment, description,
value, rung or code line, file path, or a sentence of Rungstone's that quotes any of these) through this module,
at the point where it is inserted. Headings, lists, tables, links and emphasis are written only by the reports'
own code.

code(v)       a code span whose backtick fence is one longer than the longest run of backticks in the value, with
              a space of padding where CommonMark needs it. Nothing inside a code span is markup.
cell(v)       the same for a table cell: a | inside the span is written \\| (GitHub splits table rows at a pipe even
              inside a code span, and turns \\| back into | inside the cell).
fence(lines)  a fenced code block whose fence is longer than any run of backticks in its lines.
fenced_line(v) one line of a fenced code block.
link(path)    a link destination: every character other than letters, digits and -._~/ is percent-encoded.

A value is never changed silently. A value with a line break, a tab, a control, format or private-use character,
a space other than the plain one, or a space at its start or end is shown with escapes (\\n, \\r, \\t, \\xHH, \\uHHHH,
\\UHHHHHHHH; a backslash as \\\\), and the words "(escaped)" follow the span; so two values that differ stay
visibly different, and a line break never reaches the Markdown. A value longer than LIMIT characters is cut, and
the words after the span give its full length and the first 12 hex digits of its SHA-256, so two long values that
differ after the cut still read differently. None and the empty string are shown as Rungstone's words "(none)"
and "(empty)", outside any code span.

What this does not do: letters that look alike (Latin and Cyrillic, or a letter and the same letter built from a
combining mark) are shown as they are, and so are runs of spaces inside a value (how they look depends on the
viewer).
"""
import hashlib
import re
import unicodedata

LIMIT = 2000
ESCAPED = " (escaped)"
TICKS_RE = re.compile(r"`+")


def _needs_escape(ch, tabs):
    if ch == "\t":
        return not tabs
    if ch == " ":
        return False
    cat = unicodedata.category(ch)
    return cat[0] == "C" or cat in ("Zl", "Zp", "Zs")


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


def shown(v, tabs=False):
    """(text, escaped): V as text that holds no line break or invisible character. ESCAPED is True when V had to be
    written with escapes (then every backslash in it is doubled, so the escaped form reads back to one value only).
    TABS=True keeps tabs as they are (in a fenced code block a tab shows as space and cannot make markup)."""
    s = v if isinstance(v, str) else str(v)
    edge = s != s.strip(" ")
    if not edge and not any(_needs_escape(ch, tabs) for ch in s):
        return s, False
    lead = len(s) - len(s.lstrip(" "))
    trail = len(s) - len(s.rstrip(" ")) if s.strip(" ") else 0
    body = s[lead:len(s) - trail]
    out = "\\x20" * lead + "".join(_escape(ch) if ch == "\\" or _needs_escape(ch, tabs) else ch for ch in body)
    return out + "\\x20" * trail, True


def _cut(s, limit):
    """(S cut to LIMIT characters, words that say so or "")."""
    if limit is None or len(s) <= limit:
        return s, ""
    digest = hashlib.sha256(s.encode("utf-8", "surrogatepass")).hexdigest()[:12]
    return s[:limit], " (cut: first %d of %d characters shown; SHA-256 %s)" % (limit, len(s), digest)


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
    return _span(s, table) + (ESCAPED if esc else "") + cut


def cell(v, limit=LIMIT):
    """V as a code span for a table cell."""
    return code(v, limit, table=True)


def codes(values, sep=", ", table=False, limit=LIMIT):
    return sep.join(code(v, limit, table) for v in values)


def cells(values, sep=", ", limit=LIMIT):
    return codes(values, sep, True, limit)


def fenced_line(v, limit=LIMIT * 2):
    """(text, note): one line for a fenced code block (tabs kept) and the words to put before it in the line's own
    prefix when it was escaped or cut ("" otherwise)."""
    s = "" if v is None else (v if isinstance(v, str) else str(v))
    s, cut = _cut(s, limit)
    s, esc = shown(s, tabs=True)
    notes = (["escaped"] if esc else []) + ([cut.strip()[1:-1]] if cut else [])
    return s, ("[%s] " % "; ".join(notes)) if notes else ""


def fence(lines, info=""):
    """LINES (already made one line each with fenced_line) between fences longer than any backtick run in them."""
    run = max([len(x) for ln in lines for x in TICKS_RE.findall(ln)] or [0])
    tick = "`" * max(3, run + 1)
    return [tick + info] + list(lines) + [tick]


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


def word(v, allowed, table=False):
    """V as it is when it is one of ALLOWED (Rungstone's own words for a kind of thing, given as literals by the
    caller), otherwise as code."""
    return v if isinstance(v, str) and v in allowed else code(v, table=table)


KEY_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


def key(v, table=False):
    """A field name from Rungstone's own data (data_type, rate): as it is when it is lower-case letters and digits
    joined by single underscores, which cannot make markup; otherwise as code."""
    return v if isinstance(v, str) and KEY_RE.match(v) else code(v, table=table)


def text(v, table=False):
    """V as it is when it is Rungstone's own words (Own), otherwise as code."""
    return v if isinstance(v, Own) else code(v, table=table)


SAFE_URL_RE = re.compile(r"[^A-Za-z0-9\-._~/]")


def link(path):
    """PATH as a Markdown link destination: nothing in it can end the link or start markup."""
    p = path if isinstance(path, str) else str(path)
    return SAFE_URL_RE.sub(lambda m: "".join("%%%02X" % b for b in m.group(0).encode("utf-8", "surrogatepass")), p)
