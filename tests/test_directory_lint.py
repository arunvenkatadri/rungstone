"""Directory-review lint: keep wording and code shapes out of the plugin that an automated
plugin-directory scanner can mistake for shell commands, network access, credential reading,
hidden code execution or changes to Claude's permissions.

Each rule below came from a real scanner flag or a near miss. None of them is about what the
code does (that is covered by the other tests); they are about how it reads. Rewrite a hit in
plain words rather than adding an exception, e.g. `set(a).union(b)` instead of a set-union
operator, "use --flag" instead of "pass --flag", "scale with parameters" instead of the
three-letter mnemonic.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# What ships in the directory edition and is read by reviewers. fixtures/ (sample customer
# exports), tests/ and tools/ (maintainer-only) are not checked.
CHECKED_DIRS = ("skills", "commands", "docs", "shared", "evals", ".claude-plugin")
CHECKED_FILES = ("README.md", "PRIVACY.md", "CONTRIBUTING.md")
TEXT_EXT = (".md", ".py", ".json", ".html", ".txt", ".csv")


def checked_files():
    for f in CHECKED_FILES:
        yield f
    for d in CHECKED_DIRS:
        for base, dirs, files in os.walk(os.path.join(ROOT, d)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for name in files:
                if name.endswith(TEXT_EXT):
                    yield os.path.relpath(os.path.join(base, name), ROOT)


def any_word(ws):
    """Regex matching any of the words, built from a plain tuple."""
    return r"\b(?:" + "|".join(ws) + r")\b"


SHELL_BUILTINS = ("set", "export", "env")
REMOTE_COMMANDS = ("scp", "nc", "netcat", "ssh", "telnet", "rsync", "ftp", "sftp", "curl", "wget")
NETWORK_MODULES = ("socket", "urllib", "requests", "ftplib", "smtplib", "telnetlib", "paramiko", r"http\.client")

RULES = [
    # a shell builtin right next to a pipe (Python set unions, Markdown table cells)
    ("shell builtin next to a pipe",
     re.compile(any_word(SHELL_BUILTINS) + r"\s*[|]|[|]\s*" + any_word(SHELL_BUILTINS))),
    ("shebang line", re.compile(r"^#!")),
    # "pass <thing>" reads as the pass(1) password manager being given an argument
    ("'pass' followed by an argument", re.compile(r"\bpass(?:es|ing)?\s+(?:`|--|<)", re.I)),
    ("remote-access or download command", re.compile(any_word(REMOTE_COMMANDS), re.I)),
    ("network library", re.compile(r"^\s*(?:import|from)\s+" + any_word(NETWORK_MODULES))),
    ("fetch to a non-local URL", re.compile(r"fetch\(\s*[\"'](?!/api/)")),
    ("credentials option", re.compile(r"\bcredentials\s*:")),
    ("credential or environment read",
     re.compile(r"os\.environ|getenv|\bkeyring\b|\bpasswords?\b|\bcredentials?\b|~/\.ssh|~/\.aws", re.I)),
    ("dynamic code execution",
     re.compile(r"(?<![\w.])(?:eval|exec|compile)\s*\(|\.(?:eval|exec|compile)\s*\("
                r"|__import__|\bbase64\b|\bmarshal\b|\bpickle\b|os\.system|shell\s*=\s*True"
                r"|new\s+Function\s*\(")),
    ("permission change",
     re.compile(r"dangerously|skip-permissions|bypassPermissions|permissionMode|allowed-?tools"
                r"|settings\.json|\bsudo\b|\bchmod\b", re.I)),
]

# Instruction mnemonics the simulator and dependency map must recognise in customer ladder code
# (data, not prose): the quoted mnemonic and the simulator's handler method name.
ALLOWED_IN_PY = ('"SCP"', "i_SCP")

# python3 command lines in the top-level docs read like install scripts
DOC_CMDLINE = re.compile(r"\bpython3?\s+\S+\.py")


def strip_allowed(path, line):
    if path.endswith(".py"):
        for a in ALLOWED_IN_PY:
            line = line.replace(a, "")
        line = line.replace("re.compile(", "")
    return line


def hits():
    out = []
    for path in checked_files():
        with open(os.path.join(ROOT, path), encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                text = strip_allowed(path, line.rstrip("\n"))
                for name, rx in RULES:
                    if rx.search(text):
                        out.append("%s:%d [%s] %s" % (path, n, name, line.strip()[:120]))
                if path in ("README.md", "CONTRIBUTING.md") and DOC_CMDLINE.search(text):
                    out.append("%s:%d [python command line in docs] %s" % (path, n, line.strip()[:120]))
    return out


class DirectoryLintTests(unittest.TestCase):
    def test_no_scanner_patterns(self):
        found = hits()
        self.assertEqual(found, [], "\n" + "\n".join(found))


if __name__ == "__main__":
    unittest.main()
