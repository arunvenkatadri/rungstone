"""
safe_xml.py - XML parsing for untrusted customer files.

Uses defusedxml when it is installed.  Otherwise falls back to the standard
library parser after refusing any document that declares a DTD or entities
(the vectors for entity-expansion and external-entity attacks).  PLC, HMI and
SCADA exports (L5X, SimaticML, PLCopen, FactoryTalk, WinCC, Ignition) never
need a DTD, so refusing them costs nothing.

One form is accepted: a single document type declaration in the prolog that
only names an external DTD, with no internal subset, as 4diac IEC 61499 types
carry (<!DOCTYPE FBType SYSTEM "../LibraryElement.dtd">).  It is overwritten
with spaces before parsing, so the DTD is never loaded, nothing in it can
declare an entity, and any entity reference in the document stays undefined
(a parse error).  A second declaration, an internal subset or an <!ENTITY>
anywhere is still refused.

parse_file() streams the document with iterparse and drops bulky subtrees
(tag data values) as soon as they close, so tens-of-MB exports do not have to
be held in memory with their data.
"""

import io
import re
import xml.etree.ElementTree as _ET

try:  # pragma: no cover - depends on environment
    import defusedxml.ElementTree as _DET
    from defusedxml import DefusedXmlException as _DefusedError
    HAVE_DEFUSED = True
except Exception:  # noqa: BLE001
    _DET = None
    HAVE_DEFUSED = False

    class _DefusedError(Exception):
        pass

ParseError = _ET.ParseError
Element = _ET.Element

_DECL_RE = re.compile(br"<!\s*(DOCTYPE|ENTITY)", re.I)
# <!DOCTYPE name SYSTEM "uri"> or <!DOCTYPE name PUBLIC "id" "uri">, nothing else: no "[" internal subset
_LIT = br"""(?:"[^"<>\[\]]*"|'[^'<>\[\]]*')"""
_EXTERNAL_DOCTYPE_RE = re.compile(br"<!DOCTYPE\s+[A-Za-z_][\w.:-]*\s+(?:SYSTEM\s+" + _LIT + br"|PUBLIC\s+" + _LIT +
                                  br"\s+" + _LIT + br")\s*>")
# what may come before it: a BOM, the XML declaration, comments, processing instructions, white space
_PROLOG_RE = re.compile(br"\A(?:\xef\xbb\xbf)?\s*(?:(?:<\?(?:[^?]|\?(?!>))*\?>|<!--(?:[^-]|-(?!->))*-->)\s*)*\Z")


class UnsafeXMLError(ValueError):
    """Raised when a document declares a DTD or entities."""


_CHUNK = 1 << 20
_OVERLAP = 64


def _external_doctype(data):
    """(start, end) of a DOCTYPE that only names an external DTD, when it is the first thing after the prolog."""
    m = _EXTERNAL_DOCTYPE_RE.search(data, 0, 1 << 16)
    if m and _PROLOG_RE.match(data[:m.start()]):
        return m.span()
    return None


def _blank(data, span):
    """The data with the span overwritten by spaces (same length, so offsets and line numbers stay)."""
    return data[:span[0]] + b" " * (span[1] - span[0]) + data[span[1]:] if span else data


def _guard(data, allow_doctype=True):
    """Refuse a DTD or entity declaration anywhere in the data (not only near the start). Return the span of an
    accepted external-ID-only DOCTYPE in the prolog, which the caller blanks before parsing, or None."""
    span = None
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        data = data.decode("utf-16", "replace").encode("utf-8")
    elif allow_doctype:
        span = _external_doctype(data)
    m = _DECL_RE.search(_blank(data, span))
    if m:
        raise UnsafeXMLError("XML declares <!%s>; refused (DTDs/entities are not allowed in project files)"
                             % m.group(1).decode("ascii", "replace").upper())
    return span


def _guard_file(path):
    """_guard over a whole file, read in chunks that overlap so a declaration split across two is still seen.
    Returns the span of an accepted external-ID-only DOCTYPE (always in the first chunk), or None."""
    with open(path, "rb") as f:
        first = f.read(2)
        if first in (b"\xff\xfe", b"\xfe\xff"):
            return _guard(first + f.read())
        tail, span, start = first, None, True
        while True:
            chunk = f.read(_CHUNK)
            if not chunk:
                _guard(tail, allow_doctype=False)
                return span
            buf = tail + chunk
            if start:
                span = _guard(buf)
                buf, start = _blank(buf, span), False
            else:
                _guard(buf, allow_doctype=False)
            tail = buf[-_OVERLAP:]


def _refused(e):
    return UnsafeXMLError("XML refused: %s (DTDs/entities are not allowed in project files)" % (e.__class__.__name__,))


def fromstring(data):
    """Parse bytes or str into an Element, safely."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    data = _blank(data, _guard(data))
    if HAVE_DEFUSED:
        try:
            return _DET.fromstring(data, forbid_dtd=True)
        except _DefusedError as e:
            raise _refused(e)
    return _ET.fromstring(data)


def _lname(tag):
    return tag.split("}", 1)[1] if isinstance(tag, str) and tag.startswith("{") else tag


def parse_file(path, drop=()):
    """Stream-parse a file; subtrees whose local name is in `drop` are emptied.

    Returns the root Element.  Dropped elements keep their tag and attributes
    (so structure stays inspectable) but lose children and text.
    """
    span = _guard_file(path)
    drop = set(drop)
    if span:   # parse a copy with the DOCTYPE blanked; files that carry one (4diac types) are small
        with open(path, "rb") as f:
            path = io.BytesIO(_blank(f.read(), span))
    it = (_DET.iterparse(path, events=("start", "end"), forbid_dtd=True) if HAVE_DEFUSED
          else _ET.iterparse(path, events=("start", "end")))
    try:
        return _stream(it, drop)
    except _DefusedError as e:
        raise _refused(e)


def _stream(it, drop):
    root = None
    depth_in_drop = 0
    for ev, el in it:
        if ev == "start":
            if root is None:
                root = el
            if _lname(el.tag) in drop:
                depth_in_drop += 1
        else:
            if _lname(el.tag) in drop:
                depth_in_drop -= 1
                for c in list(el):
                    el.remove(c)
                el.text = None
    return root


def tostring(el, encoding="unicode"):
    return _ET.tostring(el, encoding=encoding)
