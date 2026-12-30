"""
migrate_tags.py - migrate an HMI/SCADA tag database, alarms and scripts to a
target platform as DRAFT files; screens as draft layout descriptions only.

Targets (--to):
  ignition-json    Ignition tag export JSON (folders, OPC tags, tag alarms)
  wincc-csv        WinCC (TIA) HMI tag CSV + discrete/analog alarm CSV
  factorytalk-csv  FactoryTalk View-style tag CSV + alarm CSV

Optional --mapping mapping.csv rebinds PLC references to the new PLC (same
rules as retarget.py: Timer.ACC -> new DINT tag etc.); every rebind that
needs engineering judgement is listed in the report.

Every output file is named DRAFT_* and a README_DRAFT.md explains what must
be checked before import.  Scripts are NOT translated automatically: each
gets a stub with the original code, the references it touches and the
rebinds, ready for a reviewed port.  Screens are wireframes (HTML + Markdown)
showing object positions, labels and bindings - not importable screens.

Usage:
  python3 migrate_tags.py --hmi FILE_OR_DIR... --to ignition-json --out migrated/
         [--mapping mapping.csv --target siemens-scl] [--device NAME] [--opc-server NAME]
         [--screens] [-o report.json]
"""

import argparse
import csv
import html
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hmi_common as hc  # noqa: E402
from _shared import mdtext as mt  # noqa: E402
import parse_hmi  # noqa: E402
import retarget  # noqa: E402

CANON = [(r"^(bool|boolean|digital|d|bit)$", "bool"), (r"^(int2|int|int16|short|word|sint|byte|usint|uint)$", "int16"),
         (r"^(int4|dint|int32|long|dword|udint|integer|a|analog)$", "int32"), (r"^(int8|lint|int64)$", "int64"),
         (r"^(float4|real|float|single|float32)$", "float32"), (r"^(float8|lreal|double|float64)$", "float64"),
         (r"^(string|wstring|s|text)$", "string"), (r"^(datetime|date_and_time|dtl|ldt)$", "datetime")]
TARGET_TYPES = {
    "ignition-json": {"bool": "Boolean", "int16": "Int2", "int32": "Int4", "int64": "Int8", "float32": "Float4",
                      "float64": "Float8", "string": "String", "datetime": "DateTime", "unknown": "Int4"},
    "wincc-csv": {"bool": "Bool", "int16": "Int", "int32": "DInt", "int64": "LInt", "float32": "Real", "float64": "LReal",
                  "string": "WString", "datetime": "DTL", "unknown": "DInt"},
    "factorytalk-csv": {"bool": "D", "int16": "A", "int32": "A", "int64": "A", "float32": "A", "float64": "A",
                        "string": "S", "datetime": "S", "unknown": "A"},
}
MEMBER_TYPES = {"acc": "int32", "pre": "int32", "dn": "bool", "en": "bool", "tt": "bool", "cu": "bool", "cd": "bool",
                "ov": "bool", "un": "bool", "q": "bool", "et": "int32", "pt": "int32", "cv": "int32", "pv": "int32"}
PRIO = {"ignition-json": {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "diagnostic": "Diagnostic"},
        "wincc-csv": {"critical": "Errors", "high": "Errors", "medium": "Warnings", "low": "Warnings", "diagnostic": "System"},
        "factorytalk-csv": {"critical": "1000", "high": "750", "medium": "500", "low": "250", "diagnostic": "1"}}


# AVEVA InTouch tag types (shared/py/aveva.py IT_SECTIONS): Discrete, Integer (32 bit), Real (32 bit) and Message,
# per AVEVA InTouch "Map Application Server data types to InTouch data types" [316419] and the tag pages
# [316354, 316355, 316356]. Indirect, Group Var, Hist Trend and Tag ID tags have no PLC value type: not mapped.
INTOUCH_TYPES = {"discrete": "bool", "integer": "int32", "real": "float32", "message": "string"}


def canon_type(dt, path):
    return canon_type_basis(dt, path)[0]


def canon_type_basis(dt, path):
    """(type, basis): basis 'declared' (the source's type), 'inferred from member/address' or 'not known'."""
    d = (dt or "").strip().lower()
    for rx, c in CANON:
        if re.match(rx, d):
            return c, "declared"
    m = re.match(r"^(memory|i/o) (discrete|integer|real|message)$", d)
    if m:
        return INTOUCH_TYPES[m.group(2)], "declared"
    mem = (path or "").lower().rsplit(".", 1)[-1] if "." in (path or "") else ""
    if mem in MEMBER_TYPES:
        return MEMBER_TYPES[mem], "inferred from member/address"
    if re.search(r"/\d+$", path or ""):
        return "bool", "inferred from member/address"
    return "unknown", "not known"


def prio_bucket(p):
    return prio_basis(p)[0]


def prio_basis(p):
    """(bucket, None) when the source states a priority Rungstone can place; (medium, why) when it does not."""
    s = (str(p) if p is not None else "").lower()
    if not s.strip():
        return "medium", "no priority in the source"
    if re.fullmatch(r"\d+", s.strip()) and 1 <= int(s) <= 999:
        # AVEVA numeric priority, 1 most severe. Bucketed by the example ranges in AVEVA's InTouch documentation
        # (1-249, 250-499, 500-749, 750-999); every such remap is a review item (numeric_priority_review).
        n = int(s)
        return ("critical" if n < 250 else "high" if n < 500 else "medium" if n < 750 else "low"), None
    for k in ("critical", "urgent", "high", "error", "medium", "warning", "low", "diagnostic"):
        if k in s:
            return {"urgent": "critical", "error": "high", "warning": "medium"}.get(k, k), None
    return "medium", "priority %r not recognised" % p


# medium items that repeat per alarm are gathered into one item each (group_review / flush_groups)
GROUPED = {"priority remap": "numeric priorities mapped by the example ranges in AVEVA's documentation (1-249, "
                             "250-499, 500-749, 750-999, 1 most severe); the site's alarm philosophy decides",
           "alarm text assumed": "no alarm message in the source; the draft uses the alarm name as its text",
           "override merged": "the alarm's properties come from a UDT definition alarm with an instance's override "
                              "merged onto it property by property, as the Ignition manual describes; this merge is "
                              "experimental (not checked against a real export with alarm overrides): compare the "
                              "alarm with the gateway",
           "not carried": "deadbands in the source are not written to the draft; set them by hand",
           "bit numbering": "bit alarms carried with the source's bit number; WinCC numbers the bits of the Word value, "
                            "and the bytes of a Word are swapped against many other systems (references/wincc.md): "
                            "check the bit against the target driver's byte order"}


def group_review(report, issue, alarm, item):
    report.setdefault("_groups", {}).setdefault(issue, []).append((alarm, item))


def flush_groups(report):
    for issue, items in sorted(report.pop("_groups", {}).items()):
        seen, uniq = set(), []
        for x in items:
            if x not in seen:
                seen.add(x)
                uniq.append(x)
        report["review"].append({"alarms": [a for a, _ in uniq], "risk": "medium", "issue": issue,
                                 "detail": "%d alarm(s), %s: %s" % (len(uniq), GROUPED[issue],
                                                                     "; ".join(i for _, i in uniq))})
    seen, out = set(), []
    for r in report["review"]:
        k = json.dumps(r, sort_keys=True)
        if k not in seen:
            seen.add(k)
            out.append(r)
    report["review"] = out


def numeric_priority_review(a, report, target_prio):
    s = str(a.get("priority") if a.get("priority") is not None else "").strip()
    if a.get("priority_scale") and re.fullmatch(r"\d+", s):
        group_review(report, "priority remap", a.get("name"), "%s %s -> %s" % (a.get("name"), s, target_prio))


LIMIT_MODES = {"lolo": "BelowValue", "lo": "BelowValue", "hi": "AboveValue", "hihi": "AboveValue"}
DIRECTION = {"BelowValue": "below", "AboveValue": "above", "Equality": "equal to", "Bit": "bit set"}


def num_text(v):
    """A setpoint as written in a CSV cell: 0 stays 0, only a missing value is blank."""
    return "" if v is None else v


# where a defaulted value comes from (shared/py/aveva.py IT_DEFAULTS)
DEFAULT_SOURCE = {"AVEVA InTouch": "AVEVA's documented default for an empty field (InTouch, Tag keyword attributes)"}
KNOWN_MODES = {"abovevalue": "AboveValue", "belowvalue": "BelowValue", "equality": "Equality"}


def script_source(s):
    """(text, None) for a script record, or (None, why) when its source cannot be found. Scripts embedded in an
    export (tag event scripts, Perspective view scripts, scripts inside an Ignition project zip) carry their text;
    others are read from their file at their line."""
    if isinstance(s.get("text"), str):
        return s["text"].rstrip("\n"), None
    f, line, n = s.get("file"), s.get("line"), s.get("lines")
    if not isinstance(line, int) or line < 1 or not isinstance(n, int):
        return None, "the script record gives no line in %s" % f
    if not f or not os.path.isfile(f):
        return None, "%s is not a file that can be read" % f
    try:
        src = hc.read_text(f).splitlines()
    except (OSError, ValueError) as e:
        return None, "%s could not be read (%s)" % (f, e)
    return "\n".join(src[line - 1:line - 1 + n]), None


def alarm_owners(inv, report):
    """{id(alarm): lower-case name of the tag it is written on}.

    An alarm belongs to the tag it names. Only when no tag of that name is in the inventory is the PLC address
    used, and only when exactly one tag reads that address: the match is an inference and gets a review item.
    Two tags reading one address never share each other's alarms (a live alarm could otherwise land on a tag
    whose own alarms are disabled)."""
    names = set((t.get("name") or "").lower() for t in inv["tags"])
    by_addr = {}
    for t in inv["tags"]:
        ref = t.get("plc_ref")
        if ref and ref.get("norm"):
            by_addr.setdefault(ref["norm"], [])
            if (t.get("name") or "").lower() not in [n.lower() for n in by_addr[ref["norm"]]]:
                by_addr[ref["norm"]].append(t.get("name") or "")
    owner = {}
    for a in inv["alarms"]:
        named = (a.get("tag") or "").lower()
        if named in names:
            owner[id(a)] = named
            continue
        norm = (a.get("plc_ref") or {}).get("norm")
        cands = by_addr.get(norm, []) if norm else []
        if len(cands) == 1:
            owner[id(a)] = cands[0].lower()
            report["review"].append({
                "alarm": a.get("name"), "risk": "high", "issue": "matched by address",
                "detail": "the alarm names %r, which is not in the tag inventory; it is written on %s because that is "
                          "the only tag reading the same PLC address (%s). This is an inference: confirm the alarm "
                          "belongs to that tag" % (a.get("tag"), cands[0], a["plc_ref"].get("path"))})
        elif len(cands) > 1:
            report["review"].append({
                "alarm": a.get("name"), "risk": "high", "issue": "not matched",
                "detail": "the alarm names %r, which is not in the tag inventory, and %d tags read the same PLC address "
                          "(%s: %s); it is not put on any of them. Decide which tag it belongs to"
                          % (a.get("tag"), len(cands), a["plc_ref"].get("path"), ", ".join(cands))})
    return owner


def alarm_plan(a, target, report):
    """Whether and how an alarm is written for the target; None when it is not written (a review item says why).

    A value the source does not state is never written as if it were stated. An alarm never comes out more enabled
    than it went in, and never with a different limit or direction: a disabled alarm, or one whose enabled state the
    source does not settle, is written disabled (Ignition, whose alarms have an enabled property) or not written
    (the CSV drafts, which have no such column); an alarm without a stated numeric limit or state, or whose
    condition the source does not name, is not written. A priority or alarm text the source does not state is
    written with a review item naming the value used and where it comes from."""
    name = a.get("name")
    c = (a.get("condition") or "").strip().lower()
    sp = a.get("setpoint")
    dflt = a.get("defaulted") or {}
    src = DEFAULT_SOURCE.get(a.get("platform"), "a default applied by the reader")

    def review(risk, issue, detail):
        report["review"].append({"alarm": name, "risk": risk, "issue": issue, "detail": detail})
    if a.get("status") == "experimental":
        group_review(report, "override merged", name, "%s on %s" % (name, a.get("tag")))

    if "deviation" in c or "rate of change" in c:
        review("high", "no direct equivalent", "%s alarm not written: the draft %s output has no matching alarm "
                                               "type; configure it by hand" % (a.get("condition"), target))
        return None
    if "setpoint" in dflt:
        review("high", "setpoint missing", "%s alarm not written: the source leaves the limit empty; %s is %s, but "
                                           "how the source system treated the empty field is not stated, so the "
                                           "draft does not assume it" % (a.get("condition"), src, dflt["setpoint"]))
        return None
    numeric = sp is not None and re.match(r"^-?\d+(\.\d+)?$", str(sp).strip()) is not None
    if c in LIMIT_MODES or c in ("abovevalue", "belowvalue"):
        mode = LIMIT_MODES.get(c) or KNOWN_MODES[c]
        if not numeric:
            review("high", "setpoint missing", "%s limit alarm not written: the source gives no numeric limit (%r)"
                   % (a.get("condition"), sp))
            return None
    elif c.startswith(("discrete:", "state alarm when")) or c == "equality":
        mode = "Equality"
        if not numeric:
            review("high", "setpoint missing", "%s alarm not written: the alarm state %r is not 0/1" % (a.get("condition"), sp))
            return None
    elif not c and re.fullmatch(r"\d+", str(a.get("trigger_bit") if a.get("trigger_bit") is not None else "").strip()):
        # WinCC discrete alarm: trigger tag + trigger bit, the alarm comes when that bit is set (references/wincc.md)
        mode, sp = "Bit", 1
        if target != "wincc-csv":
            group_review(report, "bit numbering", name, "%s bit %s" % (name, str(a.get("trigger_bit")).strip()))
    else:
        review("high", "condition not stated", "alarm not written: the source does not name its condition or direction "
                                               "(%r, value %r) in a form Rungstone reads, and guessing (for example "
                                               "'equal to 1') could invert it; add it by hand" % (a.get("condition"), sp))
        return None
    why = None
    if a.get("disabled") is True:
        why = "disabled in the source (%s)" % (a.get("disabled_basis") or "disable flag set")
    elif a.get("disabled_state"):
        why = "enabled state not settled in the source (%s)" % a["disabled_state"]
    elif a.get("group_disable"):
        why = "its alarm group's disable flag is set (experimental: how the flag applies is not documented)"
    elif isinstance(a.get("enabled"), str):
        why = "enabled state %s" % a["enabled"]
    if why and target != "ignition-json":
        review("high", "disabled or possibly disabled", "alarm not written: %s, and the draft %s output has no "
                                                        "enabled column; add it by hand in the state the site wants"
               % (why, target))
        return None
    if why:
        review("high", "disabled or possibly disabled", "written with enabled = false: %s; enable it only after "
                                                        "checking the source" % why)
    bucket, pwhy = prio_basis(a.get("priority"))
    prio = PRIO[target][bucket]
    if "priority" in dflt:
        review("high", "priority assumed", "written as %s: the source leaves the priority empty; %s is %s, mapped "
                                           "to %s by the example ranges in AVEVA's documentation"
               % (prio, src, dflt["priority"], prio))
    elif pwhy:
        review("high", "priority assumed", "written as %s: %s; %s is Rungstone's middle level, not a value from the "
                                           "source" % (prio, pwhy, prio))
    else:
        numeric_priority_review(a, report, prio)
    label = a.get("message")
    if not label:
        label = name
        group_review(report, "alarm text assumed", name, name)
    for k, what in (("deadband", "value deadband"), ("time_deadband_s", "time deadband (s)")):
        if a.get(k) not in (None, "") and a.get(k) != 0:
            group_review(report, "not carried", name, "%s %s %s" % (name, what, a[k]))
    return {"mode": mode, "direction": DIRECTION[mode], "setpoint": sp, "enabled": not why, "priority": prio,
            "label": label, "bit": str(a.get("trigger_bit")).strip() if mode == "Bit" else None}


def ign_safe(name):
    return re.sub(r"[^\w -]", "_", name).strip() or "Tag"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--hmi", nargs="+", required=True)
    ap.add_argument("--to", required=True, choices=sorted(TARGET_TYPES))
    ap.add_argument("--out", required=True)
    ap.add_argument("--mapping")
    ap.add_argument("--target", choices=["siemens-scl", "iec-st", "rockwell"], default="siemens-scl")
    ap.add_argument("--device", default="NEW_PLC", help="target device / connection / shortcut name")
    ap.add_argument("--opc-server", default="Ignition OPC UA Server")
    ap.add_argument("--screens", action="store_true", help="also write draft screen wireframes")
    ap.add_argument("-o", "--output")
    args = ap.parse_args(argv)
    inv = parse_hmi.parse_paths(args.hmi)
    parse_hmi.exit_if_nothing_read(inv, "migrate_tags")
    rb = retarget.Rebinder(hc.load_mapping(args.mapping), args.target, {}) if args.mapping else None
    os.makedirs(args.out, exist_ok=True)
    report = {"tool": "rungstone/migrate_tags", "to": args.to, "out": args.out, "draft": True, "tags": [], "alarms": [],
              "rebinds": [], "unmapped": [], "review": [], "files": [], "warnings": inv["warnings"]}

    def plc_path(ref):
        if not ref:
            return None, None
        if rb is None:
            return ref["path"], None
        fake = {"path": ref["path"], "device": ref.get("device"), "kind": "plain", "raw": ref["path"]}
        new, info = rb.new_ref(fake)
        if new is None:
            report["unmapped"].append({"ref": ref["path"], "reason": info})
            return ref["path"], None
        report["rebinds"].append({"old": ref["path"], "new": new, "rule": info["rule"]})
        if info.get("review"):
            report["review"].append(dict(info["review"], old=ref["path"], new=new))
        return new, info.get("review", {}).get("new_type")

    tags = []
    seen = set()
    grouped = {}
    udt_skipped = [t.get("name") for t in inv.get("udt_definitions", []) + inv["tags"]
                   if t.get("tag_type") in ("UdtType", "UdtInstance") or t.get("udt_definition")]
    if udt_skipped:
        report["review"].append({"tags": udt_skipped, "risk": "medium", "issue": "not written",
                                 "detail": "%d Ignition UDT definition(s), definition member(s) and instance record(s) "
                                           "are not written as tags: instances are written as folders of their "
                                           "members with addresses filled in; rebuild the UDTs in the target by hand"
                                           % len(udt_skipped)})
    inv["alarms"] = [a for a in inv["alarms"] if not a.get("udt_definition")]
    udt_records = dict(((t.get("name") or "").lower(), t) for t in inv["tags"]
                       if t.get("tag_type") in ("UdtType", "UdtInstance") or t.get("udt_definition"))
    # owners from the tags that are written: a UDT record is never the tag an alarm is written on
    owner = alarm_owners(dict(inv, tags=[t for t in inv["tags"] if (t.get("name") or "").lower() not in udt_records]),
                         report)
    for t in inv["tags"]:
        if t.get("tag_type") in ("UdtType", "UdtInstance") or t.get("udt_definition"):
            continue
        key = (t.get("name") or "").lower()
        if key in seen:
            continue
        seen.add(key)
        ref = t.get("plc_ref")
        new, new_type = plc_path(ref)
        ct, basis = canon_type_basis(new_type or t.get("data_type"), ref["path"] if ref else None)
        alarms = [a for a in inv["alarms"] if owner.get(id(a)) == key]
        ro = t.get("access") != "read/write"
        tags.append({"name": t.get("name"), "plc": new, "type": ct, "description": t.get("description"),
                     "read_only": ro, "memory": ref is None, "alarms": alarms, "cycle": t.get("acquisition_cycle")})
        tt = TARGET_TYPES[args.to][ct]
        report["tags"].append({"name": t.get("name"), "plc": new, "type": tt, "type_basis": basis, "read_only": ro})
        where = os.path.basename(t.get("file") or "") or "the source"
        if basis == "not known":
            grouped.setdefault(("data type assumed", "%s: the source type is not one Rungstone maps (%s) and no member "
                                "or address gives it; written as %s, a placeholder"
                                % (where, t.get("data_type") or "none stated", tt)), []).append(t.get("name"))
        elif basis != "declared":
            grouped.setdefault(("data type assumed", "%s: the source states no type; written as %s, inferred from the "
                                "member name or address" % (where, tt)), []).append(t.get("name"))
        if t.get("access") not in ("read", "read/write"):
            grouped.setdefault(("access assumed", "%s: the source does not say whether operators may write these "
                                "tags; written read-only, make a tag writable only after checking" % where),
                               []).append(t.get("name"))
        if args.to == "wincc-csv" and not t.get("acquisition_cycle"):
            grouped.setdefault(("value assumed (medium)", "%s: no acquisition cycle in the source; written as 1 s, a Rungstone "
                                "placeholder" % where), []).append(t.get("name"))
    orphan_alarms = [a for a in inv["alarms"] if not any(a in t["alarms"] for t in tags)]
    # one review item per source file for each kind of tag-level assumption, naming the tags
    for (issue, why), names in sorted(grouped.items()):
        risk = "medium" if issue.endswith(" (medium)") else "high"
        issue = issue.replace(" (medium)", "")
        report["review"].append({"tags": names, "risk": risk, "issue": issue,
                                 "detail": "%d tag(s): %s. %s" % (len(names), ", ".join(names[:20]) +
                                                                 (", ..." if len(names) > 20 else ""), why)})

    if args.to == "ignition-json":
        for a in orphan_alarms:
            rec = udt_records.get((a.get("tag") or "").lower())
            why = ("its tag %r is a UDT %s record, which is not written as a tag (UDTs are rebuilt by hand)"
                   % (a.get("tag"), "instance" if rec.get("tag_type") == "UdtInstance" else "definition")
                   if rec else "its trigger tag %r is not in the tag database" % a.get("tag"))
            report["review"].append({"alarm": a.get("name"), "risk": "high", "issue": "not written",
                                     "detail": "alarm not written: %s, and an Ignition tag alarm needs its tag; add "
                                               "it by hand" % why})
    if args.to == "ignition-json":
        root = {"name": "", "tagType": "Provider", "tags": []}
        folders = {}
        for t in tags:
            parts = re.split(r"[\\/]", t["name"])
            parent = root
            for f in parts[:-1]:
                k = id(parent), f
                if k not in folders:
                    node = {"name": ign_safe(f), "tagType": "Folder", "tags": []}
                    parent["tags"].append(node)
                    folders[k] = node
                parent = folders[k]
            tag = {"name": ign_safe(parts[-1]), "tagType": "AtomicTag", "dataType": TARGET_TYPES[args.to][t["type"]]}
            if t["memory"]:
                tag["valueSource"] = "memory"
            else:
                tag.update({"valueSource": "opc", "opcServer": args.opc_server,
                            "opcItemPath": "ns=1;s=[%s]%s" % (args.device, t["plc"])})
            if t["description"]:
                tag["documentation"] = t["description"]
            if t["read_only"]:
                tag["readOnly"] = True
            if t["alarms"]:
                tag["alarms"] = []
                for a in t["alarms"]:
                    plan = alarm_plan(a, args.to, report)
                    if plan is None:
                        continue
                    al = {"name": a.get("name") or "Alarm", "mode": plan["mode"]}
                    if plan["mode"] == "Bit":
                        al["bitPosition"] = int(plan["bit"])
                    else:
                        al["setpointA"] = float(plan["setpoint"])
                    al.update({"priority": plan["priority"],
                               "label": plan["label"], "notes": a.get("notes") or ""})
                    if not plan["enabled"]:
                        al["enabled"] = False
                    tag["alarms"].append(al)
                    report["alarms"].append({"alarm": a.get("name"), "tag": t["name"], "enabled": plan["enabled"]})
            parent["tags"].append(tag)
        p = os.path.join(args.out, "DRAFT_tags_ignition.json")
        json.dump(root, open(p, "w", encoding="utf-8"), indent=2)
        report["files"].append(p)
    elif args.to == "wincc-csv":
        p = os.path.join(args.out, "DRAFT_HMITags.csv")
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Name", "Path", "Connection", "PLC tag", "DataType", "Access Method", "Address", "Acquisition cycle", "Comment"])
            for t in tags:
                absolute = bool(t["plc"] and re.match(r"^%?[IQM][XBWD]?\d", t["plc"]))
                w.writerow([re.sub(r"[\\/]", "_", t["name"]), "Default tag table", "" if t["memory"] else args.device,
                            "" if (t["memory"] or absolute) else t["plc"], TARGET_TYPES[args.to][t["type"]],
                            "" if t["memory"] else ("Absolute access" if absolute else "Symbolic access"),
                            t["plc"] if absolute else "", t["cycle"] or "1 s", t["description"] or ""])
        report["files"].append(p)
        p = os.path.join(args.out, "DRAFT_Alarms.csv")
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["ID", "Name", "Alarm text", "Alarm class", "Trigger tag", "Trigger bit / limit", "Info text", "Rungstone note"])
            n = 0
            rows = [(a, re.sub(r"[\\/]", "_", t["name"]), t["name"], None) for t in tags for a in t["alarms"]]
            rows += [(a, a.get("tag") or "", a.get("tag"), "trigger tag not in tag database") for a in orphan_alarms]
            for a, trig, tname, extra in rows:
                plan = alarm_plan(a, args.to, report)
                if plan is None:
                    continue
                n += 1
                if plan["mode"] == "Bit":
                    note = "discrete alarm when bit %s of the trigger tag is set" % plan["bit"]
                elif plan["mode"] == "Equality":
                    note = ("alarm when the trigger equals %s; BOOL trigger: WinCC discrete alarms need a Word/Int "
                            "trigger tag + bit - pack in PLC or use analog alarm" % plan["setpoint"])
                else:
                    note = ("analog alarm when the value is %s the limit (%s): set the limit mode to match"
                            % (plan["direction"], a.get("condition")))
                w.writerow([n, a.get("name"), plan["label"], plan["priority"], trig,
                            a.get("trigger_bit") if a.get("trigger_bit") not in (None, "") else num_text(plan["setpoint"]),
                            a.get("notes") or "", note + ("; " + extra if extra else "")])
                report["alarms"].append({"alarm": a.get("name"), "tag": tname, "enabled": plan["enabled"]})
        report["files"].append(p)
    else:
        p = os.path.join(args.out, "DRAFT_tags_factorytalk.csv")
        with open(p, "w", newline="", encoding="utf-8") as f:
            f.write(";DRAFT generated by Rungstone - review before import. Format simplified; use the Tag Import and Export Wizard layout of your FactoryTalk version.\n")
            w = csv.writer(f)
            w.writerow([";Tag Type", "Tag Name", "Tag Description", "Read Only", "Data Source", "Address"])
            for t in tags:
                w.writerow([TARGET_TYPES[args.to][t["type"]], t["name"].replace("/", "\\"), t["description"] or "",
                            "T" if t["read_only"] else "F", "M" if t["memory"] else "D",
                            "" if t["memory"] else "{[%s]%s}" % (args.device, t["plc"])])
        report["files"].append(p)
        p = os.path.join(args.out, "DRAFT_alarms_factorytalk.csv")
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["Alarm", "Tag", "Condition", "Setpoint", "Severity", "Message", "Notes"])
            rows = [(a, t["name"], a.get("notes") or "") for t in tags for a in t["alarms"]]
            rows += [(a, a.get("tag") or "", "trigger tag not in tag database") for a in orphan_alarms]
            for a, tname, notes in rows:
                plan = alarm_plan(a, args.to, report)
                if plan is None:
                    continue
                if plan["mode"] == "Bit":
                    cond, spc = "Bit %s (alarm when bit %s of the tag is 1)" % (plan["bit"], plan["bit"]), ""
                else:
                    cond = "%s (alarm when %s %s)" % (a.get("condition") or plan["mode"], plan["direction"],
                                                     num_text(plan["setpoint"]))
                    spc = num_text(plan["setpoint"])
                w.writerow([a.get("name"), tname, cond, spc,
                            plan["priority"], plan["label"], notes])
                report["alarms"].append({"alarm": a.get("name"), "tag": tname, "enabled": plan["enabled"]})
        report["files"].append(p)

    # scripts: stubs only
    if inv["scripts"]:
        sd = os.path.join(args.out, "DRAFT_scripts")
        os.makedirs(sd, exist_ok=True)
        stub_names = set()
        for s in inv["scripts"]:
            body, why = script_source(s)
            if body is None:
                report["review"].append({"script": s.get("name"), "risk": "high", "issue": "script source not found",
                                         "detail": "the stub for script %s has no original text: %s. Port it from "
                                                   "the source project by hand" % (s.get("name"), why)})
                body = "(original text not found: %s)" % why
            refs = s.get("plc_reads", []) + s.get("plc_writes", [])
            where = ("line %d" % s["line"]) if isinstance(s.get("line"), int) else (
                "tag %s, %s event" % (s["tag"], s.get("event")) if s.get("tag") else s.get("pointer") or "embedded")
            lines = ["DRAFT - script port required (Rungstone does not translate scripts automatically).",
                     "Source: %s %s (%s, %s)" % (s.get("file"), where, s.get("name"), s.get("language")),
                     "Target: %s" % args.to, "Reads: %s" % (", ".join(s.get("reads", [])) or "-"),
                     "Writes: %s" % (", ".join(s.get("writes", [])) or "-"),
                     "Side effects to re-implement: %s" % (", ".join(s.get("side_effects", [])) or "none"), "PLC rebinds:"]
            for r in refs:
                new, _ = plc_path(r)
                lines.append("  %s -> %s" % (r["path"], new))
            lines += ["", "---- original (not executed) ----", body]
            fn = os.path.join(sd, "%s__%s.txt" % (re.sub(r"\W+", "_", os.path.basename(s.get("file") or "script")),
                                                  re.sub(r"\W+", "_", s.get("name") or "script")[:120]))
            # names are compared lower-cased: on a case-insensitive file system (macOS, Windows) Foo and foo
            # are one file; the first keeps its name, the next ones are numbered in inventory order
            stem, k = fn[:-len(".txt")], 2
            while fn.lower() in stub_names:
                fn = "%s_%d.txt" % (stem, k)
                k += 1
            stub_names.add(fn.lower())
            open(fn, "w", encoding="utf-8").write("\n".join(lines) + "\n")
            report["files"].append(fn)

    if args.screens:
        for sc in inv["screens"]:
            base = os.path.join(args.out, "DRAFT_screen_%s" % re.sub(r"\W+", "_", sc["name"]))
            md = ["# DRAFT layout: %s" % mt.code(sc["name"]), "",
                  "Source: %s (%s). **Draft layout description only - not an importable screen.** Rebuild it in the target "
                  "editor using the target's faceplates and the site HMI style guide." % (mt.code(sc["file"]),
                                                                                         mt.code(sc["platform"])), "",
                  "| Object | Type | Role | Label | Position | Bindings (rebound) | Action |", "|---|---|---|---|---|---|---|"]
            boxes = []
            for o in sc["objects"]:
                binds = []
                for b in o.get("bindings", []):
                    for r in b.get("refs", []):
                        new, _ = plc_path(r)
                        binds.append("%s %s" % ("W" if r.get("access") == "write" else "R", new))
                pos = o.get("position") or {}
                x = pos.get("left", pos.get("x"))
                y = pos.get("top", pos.get("y"))
                act = "; ".join(str(a.get("kind") or a.get("event") or "action") +
                                (" " + str(a.get("display") or a.get("page") or "") if a.get("kind") == "navigate" else "")
                                for a in o.get("actions", []) if isinstance(a, dict))
                md.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                    mt.cell(o.get("name")), mt.cell(o.get("type")), mt.cell(o.get("role")),
                    mt.cell(o.get("label")) if o.get("label") else "",
                    mt.cell("%s,%s" % (x, y)) if x is not None else "", mt.cells(binds, "; "),
                    mt.cell(act) if act else ""))
                if x is not None and y is not None:
                    try:  # a position the drawing cannot place (text such as "50%") is left to the table
                        boxes.append((float(x), float(y), float(pos.get("width", 120)), float(pos.get("height", 28)),
                                      o, binds))
                    except (TypeError, ValueError):
                        pass
            open(base + ".md", "w", encoding="utf-8").write("\n".join(md) + "\n")
            h = ["<!doctype html><meta charset=utf-8><title>DRAFT %s</title>" % html.escape(sc["name"]),
                 "<style>body{font:13px system-ui;background:#1b1d21;color:#ddd}.c{position:relative;width:1300px;height:820px;"
                 "border:1px dashed #666;margin:12px}.b{position:absolute;border:1px solid #d9a441;font:11px monospace;overflow:hidden;"
                 "padding:2px;background:#25282d}.w{border-color:#e06c75}h1{font-size:15px;color:#d9a441;margin:12px}</style>",
                 "<h1>DRAFT LAYOUT - %s - not an importable screen</h1><div class=c>" % html.escape(sc["name"])]
            for x, y, w_, h_, o, binds in boxes:
                h.append('<div class="b%s" style="left:%dpx;top:%dpx;width:%dpx;height:%dpx" title="%s">%s<br>%s</div>' % (
                    " w" if any(b.startswith("W") for b in binds) else "", x, y, w_, h_, html.escape("; ".join(binds)),
                    html.escape(o.get("label") or o.get("name") or ""), html.escape(o.get("type") or "")))
            h.append("</div>")
            open(base + ".html", "w", encoding="utf-8").write("\n".join(h))
            report["files"] += [base + ".md", base + ".html"]

    unread = ["%s: %s %s" % (sc.get("name"), o.get("name"), a.get("event")) for sc in inv["screens"]
              for o in sc.get("objects", []) for a in o.get("actions", []) or []
              if isinstance(a, dict) and a.get("kind") == "handler not read"]
    if unread:
        report["review"].append({"issue": "event handler not read", "risk": "high",
                                 "detail": "%d screen event handler(s) are not in the handler layout Rungstone reads "
                                           "(type and config), so a script or navigation in them is not in this "
                                           "draft: %s. Read each in the source and port it by hand"
                                           % (len(unread), "; ".join(unread[:20]) + ("; ..." if len(unread) > 20 else ""))})
    flush_groups(report)
    readme = ["# DRAFT migration output (Rungstone)", "",
              "Target: %s. Generated from: %s." % (mt.code(args.to), mt.codes(sorted(set(f["file"] for f in inv["files"])))), "",
              "These files are drafts. Before importing into the target project:", "",
              "1. Work through every review item (%d; high risk first: these include alarms not written and values the source did not state) and every unmapped reference (%d) in the report." % (len(report["review"]), len(report["unmapped"])),
              "2. Check data types inferred from members/addresses (column type_basis in the report).",
              "3. Check OPC item path / connection syntax against the target driver (e.g. Ignition Siemens driver addressing differs from TIA symbols).",
              "4. Alarm priorities were mapped by bucket; re-rate them against the site alarm philosophy.",
              "5. Scripts are stubs: port them by hand and review; screens are wireframes only.",
              "6. Import into a test copy of the HMI/SCADA project first. Never deploy untested to a running system.", ""]
    p = os.path.join(args.out, "README_DRAFT.md")
    open(p, "w", encoding="utf-8").write("\n".join(readme))
    report["files"].append(p)
    s = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        open(args.output, "w", encoding="utf-8").write(s)
    else:
        sys.stdout.write(s + "\n")
    sys.stderr.write("migrate_tags: %d tags, %d alarms, %d rebinds (%d need review), %d unmapped -> %s\n" % (
        len(report["tags"]), len(report["alarms"]), len(report["rebinds"]), len(report["review"]), len(report["unmapped"]), args.out))


if __name__ == "__main__":
    main()
