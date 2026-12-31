"""Writes the job summary of the Rungstone GitHub Action and says whether its step passes. run.sh calls it after
what-changed; docs/review-every-commit.md describes the outcomes.

    python3 -I action_summary.py REPORT_FOLDER EXIT_CODE BASE HEAD REPOSITORY EXPORTS ACCEPTED

The summary is fixed text and numbers. It holds no text from the exports (no names, comments or messages), so nothing in
an export can change what it says. The words and exit codes are the command line's (docs/no-ai-mode.md): 3 and
"Nothing was analysed", at least 1 and "Not everything was analysed". REPORT_FOLDER/step holds the result for run.sh:
the exit code, the coverage, pass or fail, and one line for the log.
"""
import json
import os
import re
import sys
import tempfile

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills", "rungstone-plc", "scripts")
BINARY_EXT = re.compile(r"\.(acd|rss|z?ap\d\d(_\d)?|project|s7p|sal|tsc)$", re.I)   # vendor projects and TwinSAFE files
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
    "no-change": "No PLC export under the exports path changed between the two commits, so there was nothing to compare.",
    "outside": "Changed files outside the exports path look like PLC exports. They were not compared.",
    "safety": "Safety-related items changed. Rungstone does not compare their content.",
    "not-read": "Changed files, or parts of them, were not read, so they were not compared.",
}


def outside(repo, base, head, exports):
    """(changed files outside the exports path that look like PLC exports, the other changed files outside it)"""
    sys.path.insert(0, SCRIPTS)
    import diff_exports as de
    import input_files
    pp = input_files.pp
    top = de.git(repo, "rev-parse", "--show-toplevel").decode().strip()
    inside = set(n for c in de.git_changes(top, base, head, [exports], wanted=bool) for n in c[1:] if n)
    safety = dict(de.safety_dirs(top, base), **de.safety_dirs(top, head))
    kinds = {rev: dict((e[0], e[1]) for e in de.tree_entries(top, rev)) for rev in (base, head)}

    def plc(rev, name, tmp):
        if de.in_safety(safety, name) or BINARY_EXT.search(name) or kinds[rev].get(name) not in ("file", "link"):
            return True   # the last: a submodule, whose files are not in this checkout
        ext = os.path.splitext(name)[1].lower()
        copy = []

        def content():
            copy[:] = [de.git_write(top, rev, name, tmp)]
            return copy[0]
        ignored, taken_as = input_files.file_class(name, content)
        if ext == ".xml" and not ignored and content():
            pr = pp._parse_file(copy[0], pp.Ctx([]))
            # XML that is whole and has another program's root; XML that is cut off may be an export
            return pr.get("format") != "unknown-xml" or "XML parse error" in " ".join(pr.get("warnings") or [])
        if ext in pp.PLC_EXT:
            return True
        # neither a source file of another program nor a table without tags or addresses looks like an export
        return not ignored and (ext in input_files.SNIFFED_EXT + (".json",)) and taken_as != input_files.NO_READER[3]
    like, other = [], []
    with tempfile.TemporaryDirectory(prefix="rungstone-outside-") as tmp:
        for _, a, b in de.git_changes(top, base, head, [], wanted=bool):
            names = [(rev, n) for rev, n in ((base, a), (head, b)) if n and n not in inside]
            if names:
                hit = any(plc(rev, n, os.path.join(tmp, rev)) for rev, n in names)
                (like if hit else other).append(b or a)
    return like, other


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
    like, other = outside(repo, base, head, exports)
    with open(os.path.join(out, "outside-exports.json"), "w", encoding="utf-8") as f:
        json.dump({"look_like_plc_exports": like, "other": other}, f, indent=1)

    why = [k for k, hit in (("no-change", not files and not safety and not unread and not nothing), ("outside", like),
                            ("safety", safety), ("not-read", unread or r["coverage"]["status"] == "partial")) if hit]
    nothing = nothing or not compared
    coverage = "none" if nothing else "partial" if why else "complete"
    code = 3 if nothing else max(code, 1) if why else code
    # nothing analysed for a reason the input cannot name (no file that Rungstone takes is under the exports path)
    passes = not (set(why) - accepted) and not (nothing and not why)
    line = {"none": "Nothing was analysed.", "partial": "Not everything was analysed.", "complete": ""}[coverage]
    if line:
        text += ["**%s** An empty or short result here does not mean there is nothing to find." % line, ""]
        text += ["- %s%s" % (REASONS[k], " The workflow accepts this (`%s`)." % k if k in accepted else "") for k in why]
        text += [] if why else ["- No file that Rungstone compares is under the exports path."]
        text += ["", "The step passes only because the workflow accepts this. What was not compared still needs a review in "
                 "its own tool." if passes else "The step fails for this reason. What was not compared needs a review in its "
                 "own tool.", ""]
    text += ["Exit code %d. This summary shows counts only. The attention list, the review questions and everything under the "
             "exports path that could not be read or compared are in what-changed.md and what-changed.html in this run's "
             "artifact; outside-exports.json there names the changed files outside it. The report describes the change; it "
             "does not say whether the change is right." % code, "", "| In the report | Count |", "|---|---|"]

    def n(keys):
        v = s
        for k in keys:
            v = v.get(k) if isinstance(v, dict) else None
        return v if isinstance(v, int) and not isinstance(v, bool) else "?"
    rows = [("Changed export files compared", compared), ("Safety-related items changed, content not compared", safety),
            ("Changed parts of an export that Rungstone does not read", parts),
            ("Changed files outside the exports path that look like PLC exports, not compared", len(like)),
            ("Other changed files outside the exports path, not compared", len(other))]
    text += ["| %s | %s |" % x for x in rows + [(label, n(keys)) for label, keys in ROWS]]
    done(code, coverage, passes, " ".join([line] + [REASONS[k] for k in why]).strip())


if __name__ == "__main__":
    main(*sys.argv[1:])
