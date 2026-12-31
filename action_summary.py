"""Writes the job summary of the Rungstone GitHub Action and says whether its step passes. run.sh calls it after
what-changed; docs/review-every-commit.md describes the outcomes.

    python3 -I action_summary.py REPORT_FOLDER EXIT_CODE BASE HEAD REPOSITORY EXPORTS ACCEPTED

The summary is fixed text and numbers. It holds no text from the exports (no names, comments or messages), so nothing in
an export can change what it says. The words and exit codes are the command line's (docs/no-ai-mode.md): 3 and
"Nothing was analysed", at least 1 and "Not everything was analysed". REPORT_FOLDER/step holds the result for run.sh:
the exit code, the coverage, pass or fail, and one line for the log.

what_it_is() says what a changed file is that what-changed did not take: a PLC export, no PLC export, or not known.
"""
import ast
import json
import os
import re
import sys
import tempfile
import zipfile

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills", "rungstone-plc", "scripts")
PLC, OTHER, UNKNOWN = "PLC export", "no PLC export", "not known"
BINARY_EXT = re.compile(r"\.(acd|rss|z?ap\d\d(_\d)?|project|s7p|sal|tsc)$", re.I)   # vendor projects and TwinSAFE files
BACKUP_EXT = (".bak", ".backup", ".old", ".orig", ".tmp", ".temp")   # judged by the name before it
# Types that hold text and no PLC code. Such a file is no PLC export when its content agrees (text_kind).
TEXT_EXT = frozenset((
    ".md .markdown .rst .adoc .htm .html .css .scss .less .svg .tex "                                       # documents
    ".json .jsonl .ipynb .yml .yaml .toml .ini .properties .lock .editorconfig .csproj .sln .gradle .tf "     # settings
    ".py .pyi .sh .bash .zsh .ps1 .bat .cmd .js .mjs .cjs .jsx .ts .tsx .vue .c .h .cc .cpp .hpp .cs .java .kt .go .rs .rb "
    ".php .pl .lua .swift .scala .r .sql .vbs .proto .graphql").split())                                    # programs
TEXT_NAMES = re.compile(r"(licen[cs]e|notice|copying|authors|contributors|changelog|readme|makefile|dockerfile|jenkinsfile|"
                        r"codeowners|gemfile|procfile|\.\w*(ignore|attributes|rc|modules|keep|mailmap))"
                        r"|(licen[cs]e|notice|copying|authors|changelog|readme|cmakelists|robots|requirements[\w.-]*)\.txt|"
                        r"setup\.cfg|tox\.ini", re.I)
DOCUMENT_EXT = (".md", ".markdown", ".rst", ".adoc")
# Binary types told by their first bytes, whatever the name says.
MAGIC = re.compile(rb"\x89PNG\r\n\x1a\n|\xff\xd8\xff|GIF8[79]a|BM.{4}\0\0\0\0|RIFF.{4}(WEBP|WAVE|AVI )|%PDF-|II\*\0|MM\0\*|"
                   rb"\0\0\1\0[\1-\x20]\0|wOF[F2]|\0\1\0\0\0[\1-\x40]|OTTO\0|.{4}ftyp|ID3[\2-\4]|OggS\0|8BPS\0\1|AC10\d\d", re.S)
# The first element of a page, a drawing or a build file. XML with any other root is not known.
MARKUP = re.compile(r"\s*(?:<\?xml[^>]*\?>|<!--.*?-->|<!doctype\s+html[^>]*>|\s)*<(html|head|body|div|p|h[1-6]|a|img|br|hr|table|"
                    r"details|summary|center|picture|span|ul|ol|b|strong|em|kbd|sub|sup|script|style|template|svg|"
                    r"projectDescription)[\s/>]", re.I | re.S)
MAVEN = re.compile(r"\s*(?:<\?xml[^>]*\?>|<!--.*?-->|\s)*<project\s[^>]*http://maven\.apache\.org/POM/", re.S)
DOTNET = re.compile(r"\s*(?:<\?xml[^>]*\?>|<!--.*?-->|\s)*<Project\s[^>]*Sdk=\"Microsoft\.NET", re.S)
# Lines only PLC source has: enough to say that a text may be an export, not that it is one.
PLC_LINE = re.compile(
    r"^\s*(?:(?:FUNCTION_BLOCK|ORGANIZATION_BLOCK|DATA_BLOCK|PROGRAM_BLOCK)\b"
    r"|END_(?:VAR|IF|CASE|FOR|WHILE|REPEAT|TYPE|STRUCT|FUNCTION|FUNCTION_BLOCK|PROGRAM|ORGANIZATION_BLOCK|DATA_BLOCK|METHOD|"
    r"ACTION|CONTROLLER|MODULE|TAG|ROUTINE|TASK|CONFIGURATION|RESOURCE)\b"
    r"|VAR(?:_(?:INPUT|OUTPUT|IN_OUT|GLOBAL|TEMP|EXTERNAL|STAT|CONFIG|INST))?(?:\s+(?:CONSTANT|RETAIN|PERSISTENT))*\s*$"
    r"|[\w.\"#%\[\], ]+:=[^;\n]*;"
    r"|\w+\s*(?:AT\s*%\S+\s*)?:\s*(?:BOOL|BYTE|[LD]?WORD|[SDLU]?S?D?L?INT|L?REAL|L?TIME|TON|TOF|TP|CTU|CTD|ARRAY\s*\[)\b[^\n]*;"
    r"|CONTROLLER\s+\w+\s*\(|IE_VER\s*:="
    r"|(?:N:|SOR\b)?[\s\[(,]*(?:XIC|XIO|OTE|OTL|OTU|ONS|TON|TOF|RTO|CTU|MOV|CPT|JSR)\s*\("
    r"|(?:<\?xml[^>]*\?>\s*)?<(?:RSLogix5000Content|TcPlcObject|TcSmProject|TcSmItem|FBType|SW\.\w+|Document>\s*<Engineering)"
    r"|(?:<\?xml[^>]*\?>\s*)?<project\s[^>]*plcopen)", re.I | re.M)
# An instruction and its operand, alone on a line; an instruction list is mostly such lines.
LIST_LINE = re.compile(r"\s*(?:\d+[\s:.,]+)?\"?[A-Z=][A-Z0-9_=<>]{0,7}\"?[\s,]+\"?(?:%?[A-Z]{1,3} ?\d[\w.:/]*|[A-Z]\w*[_.]\w+|"
                       r"[KH#]\w*\d+)\"?\s*(?:;.*|//.*)?")
MOST_FILES = 3000   # a change with more files than this that must be looked into: the rest is not known
ROWS = (("Needs the engineer's attention", ("attention",)), ("Review questions", ("questions",)),
        ("Files not read", ("gaps", "not_read")), ("Files or parts read in part", ("gaps", "partly_read")),
        ("Safety-related items excluded", ("gaps", "safety_excluded")),
        ("Kinds of content never compared by Rungstone", ("gaps", "never_compared")),
        ("Textual POUs / routines changed", ("textual_routines_changed",)),
        ("Graphical POUs / routines changed", ("graphical_routines_changed",)),
        ("POUs / routines added", ("routines_added",)), ("POUs / routines removed", ("routines_removed",)),
        ("Tags added", ("tags_added",)), ("Tags removed", ("tags_removed",)), ("Tags changed", ("tags_changed",)),
        ("Data type changes", ("data_types_changed",)), ("Declarations changed", ("declarations_changed",)),
        ("Task changes", ("tasks_changed",)), ("I/O mapping changes", ("io_links_changed",)))
# what the accept-not-compared input can name, and what the summary and the log say about it
REASONS = {
    "outside": "Changed files outside the exports path look like PLC exports. They were not compared.",
    "safety": "Safety-related items changed. Rungstone does not compare their content.",
    "not-read": "Changed files, or parts of them, were not read or may be PLC exports, and were not compared.",
}
NO_CHANGE = "No PLC export changed, and nothing was compared."


def unquoted(text):
    """A document without its fenced code, code spans and tables: what is quoted there is part of the document."""
    text = re.sub(r"(?ms)^[ \t]*(```+|~~~+).*?^[ \t]*\1[`~]*[ \t]*$", "", text)
    text = re.sub(r"(?m)^[ \t]*\|.*\n[ \t]*\|[ \t:|-]+\|[ \t]*\n(?:[ \t]*\|.*(?:\n|\Z))*", "", text)
    return re.sub(r"(`+)[^`\n]+\1", "", text)


def text_kind(name, text):
    """PLC, OTHER or UNKNOWN for a text of a known type that no reader takes, by what is in it."""
    ext = os.path.splitext(name)[1].lower()
    if ext in DOCUMENT_EXT:
        # a document that is all code is not one
        rest = unquoted(text)
        text = rest if rest.strip() else text
    if ext in (".json", ".jsonl", ".ipynb"):
        text = text.replace("\\n", "\n").replace("\\r", "").replace("\\t", "\t").replace('\\"', '"') + "\n" + \
            re.sub(r'(?m)^[^\n]*?:\s*"', "", text)
    if PLC_LINE.search(text):
        return UNKNOWN
    lines = [l for l in text.splitlines() if l.strip()]
    return UNKNOWN if sum(1 for l in lines if LIST_LINE.fullmatch(l)) * 2 > len(lines) else OTHER


def is_python(text):
    """No PLC source is a Python program, so a file that is one may quote PLC code in its strings."""
    try:
        return bool(ast.parse(text).body)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False


def prose(text):
    """Whether most lines of a .txt are sentences or parts of them."""
    lines = [l for l in text.splitlines() if l.strip()]
    return sum(1 for l in lines if len(re.findall(r"(?<![\w.:%])[^\W\d_]{2,}(?![\w:%])", l)) > 3) * 2 >= len(lines)


def what_it_is(name, path, input_files):
    """PLC, OTHER or UNKNOWN for a file that was not compared: PLC when its name or its content says so, OTHER only
    when its type is one that holds no PLC code and its content agrees, UNKNOWN for everything else. path: a copy."""
    pp = input_files.pp
    base = os.path.basename(name)
    while os.path.splitext(base)[1].lower() in BACKUP_EXT:
        base = os.path.splitext(base)[0]
    ext = os.path.splitext(base)[1].lower()
    if BINARY_EXT.search(ext) or ext in pp.PLC_EXT and ext != ".xml":
        return PLC
    if not os.path.getsize(path):
        return OTHER
    with open(path, "rb") as f:
        head = f.read(64)
    if head.startswith(b"version https://git-lfs."):
        return UNKNOWN   # the content is not in this repository
    if MAGIC.match(head):
        return OTHER
    if zipfile.is_zipfile(path) and ext not in (".xlsx", ".xlsm"):
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                kind = z.read("mimetype")[:60] if "mimetype" in names and z.getinfo("mimetype").file_size < 100 else b""
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, KeyError):
            return UNKNOWN
        office = "[Content_Types].xml" in names and ("word/document.xml" in names or "ppt/presentation.xml" in names)
        return OTHER if office or kind.startswith(b"application/vnd.oasis.opendocument.text") else UNKNOWN
    # the reader for single files, on a copy without a name that says a type: the content alone decides
    bare = os.path.join(os.path.dirname(path), "bare" + (ext if ext in (".xlsx", ".xlsm") else ""))
    if bare != path:
        os.replace(path, bare)
    ignored, taken_as = input_files.content_class(bare)
    if ext in (".xlsx", ".xlsm"):
        return OTHER if ignored else UNKNOWN if "could not" in taken_as else PLC
    if ignored is False and taken_as in ("a binary file of an unknown type", "too large to tell what it holds",
                                         "a file whose content could not be told"):
        return UNKNOWN
    text = pp.read_text(bare)
    if ext in (".py", ".pyi") and is_python(text):
        return OTHER
    if not ignored:
        # a document or a program that quotes PLC code, or an export under a wrong name
        return OTHER if ext in DOCUMENT_EXT and quoted(text, input_files, bare) else PLC
    if ext == ".json" and not input_files.json_class(bare)[0]:
        return PLC
    if text.lstrip("\ufeff \t\r\n").startswith("<") and not (ext == ".php" and text.lstrip().startswith("<?php")):
        known = MARKUP.match(text) or MAVEN.match(text) or DOTNET.match(text)
        return text_kind(base, text) if known else UNKNOWN
    if ext in TEXT_EXT or TEXT_NAMES.fullmatch(base) or not ext and text.startswith("#!"):
        return text_kind(base, text)
    if ext == ".txt" and prose(text):
        return text_kind(base, text)
    return UNKNOWN


def quoted(text, input_files, path):
    """Whether what makes a document read as PLC source is quoted there."""
    rest = unquoted(text)
    if rest == text or not rest.strip():
        return False
    with open(path, "w", encoding="utf-8") as f:
        f.write(rest)
    return input_files.content_class(path)[0] and text_kind("x.md", rest) == OTHER


def not_taken(repo, base, head, exports, listed):
    """The changed files that what-changed did not compare or list: {"outside_exports": those outside the exports path
    that are PLC exports, "not_read": those that may be one, and those under the path under a name that is not
    compared, "no_plc_exports": the others}. listed: the paths the report has."""
    sys.path.insert(0, SCRIPTS)
    import diff_exports as de
    import input_files
    top = de.git(repo, "rev-parse", "--show-toplevel").decode().strip()
    inside = set(n for c in de.git_changes(top, base, head, [exports], wanted=bool) for n in c[1:] if n)
    safety = dict(de.safety_dirs(top, base), **de.safety_dirs(top, head))
    kinds = {rev: dict((e[0], e[1]) for e in de.tree_entries(top, rev)) for rev in (base, head)}
    looked = [0]

    def kind(rev, name):
        if de.in_safety(safety, name):
            return PLC
        entry = kinds[rev].get(name)
        if entry != "file":   # a link is not followed; a submodule's files are not in this checkout
            return PLC if entry == "link" and os.path.splitext(name)[1].lower() in input_files.pp.PLC_EXT else UNKNOWN
        looked[0] += 1
        if looked[0] > MOST_FILES:
            return UNKNOWN
        with tempfile.TemporaryDirectory(prefix="rungstone-outside-") as tmp:
            copy = de.git_write(top, rev, name, tmp)
            return what_it_is(name, copy, input_files) if copy else UNKNOWN
    out = {"outside_exports": [], "not_read": [], "no_plc_exports": []}
    for _, a, b in de.git_changes(top, base, head, [], wanted=bool):
        names = [(rev, n) for rev, n in ((base, a), (head, b)) if n and n not in listed]
        got = set((kind(rev, n), n in inside) for rev, n in names)
        if (PLC, False) in got:
            out["outside_exports"].append(b or a)
        elif any(k != OTHER for k, _ in got):
            out["not_read"].append(b or a)
        elif got:
            out["no_plc_exports"].append(b or a)
    return out


def safety_changed(gaps):
    """How many safety-related items changed, or may have. An item counts unless the report says it did not change."""
    same = ("; unchanged (content not compared)", "; present in both (not compared)")
    return len(set(g["what"] for g in gaps if g["kind"] == "safety_excluded" and not g["why"].endswith(same)))


def main(out, code, base, head, repo, exports, accepted):
    code, accepted = int(code), set(re.split(r"[\s,]+", accepted.strip())) & set(REASONS)
    text = ["## Rungstone what-changed: %s -> %s" % tuple(
        v[:12] if re.fullmatch(r"[0-9a-f]{40,64}", v) else "(not shown)" for v in (base, head)), ""]

    def done(code, coverage, passes, line):
        for name, lines in (("summary.md", text), ("step", [code, coverage, "pass" if passes else "fail", line])):
            with open(os.path.join(out, name), "w", encoding="utf-8") as f:
                f.write("".join("%s\n" % x for x in lines))
    try:
        with open(os.path.join(out, "what-changed.json"), encoding="utf-8") as f:
            r = json.load(f)
        s, gaps, files = r["summary"], r["gaps"], r["files"]
        read = set(x["path"] for x in r["inputs"] if x["status"] in ("read", "partly read"))
        compared = sum(1 for x in files if x["path"] in read)
        safety, nothing = safety_changed(gaps), r["coverage"]["status"] == "none"
        unread = sum(1 for g in gaps if g["kind"] in ("not_read", "partly_read", "changed_not_read"))
        parts = sum(1 for g in gaps if g["kind"] == "changed_not_read")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        text.append("**Exit code %d: this is not a finished comparison.** No report that can be counted was written: see "
                    "this step's log." % code)
        return done(code, "none", False, "rungstone what-changed exited with %d and wrote no report that can be counted "
                    "(2 usage, 3 input or nothing it can read, 4 network refused, 5 internal error)" % code)
    if code not in (0, 1) and not (code == 3 and nothing):
        text.append("**Exit code %d: this is not a finished comparison.** See this step's log." % code)
        return done(code, "none", False, "rungstone what-changed exited with %d (2 usage, 3 input, 4 network refused, "
                    "5 internal error)" % code)
    listed = set(p for x in files for p in (x["path"], x.get("old_path")) if p) | set(g["what"] for g in gaps)
    rest = not_taken(repo, base, head, exports, listed)
    with open(os.path.join(out, "not-compared.json"), "w", encoding="utf-8") as f:
        json.dump(rest, f, indent=1)
    maybe = len(rest["not_read"])

    why = [k for k, hit in (("outside", rest["outside_exports"]), ("safety", safety),
                            ("not-read", unread or maybe or r["coverage"]["status"] == "partial")) if hit]
    # the change holds no PLC export at all, as far as every changed file's type and content tell
    no_change = not files and not why and not nothing
    nothing = nothing or not compared
    coverage = "none" if nothing else "partial" if why else "complete"
    code = 0 if no_change else 3 if nothing else max(code, 1) if why else code
    # nothing analysed for a reason the input cannot name (no file that Rungstone takes is under the exports path)
    passes = not (set(why) - accepted) and (no_change or not (nothing and not why))
    if no_change:
        text += ["**%s** Every changed file is of a type that holds no PLC code, and its content agrees. This is no review of "
                 "any PLC code." % NO_CHANGE, ""]
    line = NO_CHANGE if no_change else {"none": "Nothing was analysed.", "partial": "Not everything was analysed.", "complete": ""}[coverage]
    if line and not no_change:
        text += ["**%s** An empty or short result here does not mean there is nothing to find." % line, ""]
        text += ["- %s%s" % (REASONS[k], " The workflow accepts this (`%s`)." % k if k in accepted else "") for k in why]
        text += [] if why else ["- No file that Rungstone compares is under the exports path."]
        text += ["", "The step passes only because the workflow accepts this. What was not compared still needs a review in "
                 "its own tool." if passes else "The step fails for this reason. What was not compared needs a review in its "
                 "own tool.", ""]
    text += ["Exit code %d. This summary shows counts only. The attention list, the review questions and everything under the "
             "exports path that could not be read or compared are in what-changed.md and what-changed.html in this run's "
             "artifact; not-compared.json there names the other changed files. The report describes the change; it "
             "does not say whether the change is right." % code, "", "| In the report | Count |", "|---|---|"]

    def n(keys):
        v = s
        for k in keys:
            v = v.get(k) if isinstance(v, dict) else None
        return v if isinstance(v, int) and not isinstance(v, bool) else "?"
    rows = [("No PLC export changed; nothing was compared" if no_change else "Changed export files compared", compared), ("Safety-related items changed, content not compared", safety),
            ("Changed parts of an export that Rungstone does not read", parts),
            ("PLC exports changed outside the exports path, not compared", len(rest["outside_exports"])),
            ("Other changed files that may be PLC exports, not compared", maybe),
            ("Other changed files, no PLC exports by type and content", len(rest["no_plc_exports"]))]
    text += ["| %s | %s |" % x for x in rows + [(label, n(keys)) for label, keys in ROWS]]
    done(code, coverage, passes, " ".join([line] + [REASONS[k] for k in why]).strip())


if __name__ == "__main__":
    main(*sys.argv[1:])
