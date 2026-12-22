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
CHECKED_DIRS = ("skills", "commands", "docs", "shared", "evals", ".claude-plugin", "editions")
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

# Exact lines allowed in one file, each with the reason. A hit is never reworded to slip past a rule; when the
# code really does what the rule describes and that is correct, it is listed here instead.
ALLOWED_LINES = {
    ("skills/rungstone-plc/scripts/git_safe.py", 'sysroot = os.environ.get("SYSTEMROOT")'):
        "Windows' system folder, which git.exe needs to start; not a credential; the only variable passed through "
        "to git; git_safe.py is not in the directory edition",
    ("skills/rungstone-plc/scripts/git_safe.py", 'TRANSPORTS = ("file", "git", "http", "https", "ssh", "ext", "fd")'):
        "git transport names, as data: each gets protocol.<name>.allow=never so git refuses it; nothing is run",
    ("docs/git-diff-review.md", '| Which files are part of the project, and libraries with their versions | `.plcproj` (folder mode reads only the files it lists; files in the folder it does not list are reported) | not in a PLCopen export |'):
        "a Markdown table cell ending in the noun 'export' (a PLCopen export file), not the shell builtin; docs/ "
        "is not part of the directory edition",
    ("skills/rungstone-plc/scripts/diff_exports.py",
     'prm = {key: {"old": pa.get(key), "new": pb.get(key)} for key in sorted(set(pa) | set(pb))'):
        "Python set union of two dicts' keys (set(...) | set(...)), not the shell builtin 'set' in a pipe; nothing "
        "is run; the .py scripts are not in the directory edition",
    ("skills/rungstone-plc/scripts/diff_exports.py",
     'out["project_settings_changed"] = sorted(k for k in set(a["settings"]) | set(b["settings"])'):
        "Python set union of two dicts' keys (set(...) | set(...)), not the shell builtin 'set' in a pipe; nothing "
        "is run; the .py scripts are not in the directory edition",
    ("skills/rungstone-plc/scripts/review_change.py",
     'return got | set(m.group(0) for m in DRIVE_ID_RE.finditer(e) if m.group(0).upper() not in DRIVE_WORDS)'):
        "Python set union of the names an expression reads (a block's unnamed pin kept whole, then the other "
        "names); not a shell pipe or the set builtin; nothing is run",
    ("skills/rungstone-plc/scripts/diff_exports.py", 'for k in sorted(set(a) | set(b), key=str.lower):'):
        "Python set union of two dicts' keys (set(...) | set(...)), not the shell builtin 'set' in a pipe; nothing "
        "is run; the .py scripts are not in the directory edition",
    ("docs/review-every-commit.md",
     "(`persist-credentials: false`; Rungstone also refuses a repository whose git config pulls in other files,"):
        "names the actions/checkout input of the example workflow (examples/ci/rungstone-what-changed.yml) that "
        "drops the token after checkout; nothing reads a credential; docs/ is not in the directory edition",
    ("skills/rungstone-plc/scripts/rung_page.py", "for k in set(pa) | set(pb):"):
        "Python set union of two elements' operand keys (set(...) | set(...)), not the shell builtin 'set' in a "
        "pipe; nothing is run; the .py scripts are not in the directory edition",
    ("docs/how-to/review-plc-changes-in-git.md",
     '| changed | Conv_Stop | controller | description: Conveyor stop PB (NC) -> Conveyor stop PB, normally closed |'):
        "output of `diff --git 14eca2f~1 14eca2f` pasted verbatim (tests/test_how_to.py checks it is still printed): "
        "the old text of a commit that spelled out NC as normally closed, a contact type, not the netcat command; "
        "docs/ is not in the directory edition",
    ("docs/how-to/review-plc-changes-in-git.md",
     '| changed | Stop_PB | controller | description: Stop pushbutton, wired NC -> Stop pushbutton, wired normally closed |'):
        "output of `diff --git 14eca2f~1 14eca2f` pasted verbatim (tests/test_how_to.py checks it is still printed): "
        "the old text of a commit that spelled out NC as normally closed, a contact type, not the netcat command; "
        "docs/ is not in the directory edition",
    ("docs/how-to/review-plc-changes-in-git.md",
     '- 8:       Stop_PB : Bool;       // was I:1/15 stop pushbutton (NC: TRUE = not pressed)'):
        "output of `diff --git 14eca2f~1 14eca2f` pasted verbatim (tests/test_how_to.py checks it is still printed): "
        "the old text of a commit that spelled out NC as normally closed, a contact type, not the netcat command; "
        "docs/ is not in the directory edition",
    ("docs/how-to/review-plc-changes-in-git.md",
     '- 4:     Stop_PB AT %IX0.1 : BOOL;      (* was Stop_PB, NC *)'):
        "output of `diff --git 14eca2f~1 14eca2f` pasted verbatim (tests/test_how_to.py checks it is still printed): "
        "the old text of a commit that spelled out NC as normally closed, a contact type, not the netcat command; "
        "docs/ is not in the directory edition",
    ("docs/use-your-own-bedrock.md",
     '1. **Sign in to AWS** the way your company does it. Claude Code "uses the default AWS SDK credential chain"'):
        "a verbatim quote from Claude Code's Amazon Bedrock page, telling the reader how Claude Code (not Rungstone) "
        "signs in to AWS; nothing in Rungstone reads a credential; docs/ is not in the directory edition",
    ("docs/use-your-own-bedrock.md",
     '- "the `/logout` command is unavailable since authentication is handled through AWS credentials"'):
        "a verbatim quote from Claude Code's Amazon Bedrock page on a feature that differs there; nothing in "
        "Rungstone reads a credential; docs/ is not in the directory edition",
    ("docs/review-ai-changes.md",
     "| Vendor and export | Textual logic | Graphical logic | Tags and data | Not read, or read in part |"):
        "Markdown table header: 'export' is a vendor's project export (the file the engineer saves from the "
        "editor), not the shell builtin; nothing is run; docs/ is not in the directory edition",
    ('skills/rungstone-plc/scripts/change_report.py',
     '# entity (&name; &#9166;), an e-mail autolink (x@y.z) and the automatic links http://, https://, ftp://, www.,'):
        "URL scheme names as data in the pattern (or its comment) that escapes them, so text from an export "
        "cannot become a link in the Markdown report or the draft; nothing is fetched or run; the .py scripts "
        "are not in the directory edition",
    ('skills/rungstone-plc/scripts/change_report.py',
     'r"|(?i:(?<![0-9a-z])(?:https?|ftp)(?=://))|(?i:(?<![0-9a-z])(?:mailto|xmpp)(?=:))"'):
        "URL scheme names as data in the pattern (or its comment) that escapes them, so text from an export "
        "cannot become a link in the Markdown report or the draft; nothing is fetched or run; the .py scripts "
        "are not in the directory edition",
    ('skills/rungstone-plc/scripts/changelog_draft.py',
     'AUTOLINK_RE = re.compile(r"(?i)(?<![0-9a-z])((?:https?|ftp)(?=://)|(?:mailto|xmpp)(?=:)|www(?=\\.))")'):
        "URL scheme names as data in the pattern (or its comment) that escapes them, so text from an export "
        "cannot become a link in the Markdown report or the draft; nothing is fetched or run; the .py scripts "
        "are not in the directory edition",
    ('skills/rungstone-plc/scripts/changelog_draft.py',
     '# automatic links GitHub makes without any markup: http://, https://, ftp://, www., mailto:, xmpp: (an e-mail'):
        "URL scheme names as data in the pattern (or its comment) that escapes them, so text from an export "
        "cannot become a link in the Markdown report or the draft; nothing is fetched or run; the .py scripts "
        "are not in the directory edition",
}

# python3 command lines in the top-level docs read like install scripts
DOC_CMDLINE = re.compile(r"\bpython3?\s+\S+\.py")


def strip_allowed(path, line):
    if (path.replace(os.sep, "/"), line.strip()) in ALLOWED_LINES:
        return ""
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


def ext(path):
    return os.path.splitext(path)[1].lower()


class DirectoryLintTests(unittest.TestCase):
    def test_allowed_lines_exist(self):
        """Each allow-listed line is still in its file and has a reason (a stale entry would mislead)."""
        for (path, line), reason in ALLOWED_LINES.items():
            self.assertTrue(reason)
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                self.assertIn(line, [x.strip() for x in f], path)

    def test_no_scanner_patterns(self):
        found = hits()
        self.assertEqual(found, [], "\n" + "\n".join(found))


class DirectoryEditionTests(unittest.TestCase):
    """The files tools/build_directory.py ships must pass the directory's file rules for an organization
    that isn't verified: anything outside them is refused, not held for review.
    https://claude.com/docs/plugins/pre-submission-checklist#files-in-the-plugin-folder"""

    ALLOWED_EXT = (".md", ".txt", ".json", ".yaml", ".yml", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico")
    IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico")
    TEXT_TOTAL_CAP = 450 * 1024  # the directory allows 500 KiB of non-image files; keep a margin

    @classmethod
    def setUpClass(cls):
        cls.files = BUILD.contents()

    def test_file_count(self):
        self.assertLessEqual(len(self.files), BUILD.MAX_FILES)

    def test_allowed_types(self):
        bad = [p for p in self.files if not (ext(p) in self.ALLOWED_EXT or os.path.basename(p) == "LICENSE")]
        self.assertEqual(bad, [], "outside the directory's allowed file list")
        self.assertFalse([p for p in self.files if ext(p) in (".py", ".html", ".htm", ".js", ".sh")])

    def test_size_limits(self):
        for p, data in self.files.items():
            self.assertLessEqual(len(data), BUILD.MAX_ANY_BYTES, p)
            if ext(p) not in self.IMAGE_EXT:
                self.assertLessEqual(len(data), BUILD.MAX_TEXT_BYTES, "%s > 256 KiB" % p)
        total = sum(len(d) for p, d in self.files.items() if ext(p) not in self.IMAGE_EXT)
        self.assertLessEqual(total, self.TEXT_TOTAL_CAP, "non-image files total %d bytes" % total)

    def test_build_validation_is_clean(self):
        self.assertEqual(BUILD.problems(self.files), [])

    def test_build_validation_catches_breaks(self):
        """problems() is what stops the workflow from pushing a bad branch: make sure it bites."""
        def broken(**extra):
            f = dict(self.files)
            f.update(extra)
            return BUILD.problems(f)
        self.assertTrue(broken(**{"skills/rungstone-plc/scripts/lint.py": b"x = 1\n"}))
        self.assertTrue(broken(**{"skills/x/app.html": b"<p>x</p>\n"}))
        self.assertTrue(broken(**{"skills/rungstone-plc/references/big.md": b"x" * 300 * 1024}))
        self.assertTrue(broken(**{"skills/rungstone-plc/SKILL.md": b"Run scripts/lint.py\n"}))

    def test_skills_name_no_scripts(self):
        """Every SKILL.md is the directory variant: it never sends Claude to a script, because none ship."""
        scripts = BUILD.script_names()
        skills = [p for p in self.files if p.endswith("/SKILL.md")]
        self.assertEqual(sorted(skills), sorted("skills/%s/SKILL.md" % s for s in BUILD.SKILLS))
        for p in skills:
            text = self.files[p].decode("utf-8")
            self.assertNotRegex(text, r"scripts/|python3?\s|CLAUDE_SKILL_DIR|CLAUDE_PLUGIN_ROOT|_shared/", p)
            named = [n for n in scripts if re.search(r"\b" + re.escape(n) + r"\b", text)]
            self.assertEqual(named, [], "%s names scripts that do not ship" % p)
            self.assertIn("not part of this skill", text, "%s must say the scripts are not part of it" % p)

    def test_no_script_paths_anywhere(self):
        for p, data in self.files.items():
            if ext(p) in self.IMAGE_EXT:
                continue
            text = data.decode("utf-8")
            self.assertNotRegex(text, r"<skill>/scripts/|\$\{CLAUDE_(?:SKILL_DIR|PLUGIN_ROOT)\}|python3 \S+\.py", p)

    def test_references_flag_full_edition_tools(self):
        """A reference that still names a script says, at the top, that the tool is not in this edition."""
        scripts = BUILD.script_names()
        for p, data in self.files.items():
            if "/references/" not in p or not p.endswith(".md"):
                continue
            text = data.decode("utf-8")
            if any(re.search(r"(?<![\w/])" + re.escape(n) + r"\b", text) for n in scripts):
                self.assertIn("**No scripts here.**", text.split("\n\n", 2)[1], p)

    def test_directory_skills_keep_the_rules(self):
        """The directory variants keep the frontmatter and the read-only and safety-exclusion rules of main's
        SKILL.md word for word, and the source-protection rule."""
        def rules(text):
            body = text.split("## Non-negotiable rules", 1)[1].split("\n## ", 1)[0]
            items = re.split(r"\n(?=\d+\. \*\*)", body)
            return {i.split(".", 1)[0].strip(): i.strip() for i in items if re.match(r"\s*\d+\. \*\*", i)}
        protect = ("**Never open, decrypt or work around source protection or know-how protection, and never "
                   "explain how to:** report a protected routine or block as \"cannot be read\" and stop there.")
        for s in BUILD.SKILLS:
            with open(os.path.join(ROOT, "skills", s, "SKILL.md"), encoding="utf-8") as f:
                main = f.read()
            ship = self.files["skills/%s/SKILL.md" % s].decode("utf-8")
            self.assertEqual(main.split("\n---\n", 1)[0], ship.split("\n---\n", 1)[0], "%s frontmatter" % s)
            m, d = rules(BUILD.reword(main)), rules(ship)
            for n in ("1", "2"):
                self.assertEqual(m[n], d[n], "%s rule %s differs from main (after reword)" % (s, n))
            self.assertIn(protect, ship, s)
            self.assertLessEqual(len(ship.splitlines()), 500, s)

    def test_text_is_plain_text(self):
        for p, data in self.files.items():
            if ext(p) in self.IMAGE_EXT:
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
            if ext(p) == ".ico":
                self.assertIn("icon", kind.lower(), p)
            elif ext(p) in self.IMAGE_EXT:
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
        """The skills-only edition: manifest, README, LICENSE, every skill with every reference doc main has,
        every reference path a SKILL.md names, and nothing from commands/, scripts/ or the workbench."""
        for p in ("README.md", "LICENSE", ".claude-plugin/plugin.json"):
            self.assertIn(p, self.files)
        for p in BUILD.tracked():
            if re.match(r"skills/[^/]+/references/", p):
                self.assertIn(p, self.files)
        self.assertFalse([p for p in self.files if p.startswith(("commands/", "shared/", "hooks/", "mcp/"))
                          or "/scripts/" in p])
        for p, data in self.files.items():
            if p.endswith("/SKILL.md"):
                skill = "/".join(p.split("/")[:2])
                for ref in re.findall(r"`(references/[\w./-]+)`", data.decode("utf-8")):
                    self.assertIn(skill + "/" + ref, self.files, "%s names %s, which does not ship" % (p, ref))

    def test_no_images(self):
        """No images or fonts ship: the scanner read a workbench screenshot's bytes as a download-and-run
        command, and then refused the icon as an image it can't check. Nothing may point at one either."""
        media = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg", ".bmp", ".tif", ".tiff",
                 ".woff", ".woff2", ".ttf", ".otf", ".eot")
        self.assertEqual([p for p in self.files if ext(p) in media], [])
        for p, data in self.files.items():
            text = data.decode("utf-8")
            self.assertNotRegex(text, r"!\[[^\]]*\]\(|<img\b|docs/(?:images|assets)/|icon\.png|rungstone-banner", p)
        for p in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"):
            m = json.loads(self.files[p])
            self.assertFalse([k for k in m if re.match(r"(?:icon|logo|image)", k)], p)
        self.assertTrue(BUILD.problems(dict(self.files, **{"x/icon.png": b"\x89PNG\r\n\x1a\n"})))

    def test_readme_banner_stays_on_main(self):
        """main's README opens with the banner image; the directory edition ships its own README, so neither the
        image nor any reference to it may reach the built tree."""
        banner = "docs/assets/rungstone-banner.png"
        self.assertTrue(os.path.isfile(os.path.join(ROOT, banner)))
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.assertEqual(f.readline().strip(), "![Rungstone](%s)" % banner)
        self.assertNotIn(banner, self.files)
        self.assertFalse([p for p in self.files if p.startswith("docs/")])
        for p, data in self.files.items():
            self.assertNotIn(b"rungstone-banner", data, p)
            self.assertNotIn(b"docs/assets", data, p)

    # What the portal's text check refuses ("Commands or web addresses in the plugin's text", "Files with commands
    # or web addresses"). The rules live in tools/build_directory.py (TEXT_RULES) so the build and
    # tools/check_directory_text.py apply the same ones.
    COMMAND_WORDS = BUILD.TEXT_RULES

    def test_listing_description_matches_these_skills(self):
        """plugin.json's description is the listing's short text: it may not promise verification or simulation
        results (there is no simulator here), and every other manifest field stays main's."""
        shipped = json.loads(self.files[".claude-plugin/plugin.json"])
        desc = shipped.pop("description")
        self.assertEqual(desc, BUILD.DESCRIPTION)
        self.assertNotIn("simulation", desc.lower())
        self.assertNotRegex(desc, r"(?i)\bverif")
        self.assertIn("traced by reading, not simulated or hardware-tested", desc)
        for rx in (self.DISTRIBUTION_WORDS, self.SETUP_WORDS):
            self.assertNotRegex(desc, rx)
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            main = json.load(f)
        main.pop("description")
        for key in ("hooks", "mcpServers", "lspServers", "userConfig"):  # full edition only, stripped by the build
            main.pop(key, None)
        self.assertEqual(shipped, main)

    def test_no_commands_or_addresses(self):
        """Only README.md may hold the repository link, plugin.json may hold its homepage/repository links, and
        LICENSE is exempt. Nothing else names README, so the README exception holds."""
        m = json.loads(self.files[".claude-plugin/plugin.json"])
        self.assertEqual(m.get("homepage"), BUILD.REPO)
        found = ["%s names README" % p for p, data in self.files.items()
                 if p not in ("README.md", "LICENSE") and "README" in data.decode("utf-8")]
        found += ["%s:%d [%s] %s" % (p, n, rule, line[:100]) for p, n, rule, line in BUILD.text_findings(self.files)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_check_script_agrees(self):
        """tools/check_directory_text.py finds nothing in the edition as built, and the build refuses a flagged line."""
        spec = importlib.util.spec_from_file_location("check_directory_text",
                                                      os.path.join(ROOT, "tools", "check_directory_text.py"))
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        self.assertEqual(check.BUILD.text_findings(self.files), [])
        flagged = dict(self.files, **{"skills/rungstone-plc/references/x.md": b"Run `openplc_check.py` first.\n"})
        self.assertTrue([b for b in BUILD.problems(flagged) if "script file name" in b])

    # The portal's "install" category flagged README.md, PRIVACY.md and all three SKILL.md files although none
    # said "install". These are the distribution and setup words that were removed. The likeliest trigger was
    # "Claude plugin directory", the one phrase in all five flagged files and in no unflagged reference.
    # DISTRIBUTION_WORDS must not appear in any Markdown file; SETUP_WORDS must not appear in the five flagged
    # files (the reference docs use some of them as plant terms: alarm load, Machine Edition, EN enable input).
    DISTRIBUTION_WORDS = (r"(?i)\b(?:plugins?|repository|repositories|homepage|open[ -]source|ships?|shipped"
                          r"|directory|marketplace|packages?|fetch\w*|download\w*|deploy\w*|claude"
                          r"|anthropic|install\w*|codex)\b")
    SETUP_WORDS = (r"(?i)\b(?:published|publish|editions?|available|add|adds|added|set up|setup|loads?|loaded"
                   r"|enabled?|enabling|connectors?|tools?|update[sd]?|get|gets|build|builds|version|versions|extensions?)\b")
    FLAGGED = ("README.md", "PRIVACY.md") + tuple("skills/%s/SKILL.md" % s for s in BUILD.SKILLS)

    def test_no_distribution_or_setup_words(self):
        found = []
        for p, data in self.files.items():
            if not p.endswith(".md"):
                continue
            text = data.decode("utf-8")
            if p == "README.md":
                text = text.replace(BUILD.REPO, "")
            rules = [("distribution", self.DISTRIBUTION_WORDS)]
            if p in self.FLAGGED:
                rules.append(("setup", self.SETUP_WORDS))
            for n, line in enumerate(text.splitlines(), 1):
                for name, rx in rules:
                    found += ["%s:%d [%s: %s] %s" % (p, n, name, m.group(0), line.strip()[:90])
                              for m in re.finditer(rx, line)]
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_command_words_bite(self):
        for sample in ("pip install x", "npm i", "curl -L x", "$TOKEN", "${HOME}", ".mcp.json", "see https://x.y",
                       "www.example.com", "me@example.com", "SessionStart", "CLAUDE.md", "--allowedTools",
                       "it&#39;s", "window.top", "${user_config.name}", "download it", "Installed",
                       # what the portal flagged in the refused 0.1.9 (f85906f)
                       "uploaded on its Programs page", "`openplc_check.py`", "`com.inductiveautomation.perspective`",
                       "DRAFT_screen_*.md/html", "`MSG.DN/.ER`", "meta.name", "with `--baseline`", "`broken_link`",
                       "a link in the chain", "[text](a target)", "[text][ref]", "<https://x.y>", "10.0.0.1"):
            self.assertTrue(any(re.search(rx, sample) for _, rx in self.COMMAND_WORDS), sample)
        for sample in ("the Claude plugin directory", "open source repository", "the plugin's homepage",
                       "skills-only edition", "deploy", "must be enabled"):
            self.assertTrue(re.search(self.DISTRIBUTION_WORDS, sample) or re.search(self.SETUP_WORDS, sample), sample)

    def test_links_are_plain(self):
        """Links are plain [text](target): no reference-style links, autolinks or HTML anchors."""
        for p, data in self.files.items():
            if p.endswith(".md"):
                self.assertNotRegex(data.decode("utf-8"), r"\]\[[^\]]*\]|^\s*\[[^\]]+\]:\s|<https?:|<a\s", p)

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
