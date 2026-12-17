"""
export.py - package approved Rungstone deliverables for the vendor IDE.

Copies the given files into export/<timestamp>/ next to .rungstone/, never
modifies the originals, and writes MANIFEST.md (files + sha256, the checks
below, review decisions with who made them and how, verification, safety
exclusions).  This script makes no network calls and downloads nothing to a
controller: the engineer imports the files into Studio 5000 / TIA Portal /
CODESYS / TwinCAT / the HMI tool.

Refuses (exit 2) unless the bytes being exported are the bytes that were reviewed:
  - any high-risk review item is open;
  - a file contains safety-instruction calls;
  - a file is not a recorded output (state.py output); --allow-unrecorded
    exports it anyway and says so in MANIFEST;
  - a recorded output's sha256 differs from the one recorded;
  - a recorded source's sha256 differs from the one recorded (the source
    changed after the work was done);
  - a decision on a high-risk item is stale (its files changed after it);
  - the project has review decisions but none of them saw an exported
    output's current bytes;
  - two files share a name (one would overwrite the other);
  - a file's copied bytes differ from the bytes checked (nothing is left).
Warns in MANIFEST, never refuses, about simulation: "Not simulated against
these exact files" names each exported file whose bytes are not those of the
latest run that used it (simulate.py compare or verify_bindings.py, from
verify_history.jsonl), and "Simulation source notes" says when a run's source
changed or could not be checked.  Every check and its result goes to MANIFEST
and to decisions.log.

Usage:  export.py FILE [FILE ...] [--dir PROJECT_DIR] [--out export] [--allow-unrecorded]
"""

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import state  # noqa: E402

SAFETY_WRITE_RE = re.compile(r"\b(ESTOP|DCS|DCST|DCSTM|DCSRT|DCM|ESTOP1|TWO_H_EN|MUTING|SF_EmergencyStop|SF_\w+)\s*\(", re.I)


NOT_FOR_PRODUCTION = "Not for use on a production system without review and testing by a qualified engineer."
NOT_SIMULATED = "Not simulated against these exact files"
KINDS = {"human_ui": "workbench click", "assistant_on_instruction": "assistant, on the engineer's instruction",
         "cli": "command line"}


def cell(text):
    return str(text if text is not None else "").replace("|", "/").replace("\n", " ")


def safety_calls(files):
    flagged = []
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                m = SAFETY_WRITE_RE.search(fh.read())
            if m:
                flagged.append({"file": f, "instruction": m.group(1)})
        except OSError:
            pass
    return flagged


def run_checks(d, files, allow_unrecorded):
    """Every export check as {check, result: pass|fail|warn, detail}, plus the facts MANIFEST needs."""
    proj = state.load(d, "project.json", {}) or {}
    rels = [state.rel_to_project(d, f) for f in files]
    now = dict((r, state.sha256(f)) for r, f in zip(rels, files))
    outputs = dict((o["path"], o.get("sha256")) for o in proj.get("outputs", []))
    checks, facts = [], {}

    def add(name, result, detail):
        checks.append({"check": name, "result": result, "detail": detail})

    hi = state.open_items(d, "high")
    facts["open_high"] = [{"id": i["id"], "location": i["location"], "issue": i["issue"]} for i in hi]
    add("no open high-risk items", "fail" if hi else "pass",
        "%d high-risk review item(s) open (%s); approve, edit or reject them first"
        % (len(hi), ", ".join(i["id"] for i in hi)) if hi else "none open")

    flagged = safety_calls(files)
    facts["safety"] = flagged
    add("no safety-instruction calls", "fail" if flagged else "pass",
        "deliverable contains safety-instruction calls (%s); safety logic is never exported by Rungstone"
        % ", ".join("%s: %s" % (x["file"], x["instruction"]) for x in flagged) if flagged else "none found")

    unrecorded = [r for r in rels if r not in outputs]
    facts["unrecorded"] = unrecorded
    if not unrecorded:
        add("recorded outputs", "pass", "every file is a recorded output")
    elif allow_unrecorded:
        add("recorded outputs", "warn", "exported with --allow-unrecorded although never recorded: %s"
            % ", ".join(unrecorded))
    else:
        add("recorded outputs", "fail", "not recorded outputs: %s. Record generated files with state.py output, "
                                        "or export only recorded ones" % ", ".join(unrecorded))

    changed = ["%s changed since it was recorded: recorded sha256 %s, now %s" % (r, outputs[r], now[r])
               for r in rels if r in outputs and outputs[r] != now[r]]
    add("outputs unchanged", "fail" if changed else "pass",
        "; ".join(changed) if changed else "every recorded output matches its recorded sha256")

    moved = []
    for src in proj.get("sources", []):
        cur = state.file_hash(d, src["path"])
        if cur != src.get("sha256"):
            moved.append("source %s changed after the work was done: recorded sha256 %s, now %s"
                         % (src["path"], src.get("sha256"), cur or "missing"))
    add("sources unchanged", "fail" if moved else "pass",
        "; ".join(moved) if moved else "%d recorded source(s) match" % len(proj.get("sources", [])))

    names = {}
    for r in rels:
        names.setdefault(os.path.basename(r), []).append(r)
    dup = ["%s (%s)" % (n, ", ".join(rs)) for n, rs in sorted(names.items()) if len(rs) > 1]
    add("unique file names", "fail" if dup else "pass",
        "files with the same name would overwrite each other in the export folder: %s; export them separately"
        % "; ".join(dup) if dup else "no two files share a name")

    stale = state.stale_items(d, "high")
    add("no stale high-risk decisions", "fail" if stale else "pass",
        "; ".join("%s is stale: %s" % (i["id"], stale_text(x)) for i in stale for x in i["stale"]) +
        "; the engineer must look at the files and decide again" if stale else
        "no decision on a high-risk item is stale")

    decided = [i for i in state.queue(d)["items"] if i.get("status") != "open"]
    unseen = []
    if decided:
        for r in rels:
            if r in outputs and not any(a.get("path") == r and a.get("sha256") == now[r]
                                        for i in decided for a in i.get("hashes_seen", [])):
                unseen.append("%s (sha256 %s): no review decision saw these bytes" % (r, now[r]))
    add("outputs reviewed", "fail" if unseen else "pass",
        "; ".join(unseen) + "; decide the review items again with these files in front of the engineer"
        if unseen else ("every exported output is the one a review decision saw" if decided else
                        "no review decisions in this project"))

    vr = state.verify_results(d)
    facts["verify"] = vr
    history = state.verify_history(d)
    latest = {}
    for runset in history:  # oldest first: the last run that simulated a path wins
        for t in state.run_targets(runset):
            latest[t.get("path")] = (runset, t.get("sha256"))
    not_sim, src_notes = [], []
    for r in rels:
        if r not in latest:
            not_sim.append((r, "sha256 %s; no recorded simulation run used this file" % now[r]))
            continue
        runset, sha = latest[r]
        if sha != now[r]:
            not_sim.append((r, "sha256 %s; the latest run on it (%s) simulated sha256 %s"
                            % (now[r], runset.get("run_at"), sha)))
        sp = runset.get("source_path")
        if not sp:
            src_notes.append("%s: source check skipped: the run recorded no source path" % r)
        elif os.path.isabs(sp):
            src_notes.append("%s: source check skipped: the run's source %s is outside the project" % (r, sp))
        elif state.file_hash(d, sp) is None:
            src_notes.append("%s: source check skipped: the run's source %s is missing" % (r, sp))
        elif state.file_hash(d, sp) != runset.get("source_sha256"):
            src_notes.append("%s: the run's source %s changed after the run: run used sha256 %s, now %s"
                             % (r, sp, runset.get("source_sha256"), state.file_hash(d, sp)))
    facts["not_simulated"] = not_sim
    add("simulated against these files", "warn" if not_sim else "pass",
        "; ".join("%s: %s" % x for x in not_sim) if not_sim else
        "each file is the exact bytes of the latest simulation run that used it")
    simulated = [r for r in rels if r in latest]
    add("simulation source unchanged", "warn" if src_notes else "pass",
        "; ".join(src_notes) if src_notes else
        ("the source of each run matches" if simulated else "no simulated files to check"))
    return checks, facts, rels, now


def stale_text(x):
    if not x.get("path"):
        return x.get("reason", "")
    return "%s %s (decided on sha256 %s, now %s)" % (x["path"], x.get("reason", "changed"), x.get("seen"),
                                                     x.get("now") or "missing")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--dir", help="project folder containing .rungstone/")
    ap.add_argument("--out", default="export")
    ap.add_argument("--allow-unrecorded", action="store_true",
                    help="export files never recorded with state.py output (MANIFEST says so)")
    args = ap.parse_args(argv)

    d = state.find_dir(args.dir)
    if d is None:
        print(json.dumps({"exported": False, "reason": "no .rungstone/ state found; run state.py init first"}))
        return 1
    missing = [f for f in args.files if not os.path.isfile(f)]
    if missing:
        print(json.dumps({"exported": False, "reason": "missing files", "files": missing}))
        return 1

    checks, facts, rels, now = run_checks(d, args.files, args.allow_unrecorded)
    for c in checks:
        state.log(d, "export.check", "%s: %s" % (c["result"], c["detail"]), c["check"], actor="rungstone")
    failed = [c for c in checks if c["result"] == "fail"]
    if failed:
        reason = "; ".join(c["detail"] for c in failed)
        state.log(d, "export.refused", reason, actor="rungstone")
        res = {"exported": False, "blocked": True, "reason": reason, "checks": checks}
        if facts["open_high"]:
            res["open_high"] = facts["open_high"]
        if facts["safety"]:
            res["files"] = facts["safety"]
        print(json.dumps(res))
        return 2

    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    root = os.path.dirname(d)
    out = os.path.join(root, args.out, stamp)
    os.makedirs(out, exist_ok=True)
    rows = []
    for f, rel in zip(args.files, rels):
        dst = os.path.join(out, os.path.basename(f))
        shutil.copy2(f, dst)
        rows.append((os.path.basename(f), rel, state.sha256(dst)))
    moved = ["%s: checked sha256 %s, copied sha256 %s" % (rel, now[rel], h) for _, rel, h in rows if h != now[rel]]
    if moved:  # a file changed between the checks and the copy: nothing is exported
        shutil.rmtree(out)
        reason = "files changed while exporting: " + "; ".join(moved)
        state.log(d, "export.check", "fail: " + reason, "copied bytes match checked bytes", actor="rungstone")
        state.log(d, "export.refused", reason, actor="rungstone")
        print(json.dumps({"exported": False, "blocked": True, "reason": reason, "checks": checks}))
        return 2
    checks.append({"check": "copied bytes match checked bytes", "result": "pass", "detail": "%d file(s)" % len(rows)})
    state.log(d, "export.check", "pass: %d file(s)" % len(rows), "copied bytes match checked bytes", actor="rungstone")
    q = state.queue(d)["items"]
    proj = state.load(d, "project.json", {})
    vr = facts["verify"]
    deps = state.load(d, "dependencies.json", {}) or {}
    L = ["# Rungstone export %s" % stamp, "",
         "Project: %s" % proj.get("name"), "",
         "These files are drafts generated by Rungstone and reviewed by the engineer. Import them into the vendor",
         "IDE, compile, and test them before going online with the controller. They are not for direct download to a running controller.", "",
         "**%s**" % NOT_FOR_PRODUCTION, "",
         "## Files", "", "| File | Recorded as | sha256 |", "|---|---|---|"]
    L += ["| %s | %s | `%s` |" % (cell(n), cell(r if r not in facts["unrecorded"] else "(not recorded)"), h)
          for n, r, h in rows]
    srcs = proj.get("sources") or []
    L += ["", "## Based on", ""]
    L += (["| Source | Format | sha256 |", "|---|---|---|"] +
          ["| %s | %s | `%s` |" % (cell(x.get("path")), cell(x.get("format")), x.get("sha256")) for x in srcs]) \
        if srcs else ["Source files were not recorded in project.json (state.py source)."]
    if proj.get("target"):
        L += ["", "Target: %s" % proj["target"]]
    L += ["", "## Export checks", "", "| Check | Result | Detail |", "|---|---|---|"]
    L += ["| %s | %s | %s |" % (c["check"], c["result"], cell(c["detail"])) for c in checks]
    if facts["unrecorded"]:
        L += ["", "## Unrecorded files exported (--allow-unrecorded)", "",
              "These files were never recorded with state.py output, so nothing ties them to the reviewed work:", ""]
        L += ["- %s" % r for r in facts["unrecorded"]]
    if facts["not_simulated"]:
        L += ["", "## %s" % NOT_SIMULATED, "",
              "No recorded simulation run used these exact bytes. Run the simulation again before relying "
              "on the verification results.", ""]
        L += ["- %s: %s" % x for x in facts["not_simulated"]]
    notes = [c["detail"] for c in checks if c["check"] == "simulation source unchanged" and c["result"] == "warn"]
    if notes:
        L += ["", "## Simulation source notes", ""] + ["- %s" % n for n in notes[0].split("; ")]
    L += ["", "## Review decisions", "",
          "| ID | Risk | Status | Location | Issue | Resolution | Decided by | How | Instruction |",
          "|---|---|---|---|---|---|---|---|---|"]
    for i in q:
        how = KINDS.get(i.get("actor_kind"), "not recorded") + (" (actor_kind %s)" % i["actor_kind"]
                                                                 if i.get("actor_kind") else "")
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            i["id"], i["risk"], i["status"], cell(i.get("location")), cell(i.get("issue")), cell(i.get("resolution")),
            cell(i.get("decided_by")) if i["status"] != "open" else "", how if i["status"] != "open" else "",
            cell(i.get("instruction"))))
    open_rest = [i for i in q if i["status"] == "open"]
    if open_rest:
        L += ["", "**Open medium/low items: %d** (export allowed; resolve before commissioning)." % len(open_rest)]
    runs = vr.get("runs") or vr.get("scenarios") or []
    L += ["", "## Verification", "", "Label: **%s**" % state.LABEL]
    if runs:
        L += ["Scenario results recorded: %d" % (len(runs) if isinstance(runs, list) else 0)]
        if vr.get("target_sha256"):
            L += ["", "Latest run: %s, engine %s (%s)" % (vr.get("run_at"), vr.get("engine"), vr.get("engine_version")),
                  "", "| Input | Path | sha256 |", "|---|---|---|",
                  "| source | %s | `%s` |" % (cell(vr.get("source_path")), vr.get("source_sha256")),
                  "| target | %s | `%s` |" % (cell(vr.get("target_path")), vr.get("target_sha256")),
                  "| scenarios | | `%s` |" % vr.get("scenarios_sha256"),
                  "| mapping | | `%s` |" % vr.get("mapping_sha256")]
    else:
        L += ["No simulation results recorded: behavior was NOT simulated."]
    excl = deps.get("excluded_safety") or []
    if excl:
        L += ["", "## Safety logic excluded (not exported)", ""] + ["- %s (%s): %s" % (e.get("name"), e.get("kind"), e.get("reason")) for e in excl]
    with open(os.path.join(out, "MANIFEST.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    state.log(d, "export", "%d file(s) -> %s" % (len(rows), os.path.relpath(out, root)), actor="rungstone")
    print(json.dumps({"exported": True, "folder": out, "files": [r[0] for r in rows], "open_medium_low": len(open_rest),
                      "warnings": [c["detail"] for c in checks if c["result"] == "warn"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
