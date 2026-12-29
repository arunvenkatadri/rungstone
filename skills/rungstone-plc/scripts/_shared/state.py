"""
state.py - Rungstone project state in .rungstone/ (plain files, git friendly).

  .rungstone/
    project.json         name, sources (path, sha256, format), target, created
    tagmap.json          shared tag map: one entry per signal, used by every skill
    mapping.csv          old -> new address/symbol table produced by Translate
    review_queue.json    flagged changes; engineer approves/edits/rejects each
    verify_results.json  simulation results ("simulated, not hardware-tested")
    dependencies.json    output of dependency_map.py
    verify_history.jsonl every compare run set, one JSON object per line (newest last)
    decisions.log        append-only audit trail (TSV, hash-chained: see log-verify)

Meaning basis vocabulary (tagmap "basis"):
  confirmed  - the engineer confirmed it in this session
  comment    - taken from a rung/tag/declaration comment in the project
  io_map     - taken from an I/O list / module point comment
  inferred   - deduced from how the logic uses it (say why)
  unknown    - no evidence

CLI:
  state.py init [--name NAME] [--dir PATH]
  state.py status
  state.py queue list [--open] [--risk high]
  state.py queue add --risk high --location "rung 3" --issue "..." --fix "..." [--workflow translate]
                    [--artifact FILE ...]   (default: the selected sources and the recorded outputs)
  state.py queue approve ID [ID...] [--note "..."] --instruction "<the engineer's message, verbatim>"
  state.py queue reject ID [ID...] --note "..." --instruction "..."
  state.py queue edit ID --fix "new fix" [--note "..."] --instruction "..."
  state.py queue stale          decided items whose files changed after the decision
  state.py gate-export          exit 2 (blocked) while any high-risk item is open or its decision is stale
  state.py log ACTION DETAIL
  state.py log-verify           check the decisions.log hash chain; exit 1 at the first broken link

Who decided (actor_kind on each decision and log line):
  human_ui                  the engineer clicked in the workbench
  assistant_on_instruction  the assistant applied what the engineer typed in chat; the message is
                            stored verbatim as "instruction" (required)
  cli                       a person ran this command themselves (--actor-kind cli)
  assistant                 (log lines that are not decisions) the assistant ran a script
The skills' copy of this script (scripts/_shared/) defaults to assistant_on_instruction, so a
decision it applies without --instruction is refused, and it accepts --actor-kind cli only from a
terminal a person is typing in; the repository copy defaults to cli. The skills never use
--actor-kind. `state.py log` refuses the actions Rungstone's own commands write (queue.*, export...).

Review items are bound to file hashes: "artifacts" holds the sha256 of each file the item concerns
when it was added, "hashes_seen" the sha256 of the same files when it was decided. A decision whose
files have changed since is stale (computed on read, never stored); re-decide it after looking at the
new files.  decisions.log lines carry prev_hash, the sha256 of the line before: log-verify finds an
edit, insertion or deletion before the last line, and the queue's log_head catches a log cut back past
the latest decision. It is a consistency check, not tamper-proofing.
"""

import argparse
import contextlib
import csv
import datetime as _dt
import functools
import hashlib
import json
import os
import sys
import threading
import uuid

try:
    import fcntl
except ImportError:      # Windows
    fcntl = None

STATE_DIR = ".rungstone"
BASIS = ("confirmed", "comment", "io_map", "inferred", "unknown")
RISKS = ("high", "medium", "low")
STATUSES = ("open", "approved", "edited", "rejected")
ACTOR_KINDS = ("human_ui", "assistant_on_instruction", "cli")
QUEUE_SCHEMA = "rungstone/review_queue@2"
LOG_COLUMNS = ["time", "actor", "action", "item", "detail", "actor_kind", "instruction", "prev_hash"]
LOG_HEADER = "# " + "\t".join(LOG_COLUMNS)
MAPPING_COLUMNS = ["old_address", "old_symbol", "old_description", "old_type", "new_symbol", "new_address",
                   "new_type", "basis", "notes"]
LABEL = "simulated, not hardware-tested"


def now():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def find_dir(start=None, create=False):
    cur = os.path.abspath(start or os.getcwd())
    while True:
        cand = os.path.join(cur, STATE_DIR)
        if os.path.isdir(cand):
            return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    if create:
        d = os.path.join(os.path.abspath(start or os.getcwd()), STATE_DIR)
        os.makedirs(d, exist_ok=True)
        return d
    return None


def _path(d, name):
    return os.path.join(d, name)


def load(d, name, default=None):
    p = _path(d, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


_THREADS = threading.RLock()
_HELD = {}


@contextlib.contextmanager
def locked(d):
    """Commands that change a state folder take turns: what one reads, changes and writes back is not lost to
    another, and each decisions.log line follows the one before it. The lock is on the folder itself, so it adds no
    file and ends with the process. Where the system has no such lock (Windows, some network drives) commands do not
    wait; each file is still written whole (save)."""
    key = os.path.realpath(d)
    with _THREADS:
        fd = None
        if fcntl and not _HELD.get(key):
            fd = os.open(d, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except OSError:
                pass
        _HELD[key] = _HELD.get(key, 0) + 1
        try:
            yield
        finally:
            _HELD[key] -= 1
            if fd is not None:
                os.close(fd)


def takes_turns(f):
    """For a function whose first argument is the state folder it changes."""
    @functools.wraps(f)
    def alone(d, *args, **kw):
        with locked(d):
            return f(d, *args, **kw)
    return alone


@contextlib.contextmanager
def _whole(p, **kw):
    """Write a file under a name of its own, then put it in place in one step: a reader sees the old file or the new
    one, and two writers do not share a half-written one."""
    tmp = "%s.%s.tmp" % (p, uuid.uuid4().hex)
    try:
        with open(tmp, "w", encoding="utf-8", **kw) as f:
            yield f
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def save(d, name, data):
    with _whole(_path(d, name)) as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def escape_field(text):
    """Keep a log field on one TSV cell, reversibly (backslash, tab, newline, carriage return)."""
    return (text or "").replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def unescape_field(text):
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            out.append({"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}.get(text[i + 1], "\\" + text[i + 1]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _line_hash(line):
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _last_line(path):
    """The last non-empty line of a file, without its line ending ('' if none)."""
    if not os.path.exists(path):
        return ""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        pos = f.tell()
        buf = b""
        while pos > 0:
            step = min(4096, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + buf
            if buf.rstrip(b"\r\n").count(b"\n") >= 1:
                break
    lines = [l.rstrip("\r") for l in buf.decode("utf-8", errors="replace").split("\n") if l.strip()]
    return lines[-1] if lines else ""


def _read_lines(path):
    """decisions.log split on \\n only, each without a trailing \\r (a CRLF checkout reads the same)."""
    with open(path, encoding="utf-8", newline="") as f:
        return [l.rstrip("\r") for l in f.read().split("\n")]


LOG_KINDS = ACTOR_KINDS + ("assistant",)
RESERVED_ACTIONS = ("queue.", "export", "verify", "output.", "source.", "init", "project.", "hmi.retarget")


def default_log_kind():
    """Who writes a log line that is not a decision: the assistant when the skills' copy runs, else a person."""
    return "assistant" if default_actor_kind() == "assistant_on_instruction" else "cli"


@takes_turns
def log(d, action, detail="", item="", actor=None, actor_kind=None, instruction=""):
    """Append one line to decisions.log; prev_hash is the sha256 of the line before it. Every line names
    who wrote it (actor_kind: human_ui, assistant_on_instruction, cli, or assistant for a line the
    assistant's run of a script wrote that is not a decision)."""
    actor_kind = actor_kind or default_log_kind()
    if actor_kind not in LOG_KINDS:
        raise ValueError("actor_kind must be one of %s" % (LOG_KINDS,))
    actor = actor or ("assistant" if actor_kind == "assistant" else "engineer")
    p = _path(d, "decisions.log")
    prev = _last_line(p)
    with open(p, "a", encoding="utf-8", newline="") as f:
        if not prev:
            f.write(LOG_HEADER + "\n")
            prev = LOG_HEADER
        f.write("\t".join([now(), escape_field(actor), action, escape_field(item), escape_field(detail), actor_kind,
                           escape_field(instruction), _line_hash(prev)]) + "\n")
    ensure_gitattributes(d)


def ensure_gitattributes(d):
    """Keep git from rewriting decisions.log line endings, which would change every line's hash."""
    p = _path(d, ".gitattributes")
    if not os.path.exists(p):
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write("decisions.log -text\nverify_history.jsonl -text\n")


def log_verify(d):
    """Walk decisions.log: every chained line's prev_hash must be the sha256 of the line before it, which
    finds a line edited, inserted or deleted anywhere before the last line. Lines cut from the end leave
    no trace in the chain itself, so the queue keeps the hash of the log's last line at each decision
    (log_head): cutting the log back past the latest decision is reported too. Lines written after the
    latest decision can still be cut unnoticed. This is a consistency check, not tamper-proofing:
    anyone who can write the files can rewrite the whole chain.
    Lines from before the chain existed (5 columns) are counted, not checked; once the chain has
    started, every later line must be chained."""
    p = _path(d, "decisions.log")
    res = {"ok": True, "log": p, "lines": 0, "chained_lines": 0, "legacy_lines": 0, "first_break": None}
    if not os.path.exists(p):
        res.update(ok=False, error="no decisions.log")
        return res
    lines = _read_lines(p)
    prev, started, seen = None, False, set()
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        res["lines"] += 1
        cols = line.split("\t")
        if line.startswith("#"):
            pass
        elif len(cols) >= len(LOG_COLUMNS):
            started = True
            res["chained_lines"] += 1
            want = _line_hash(prev) if prev is not None else None
            if cols[-1] != want:
                res.update(ok=False, first_break={
                    "line": n, "action": cols[2], "time": cols[0], "prev_hash": cols[-1], "expected": want,
                    "reason": "the line before it was edited, deleted or inserted"})
                return res
        elif started:
            res.update(ok=False, first_break={"line": n, "reason": "unchained line after the chain started"})
            return res
        else:
            res["legacy_lines"] += 1
        seen.add(_line_hash(line))
        prev = line
    head = (load(d, "review_queue.json", {}) or {}).get("log_head") or {}
    if head.get("sha256") and head["sha256"] not in seen:
        res.update(ok=False, first_break={
            "line": res["lines"] + 1, "expected": head["sha256"],
            "reason": "the log was truncated or its last lines edited: the line it ended with at the latest "
                      "decision (%s) is gone" % head.get("at")})
    return res


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@takes_turns
def init(d, name=None):
    proj = load(d, "project.json") or {"name": name or os.path.basename(os.path.dirname(d)), "created": now(),
                                       "sources": [], "target": None, "schema": "rungstone/project@1"}
    if name:
        proj["name"] = name
    save(d, "project.json", proj)
    for fname, default in (("tagmap.json", {"schema": "rungstone/tagmap@1", "tags": {}}),
                           ("review_queue.json", {"schema": QUEUE_SCHEMA, "items": []}),
                           ("verify_results.json", {"schema": "rungstone/verify_results@2", "label": LABEL, "runs": []}),
                           ("dependencies.json", {"schema": "rungstone/dependencies@1"})):
        if load(d, fname) is None:
            save(d, fname, default)
    if not os.path.exists(_path(d, "mapping.csv")):
        write_mapping(d, [])
    if not os.path.exists(_path(d, "decisions.log")):
        with open(_path(d, "decisions.log"), "w", encoding="utf-8", newline="") as f:
            f.write(LOG_HEADER + "\n")
    log(d, "init", "state initialised")
    return proj


@takes_turns
def project(d):
    """project.json, for a caller about to add to it. A state folder without one (an empty .rungstone, or the file
    was deleted) is initialised first; files already in the folder are kept."""
    return load(d, "project.json") or init(d)


@takes_turns
def add_source(d, path, fmt=None):
    proj = project(d)
    rel = os.path.relpath(os.path.realpath(path), os.path.realpath(os.path.dirname(d)))
    entry = {"path": rel, "sha256": sha256(path), "format": fmt, "added": now()}
    proj["sources"] = [s for s in proj["sources"] if s["path"] != entry["path"]] + [entry]
    if not selected_sources(proj):
        proj["selected"] = [rel]  # the first source goes through the workflow until another is chosen
    save(d, "project.json", proj)


def selected_sources(proj):
    """Paths the workflows run on when the user names no files (recorded sources only)."""
    have = [s["path"] for s in proj.get("sources", [])]
    if "selected" not in proj:
        return have  # projects from before selection existed: all sources
    return [p for p in proj["selected"] if p in have]


@takes_turns
def set_selected(d, paths):
    proj = project(d)
    have = set(s["path"] for s in proj["sources"])
    unknown = [p for p in paths if p not in have]
    if unknown:
        return unknown
    proj["selected"] = [s["path"] for s in proj["sources"] if s["path"] in set(paths)]
    save(d, "project.json", proj)
    return []


@takes_turns
def add_output(d, path, workflow=None):
    """Record a generated deliverable (translated code, tag table) so the workbench and export can show it."""
    proj = project(d)
    rel = os.path.relpath(os.path.realpath(path), os.path.realpath(os.path.dirname(d)))
    entry = {"path": rel, "sha256": sha256(path), "workflow": workflow, "added": now()}
    proj["outputs"] = [o for o in proj.get("outputs", []) if o["path"] != rel] + [entry]
    save(d, "project.json", proj)


@takes_turns
def remove_source(d, rel):
    proj = project(d)
    before = len(proj["sources"])
    proj["sources"] = [s for s in proj["sources"] if s["path"] != rel]
    if "selected" in proj:
        proj["selected"] = [p for p in proj["selected"] if p != rel]
    save(d, "project.json", proj)
    return before != len(proj["sources"])


def write_mapping(d, rows):
    with _whole(_path(d, "mapping.csv"), newline="") as f:
        w = csv.DictWriter(f, fieldnames=MAPPING_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def read_mapping(d):
    p = _path(d, "mapping.csv")
    if not os.path.exists(p):
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ---- review queue ---------------------------------------------------------

def migrate_queue(q, d=None):
    """review_queue@1 -> @2 in memory. @1 recorded no hashes, so each item is bound to the project's
    recorded sources and outputs at their recorded sha256 (what the work was done on), and a decision
    made before hash binding is marked legacy_decision: it shows as stale until it is made again."""
    q = q or {}
    q.setdefault("items", [])
    if q.get("schema") != QUEUE_SCHEMA:
        rels = default_artifacts(d) if d else []
        recorded = recorded_hashes(d) if d else {}
        for item in q["items"]:
            if "artifacts" not in item:
                item["artifacts"] = [{"path": r, "sha256": recorded.get(r, file_hash(d, r))} for r in rels]
            if item.get("status", "open") != "open" and "hashes_seen" not in item:
                item["hashes_seen"] = []
                item["legacy_decision"] = True
        q["schema"] = QUEUE_SCHEMA
    return q


def queue(d):
    return migrate_queue(load(d, "review_queue.json", {"schema": QUEUE_SCHEMA, "items": []}), d)


def project_root(d):
    return os.path.dirname(os.path.abspath(d))


def rel_to_project(d, path):
    return os.path.relpath(os.path.realpath(path), os.path.realpath(project_root(d)))


def file_hash(d, rel):
    """sha256 of a project-relative file, or None when it is missing."""
    p = os.path.join(project_root(d), rel)
    return sha256(p) if os.path.isfile(p) else None


def recorded_hashes(d):
    """sha256 of every recorded source and output, as project.json recorded them."""
    proj = load(d, "project.json", {}) or {}
    return dict((x["path"], x.get("sha256")) for x in proj.get("sources", []) + proj.get("outputs", []))


def default_artifacts(d):
    proj = load(d, "project.json", {}) or {}
    return selected_sources(proj) + [o["path"] for o in proj.get("outputs", [])]


def hash_artifacts(d, rels):
    return [{"path": r, "sha256": file_hash(d, r)} for r in rels]


@takes_turns
def queue_add(d, risk, location, issue, fix, workflow="translate", source=None, artifacts=None):
    """artifacts: paths of the output(s) and source(s) the item concerns (default: the selected sources
    and every recorded output); their sha256 is recorded now."""
    if risk not in RISKS:
        raise ValueError("risk must be one of %s" % (RISKS,))
    q = queue(d)
    n = 1 + max([int(i["id"][1:]) for i in q["items"] if i["id"][1:].isdigit()] or [0])
    rels = [rel_to_project(d, a) for a in artifacts] if artifacts else default_artifacts(d)
    item = {"id": "R%d" % n, "risk": risk, "workflow": workflow, "location": location, "issue": issue,
            "proposed_fix": fix, "status": "open", "created": now(),
            "artifacts": hash_artifacts(d, list(dict.fromkeys(rels)))}
    if source:
        item["source"] = source
    q["items"].append(item)
    save(d, "review_queue.json", q)
    log(d, "queue.add", "%s %s: %s" % (risk, location, issue), item["id"])
    return item


class HashMismatch(ValueError):
    """The files changed after the engineer saw them: the decision is not recorded."""


@takes_turns
def queue_decide(d, ids, status, note=None, fix=None, by=None, actor_kind="cli", instruction=None, expected=None):
    """Record a decision with who made it (actor_kind) and the sha256 of the item's files as they are now
    (hashes_seen). assistant_on_instruction needs the engineer's message, stored verbatim.
    expected: {item id: {path: sha256}} the decider was shown; if any file differs now, nothing is
    recorded and HashMismatch is raised."""
    if actor_kind not in ACTOR_KINDS:
        raise ValueError("actor_kind must be one of %s" % (ACTOR_KINDS,))
    if actor_kind == "assistant_on_instruction" and not (instruction or "").strip():
        raise ValueError("assistant_on_instruction needs the engineer's message as instruction")
    q = queue(d)
    if expected is not None:
        changed = []
        for item in q["items"]:
            if item["id"] in ids:
                shown = expected.get(item["id"]) or {}
                for a in item.get("artifacts", []):
                    cur = file_hash(d, a["path"])
                    if shown.get(a["path"]) != cur:
                        changed.append({"id": item["id"], "path": a["path"], "shown": shown.get(a["path"]),
                                        "now": cur})
        if changed:
            raise HashMismatch(changed)
    done = []
    for item in q["items"]:
        if item["id"] in ids:
            # the decision also covers files recorded since the item was added: the engineer decides with
            # the current sources and outputs in front of them
            have = set(a["path"] for a in item.get("artifacts", []))
            item["artifacts"] = item.get("artifacts", []) + hash_artifacts(
                d, [r for r in default_artifacts(d) if r not in have])
            item.pop("legacy_decision", None)
            item["status"] = status
            item["decided_at"] = now()
            item["decided_by"] = by or "engineer"
            item["actor_kind"] = actor_kind
            if instruction:
                item["instruction"] = instruction
            else:
                item.pop("instruction", None)
            item["hashes_seen"] = hash_artifacts(d, [a["path"] for a in item.get("artifacts", [])])
            if note:
                item["resolution"] = note
            if fix:
                item["previous_fix"] = item.get("proposed_fix")
                item["proposed_fix"] = fix
            done.append(item["id"])
            log(d, "queue." + status, note or fix or "", item["id"], actor=by, actor_kind=actor_kind,
                instruction=instruction or "")
    if done:
        q["log_head"] = {"sha256": _line_hash(_last_line(_path(d, "decisions.log"))), "at": now()}
    save(d, "review_queue.json", q)
    missing = sorted(set(ids) - set(done))
    return done, missing


def item_stale(d, item):
    """Why a decided item no longer covers its files: [{path, seen, now, reason}]. A file the decision did
    not see counts as changed, and so does every decision made before decisions were bound to hashes."""
    if item.get("status", "open") == "open":
        return []
    if item.get("legacy_decision"):
        return [{"path": None, "seen": None, "now": None,
                 "reason": "decided before decisions were bound to file hashes; decide it again"}]
    seen = dict((a["path"], a.get("sha256")) for a in item.get("hashes_seen", []))
    out = []
    for a in item.get("artifacts", []):
        cur = file_hash(d, a["path"])
        if a["path"] not in seen:
            out.append({"path": a["path"], "seen": None, "now": cur, "reason": "not seen by the decision"})
        elif cur != seen[a["path"]]:
            out.append({"path": a["path"], "seen": seen[a["path"]], "now": cur,
                        "reason": "missing" if cur is None else "changed after the decision"})
    return out


def stale_items(d, risk=None):
    """Decided items whose files changed after the decision, each with a "stale" list."""
    out = []
    for i in queue(d)["items"]:
        if risk is None or i["risk"] == risk:
            st = item_stale(d, i)
            if st:
                out.append(dict(i, stale=st))
    return out


# ---- verify results -------------------------------------------------------

VERIFY_SCHEMA = "rungstone/verify_results@2"
HISTORY_SCHEMA = "rungstone/verify_history@1"
RUN_HASHES = ("source_sha256", "target_sha256", "scenarios_sha256", "mapping_sha256")


def migrate_verify(vr):
    """verify_results@1 -> @2 in memory: @1 recorded no file hashes, so they are None and export says the
    files were not simulated against these exact bytes."""
    vr = vr or {}
    if vr and vr.get("schema") != VERIFY_SCHEMA:
        for k in RUN_HASHES + ("engine", "engine_version", "run_at"):
            vr.setdefault(k, None)
        vr["schema"] = VERIFY_SCHEMA
    return vr


def verify_results(d):
    """The latest compare run set ({} when none was recorded)."""
    return migrate_verify(load(d, "verify_results.json", {}) or {})


@takes_turns
def record_verify(d, res):
    """Save a compare run set: verify_results.json keeps the latest, verify_history.jsonl gets every one."""
    save(d, "verify_results.json", res)
    append_history(d, res)


@takes_turns
def append_history(d, runset):
    with open(_path(d, "verify_history.jsonl"), "a", encoding="utf-8", newline="") as f:
        f.write(json.dumps(dict(runset, schema=HISTORY_SCHEMA), ensure_ascii=False, sort_keys=True) + "\n")


def run_targets(runset):
    """[{path, sha256}] a run set simulated as its target(s)."""
    if runset.get("targets"):
        return runset["targets"]
    if runset.get("target_sha256"):
        return [{"path": runset.get("target_path"), "sha256": runset["target_sha256"]}]
    return []


def verify_history(d):
    """Every recorded run set, oldest first. Before verify_history.jsonl existed, the latest set (if it
    carries hashes) stands in."""
    p = _path(d, "verify_history.jsonl")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]
    vr = verify_results(d)
    return [vr] if run_targets(vr) else []


def open_items(d, risk=None):
    return [i for i in queue(d)["items"] if i["status"] == "open" and (risk is None or i["risk"] == risk)]


def default_actor_kind():
    """The skills run their vendored copy (scripts/_shared/state.py): decisions there are applied by the
    assistant on the engineer's instruction. The repository copy is run by people."""
    here = os.path.basename(os.path.dirname(os.path.abspath(__file__)))
    return "assistant_on_instruction" if here == "_shared" else "cli"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Rungstone project state")
    ap.add_argument("--dir", help="project folder (default: search upward from cwd)")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("init")
    p.add_argument("--name")
    p.add_argument("--target", help="target platform, e.g. siemens-scl, rockwell, iec-st, openplc")
    p = sub.add_parser("source", help="record input files (path + sha256) in project.json")
    p.add_argument("files", nargs="+")
    p.add_argument("--format", help="format as reported by parse_project.py, e.g. l5x, ladder-text, siemens-scl")
    p = sub.add_parser("output", help="record generated files (translated code, tag tables) for the workbench")
    p.add_argument("files", nargs="+")
    p.add_argument("--workflow", default="translate")
    p = sub.add_parser("select", help="choose which recorded sources the workflows run on")
    p.add_argument("paths", nargs="*", help="source paths as listed in project.json")
    p.add_argument("--all", action="store_true")
    p.add_argument("--none", action="store_true")
    sub.add_parser("status")
    sub.add_parser("gate-export")
    sub.add_parser("log-verify", help="check the decisions.log hash chain (exit 1 at the first broken link)")
    p = sub.add_parser("log")
    p.add_argument("action")
    p.add_argument("detail", nargs="?", default="")
    q = sub.add_parser("queue")
    qs = q.add_subparsers(dest="qcmd")
    ql = qs.add_parser("list")
    ql.add_argument("--open", action="store_true")
    ql.add_argument("--risk", choices=RISKS)
    qa = qs.add_parser("add")
    qa.add_argument("--risk", choices=RISKS, required=True)
    qa.add_argument("--location", required=True)
    qa.add_argument("--issue", required=True)
    qa.add_argument("--fix", required=True)
    qa.add_argument("--workflow", default="translate")
    qa.add_argument("--artifact", action="append", default=[],
                    help="a file the item concerns (repeat); default: the selected sources and recorded outputs")
    qs.add_parser("stale", help="decided items whose files changed after the decision")
    kind = default_actor_kind()
    deciders = []
    for name in ("approve", "reject"):
        x = qs.add_parser(name)
        x.add_argument("ids", nargs="+")
        x.add_argument("--note", required=(name == "reject"))
        deciders.append(x)
    qe = qs.add_parser("edit")
    qe.add_argument("id")
    qe.add_argument("--fix", required=True)
    qe.add_argument("--note")
    deciders.append(qe)
    for x in deciders:
        x.add_argument("--by", help="name recorded as the decision maker (default: engineer)")
        x.add_argument("--actor-kind", choices=("assistant_on_instruction", "cli"), default=kind,
                       help="who is applying the decision (default here: %s)" % kind)
        x.add_argument("--instruction", help="the engineer's chat message, verbatim (needed for "
                                             "assistant_on_instruction)")
    args = ap.parse_args(argv)

    if args.cmd == "init":
        d = find_dir(args.dir, create=False) if args.dir is None else None
        d = d or find_dir(args.dir or os.getcwd(), create=True)
        with locked(d):
            proj = init(d, args.name)
            if args.target:
                proj["target"] = args.target
                save(d, "project.json", proj)
        print(json.dumps({"state_dir": d, "project": proj["name"], "target": proj.get("target")}))
        return 0
    d = find_dir(args.dir)
    if d is None:
        print(json.dumps({"error": "no .rungstone/ folder found; run state.py init"}))
        return 1
    if args.cmd == "status":
        q = queue(d)["items"]
        counts = dict(("%s_%s" % (r, s), sum(1 for i in q if i["risk"] == r and i["status"] == s))
                      for r in RISKS for s in STATUSES)
        print(json.dumps({"state_dir": d, "project": load(d, "project.json", {}).get("name"),
                          "target": load(d, "project.json", {}).get("target"),
                          "sources": [s["path"] for s in load(d, "project.json", {}).get("sources", [])],
                          "selected": selected_sources(load(d, "project.json", {})),
                          "mapping_rows": len(read_mapping(d)),
                          "tagmap_entries": len(load(d, "tagmap.json", {}).get("tags", {})),
                          "queue": counts, "stale_high": [i["id"] for i in stale_items(d, "high")],
                          "export_blocked": bool(open_items(d, "high") or stale_items(d, "high"))}, indent=2))
        return 0
    if args.cmd == "gate-export":
        hi = open_items(d, "high")
        stale = stale_items(d, "high")
        if hi or stale:
            why = (["%d high-risk review item(s) still open" % len(hi)] if hi else []) + \
                  (["%d high-risk decision(s) stale: their files changed after the decision" % len(stale)] if stale else [])
            print(json.dumps({"blocked": True, "reason": "; ".join(why),
                              "open_high": [{"id": i["id"], "location": i["location"], "issue": i["issue"]} for i in hi],
                              "stale_high": [{"id": i["id"], "location": i["location"], "stale": i["stale"]}
                                             for i in stale]}))
            return 2
        print(json.dumps({"blocked": False, "open_medium_low": len(open_items(d))}))
        return 0
    if args.cmd == "log-verify":
        res = log_verify(d)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    if args.cmd == "log":
        if args.action.startswith(RESERVED_ACTIONS):
            print(json.dumps({"error": "%r is written by Rungstone's own commands, not by state.py log (decisions go "
                                       "through state.py queue)" % args.action}))
            return 1
        log(d, args.action, args.detail)
        return 0
    if args.cmd == "output":
        missing = [f for f in args.files if not os.path.isfile(f)]
        if missing:
            print(json.dumps({"error": "not a file", "files": missing}))
            return 1
        for f in args.files:
            add_output(d, f, args.workflow)
            log(d, "output.added", "%s (%s)" % (f, args.workflow))
        print(json.dumps({"outputs": load(d, "project.json").get("outputs", [])}))
        return 0
    if args.cmd == "select":
        proj = project(d)
        paths = [] if args.none else ([s["path"] for s in proj["sources"]] if args.all else args.paths)
        unknown = set_selected(d, paths)
        if unknown:
            print(json.dumps({"error": "not recorded sources; add them with state.py source", "paths": unknown}))
            return 1
        log(d, "source.selected", ", ".join(paths) or "(none)")
        print(json.dumps({"selected": selected_sources(load(d, "project.json"))}))
        return 0
    if args.cmd == "source":
        missing = [f for f in args.files if not os.path.isfile(f)]
        if missing:
            print(json.dumps({"error": "not a file", "files": missing}))
            return 1
        for f in args.files:
            add_source(d, f, args.format)
            log(d, "source.added", f)
        print(json.dumps({"sources": load(d, "project.json")["sources"]}))
        return 0
    if args.cmd == "queue":
        if args.qcmd == "list":
            items = [i for i in queue(d)["items"] if (not args.open or i["status"] == "open") and
                     (not args.risk or i["risk"] == args.risk)]
            print(json.dumps(items, indent=2, ensure_ascii=False))
        elif args.qcmd == "add":
            missing = [f for f in args.artifact if not os.path.isfile(f)]
            if missing:
                print(json.dumps({"error": "not a file", "files": missing}))
                return 1
            print(json.dumps(queue_add(d, args.risk, args.location, args.issue, args.fix, args.workflow,
                                       artifacts=args.artifact)))
        elif args.qcmd == "stale":
            print(json.dumps(stale_items(d), indent=2, ensure_ascii=False))
        elif args.qcmd in ("approve", "reject", "edit"):
            if args.actor_kind == "cli" and default_actor_kind() == "assistant_on_instruction" and \
                    not sys.stdin.isatty():
                print(json.dumps({"error": "--actor-kind cli means a person typed this command in a terminal; "
                                           "none is attached. The assistant applies decisions with --instruction."}))
                return 1
            if args.actor_kind == "assistant_on_instruction" and not (args.instruction or "").strip():
                print(json.dumps({"error": "a decision applied for the engineer needs their message: add "
                                           "--instruction \"<what they typed, verbatim>\". A person running this "
                                           "command themselves uses --actor-kind cli."}))
                return 1
            ids, status = ({args.id}, "edited") if args.qcmd == "edit" else \
                (set(args.ids), "approved" if args.qcmd == "approve" else "rejected")
            done, missing = queue_decide(d, ids, status, args.note, getattr(args, "fix", None), by=args.by,
                                         actor_kind=args.actor_kind, instruction=args.instruction)
            print(json.dumps({"updated": done, "not_found": missing}))
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
