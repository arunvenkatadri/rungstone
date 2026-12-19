"""Shared helpers for the local-model reproduction scripts (branch local-models only).

Experimental and unsupported. Nothing here is part of Rungstone or of any packaged edition, and nothing here is
run by CI or on install. These helpers never download or install anything: they check that the model server is
on loopback, start and stop the two outbound-connection monitors in ../scripts/monitor/, copy the recorded run
scripts into a run folder, and run them.

The recorded settings are in docs/benchmarks/local-models/setup.md; RECORDED below must match it
(tests/test_local_models_repro.py checks that).
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.dirname(HERE)                      # tools/benchmarks/local-models
SCRIPTS = os.path.join(BENCH, "scripts")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(BENCH)))
DOCS = os.path.join(ROOT, "docs", "benchmarks", "local-models")

# The one model server address the recorded run scripts use (run_claude.sh and env3.sh hard-code it).
LOOPBACK_HOST = "127.0.0.1"
SERVER_PORT = 11434
RECORDED_SERVER = "http://%s:%d" % (LOOPBACK_HOST, SERVER_PORT)
PROXY_PORT = 18888

RECORDED = {
    "ollama_version": "0.35.1",
    "claude_code_version": "2.1.346",
    "codex_version": "0.177.4",
    "rounds": {
        1: {"model": "qwen3:32b", "model_id": "030ee887880f", "context": 40960, "keep_alive": "60m",
            "rungstone_commit": "8befcb2", "size": "about 20 GB download (Q4_K_M), 31 GB resident at 40,960 context"},
        2: {"model": "qwen3-coder:30b", "model_id": "06c1097efce0", "context": 65536, "keep_alive": "2h",
            "rungstone_commit": "35b4c66", "size": "18,556,688,736 bytes (about 18.6 GB), 25 GB resident at 65,536 context"},
        3: {"model": "qwen3-coder:30b", "model_id": "06c1097efce0", "context": 65536, "keep_alive": "2h",
            "rungstone_commit": "a66a90f", "size": "the same weights as round 2"},
    },
    "server_env": {"OLLAMA_NO_CLOUD": "1", "OLLAMA_FLASH_ATTENTION": "1"},
    "claude_env": {
        "ANTHROPIC_BASE_URL": RECORDED_SERVER, "ANTHROPIC_AUTH_TOKEN": "ollama", "ANTHROPIC_API_KEY": "",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1",
        "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_ATTRIBUTION_HEADER": "0", "API_TIMEOUT_MS": "1800000",
        "API_FORCE_IDLE_TIMEOUT": "0",
    },
    "claude_model_vars": ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                          "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"),
    "proxy_env": {"HTTPS_PROXY": "http://127.0.0.1:%d" % PROXY_PORT, "HTTP_PROXY": "http://127.0.0.1:%d" % PROXY_PORT,
                  "NO_PROXY": "localhost,127.0.0.1"},
    "benchmark_commit": "c76be86",
    "strucpp_version": "0.8.1",
    "strucpp_sha256": "f4d8be358138216887f8ca3d338ab985b4add7463b70bc551f6397572ed6ae0d",
    "strucpp_bytes": 22711991,
}


class Refused(SystemExit):
    """Exit code 2 with a message on stderr."""

    def __init__(self, msg):
        sys.stderr.write("refused: %s\n" % msg)
        super().__init__(2)


def require_loopback(url):
    """Refuse unless the model server address is http://127.0.0.1:11434, the address the recorded scripts use.
    Host names (localhost included), other addresses and other ports are refused."""
    if "://" not in url:
        url = "http://" + url
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise Refused("model server address %r cannot be read" % url)
    if parts.scheme != "http" or host != LOOPBACK_HOST:
        raise Refused("model server address %r is not the loopback address %s; these scripts talk to a model server on %s only"
                      % (url, LOOPBACK_HOST, RECORDED_SERVER))
    if port != SERVER_PORT:
        raise Refused("model server address %r: the recorded run scripts use %s only" % (url, RECORDED_SERVER))
    return RECORDED_SERVER


def check_environment():
    """Every address setting the agents or Ollama could read must be the loopback server, or unset."""
    require_loopback(os.environ.get("RS_LM_SERVER", RECORDED_SERVER))
    if os.environ.get("OLLAMA_HOST"):
        require_loopback(os.environ["OLLAMA_HOST"])
    for var in ("CODEX_OSS_BASE_URL",):
        if os.environ.get(var):
            raise Refused("%s is set; unset it (the run scripts set the server address themselves)" % var)


def listeners(port):
    """Addresses something listens on for a TCP port, from lsof (no administrator rights needed)."""
    p = subprocess.run(["lsof", "-nP", "-iTCP:%d" % port, "-sTCP:LISTEN"], capture_output=True, text=True)
    out = []
    for line in p.stdout.splitlines()[1:]:
        cols = line.split()
        if len(cols) >= 9:
            out.append(cols[8])
    return out


def require_loopback_listener():
    """The model server must be up and listening on 127.0.0.1:11434 only (not on all interfaces)."""
    addrs = listeners(SERVER_PORT)
    if not addrs:
        raise Refused("nothing listens on %s; start the model server with repro/serve.sh first" % RECORDED_SERVER)
    bad = [a for a in addrs if a != "%s:%d" % (LOOPBACK_HOST, SERVER_PORT)]
    if bad:
        raise Refused("the model server listens on %s; it must listen on %s:%d only (OLLAMA_HOST=%s:%d)"
                      % (", ".join(bad), LOOPBACK_HOST, SERVER_PORT, LOOPBACK_HOST, SERVER_PORT))


def server_get(path):
    """GET from the loopback model server, with any proxy setting ignored."""
    import urllib.request
    url = require_loopback(RECORDED_SERVER) + path
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def require_model(tag, model_id):
    """The model must already be on the server; these scripts never pull it."""
    names = {m.get("name"): m for m in server_get("/api/tags").get("models", [])}
    if tag not in names:
        raise Refused("model %s is not on the server; pull it yourself first (ollama pull %s)" % (tag, tag))
    digest = names[tag].get("digest", "")
    if not digest.startswith(model_id):
        sys.stderr.write("note: %s has model ID %s, not the recorded %s; results may differ\n"
                         % (tag, digest[:12], model_id))
    return digest[:12]


# ---------------------------------------------------------------- run folder and monitors

def make_run_dir(run_dir, round_name):
    run_dir = os.path.abspath(run_dir or os.path.join("/tmp", "rs-lm-runs", "%s-%s" % (round_name, time.strftime("%Y%m%d-%H%M%S"))))
    os.makedirs(run_dir, exist_ok=True)
    return run_dir


def copy_scripts(run_dir, groups):
    """Copy the recorded scripts flat into the run folder. The monitor wrappers read the agents' PID files from
    their own folder, so the run scripts and the monitors must sit in the same folder, as they did on the test
    machine. The files in the repository are never written to."""
    for g in groups:
        src = os.path.join(SCRIPTS, g)
        for name in sorted(os.listdir(src)):
            shutil.copy2(os.path.join(src, name), os.path.join(run_dir, name))
            if name.endswith(".sh"):
                os.chmod(os.path.join(run_dir, name), 0o755)


def start_monitors(run_dir, mode):
    """Start the blocking proxy (127.0.0.1:18888), the PID-list wrapper and the socket monitor in the run folder."""
    if listeners(PROXY_PORT):
        raise Refused("port %d is in use; stop the other monitor first (monitors.py stop RUN_DIR)" % PROXY_PORT)
    wrap = "mon_wrap_round3.sh" if mode == "round3" else "mon_wrap.sh"
    copy_scripts(run_dir, ["monitor"])
    procs = {}
    log = open(os.path.join(run_dir, "monitors.out"), "a")
    procs["proxy"] = subprocess.Popen([sys.executable, "-I", os.path.join(run_dir, "tripwire_proxy.py"), str(PROXY_PORT),
                                       os.path.join(run_dir, "proxy.log")], stdout=log, stderr=log, start_new_session=True)
    procs["pidlist"] = subprocess.Popen(["bash", os.path.join(run_dir, wrap)], stdout=log, stderr=log, start_new_session=True)
    procs["sockets"] = subprocess.Popen(["bash", os.path.join(run_dir, "connmon.sh"), os.path.join(run_dir, "connmon.log"),
                                         os.path.join(run_dir, "pids.txt")], stdout=log, stderr=log, start_new_session=True)
    open(os.path.join(run_dir, "proxy.log"), "a").close()
    with open(os.path.join(run_dir, "monitors.json"), "w") as f:
        json.dump({"mode": mode, "pids": {k: p.pid for k, p in procs.items()}, "started": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
    for _ in range(50):
        if listeners(PROXY_PORT):
            break
        time.sleep(0.1)
    else:
        stop_monitors(run_dir)
        raise Refused("the blocking proxy did not start; see %s" % os.path.join(run_dir, "monitors.out"))
    time.sleep(1.0)   # let the PID-list wrapper write pids.txt once
    return procs


def stop_monitors(run_dir):
    path = os.path.join(run_dir, "monitors.json")
    if not os.path.exists(path):
        return False
    with open(path) as f:
        pids = json.load(f)["pids"]
    for pid in pids.values():
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    os.rename(path, path + ".stopped")
    return True


def control_proxy(run_dir):
    """Positive control 1, as in setup.md: a CONNECT request for example.com:443 sent to the blocking proxy on
    127.0.0.1. Only the proxy is contacted; the proxy logs the line and answers 403."""
    before = _lines(os.path.join(run_dir, "proxy.log"))
    s = socket.create_connection((LOOPBACK_HOST, PROXY_PORT), timeout=5)
    try:
        s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
        reply = s.recv(200)
    finally:
        s.close()
    time.sleep(0.3)
    after = _lines(os.path.join(run_dir, "proxy.log"))
    ok = reply.startswith(b"HTTP/1.1 403") and any("CONNECT example.com:443" in l for l in after[len(before):])
    return ok


def control_socket(run_dir, pid_file_name):
    """Positive control 2, as in setup.md, and opt-in only: a child Python process opens a TCP connection to
    1.1.1.1:443 (no data is sent) and holds it for 3 s while its PID is in the monitored list. This is a real
    outbound connection; it is made only when you ask for it with --socket-control."""
    before = _lines(os.path.join(run_dir, "connmon.log"))
    code = "import socket,time;s=socket.create_connection(('1.1.1.1',443),timeout=5);time.sleep(3);s.close()"
    child = subprocess.Popen([sys.executable, "-I", "-c", code])
    pid_file = os.path.join(run_dir, pid_file_name)
    with open(pid_file, "w") as f:
        f.write("%d\n" % child.pid)
    child.wait()
    time.sleep(0.5)
    os.remove(pid_file)
    after = _lines(os.path.join(run_dir, "connmon.log"))
    return child.returncode == 0 and any("1.1.1.1:443" in l for l in after[len(before):])


def _lines(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


def network_row(run_dir, round_no, run_set, runs, controls):
    """One row in the shape of docs/benchmarks/local-models/network.csv, from the two monitor logs."""
    proxy = _lines(os.path.join(run_dir, "proxy.log"))
    # connmon.sh logs a socket at every 0.2 s poll; count each socket once (the line without its time stamp)
    socks = sorted({l.split(" ", 1)[-1] for l in _lines(os.path.join(run_dir, "connmon.log"))})
    targets = sorted({l.split(" ", 2)[2] if l.count(" ") >= 2 else l for l in proxy})
    caught = []
    if controls.get("proxy") is not None:
        caught.append("proxy " + ("caught" if controls["proxy"] else "NOT caught"))
    if controls.get("socket") is not None:
        caught.append("socket " + ("caught" if controls["socket"] else "NOT caught"))
    return {"round": str(round_no), "run_set": run_set, "runs": str(runs),
            "proxy_tripwire_entries": str(len(proxy)) + ((" (" + ", ".join(targets) + ")") if targets else ""),
            "non_loopback_sockets": str(len(socks)),
            "positive_controls": ", ".join(caught) or "not run",
            "notes": "from proxy.log and connmon.log in %s" % os.path.basename(run_dir)}


def run_controls(run_dir, pid_file_name, socket_control):
    """Run the positive controls before a round, then move their log lines to controls.log so the round's
    counts in proxy.log and connmon.log start at zero."""
    controls = {"proxy": control_proxy(run_dir), "socket": None}
    p = os.path.join(run_dir, "proxy.log")
    lines = _lines(p)
    with open(os.path.join(run_dir, "controls.log"), "a") as f:
        f.write("proxy control: %s\n" % ("caught" if controls["proxy"] else "NOT caught"))
        for l in lines:
            f.write("  proxy.log: %s\n" % l)
    open(p, "w").close()
    if socket_control:
        controls["socket"] = control_socket(run_dir, pid_file_name)
        c = os.path.join(run_dir, "connmon.log")
        lines = _lines(c)
        with open(os.path.join(run_dir, "controls.log"), "a") as f:
            f.write("socket control: %s\n" % ("caught" if controls["socket"] else "NOT caught"))
            for l in lines:
                f.write("  connmon.log: %s\n" % l)
        open(c, "w").close()
    return controls
