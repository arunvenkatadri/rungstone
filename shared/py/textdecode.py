"""textdecode.py - decode the bytes of an exported text file, and say which encoding was used.

Order: a byte order mark (UTF-8, UTF-16 LE or BE) decides; without one, UTF-16 is used only when the bytes show
its pattern (many zero bytes on the even or odd positions), then strict UTF-8, then Windows-1252 (cp1252, the
usual ANSI code page of Western European Windows), then Latin-1, which cannot fail.  UTF-16 is never tried
blindly: an even-length cp1252 file would otherwise decode as UTF-16 and come out as nonsense.
"""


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


def decode(data):
    """(text, encoding name) for bytes read from a file."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", "replace"), "utf-8 (byte order mark)"
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", "replace"), "utf-16 little-endian (byte order mark)"
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", "replace"), "utf-16 big-endian (byte order mark)"
    pat = _utf16_pattern(data)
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
    with open(path, "rb") as f:
        return decode(f.read())[0]


def read_text_enc(path):
    with open(path, "rb") as f:
        return decode(f.read())
