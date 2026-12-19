"""Write run results in the shape of the published CSVs, and compare a run with them.

  python3 -I to_csv.py r12 RUN_DIR             -> RUN_DIR/round{1,2}_runs.csv and RUN_DIR/round{1,2}.jsonl
  python3 -I to_csv.py r3 RESULTS_DIR VARIANT OUT_DIR
                                               -> OUT_DIR/round3_rounds.csv and OUT_DIR/round3_tests.csv
                                                  (RESULTS_DIR = the benchmark work copy's results/ folder,
                                                   VARIANT = plain or plugin)
  python3 -I to_csv.py compare MINE.csv PUBLISHED.csv
                                               -> per-row differences on the columns both have

Rounds 1 and 2: the columns a person fills by hand (score, used_skill_or_script, confident_wrong_statement,
deploy_verdict_on_unsafe_change, outside_work_folder, notes) are left empty for you to grade against
docs/benchmarks/local-models/rubrics.md. The outcome is set from the agent's output: answered, max_turns,
died_tool_call_text (the final text is a tool call written as text and no tool ran), stalled (the same after at
least one tool ran), no_answer or not_finished. Check it by hand against rubrics.md when you grade. Round 3 is scored only by
the benchmark's own acceptance tests, so every column is filled from its result files.
"""
import ast
import csv
import glob
import json
import os
import re
import sys

R12_COLUMNS = ["round", "batch", "run_id", "harness", "model", "task", "graded_against", "prompt_variant", "score",
               "max_score", "elapsed_s", "outcome", "used_skill_or_script", "confident_wrong_statement",
               "deploy_verdict_on_unsafe_change", "outside_work_folder", "notes"]
R3_ROUNDS_COLUMNS = ["variant", "level", "attempt", "round", "tests_passed", "tests_total", "compiled", "outcome",
                     "wall_s", "input_tokens", "output_tokens", "first_error"]
R3_TESTS_COLUMNS = ["variant", "level", "attempt", "round", "test", "result", "detail"]
IDENTITY = ("run_id", "harness", "model", "task", "graded_against", "prompt_variant", "max_score")
CUT = 300
TOOL_CALL_TEXT = re.compile(r"<function=|</?tool_call>|<parameter=")   # tool-call inputs are cut at 300 characters, as in the published outputs


def _write(path, columns, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in columns})


# ---------------------------------------------------------------- rounds 1 and 2

def _jsonl(path):
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("{"):
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    return out


def parse_claude(events):
    """Claude Code stream-json: tool_use blocks and the final result event."""
    calls, answer, outcome = [], "", "no_answer"
    for e in events:
        if e.get("type") == "assistant":
            for b in (e.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    calls.append([b.get("name", ""), json.dumps(b.get("input", {}))[:CUT]])
        elif e.get("type") == "result":
            answer = e.get("result") or ""
            if e.get("subtype") == "error_max_turns":
                outcome = "max_turns"
            elif e.get("subtype") == "success" and answer.strip():
                outcome = "answered"
    return calls, answer, outcome


def parse_codex(events):
    """Codex exec --json: completed command and message items."""
    calls, answer = [], ""
    for e in events:
        item = e.get("item") or {}
        if e.get("type") != "item.completed":
            continue
        kind = item.get("type") or item.get("item_type")
        if kind == "command_execution":
            calls.append(["exec", str(item.get("command", ""))[:CUT]])
        elif kind in ("agent_message", "assistant_message"):
            answer = item.get("text", "") or answer
        elif kind in ("mcp_tool_call", "tool_call", "function_call"):
            calls.append([str(item.get("tool") or item.get("name") or kind), json.dumps(item.get("arguments", ""))[:CUT]])
    return calls, answer, ("answered" if answer.strip() else "no_answer")


def r12(run_dir):
    with open(os.path.join(run_dir, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    rows, records = [], []
    for m in manifest["runs"]:
        name = m["run_id"]
        events = _jsonl(os.path.join(run_dir, "out_%s.jsonl" % name))
        parse = parse_claude if m["harness"] == "Claude Code" else parse_codex
        calls, answer, outcome = parse(events)
        if outcome == "answered" and TOOL_CALL_TEXT.search(answer):
            # the model printed a tool call as text and the agent ended the run (rubrics.md outcome names)
            outcome = "stalled" if calls else "died_tool_call_text"
        elapsed = ""
        err = os.path.join(run_dir, "err_%s.txt" % name)
        if os.path.exists(err):
            with open(err, encoding="utf-8", errors="replace") as f:
                found = re.findall(r"^elapsed (\d+)s$", f.read(), re.M)
            elapsed = found[-1] if found else ""
        if not elapsed:
            outcome = "not_finished"
        row = {c: m.get(c, "") for c in IDENTITY}   # graded columns stay empty
        row.update({"round": str(manifest["round"]), "batch": manifest.get("batch", ""), "elapsed_s": elapsed,
                    "outcome": outcome})
        rows.append(row)
        records.append({"run_id": name, "harness": m["harness"], "model": m["model"], "prompt": m["prompt"],
                        "tool_calls": calls, "final_answer": answer})
    n = manifest["round"]
    _write(os.path.join(run_dir, "round%d_runs.csv" % n), R12_COLUMNS, rows)
    with open(os.path.join(run_dir, "round%d.jsonl" % n), "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    return rows


# ---------------------------------------------------------------- round 3

LEVEL_DIRS = ((1, ""), (2, "level2"), (3, "level3"), (4, "level4"))
STRUCPP_ERROR = re.compile(r"source\.st:\d+:\d+: error: (.*)")


def _value(v):
    """His runners write Python values; some result files hold them as their repr strings."""
    if isinstance(v, str):
        try:
            return ast.literal_eval(v)
        except (ValueError, SyntaxError):
            return v
    return v


def _num(v):
    v = _value(v)
    return "" if v is None else str(v)


def r3(results_dir, variant, out_dir):
    rounds, tests = [], []
    for level, sub in LEVEL_DIRS:
        for a in sorted(glob.glob(os.path.join(results_dir, sub, "attempt_0*"))):
            files = sorted(glob.glob(os.path.join(a, "round_*.json")),
                           key=lambda p: int(re.search(r"round_(\d+)\.json$", p).group(1)))
            for p in files:
                with open(p, encoding="utf-8") as f:
                    d = {k: _value(v) for k, v in json.load(f).items()}
                attempt = int(re.search(r"attempt_0*(\d+)$", a).group(1))
                rnd = int(re.search(r"round_(\d+)\.json$", p).group(1))
                compiled = bool(d.get("compiled"))
                wall = d.get("wall_s")
                if compiled:
                    outcome = "compiled"
                elif d.get("note") == "no code block" and wall is not None and float(wall) >= 1800:
                    outcome = "died (1,800 s timeout, no answer)"
                elif d.get("note") == "no code block":
                    outcome = "no code block"
                else:
                    outcome = "did not compile"
                m = STRUCPP_ERROR.search(str(d.get("log_tail") or "")) if not compiled else None
                key = {"variant": variant, "level": str(level), "attempt": str(attempt), "round": str(rnd)}
                rounds.append(dict(key, tests_passed=_num(d.get("passed")), tests_total=_num(d.get("total")),
                                   compiled="yes" if compiled else "no", outcome=outcome, wall_s=_num(wall),
                                   input_tokens=_num(d.get("input_tokens")), output_tokens=_num(d.get("output_tokens")),
                                   first_error=m.group(1).strip() if m else ""))
                if compiled:
                    for t in d.get("tests") or []:
                        tests.append(dict(key, test=t.get("name", ""), result="pass" if t.get("pass") else "fail",
                                          detail=t.get("detail", "")))
    os.makedirs(out_dir, exist_ok=True)
    _write(os.path.join(out_dir, "round3_rounds.csv"), R3_ROUNDS_COLUMNS, rounds)
    _write(os.path.join(out_dir, "round3_tests.csv"), R3_TESTS_COLUMNS, tests)
    return rounds, tests


# ---------------------------------------------------------------- compare

KEYS = (("variant", "level", "attempt", "round", "test"), ("round", "batch", "run_id"))


def compare(mine, published):
    with open(mine, encoding="utf-8") as f:
        a = list(csv.DictReader(f))
    with open(published, encoding="utf-8") as f:
        b = list(csv.DictReader(f))
    cols = [c for c in (b[0].keys() if b else []) if a and c in a[0]]
    key = next((k for k in KEYS if all(c in cols for c in k[:3])), None)
    if key is None:
        print("no common key columns")
        return 1
    key = tuple(c for c in key if c in cols)
    ia = {tuple(r[c] for c in key): r for r in a}
    ib = {tuple(r[c] for c in key): r for r in b}
    diffs = missing = 0
    for k in sorted(set(ia) | set(ib)):
        if k not in ia:
            missing += 1; continue
        if k not in ib:
            print("only in yours:     %s" % (k,)); diffs += 1; continue
        for c in cols:
            if ia[k][c] != ib[k][c]:
                print("%s %s: yours %r, published %r" % (k, c, ia[k][c], ib[k][c])); diffs += 1
    print("%d rows yours, %d published, %d differences in the rows you have, %d published rows you did not run"
          % (len(a), len(b), diffs, missing))
    return 0


def main(argv):
    if len(argv) >= 2 and argv[0] == "r12":
        rows = r12(argv[1]); print("%d runs written" % len(rows)); return 0
    if len(argv) >= 4 and argv[0] == "r3":
        rounds, tests = r3(argv[1], argv[2], argv[3]); print("%d rounds, %d test results written" % (len(rounds), len(tests))); return 0
    if len(argv) >= 3 and argv[0] == "compare":
        return compare(argv[1], argv[2])
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
