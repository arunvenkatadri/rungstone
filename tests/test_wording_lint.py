"""Wording lint: Rungstone never claims more than it did.

Words that promise an outcome nobody checked are kept out of everything a user reads: skills,
commands, references, docs, the workbench, manifests, the skills-only directory edition as built, and
the MANIFEST.md an export writes. A forbidden word is allowed only as a quoted rule, i.e. wrapped in
quotes on its own (Never write "verified"). Anything else is reworded, not given an exception.

Allowed wording: "simulated, not hardware-tested", "emulated on PRODUCT VERSION, not hardware-tested",
"approved by ENGINEER NAME", "signed off by ENGINEER NAME".

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import html
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARED = os.path.join(ROOT, "skills", "rungstone-plc", "scripts", "_shared")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LINT = _load("directory_lint_for_wording", os.path.join(ROOT, "tests", "test_directory_lint.py"))

FORBIDDEN = ("verified", "certified", "validated", "guaranteed", "safe to load", "production-ready",
             "compliant", "approved by Rungstone", "approved by Extelligence")
BARE = re.compile(r"\b(?:%s)\b" % "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in FORBIDDEN), re.I)
QUOTES = {'"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019", "`": "`"}
CLOSING = re.compile(r"[.,;:!?]?\\?(.)")


class _Wording(object):
    """A forbidden phrase, unless it alone sits inside one matching pair of quotes or backticks
    ("verified", \"verified\", 'verified', `verified`, "verified."). One quote on one side is not enough."""

    def finditer(self, line):
        for m in BARE.finditer(line):
            before = line[m.start() - 1] if m.start() else ""
            close = CLOSING.match(line, m.end())
            if before in QUOTES and close and close.group(1) == QUOTES[before]:
                continue
            yield m

    def search(self, line):
        return next(self.finditer(line), None)


WORDING = _Wording()


def wording_hits(name, text):
    return ["%s:%d [%s] %s" % (name, n, m.group(0), line.strip()[:120])
            for n, line in enumerate(text.splitlines(), 1) for m in WORDING.finditer(line)]


# Rungstone is read-only and never connects to a PLC or plant network, but it is not offline: the AI model runs on
# the provider's servers and what the assistant reads is sent there. These phrases claimed otherwise and are
# banned everywhere a user reads, with no quoted exception. Say what is true instead: read-only, never connects
# to a PLC or plant network, reads exported project files, its own scripts run locally and make no network calls.
# Each pattern needs the data/privacy sense, so ordinary PLC wording passes: "cannot leave step 3", "stays local
# to the block", "sensor disconnected", "nothing is sent to the drive", "no internet access on the PLC".
# In PLC usage "upload" moves a program between the programming software and the controller.
_NOT_TO_DEVICE = r"(?!\s+(?:to|from)\s+(?:the|a|any)\s+(?:plc|controller|device|cpu|drive|hmi|panel|runtime))"
_PLACE = r"(?:your|the|this)\s+(?:machine|computer|laptop|pc|device|workstation|site|plant|network|premises|building|company)"
LOCAL_CLAIM = re.compile(
    r"\boff[- ]?line\b"
    r"|\blocal[- ]?(?:only|first)\b|\b(?:fully|entirely|completely)\s+local\b|\b100\s*%\s*local\b"
    r"|\b(?:nothing|no\s+data)\s+(?:ever\s+)?leaves\b|\bdata\s+(?:never|does\s*not|doesn'?t)\s+(?:ever\s+)?leaves?\b"
    r"|\b(?:does\s*not|doesn'?t|do\s+not|don'?t|never|won'?t|will\s+not|cannot|can'?t)\s+(?:ever\s+)?leaves?\s+"
    + _PLACE +
    r"|\b(?:stays?|remains?|kept|keeps?\s+\w+)\s+(?:on\s+" + _PLACE + r"|on-?site|in\s+" + _PLACE + r")\b"
    r"|\b(?:data|files?|projects?|everything|it\s+all)\s+(?:stays?|remains?|is\s+kept|are\s+kept)\s+local\b"
    r"|\b(?:runs?|works?|happens?)\s+(?:entirely|only|fully|completely)\s+on\s+your\b"
    r"|\bno\s+internet\s+(?:needed|required)\b|\b(?:works?|runs?|use\s+it)\s+without(?:\s+an?)?\s+internet\b"
    r"|\bwithout\s+an?\s+internet\s+connection\b|\binternet-?free\b"
    r"|\b(?:works?|runs?)\s+(?:with\s+no|without(?:\s+an?)?)\s+network\b"
    r"|\bnothing\s+(?:is\s+)?(?:ever\s+)?sent\s+(?:anywhere|to\s+(?:the\s+cloud|any\s+server|anyone|a\s+server))"
    r"|\bnever\s+sent\s+(?:anywhere|to\s+(?:the\s+cloud|any\s+server|anyone))"
    r"|\b(?:nothing\s+(?:is\s+)?(?:ever\s+)?uploaded|never\s+(?:transmitted|uploaded))\b" + _NOT_TO_DEVICE +
    r"|\b(?:runs?|works?)\s+(?:100\s*%\s*|entirely\s+|only\s+)?on-?device\b"
    r"|\b(?:nothing|never)\s+goes\s+(?:anywhere|to\s+the\s+cloud)\b|\bnever\s+go\s+anywhere\b"
    r"|\bno\s+cloud\s+(?:involved|needed|required|services?|connection|account)\b"
    r"|\bdisconnected\s+(?:mode|operation|use)\b|\bair-?gap(?:ped)?\b|\bon-?prem(?:ise|ises)?\b"
    r"|\bprivate\s+by\s+design\b", re.I)
# Unicode hyphens, dashes and spaces, zero-width characters and HTML entities would otherwise slip past the
# patterns ("off\u2011line", "of\u200bfline", "off&#8209;line").
_NORMALISE = {ord(c): "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u00ad\ufe63\uff0d"}
_NORMALISE.update({ord(c): " " for c in "\u00a0\u2007\u202f\u2009\u200a"})
_NORMALISE.update({ord(c): None for c in "\u200b\u200c\u200d\u2060\ufeff"})
_NORMALISE[ord("\u2019")] = "'"


def _normalise(line):
    return html.unescape(line).translate(_NORMALISE)


# Text a user reads that lives outside the lint's checked folders: the Codex and Grok READMEs and the
# directory listing's description are written by these build scripts.
BUILD_SOURCES = ("tools/build_codex.py", "tools/build_grok.py", "tools/build_directory.py", "tools/build_skills.py")
# Packages the build scripts write; their text is scanned as built, after test_built_packages runs the builds.
PACKAGE_TOOLS = ("build_codex.py", "build_grok.py", "build_skills.py")


def full_edition_files():
    """hooks/ and mcp/ exist only on branch full (guardrail hooks, historian connector); scan them there too."""
    for d in ("hooks", "mcp"):
        for base, dirs, files in os.walk(os.path.join(ROOT, d)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for name in files:
                if name.endswith(LINT.TEXT_EXT):
                    yield os.path.relpath(os.path.join(base, name), ROOT)


def cli_files():
    """The no-AI command line (rungstone/): its --help text and messages are read by users too."""
    for base, dirs, files in os.walk(os.path.join(ROOT, "rungstone")):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        for name in files:
            if name.endswith(".py"):
                yield os.path.relpath(os.path.join(base, name), ROOT)


def local_claim_hits(name, text):
    return ["%s:%d [%s] %s" % (name, n, m.group(0), line.strip()[:120])
            for n, line in enumerate(text.splitlines(), 1) for m in LOCAL_CLAIM.finditer(_normalise(line))]


def run(script, *args, cwd=None):
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, cwd=cwd,
                       timeout=120)
    return p.returncode, p.stdout, p.stderr


class WordingLintTests(unittest.TestCase):
    def test_rule_bites(self):
        for bad in ("Behavior verified on the simulator.", "A certified tool", "VALIDATED", "guaranteed to work",
                    "safe  to load", "Production-ready code", "IEC compliant", "approved by Rungstone",
                    "approved by Extelligence", "never verified", 'Hardware verified" stamp',
                    "Simulation verified'", '"verified', "`verified", "'verified\""):
            self.assertTrue(WORDING.search(bad), bad)
        for ok in ('Never write "verified".', "never say \\\"certified\\\"", "'validated' is banned",
                   "simulated, not hardware-tested", "approved by J. Smith", "signed off by J. Smith",
                   "verify", "verification", "validation", "unverifiable", "Never write `verified`.",
                   'never call behavior "verified", "simulated"', 'is not "verified."', "\u201cverified\u201d"):
            self.assertFalse(WORDING.search(ok), ok)

    def test_repo_text(self):
        found = []
        for path in tuple(LINT.checked_files()) + tuple(cli_files()):
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                found += wording_hits(path, f.read())
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_directory_edition_as_built(self):
        found = []
        for path, data in LINT.BUILD.contents().items():
            if path.endswith(LINT.TEXT_EXT) or os.path.basename(path) == "LICENSE":
                found += wording_hits(path, data.decode("utf-8"))
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_local_claim_rule_bites(self):
        for bad in ("Offline, read-only toolkit", "troubleshoot stops offline", "works off-line", "off line",
                    "off\u2011line", "off\u2010line", "off\u00a0line", "off&#8209;line", "off&shy;line",
                    "of\u200bfline", "off\ufeffline", "local-only", "Local only", "local\u2011only", "local-first",
                    "fully local", "100% local", "100 % local", "Nothing leaves your machine", "your data never leaves",
                    "no data leaves the site", "does not leave your machine", "doesn't leave your computer",
                    "doesn\u2019t leave the plant", "won't leave the plant", "data stays local", "files remain local",
                    "stays on your computer", "Stays on your machine", "stays on your laptop", "stays on-site",
                    "data stays in your plant", "kept on the premises", "runs entirely on your machine",
                    "no internet needed", "works without internet", "without an internet connection",
                    "works with no network connection", "nothing is sent anywhere", "nothing is sent to the cloud",
                    "never sent anywhere", "Nothing is uploaded", "never transmitted", "never uploaded",
                    "your files never go anywhere", "nothing goes to the cloud", "no cloud involved", "runs 100% on-device",
                    "works on-device",
                    "disconnected mode", "air-gapped", "air\u2011gapped", "airgap", "runs on-prem", "on-premises",
                    "private by design"):
            self.assertTrue(LOCAL_CLAIM.search(_normalise(bad)), bad)
        for ok in ("read-only", "never connects to a PLC or plant network", "its own scripts run locally",
                   "make no network calls", "may not leave the site", "exported data only", "online",
                   "a local page (127.0.0.1 only)", "localhost", "leave out files", "On your machine",
                   "parts of your project do leave your machine", "the hooks send nothing anywhere",
                   "a deadline", "pipeline", "streamline",
                   # ordinary PLC wording
                   "The sequence cannot leave step 3 until LS_101 is made", "the step won't leave S4 while the timer runs",
                   "A VAR_TEMP variable stays local to the block", "the value remains local to the FB",
                   "alarm when the sensor is disconnected", "Wire break: input disconnected",
                   "If the permissive is false, nothing is sent to the drive", "No internet access is needed on the PLC",
                   "the drive does not leave fault state", "the tag stays on the HMI screen",
                   "keep it in your project folder", "the value remains in your tag table",
                   "Nothing is uploaded to the PLC", "never uploaded to the controller",
                   "No cloud historian tags were exported"):
            self.assertFalse(LOCAL_CLAIM.search(_normalise(ok)), ok)

    def test_built_packages(self):
        """The Codex, Grok and .skill packages as built carry no such claim either."""
        import zipfile
        found = []
        for tool in PACKAGE_TOOLS:
            p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", tool)], capture_output=True, text=True,
                               timeout=300)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        dist = os.path.join(ROOT, "dist")
        for base, _, names in os.walk(dist):
            if os.path.relpath(base, dist).split(os.sep)[0] == "directory":
                continue  # covered by test_no_local_claims, built in memory
            for name in names:
                if not name.endswith((".zip", ".skill")):
                    continue
                with zipfile.ZipFile(os.path.join(base, name)) as z:
                    for member in z.namelist():
                        if member.endswith(LINT.TEXT_EXT) or os.path.basename(member) in ("LICENSE", "README"):
                            found += local_claim_hits("%s:%s" % (name, member), z.read(member).decode("utf-8", "replace"))
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_no_local_claims(self):
        """No "offline" / "local only" / "nothing leaves" claim in any text a user reads, as written or as built."""
        found = []
        for path in tuple(LINT.checked_files()) + BUILD_SOURCES + tuple(full_edition_files()) + tuple(cli_files()):
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                found += local_claim_hits(path, f.read())
        for path, data in LINT.BUILD.contents().items():
            if path.endswith(LINT.TEXT_EXT) or os.path.basename(path) == "LICENSE":
                found += local_claim_hits("directory:" + path, data.decode("utf-8"))
        self.assertEqual(found, [], "\n" + "\n".join(found))

    # "never connects to", "does not connect to", "never connects to or writes to"...: not true on branch full.
    NO_CONNECT = re.compile(r"(?i)\b(?:never|does\s*not|doesn'?t|do\s+not|don'?t|will\s+not|won'?t|cannot|can'?t)"
                            r"\s+(?:ever\s+)?connects?\s+(?:to|or)\b")

    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "mcp", "historian")), "full edition only (branch full)")
    def test_full_edition_names_the_historian_connection(self):
        """On branch full the historian connector can open a connection to a historian, SCADA or OPC UA server
        inside the site (and an OPC UA server can be a PLC's own), so main's "never connects to ..." claims are not
        true there. The full edition keeps its own wording in plugin.json, the README, the historian README and
        the hooks; this fails if a merge from main brings a "never / does not connect" claim back. Skill rules
        ("Never connect to ...") are instructions to the assistant, not claims, and are not checked."""
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            desc = json.load(f)["description"]
        texts = {"plugin.json description": desc}
        for path in ("README.md", "mcp/historian/README.md") + tuple(
                p for p in full_edition_files() if p.startswith("hooks/")):
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                texts[path] = f.read()
        found = ["%s:%d %s" % (name, n, line.strip()[:120]) for name, text in texts.items()
                 for n, line in enumerate(text.splitlines(), 1) if self.NO_CONNECT.search(_normalise(line))]
        self.assertEqual(found, [], "\n" + "\n".join(found))
        self.assertIn("historian connector", desc)
        self.assertIn("never writes to a PLC", desc)
        self.assertIn("**Leaves your machine if you turn on the historian connector**", texts["README.md"])

    def test_no_connect_rule_bites(self):
        for bad in ("Rungstone never connects to or writes to a running controller", "It does not connect to PLCs",
                    "never connects to a PLC or plant network", "doesn\u2019t connect to servers", "won't connect to"):
            self.assertTrue(self.NO_CONNECT.search(_normalise(bad)), bad)
        for ok in ("never writes to a PLC", "connects to none except through the optional historian connector",
                   "connects to nothing until you enable it", "connects to the server you name"):
            self.assertFalse(self.NO_CONNECT.search(_normalise(ok)), ok)

    def test_data_section_present(self):
        """Both READMEs tell the reader where their data goes."""
        for path in ("README.md", "editions/directory/README.md"):
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("## Where your data goes", text, path)
            self.assertIn("Not suitable", text, path)

    def test_export_manifest(self):
        st, ex = os.path.join(SHARED, "state.py"), os.path.join(SHARED, "export.py")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run(st, "init", "--name", "t", cwd=d)[0], 0)
            f = os.path.join(d, "out.scl")
            with open(f, "w") as fh:
                fh.write("// draft\n")
            run(st, "output", f, cwd=d)
            code, out, err = run(ex, f, cwd=d)
            self.assertEqual(code, 0, out + err)
            with open(os.path.join(json.loads(out)["folder"], "MANIFEST.md"), encoding="utf-8") as fh:
                manifest = fh.read()
        self.assertEqual(wording_hits("MANIFEST.md", manifest), [])


if __name__ == "__main__":
    unittest.main()
