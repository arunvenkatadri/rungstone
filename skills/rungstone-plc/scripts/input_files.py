"""
input_files.py - what a file of a compared folder or repository is, for diff, review and what-changed.

Every file is in one of three classes, the same in folder mode and git mode (docs/no-ai-mode.md, "Which files count"):

1. ignored: no control project file (a document, an image, a dot file, an archive, a backup). It is named in a short
   list at most, and never changes the coverage or the exit code.
2. not taken: a control project file, or one that may be, that a comparison of folders or revisions does not take
   (ladder text in a .txt file, an I/O list, a vendor's binary project). When it differs it is listed as not compared,
   coverage is partial and the exit code at least 1.
3. compared: a file with an extension of parse_project.PLC_EXT, outside the folders that are not searched.

This module tells 1 from 2. Text files that may be either (.txt, .csv, no extension) are decided by what the reader
for single files makes of them, then by their look (looks_like), and the answer says what the file was taken as. When
neither knows a file, a .csv is class 2, since a table beside a project is nearly always data, and a .txt is a
document (UNKNOWN_TEXT), which the reports name when it differs.
"""
import fnmatch
import os
import re

import parse_project as pp

# no control project content, whatever is in the file
IGNORED_EXT = frozenset((
    ".md .markdown .rst .adoc .pdf .doc .docx .docm .dot .dotx .odt .rtf .ppt .pptx .odp .pages .key .htm .html .css "
    ".tex .log .url .webloc .lnk .eml .msg .vsd .vsdx .drawio "                                       # documents
    ".png .jpg .jpeg .gif .bmp .svg .ico .tif .tiff .webp .heic .psd .dwg .dxf .mp4 .mov .avi .wav .mp3 "    # images
    ".zip .7z .rar .tar .gz .tgz .bz2 .xz .iso "                                                             # archives
    ".bak .backup .old .orig .rej .tmp .temp .swp .swo "                                                     # backups
    ".py .pyc .sh .bash .ps1 .bat .cmd .js .ts .yml .yaml .toml .lock .sum .sha256 .asc .sig .pem "
    ".suo .user").split())                                                                       # tools and settings
SNIFFED_EXT = (".txt", ".csv", ".xlsx", ".xlsm", "")   # a document or a project file: its content says which
SNIFF_BYTES = 16 * 1024 * 1024
SNIFF_CHARS = 256 * 1024
NOT_SEARCHED_OWN = (".git", ".rungstone")   # git's and Rungstone's own data
FORMAT_WORDS = {
    "ladder-text": "ladder text",
    "io-map-csv": "an I/O list", "io-map-xlsx": "an I/O list", "iec-st": "Structured Text", "siemens-scl": "SCL source",
    "siemens-stl": "STL source", "rockwell-l5k": "an L5K export", "instruction-list-text": "an instruction list",
    "siemens-s7200-stl": "an S7-200 statement list", "codesys-library-list": "a CODESYS library list",
    "io-map-xlsx-unread": "a workbook that could not be opened, so it may be an I/O list",
    "event-log-csv": "an event or trend log",
}


UNKNOWN_TEXT = "a text no reader recognises"   # a .txt: a document, named when it differs
NO_READER = ("a PLC tag table", "an I/O list in a form no reader takes", "ladder text without rung marks",
             "a table no reader recognises")   # class 2, and not readable as a single file either
NAME_HEAD = frozenset("name symbol tag tagname variable symbolname bezeichnung signal nom nombre symbole".split())
ADDRESS_HEAD = frozenset("address adresse logicaladdress logischeadresse operand absoluteaddress ioaddress adress "
                         "dirección direccion indirizzo".split())
# an address on its own in a cell: %I0.0, E 0.0, %EW64, DB1.DBX0.0, I:1/0, N7:0, Local:1:I.Data.0
ADDRESS_RE = re.compile(r"%[IQMEA][XBWDL]?\d+(\.\d+)*|[IQMEA] ?\d+\.\d|[IQMEA][BWD] ?\d+|DB\d+\.DB[XBWD]\d+(\.\d)?|"
                        r"[IOBNTCRFS]\d*:\d+(\.\d+)?(/\d+|\.[A-Z]+)?|\w+:\d+:[IO](\.\w+)+", re.I)
RUNG_WORD_RE = re.compile(r"\b(XIC|XIO|OTE|OTL|OTU|ONS|OSR|TON|TOF|RTO|CTU|CTD|RES|MOV|EQU|NEQ|GRT|LES|GEQ|LEQ|ADD|SUB)"
                          r"\s+[A-Z]{1,2}\d*:\d+(?:[./]\w+)*")


def looks_like(text):
    """What a text no reader takes looks like (one of NO_READER), or None: ladder text without SOR and EOR (a line with
    two instructions and their addresses), or a table whose header names a name and an address column, or that has an
    address in half of its lines."""
    lines = [l.strip() for l in text[:SNIFF_CHARS].splitlines() if l.strip()][:400]
    if any(len(RUNG_WORD_RE.findall(l)) > 1 for l in lines):
        return "ladder text without rung marks"
    for sep in ";\t,|":
        rows = [[c.strip().strip('"').strip() for c in l.split(sep)] for l in lines if sep in l]
        if len(rows) < 2 or len(rows) * 2 < len(lines):
            continue
        head = set(re.sub(r"[\W_]", "", c).lower() for c in rows[0])
        if head & NAME_HEAD and head & ADDRESS_HEAD:
            return "a PLC tag table" if "logicaladdress" in head else "an I/O list in a form no reader takes"
        if sum(1 for r in rows if any(ADDRESS_RE.fullmatch(c) for c in r)) * 2 >= len(rows):
            return "an I/O list in a form no reader takes"
    return None


def is_git_dir(full):
    """A real git directory, not a folder of the project that has its name."""
    return os.path.basename(full) == ".git" and os.path.isfile(os.path.join(full, "HEAD")) and \
        os.path.isdir(os.path.join(full, "objects")) and os.path.isdir(os.path.join(full, "refs"))


def content_class(path):
    """(True when the file is ignored, what it was taken as), from the file's content."""
    try:
        size = os.path.getsize(path)
        if not size:
            return True, "an empty file"
        if size > SNIFF_BYTES:
            return False, "too large to tell what it holds"
        with open(path, "rb") as f:
            if b"\0" in f.read(4096) and not path.lower().endswith((".xlsx", ".xlsm")) and "\0" in pp.read_text(path)[:4096]:
                return False, "a binary file of an unknown type"
        pr = pp._parse_file(path, pp.Ctx([]))
    except Exception:   # any reader failure: what the file holds is not known
        return False, "a file whose content could not be told"
    fmt = pr.get("format") or "unknown"
    ext = os.path.splitext(path)[1].lower()
    if ext in (".txt", ".csv", "") and (fmt == "unknown" or fmt == "io-map-csv" and not pr.get("tags") or
                                        fmt == "instruction-list-text"):
        like = looks_like(pp.read_text(path))
        if like and fmt != "instruction-list-text" or like == NO_READER[2]:
            return False, like
    if fmt == "instruction-list-text" and not pp.textsniff.is_mnemonic_list(pp.read_text(path)):
        # prose that names an instruction
        return (False, NO_READER[3]) if ext == ".csv" else (True, UNKNOWN_TEXT if ext == ".txt" else "a document")
    if fmt == "event-log-csv":
        return True, FORMAT_WORDS[fmt]
    if fmt in ("unknown", "unknown-xml", "refused-xml") or (
            fmt in ("io-map-csv", "io-map-xlsx") and not pr.get("tags")):
        return (False, NO_READER[3]) if ext == ".csv" else (True, UNKNOWN_TEXT if ext == ".txt" else "a document")
    return False, FORMAT_WORDS.get(fmt, "PLC source")


def json_class(path):
    try:
        with open(path, "rb") as f:
            text = f.read(SNIFF_BYTES).decode("utf-8", "replace")
    except OSError:
        return False, "a file that could not be opened"
    if "rungstone/parse_project" in text[:4096]:
        return False, "a saved Rungstone parse"
    if any(k in text for k in ('"tagType"', '"tagPath"', '"ia.')):
        return False, "an Ignition tag or screen export"
    return True, "settings or data"


def file_class(name, path):
    """(True when the file is ignored, what it was taken as) for a file that is not compared. name: its path in the
    folder or repository; path: where its bytes are, a function that gives that, or None when it cannot be read."""
    parts = name.replace("\\", "/").split("/")
    base = parts[-1]
    ext = os.path.splitext(base)[1].lower()
    skipped = [p for p in parts[:-1] if p in pp.SKIP_DIRS]
    if ext in pp.PLC_EXT:
        return False, "PLC source in a folder that is not searched" if skipped else "PLC source"
    if any(p in NOT_SEARCHED_OWN for p in skipped):
        return True, "git's or Rungstone's own data"
    if skipped:
        return True, "build output"
    if ext in IGNORED_EXT or base.endswith("~"):
        return True, "a document, image, archive, backup or tool file"
    if base.startswith(".") and ext in SNIFFED_EXT:
        ext = ext or "."
    if ext in SNIFFED_EXT or ext == ".json":
        p = path() if callable(path) else path
        if not p:
            return False, "a file that could not be read"
        return json_class(p) if ext == ".json" else content_class(p)
    if any(p.startswith(".") for p in parts):
        return True, "a dot file or a file in a dot folder"
    return False, "a file of a type that may belong to a control project"


def clean(patterns):
    out = []
    for p in patterns or []:
        p = p.replace("\\", "/")
        while p.startswith("./"):
            p = p[2:]
        p = p.rstrip("/")
        if p:
            out.append(p)
    return out


def excluded(name, patterns):
    """Whether --exclude leaves a path out: a pattern (clean()) matches the path, one of the folders above it, or,
    for a pattern without a slash, any one part of the path."""
    if not patterns:
        return False
    parts = name.replace("\\", "/").split("/")
    above = ["/".join(parts[:i + 1]) for i in range(len(parts))]
    for p in patterns:
        if "/" not in p:
            if any(fnmatch.fnmatchcase(x, p) for x in parts):
                return True
        elif any(fnmatch.fnmatchcase(x, q) for x in above for q in ((p, p[3:]) if p.startswith("**/") else (p,))):
            return True
    return False
