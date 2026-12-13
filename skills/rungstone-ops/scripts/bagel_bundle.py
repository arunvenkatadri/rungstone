"""
bagel_bundle.py - write a Rungstone bundle (format v1) for Bagel from files Rungstone already reads.

A bundle is a folder: manifest.json plus five CSV tables (tags, logic_citations, historian, alarms,
trips) with declared column types, laid out like the Gantry evidence bundle Bagel loads. The format
is documented in docs/bagel-bundle.md of the Rungstone repository.

Inputs are files only: the PLC project files, .rungstone/project.json and tagmap.json, a historian
CSV and an alarm/event CSV. Nothing here opens a connection to a controller, server or device.

Usage:
  python3 bagel_bundle.py --out bundle/ [--state .rungstone] [--plc FILE ...]
      [--historian hist.csv] [--alarms alarms.csv] [--tags a,b]
      [--trip-signal P101_Run [--direction falling] [--level X] [--lookback 15m] [--baseline 30m] [--post 60s]]
      [--window START,END ...] [--around T ... [--before 10m] [--after 2m]]
      [--max-rows 200000] [--created-at ISO]

Historian samples are kept only inside windows: one per trip (lookback to post) and one per --window or
--around; overlapping windows merge. --historian without any window is refused. --out must be a new
or empty folder. Prints a JSON summary on stdout; exit 2 when it refuses.
"""

import argparse
import csv
import datetime as _dt
import hashlib
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ops_csv as oc  # noqa: E402
import historian  # noqa: E402
import logic_trace as lt  # noqa: E402  (puts the rungstone-plc scripts on the path)
import dependency_map as dm  # noqa: E402

MAGIC = "rungstone-bundle"
FORMAT_VERSION = 1
GENERATOR = "rungstone/bagel_bundle"
STATE_DIR = ".rungstone"
NOT_PLC = ("historian", "alarms", "events")

COLUMNS = {
    "tags": [("name", "string"), ("meaning", "string"), ("meaning_basis", "string"), ("units", "string"),
             ("data_type", "string"), ("scope", "string"), ("alias_for", "string"), ("source_file", "string"),
             ("safety", "bool"), ("in_historian", "bool")],
    "logic_citations": [("tag", "string"), ("member", "string"), ("program", "string"), ("routine", "string"),
                        ("kind", "string"), ("number", "int"), ("role", "string"), ("instruction", "string"),
                        ("operand", "string"), ("source_file", "string"), ("logic", "string")],
    "historian": [("window", "int"), ("ts", "timestamp"), ("tag", "string"), ("value", "float"),
                  ("value_text", "string"), ("quality", "string")],
    "alarms": [("window", "int"), ("ts", "timestamp"), ("source", "string"), ("message", "string"),
               ("priority", "string"), ("state", "string")],
    "trips": [("trip", "int"), ("signal", "string"), ("direction", "string"), ("ts", "timestamp"), ("window", "int"),
              ("nearest_precursor_tag", "string"), ("nearest_precursor_dt_s", "float"),
              ("nearest_precursor_detail", "string"), ("earliest_change_tag", "string"),
              ("earliest_change_dt_s", "float"), ("earliest_analog_tag", "string"), ("earliest_analog_dt_s", "float"),
              ("simultaneous", "json"), ("before", "json"), ("after", "json"), ("alarms_in_window", "int")],
}

NOTES = [
    "Written from files only; no controller, server or device was contacted.",
    "Static read of the supplied PLC project; the controller may run a different version. Confirm the project "
    "matches what was running at the time of the event.",
    "Safety logic is excluded from the PLC read and never traced; rows marked safety belong to the safety system "
    "and its documentation.",
]
TRIP_NOTE = ("A change before a trip is evidence, not proof of cause. Changes within one sample of the trip "
             "cannot be ordered at the historian's sample rate; confirm against the logic and with the plant.")


class Refusal(Exception):
    pass


# ---------------------------------------------------------------- small helpers

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def rungstone_version():
    p = os.path.normpath(os.path.join(HERE, "..", "..", "..", ".claude-plugin", "plugin.json"))
    try:
        return load_json(p).get("version")
    except (OSError, ValueError):
        return None  # standalone skill package: no plugin manifest next to it


def cell(v, kind):
    if v is None:
        return ""
    if kind == "bool":
        return "true" if v else "false"
    if kind == "float":
        return repr(float(v))
    if kind == "int":
        return str(int(v))
    if kind == "json":
        return json.dumps(v, separators=(",", ":"), ensure_ascii=False)
    return str(v)


def csv_text(name, rows):
    cols = COLUMNS[name]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([c for c, _ in cols])
    for r in rows:
        w.writerow([cell(r.get(c), k) for c, k in cols])
    return buf.getvalue()


# ---------------------------------------------------------------- inputs

def find_state(start):
    cur = os.path.abspath(start)
    while True:
        cand = os.path.join(cur, STATE_DIR)
        if os.path.isdir(cand):
            return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


class Sources(object):
    """Every input file with its sha256; paths relative to the project folder when inside it."""

    def __init__(self, root, recorded):
        self.root = os.path.realpath(root) if root else None
        self.recorded = recorded  # project-relative path -> sha256 from project.json
        self.items = []

    def rel(self, path):
        real = os.path.realpath(path)
        if self.root and real.startswith(self.root + os.sep):
            return os.path.relpath(real, self.root).replace(os.sep, "/")
        return os.path.basename(path)

    def add(self, role, path):
        rel = self.rel(path)
        e = {"role": role, "path": rel, "sha256": sha256(path)}
        if rel in self.recorded:
            e["recorded_sha256"] = self.recorded[rel]
            e["changed_since_recorded"] = self.recorded[rel] != e["sha256"]
        self.items.append(e)

    def changed(self):
        return [e["path"] for e in self.items if e.get("changed_since_recorded")]


def parse_windows(a, tp):
    wins = []
    for w in a.window or []:
        if "," not in w:
            raise Refusal("bad --window %r (use START,END)" % w)
        s, e = w.split(",", 1)
        wins.append((oc.parse_time_arg(s.strip(), tp), oc.parse_time_arg(e.strip(), tp), "requested"))
    for c in a.around or []:
        t = oc.parse_time_arg(c, tp)
        wins.append((t - oc.parse_duration(a.before), t + oc.parse_duration(a.after), "requested"))
    for s, e, _ in wins:
        if e < s:
            raise Refusal("a window ends before it starts")
    return wins


def merge_windows(wins):
    merged = []
    for s, e, why in sorted(wins, key=lambda w: (w[0], w[1])):
        if merged and s <= merged[-1]["end"]:
            m = merged[-1]
            m["end"] = max(m["end"], e)
            if why not in m["reasons"]:
                m["reasons"].append(why)
        else:
            merged.append({"start": s, "end": e, "reasons": [why]})
    for i, m in enumerate(merged, 1):
        m["window"] = i
    return merged


def window_of(t, windows):
    for w in windows:
        if w["start"] <= t <= w["end"]:
            return w["window"]
    return None


# ---------------------------------------------------------------- tables

def citations(projects, sym, refs):
    routines = {}
    for pr in projects:
        for r in pr.get("routines", []):
            routines[r["id"]] = r
    items = lt.item_index(projects)
    rows = []
    for r in refs:
        it = items.get(r["where"], {})
        rt = routines.get(it.get("routine"), {})
        member = r["member"] or ""
        tok = r["token"]
        if member and len(tok) > len(member) + 1:
            member = tok[-len(member):]
            base_tok = tok[:-len(member) - 1]
        else:
            base_tok = tok
        display = (sym.sym.get(r["base"]) or {}).get("display") or base_tok
        role = r["access"] if r["access"] in ("read", "write") else "unknown"
        rows.append({"tag": display, "member": member, "program": rt.get("program") or "",
                     "routine": rt.get("name") or it.get("routine") or r["where"], "kind": it.get("kind") or "",
                     "number": it.get("number"), "role": role, "instruction": r["instr"] or "", "operand": tok,
                     "source_file": it.get("file") or "", "logic": it.get("text") or ""})
    return rows


def tag_rows(projects, sym, tagmap, tagmap_file, hist_names, hist_file):
    rows, by_name = [], {}

    def put(name, row):
        key = name.lower()
        if key in by_name:
            return by_name[key]
        row.setdefault("name", name)
        rows.append(row)
        by_name[key] = row
        return row

    for pr in projects:
        for t in pr.get("tags", []):
            info = lt.info_for(dm.norm_path(t["name"]), sym)
            meaning, basis = t.get("description"), "comment"
            if not meaning and info.get("description"):
                meaning, basis = info["description"], info.get("description_basis", "comment")
            put(t["name"], {"meaning": meaning or "", "meaning_basis": basis if meaning else "unknown",
                            "units": "", "data_type": t.get("data_type") or info.get("data_type") or "",
                            "scope": t.get("scope") or "", "alias_for": t.get("alias_for") or "",
                            "source_file": os.path.basename(pr["file"]),
                            "safety": bool(t.get("safety") or info.get("safety"))})
    for key, e in (tagmap or {}).items():
        name = e.get("display") or key
        row = put(name, {"meaning": "", "meaning_basis": "unknown", "units": "", "data_type": "", "scope": "",
                         "alias_for": "", "source_file": tagmap_file, "safety": False})
        if e.get("meaning"):
            row["meaning"], row["meaning_basis"] = e["meaning"], e.get("basis") or "unknown"
        if e.get("units"):
            row["units"] = e["units"]
        if e.get("data_type") and not row["data_type"]:
            row["data_type"] = e["data_type"]
        if e.get("safety") or lt.pp.SAFETY_NAME_RE.search(name):
            row["safety"] = True
    for name in hist_names:
        put(name, {"meaning": "", "meaning_basis": "unknown", "units": "", "data_type": "", "scope": "",
                   "alias_for": "", "source_file": hist_file, "safety": bool(lt.pp.SAFETY_NAME_RE.search(name))})
    lower = set(n.lower() for n in hist_names)
    for r in rows:
        r["in_historian"] = r["name"].lower() in lower
    return rows


def historian_names(path, info):
    if info["layout"] == "wide":
        return [info["header"][i] for i in info["tag_cols"]]
    seen = []
    have = set()
    for _, name, _, _, _ in oc.iter_samples(path, info):
        if name not in have:
            have.add(name)
            seen.append(name)
    return seen


def historian_rows(path, info, windows, tags, tp, max_rows):
    rows = []
    for w in windows:
        for t, name, k, v, q in oc.iter_samples(path, info, tags, w["start"], w["end"], tp):
            if k == "none":
                continue
            rows.append({"window": w["window"], "ts": oc.fmt_time(t), "tag": name,
                         "value": v if k in ("num", "bool") else None, "value_text": v if k == "str" else "",
                         "quality": q or ""})
            if len(rows) > max_rows:
                raise Refusal("historian windows hold more than %d samples (--max-rows); narrow the windows or "
                              "use --tags" % max_rows)
    return rows


def alarm_rows(path, windows, tp):
    rows = []
    for ev in oc.iter_events(path, tp=tp):
        w = window_of(ev["t"], windows) if windows else None
        if windows and w is None:
            continue
        rows.append({"window": w, "ts": oc.fmt_time(ev["t"]), "source": ev["source"] or "",
                     "message": ev["message"] or "", "priority": ev["priority"] or "", "state": ev["state"] or ""})
    return rows


def trip_report(a):
    ns = argparse.Namespace(file=a.historian, signal=a.trip_signal, direction=a.direction, level=a.level,
                            lookback=a.lookback, baseline=a.baseline, post=a.post, limit=None, alarms=a.alarms,
                            max_trips=a.max_trips)
    try:
        return historian.trip_analysis(ns)
    except SystemExit as e:
        raise Refusal(str(e))


def trip_rows(report, windows, tp):
    rows = []
    for i, r in enumerate(report["trips"], 1):
        near, first, analog = (r.get("nearest_discrete_precursor") or {}, r.get("earliest_discrete_change") or {},
                               r.get("earliest_analog_deviation") or {})
        rows.append({"trip": i, "signal": r["signal"], "direction": r["direction"], "ts": r["trip_time"],
                     "window": window_of(tp(r["trip_time"]), windows),
                     "nearest_precursor_tag": near.get("tag", ""), "nearest_precursor_dt_s": near.get("dt_s"),
                     "nearest_precursor_detail": near.get("detail", ""),
                     "earliest_change_tag": first.get("tag", ""), "earliest_change_dt_s": first.get("dt_s"),
                     "earliest_analog_tag": analog.get("tag", ""), "earliest_analog_dt_s": analog.get("dt_s"),
                     "simultaneous": r["simultaneous_with_trip"], "before": r["before"], "after": r["after"],
                     "alarms_in_window": len(r["alarms_in_window"])})
    return rows


# ---------------------------------------------------------------- bundle

def build(a, cwd):
    state = a.state or find_state(cwd)
    if a.state and not os.path.isdir(a.state):
        raise Refusal("--state %s is not a folder" % a.state)
    proj, tagmap_doc = {}, None
    root = os.path.dirname(os.path.abspath(state)) if state else None
    pj = os.path.join(state, "project.json") if state else None
    tm = os.path.join(state, "tagmap.json") if state else None
    if pj and os.path.isfile(pj):
        proj = load_json(pj)
    if tm and os.path.isfile(tm):
        tagmap_doc = load_json(tm)
    recorded = dict((s["path"], s.get("sha256")) for s in proj.get("sources", []))
    src = Sources(root, recorded)

    def resolve(p):
        if os.path.isabs(p) or os.path.exists(p) or not root:
            return p
        return os.path.join(root, p)

    plc = list(a.plc or [])
    if not plc and proj:
        chosen = proj.get("selected", [s["path"] for s in proj.get("sources", [])])
        fmt = dict((s["path"], (s.get("format") or "").lower()) for s in proj.get("sources", []))
        plc = [os.path.join(root, p) for p in chosen if fmt.get(p) not in NOT_PLC]
    plc = [resolve(p) for p in plc]
    hist = resolve(a.historian) if a.historian else None
    alarms = resolve(a.alarms) if a.alarms else None
    for p in plc + [x for x in (hist, alarms) if x]:
        if not os.path.isfile(p):
            raise Refusal("no such file: %s" % p)
    if a.trip_signal and not hist:
        raise Refusal("--trip-signal needs --historian")

    tp = oc.TimeParser()
    wins = parse_windows(a, tp)
    report = None
    if a.trip_signal:
        a.alarms = alarms
        a.historian = hist
        report = trip_report(a)
        lookback, post = report["lookback_s"], report["post_s"]
        for i, r in enumerate(report["trips"], 1):
            t = tp(r["trip_time"])
            wins.append((t - lookback, t + post, "trip %d" % i))
    if hist and not wins:
        raise Refusal("--historian needs at least one window: --trip-signal, --window START,END or --around T")
    windows = merge_windows(wins)

    if pj and os.path.isfile(pj):
        src.add("project", pj)
    if tagmap_doc is not None:
        src.add("tagmap", tm)
    for p in plc:
        src.add("plc", p)
    if hist:
        src.add("historian", hist)
    if alarms:
        src.add("alarms", alarms)

    projects = dm.load_projects(plc, []) if plc else []
    sym, refs = lt.collect(projects)
    hinfo = oc.sniff(hist) if hist else None
    if hinfo and hinfo["layout"] not in ("wide", "long"):
        raise Refusal("%s looks like an event/alarm log, not a historian export" % os.path.basename(hist))
    hnames = historian_names(hist, hinfo) if hist else []
    tags_filter = [t.strip() for t in a.tags.split(",") if t.strip()] if a.tags else None

    tables = {
        "tags": tag_rows(projects, sym, (tagmap_doc or {}).get("tags"), "tagmap.json", hnames,
                         os.path.basename(hist) if hist else ""),
        "logic_citations": citations(projects, sym, refs),
        "historian": historian_rows(hist, hinfo, windows, tags_filter, tp, a.max_rows) if hist else [],
        "alarms": alarm_rows(alarms, windows, tp) if alarms else [],
        "trips": trip_rows(report, windows, oc.TimeParser()) if report else [],
    }

    notes = list(NOTES)
    excluded = sum(len(p.get("excluded_safety", [])) for p in projects)
    if excluded:
        notes.append("%d safety routine(s) or block(s) were excluded from the PLC read." % excluded)
    if report:
        notes.append(TRIP_NOTE)
    if src.changed():
        notes.append("Files changed since they were recorded in project.json: %s. The bundle describes the files as they are now."
                     % ", ".join(src.changed()))

    first = (plc or [hist or ""])[0]
    name = proj.get("name") or (os.path.splitext(os.path.basename(first))[0] if first else os.path.basename(cwd))
    manifest = {
        "magic": MAGIC,
        "format_version": FORMAT_VERSION,
        "rungstone_version": rungstone_version(),
        "generator": GENERATOR,
        "created_at": a.created_at or _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "project": {"name": name, "target": proj.get("target")},
        "sources": src.items,
        "time_note": oc.zone_note(tp),
        "windows": [{"window": w["window"], "start": oc.fmt_time(w["start"]), "end": oc.fmt_time(w["end"]),
                     "reasons": w["reasons"]} for w in windows],
        "trip_search": {"signal": report["signal"], "direction": a.direction,
                        "level": float(a.level) if a.level is not None else None,
                        "lookback_s": report["lookback_s"], "baseline_s": report["baseline_s"],
                        "post_s": report["post_s"]} if report else None,
        "notes": notes,
        "tables": dict((n, {"file": n + ".csv", "rows": len(rows), "columns": dict(COLUMNS[n])})
                       for n, rows in tables.items()),
    }
    return manifest, tables


def write_bundle(out, manifest, tables):
    """Write into a temporary sibling folder, then move it into place, so a refusal or crash never
    leaves a half-written bundle at --out."""
    out = os.path.abspath(out)
    parent = os.path.dirname(out)
    os.makedirs(parent, exist_ok=True)
    tmp = out + ".partial"
    if os.path.exists(tmp):
        raise Refusal("%s exists (left by an earlier run?); remove it first" % tmp)
    os.makedirs(tmp)
    for n, rows in tables.items():
        with open(os.path.join(tmp, n + ".csv"), "w", encoding="utf-8", newline="") as f:
            f.write(csv_text(n, rows))
    with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    if os.path.isdir(out):
        os.rmdir(out)  # empty, checked before building
    os.rename(tmp, out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    ap.add_argument("--out", required=True, help="new or empty folder for the bundle")
    ap.add_argument("--state", help="the .rungstone folder (default: found from the current folder upwards)")
    ap.add_argument("--plc", nargs="+", help="PLC project files (default: the project's selected sources)")
    ap.add_argument("--historian", help="historian CSV (wide or long)")
    ap.add_argument("--alarms", help="alarm/event log CSV")
    ap.add_argument("--tags", help="historian tags to keep, comma separated (default: all)")
    ap.add_argument("--trip-signal", help="signal whose trips go in trips.csv")
    ap.add_argument("--direction", choices=["falling", "rising"], default="falling")
    ap.add_argument("--level", type=float, help="analog trip signal: trip when crossing this level")
    ap.add_argument("--lookback", default="15m")
    ap.add_argument("--baseline", default="30m")
    ap.add_argument("--post", default="60s")
    ap.add_argument("--max-trips", type=int, default=20)
    ap.add_argument("--window", action="append", help="START,END (repeatable)")
    ap.add_argument("--around", action="append", help="a time of interest (repeatable)")
    ap.add_argument("--before", default="10m")
    ap.add_argument("--after", default="2m")
    ap.add_argument("--max-rows", type=int, default=200000)
    ap.add_argument("--created-at", help="ISO 8601 time to record instead of now (repeatable output)")
    a = ap.parse_args(argv)
    try:
        if os.path.exists(a.out) and (not os.path.isdir(a.out) or os.listdir(a.out)):
            raise Refusal("--out %s is not empty; choose a new folder" % a.out)
        manifest, tables = build(a, os.getcwd())
        folder = write_bundle(a.out, manifest, tables)
    except Refusal as e:
        sys.stdout.write(json.dumps({"error": str(e)}) + "\n")
        return 2
    sys.stdout.write(json.dumps({"bundle": folder, "format_version": FORMAT_VERSION,
                                 "tables": dict((n, s["rows"]) for n, s in manifest["tables"].items()),
                                 "notes": manifest["notes"]}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
