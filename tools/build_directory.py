"""Build the Claude plugin directory edition into plugins/rungstone/, a folder committed on main.

The directory portal reads main and accepts one submission per repository and path, so the plugin it
lists lives in its own subfolder, and that folder is what gets submitted. For an organization that
isn't verified the portal accepts only Markdown, text, JSON, YAML and PNG/JPEG/GIF/WebP/ICO images, with
all non-image files together at most 500 KiB, and refuses scripts and web pages. So the folder is a
skills-only edition:

- .claude-plugin/plugin.json (the root manifest with a skills-only description) and the icon;
- README.md and PRIVACY.md from editions/directory/, and LICENSE;
- skills/<skill>/SKILL.md from editions/directory/skills/<skill>/SKILL.md: variants that do every
  analysis by reading the user's files and the reference docs, and point to the repository for the
  scripted tools;
- skills/<skill>/references/*.md, with the lines that tell Claude to run a script rewritten (PATCHES)
  and a note on every page that still names a full-edition tool;
- the PLC scenario schema.

No commands, scripts, workbench, hooks or MCP server. The rest of main (the standard edition at the
repository root, the `full` branch, the .skill packages and the Codex plugin) is untouched.

    tools/build_directory.py           rebuild plugins/rungstone/ (commit the result)
    tools/build_directory.py --check   exit 1 if plugins/rungstone/ is out of date or breaks a rule

tests/test_directory_lint.py runs the same checks, plus the portal's content rules.
"""
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDER = "plugins/rungstone"
OUT = os.path.join(ROOT, FOLDER)
REPO = "https://github.com/arunvenkatadri/rungstone"
OVERLAY = "editions/directory/"

SKILLS = ("rungstone-plc", "rungstone-hmi-scada", "rungstone-ops")
SHIP_FILES = (".claude-plugin/icon.png", "LICENSE")
SHIP_DIRS = tuple("skills/%s/references/" % s for s in SKILLS)
OVERLAY_FILES = ("README.md", "PRIVACY.md")
DESCRIPTION = ("Read-only toolkit for controls engineers, skills only: understand, check, diff, translate and "
               "dependency-map PLC code across Rockwell, Siemens, CODESYS, Beckhoff, OpenPLC and IEC 61499 (4diac); "
               "lock-in reports; unit-test drafts; HMI/SCADA screens, tags and alarms; troubleshoot stops from "
               "exported historian data. Safety-rated logic is always excluded. Works by reading the files you "
               "give it; no scripts, commands or connections.")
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
         "   unsure of becomes a review item. Say it has not been compiled here: the first upload to\n"
         "   OpenPLC is the compile check.\n"
         "3. For OpenPLC Editor / Beremiz, the same code wrapped as PLCopen XML (`out/plc.xml`, see\n"
         "   `plcopen-xml.md`) when the engineer asks for it.\n"),
        ("5. Verify with `simulate.py compare` against the `.st` (or the `plc.xml`): results are\n"
         "   simulated, not hardware-tested.\n\n"
         "If the engineer has MatIEC installed, `openplc_check.py --iec2c <path> --iec-lib <lib dir>` also\n"
         "compiles the file the way OpenPLC does.",
         "5. Verify by tracing the `.st` against the source scan by scan (the skill's Verify workflow):\n"
         "   results are traced by reading, not simulated or hardware-tested.\n\n"
         "The full edition (" + REPO + ") adds an automatic checker and a MatIEC\n"
         "compile step for this target."),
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
    "skills/rungstone-plc/references/siemens-scl.md": [
        ("(SCL tokens: Token, Blank", "(SCL text pieces: Token, Blank"),
        ("The parser reconstructs SCL text from tokens and summarizes LAD/FBD networks as",
         "Rebuild the SCL text from those pieces in order, and summarize LAD/FBD networks as"),
    ],
    "skills/rungstone-plc/references/translation-pitfalls.md": [
        ("rebind. `dependency_map.py --target` flags these.",
         "rebind. Check every HMI reference against the mapping for these."),
        ("This is how `simulate.py` models it.", "Trace it that way."),
    ],
    "skills/rungstone-plc/references/portability.md": [
        ("# Lock-in report (portability.py)", "# Lock-in report"),
    ],
    "skills/rungstone-hmi-scada/references/ignition.md": [
        ("`alarm_analysis.py` maps the numeric event types.", "Map the numeric event types as listed."),
    ],
    "skills/rungstone-hmi-scada/references/alarm-management.md": [
        ("## Nuisance categories (as detected by `alarm_analysis.py`)", "## Nuisance categories"),
    ],
    "skills/rungstone-hmi-scada/references/output-formats.md": [
        ("## 2. Retarget (output of retarget.py, explained)", "## 2. Retarget"),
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
        ("- Totals come from `downtime.py`; do not recompute by hand.",
         "- Totals come from the stop list built from the rows; show the working."),
    ],
    "skills/rungstone-ops/references/troubleshooting-method.md": [
        ("`historian.py trip` finds\n  every 1 -> 0 of the signal.", "find\n  every 1 -> 0 of the signal in the rows."),
        ("`historian.py trip` sorts what it finds into three buckets:",
         "Sort what changed around the trip into these buckets:"),
        ("Run `logic_trace.py --plc <project> --tag <stopped signal>`. It returns every rung",
         "In the PLC project, find every rung"),
        ("any signal `logic_trace.py` marks as `safety`:", "any signal the PLC project marks as safety-rated:"),
    ],
}

NOTE = ("> **Skills-only edition.** Where this page names a script (%s), it describes a tool from the full "
        "edition (" + REPO + "), which this edition does not include. Do that step by reading the files "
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


def manifest():
    m = json.loads(read(".claude-plugin/plugin.json").decode("utf-8"))
    m["description"] = DESCRIPTION
    return (json.dumps(m, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def contents():
    """{path: bytes} for every file of the directory edition, relative to plugins/rungstone/."""
    paths = tracked()
    out = {".claude-plugin/plugin.json": manifest()}
    for p in paths:
        if (p in SHIP_FILES or p.startswith(SHIP_DIRS)) and "__pycache__/" not in p:
            out[p] = read(p)
    for p in OVERLAY_FILES:
        out[p] = read(OVERLAY + p)
    for s in SKILLS:
        out["skills/%s/SKILL.md" % s] = read(OVERLAY + "skills/%s/SKILL.md" % s)
    for s, name in SCHEMA_FILES:
        out["skills/%s/references/schemas/%s" % (s, name)] = read(SCHEMAS + name)
    scripts = script_names()
    for p in list(out):
        if "/references/" in p and p.endswith(".md"):
            out[p] = patch_reference(p, out[p].decode("utf-8"), scripts).encode("utf-8")
    return dict(sorted(out.items()))


def on_disk(dest=OUT):
    """{path: bytes} of what is in the committed folder now."""
    found = {}
    for base, dirs, names in os.walk(dest):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for n in names:
            full = os.path.join(base, n)
            with open(full, "rb") as f:
                found[os.path.relpath(full, dest).replace(os.sep, "/")] = f.read()
    return found


def stale(files, dest=OUT):
    """Paths where the folder differs from the build (missing, extra or changed)."""
    disk = on_disk(dest)
    return sorted(p for p in set(files) | set(disk) if files.get(p) != disk.get(p))


def text_total(files):
    return sum(len(d) for p, d in files.items() if not is_image(p))


def problems(files):
    """Every way the tree breaks the directory's rules for an unverified organization (empty = fine)."""
    bad = []
    if len(files) > MAX_FILES:
        bad.append("%d files > %d" % (len(files), MAX_FILES))
    for p, data in files.items():
        if not (ext(p) in TEXT_EXT + IMAGE_EXT or os.path.basename(p) in TEXT_NAMES):
            bad.append("%s: file type not allowed" % p)
        if len(data) > MAX_ANY_BYTES or (not is_image(p) and len(data) > MAX_TEXT_BYTES):
            bad.append("%s: %d bytes, too large" % (p, len(data)))
        if p.endswith("SKILL.md") and re.search(rb"scripts/|python3|CLAUDE_SKILL_DIR|CLAUDE_PLUGIN_ROOT", data):
            bad.append("%s: names a script path" % p)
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


def main():
    files = contents()
    bad = problems(files)
    if "--check" in sys.argv:
        bad += ["%s/%s: out of date (rebuild with tools/build_directory.py)" % (FOLDER, p) for p in stale(files)]
    else:
        write_tree()
    print("%s: %d files, non-image %d bytes (%.1f KiB, limit %d KiB), images %d bytes" % (
        FOLDER, len(files), text_total(files), text_total(files) / 1024.0, TARGET_TEXT_TOTAL // 1024,
        sum(len(d) for p, d in files.items() if is_image(p))))
    if bad:
        print("problems:\n  " + "\n  ".join(bad))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
