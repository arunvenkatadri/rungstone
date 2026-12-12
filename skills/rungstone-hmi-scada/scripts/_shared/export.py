"""
export.py - package approved Rungstone deliverables for the vendor IDE.

Copies the given files into export/<timestamp>/ next to .rungstone/, never
modifies the originals, and writes MANIFEST.md (files + sha256, the checks
below, review decisions with who made them and how, verification, safety
exclusions).  Nothing is sent anywhere and nothing is downloaded to a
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
  - a decision on a high-risk item is stale (its files changed after it).
Warns in MANIFEST ("Not simulated against these exact files") when the latest
simulate.py compare run did not use these bytes.  Every check and its result
goes to MANIFEST and to decisions.log.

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

    stale = state.stale_items(d, "high")
    add("no stale high-risk decisions", "fail" if stale else "pass",
        "; ".join("%s is stale: %s changed after the decision (decided on sha256 %s, now %s); the engineer "
                  "must look at the new file and decide again"
                  % (i["id"], x["path"], x["seen"], x["now"] or "missing") for i in stale for x in i["stale"])
        if stale else "no decision on a high-risk item is stale")

    vr = state.verify_results(d)
    facts["verify"] = vr
    runs = vr.get("runs") or []
    not_sim = []
    if not runs:
        why = "no simulation results recorded"
        not_sim = [(r, why) for r in rels]
    elif not vr.get("target_sha256"):
        why = "the latest simulation run recorded no file hashes"
        not_sim = [(r, why) for r in rels]
    else:
        for r in rels:
            if now[r] != vr["target_sha256"]:
                not_sim.append((r, "sha256 %s; the latest run (%s) simulated %s with sha256 %s"
                                % (now[r], vr.get("run_at"), vr.get("target_path") or vr.get("target"),
                                   vr["target_sha256"])))
        src_now = state.file_hash(d, vr["source_path"]) if vr.get("source_path") and \
            not os.path.isabs(vr["source_path"]) else None
        if src_now and src_now != vr.get("source_sha256"):
            not_sim.append((vr["source_path"], "the source changed after the latest run: run used sha256 %s, now %s"
                            % (vr.get("source_sha256"), src_now)))
    facts["not_simulated"] = not_sim
    add("simulated against these files", "warn" if not_sim else "pass",
        "; ".join("%s: %s" % x for x in not_sim) if not_sim else
        "the latest run (%s) simulated these exact bytes" % vr.get("run_at"))
    return checks, facts, rels, now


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
    q = state.queue(d)["items"]
    proj = state.load(d, "project.json", {})
    vr = facts["verify"]
    deps = state.load(d, "dependencies.json", {}) or {}
    L = ["# Rungstone export %s" % stamp, "",
         "Project: %s" % proj.get("name"), "",
         "These files are drafts generated by Rungstone and reviewed by the engineer. Import them into the vendor",
         "IDE, compile, and test offline. They are not for direct download to a running controller.", "",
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
              "The latest simulation run does not cover these bytes. Run simulate.py compare again before relying "
              "on the verification results.", ""]
        L += ["- %s: %s" % x for x in facts["not_simulated"]]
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
    state.log(d, "export", "%d file(s) -> %s" % (len(rows), os.path.relpath(out, root)))
    print(json.dumps({"exported": True, "folder": out, "files": [r[0] for r in rows], "open_medium_low": len(open_rest),
                      "warnings": [c["detail"] for c in checks if c["result"] == "warn"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
