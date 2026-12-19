"""Experimental draft writers, reached only through the command line:

  python3 -m rungstone experimental-l5x-rungs ...
  python3 -m rungstone experimental-plcopen ...

They live here, outside skills/, so that no packaged skill edition (the plugin's skills, the .skill files, the
Codex and Grok packages, the directory edition) carries them and no assistant running a skill can find or run them.
tests/test_packages.py fails if a writer appears in any of those.

Every file they write is an untested draft for an engineer to review.

Release split: the round trips (l5x_rungs.py, plcopen.py) can be released as experimental commands. The modes
that write from a model (l5x_rungs_new.py, plcopen_new.py) are DRAFT_ONLY: a release leaves those two files out,
and the command line then offers no `new` mode (tests/test_cli.py checks this).
"""

DRAFT_ONLY = ("l5x_rungs_new", "plcopen_new")

# The draft marker every written POU or rung carries in its comment or documentation, so that it survives import into
# the engineer's project: the logic is untouched, and the identity checks strip exactly this string and nothing else.
DRAFT_MARKER = ("UNTESTED DRAFT produced by Rungstone. It has not been imported or tested. "
                "For an engineer to review.")


def mark(comment):
    """A comment with the marker as its own first line (the marker alone when there was no comment)."""
    return DRAFT_MARKER if not comment else DRAFT_MARKER + "\n" + comment


def strip_marker(comment):
    """The comment as it was before mark(): exactly the marker line removed, anything else returned unchanged."""
    if comment == DRAFT_MARKER:
        return None
    if comment and comment.startswith(DRAFT_MARKER + "\n"):
        return comment[len(DRAFT_MARKER) + 1:]
    return comment


def printable(text):
    """text with control and format characters (an ANSI escape, a right-to-left override) written as escapes, so a
    name taken from an export cannot rewrite the terminal; newlines and tabs are kept."""
    import unicodedata
    out = []
    for ch in str(text):
        if ch in "\n\t" or not unicodedata.category(ch).startswith("C"):
            out.append(ch)
        else:
            out.append(ch.encode("unicode_escape").decode("ascii"))
    return "".join(out)


def sha256_of(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()
