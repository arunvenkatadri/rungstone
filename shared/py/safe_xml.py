"""
safe_xml.py - XML parsing for untrusted customer files.

Uses defusedxml when it is installed.  Otherwise falls back to the standard
library parser after refusing any document that declares a DTD or entities
(the vectors for entity-expansion and external-entity attacks).  PLC, HMI and
SCADA exports (L5X, SimaticML, PLCopen, FactoryTalk, WinCC, Ignition) never
need a DTD, so refusing them costs nothing.

parse_file() streams the document with iterparse and drops bulky subtrees
(tag data values) as soon as they close, so tens-of-MB exports do not have to
be held in memory with their data.
"""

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


class UnsafeXMLError(ValueError):
    """Raised when a document declares a DTD or entities."""


_CHUNK = 1 << 20
_OVERLAP = 64


def _guard(data):
    """Refuse a DTD or entity declaration anywhere in the data (not only near the start)."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        data = data.decode("utf-16", "replace").encode("utf-8")
    m = _DECL_RE.search(data)
    if m:
        raise UnsafeXMLError("XML declares <!%s>; refused (DTDs/entities are not allowed in project files)"
                             % m.group(1).decode("ascii", "replace").upper())


def _guard_file(path):
    """_guard over a whole file, read in chunks that overlap so a declaration split across two is still seen."""
    with open(path, "rb") as f:
        first = f.read(2)
        if first in (b"\xff\xfe", b"\xfe\xff"):
            _guard(first + f.read())
            return
        tail = first
        while True:
            chunk = f.read(_CHUNK)
            if not chunk:
                _guard(tail)
                return
            buf = tail + chunk
            _guard(buf)
            tail = buf[-_OVERLAP:]


def _refused(e):
    return UnsafeXMLError("XML refused: %s (DTDs/entities are not allowed in project files)" % (e.__class__.__name__,))


def fromstring(data):
    """Parse bytes or str into an Element, safely."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    _guard(data)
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
    _guard_file(path)
    drop = set(drop)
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
