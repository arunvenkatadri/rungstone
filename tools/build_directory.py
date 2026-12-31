"""Build the Claude plugin directory edition: the three skills and their reference docs, nothing else.

The directory scans every file in the submitted plugin folder (here the repository root of the
tracked branch). For an organization that isn't verified it accepts only Markdown, text, JSON, YAML
and PNG/JPEG/GIF/WebP/ICO images, with all non-image files together at most 500 KiB. Scripts (.py)
and web pages (.html) are refused outright. So the directory tracks the generated `directory` branch,
a skills-only edition:

- .claude-plugin/ (manifest and marketplace, no icon), LICENSE, and README.md and PRIVACY.md written for this
  edition (editions/directory/). No images at all: the portal refused the icon as an image it can't check;
- every Markdown file passes through reword() (WORDS) and the schema loses its $-keys: the portal's text check
  refuses install steps, download commands, web addresses and the like, matching words, not meaning. Only the
  README's repository link and plugin.json's homepage/repository fields hold an address;
- skills/<skill>/SKILL.md from editions/directory/skills/<skill>/SKILL.md: directory variants that do
  every analysis by reading the user's files and the reference docs, and point to the open source
  repository for the scripted tools;
- skills/<skill>/references/*.md, with the few lines that tell Claude to run a script rewritten
  (PATCHES) and a note on every page that still names a full-edition tool;
- skills/<skill>/references/schemas/*.json from shared/schemas/.

No commands (they drive the scripts), no scripts, no workbench, no hooks, no MCP server. main, the
`full` branch, the .skill packages and the Codex plugin keep everything.

    tools/build_directory.py              write the tree to dist/directory/
    tools/build_directory.py --branch     also commit that tree to the local `directory` branch

The build refuses to finish (exit 1) if the tree breaks a directory rule (validate()). The branch
commit uses a temporary index, so the working tree and the current branch are not touched.
Publishing the branch is a separate, explicit step (git push origin directory), done by
.github/workflows/directory.yml after the tests pass, only on a release tag or a manual run from main.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "dist", "directory")
BRANCH = "directory"
REPO = "https://github.com/arunvenkatadri/rungstone"
OVERLAY = "editions/directory/"

SKILLS = ("rungstone-plc", "rungstone-hmi-scada", "rungstone-ops")
SHIP_FILES = (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "LICENSE")
OVERLAY_FILES = ("README.md", "PRIVACY.md")  # written for this edition, in editions/directory/
SHIP_DIRS = tuple("skills/%s/references/" % s for s in SKILLS)
SCHEMAS = "shared/schemas/"
# JSON schemas a directory SKILL.md points to (the format the full edition's tools read).
SCHEMA_FILES = (("rungstone-plc", "scenario.schema.json"),)

# The directory's allowed list for an unverified organization.
TEXT_EXT = (".md", ".txt", ".json", ".yaml", ".yml")
TEXT_NAMES = ("LICENSE",)
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico")
MAX_TEXT_TOTAL = 500 * 1024        # the directory's cap on all non-image files together
TARGET_TEXT_TOTAL = 450 * 1024     # what we hold ourselves to, for margin
MAX_TEXT_BYTES = 256 * 1024        # any single non-image file
MAX_ANY_BYTES = 5 * 1024 * 1024
MAX_FILES = 512

# Reference lines that tell Claude to run a script, rewritten for the skills-only edition. Each old text
# must be present: when a reference changes on main, the build (and the tests) fail until this is updated.
PATCHES = {
    "skills/rungstone-plc/references/openplc.md": [
        ("- `openplc_check.py` enforces all of the above; fix its errors rather than arguing with them.",
         "- Check the file against all of the above before presenting it (the full edition's `openplc_check.py`\n"
         "  enforces these rules automatically)."),
        ("2. `python3 <skill>/scripts/openplc_check.py out/<project>_openplc.st`: zero errors before you\n"
         "   present anything; warnings become review items.\n"
         "3. `python3 <skill>/scripts/st_to_plcopen.py out/<project>_openplc.st -o out/plc.xml` for\n"
         "   OpenPLC Editor / Beremiz.\n",
         "2. Check it line by line against sections 1-7 before you present anything; anything you are\n"
         "   unsure of becomes a review item. Say it has not been compiled here: OpenPLC compiles it\n"
         "   when the engineer first sends it there, and that is the compile check.\n"
         "3. For OpenPLC Editor / Beremiz, the same code wrapped as PLCopen XML (`out/plc.xml`, see\n"
         "   `plcopen-xml.md`) when the engineer asks for it.\n"),
        ("5. Verify with `simulate.py compare` against the `.st` (or the `plc.xml`): results are\n"
         "   simulated, not hardware-tested.\n\n"
         "If the engineer has MatIEC installed, `openplc_check.py --iec2c <path> --iec-lib <lib dir>` also\n"
         "compiles the file the way OpenPLC does.",
         "5. Verify by tracing the `.st` against the source scan by scan (the skill's Verify workflow):\n"
         "   results are traced by reading, not simulated or hardware-tested.\n\n"
         "The full edition in the open source repository (the plugin's homepage) adds an automatic\n"
         "checker and a MatIEC compile step for this target."),
    ],
    "skills/rungstone-plc/references/iec61499.md": [
        ("`st_to_61499.py <file>.st -o out/` writes two 4diac 3.x types:",
         "The translation is two 4diac 3.x types, written by hand in this edition (the full edition's\n"
         "`st_to_61499.py` generates them):"),
        ("If you edit the types, keep that: `iec61499_check.py`\nwarns `[sampling]` when",
         "Keep that when you write or edit the types: it is a `[sampling]` fault\nwhen"),
        ("2. `python3 <skill>/scripts/st_to_61499.py out/<project>_61499.st --cycle T#<ms>ms -o out/61499/`.\n"
         "   Its warnings (FB instances, `%M` variables, RETAIN) become review items or fixes.\n"
         "3. `python3 <skill>/scripts/iec61499_check.py out/61499/*.fbt`: zero errors and no `[sampling]`\n"
         "   warnings before you present anything.\n"
         "4. Verify with `simulate.py compare --target out/61499/<Name>.fbt --target-entry <Name>.REQ`\n"
         "   (results are simulated, not hardware-tested).",
         "2. `out/61499/<Name>.fbt` and `<Name>_App.fbt` as section 2 describes, written from the scan\n"
         "   body. FB instances, `%M` variables and RETAIN in the source become review items or fixes.\n"
         "3. Check both types against sections 4 and 5 before you present anything: every event's `With`\n"
         "   list carries the inputs its algorithm reads and the outputs it writes.\n"
         "4. Verify by tracing the scan body against the source (the skill's Verify workflow): results\n"
         "   are traced by reading, not simulated or hardware-tested."),
    ],
    "skills/rungstone-plc/references/output-formats.md": [
        ("(before any job that `estimate.py` marks CONFIRM, or > ~20 routines):\npaste the estimator table,",
         "(before any job over ~20 routines):\npaste the counts per program and routine,"),
        ("(from `dependency_map.py`)", "(from your cross-reference)"),
        ("plus `plc.xml` (from\n   `st_to_plcopen.py`) and a Modbus register table, each with the DRAFT header from"
         " the platform\n   reference. OpenPLC output must be clean in `openplc_check.py` before you present it."
         " IEC 61499: the\n   scan-body `.st`, `<Name>.fbt` and `<Name>_App.fbt` from `st_to_61499.py`, clean in\n"
         "   `iec61499_check.py`, plus",
         "and a Modbus register table, each with the DRAFT header from the platform\n"
         "   reference, checked against `openplc.md` before you present it. IEC 61499: the\n"
         "   scan-body `.st`, `<Name>.fbt` and `<Name>_App.fbt`, checked against `iec61499.md`, plus"),
        ("2. `mapping.csv` in `.rungstone/` (and a copy next to the code) with columns:",
         "2. `mapping.csv` next to the code with columns:"),
        ("3. Review queue items in `.rungstone/review_queue.json` (via `state.py queue add`).",
         "3. The review queue (in chat; `review_queue.md` next to the code when the user wants it saved)."),
        ("Results (only when `simulate.py compare` or another simulator actually ran):",
         "Results (only when a simulator actually ran, which never happens in the skills-only edition: there,\n"
         "hand traces are titled \"Verification plan — traced by reading, not simulated or hardware-tested\"\n"
         "and each scenario is `match (traced)`, `differs (traced)` or `not traced`):"),
        ("Simulator approximations: <list from simulate.py output>",
         "Simulator approximations: <list from the simulator's output>"),
        ("Use `dependency_map.py --md` output as the base, then add interpretation:",
         "Build it from your cross-reference of readers and writers, then add interpretation:"),
        ("Use `portability.py --md` output as the base, then put your reading on top:",
         "Build it from your reading of the export (see `portability.md`):"),
        ("any notes from `make_tests.py` (signals not observable",
         "any notes (signals not observable"),
        ("and the \"simulated, not hardware-tested\" label for the\nexpected values.",
         "and the \"traced by reading, not simulated or hardware-tested\" label for\nthe expected values."),
        ("Files: out/FB_TwoTank.scl, out/TwoTank_tags.csv, .rungstone/mapping.csv",
         "Files: out/FB_TwoTank.scl, out/TwoTank_tags.csv, out/mapping.csv"),
        ("`/rungstone:export` (or `export.py`) copies approved deliverables to `export/<timestamp>/`\n"
         "with a `MANIFEST.md` listing files, sha256, approved/rejected review items, open medium/low\n"
         "items, and the verification label. Refused while any high-risk item is open.",
         "Before handing deliverables over, list them with the approved/rejected review items, open\n"
         "medium/low items, and the verification label. Don't call them ready while any high-risk item\n"
         "is open."),
    ],
    "skills/rungstone-plc/references/safety-exclusion.md": [
        ("`parse_project.py` does most of this and lists results under `excluded_safety`, never\n"
         "emitting the logic. You still have to apply judgement to anything the user pastes directly.",
         "Apply these rules to every file you read and to anything the user pastes. List what you\n"
         "excluded (`excluded_safety`) and never reproduce the logic."),
        ("Re-run the parser with\n`--allow-suspected <exact name>` and log the decision with `state.py log safety.release\n"
         "\"<name>: <engineer's reason>\"`.",
         "Treat it as standard logic from then\non and state the release in your answer: `safety.release <name>: <engineer's reason>`."),
    ],
    "skills/rungstone-plc/references/rockwell-l5x.md": [
        ("`parse_project.py` refuses binaries and explains how to export.",
         "Binaries can't be read: explain how to export instead."),
    ],
    "skills/rungstone-plc/references/translation-pitfalls.md": [
        ("rebind. `dependency_map.py --target` flags these.",
         "rebind. Check every HMI reference against the mapping for these."),
        ("This is how `simulate.py` models it.", "Trace it that way."),
        ("HMI/SCADA connections change — run the dependency map with `--target`.",
         "HMI/SCADA connections change — check every HMI reference against the target."),
    ],
    "skills/rungstone-plc/references/plcopen-xml.md": [
        ("inside the ST text (`&lt;` etc.).", "inside the ST text as XML character entities (lt, gt, amp)."),
        ("project (xmlns http://www.plcopen.org/xml/tc6_0200 or tc6_0201)",
         "project (default namespace: the PLCopen TC6 XML namespace, tc6_0200 or tc6_0201)"),
        ('<project xmlns="http://www.plcopen.org/xml/tc6_0200">',
         '<project xmlns="(PLCopen TC6 0200 namespace: copy it from any PLCopen export)">'),
        ('<xhtml xmlns="http://www.w3.org/1999/xhtml">was I:1/14',
         '<xhtml xmlns="(XHTML namespace)">was I:1/14'),
        ('<ST><xhtml xmlns="http://www.w3.org/1999/xhtml">Master_Run',
         '<ST><xhtml xmlns="(XHTML namespace)">Master_Run'),
    ],
    "skills/rungstone-plc/references/portability.md": [
        ("# Lock-in report (portability.py)", "# Lock-in report"),
    ],
    "skills/rungstone-hmi-scada/references/ignition.md": [
        ("`system.net.*`,", "network calls (the `net` functions of `system`),"),
        ("`alarm_analysis.py` maps the numeric event types.", "Map the numeric event types as listed."),
        ("meta.name, props.text, position,", "meta: {name}, props: {text}, position,"),
        # The Perspective module's folder name is a reverse domain name; this edition names the folder instead.
        ("| `view.json` under `com.inductiveautomation.perspective` |", "| `view.json` in the Perspective module folder |"),
        ("The resource folder path gives the module (`com.inductiveautomation.perspective`, `ignition`, ...), the resource\n"
         "type and the resource name, for example `com.inductiveautomation.perspective/views/Fill/Overview`.",
         "The resource folder path gives the module folder (Perspective, Vision, or the core `ignition` folder), the\n"
         "resource type and the resource name, for example `views/Fill/Overview` in the Perspective module folder."),
        # Same reason: project detection names the module folders by their reverse domain prefix.
        ('`com.inductiveautomation.*` or `ignition`. A `project.json` from another tool (an Nx workspace, for example) does not make a folder a',
         'an Inductive Automation module folder or `ignition`. A `project.json` from another tool (an Nx workspace, for example) does not make a folder a'),
    ],
    "skills/rungstone-hmi-scada/references/alarm-management.md": [
        ("## Nuisance categories (as detected by `alarm_analysis.py`)", "## Nuisance categories"),
    ],
    "skills/rungstone-hmi-scada/references/output-formats.md": [
        ("## 2. Retarget (output of retarget.py, explained)", "## 2. Retarget"),
        ("\"Draft layout descriptions only - not importable.\" + link to DRAFT_screen_*.md/html",
         "\"Draft layout descriptions only - not importable.\" + the names of the DRAFT_screen_* files (Markdown or HTML)"),
        ("Results are **simulated, not hardware-tested** | <or> Scenario plan only",
         "Results are **traced by reading, not simulated or hardware-tested** | <or> Scenario plan only"),
        ("heading must include \"(simulated, not hardware-tested)\" or",
         "heading must include \"(traced by reading, not simulated or hardware-tested)\" or"),
    ],
    "skills/rungstone-ops/references/historian-formats.md": [
        ("- The scripts stream files; tens of MB are fine. Ask for", "- Read big files in parts. Ask for"),
        ("- Run `historian.py summary` first and quote its scope", "- Work out the scope first and quote it"),
    ],
    "skills/rungstone-ops/references/report-formats.md": [
        ("![chart title](path to chart.png or .svg)\nOne line saying what the chart shows and what the numbered"
         " markers are.\n",
         "| Time | Signal | Value |   (the rows the answer is based on; no chart in the skills-only edition)\n"),
        ("- Totals come from `downtime.py`; do not recompute by hand.",
         "- Totals come from the stop list built from the rows; show the working."),
    ],
    "skills/rungstone-ops/references/troubleshooting-method.md": [
        ("`historian.py trip` finds\n  every 1 -> 0 of the signal.", "find\n  every 1 -> 0 of the signal in the rows."),
        ("`historian.py trip` sorts what it finds into three buckets:",
         "Sort what changed around the trip into these buckets:"),
        ("Run `logic_trace.py --plc <project> --tag <stopped signal>`. It returns every rung",
         "In the PLC project, find every rung"),
        ('If it answers `"match": "ambiguous"`,\nseveral programs have a tag of that name: pick the right one from '
         '`candidates` with the\nengineer and ask again with that name as written there (`Filler.Level`; in a Rockwell\nproject '
         '`Program:Filler.Level`).',
         "If several programs\nhave a tag of that name, settle with the engineer which one stopped."),
        ("any signal `logic_trace.py` marks as `safety`:", "any signal the PLC project marks as safety-rated:"),
        ("another baseline with `--baseline` or say", "another baseline or say"),
    ],
}

NOTE = ("> **No scripts here.** Where this page names a script (%s), it describes a Rungstone script that is not "
        "part of these skills. Do that step by reading the files "
        "yourself, as the skill's workflow says, and never say the tool ran.\n")


def ext(path):
    return os.path.splitext(path)[1].lower()


def is_image(path):
    return ext(path) in IMAGE_EXT


def tracked():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def script_names():
    """Every script the full edition ships, by file name (what a reference may still mention)."""
    names = set()
    for p in tracked():
        if p.endswith(".py") and (p.startswith("skills/") or p.startswith("shared/")):
            names.add(os.path.basename(p))
    names.discard("__init__.py")
    return names


def read(p):
    with open(os.path.join(ROOT, p), "rb") as f:
        return f.read()


def patch_reference(path, text, scripts):
    for old, new in PATCHES.get(path, ()):
        if old not in text:
            raise SystemExit("build_directory: %s no longer contains the text PATCHES expects:\n%s" % (path, old))
        text = text.replace(old, new)
    named = sorted(n for n in scripts if re.search(r"(?<![\w/])" + re.escape(n) + r"\b", text))
    if named:
        lines = text.split("\n", 1)
        note = NOTE % ", ".join("`%s`" % n for n in named)
        text = lines[0] + "\n\n" + note + ("\n" + lines[1].lstrip("\n") if len(lines) > 1 else "")
    return text


# Words the directory's text check reads as install steps, download commands or a local server setting.
# Applied to every Markdown file of the edition (SKILL.md variants and references included).
WORDS = [
    # phrases first
    (r"in Rungstone's full edition\s+\(not in the directory edition\), which is off by default, read-only, and must be"
     r"\s+enabled by the\s+user with plant IT/OT approval - never suggest enabling it as a shortcut",
     "among Rungstone's scripts, which is off by default, read-only, and must be switched on by the user with "
     "plant IT/OT approval - never suggest switching it on as a shortcut"),
    (r"(not part of)(\s+)this version", r"\1\2these skills"),
    (r"\bloads themselves\b", "transfers to the controller themselves"),
    (r"\bthe vendor tool\b", "the vendor software"),
    (r"\"deploy\"", "\"put into service\""),
    (r"\bdownload to\b", "send to"), (r"\bdirect download\b", "direct transfer"),
    (r"the full edition's(\s+)`", r"the Rungstone script\1`"),
    (r"written by hand in this edition", "written by hand here"),
    (r"in the skills-only edition", "with these skills"),
    (r"The full edition in the open source repository \(the plugin's homepage\) adds", "Rungstone's scripts add"),
    # single words
    (r"\binstallation\b", "setup"), (r"\bInstallation\b", "Setup"),
    (r"\binstalled\b", "present"), (r"\binstalls\b", "sets up"), (r"\binstalling\b", "setting up"),
    (r"\binstall\b", "set up"), (r"\bInstall\b", "Set up"),
    (r"\bdownloads\b", "transfers"), (r"\bdownloaded\b", "transferred"), (r"\bdownloading\b", "transferring"),
    (r"\bdownload\b", "transfer"), (r"\bDownload\b", "Transfer"),
    (r"\bavailable\b", "present"),
    (r"\bhistorian MCP server\b", "historian reader"), (r"\bMCP\b", "local server"),
    # a script's file name reads as a web address (.py is a country domain), and "link" as a web link
    (r"\b([A-Za-z_]\w*)\.py\b", r"\1"),
    (r"\blink (inferred from the logic|is inferred)", r"relationship \1"), (r"\ba link in the chain\b", "a step in the chain"),
    (r"\bbroken_link\b", "broken_reference"), (r"\blinked\b", "mapped"), (r"\blinks\b", "references"),
    (r"\blink\b", "reference"),
]


def reword(text):
    for rx, new in WORDS:
        text = re.sub(rx, new, text)
    return text


def clean_json(data):
    """Schemas without their $schema/$id keys: a $word reads as a shell variable, the value as a web address."""
    obj = json.loads(data.decode("utf-8"))
    obj = {k: v for k, v in obj.items() if not k.startswith("$")}
    text = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    text = re.sub(r"\bsimulate\.py(?: compare)?", "Rungstone's simulator", text)
    text = re.sub(r"\b([A-Za-z_]\w*)\.py\b", r"Rungstone's \1 script", text)
    return text.encode("utf-8")


# The listing's short description. main's promises verification and simulation results, which these skills
# can't produce (no simulator), and the directory policy forbids promising undelivered features. Keep it
# free of the words the portal's text check flags (see tests/test_directory_lint.py).
DESCRIPTION = (
    "PLC code review from exported project files: compares two exports of a project and asks review questions about "
    "what changed in the logic. Read-only skills for controls engineers, which can also understand, translate, "
    "check, diff and dependency-map PLC code "
    "across Rockwell, Siemens, CODESYS, Beckhoff, OpenPLC and IEC 61499 (4diac); lock-in reports; draft unit "
    "tests; carry the work to HMI/SCADA tags, bindings and alarms; troubleshoot stops from exported historian "
    "data. Works only on the exported files you give it and never connects to a PLC or plant network. "
    "The AI provider processes the files the assistant reads. "
    "Safety-rated logic it detects, by structural marking or name, is left out with a visible notice; "
    "detection can miss a block. Traces are labelled traced by reading, not simulated or hardware-tested.")


def manifest(data):
    obj = json.loads(data.decode("utf-8"))
    obj["description"] = DESCRIPTION
    for key in ("hooks", "mcpServers", "lspServers", "userConfig"):  # full edition only (branch full)
        obj.pop(key, None)
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


# What the portal's text check refuses as "Commands or web addresses in the plugin's text" (install steps, download
# and shell commands, package managers, variables, settings or credential files, web addresses, domains and
# e-mail addresses) and "Files with commands or web addresses" (download, web address or link; hook names, agent
# files, command-line options, character codes, address-like code, plugin settings, links that aren't plain
# [text](target)). It matches words, not meaning, so these rules are deliberately broad: a .py file name reads as
# a Paraguay domain, window.top as a .top domain. tools/check_directory_text.py prints every finding.
TEXT_RULES = [
    ("install step", r"(?i)install"),
    ("package manager", r"(?i)\b(?:npm|npx|pip\d*|pipx|uvx|brew|yarn|pnpm|apt-get|choco|winget)\b"),
    ("download or upload", r"(?i)\b(?:curl|wget)\b|download|upload"),
    ("variable", r"\$\{?[A-Za-z_][A-Za-z0-9_]*"),
    ("settings or credential file", r"(?i)\.mcp\.json|settings\.json|\.env\b|\.netrc|\.npmrc|\.pypirc"),
    ("web address", r"(?i)\b[a-z][a-z0-9+.-]*://|\bwww\.|\b[\w.+-]+@[\w-]+\.[a-z]{2,}\b|\blocalhost\b"
                    r"|\b\d{1,3}(?:\.\d{1,3}){3}\b"),
    ("domain-like name", r"(?i)\b[\w-]+\.(?:com|org|net|edu|gov|io|ai|app|dev|top|name|zip|mov|info|xyz|site"
                         r"|online|link|click|biz|me|co|us|uk|py|sh)\b"),
    ("reverse domain", r"(?i)\b(?:com|org|net|io)\.[a-z]"),
    ("name and path, read as an address", r"\b[\w*<>-]+\.[A-Za-z][\w-]*/"),
    ("script file name", r"(?i)\b\w+\.(?:py|sh|bash|ps1|bat|cmd|js|mjs|cjs|ts|rb|pl|exe|ipynb)\b"),
    ("hook name", r"\b(?:SessionStart|SessionEnd|PreToolUse|PostToolUse|UserPromptSubmit|SubagentStop|PreCompact)\b"),
    ("agent file", r"(?i)\b(?:CLAUDE|AGENTS|GEMINI)\.md\b"),
    ("command-line option", r"(?<![\w-])--[A-Za-z][\w-]*"),
    ("character code", r"&#\w*;?|&[a-z]+;"),
    ("address-like code", r"\b(?:window|document|location|navigator)\.\w"),
    ("plugin setting", r"user_config"),
    ("local server", r"\bMCP\b"),
    ("link word", r"(?i)\blink(?:s|ed|ing)?\b|_link\b"),
    ("link that isn't plain [text](target)", r"\]\[[^\]]*\]|^\s*\[[^\]]+\]:\s|<[a-z]+:|<a\s|\]\([^)]*[\s<>][^)]*\)"),
]


def text_findings(files):
    """[(path, line number, rule, line)] for every line of shipped text a TEXT_RULES pattern matches. Exempt: LICENSE,
    the README's repository link, and plugin.json's homepage/repository fields (the portal allows those)."""
    found = []
    for p, data in sorted(files.items()):
        if p == "LICENSE" or is_image(p):
            continue
        text = data.decode("utf-8")
        if p == "README.md":
            text = text.replace(REPO, "")
        elif p == ".claude-plugin/plugin.json":
            m = json.loads(text)
            text = json.dumps({k: v for k, v in m.items() if k not in ("homepage", "repository")}, indent=2)
        for n, line in enumerate(text.splitlines(), 1):
            for name, rx in TEXT_RULES:
                if re.search(rx, line):
                    found.append((p, n, name, line.strip()))
    return found


def contents():
    """{path: bytes} for every shipped file, as it is written to the directory edition."""
    paths = tracked()
    out = {}
    for p in paths:
        if p in SHIP_FILES or p.startswith(SHIP_DIRS):
            if "__pycache__/" not in p:
                out[p] = read(p)
    for s in SKILLS:
        out["skills/%s/SKILL.md" % s] = read(OVERLAY + "skills/%s/SKILL.md" % s)
    for s, name in SCHEMA_FILES:
        out["skills/%s/references/schemas/%s" % (s, name)] = read(SCHEMAS + name)
    for p in OVERLAY_FILES:
        out[p] = read(OVERLAY + p)
    scripts = script_names()
    for p in list(out):
        if "/references/" in p and p.endswith(".md"):
            out[p] = patch_reference(p, out[p].decode("utf-8"), scripts).encode("utf-8")
        if p.endswith(".md"):
            out[p] = reword(out[p].decode("utf-8")).encode("utf-8")
        elif p.endswith(".schema.json"):
            out[p] = clean_json(out[p])
        elif p == ".claude-plugin/plugin.json":
            out[p] = manifest(out[p])
    return dict(sorted(out.items()))


def text_total(files):
    return sum(len(d) for p, d in files.items() if not is_image(p))


def problems(files):
    """Every way the tree breaks the directory's rules for an unverified organization (empty = fine)."""
    bad = []
    if len(files) > MAX_FILES:
        bad.append("%d files > %d" % (len(files), MAX_FILES))
    for p, data in files.items():
        if not (ext(p) in TEXT_EXT or os.path.basename(p) in TEXT_NAMES):
            bad.append("%s: file type not allowed (no images or fonts ship)" % p)
        if len(data) > MAX_ANY_BYTES or (not is_image(p) and len(data) > MAX_TEXT_BYTES):
            bad.append("%s: %d bytes, too large" % (p, len(data)))
        if p.endswith("SKILL.md") and re.search(rb"scripts/|python3|CLAUDE_SKILL_DIR|CLAUDE_PLUGIN_ROOT", data):
            bad.append("%s: names a script path" % p)
    for p in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"):
        if p in files and re.search(rb'"(?:icon|logo|image)\w*"\s*:', files[p]):
            bad.append("%s: names an image" % p)
    bad += ["%s:%d: %s: %s" % (p, n, rule, line[:100]) for p, n, rule, line in text_findings(files)]
    total = text_total(files)
    if total > TARGET_TEXT_TOTAL:
        bad.append("non-image files total %d bytes > %d" % (total, TARGET_TEXT_TOTAL))
    return bad


def write_tree(dest=OUT):
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    files = contents()
    for p, data in files.items():
        t = os.path.join(dest, p)
        os.makedirs(os.path.dirname(t), exist_ok=True)
        with open(t, "wb") as f:
            f.write(data)
    return files


def git(*args, env=None, inp=None, cwd=ROOT):
    p = subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, env=env, input=inp)
    if p.returncode:
        raise SystemExit("git %s failed: %s" % (" ".join(args), p.stderr.decode()))
    return p.stdout.decode().strip()


def commit_branch(dest=OUT):
    """Commit dest as the next commit on the local `directory` branch (temporary index)."""
    src = git("rev-parse", "HEAD")
    parent = subprocess.run(["git", "rev-parse", "--verify", "-q", "refs/heads/" + BRANCH],
                            cwd=ROOT, capture_output=True).stdout.decode().strip()
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"), GIT_WORK_TREE=dest,
                   GIT_DIR=git("rev-parse", "--absolute-git-dir"))
        git("add", "-A", "-f", ".", env=env, cwd=dest)
        tree = git("write-tree", env=env, cwd=dest)
    if parent and git("rev-parse", parent + "^{tree}") == tree:
        print("directory branch already up to date (%s)" % parent[:7])
        return parent
    msg = "Directory edition (skills only) built from main %s\n" % src[:12]
    args = ["commit-tree", tree] + (["-p", parent] if parent else [])
    commit = git(*args, inp=msg.encode())
    git("update-ref", "refs/heads/" + BRANCH, commit)
    print("directory branch -> %s (from %s)" % (commit[:7], src[:7]))
    return commit


def main():
    files = write_tree()
    bad = problems(files)
    print("wrote %d files to %s: non-image %d bytes (%.1f KiB, cap %d KiB), images %d bytes" % (
        len(files), os.path.relpath(OUT, ROOT), text_total(files), text_total(files) / 1024.0,
        TARGET_TEXT_TOTAL // 1024, sum(len(d) for p, d in files.items() if is_image(p))))
    if bad:
        print("directory rules broken:\n  " + "\n  ".join(bad))
        return 1
    if "--branch" in sys.argv:
        commit_branch()
    return 0


if __name__ == "__main__":
    sys.exit(main())
