"""
page_text.py - text from an export on the HTML pages and in the drawings: what is shown is what is stored.

A name can hold characters that show nothing (zero-width), that change the direction of the text after them, or that
look like others (a Cyrillic o in Motor). esc() and its siblings write text for HTML and SVG so that no two different
names look the same:

- A character that is not visible by the rule of the Markdown reports (_shared/mdtext.py: controls, format characters,
  odd spaces, surrogates, unassigned...) is written as its code between two marks, U+27E6 and U+27E7. Those two are
  written as codes themselves, so export text cannot imitate one.
- A name with any character outside plain ASCII is followed by a number, one for each different name on the page. The
  page lists the numbered names with their characters (names_section).
- finish() turns both into boxed marks, and isolates each right-to-left name so it cannot move its neighbours.

A page with plain ASCII names only is left exactly as it is.

It also writes the page files (open_page, write_page): an older page is never left where a new one should have been.
"""
import html
import json
import os
import re
import unicodedata

from _shared import mdtext

L, R = "\u27e6", "\u27e7"
# the characters of one name: anything but the ASCII characters that end a name in rung text or Structured Text
NAME = "0-9A-Za-z_\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\U0010ffff"
_NAME = re.compile("[%s]+" % NAME)
_ODD = re.compile("[^\\t\\n -~]")
_RTL = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc\U00010800-\U00010fff\U0001e800-\U0001efff]")
_CODE = re.compile("%s(U\\+[0-9A-F]+|#[0-9]+)%s" % (L, R))
_ST_CODE = re.compile(r"//[^\n]*|\(\*.*?(?:\*\)|$)|/\*.*?(?:\*/|$)|'(?:[^'$]|\$.)*'?|\"[^\"]*\"?", re.S)

_numbers = {}     # name -> its number on the page being built


def reset():
    _numbers.clear()


def shows(ch):
    return ch in "\n\t" or (mdtext.visible(ch) and ch not in (L, R))


def codes(s):
    """S with a code for each character that shows nothing or changes how the rest is shown."""
    s = str(s if s is not None else "")
    if not _ODD.search(s):
        return s
    return "".join(c if shows(c) else "%sU+%04X%s" % (L, ord(c), R) for c in s.replace("\r\n", "\n"))


def shown(s, learn=True):
    """codes(S), with the number of each name that is not plain ASCII after it. learn: number names not met before
    (False for free text: only names the page already shows get theirs)."""
    s = str(s if s is not None else "")
    if not _ODD.search(s):
        return s

    def one(m):
        t = m.group(0)
        if not _ODD.search(t) or not any(c.isalnum() for c in t):
            return codes(t)
        if learn and t not in _numbers:
            _numbers[t] = len(_numbers) + 1
        return codes(t) + ("%s#%d%s" % (L, _numbers[t], R) if t in _numbers else "")
    return _NAME.sub(one, s.replace("\r\n", "\n"))


def esc(s):
    """A name, or a sentence with names in it, escaped for HTML and SVG content and attribute values."""
    return html.escape(shown(s), quote=True)


def esc_text(s):
    """Free text (a comment, the whole report): only names already numbered on the page get their number."""
    return html.escape(shown(s, learn=False), quote=True)


def esc_code(s):
    """A line of program text: names in its code are numbered, its comments and strings are free text."""
    s, out, at = str(s if s is not None else ""), [], 0
    if not _ODD.search(s):
        return html.escape(s, quote=True)
    for m in _ST_CODE.finditer(s):
        out += [esc(s[at:m.start()]), esc_text(m.group(0))]
        at = m.end()
    return "".join(out) + esc(s[at:])


def words(s):
    """S with each run of ASCII whitespace as one space. Every other character is kept: str.split() would drop a
    no-break space, and with it the difference between two texts."""
    return re.sub(r"[ \t\r\n]+", " ", str(s or "").strip(" \t\r\n"))


def json_text(data):
    """JSON for a person to read: letters as they are, and characters that show nothing as JSON's own escapes. It
    reads back as the same data."""
    text = json.dumps(data, indent=1, ensure_ascii=False)
    return text if text.isascii() and "\x7f" not in text else _ODD.sub(
        lambda m: m.group(0) if mdtext.visible(m.group(0)) else json.dumps(m.group(0))[1:-1], text)


def names_section():
    """The numbered names of the page with their characters, or [] when every name is plain ASCII."""
    if not _numbers:
        return []
    rows, hidden = [], 0
    for name, n in _numbers.items():
        odd = [c for c in name if _ODD.match(c)]
        hides = any(not shows(c) and c not in (L, R) for c in odd)
        hidden += hides
        rows.append((not hides, n, '<tr><td>%s#%d%s</td><td class="mono">%s</td><td>%s</td></tr>' % (
            L, n, R, html.escape(codes(name)), "; ".join("U+%04X %s" % (ord(c), html.escape(unicodedata.name(c, "")))
                                                         for c in dict.fromkeys(odd)))))
    out = ['<div id="names" class="panel%s"><div class="pbody">' % (" att" if hidden else "")]
    if hidden:
        out.append("<p><b>%d name(s) here hide characters</b> that show nothing or change the order in which text is "
                   "shown. Such a character is written as its code, boxed: the name in the project holds it.</p>" % hidden)
    out.append("<details%s><summary>%d name(s) with characters outside plain ASCII, each with a number after it so that "
               "two that look the same can be told apart</summary><p>The boxed codes and numbers are marks of this page, not "
               "part of the export's text.</p><table><tr><th>Number</th><th>Name</th><th>Its "
               "characters outside plain ASCII</th></tr>%s</table></details></div></div>" % (
                   " open" if hidden else "", len(rows), "".join(r[2] for r in sorted(rows))))
    return out


CSS = """
.uc{unicode-bidi:isolate;border:1px solid #cf222e;border-radius:3px;background:#ffebe9;color:#cf222e;font-size:.85em;padding:0 2px;font-weight:700}
.nn::after{content:attr(data-n);unicode-bidi:isolate;border:1px solid #8250df;border-radius:3px;color:#8250df;font-size:.75em;
padding:0 2px;margin-left:2px;user-select:none}.comment{unicode-bidi:plaintext}
"""


def _isolate(text, svg):
    """Each right-to-left name (or run of such words) in a direction of its own."""
    if not _RTL.search(text):
        return text
    runs = []
    for m in _NAME.finditer(text):
        a, b = m.span()
        parts = [(x.start() + a, x.end() + a) for x in re.finditer("[^%s%s]+" % (L, R), m.group(0))]
        for x, y in parts:
            if _RTL.search(text, x, y):
                if runs and not text[runs[-1][1]:x].strip(" "):
                    runs[-1] = (runs[-1][0], y)
                else:
                    runs.append((x, y))
    out, at = [], 0
    for x, y in runs:
        t = text[x:y]
        first = next((unicodedata.bidirectional(c) for c in t if unicodedata.bidirectional(c) in ("L", "R", "AL")), "R")
        out += [text[at:x], '<tspan direction="%s" unicode-bidi="isolate">%s</tspan>' % (
            "ltr" if first == "L" else "rtl", t) if svg else "<bdi>%s</bdi>" % t]
        at = y
    return "".join(out) + text[at:]


def _mark(svg):
    def one(m):
        c = m.group(1)
        if svg:
            return '<tspan fill="%s" font-weight="bold">[%s]</tspan>' % ("#8250df" if c[0] == "#" else "#cf222e", c)
        return '<span class="nn" data-n="%s"></span>' % c if c[0] == "#" else '<span class="uc">%s</span>' % c
    return one


def finish(page):
    """The page with its codes and numbers as boxed marks and its right-to-left names isolated."""
    if L not in page and not _RTL.search(page):
        return page
    out, drawing, last = [], False, ""
    for part in re.split(r"(<[^>]*>)", page):
        if part.startswith("<"):
            last = part
            drawing = part.startswith("<text") or (drawing and part != "</text>")
        elif part and not last.startswith(("<title", "<style")):
            if not last.startswith('<div class="comment'):
                part = _isolate(part, drawing)
            part = _CODE.sub(_mark(drawing), part)
        out.append(part)
    return "".join(out).replace("</style>", CSS + "</style>", 1)


# --------------------------------------------------------------------------
# The page file
# --------------------------------------------------------------------------

NO_RESULT = ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\"><title>No result</title></head><body><h1>No "
             "result</h1><p>Rungstone replaced an older page here, and the new one was not finished: the run stopped, or "
             "the page could not be made. Nothing here describes a comparison. Run it again and read what it prints.</p>"
             "</body></html>\n")


def open_page(path):
    """Before the comparison: a page from an earlier run is replaced by one that says there is no result yet, so that
    it cannot be read as the result of this run however this run ends."""
    if os.path.isfile(path):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(NO_RESULT)
        except OSError:
            pass            # write_page will fail on it too, and says what is still there


def write_page(path, text):
    """Write the page. Returns None, or why it could not be written."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return None
    except (OSError, UnicodeError) as ex:
        why = "the page could not be written to %s (%s); the comparison is complete" % (
            path, getattr(ex, "strerror", None) or type(ex).__name__)
        open_page(path)     # whatever part of it was written
        if os.path.isfile(path) and not os.access(path, os.W_OK):
            why += ". The page there is from an earlier run, not of this comparison"
        return why
