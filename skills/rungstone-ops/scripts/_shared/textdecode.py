"""textdecode.py - decode the bytes of an exported text file, and say which encoding was used.

Order: a byte order mark (UTF-8, UTF-16 LE or BE) decides; without one, UTF-16 is used only when the bytes show
its pattern (many zero bytes on the even or odd positions), then strict UTF-8, then Windows-1252 (cp1252, the
usual ANSI code page of Western European Windows), then Latin-1, which cannot fail.  UTF-16 is never tried
blindly: an even-length cp1252 file would otherwise decode as UTF-16 and come out as nonsense.  A BOM-less file
whose text is mostly non-Latin (Chinese, Japanese, ...) has few zero bytes, so it is also taken as UTF-16 when its
line breaks are UTF-16 line breaks (a zero byte beside every newline, which a single-byte file never has).

A file in another single-byte code page (cp1250 Central European, for example) or in Shift-JIS still reads as
cp1252 or Latin-1, and some letters then come out different. That is why every encoding that was guessed is
recorded (GUESSED, read by not_utf8_warning) and the readers report it: they cannot tell the code page from the
bytes alone. GUESSED is keyed by absolute path and holds one run: each command calls reset() when it starts.
"""
import os

GUESSED = {}
SURE = ("utf-8", "utf-8 (byte order mark)", "utf-16 little-endian (byte order mark)",
        "utf-16 big-endian (byte order mark)")


def _utf16_pattern(data):
    sample = data[:8192]
    if len(sample) < 4:
        return None
    even = sample[0::2]
    odd = sample[1::2]
    z_even = even.count(0) / float(len(even))
    z_odd = odd.count(0) / float(len(odd))
    if z_odd > 0.3 and z_even < 0.05:
        return "utf-16-le"
    if z_even > 0.3 and z_odd < 0.05:
        return "utf-16-be"
    return None


def _utf16_newlines(data):
    """UTF-16 when every newline byte sits in a 2-byte unit with a zero byte, and the bytes decode."""
    sample = data[:65536]
    if len(data) % 2 or b"\x00" not in sample:
        return None
    for enc, unit in (("utf-16-le", b"\n\x00"), ("utf-16-be", b"\x00\n")):
        pos = [i for i in range(0, len(sample) - 1, 2) if sample[i:i + 2] == unit]
        if pos and len(pos) == sample.count(b"\n"):
            return enc
    return None


def _with_bom(body, enc, name):
    try:
        return body.decode(enc), name
    except UnicodeDecodeError:
        text = body.decode(enc, "replace")
        return text, "%s, %d characters that did not decode replaced by U+FFFD" % (name, text.count("\ufffd"))


def decode(data):
    """(text, encoding name) for bytes read from a file."""
    if data.startswith(b"\xef\xbb\xbf"):
        return _with_bom(data[3:], "utf-8", "utf-8 (byte order mark)")
    if data.startswith(b"\xff\xfe"):
        return _with_bom(data[2:], "utf-16-le", "utf-16 little-endian (byte order mark)")
    if data.startswith(b"\xfe\xff"):
        return _with_bom(data[2:], "utf-16-be", "utf-16 big-endian (byte order mark)")
    pat = _utf16_pattern(data) or _utf16_newlines(data)
    if pat:
        try:
            return data.decode(pat), pat.replace("utf-16-le", "utf-16 little-endian (no byte order mark)").replace(
                "utf-16-be", "utf-16 big-endian (no byte order mark)")
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp1252"), "cp1252 (not UTF-8; read as Windows Western European)"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1 (not UTF-8 or cp1252)"


def read_text(path):
    return read_text_enc(path)[0]


def read_text_enc(path):
    with open(path, "rb") as f:
        text, enc = decode(f.read())
    if enc not in SURE:
        GUESSED[os.path.abspath(path)] = enc
    return text, enc


def reset():
    """Forget the files of the previous run."""
    GUESSED.clear()


def not_utf8_warning(path):
    """The warning for a file whose encoding had to be guessed (or had bytes replaced), else None."""
    enc = GUESSED.get(os.path.abspath(path))
    if not enc:
        return None
    return ("%s: encoding %s. The file is not UTF-8 and has no byte order mark, so its code page was guessed; names "
            "with letters outside that code page may be read wrongly, and then fail to match PLC tags" % (path, enc)
            if "replaced" not in enc else "%s: encoding %s; names containing them cannot be matched" % (path, enc))


def not_utf8_warnings(paths=None):
    keep = None if paths is None else set(os.path.abspath(p) for p in paths)
    return [not_utf8_warning(p) for p in sorted(GUESSED) if keep is None or p in keep]

