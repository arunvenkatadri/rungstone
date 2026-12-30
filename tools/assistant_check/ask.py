"""Ask the AI assistants installed on this machine the questions in questions.txt, and record whether each answer
mentions Rungstone and which web pages it cites. Maintainers only: it is not part of any package.

    python3 tools/assistant_check/ask.py --out FOLDER                       every assistant found, every question
    python3 tools/assistant_check/ask.py --out FOLDER --only codex --ids q01,q02
    python3 tools/assistant_check/ask.py --out FOLDER --summary             the table again, from saved answers

It uses the command line tools' existing sign-in and costs whatever they cost. Each question is a new session in an
empty folder with web search on, and with this machine's own plugins, skills and memory left out as far as each tool
allows, so that a copy of Rungstone installed here does not answer for the web:

- claude          Claude Code, --safe-mode, only its web search and fetch tools
- claude-search   the same, with "Please search the web first." after the question: Claude Code may otherwise answer
                  from what it was trained on
- codex           Codex, without the user's configuration, plugins, apps or memories
- grok            Grok Build, web tools only; on macOS sandbox-exec hides the skill folders from that one process
                  (nothing is changed on disk). Elsewhere it runs only when ~/.grok/skills holds no rungstone skill
- ollama          a model run on this machine, with no web search: qwen2.5:3b, or the one OLLAMA_MODEL names.
                  `ollama serve` must be running; its questions are asked one at a time

FOLDER gets one JSON file per answer (the answer text, the pages it cites, the pages its searches returned and
whether it searched) and summary.md. An answer that is already there is kept, so a stopped run can be continued;
use a new folder for a new run. Whether what an answer says about Rungstone is correct is for a person to judge:
read the answers that summary.md marks.
"""
import argparse
import concurrent.futures
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
URL = re.compile(r"https?://[^\s\"'<>\\)\]}`|]+")
NAME = re.compile(r"rungstone", re.I)
HIDE = (".grok/skills", ".grok/installed-plugins", ".agents", ".claude", ".cursor")


def questions():
    with open(os.path.join(HERE, "questions.txt"), encoding="utf-8") as f:
        return [tuple(line.rstrip("\n").split("\t", 1)) for line in f if line.strip() and not line.startswith("#")]


def claude(q, cwd):
    return ["claude", "-p", q, "--safe-mode", "--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch,WebFetch",
            "--strict-mcp-config", "--no-session-persistence", "--output-format", "stream-json", "--verbose"]


def claude_search(q, cwd):
    return claude(q + " Please search the web first.", cwd)


def codex(q, cwd):
    return ["codex", "exec", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--disable", "memories",
            "--disable", "plugins", "--disable", "apps", "-c", 'web_search="live"', "-s", "read-only",
            "--skip-git-repo-check", "--json", "-C", cwd, q]


def grok(q, cwd):
    cmd = ["grok", "-p", q, "--no-memory", "--no-subagents", "--no-plan", "--tools", "web_search,web_fetch",
           "--allow", "WebFetch", "--output-format", "streaming-messages-json", "--cwd", cwd]
    if platform.system() != "Darwin":
        return cmd
    home = os.path.expanduser("~")
    deny = " ".join('(subpath "%s")' % os.path.join(home, p) for p in HIDE)
    deny += ' (literal "%s")' % os.path.join(home, ".claude.json")
    return ["sandbox-exec", "-p", "(version 1)(allow default)(deny file-read* %s)" % deny] + cmd


def ollama(q, cwd):
    return ["ollama", "run", os.environ.get("OLLAMA_MODEL", "qwen2.5:3b"), q]


ASSISTANTS = {"claude": claude, "claude-search": claude_search, "codex": codex, "grok": grok, "ollama": ollama}


def usable(name):
    tool = name.split("-")[0]
    if not shutil.which(tool):
        return "not installed"
    if tool == "ollama" and subprocess.run(["ollama", "list"], capture_output=True).returncode:
        return "its server is not running (ollama serve)"
    if tool == "grok" and platform.system() != "Darwin":
        skills = os.path.expanduser("~/.grok/skills")
        if os.path.isdir(skills) and any(NAME.search(d) for d in os.listdir(skills)):
            return "a rungstone skill is installed in ~/.grok/skills and cannot be hidden here"
    return None


def events(raw):
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            yield e


def read(name, raw):
    """(final answer, whether the web was searched) from a tool's event stream."""
    if name == "ollama":
        return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw).strip(), False
    text, partial, searched = "", [], False
    for e in events(raw):
        kind = e.get("type")
        if name == "codex":
            item = e.get("item") or {}
            if kind == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text", "")
            searched = searched or item.get("type") == "web_search"
            continue
        if kind == "result":
            if e.get("is_error"):
                return "", searched  # stopped part-way: what it wrote so far is not its answer
            text = e.get("result") or text
        if kind == "assistant":
            for c in (e.get("message") or {}).get("content") or []:
                if c.get("type") == "text":
                    partial.append(c["text"])
                elif "tool_use" in str(c.get("type")):
                    searched = True
    return text or "\n".join(partial), searched


def urls(text):
    return sorted({u.rstrip(".,;:*") for u in URL.findall(text)})


def ask(name, qid, question, out, timeout):
    path = os.path.join(out, "%s-%s.json" % (name, qid))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    start = time.time()
    with tempfile.TemporaryDirectory() as cwd:
        try:
            p = subprocess.run(ASSISTANTS[name](question, cwd), cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=timeout)
            raw, err = p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            raw, err = "", "no answer within %d s" % timeout
    answer, searched = read(name, raw)
    r = {"assistant": name, "id": qid, "question": question, "date": time.strftime("%Y-%m-%d"),
         "seconds": round(time.time() - start), "searched": searched, "mentions": bool(NAME.search(answer)),
         "cited": urls(answer), "answer": answer}
    # the pages the searches returned: everything in the stream that is not in the answer
    r["seen"] = [u for u in urls(raw.replace("\\n", " ").replace("\\/", "/")) if u not in r["cited"]]
    r["seen_rungstone"] = [u for u in r["seen"] + r["cited"] if NAME.search(u)]
    if not answer:
        r["error"] = (err or raw)[-600:]
        return r  # not saved, so the next run asks again
    with open(path, "w", encoding="utf-8") as f:
        json.dump(r, f, indent=1, ensure_ascii=False)
    return r


def summary(results, names):
    by = {(r["assistant"], r["id"]): r for r in results}
    lines = ["# Assistant check", "", "Mentions Rungstone / searched the web / pages cited. `-`: no answer.", "",
             "| | Question | " + " | ".join(names) + " |", "|---|---|" + "---|" * len(names)]
    for qid, q in questions():
        cells = []
        for n in names:
            r = by.get((n, qid))
            cells.append("-" if not r or "error" in r else "%s / %s / %d" % (
                "**yes**" if r["mentions"] else "no", "yes" if r["searched"] else "no", len(r["cited"])))
        if any(c != "-" for c in cells):
            lines.append("| %s | %s | %s |" % (qid, q, " | ".join(cells)))
    lines.append("")
    for n in names:
        for group, what in (("q", "questions that do not name it"), ("n", "questions that name it")):
            got = [r for r in results if r["assistant"] == n and r["id"].startswith(group) and "error" not in r]
            if got:
                lines.append("- %s, %s: mentioned in %d of %d; searched in %d" % (
                    n, what, sum(r["mentions"] for r in got), len(got), sum(r["searched"] for r in got)))
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, help="folder for the answers")
    ap.add_argument("--only", help="comma-separated assistants: " + ", ".join(ASSISTANTS))
    ap.add_argument("--ids", help="comma-separated question ids")
    ap.add_argument("--jobs", type=int, default=6, help="questions asked at the same time, per assistant")
    ap.add_argument("--timeout", type=int, default=300, help="seconds per question")
    ap.add_argument("--summary", action="store_true", help="ask nothing; rewrite summary.md from the saved answers")
    a = ap.parse_args()
    names = a.only.split(",") if a.only else list(ASSISTANTS)
    unknown = [n for n in names if n not in ASSISTANTS]
    if unknown:
        ap.error("unknown assistant: " + ", ".join(unknown))
    os.makedirs(a.out, exist_ok=True)
    results = []
    if a.summary:
        for fn in sorted(os.listdir(a.out)):
            if fn.endswith(".json"):
                with open(os.path.join(a.out, fn), encoding="utf-8") as f:
                    results.append(json.load(f))
    else:
        ids = a.ids.split(",") if a.ids else None
        for n in list(names):
            why = usable(n)
            if why:
                print("skipped %s: %s" % (n, why))
                names.remove(n)
        pools = {n: concurrent.futures.ThreadPoolExecutor(1 if n == "ollama" else a.jobs) for n in names}
        todo = [pools[n].submit(ask, n, qid, q, a.out, a.timeout)
                for n in names for qid, q in questions() if not ids or qid in ids]
        for f in concurrent.futures.as_completed(todo):
            r = f.result()
            results.append(r)
            print("%-14s %s %4ds %s" % (r["assistant"], r["id"], r["seconds"],
                                        "ERROR " + r["error"] if "error" in r else
                                        "mentions Rungstone" if r["mentions"] else "no mention"), flush=True)
    text = summary(results, names)
    with open(os.path.join(a.out, "summary.md"), "w", encoding="utf-8") as f:
        f.write(text)
    print(text)
    return 1 if any("error" in r for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
