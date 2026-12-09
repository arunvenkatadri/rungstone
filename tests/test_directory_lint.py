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
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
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


def load_build():
    spec = importlib.util.spec_from_file_location("build_directory", os.path.join(ROOT, "tools", "build_directory.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BUILD = load_build()
IMAGE_MAGIC = {".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
               ".gif": (b"GIF87a", b"GIF89a"), ".webp": (b"RIFF",)}
IMAGE_END = {".png": b"IEND\xaeB`\x82", ".jpg": b"\xff\xd9", ".jpeg": b"\xff\xd9", ".gif": b"\x3b"}
PLUGIN_ROOT_PATH = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]+)")
SKILL_DIR_PATH = re.compile(r"\$\{CLAUDE_SKILL_DIR\}/([\w./-]+)")


def ext(path):
    return os.path.splitext(path)[1].lower()


class DirectoryLintTests(unittest.TestCase):
    def test_no_scanner_patterns(self):
        found = hits()
        self.assertEqual(found, [], "\n" + "\n".join(found))


class DirectoryEditionTests(unittest.TestCase):
    """The files tools/build_directory.py ships must pass the directory's file rules without a
    review hold, because holds are refused outright for unverified organizations:
    https://claude.com/docs/plugins/pre-submission-checklist#files-in-the-plugin-folder"""

    @classmethod
    def setUpClass(cls):
        cls.files = BUILD.contents()

    def test_file_count(self):
        self.assertLessEqual(len(self.files), BUILD.MAX_FILES)

    def test_allowed_types(self):
        allowed = BUILD.TEXT_EXT + BUILD.IMAGE_EXT + BUILD.FONT_EXT
        bad = [p for p in self.files if not (ext(p) in allowed or os.path.basename(p) in BUILD.TEXT_NAMES)]
        self.assertEqual(bad, [], "outside the directory's allowed file list")

    def test_size_limits(self):
        for p, data in self.files.items():
            self.assertLessEqual(len(data), BUILD.MAX_ANY_BYTES, p)
            if ext(p) not in BUILD.IMAGE_EXT + BUILD.FONT_EXT:
                self.assertLessEqual(len(data), BUILD.MAX_TEXT_BYTES, "%s > 256 KiB" % p)

    def test_text_is_plain_text(self):
        for p, data in self.files.items():
            if ext(p) in BUILD.IMAGE_EXT + BUILD.FONT_EXT:
                continue
            data.decode("utf-8")  # raises on anything that is not UTF-8 text
            self.assertFalse(data.startswith(b"\xef\xbb\xbf"), "%s starts with a byte-order mark" % p)
            ctrl = [c for c in data if c < 32 and c not in (9, 10, 13)]
            self.assertEqual(ctrl, [], "%s has control bytes" % p)

    def test_type_sniffing_agrees(self):
        """libmagic must call every text file text and every image an image: a text file whose first
        bytes match a binary signature (a PROGRAM header once read as an archive) is held as a binary."""
        tool = shutil.which("file")
        if not tool:
            self.skipTest("no file(1) here")
        with tempfile.TemporaryDirectory() as tmp:
            BUILD.write_tree(tmp)
            paths = sorted(self.files)
            out = subprocess.run([tool, "-b", "-N", "--"] + paths, cwd=tmp, capture_output=True, text=True,
                                 check=True).stdout.splitlines()
        self.assertEqual(len(out), len(paths))
        for p, kind in zip(paths, out):
            if ext(p) in BUILD.IMAGE_EXT:
                self.assertIn(ext(p).lstrip(".").replace("jpg", "jpeg").upper(), kind.upper(), p)
            else:
                self.assertRegex(kind, r"\btext\b|^JSON\b", "%s sniffed as %r" % (p, kind))

    def test_images_complete(self):
        for p, data in self.files.items():
            e = ext(p)
            if e in IMAGE_MAGIC:
                self.assertTrue(data.startswith(IMAGE_MAGIC[e]), p)
                if e in IMAGE_END:
                    self.assertTrue(data.rstrip(b"\0").endswith(IMAGE_END[e]), "%s is truncated" % p)

    def test_images_only_in_readme_markdown(self):
        """Bundled images may be shown from the README with Markdown image syntax only, never named by a
        command, script, backticks or a code block."""
        images = [p for p in self.files if ext(p) in BUILD.IMAGE_EXT]
        for p, data in self.files.items():
            if ext(p) in BUILD.IMAGE_EXT:
                continue
            text = data.decode("utf-8")
            if p == "README.md":
                text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
            for img in images:
                self.assertNotIn(os.path.basename(img), text, "%s names bundled image %s" % (p, img))

    def test_no_hooks_or_local_mcp(self):
        self.assertFalse([p for p in self.files if p.startswith(("hooks/", "mcp/")) or p.endswith(".mcp.json")])
        if os.path.isdir(os.path.join(ROOT, "mcp")):
            return  # full edition: its manifest registers the historian; the directory builds from main
        m = json.loads(self.files[".claude-plugin/plugin.json"])
        self.assertFalse(set(m) & {"hooks", "mcpServers", "lspServers", "userConfig"})

    def test_plugin_is_complete(self):
        """Everything the plugin loads ships: every tracked skill and command file, and every path that a
        command or skill names under ${CLAUDE_PLUGIN_ROOT} or ${CLAUDE_SKILL_DIR}."""
        tracked = BUILD.tracked()
        for p in tracked:
            if p.startswith(("skills/", "commands/")) and "__pycache__" not in p:
                self.assertIn(p, self.files)
        for p in ("README.md", "LICENSE", ".claude-plugin/plugin.json"):
            self.assertIn(p, self.files)
        dirs = set()
        for f in self.files:
            while f:
                f = os.path.dirname(f)
                dirs.add(f)
        for p, data in self.files.items():
            if ext(p) not in (".md", ".py", ".json", ".html"):
                continue
            text = data.decode("utf-8")
            for ref in PLUGIN_ROOT_PATH.findall(text):
                ref = os.path.normpath(ref.rstrip("."))
                self.assertTrue(ref in self.files or ref.rstrip("/") in dirs, "%s: %s does not ship" % (p, ref))
            if p.startswith("skills/"):
                skill = "/".join(p.split("/")[:2])
                for ref in SKILL_DIR_PATH.findall(text):
                    ref = os.path.normpath(skill + "/" + ref.rstrip("."))
                    self.assertTrue(ref in self.files or ref.rstrip("/") in dirs, "%s: %s does not ship" % (p, ref))

    def test_readme_links_ship(self):
        text = self.files["README.md"].decode("utf-8")
        for target in re.findall(r"\]\(([^)#\s]+)\)", text):
            if "://" not in target and not target.startswith("mailto:"):
                self.assertIn(target, self.files, "README links to %s, which does not ship" % target)

    def test_shipped_text_has_no_scanner_patterns(self):
        """The same lint as above, on the shipped bytes (the README is rewritten at build time)."""
        found = []
        for p, data in self.files.items():
            if not p.endswith(TEXT_EXT):
                continue
            for n, line in enumerate(data.decode("utf-8").splitlines(), 1):
                text = strip_allowed(p, line)
                found += ["%s:%d [%s]" % (p, n, name) for name, rx in RULES if rx.search(text)]
        self.assertEqual(found, [], "\n" + "\n".join(found))


if __name__ == "__main__":
    unittest.main()
