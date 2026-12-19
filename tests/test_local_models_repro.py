"""Branch local-models: the reproduction scripts for the December 2026 local-model tests.

Standard library only. Nothing here starts a model server, a monitor or an agent: the scripts are only parsed,
the loopback check is called directly or through an entry script that must refuse before it does anything
else, and the documented settings are compared with docs/benchmarks/local-models/setup.md.

python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, "tools", "benchmarks", "local-models")
REPRO = os.path.join(BENCH, "repro")
SETUP = os.path.join(ROOT, "docs", "benchmarks", "local-models", "setup.md")
GUIDE = os.path.join(ROOT, "LOCAL_MODELS.md")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LM = _load("lm_common_for_test", os.path.join(REPRO, "lm_common.py"))


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _files(ext):
    for base, dirs, names in os.walk(os.path.join(BENCH)):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "outputs")]
        for n in sorted(names):
            if n.endswith(ext):
                yield os.path.join(base, n)


def _refuse_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in ("OLLAMA_HOST", "RS_LM_SERVER", "CODEX_OSS_BASE_URL")}
    env.update(extra)
    return env


class ScriptsParse(unittest.TestCase):
    def test_python_parses(self):
        found = list(_files(".py"))
        self.assertGreaterEqual(len(found), 10)
        for p in found:
            compile(_read(p), p, "exec")

    def test_shell_parses(self):
        found = list(_files(".sh"))
        self.assertGreaterEqual(len(found), 15)
        for p in found:
            r = subprocess.run(["bash", "-n", p], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, p + r.stderr)


class Loopback(unittest.TestCase):
    BAD = ("http://0.0.0.0:11434", "http://192.168.1.20:11434", "http://10.0.0.5:11434", "http://localhost:11434",
           "http://[::1]:11434", "https://127.0.0.1:11434", "http://127.0.0.1.example.com:11434",
           "http://example.com:11434", "http://127.0.0.2:11434", "http://127.0.0.1:8080", "0.0.0.0", "ollama.lan:11434")

    def test_require_loopback(self):
        self.assertEqual(LM.require_loopback("http://127.0.0.1:11434"), "http://127.0.0.1:11434")
        self.assertEqual(LM.require_loopback("127.0.0.1:11434"), "http://127.0.0.1:11434")
        for bad in self.BAD:
            with self.assertRaises(SystemExit, msg=bad) as cm:
                LM.require_loopback(bad)
            self.assertEqual(cm.exception.code, 2)

    def test_entry_scripts_refuse_first(self):
        """Every entry script refuses a non-loopback server address before any other step (no server, monitor
        or agent is needed for this test, and none is started)."""
        cmds = [[sys.executable, "-I", os.path.join(REPRO, s), "--check"] for s in ("round1.py", "round2.py", "round3.py")]
        cmds += [[sys.executable, "-I", os.path.join(REPRO, "check.py"), "server", "2"],
                 ["bash", os.path.join(REPRO, "serve.sh"), "2"]]
        for var, value in (("OLLAMA_HOST", "0.0.0.0:11434"), ("RS_LM_SERVER", "http://192.168.1.20:11434"),
                           ("OLLAMA_HOST", "localhost")):
            for cmd in cmds:
                r = subprocess.run(cmd, capture_output=True, text=True, env=_refuse_env(**{var: value}), timeout=60)
                self.assertEqual(r.returncode, 2, (cmd, var, r.stdout, r.stderr))
                self.assertIn("is not the loopback address 127.0.0.1", r.stderr, (cmd, var))

    def test_recorded_scripts_use_loopback_only(self):
        for name in ("round1_2/run_claude.sh", "round3/env3.sh"):
            text = _read(os.path.join(BENCH, "scripts", name))
            self.assertIn("ANTHROPIC_BASE_URL=http://127.0.0.1:11434", text, name)
        self.assertIn('s.bind(("127.0.0.1",port))', _read(os.path.join(BENCH, "scripts", "monitor", "tripwire_proxy.py")))
        self.assertIn("OLLAMA_HOST=127.0.0.1:11434", _read(os.path.join(REPRO, "serve.sh")))
        # the run folder's copy of run_codex.sh sets the loopback address after its unset loop
        sys.path.insert(0, REPRO)
        try:
            import round12
        finally:
            sys.path.remove(REPRO)
        with tempfile.TemporaryDirectory() as d:
            round12.prepare_run_dir(d)
            lines = _read(os.path.join(d, "run_codex.sh")).splitlines()
            i = next(n for n, l in enumerate(lines) if l.startswith("for v in $(env"))
            self.assertTrue(lines[i + 1].startswith("export CODEX_OSS_BASE_URL=http://127.0.0.1:11434/v1 "), lines[i + 1])
            self.assertTrue(os.path.exists(os.path.join(d, "codex-home", "config.toml")))


class NothingFetched(unittest.TestCase):
    """The repro scripts download and install nothing (the reader does that by hand)."""

    def test_no_fetch_or_install_commands(self):
        rx = re.compile(r"\b(?:curl|wget|ollama\s+pull|git\s+clone|git\s+fetch|pip3?\s+install|brew\s+install|npm\s+i(?:nstall)?)\b")
        for base, _, names in os.walk(REPRO):
            for n in names:
                if n.endswith((".py", ".sh")):
                    for i, line in enumerate(_read(os.path.join(base, n)).splitlines(), 1):
                        code = line.split("#", 1)[0] if n.endswith(".sh") else line
                        if rx.search(code) and "yourself" not in code:
                            self.fail("%s:%d %s" % (n, i, line.strip()))

    def test_no_machine_paths(self):
        rx = re.compile(r"/Users/|/home/[a-z]|C:\\\\Users")
        for p in list(_files(".py")) + list(_files(".sh")) + list(_files(".toml")) + [GUIDE]:
            self.assertIsNone(rx.search(_read(p)), p)

    def test_ci_never_runs_them(self):
        wf = os.path.join(ROOT, ".github", "workflows")
        for n in os.listdir(wf):
            text = _read(os.path.join(wf, n))
            self.assertNotIn("local-models", text, n)
            self.assertNotIn("repro/", text, n)


class SettingsMatchSetup(unittest.TestCase):
    def setUp(self):
        self.setup = _read(SETUP)
        self.guide = _read(GUIDE)
        self.rec = LM.RECORDED

    def test_versions_models_commits(self):
        r = self.rec
        for text, name in ((self.setup, "setup.md"), (self.guide, "LOCAL_MODELS.md")):
            self.assertIn("Ollama %s" % r["ollama_version"], text, name)
            self.assertIn("Claude Code", text)
            self.assertIn(r["claude_code_version"], text, name)
            self.assertIn(r["codex_version"], text, name)
            for n, rd in r["rounds"].items():
                self.assertIn("`%s`" % rd["model"], text, (name, n))
                self.assertIn("`%s`" % rd["model_id"], text, (name, n))
                self.assertIn("`%s`" % rd["rungstone_commit"], text, (name, n))
            self.assertIn("`%s`" % r["benchmark_commit"], text, name)
            self.assertIn("STruC++ %s" % r["strucpp_version"], text, name)
            self.assertIn(r["strucpp_sha256"], text, name)
            self.assertIn("{:,}".format(r["strucpp_bytes"]), text, name)

    def test_server_settings(self):
        for k, v in self.rec["server_env"].items():
            self.assertIn("`%s=%s`" % (k, v), self.setup)
        self.assertIn("`OLLAMA_CONTEXT_LENGTH=40960` (round 1) or `65536` (rounds 2 and 3)", self.setup)
        self.assertIn("`OLLAMA_KEEP_ALIVE` 60 min (round 1) or 2 h", self.setup)
        self.assertEqual(self.rec["rounds"][1]["context"], 40960)
        self.assertEqual(self.rec["rounds"][2]["context"], 65536)
        self.assertEqual(self.rec["rounds"][3]["context"], 65536)
        serve = _read(os.path.join(REPRO, "serve.sh"))
        self.assertIn("1) CTX=40960; KA=60m", serve)
        self.assertIn("2|3) CTX=65536; KA=2h", serve)
        for k, v in self.rec["server_env"].items():
            self.assertIn("%s=%s" % (k, v), serve)

    def test_claude_settings(self):
        run_claude = _read(os.path.join(BENCH, "scripts", "round1_2", "run_claude.sh"))
        env3 = _read(os.path.join(BENCH, "scripts", "round3", "env3.sh"))
        for k, v in self.rec["claude_env"].items():
            want = "%s=%s" % (k, v) if v else '%s=""' % k
            for name, text in (("run_claude.sh", run_claude), ("env3.sh", env3)):
                self.assertIn(want, text, (name, k))
            if v:
                self.assertIn("`%s=%s`" % (k, v), self.setup, k)
                self.assertIn("%s=%s" % (k, v), self.guide, k)
            else:
                self.assertIn("an empty `%s`" % k, self.setup)
        for k in self.rec["claude_model_vars"]:
            self.assertIn("`%s`" % k, self.setup, k)
            self.assertIn(k, self.guide, k)
            self.assertIn(k + "=$", run_claude, k)
            self.assertIn(k + "=$", env3, k)
        for k, v in self.rec["proxy_env"].items():
            self.assertIn("%s=%s" % (k, v), run_claude, k)
            self.assertIn("%s=%s" % (k, v), env3, k)
        self.assertIn("--strict-mcp-config", run_claude)
        self.assertIn("--max-turns 30", run_claude)
        self.assertIn("at most 30 turns", self.setup)

    def test_codex_settings(self):
        run_codex = _read(os.path.join(BENCH, "scripts", "round1_2", "run_codex.sh"))
        self.assertIn("codex exec --disable plugins --oss --local-provider ollama", run_codex)
        self.assertIn("-s workspace-write", run_codex)
        self.assertIn("`codex exec --oss --local-provider ollama`", self.setup)
        self.assertIn("sandbox `workspace-write`", self.setup)
        self.assertIn("codex exec --disable plugins --oss --local-provider ollama", self.guide)

    def test_monitor_settings(self):
        self.assertIn("127.0.0.1:18888", self.setup)
        self.assertIn("every 0.2 s", self.setup)
        self.assertEqual(LM.PROXY_PORT, 18888)
        self.assertIn("sleep 0.2", _read(os.path.join(BENCH, "scripts", "monitor", "connmon.sh")))
        self.assertIn("127.0.0.1:18888", self.guide)


class GuideWording(unittest.TestCase):
    """LOCAL_MODELS.md is held to the same wording rules as the rest of the repository's text."""

    def test_wording(self):
        wl = _load("wording_for_local_models", os.path.join(ROOT, "tests", "test_wording_lint.py"))
        text = _read(GUIDE)
        self.assertEqual(wl.wording_hits("LOCAL_MODELS.md", text), [])
        self.assertEqual(wl.local_claim_hits("LOCAL_MODELS.md", text), [])

    def test_states_status(self):
        text = _read(GUIDE)
        for phrase in ("experimental and unsupported", "not good enough to rely on",
                       "does not support routing Claude Code to non-Claude models through any gateway",
                       "They do not see"):
            self.assertIn(phrase, text)


class NotInAnyEdition(unittest.TestCase):
    def test_directory_edition(self):
        lint = _load("directory_lint_for_local_models", os.path.join(ROOT, "tests", "test_directory_lint.py"))
        for path in lint.BUILD.contents():
            self.assertFalse(path.startswith(("tools/", "LOCAL_MODELS")), path)
            self.assertNotIn("local-models", path)

    def test_build_scripts_do_not_name_it(self):
        for n in ("build_codex.py", "build_grok.py", "build_skills.py", "build_directory.py"):
            text = _read(os.path.join(ROOT, "tools", n))
            self.assertNotIn("LOCAL_MODELS", text, n)
            self.assertNotIn("benchmarks", text, n)


if __name__ == "__main__":
    unittest.main()
