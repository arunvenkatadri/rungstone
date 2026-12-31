"""Build the Codex / ChatGPT plugin package into dist/codex/.

The Codex directory takes skills-only plugins: no hooks and no local MCP
servers. So the package carries the three skills (with their scripts and
references), the icon, README, LICENSE and PRIVACY, and a .codex-plugin/plugin.json with
the OpenAI listing fields. The skills are adapted on the way:

  ${CLAUDE_SKILL_DIR}   -> <skill-dir> (explained at the top of each SKILL.md)
  Claude Code wording   -> Codex
  /rungstone: commands  -> plain requests (Codex plugins have no slash commands)
  cost estimates        -> token counts only (estimate.py --tokens-only)
  workbench             -> Codex mode (plain prompts instead of /rungstone: commands)

Output:
  dist/codex/rungstone/                      the plugin folder (manifest in .codex-plugin/)
  dist/codex/.agents/plugins/marketplace.json  a local marketplace for testing
  dist/codex/rungstone-codex-<version>.zip    the upload for the submission portal
"""
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "dist", "codex")
PLUGIN = os.path.join(OUT, "rungstone")
SKILLS = ("rungstone-plc", "rungstone-hmi-scada", "rungstone-ops")
EXCLUDE_DIRS = {"__pycache__", "evals"}
EXCLUDE_FILES = {".DS_Store", "Thumbs.db"}
MAX_BYTES = 256 * 1024

SKILL_DIR_NOTE = ("> In this skill, `<skill-dir>` means the folder that contains this SKILL.md. "
                  "Run its scripts with `python3 <skill-dir>/scripts/...` from the user's project folder.\n\n")

LISTING = {
    "displayName": "Rungstone",
    "shortDescription": "PLC code review and analysis",
    "longDescription": (
        "PLC code review from exported project files: compares two exports of a project and asks review questions "
        "about what changed in the logic. For controls engineers; it also works with HMI/SCADA and historian exports. "
        "The AI provider processes the files the assistant reads.\n\n"
        "- Understand PLC code: a plain-English summary, the machine sequence by rung, and a signal table where "
        "every meaning is labelled confirmed, from comment, from I/O map, inferred or unknown.\n"
        "- Translate between Rockwell Logix, SLC 500, Siemens S7-1500 SCL, IEC 61131-3 Structured Text, OpenPLC / "
        "Beremiz and IEC 61499 (Eclipse 4diac), with a mapping table and a ranked review queue the engineer approves "
        "before export.\n"
        "- Verify translations in a scan-cycle simulator (results are labelled simulated, not hardware-tested).\n"
        "- Lock-in report for CODESYS and TwinCAT projects: what ties the code to its platform, rated per target "
        "with rough hours.\n"
        "- Migrate a CODESYS project to plain IEC 61131-3 for OpenPLC, Beremiz and Eclipse 4diac in a new folder, with "
        "a portability report of questions for the engineer and a test harness for original vs migrated blocks.\n"
        "- Compare two exports of the same project in plain English, with review questions for the engineer.\n"
        "- Check (static analysis for likely bugs), and "
        "generate unit tests (CfUnit, TcUnit or plain IEC) from the code's current behaviour.\n"
        "- Map readers, writers and conflicts across PLC and HMI/SCADA, retarget HMI tags, and clean up alarms.\n"
        "- Find why a line or pump stopped from historian and alarm exports, and cite the PLC rung that caused it.\n\n"
        "Read-only by design: it never connects to or writes to a controller or plant system. It reads the export "
        "files you give it and writes its reports, drafts and review queue as files on your computer, where you ask "
        "or in a .rungstone folder in your project folder. Safety-rated logic it detects, by structural marking or "
        "name, is left out with a visible notice; detection can miss a block. It never opens source-protected code. Not for use on a production system without review "
        "and testing by a qualified engineer. Provided as is, without warranty."),
    "developerName": "Arun Venkatadri",
    "category": "Developer Tools",
    # Free text shown on the listing (OpenAI: a list of at most 20 one-line entries of at most 120 characters).
    # Not a permission: the build guide's example was ["Read", "Write"], which on its own reads as writing to a PLC.
    "capabilities": [
        "Reads PLC, HMI/SCADA and historian export files you give it",
        "Writes reports and drafts as files on your computer, never to a PLC or plant system",
    ],
    "websiteURL": "https://github.com/arunvenkatadri/rungstone",
    "supportURL": "https://github.com/arunvenkatadri/rungstone/issues",
    "privacyPolicyURL": "https://github.com/arunvenkatadri/rungstone/blob/main/PRIVACY.md",
    "termsOfServiceURL": "https://github.com/arunvenkatadri/rungstone/blob/main/LICENSE",
    "defaultPrompt": [
        "Compare before.L5X and after.L5X and list the review questions",
        "Translate this SLC 500 ladder to Siemens S7-1500 SCL",
        "Why did the pump trip? The historian and alarm exports are in this folder",
    ],
    # Same hue as the icon's cyan (#00F1FE). OpenAI needs 2:1 or more against white for brandColor and against
    # #212121 for brandColorDark; #00969E is 3.59:1 on white, #00F1FE 11.51:1 on #212121 (tests/test_codex_manifest.py).
    "brandColor": "#00969E",
    "brandColorDark": "#00F1FE",
    "composerIcon": "./assets/icon.png",
    "logo": "./assets/icon.png",
}


def adapt_skill_md(text, host="Codex"):
    text = text.replace("${CLAUDE_SKILL_DIR}", "<skill-dir>")
    text = text.replace("(when not running as a plugin, use the directory this SKILL.md is in)", "")
    text = text.replace("local workbench UI (beta) (Claude Code) or one self-contained HTML page (elsewhere)",
                        "local workbench UI (beta), or one self-contained HTML page when no browser is available")
    text = text.replace("- Workbench: in Claude Code, ", "- Workbench: ")
    text = text.replace("It (`/rungstone:workbench`) shows", "It shows")
    text = text.replace("(created by the PLC skill or `/workbench`)", "(created by the PLC skill or the workbench)")
    text = re.sub(r"(estimate\.py [^`\n]*?)--json", r"\1--tokens-only --json", text)
    text = text.replace("Claude Code", host).replace("Claude", host)
    m = re.match(r"^(---\n.*?\n---\n)", text, re.S)
    return m.group(1) + "\n" + SKILL_DIR_NOTE + text[m.end():].lstrip("\n")


def copy_skill(name, dst=None, host="Codex", app="codex"):
    """Copy one skill, adapted for a host other than Claude Code (dst defaults to the Codex plugin)."""
    src = os.path.join(ROOT, "skills", name)
    dst = dst or os.path.join(PLUGIN, "skills", name)
    for dp, dns, fns in os.walk(src):
        dns[:] = [d for d in dns if d not in EXCLUDE_DIRS]
        rel = os.path.relpath(dp, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for fn in fns:
            if fn in EXCLUDE_FILES or fn.endswith(".pyc"):
                continue
            s, d = os.path.join(dp, fn), os.path.join(dst, rel, fn)
            if fn == "SKILL.md" and rel == ".":
                with open(s, encoding="utf-8") as f:
                    text = adapt_skill_md(f.read(), host)
                with open(d, "w", encoding="utf-8") as f:
                    f.write(text)
            elif fn == "server.py" and rel.endswith(os.path.join("_shared", "workbench")):
                with open(s, encoding="utf-8") as f:
                    text = f.read()
                assert 'DEFAULT_APP = "claude"' in text
                with open(d, "w", encoding="utf-8") as f:
                    f.write(text.replace('DEFAULT_APP = "claude"', 'DEFAULT_APP = "%s"' % app, 1))
            else:
                shutil.copy2(s, d)


def readme(version):
    return """# Rungstone for Codex

Version %s. PLC code review from exported project files: compares two exports of a project and asks review
questions about what changed in the logic. Read-only, for controls engineers. It can also understand, translate and
verify PLC code, carry the work through to HMI/SCADA, and find why equipment stopped from historian exports.

**Not for use on a production system without review and testing by a qualified engineer.**
Provided as is, without warranty (see LICENSE).

- It never connects to or writes to a controller; outputs are files for the vendor IDE.
- Safety-rated logic it detects, by structural marking or name, is left out with a visible notice; detection can miss a block.
- Translations go through a review queue; export is blocked while high-risk items are open.
- Source-protected routines and blocks are never opened.

Codex sees your files: any file content or report Codex reads is processed by OpenAI under your plan.
Check your customer contracts, NDAs and export-control obligations first. The scripts themselves run
locally and make no network connections, but the AI model runs on OpenAI's servers, so Rungstone is not
suitable where policy says PLC logic may not leave the site. How OpenAI handles your data depends on your plan
and its terms; check them yourself. Privacy: PRIVACY.md.

Full documentation: https://github.com/arunvenkatadri/rungstone
""" % version


def codex_description(desc):
    """The Claude description without sentences about the historian connector, which only branch full's Claude
    plugin has; the Codex package never includes it."""
    return " ".join(x for x in re.split(r"(?<=\.)\s+", desc) if "historian connector" not in x)


def main():
    if subprocess.call([sys.executable, os.path.join(ROOT, "tools", "sync_shared.py"), "--check"]) != 0:
        sys.exit("shared/ copies are out of sync; run tools/sync_shared.py first")
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        claude = json.load(f)
    version = claude["version"]
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(os.path.join(PLUGIN, "assets"))
    for name in SKILLS:
        copy_skill(name)
    shutil.copy2(os.path.join(ROOT, ".claude-plugin", "icon.png"), os.path.join(PLUGIN, "assets", "icon.png"))
    for fn in ("LICENSE", "PRIVACY.md"):
        shutil.copy2(os.path.join(ROOT, fn), os.path.join(PLUGIN, fn))
    with open(os.path.join(PLUGIN, "README.md"), "w", encoding="utf-8") as f:
        f.write(readme(version))
    manifest = {
        "name": "rungstone",
        "version": version,
        "description": codex_description(claude["description"]),
        "author": {"name": claude["author"]["name"]},
        "homepage": claude.get("homepage"),
        "repository": claude.get("repository"),
        "license": claude.get("license"),
        "keywords": claude.get("keywords", []),
        "skills": "./skills/",
        "interface": LISTING,
    }
    os.makedirs(os.path.join(PLUGIN, ".codex-plugin"))
    with open(os.path.join(PLUGIN, ".codex-plugin", "plugin.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    os.makedirs(os.path.join(OUT, ".agents", "plugins"))
    with open(os.path.join(OUT, ".agents", "plugins", "marketplace.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "rungstone-local", "interface": {"displayName": "Rungstone (local build)"},
                   "plugins": [{"name": "rungstone", "source": {"source": "local", "path": "./rungstone"},
                                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                                "category": LISTING["category"]}]}, f, indent=2)
        f.write("\n")

    errs = []
    for k in ("displayName", "shortDescription"):
        if len(LISTING[k]) > 30:
            errs.append("%s is %d chars (max 30)" % (k, len(LISTING[k])))
    if len(LISTING["longDescription"]) > 4000:
        errs.append("longDescription too long")
    for dp, _, fns in os.walk(PLUGIN):
        for fn in fns:
            p = os.path.join(dp, fn)
            if os.path.getsize(p) > MAX_BYTES and not fn.endswith(".png"):
                errs.append("file > 256 KiB: %s" % p)
            if fn.endswith((".md", ".py", ".html", ".json")):
                with open(p, encoding="utf-8", errors="replace") as fh:
                    t = fh.read()
                if "CLAUDE_SKILL_DIR" in t or "CLAUDE_PLUGIN_ROOT" in t or "/rungstone:" in t and fn == "SKILL.md":
                    errs.append("Claude-only reference left in %s" % p)
    if os.path.exists(os.path.join(PLUGIN, "hooks")):
        errs.append("hooks are not allowed in the Codex directory")
    if errs:
        sys.exit("\n".join(errs))

    zpath = os.path.join(OUT, "rungstone-codex-%s.zip" % version)
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, dns, fns in os.walk(PLUGIN):
            dns.sort()
            for fn in sorted(fns):
                p = os.path.join(dp, fn)
                z.write(p, os.path.relpath(p, PLUGIN))
    n = sum(len(f) for _, _, f in os.walk(PLUGIN))
    print("ok   rungstone %s -> %s (%d files, %d KiB zip)" % (version, os.path.relpath(zpath, ROOT), n,
                                                           os.path.getsize(zpath) // 1024))


if __name__ == "__main__":
    main()
