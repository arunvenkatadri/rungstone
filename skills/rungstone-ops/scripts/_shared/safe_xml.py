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

The guard reads the bytes the parser will read: UTF-16 with or without a byte
order mark is decoded first, and UTF-32 or a declared encoding that is not
ASCII-compatible (UTF-7, EBCDIC ...) is refused, since a declaration could
hide in it.  Elements nested more than MAX_DEPTH deep are refused too: no
export comes near it, and deeper trees exhaust Python's call stack later.

parse_file() streams the document with iterparse and drops bulky subtrees
(tag data values) as soon as they close, so tens-of-MB exports do not have to
be held in memory with their data.  A caller that must still know what a
dropped subtree held (a fingerprint of tag data, say) passes on_drop: it is
called with each outermost dropped element, whole, just before it is emptied.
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
    """Raised when a document declares a DTD or entities, is nested too deeply, or is in an encoding the guard
    cannot check."""


MAX_DEPTH = 256
_UTF16 = {b"\xff\xfe": "utf-16", b"\xfe\xff": "utf-16", b"<\x00": "utf-16-le", b"\x00<": "utf-16-be"}
_UTF32 = (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff", b"<\x00\x00\x00", b"\x00\x00\x00<")
_ENCODING_RE = re.compile(br"""\A(?:\xef\xbb\xbf)?\s*<\?xml[^>]*?\bencoding\s*=\s*["']([^"']*)["']""", re.I)
# encodings in which every ASCII character is the same single byte, so the guard sees <!DOCTYPE and <!ENTITY
_ASCII_SAFE_RE = re.compile(r"(?i)^(utf-?8|us-ascii|ascii|iso[-_]?8859[-_]?\d+|latin[-_]?\d|windows-125\d|cp125\d|"
                            r"utf-?16(?:[-_]?[lb]e)?)$")


def _utf16(data):
    """The codec for UTF-16 data (with or without a byte order mark), or None. Refuses UTF-32 and declared
    encodings the guard cannot read as ASCII."""
    if data[:4] in _UTF32:
        raise UnsafeXMLError("XML in UTF-32 is refused (the guard cannot check it)")
    enc = _UTF16.get(data[:2])
    if enc:
        return enc
    m = _ENCODING_RE.match(data[:512])
    if m and not _ASCII_SAFE_RE.match(m.group(1).decode("ascii", "replace")):
        raise UnsafeXMLError("XML declares encoding %r, which is refused (the guard cannot check it)"
                             % m.group(1).decode("ascii", "replace"))
    if b"\x00" in data[:4]:
        raise UnsafeXMLError("XML starts with NUL bytes in an encoding that is not recognised; refused")
    return None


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
    enc = _utf16(data) if allow_doctype else None
    if enc:   # any DOCTYPE in UTF-16 is refused: the blanking works on bytes
        data = data.decode(enc, "replace").encode("utf-8")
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
        return _guard_open(f)


def _guard_open(f):
    """_guard over an open file from its start, in overlapping chunks; returns the accepted DOCTYPE span or None."""
    first = f.read(512)
    if _utf16(first):
        return _guard(first + f.read())
    buf = first + f.read(_CHUNK)
    span = _guard(buf)
    tail = _blank(buf, span)[-_OVERLAP:]
    while True:
        chunk = f.read(_CHUNK)
        if not chunk:
            return span
        buf = tail + chunk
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
    return _parse(io.BytesIO(data), ())


def _lname(tag):
    return tag.split("}", 1)[1] if isinstance(tag, str) and tag.startswith("{") else tag


def parse_file(path, drop=(), on_drop=None):
    """Stream-parse a file; subtrees whose local name is in `drop` are emptied.

    Returns the root Element.  Dropped elements keep their tag and attributes
    (so structure stays inspectable) but lose children and text.  on_drop, when
    given, is called with each outermost dropped element while it is still
    whole (a dropped element inside another one is emptied with it).
    """
    with open(path, "rb") as f:   # one open file for the guard and the parse: what was checked is what is parsed
        span = _guard_open(f)
        f.seek(0)
        if span:   # parse a copy with the DOCTYPE blanked; files that carry one (4diac types) are small
            return _parse(io.BytesIO(_blank(f.read(), span)), set(drop), on_drop)
        return _parse(f, set(drop), on_drop)


def _parse(source, drop, on_drop=None):
    it = (_DET.iterparse(source, events=("start", "end"), forbid_dtd=True) if HAVE_DEFUSED
          else _ET.iterparse(source, events=("start", "end")))
    try:
        return _stream(it, drop, on_drop)
    except _DefusedError as e:
        raise _refused(e)


def _stream(it, drop, on_drop=None):
    root = None
    depth_in_drop = depth = 0
    for ev, el in it:
        if ev == "start":
            depth += 1
            if depth > MAX_DEPTH:
                raise UnsafeXMLError("XML nested more than %d elements deep; refused" % MAX_DEPTH)
            if root is None:
                root = el
            if _lname(el.tag) in drop:
                depth_in_drop += 1
        else:
            depth -= 1
            if _lname(el.tag) in drop:
                depth_in_drop -= 1
                if depth_in_drop:
                    continue   # inside another dropped element: emptied with it
                if on_drop is not None:
                    on_drop(el)
                for c in list(el):
                    el.remove(c)
                el.text = None
    return root


def tostring(el, encoding="unicode"):
    return _ET.tostring(el, encoding=encoding)
