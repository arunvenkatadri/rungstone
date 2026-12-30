#!/usr/bin/env python3
"""acd_reduce.py - maintainers only: make a small test file of a Rockwell .ACD project, and check the original files.

  python3 tools/acd_reduce.py reduce PROJECT.ACD OUT.ACD
  python3 tools/acd_reduce.py check FOLDER

A project file is megabytes, most of it nothing to do with logic. `reduce` writes a file in the same container that
holds only the records skills/rungstone-plc/scripts/acd_source.py reads: the rungs, their order, the structured text, and
the objects they name with what those belong to. Bytes that reader does not look at are zero, so nothing else of the
project (tag values, descriptions, paths, user names) is in it. It is written only when it reads as the original does.

`check` finds the original files of fixtures/plc/acd/originals.json in FOLDER by their SHA-256 (this tool downloads
nothing) and compares each .ACD with the .L5X export of the same project and with its reduced file."""

import gzip
import hashlib
import json
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
import acd_source as acd  # noqa: E402

FIXTURES = os.path.join(ROOT, "fixtures", "plc", "acd")
END = 0xFFFFFFFF


def record(body, magic=0xFAFA):
    return struct.pack("<HI", magic, len(body) + 6) + bytes(body)


def database(recs, live=None):
    """A database of these records: its header gives the length used, the first record and the number of live records."""
    body = b"".join(recs)
    return struct.pack("<8sIIII", b"\0" * 8, 32 + len(body) - 1, 32, 0, len(recs) if live is None else live).ljust(
        32, b"\0") + body


def framed(body):
    """A live record's content with its own length first."""
    return record(struct.pack("<I", len(body) - 4) + bytes(body[4:]))


def comps_record(oid, parent, name_bytes, kind=0, mark=0):
    b = bytearray(378)
    name = bytes(name_bytes)
    end = next((i for i in range(0, len(name) - 1, 2) if name[i:i + 2] == b"\0\0"), len(name))
    struct.pack_into("<II", b, 16, oid, parent)
    b[24:24 + end] = name[:end]
    struct.pack_into("<H", b, 210, kind)
    b[377] = mark
    return framed(b)


def rung_record(rid, raw):
    b = bytearray(55)
    struct.pack_into("<I", b, 6, rid)
    b[10:18] = b"Rung NT\0"
    struct.pack_into("<I", b, 51, len(raw))
    return framed(bytes(b) + bytes(raw))


def text_record(body, first, last=None):
    """A structured text record: its numbers, and the bytes from `first` to `last`."""
    b = bytearray(body)
    for i in range(4, len(b)):
        if not (8 <= i < 18 or first <= i < (last or len(b))):
            b[i] = 0
    return framed(b)


def link_database(orders):
    links = [struct.pack("<10xIII", owner, this, after) for owner, ids in orders
             for this, after in zip([owner] + ids, ids + [END])]
    region = 32 + 22       # the first record says where the links begin
    head = struct.pack("<HI", 0xFEFE, 22) + b"\0" * 12 + struct.pack("<I", region)
    body = head + struct.pack("<HI", 0xFEFE, 6) + b"".join(links)
    return struct.pack("<8sIIIII", b"\0" * 8, 32 + len(body) - 1, 32, 0, 0, len(links)).ljust(32, b"\0") + body


def container(parts, build=0):
    """An .ACD of these members {name: content}, the plain Version.Log first, as in every project."""
    data, table, count = b"", b"", 0
    first = [n for n in parts if n.lower() == acd.LOG]
    for name, raw in [(n, parts[n]) for n in first] + [
            (name, gzip.compress(content, 9, mtime=0)) for name, content in parts.items() if name not in first]:
        table += name.encode("utf-16-le").ljust(520, b"\0") + struct.pack("<II", len(raw), len(data))
        data, count = data + raw, count + 1
    return data + table + struct.pack("<II", count, build)


def quick_info(version, code, level):
    return b"\xff\xfe" + ('<LogixQuickInfo><SWVersion String="RSLogix 5000 v%s"/><DeviceIdentity VendorID="1" ProductType='
                          '"14" ProductCode="%d" MajorRevision="%s"%s/></LogixQuickInfo>' % (
                              version, code, version.split(".")[0], ' SilLevel="%s"' % level if level else "")).encode("utf-16-le")


ST_FIELDS = {2005: (32, 46), 2003: (32, 40), 2002: (24, None), 2001: (24, None)}     # bytes the reader looks at


def reduced(data):
    """The small file for a project file: the same logic, and no other content."""
    before = acd.decode(data, True)
    got = acd.members(data)
    tree, orders = acd.Tree(got["comps.dat"]), acd.chains(got["regnlink.dat"])
    raws = dict((acd.u32(b, 6), bytes(b[55:])) for b in acd.records(got["sbregion.dat"], "sbregion.dat")
                if b[10:18] == b"Rung NT\0")
    st = acd.StructuredText(got["nameless.dat"])
    ctrl = [o for o in tree.kids[0] if tree.collection(o, "RxProgramCollection") is not None][0]
    want, texts, st_keep = {0}, [], []

    def keep(oid):
        while oid not in want:
            want.add(oid)
            oid = tree.parent[oid]

    routines = []
    for c in tree.kids[ctrl]:
        if tree.loose_name(c) in ("RxProgramCollection", "RxUDIDefinitionCollection"):
            for owner in tree.kids.get(c, ()):
                keep(owner)
                for rs in tree.kids.get(owner, ()):
                    if tree.loose_name(rs) == "RxRoutineCollection":
                        routines += tree.kids.get(rs, ())
        if tree.loose_name(c) == "RxTaskCollection":
            for t in tree.kids.get(c, ()):
                keep(t)
    for o in tree.parent:
        if tree.loose_name(o) == "SafetyController":
            keep(o)
    for r in routines:
        keep(r)
        texts += [raws[x].decode("utf-16-le") for x in orders[r] if x in raws and raws[x][1:4] != b"\xaa\x96\xaa"]
        if tree.kind[r] == acd.ST:
            below = [k for k in st.kids.get(r, ()) if acd.u16(st.body[k], 16) == 2005]
            while below:
                st_keep.append(below.pop(0))
                if acd.u16(st.body[st_keep[-1]], 16) == 2001:
                    texts.append(acd.stored_line(st.body[st_keep[-1]]))
                below += [k for k in st.kids.get(st_keep[-1], ()) if acd.u16(st.body[k], 16) in ST_FIELDS]
    for t in texts:
        for number in acd.REF.findall(t):
            oid = int(number, 16)
            if oid in tree.parent:
                keep(oid)
                m = re.match(r"(?:__Map:)?&([0-9a-fA-F]{8}):", tree.loose_name(oid))
                if m:
                    keep(int(m.group(1), 16))
    programs = set(tree.collection(ctrl, "RxProgramCollection"))
    comps = [comps_record(o, tree.parent[o], tree.name_bytes[o], tree.kind[o] if o in routines else 0,
                          tree.mark[o] if o in programs else 0) for o in tree.parent if o in want]
    regions = [rung_record(x, raws[x] if raws[x][1:4] != b"\xaa\x96\xaa" else raws[x][:4])
               for r in routines for x in orders[r] if x in raws]
    version, code, level = acd.identity(got["quickinfo.xml"], got[acd.LOG])
    out = container({
        "Version.Log": acd.SIGNATURE + (".\r\nSaved - V%s.00\r\n" % version).encode(),
        "QuickInfo.XML": quick_info(version, code, level), "Comps.Dat": database(comps), "SbRegion.Dat": database(regions),
        "RegnLink.Dat": link_database([(r, [x for x in orders[r] if x in raws]) for r in routines]),
        "Nameless.Dat": database([text_record(st.body[k], *ST_FIELDS[acd.u16(st.body[k], 16)]) for k in st_keep])},
        acd.u32(data, len(data) - 4))
    if acd.decode(out, True) != before:
        raise SystemExit("the small file does not read as the original does")
    return out


def export_logic(data):
    """What decode() should give, read from an .L5X export with nothing but an XML parser."""
    ctrl = ET.fromstring(data).find("Controller")
    out = {}
    for path, aoi in (("Programs/Program", False), ("AddOnInstructionDefinitions/AddOnInstructionDefinition", True)):
        for o in ctrl.iterfind(path):
            for r in o.iterfind("Routines/Routine"):
                kind, body = r.get("Type"), None
                if kind == "RLL":
                    body = [t.text.strip() for t in r.iterfind("RLLContent/Rung/Text")]
                elif kind == "ST":
                    body = [(t.text or "").strip("\r\n").rstrip() for t in r.iterfind("STContent/Line")]
                out[(aoi, o.get("Name"), r.get("Name"))] = (kind, body)
    return out


def decoded_logic(got):
    return dict(((o["aoi"], o["name"], r["name"]), (r["type"], [t.rstrip() for t in r["rungs"]]
                                                   if "rungs" in r else [t.rstrip() for t in r["lines"]]
                                                   if "lines" in r else None))
                for o in got["owners"] for r in o["routines"])


def differences(got, export):
    """The routines that differ between an .ACD and an .L5X export, with their number of equal rungs and lines."""
    a, b = decoded_logic(got), export_logic(export)
    closed = set(k for k in a if a[k][1] is None and a[k][0] in ("RLL", "ST"))     # source-protected: no text in either
    bad = sorted(k for k in set(a).union(b) if k not in closed and (k not in a or k not in b or a[k][0] != b[k][0]))
    same = 0
    for k in sorted(set(a).intersection(b)):
        x, y = a[k][1], b[k][1]
        if k in closed:
            continue
        if x is not None:
            x, y = ([acd.tidy_rung(t) for t in z or []] if a[k][0] == "RLL" else z for z in (x, y))
        if x != y:
            bad.append(k)
        elif x:
            same += len(x)
    return bad, same


def check(folder):
    with open(os.path.join(FIXTURES, "originals.json"), encoding="utf-8") as f:
        wanted = json.load(f)["pairs"]
    found = {}
    for d, _, names in os.walk(folder):
        for n in names:
            if n.lower().endswith((".acd", ".l5x")):
                with open(os.path.join(d, n), "rb") as f:
                    data = f.read()
                found[hashlib.sha256(data).hexdigest()] = data
    failed = 0
    for p in wanted:
        a, x = found.get(p["acd"]["sha256"]), found.get(p["l5x"]["sha256"])
        if a is None or x is None:
            print("%-14s not in this folder" % p["name"])
            failed = 1
            continue
        bad, same = differences(acd.decode(a), x)
        with open(os.path.join(FIXTURES, p["name"] + ".ACD"), "rb") as f:
            small = f.read() == reduced(a)
        print("%-14s v%s: %d rungs and lines equal, %d routine(s) differ, small file %s" % (
            p["name"], p["version"], same, len(bad), "as made now" if small else "NOT as made now"))
        failed |= bool(bad) or not small
    return failed


def main(argv):
    if len(argv) == 3 and argv[0] == "reduce":
        with open(argv[1], "rb") as f:
            out = reduced(f.read())
        with open(argv[2], "wb") as f:
            f.write(out)
        print("%s: %d bytes" % (argv[2], len(out)))
        return 0
    if len(argv) == 2 and argv[0] == "check":
        return check(argv[1])
    sys.stderr.write(__doc__ + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
