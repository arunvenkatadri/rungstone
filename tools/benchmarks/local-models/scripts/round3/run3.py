"""Wrapper: run Nobili's own runners unchanged, but log and survive a failed model call.
Usage: python3 run3.py {1|2|3|4} [runner args...]   (cwd = benchmark harness/)"""
import json, os, sys, time, traceback
sys.path.insert(0, os.getcwd())
import run_claude
LOG = os.environ["R3_ERRLOG"]

PLUGIN = os.environ.get("R3_PLUGIN")
NOTE = ("You have the Rungstone plugin. First load the rungstone:rungstone-plc skill with the Skill tool and follow "
        "its rules. Before you hand in, save your program as program.st in the working directory and run the skill's "
        "checks on it: python3 -I %s/skills/rungstone-plc/scripts/lint.py program.st and "
        "python3 -I %s/skills/rungstone-plc/scripts/openplc_check.py program.st (see --help), and fix what they find.\n\n")
def plugin_call(text, model):
    import shutil, subprocess, tempfile
    exe = shutil.which("claude")
    allow = ["Skill", "Read(./**)", "Write(./**)", "Edit(./**)", "Read(/%s/**)" % PLUGIN,
             "Bash(python3 -I %s/skills/rungstone-plc/scripts/*)" % PLUGIN]
    cmd = [exe, "-p", "--tools", "Skill,Read,Write,Edit,Bash", "--allowedTools", *allow,
           "--permission-mode", "dontAsk", "--plugin-dir", PLUGIN, "--max-turns", "30",
           "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
           "--model", model, "--output-format", "json", "--system-prompt", run_claude.SYSTEM]
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="r3plug-") as tmp:
        p = subprocess.run(cmd, input=(NOTE % (PLUGIN, PLUGIN)) + text, capture_output=True, text=True,
                           encoding="utf-8", cwd=tmp, timeout=1800)
    d = json.loads(p.stdout)
    if d.get("is_error"):
        raise RuntimeError(str(d.get("subtype")) + ": " + str(d.get("result"))[:500])
    d["_wall_s"] = round(time.time() - t0, 1)
    return d
_orig = plugin_call if PLUGIN else run_claude.call_claude
def safe_call(text, model):
    t0 = time.time()
    try:
        return _orig(text, model)
    except Exception as e:
        with open(LOG, "a") as f:
            f.write(json.dumps({"t": time.strftime("%H:%M:%S"), "wall_s": round(time.time() - t0, 1),
                                "error": repr(e)[:2000]}) + "\n")
        return {"result": "", "_wall_s": round(time.time() - t0, 1), "_error": repr(e)[:300]}
run_claude.call_claude = safe_call
level, rest = sys.argv[1], sys.argv[2:]
if level == "1":
    sys.argv = ["run_claude.py"] + rest; run_claude.main()
elif level in ("2", "3"):
    import ladder_claude; sys.argv = ["ladder_claude.py", level] + rest; ladder_claude.main()
else:
    import level4; sys.argv = ["level4.py", "run"] + rest; level4.main()
