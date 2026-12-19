"""Preflight checks for the local-model reproduction. Downloads and installs nothing.

  python3 -I check.py env        model server address settings must be loopback 127.0.0.1:11434 (or unset)
  python3 -I check.py server N   also: the server listens on 127.0.0.1:11434 only and has round N's model
                                 (N = 1, 2 or 3), and the agent versions against those recorded in setup.md
Exit code 2 and a "refused:" line when a check fails.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lm_common as lm  # noqa: E402


def version(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (p.stdout or p.stderr).strip().splitlines()[-1] if (p.stdout or p.stderr).strip() else ""


def server(round_no, quiet=False):
    lm.check_environment()
    lm.require_loopback_listener()
    r = lm.RECORDED["rounds"][round_no]
    model_id = lm.require_model(r["model"], r["model_id"])
    v = lm.server_get("/api/version").get("version", "")
    notes = ["server %s: Ollama %s, model %s (%s)" % (lm.RECORDED_SERVER, v, r["model"], model_id)]
    if v != lm.RECORDED["ollama_version"]:
        notes.append("note: Ollama %s, recorded %s" % (v, lm.RECORDED["ollama_version"]))
    for name, cmd, want in (("Claude Code", ["claude", "--version"], lm.RECORDED["claude_code_version"]),
                            ("Codex CLI", ["codex", "--version"], lm.RECORDED["codex_version"])):
        got = version(cmd)
        notes.append("%s: %s%s" % (name, got or "not found", "" if want in got else " (recorded %s)" % want))
    if not quiet:
        print("\n".join(notes))
    return notes


def main(argv):
    if argv[:1] == ["env"]:
        lm.check_environment()
        return 0
    if len(argv) == 2 and argv[0] == "server" and argv[1] in ("1", "2", "3"):
        server(int(argv[1]))
        return 0
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
