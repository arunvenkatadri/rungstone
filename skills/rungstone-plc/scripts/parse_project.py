"""
parse_project.py - turn PLC project exports into compact, data-free JSON.

Supported inputs (auto-detected from content, not just extension):
  * Rockwell Studio 5000 / RSLogix 5000 .L5X  (full project or partial export:
    program, routine, rung, AOI, UDT)
  * Siemens TIA Portal SimaticML .xml  (blocks, DBs, PLC tag tables, UDTs;
    SCL token streams, LAD/FBD FlgNet networks, STL)
  * Siemens SCL source .scl / IEC Structured Text source .st / .exp
  * PLCopen XML (CODESYS, Beckhoff export, Beremiz, ...)
  * Beckhoff TwinCAT 3 native .TcPOU / .TcGVL / .TcDUT / .TcIO / .TcTTO (task), the
    PLC project file .plcproj (which files make up the project, libraries), and the
    system manager files .tsproj / .xti (real-time tasks and I/O mapping links).
    Graphical bodies (LD/FBD/IL, CFC, SFC charts, UML) are listed as gaps, not read
  * Ladder neutral text / RSLogix 500 ASCII (.txt, .rll, .lad): one rung per
    line, e.g. "XIC(I:1/14)OTE(O:2/15);" or "SOR XIC I:1/14 OTE O:2/15 EOR"
  * I/O map / tag list .csv  (address + description columns)

What is kept: programs, routines, rungs, ST lines, networks, comments, tag
names, data types, descriptions, aliases, I/O addresses, module catalog
numbers.  What is dropped on purpose: every tag data value, start value,
default value and raw data block.  Tag data is usually most of an L5X file and
carries no logic.

Safety: logic that is vendor-flagged as safety (GuardLogix safety task /
Class="Safety", Siemens F-blocks, PLCopen SF_ function blocks, TwinSAFE) or
whose name looks like a safety function (E-stop, guard, light curtain, ...)
is NOT emitted.  It is listed under "excluded_safety" with the reason, so it
can be reported to the user but never analysed or translated.  Heuristic
(name-only) exclusions can be released with --allow-suspected NAME after an
engineer confirms the item is not safety-rated; vendor-flagged items cannot.

Usage:
  python3 parse_project.py FILE [FILE ...] [-o out.json] [--pretty]
                           [--allow-suspected NAME ...]
"""

import argparse
import bisect
import csv
import hashlib
import io
import json
import os
import re
import sys
import xml.etree.ElementTree as ET  # Element/tostring only; parsing goes through safe_xml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _shared import safe_xml, textdecode  # noqa: E402  (defusedxml when available, DTD/entity guard otherwise)
from _shared import linear_re  # noqa: E402
from _shared import textsniff  # noqa: E402
from _shared import mdtext  # noqa: E402  (text from an export put into Markdown)  (text formats no reader understands yet: reported, never misread)
import stl_source  # noqa: E402  (STEP 7 Classic STL source code sections)
import l5k_source  # noqa: E402  (Rockwell .L5K text, read into the L5X model)
import tag_data  # noqa: E402  (Rockwell tag data: fingerprints and values, see tag_data.py)
import export_facts  # noqa: E402  (what an export says beside logic, tags and types: for a comparison)
import l5x_parts  # noqa: E402  (every part of an L5X export: read, ignored or not read)
import graph_model as gm  # noqa: E402  (exact graphs of LAD/FBD/CFC/SFC content)
import st_reader  # noqa: E402  (the ST/SCL reader simulate.py runs: the evidence that a text body is ST/SCL)

# --------------------------------------------------------------------------
# Safety detection
# --------------------------------------------------------------------------

# Safety exclusion by name: the term table and matcher are shared by every skill (_shared/safety_names.py, which
# explains both). A heuristic on top of the structural signals below (safety programs and tasks, safety signatures,
# F-blocks, safety instructions, modules and data types). Matched against program, routine, POU, block and AOI names
# (not against every tag: standard logic that reads an "EStop_OK" status bit stays in scope, flagged).
from _shared import safety_names  # noqa: E402
SAFETY_TERMS = safety_names.SAFETY_TERMS
name_words = safety_names.name_words
safety_term = safety_names.safety_term


# ^f_ / ^f- is the Siemens F-block prefix; F_TRIG (and instance names F_TRIG0, F_TRIG_1) is the IEC 61131-3 standard
# falling-edge block, so it is not taken for one. F_TRIG_SAFE and other F_ names still are.  In Siemens code (STEP 7
# Safety) an F_ or F- name marks a fail-safe block; in TwinCAT and CODESYS F_ is the ordinary prefix for any FUNCTION
# (an independent run over real TwinCAT projects found it excluded every ordinary function), so formats that are not
# Siemens use SAFETY_NAME_NO_F_RE, which leaves the prefix out.
F_PREFIX_RE = re.compile(r"(?i)^f_(?!trig(?:_?\d+)?$)|^f-")


class _Term(object):
    def __init__(self, term):
        self.term = term

    def group(self, *_):
        return self.term


class _SafetyNames(object):
    """search(name) -> an object whose group(0) is the term found, or None (the interface of a compiled regex)."""

    def __init__(self, f_prefix):
        self.f_prefix = f_prefix

    def search(self, name):
        if self.f_prefix:
            m = F_PREFIX_RE.search(name or "")
            if m:
                return m
        t = safety_term(name)
        return _Term(t) if t else None


SAFETY_NAME_RE = _SafetyNames(True)
SAFETY_NAME_NO_F_RE = _SafetyNames(False)

# Rockwell GuardLogix / Compact GuardLogix safety application instructions and
# integrated safety drive instructions.
ROCKWELL_SAFETY_INSTR = {
    "ESTOP", "ROUT", "RIN", "DCS", "DCST", "DCSTL", "DCSTM", "DCSRT", "DCM",
    "DCA", "DCAF", "DIN", "EMD", "ENPEN", "FPMS", "FSBM", "LC", "SMAT", "THRS",
    "THRSE", "TSAM", "TSSM", "CROUT", "CBCM", "CBIM", "CBSSM", "MMVC", "SFX",
    "SS1", "SS2", "SOS", "SBC", "SLS", "SLP", "SDI", "SBT", "AVC", "MDSC",
}
# Siemens Safety Advanced / STEP 7 Safety library instructions.
SIEMENS_SAFETY_INSTR = {
    "ESTOP1", "TWO_H_EN", "TWO_HAND", "MUTING", "MUT_P", "EV1OO2DI", "FDBACK",
    "SFDOOR", "ACK_GL", "ACK_OP", "SENDDP", "RCVDP", "SENDS7", "RCVS7",
    "SAFETY_ESTOP", "F_TRIG_SAFE",
}
ROCKWELL_SAFETY_RE = re.compile(r"\b(%s)\s*\(" % "|".join(sorted(ROCKWELL_SAFETY_INSTR, key=len, reverse=True)))
SIEMENS_SAFETY_RE = re.compile(r'(?i)"?\b(%s)\b"?' % "|".join(sorted(SIEMENS_SAFETY_INSTR, key=len, reverse=True)))
PLCOPEN_SAFETY_RE = re.compile(r"\bSF_[A-Za-z0-9_]+\b")
SAFE_TYPE_RE = re.compile(r"\bSAFE(BOOL|INT|DINT|WORD|BYTE|DWORD|TIME|UINT|SINT|USINT|UDINT)\b", re.I)
SAFETY_MODULE_RE = re.compile(
    r"(?i)(1734-[IO]B\d+S|1734-OBV\d+S|1732ES|1791DS|1791ES|1756-[IO]B\d+S|5069-[IO]B\d+S|"
    r"5069-OBV\d+S|1756-L\d+[A-Z]*S\b|5069-L\d+[A-Z]*S|1769-L\d+[A-Z]*S|440R|440C|GSR|F-DI|F-DQ|F-AI|"
    # Guard I/O of every family (1734-IE4S, 1756-OBV8S, 5094-IB16S ...), safety partners (1756-L7SP, L8SP) and
    # Kinetix integrated-safety drives (2198-...-ERS, ERS2, ERS3, ERS4)
    r"(?:1734|1756|5069|5094|1732E?)-[A-Z]{2,4}\d+S(?:XT|K)?\b|1756-L\d+SP\w*|2198-[\w-]*?-?ERS\d?\b|"
    # GuardLogix controllers with a suffix after the S (1756-L73SXT, 1756-L84ESK), the first GuardLogix partner
    # (1756-LSP) and Compact GuardLogix 1768 (1768-L43S, L45S)
    r"1756-L\d+[A-Z]*S[A-Z]*\b|1756-LSP\b|1768-L\d+[A-Z]*S\w*)"
)


class Ctx(object):
    """Per-run options shared by the format parsers."""

    def __init__(self, allow_suspected=None, listing_only=False, declarations_only=False, facts=False):
        # True when the file is read to be compared (diff_exports.load_side): export_facts.py's entries are kept
        self.facts = facts
        self.allow_suspected = set(n.lower() for n in (allow_suspected or []))
        # True when a file is read only to decide which data types are withheld (diff_exports.consult_tree): the
        # code of IEC / SCL text blocks is not read, only their names, data types and whether they are excluded
        self.declarations_only = declarations_only
        # True when a file is read away from its project folder (git mode copies only changed files; the git
        # text view gets a temporary file): a .plcproj is then read as a listing only, with no folder checks
        self.listing_only = listing_only

    def name_is_suspected(self, *names, **kw):
        """kw f_prefix=False: do not treat an F_ / F- name as safety (TwinCAT, CODESYS, IEC text)."""
        rx = SAFETY_NAME_RE if kw.get("f_prefix", True) else SAFETY_NAME_NO_F_RE
        for n in names:
            if n and rx.search(n) and n.lower() not in self.allow_suspected:
                return n
        return None


def new_project(path, fmt):
    return {
        "file": path,
        "format": fmt,
        "target": None,
        "controller": None,
        "tasks": [],
        "routines": [],
        "aois": [],
        "data_types": [],
        "tags": [],
        "io_modules": [],
        "io_links": [],
        "excluded_safety": [],
        "third_party": [],
        "warnings": [],
    }


# Code that looks like it came from a vendor, OEM or library rather than the plant's own engineers.
# Translating it copies someone else's code to another platform, so every hit becomes a high-risk
# review item and the engineer confirms the license allows porting (or uses the target's own library).
LIBRARY_NAME_RE = re.compile(r"^(P_|raC_|raM_|PlantPAx|LGF_|LBC_|LCom_|LSim_|LDrvSafe|LAxis|LCon_|LPD_|SINA_|SIMATIC_)")


# Formats whose files are not read at all: the file is reported as "not read" with the reason, and every
# command lists it so that nothing is silently left out or analysed as a different language.
# Rockwell Logix project formats: both give the same model (an .L5K is read into the L5X element tree).
LOGIX_FORMATS = ("rockwell-l5x", "rockwell-l5k")

NOT_READ_FORMATS = ("binary-project", "unknown", "unknown-xml", "refused-xml", "rockwell-l5k-unread",
                    "instruction-list-text", "io-map-xlsx-unread", "siemens-s7200-stl", "event-log-csv",
                    "codesys-library-list")


def mark_not_read(project, item, reason):
    """Record that a file (item = its name) or one object in it was not read, and why. Never analysed."""
    project.setdefault("not_read", []).append({"item": item, "reason": reason})
    return project


def not_read_project(path_, fmt, reason):
    pr = new_project(path_, fmt)
    pr["warnings"].append(reason)
    return mark_not_read(pr, os.path.basename(path_), reason)


def file_not_read(pr):
    """Why a parsed file as a whole was not read (a parse error, a format not recognised), or None."""
    base = os.path.basename((pr or {}).get("file") or "")
    for n in (pr or {}).get("not_read") or []:
        if n.get("item") in (None, base):
            return n.get("reason") or "not read"
    return None


def not_read_items(projects):
    """Every file or object the readers left out, as [{file, item, reason}] (for each command's report)."""
    out = []
    for pr in projects:
        for n in pr.get("not_read") or []:
            out.append({"file": os.path.basename(pr.get("file") or ""), "item": n.get("item"), "reason": n.get("reason")})
    return out


def not_read_md(items, heading="## Not read"):
    """Markdown lines for a report's "Not read" section ([] when everything was read)."""
    if not items:
        return []
    C = mdtext.code
    out = [heading, "", "These were not read, so nothing below covers them:", ""]
    for x in items:
        where = C(x["file"]) if x["item"] in (None, x["file"]) else "%s: %s" % (C(x["file"]), C(x["item"]))
        if x.get("side") in ("old", "new"):
            where += " (%s)" % x["side"]
        out.append("- **%s**: %s" % (where, C(x["reason"])))
    return out + [""]


def coverage(projects):
    """How much of the input was analysed: {"status": "complete" | "partial" | "none", "files", "files_not_read",
    "items_not_read"}. "none" when no file gave any logic, tag or type to analyse (every file was not read, or
    every body in it was; a read .plcproj and a fingerprint-compared TwinSAFE project count as analysed);
    "partial" when something was analysed and something was not read. Every command
    puts this in its result and says it at the top of its report, and the command line turns it into the exit
    code (3 for none, at least 1 for partial)."""
    items = not_read_items(projects)
    analysed = False
    whole = 0
    for pr in projects:
        if pr.get("format") in NOT_READ_FORMATS:
            whole += 1
            continue
        marked = set(n.get("item") for n in pr.get("not_read") or [])
        if pr.get("tags") or pr.get("data_types") or pr.get("aois") or any(
                r.get("id") not in marked and r.get("name") not in marked for r in pr.get("routines") or []):
            analysed = True
        # a TwinCAT project file that was read (its files, libraries, parameters, defines and settings are
        # compared), and a TwinSAFE project compared by the fingerprints of its files' bytes (never read): diff and
        # review compare both, so a change to them is a change found, not "nothing analysed"
        if pr.get("project_listing") or (pr.get("format") == "twinsafe" and any(
                e.get("files") or e.get("fingerprint") for e in pr.get("excluded_safety") or [])):
            analysed = True
    status = "none" if not analysed else ("partial" if items else "complete")
    return {"status": status, "files": len(projects), "files_not_read": whole, "items_not_read": len(items)}


def merge_coverage(*covs):
    """One coverage for a result built from several sets of files (both sides of a diff): none when any side
    had nothing analysed, since a comparison with an empty side covers nothing."""
    covs = [c for c in covs if c]
    if not covs:
        return None
    status = "none" if any(c["status"] == "none" for c in covs) else (
        "partial" if any(c["status"] == "partial" for c in covs) else "complete")
    return {"status": status, "files": sum(c["files"] for c in covs),
            "files_not_read": sum(c["files_not_read"] for c in covs),
            "items_not_read": sum(c["items_not_read"] for c in covs)}


def coverage_md(cov):
    """The line every report starts with when not everything was analysed ([] when everything was)."""
    if not cov or cov.get("status") == "complete":
        return []
    if cov["status"] == "none":
        read = cov["files"] - cov["files_not_read"]
        if not cov["files"]:
            what = "The input holds no file Rungstone reads"
        elif not read:
            what = "None of the %d input file(s) could be read" % cov["files"]
        else:
            what = "%d input file(s) were read, but no block in them could be read, so they gave no logic or tags " \
                   "to analyse" % read
            if cov["files_not_read"]:
                what += "; the other %d could not be read at all" % cov["files_not_read"]
        return ["**Nothing was analysed.** %s, so this report covers nothing: an empty result here does not mean "
                "there is nothing to find. See Not read below." % what, ""]
    return ["**Not everything was analysed.** %d file(s) or object(s) were not read (listed under Not read); "
            "nothing in this report covers them." % cov["items_not_read"], ""]


def text_digest(text):
    """sha256 (first 16 hex) of a text body with whitespace runs collapsed, so a change to a body that is not
    read is still seen by a diff."""
    return hashlib.sha256(re.sub(r"\s+", " ", text or "").strip().encode("utf-8")).hexdigest()[:16]


# block attribute lines between a source block's header and its declarations or code
HEADER_ATTR_RE = re.compile(r"^\s*(?:\{.*\}|(?:VERSION|AUTHOR|FAMILY|NAME)\s*:.*|TITLE\s*=.*|KNOW_HOW_PROTECT|"
                            r"NON_RETAIN|UNLINKED|READ_ONLY|CODE_VERSION1|)\s*$", re.I)
SFC_TEXT_NOT_READ = ("Textual Sequential Function Chart (IEC 61131-3 INITIAL_STEP / STEP / TRANSITION; experimental "
                     "check, not checked against a document): Rungstone does "
                     "not read the textual SFC form, so its logic is not read (not analysed as Structured Text). "
                     "Export the chart as PLCopen XML, which is read, or check it in the vendor tool.")
NOT_ST_NOT_READ = ("Body not recognised as %s: Rungstone's %s reader could not read %d of its %d statements (for "
                   "example: %s), so its logic was not read rather than analysed in part. If it is another language, "
                   "export it in a form Rungstone reads.")
UNENDED_NOT_READ = ("%d block(s) in this body are never ended (%s), so which statements belong to them is not known. "
                    "Each was skipped up to its first ';', which leaves out its first statement; the statements after "
                    "that were read as if they stood outside it.%s Check the source.")
UNENDED_INNER = " The missing end may be that of a block of the same kind inside it."
NESTED_NOT_READ = ("Code nested too deeply for Rungstone's %s reader to follow (near line %s), so its logic was not read. "
                   "Split the nested statement or expression into several to have it read.")
BLOCK_END_RE = re.compile(r"^[ \t]*END_(FUNCTION_BLOCK|FUNCTION|PROGRAM|ORGANIZATION_BLOCK|DATA_BLOCK|TYPE|ACTION|METHOD|"
                          r"PROPERTY|INTERFACE)\b", re.I | re.M)
# the block an instance data block names in place of variables: "FB_Mixer" on a line of its own, or as STEP 7
# Classic writes it, FB_Mixer or FB 10, on its own line or after the data block's name
INSTANCE_DB_RE = re.compile(r'''(?:^[ \t]*|\bDATA_BLOCK[ \t]+(?:"[^"\n]+"|DB[ \t]*\d+|\w+)[ \t]+)'''
                            r'''(?!(?:DATA_BLOCK|STRUCT|UDT|VAR\w*|END_\w+|(?:NON_)?RETAIN|BEGIN|KNOW_HOW_PROTECT|READ_ONLY|'''
                            r'''UNLINKED|NON_OPT\w*)\b)("[^"\n]+"|FB[ \t]*\d+|[A-Za-z_]\w*)[ \t]*;?[ \t]*\r?$''', re.M | re.I)
BLOCKS_MISSING_NOT_READ = ("%d block(s) in this file end with END_... but have no header Rungstone could find (other "
                           "text before the header on its line hides it), so they were not read.")
TEXT_BEFORE_NOT_READ = ("Text before the first block header was not read (it starts: '%s'). If it holds a block, "
                        "put its header at the start of a line.")
TEXT_BEFORE_NOT_READ_UNQUOTED = ("Text before the first block header was not read (%d characters, not quoted: they "
                                 "belong to the first block, whose definition may be withheld as safety-related). If "
                                 "it holds a block, put its header at the start of a line.")
UNIT_RE = re.compile(r"^[ \t]*UNIT\s+(\w+)\s*;", re.I | re.M)
UNIT_NOT_READ = ("Unit structure (UNIT / INTERFACE / IMPLEMENTATION with USES and forward declarations; experimental "
                 "check, not checked against a document): Rungstone does not read this dialect's unit structure, so "
                 "what the unit itself declares (its uses and interface) was not read. The functions and function "
                 "blocks in it are read as Structured Text where the ST reader can read them.")
IL_NOT_READ = ("Instruction List (IL) body: Rungstone has no IL reader, so its logic is not read (not analysed as "
               "Structured Text). Rewrite it in ST or check it in the vendor tool.")


def flag_third_party(project, kind, name, evidence):
    if evidence:
        project["third_party"].append({"kind": kind, "name": name, "evidence": "; ".join(evidence)})


def safety_fp(content, exact=False):
    """A short fingerprint of excluded content (an element, a body of text, a file's bytes): it changes whenever
    the content changes (GUIDs, line ids, timestamps and whitespace aside), and says nothing else about it. The
    content itself is never kept. exact (the Rockwell readers): text is taken as written, only whitespace between
    elements (an export's indentation) is left out."""
    if content is None:
        return None
    if ET.iselement(content):
        # the same digest graphical content gets: GUIDs, line-id tables and timestamps change on every save
        return content_digest(content, exact)
    if not isinstance(content, (bytes, str)):
        content = json.dumps(content, sort_keys=True, default=str)
    if isinstance(content, str):
        # whitespace is folded, as in the logic comparison; a file's bytes are taken as they are
        content = (content if exact else " ".join(content.split())).encode("utf-8", "replace")
    return hashlib.sha256(content).hexdigest()[:16]


def exclude(project, kind, name, reason, confidence, program=None, size=None, content=None, exact=False):
    entry = {"kind": kind, "name": name, "reason": reason, "confidence": confidence}
    fp = safety_fp(content, exact)
    if fp:
        entry["fingerprint"] = fp
    if program:
        entry["program"] = program
    if size is not None:
        entry["size"] = size
    project["excluded_safety"].append(entry)


# --------------------------------------------------------------------------
# XML helpers
# --------------------------------------------------------------------------

def cover(project, el, reason):
    """Mark an element excluded as safety-related (compared by its own fingerprint): l5x_parts does not walk it."""
    if el is not None:
        project.setdefault("_covered", {})[id(el)] = reason


def lname(el):
    tag = el.tag
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[1] if tag.startswith("{") else tag


def kids(el, name=None):
    return [c for c in list(el) if name is None or lname(c) == name]


def kid(el, name):
    for c in list(el):
        if lname(c) == name:
            return c
    return None


def path(el, *names):
    cur = el
    for n in names:
        if cur is None:
            return None
        cur = kid(cur, n)
    return cur


def text_of(el):
    if el is None:
        return None
    t = "".join(el.itertext()).strip()
    return t or None


def descendants(el, name):
    return [d for d in el.iter() if lname(d) == name]


def compact(d):
    """Drop keys whose value is None / empty so the JSON stays small."""
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


# --------------------------------------------------------------------------
# Rockwell L5X
# --------------------------------------------------------------------------

def l5x_description(el):
    d = kid(el, "Description")
    return text_of(d)


def l5x_tag(el, scope):
    attrs = el.attrib
    t = {
        "name": attrs.get("Name"),
        "scope": scope,
        "data_type": attrs.get("DataType"),
        "tag_type": attrs.get("TagType"),
        "alias_for": attrs.get("AliasFor"),
        "usage": attrs.get("Usage"),
        "dimensions": attrs.get("Dimensions"),
        "constant": attrs.get("Constant") == "true" or None,
        "external_access": attrs.get("ExternalAccess"),
        "description": l5x_description(el),
        "source": "l5x",
    }
    if attrs.get("Class") == "Safety":
        t["safety"] = "vendor-flagged (Class=Safety)"
    comments = kid(el, "Comments")
    if comments is not None:
        mc = {}
        for c in kids(comments, "Comment"):
            if c.attrib.get("Operand"):
                mc[c.attrib["Operand"]] = text_of(c)
        t["member_comments"] = mc
    return compact(t)


def l5x_routine(project, rt, program, kind, ctx, safety_program):
    name = rt.attrib.get("Name")
    rtype = rt.attrib.get("Type", "RLL")
    rid = "%s/%s" % (program, name)
    out = {"id": rid, "program": program, "name": name, "language": rtype, "kind": kind,
           "description": l5x_description(rt)}

    if kid(rt, "EncodedData") is not None or rt.find(".//EncodedData") is not None:
        project["warnings"].append("%s is source-protected (EncodedData); its logic cannot be read." % rid)
        mark_not_read(project, rid, "source-protected (EncodedData); its logic cannot be read.")
        out["protected"] = True
        project["routines"].append(compact(out))
        return

    if safety_program:
        exclude(project, "routine", rid, safety_program, "vendor-flagged", program=program, content=rt, exact=True)
        cover(project, rt, safety_program)
        return
    hit = ctx.name_is_suspected(name)
    if hit:
        exclude(project, "routine", rid, "name suggests a safety function (%s)" % hit, "suspected", program=program,
                content=rt, exact=True)
        cover(project, rt, "name suggests a safety function")
        return

    if rtype == "RLL":
        rungs = []
        content = kid(rt, "RLLContent")
        for r in kids(content, "Rung") if content is not None else []:
            txt = text_of(kid(r, "Text")) or ""
            num = gm.to_int(r.attrib.get("Number"), len(rungs))    # its place when Number is not a whole number
            m = ROCKWELL_SAFETY_RE.search(txt)
            if m:
                exclude(project, "rung", "%s rung %d" % (rid, num),
                        "contains safety instruction %s" % m.group(1), "vendor-flagged", program=program, content=txt,
                        exact=True)
                cover(project, r, "contains a safety instruction")
                rungs.append({"number": num, "text": "[withheld: safety instruction %s]" % m.group(1), "withheld": True})
                continue
            rungs.append(compact({"number": num, "text": txt, "comment": text_of(kid(r, "Comment")),
                                  "type": r.attrib.get("Type") if r.attrib.get("Type") not in (None, "N") else None}))
        out["rungs"] = rungs
        deep = [x["number"] for x in rungs if not x.get("withheld") and gm.rll_depth(x.get("text")) > gm.RLL_MAX_NESTING]
        if deep:
            gap = ("rung %s: branches nested more than %d deep are not read as a graph; the rung is compared and "
                   "shown as text only" % (", ".join(str(d) for d in deep), gm.RLL_MAX_NESTING))
            out["graph_gaps"] = [gap]
            project["warnings"].append("%s %s" % (rid, gap))
    elif rtype == "ST":
        content = kid(rt, "STContent")
        lines = []
        for ln in kids(content, "Line") if content is not None else []:
            # its place when Number is not a whole number
            lines.append({"number": gm.to_int(ln.attrib.get("Number"), len(lines)),
                          "text": (ln.text or "").strip("\r\n").rstrip()})
        body = "\n".join(l["text"] for l in lines)
        m = ROCKWELL_SAFETY_RE.search(body)
        if m:
            exclude(project, "routine", rid, "contains safety instruction %s" % m.group(1), "vendor-flagged", program=program,
                    content=body, exact=True)
            cover(project, rt, "contains a safety instruction")
            return
        out["lines"] = lines
    elif rtype == "FBD":
        out["networks"] = graph_networks(project, gm.l5x_fbd_graphs(kid(rt, "FBDContent")), rid, program,
                                         ROCKWELL_SAFETY_INSTR, "sheet")
        if any(n.get("withheld") for n in out["networks"]):
            cover(project, kid(rt, "FBDContent"), "contains a safety instruction")
    elif rtype == "SFC":
        chart = gm.l5x_sfc_graph(kid(rt, "SFCContent"))
        out["networks"] = graph_networks(project, [chart], rid, program, ROCKWELL_SAFETY_INSTR, "chart",
                                         safety_re=ROCKWELL_SAFETY_RE)
        if not any(n.get("withheld") for n in out["networks"]):
            sfc_bodies(project, chart, program, name, ROCKWELL_SAFETY_RE, logix=True)
        else:
            cover(project, kid(rt, "SFCContent"), "contains a safety instruction")
    else:
        project["warnings"].append("%s: routine type %s not decoded." % (rid, rtype))
        mark_not_read(project, rid, "routine type %s is not decoded, so its logic was not read." % rtype)
    project["routines"].append(compact(out))


def graph_texts(net):
    """Every piece of text a network holds (types, instances, operands, ST bodies, conditions, presets), for the
    safety checks: excluded logic must never be emitted, whichever element it hides in."""
    for n in net.get("nodes", []):
        for f in ("type", "instance", "operand", "expr", "body", "condition", "condition_tag", "name", "duration"):
            if n.get(f):
                yield n["kind"], str(n[f])
        for v in (n.get("params") or {}).values():
            yield n["kind"], str(v)
        for a in n.get("actions") or []:
            for f in ("body", "name", "duration"):
                if a.get(f):
                    yield "action", str(a[f])


def graph_networks(project, nets, rid, program, safety_types, label, safety_re=None):
    """Network entries for a routine's graphs: exact text and references from the graph, the graph itself,
    and any part of the export that could not be read ("gaps"). A network holding a safety instruction (as an
    element, or written in an action body, transition condition or parameter) is withheld, as a rung is."""
    out = []
    for net in nets:
        hit = sorted(set(n.get("type") for n in net.get("nodes", []) if (n.get("type") or "").upper().strip('"') in safety_types))
        if not hit and safety_re is not None:
            for _, t in graph_texts(net):
                m = safety_re.search(t)
                if m:
                    hit = [m.group(1) if m.groups() else m.group(0)]
                    break
        where = "%s %s %s" % (rid, label if net.get("kind") != "condition" else "network", net.get("number"))
        if hit:
            exclude(project, "network", where, "contains safety instruction %s" % hit[0], "vendor-flagged", program=program,
                    content=net)
            out.append({"number": net.get("number"), "text": "[withheld: safety instruction %s]" % hit[0], "withheld": True})
            continue
        text, refs = gm.describe(nets, net)
        entry = {"number": net.get("number"), "language": net.get("language"), "title": net.get("title"),
                 "comment": net.get("comment"), "text": text, "refs": refs, "graph": net}
        for g in net.get("gaps", []):
            project["warnings"].append("%s: %s" % (where, g))
        out.append(compact(entry))
    return out


def sfc_bodies(project, chart, program, routine, safety_re, logix=False):
    """SFC action bodies and transition conditions written inline in ST, as ST routines of their own, so the
    reference, check and diff paths read them like any other ST. Logix: id Program/Routine.Name; PLCopen: POU.Name."""
    by_id = dict((n["id"], n) for n in chart.get("nodes", []))
    step_of = dict((w["to"][0], by_id[w["from"][0]].get("name")) for w in chart.get("wires", [])
                   if w["from"][1] == "action" and w["from"][0] in by_id)
    for n in chart.get("nodes", []):
        bodies = []
        if n["kind"] == "action" and n.get("body"):
            bodies.append(("sfc_action", n.get("name") or "action" + n["id"], n["body"]))
        if n["kind"] == "action_block":
            # named by the step it belongs to, not by the export's ids (renumbered on save)
            step = step_of.get(n["id"]) or "actions"
            inline = [a for a in n.get("actions", []) if a.get("body")]
            for i, a in enumerate(inline):
                bodies.append(("sfc_action", a.get("name") or "%s_action%s" % (step, "" if len(inline) == 1 else i + 1), a["body"]))
        if n["kind"] == "transition" and n.get("condition"):
            bodies.append(("sfc_transition", n.get("name") or "transition" + gm.transition_label(chart, n).lstrip("#"), n["condition"]))
        for kind, sub, body in bodies:
            if logix:
                rid, prog, name = "%s/%s.%s" % (program, routine, sub), program, "%s.%s" % (routine, sub)
            else:
                rid, prog, name = "%s.%s" % (routine, sub), routine, sub
            m = safety_re.search(body)
            if m:
                exclude(project, "routine", rid, "contains safety instruction %s" % m.group(1), "vendor-flagged", program=prog,
                        content=body, exact=logix)
                continue
            project["routines"].append({"id": rid, "program": prog, "name": name, "kind": kind, "language": "ST",
                                        "lines": [{"number": i + 1, "text": l.rstrip()} for i, l in enumerate(body.splitlines())]})


def l5x_aoi_defaults(project, aoi, name, safety, summaries):
    """Tag data records of an AOI's parameter and local tag defaults (the values a new instance starts with)."""
    for group in ("Parameter", "LocalTag"):
        for p in descendants(aoi, group):
            rec = tag_data.record(p, summaries, p.attrib.get("Name") or "", "aoi:" + name,
                                  "AOI default" if group == "Parameter" else "AOI local tag default",
                                  p.attrib.get("DataType"), safety=safety)
            if rec:
                project["_tag_data"].append(rec)


def l5x_aoi(project, aoi, ctx, summaries=None):
    name = aoi.attrib.get("Name") or placeholder_name(project, "AOI")
    if kid(aoi, "EncodedData") is not None:
        project["warnings"].append("AOI %s is source-protected; its logic cannot be read." % name)
        mark_not_read(project, "AOI " + name, "source-protected; its logic cannot be read.")
    params = []
    for p in descendants(aoi, "Parameter"):
        params.append(compact({"name": p.attrib.get("Name"), "data_type": p.attrib.get("DataType"),
                               "usage": p.attrib.get("Usage"), "required": p.attrib.get("Required") == "true",
                               "visible": p.attrib.get("Visible") == "true",
                               "external_access": p.attrib.get("ExternalAccess"),
                               "dimensions": p.attrib.get("Dimensions") if p.attrib.get("Dimensions") not in (None, "0") else None,
                               "constant": p.attrib.get("Constant") == "true",
                               "radix": p.attrib.get("Radix"),
                               "description": l5x_description(p)}))
    local = [compact({"name": t.attrib.get("Name"), "data_type": t.attrib.get("DataType"),
                      "external_access": t.attrib.get("ExternalAccess"),
                      "dimensions": t.attrib.get("Dimensions") if t.attrib.get("Dimensions") not in (None, "0") else None,
                      "radix": t.attrib.get("Radix"),
                      "description": l5x_description(t)}) for t in descendants(aoi, "LocalTag")]
    # which scan modes run the AOI's Prescan / Postscan / EnableInFalse routines
    execute = ", ".join(k for k, a in (("Prescan", "ExecutePrescan"), ("Postscan", "ExecutePostscan"),
                                       ("EnableInFalse", "ExecuteEnableInFalse")) if aoi.attrib.get(a) == "true")
    entry = compact({"name": name, "revision": aoi.attrib.get("Revision"), "description": l5x_description(aoi),
                     "execute": execute or None, "parameters": params, "local_tags": local})
    if aoi.attrib.get("Class") == "Safety":
        l5x_aoi_defaults(project, aoi, name, "safety AOI (Class=Safety)", summaries)
        exclude(project, "aoi", name, "safety AOI (Class=Safety)", "vendor-flagged", content=aoi, exact=True)
        cover(project, aoi, "safety AOI (Class=Safety)")
        return
    hit = ctx.name_is_suspected(name)
    if hit:
        l5x_aoi_defaults(project, aoi, name, "AOI excluded as safety-related by name", summaries)
        exclude(project, "aoi", name, "name suggests a safety function (%s)" % hit, "suspected", content=aoi, exact=True)
        cover(project, aoi, "name suggests a safety function")
        return
    l5x_aoi_defaults(project, aoi, name, None, summaries)
    project["aois"].append(entry)
    ev = []
    if (aoi.attrib.get("Vendor") or "").strip():
        ev.append("Vendor=%s" % aoi.attrib["Vendor"].strip())
    if name and LIBRARY_NAME_RE.match(name):
        ev.append("name matches a vendor library prefix")
    if kid(aoi, "EncodedData") is not None:
        ev.append("source-protected (usually supplied by a vendor or OEM)")
    flag_third_party(project, "aoi", name, ev)
    routines = kid(aoi, "Routines")
    for rt in kids(routines, "Routine") if routines is not None else []:
        l5x_routine(project, rt, "AOI:" + name, "aoi", ctx, None)


def l5x_tag_data(project, el, t, summaries):
    """The tag data record of an L5X tag (see tag_data.py), kept in the project's private _tag_data list."""
    running = "a consumed tag: the producing controller writes it" if t.get("tag_type") == "Consumed" else None
    rec = tag_data.record(el, summaries, t.get("name") or "", t.get("scope") or "", "tag", t.get("data_type"),
                          safety=t.get("safety"), running=running, tag_type=t.get("tag_type"))
    if rec:
        project["_tag_data"].append(rec)
        project.setdefault("_tag_els", []).append((el, rec))
    return rec


def l5x_module_data(project, m, summaries):
    """Tag data records of a module's configuration, input and output tags (Name:C, Name:I, Name:O)."""
    name = m.attrib.get("Name") or "(no name)"
    safety = "safety I/O module" if SAFETY_MODULE_RE.search(m.attrib.get("CatalogNumber", "")) else None
    conns = descendants(m, "Connection")
    for el in descendants(m, "ConfigTag"):
        rec = tag_data.record(el, summaries, name + ":C", "controller", "module configuration tag",
                              el.attrib.get("DataType"), safety=safety)
        if rec:
            project["_tag_data"].append(rec)
    held = [(c, el) for c in conns for el in descendants(c, "InputTag") + descendants(c, "OutputTag")]
    inside = set(id(el) for _, el in held)
    # an input or output tag outside any <Connection> is kept too, under the module's name
    held += [(None, el) for el in descendants(m, "InputTag") + descendants(m, "OutputTag") if id(el) not in inside]
    for c, el in held:
        suffix = "" if c is not None and len(conns) == 1 else " (connection %s)" % (
            (c.attrib.get("Name") or "?") if c is not None else "none")
        letter, io = ("I", "input") if lname(el) == "InputTag" else ("O", "output")
        rec = tag_data.record(el, summaries, "%s:%s%s" % (name, letter, suffix), "controller", "module %s tag" % io,
                              el.attrib.get("DataType"), safety=safety,
                              running="the module's %s image: it changes while the controller runs" % io)
        if rec:
            project["_tag_data"].append(rec)


def l5x_safety_types(project, root, ctx):
    """Data of an AOI or UDT excluded as safety-related is safety-rated wherever it is held: every tag (or AOI
    default) whose data type is such an AOI or UDT, or holds one in a member, keeps only the fingerprint of its data
    (tag_data.make_safety). Excluded: an AOI excluded by parse_l5x (Class=Safety or a name suggesting a safety
    function), and an AOI that is not read (source-protected, or written in a form not read) or a UDT whose name
    suggests a safety function."""
    ctrl = kid(root, "Controller")
    if ctrl is None:
        return
    excluded, contains, defs, conf = {}, {}, {}, {}
    for e in project["excluded_safety"]:
        if e.get("kind") == "aoi" and e.get("name"):
            excluded[e["name"].upper()] = "an instance of AOI %s, excluded as safety-related" % e["name"]
            conf[e["name"].upper()] = e.get("confidence")
    dts = kid(ctrl, "DataTypes")
    for dt in kids(dts, "DataType") if dts is not None else []:
        n = dt.attrib.get("Name") or ""
        hit = ctx.name_is_suspected(n)
        if hit:
            excluded.setdefault(n.upper(), "an instance of data type %s, whose name suggests a safety function (%s)"
                                % (n, hit))
            defs.setdefault(n.upper(), "name suggests a safety function (%s)" % hit)
            conf.setdefault(n.upper(), "suspected")
        contains[n.upper()] = set(tag_data.base_type(m.attrib.get("DataType")) for m in descendants(dt, "Member"))
    aois = kid(ctrl, "AddOnInstructionDefinitions")
    raw = kid(ctrl, "L5KComponents")   # an .L5K's add-on instruction definitions, not read (l5k_source.py)
    for a in (list(aois) if aois is not None else []) + [c for c in (list(raw) if raw is not None else [])
                                                           if lname(c) == "ADD_ON_INSTRUCTION_DEFINITION"]:
        n = a.attrib.get("Name") or ""
        contains[n.upper()] = set(tag_data.base_type(x.attrib.get("DataType")) for g in ("Parameter", "LocalTag")
                                  for x in descendants(a, g))
        hit = ctx.name_is_suspected(n) if lname(a) != "AddOnInstructionDefinition" else None
        if hit:
            excluded.setdefault(n.upper(), "an instance of AOI %s, whose name suggests a safety function (%s)" % (n, hit))
            conf.setdefault(n.upper(), "suspected")
    spelled = dict((n.upper(), n) for n in [e.get("name") for e in project["excluded_safety"]] +
                   [dt.attrib.get("Name") for dt in (kids(dts, "DataType") if dts is not None else [])] if n)
    grew = True
    while grew:
        grew = False
        for t, members in contains.items():
            inner = sorted(m for m in members if m in excluded)
            if t not in excluded and inner:
                excluded[t] = "holds data of %s, excluded as safety-related" % inner[0]
                defs[t] = "holds data of %s, excluded as safety-related" % spelled.get(inner[0], inner[0])
                conf[t] = conf.get(inner[0]) or "suspected"
                grew = True
    for rec in project["_tag_data"]:
        why = excluded.get(tag_data.base_type(rec.get("data_type")))
        if why and not rec.get("safety"):
            tag_data.make_safety(rec, why)
    # the definitions of the excluded UDTs are withheld whole (withhold_safety_types): compared by an exact
    # fingerprint of the definition and of each member by its place, never read into the result
    withheld = {}
    for dt in kids(dts, "DataType") if dts is not None else []:
        n = dt.attrib.get("Name") or ""
        if n.upper() in defs:
            ms = kid(dt, "Members")
            withheld[n] = {"reason": defs[n.upper()], "confidence": conf.get(n.upper()) or "suspected",
                           "fingerprint": _exact_fp(dt),
                           "member_names": [m.attrib.get("Name") or "" for m in descendants(dt, "Member")
                                            if m.attrib.get("Hidden") != "true"],
                           "places": [["Member[%d]" % i, _exact_fp(m)]
                                      for i, m in enumerate(kids(ms, "Member") if ms is not None else [], 1)]}
            cover(project, dt, defs[n.upper()])
    project["_withheld_types"] = withheld


def _exact_fp(el):
    """The exact fingerprint of an XML element as the parts walk takes it (tag_data.fingerprint), with the full
    names of its attributes, namespaced ones included, so no change the walk would list is lost."""
    keys = [k for e in el.iter() if isinstance(e.tag, str) for k in e.attrib]
    return safety_fp(tag_data.fingerprint(el) + "\0".join(keys), exact=True)


def parse_l5x(path_, root, ctx, summaries=None, all_safety=None):
    """summaries: tag data elements summarised while streaming a big file (their content is gone), see tag_data.
    all_safety: why every part of the export is safety-related (a possible GuardLogix .L5K), else None."""
    project = _parse_l5x(path_, root, ctx, summaries)
    l5x_safety_types(project, root, ctx)
    covered = project.pop("_covered", {})
    safety_ids = dict((id(el), rec["safety"]) for el, rec in project.pop("_tag_els", []) if rec.get("safety"))
    safety_ids.update(project.pop("_type_els", {}))
    project["_parts"] = l5x_parts.walk(root, covered, safety_ids, summaries, SAFETY_MODULE_RE)
    if all_safety:
        l5x_parts.mark_all_safety(project["_parts"], all_safety)
    return project


def _parse_l5x(path_, root, ctx, summaries=None):
    project = new_project(path_, "rockwell-l5x")
    project["_tag_data"] = []
    project["target"] = compact({"name": root.attrib.get("TargetName"), "type": root.attrib.get("TargetType"),
                                 "software_revision": root.attrib.get("SoftwareRevision")})
    ctrl = kid(root, "Controller")
    if ctrl is None:
        project["warnings"].append("No <Controller> element found.")
        return project
    ptype = ctrl.attrib.get("ProcessorType", "")
    project["controller"] = compact({"name": ctrl.attrib.get("Name"), "processor": ptype,
                                     "revision": "%s.%s" % (ctrl.attrib.get("MajorRev"), ctrl.attrib.get("MinorRev"))
                                     if ctrl.attrib.get("MajorRev") else None,
                                     "description": l5x_description(ctrl)})
    if ptype and SAFETY_MODULE_RE.search(ptype):
        project["controller"]["guardlogix"] = True

    # Tasks -> which programs run in a safety task
    safety_programs = set()
    tasks = kid(ctrl, "Tasks")
    for t in kids(tasks, "Task") if tasks is not None else []:
        progs = [sp.attrib.get("Name") for sp in descendants(t, "ScheduledProgram")]
        cls = t.attrib.get("Class")
        project["tasks"].append(compact({"name": t.attrib.get("Name"), "type": t.attrib.get("Type"),
                                         "rate_ms": t.attrib.get("Rate"), "priority": t.attrib.get("Priority"),
                                         "class": cls, "programs": progs}))
        if cls == "Safety":
            safety_programs.update(progs)

    # Data types
    dts = kid(ctrl, "DataTypes")
    for dt in kids(dts, "DataType") if dts is not None else []:
        members = []
        for m in descendants(dt, "Member"):
            if m.attrib.get("Hidden") == "true":
                continue
            members.append(compact({"name": m.attrib.get("Name"), "data_type": m.attrib.get("DataType"),
                                    "dimension": m.attrib.get("Dimension") if m.attrib.get("Dimension") not in (None, "0") else None,
                                    "description": l5x_description(m)}))
        project["data_types"].append(compact({"name": dt.attrib.get("Name"), "description": l5x_description(dt),
                                              "members": members}))

    # Modules (I/O map)
    mods = kid(ctrl, "Modules")
    for m in kids(mods, "Module") if mods is not None else []:
        addr = None
        for p in descendants(m, "Port"):
            if p.attrib.get("Address"):
                addr = p.attrib.get("Address")
                break
        io_comments = []
        for conn in descendants(m, "Connection"):
            for direction in ("InputTag", "OutputTag"):
                tagel = kid(conn, direction)
                if tagel is None:
                    continue
                for c in descendants(tagel, "Comment"):
                    io_comments.append({"direction": "input" if direction == "InputTag" else "output",
                                        "operand": c.attrib.get("Operand"), "comment": text_of(c)})
        cat = m.attrib.get("CatalogNumber", "")
        entry = compact({"name": m.attrib.get("Name"), "catalog": cat, "parent": m.attrib.get("ParentModule"),
                         "address": addr, "description": l5x_description(m), "io_comments": io_comments,
                         "inhibited": m.attrib.get("Inhibited") == "true" or None})
        if SAFETY_MODULE_RE.search(cat):
            entry["safety"] = "safety I/O module (catalog %s)" % cat
        project["io_modules"].append(entry)
        l5x_module_data(project, m, summaries)

    # AOIs
    aois = kid(ctrl, "AddOnInstructionDefinitions")
    for a in kids(aois, "AddOnInstructionDefinition") if aois is not None else []:
        l5x_aoi(project, a, ctx, summaries)
    for a in list(aois) if aois is not None else []:
        if lname(a) == "EncodedData":
            # a source-protected AOI exported without its source key: the definition itself is encrypted
            project["warnings"].append("AOI %s is source-protected (encoded); its logic and parameters cannot be "
                                       "read." % (a.attrib.get("Name") or "(no name)"))
        elif lname(a) != "AddOnInstructionDefinition":
            # Studio 5000 writes <AddOnInstructionDefinition>; generated files sometimes write another name
            project["warnings"].append("AddOnInstructionDefinitions holds <%s Name=\"%s\">, which is not an "
                                       "AddOnInstructionDefinition: it is not read (its logic and parameters are "
                                       "missing from every result)." % (lname(a), a.attrib.get("Name") or ""))

    # Controller tags
    tags = kid(ctrl, "Tags")
    for t in kids(tags, "Tag") if tags is not None else []:
        project["tags"].append(l5x_tag(t, "controller"))
        l5x_tag_data(project, t, project["tags"][-1], summaries)

    # Programs
    progs = kid(ctrl, "Programs")
    for k, p in enumerate(kids(progs, "Program") if progs is not None else []):
        pname = p.attrib.get("Name")
        reason = None
        if p.attrib.get("Class") == "Safety":
            reason = "safety program (Class=Safety)"
        elif pname in safety_programs:
            reason = "scheduled in a safety task"
        if not (pname or "").strip():
            # Logix requires a program name: a damaged or hand-edited file. Nothing of it is read, and it is said
            label = "Program %d of the controller (it has no Name)" % (k + 1)
            n_rt = len(descendants(p, "Routine"))
            if reason:
                exclude(project, "program", label, reason, "vendor-flagged", size="%d routines" % n_rt, content=p)
                continue
            project["warnings"].append("%s: the export gives it no Name, so its tags and %d routine(s) are not read."
                                       % (label, n_rt))
            mark_not_read(project, label, "the export gives this program no Name, so its tags and %d routine(s) "
                          "are not read or compared" % n_rt)
            continue
        ptags = kid(p, "Tags")
        hit = None if reason else ctx.name_is_suspected(pname)
        for t in kids(ptags, "Tag") if ptags is not None else []:
            tg = l5x_tag(t, "program:" + pname)
            if reason:
                tg["safety"] = "in " + reason
            project["tags"].append(tg)
            rec = l5x_tag_data(project, t, tg, summaries)
            if rec and hit and not rec.get("safety"):
                # the program is excluded as safety-related by its name: its tag data is never read either
                rec.pop("values", None)
                rec.pop("values_format", None)
                rec["safety"] = "in a program excluded as safety-related by its name"
        if reason:
            n_rt = len(descendants(p, "Routine"))
            exclude(project, "program", pname, reason, "vendor-flagged", size="%d routines" % n_rt, content=p, exact=True)
            cover(project, p, reason)
            continue
        if hit:
            n_rt = len(descendants(p, "Routine"))
            exclude(project, "program", pname, "name suggests a safety function (%s)" % hit, "suspected",
                    size="%d routines" % n_rt, content=p, exact=True)
            cover(project, p, "name suggests a safety function")
            continue
        routines = kid(p, "Routines")
        if (p.attrib.get("UseAsFolder") or "").strip().lower() in ("1", "true"):
            # RM014E p.197: the controller "does not execute any routines" of a program used as a folder
            for rt in kids(routines, "Routine") if routines is not None else []:
                mark_not_read(project, "%s/%s" % (pname, rt.attrib.get("Name")), FOLDER_NOT_READ % pname)
            continue
        for rt in kids(routines, "Routine") if routines is not None else []:
            l5x_routine(project, rt, pname, "routine", ctx, None)
        if p.attrib.get("MainRoutineName"):
            for r in project["routines"]:
                if r.get("program") == pname and r.get("name") == p.attrib["MainRoutineName"]:
                    r["main"] = True
    return project




STREAM_BYTES = 5 * 1024 * 1024   # XML files larger than this are streamed, their tag data summarised and dropped

FOLDER_NOT_READ = ("Program %s is used as a folder (UseAsFolder), so the controller does not execute its routines "
                   "(Rockwell 1756-RM014E p.197); this routine is not analysed as live logic.")


L5K_NOTE = ("L5K reader: the format was checked against Rockwell's Import/Export manual (1756-RM014E, November "
            "2026), and on two real exports the model matched the .L5X export of the same project. FBD and SFC "
            "routines, add-on instruction definitions and online edits are read from .L5X only, so the .L5X "
            "export is the fuller path.")


def parse_l5k(path_, text, ctx):
    """Rockwell .L5K: the text is turned into the element tree an .L5X export gives, then read by parse_l5x."""
    try:
        root, notes = l5k_source.to_l5x_tree(text, SAFETY_MODULE_RE)
    except l5k_source.L5KError as e:
        return not_read_project(path_, "rockwell-l5k-unread", "Rockwell .L5K that could not be read (%s), so nothing "
                                "in it was read or analysed." % e)
    project = parse_l5x(path_, root, ctx, all_safety="part of a possible GuardLogix (safety) controller: %s"
                        % notes.get("safety_reason") if notes.get("guardlogix") else None)
    project["format"] = "rockwell-l5k"
    project["target"].pop("type", None)
    for t in project["tags"]:
        if t.get("source") == "l5x":
            t["source"] = "l5k"
    if (project.get("controller") or {}).get("revision", "").endswith(".None"):
        project["controller"]["revision"] = project["controller"]["revision"][:-5]
    if notes.get("ie_ver"):
        project["target"]["ie_ver"] = notes["ie_ver"]
    # task rate: kept as written for every version. RM014E gives microseconds (p.313) but its safety task example
    # is in milliseconds (p.315), so the unit is not certain and it is never converted.
    for el, t in zip(root.iter("Task"), project["tasks"]):
        raw = el.attrib.get("RateL5K")
        if not raw:
            continue
        t.pop("rate_ms", None)
        t["rate_raw"] = raw
        project["warnings"].append("Task %s: Rate := %s is kept as written; its unit is not confirmed for IE_VER %s "
                                   "(Rockwell 1756-RM014E gives microseconds on p.313 but milliseconds in an example on p.315)."
                                   % (t.get("name"), raw, notes.get("ie_ver") or "(none)"))
    project["warnings"].insert(0, L5K_NOTE)
    excluded = set(e.get("name") for e in project["excluded_safety"])
    for prog, item, lang, reason in notes["unread"]:
        if prog and prog in excluded:
            continue
        rid = "%s/%s" % (prog, item) if prog else item
        if lang:
            project["routines"].append({"id": rid, "program": prog, "name": item, "language": lang, "kind": "routine"})
        mark_not_read(project, rid, reason)
    if notes.get("type_note"):
        project["warnings"].append(notes["type_note"])
    if notes.get("guardlogix"):
        # every program of a (possible) safety controller is excluded, standard ones too: the safe side. Their tag
        # data is compared by fingerprint only, like the rest of the controller's.
        for rec in project.get("_tag_data") or []:
            if not rec.get("safety"):
                rec.pop("values", None)
                rec.pop("values_format", None)
                rec["safety"] = "possible GuardLogix (safety) controller"
        for prog in notes["programs"]:
            # the fingerprint of the program's text (whitespace outside strings made one space): it says whether
            # the program changed, never what
            exclude(project, "program", prog, "Possible GuardLogix (safety) controller: %s. Safety logic is never "
                    "analysed, and this reader excludes every program, routine and tag of such a controller, "
                    "standard ones included, rather than rely on each program's Class attribute (1756-RM014E "
                    "p.196). Export it as .L5X for the standard programs." % notes.get("safety_reason"), "suspected",
                    content=notes["program_text"].get(prog), exact=True)
        if notes.get("tag_text"):
            exclude(project, "tags", "Controller tags", "Possible GuardLogix (safety) controller: %s. Its controller "
                    "tags are not read; the fingerprint of their text says whether any of them changed."
                    % notes.get("safety_reason"), "suspected", content="\n".join(notes["tag_text"]), exact=True)
    return project


# --------------------------------------------------------------------------
# Siemens SimaticML (TIA Portal Openness XML)
# --------------------------------------------------------------------------

def ml_text(container, composition):
    """Pick the first non-empty MultilingualText of a composition (Title/Comment)."""
    best = None
    own = kid(container, "ObjectList")
    for mt in kids(own, "MultilingualText") if own is not None else []:
        if mt.attrib.get("CompositionName") != composition:
            continue
        for item in descendants(mt, "MultilingualTextItem"):
            t = text_of(path(item, "AttributeList", "Text"))
            cul = text_of(path(item, "AttributeList", "Culture")) or ""
            if t:
                if cul.startswith("en"):
                    return t
                best = best or t
        if best:
            return best
    return best


def member_comment(m):
    c = kid(m, "Comment")
    if c is None:
        return None
    best = None
    for t in descendants(c, "MultiLanguageText"):
        if t.text and t.text.strip():
            if (t.attrib.get("Lang") or "").startswith("en"):
                return t.text.strip()
            best = best or t.text.strip()
    return best


def sml_members(container, prefix=""):
    out = []
    for m in kids(container, "Member"):
        name = prefix + m.attrib.get("Name", "")
        out.append(compact({"name": name, "data_type": (m.attrib.get("Datatype") or "").replace('"', ""),
                            "retain": m.attrib.get("Remanence") if m.attrib.get("Remanence") not in (None, "NonRetain") else None,
                            "description": member_comment(m)}))
        if prefix.count(".") < 3:
            out.extend(sml_members(m, name + "."))
            for sec in kids(m, "Sections"):
                for s in kids(sec, "Section"):
                    out.extend(sml_members(s, name + "."))
    return out


SML_AREAS = {"Input": "I", "Output": "Q", "Memory": "M", "PeripheryInput": "PI", "PeripheryOutput": "PQ",
             "Local": "L", "DB": "DB", "DI": "DI"}
SML_SIZES = {"Bool": "X", "Byte": "B", "Char": "B", "SInt": "B", "USInt": "B", "Word": "W", "Int": "W", "UInt": "W",
             "WChar": "W", "S5Time": "W", "Date": "W", "DWord": "D", "DInt": "D", "UDInt": "D", "Real": "D",
             "Time": "D", "Time_Of_Day": "D", "LWord": "L", "LInt": "L", "ULInt": "L", "LReal": "L"}


def sml_raw(el):
    """A compact, stable fingerprint of an element the reader cannot render, so a change to it still shows."""
    body = "".join("<%s %s>%s" % (lname(d), sorted((k, v) for k, v in d.attrib.items() if k != "UId"), (d.text or "").strip())
                   for d in el.iter())
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:8]


def sml_address(ad, problems):
    """%I0.1, %QW64, %MD10, %DB1.DBX0.0 from <Address Area Type BitOffset BlockNumber>."""
    if ad is None:
        problems.append("an absolute address with no <Address> element")
        return None
    a = ad.attrib
    area, typ, bits, block = a.get("Area"), a.get("Type"), gm.to_int(a.get("BitOffset")), a.get("BlockNumber")
    letter, size = SML_AREAS.get(area), SML_SIZES.get(typ)
    raw = "%%?(%s)" % ", ".join("%s=%s" % (k, v) for k, v in sorted(a.items()) if k != "Informative")
    if area in ("Timer", "Counter") and gm.to_int(block) is not None:
        return "%%%s%s" % ("T" if area == "Timer" else "C", block)
    if letter is None or size is None or bits is None or bits < 0:
        problems.append("the absolute address %s (area or type not read)" % raw)
        return raw
    byte, bit = divmod(bits, 8)
    if size != "X" and bit:
        problems.append("the absolute address %s (a %s that does not start on a byte)" % (raw, typ))
        return raw
    where = "%d.%d" % (byte, bit) if size == "X" else "%d" % byte
    if letter in ("DB", "DI"):
        if gm.to_int(block) is None and letter == "DB":
            problems.append("the absolute address %s (no data block number)" % raw)
            return raw
        return "%%%s%s.%s%s%s" % (letter, block or "", letter, size, where)
    return "%%%s%s%s" % (letter, "" if size == "X" else size, where)


def sml_access(el, problems=None):
    """Render an <Access> element as SCL text. Anything it cannot render exactly is added to problems
    (when given) and shown as ?<scope>#<fingerprint>, so it never collapses to the same text as another."""
    probs = problems if problems is not None else []
    scope = el.attrib.get("Scope", "")

    def unread(why):
        probs.append(why)
        return "?%s#%s" % (scope or "Access", sml_raw(el))
    if scope in ("LiteralConstant", "TypedConstant"):
        con = kid(el, "Constant")
        cv = kid(con, "ConstantValue") if con is not None else None
        if cv is None or not (cv.text or "").strip():
            return unread("a %s with no value" % scope)
        return cv.text.strip()
    if scope in ("LocalConstant", "GlobalConstant"):
        con = kid(el, "Constant")
        name = con.attrib.get("Name") if con is not None else None
        if not name:
            return unread("a %s with no name" % scope)
        return ("#%s" if scope == "LocalConstant" else '"%s"') % name
    if scope == "Address":
        return sml_address(kid(el, "Address"), probs) or unread("an absolute address with no <Address>")
    if scope == "Call":
        body = [x for x in list(el) if isinstance(x.tag, str)]
        return sml_call(body[0] if body else None, probs)
    if scope not in ("GlobalVariable", "LocalVariable"):
        return unread("an operand of scope %r" % scope[:30])
    sym = kid(el, "Symbol")
    if sym is None:
        return unread("a %s with no <Symbol>" % scope)
    parts = []
    prev_component = False
    first = True
    for c in list(sym):
        n = lname(c)
        if n == "Component":
            a = c.attrib
            name = a.get("Name", "")
            if not name:
                return unread("a %s component with no name" % scope)
            if first and scope == "GlobalVariable":
                name = '"%s"' % name
            if prev_component:
                parts.append(".")
            idx = [sml_access(x, probs) for x in kids(c, "Access")]
            mod = a.get("AccessModifier")
            if mod not in (None, "None", "Array", "Reference"):
                probs.append("a component access modifier %r" % mod[:30])
            if mod == "Array" and not idx:
                probs.append("an array access with no index on %s" % name)
            parts.append(name + ("[%s]" % ", ".join(idx) if idx else "") + ("^" if mod == "Reference" else ""))
            sl = a.get("SliceAccessModifier")
            if sl:
                m = re.match(r"^([xbwdXBWD])(\d+)$", sl)
                if m:
                    parts.append(".%%%s%s" % (m.group(1).upper(), m.group(2)))
                else:
                    parts.append(".%%?%s" % sl[:20])
                    probs.append("a slice access %r" % sl[:20])
            other = set(a) - {"Name", "AccessModifier", "SliceAccessModifier", "UId"}
            if other:
                probs.append("component %s has attributes %s, which are not read" % (name, ", ".join(sorted(other))))
            prev_component = True
            first = False
        elif n == "Token":
            parts.append(c.attrib.get("Text", ""))
            prev_component = False
        elif n == "Address":
            continue  # the informative absolute address of a symbol; the symbol is what the code names
        else:
            parts.append("<not read: %s>" % n)  # the network reader lists it as a gap
    s = "".join(parts)
    if not s:
        return unread("a %s with an empty <Symbol>" % scope)
    if scope == "LocalVariable":
        s = "#" + s
    return s


# Parameter names that are outputs of Siemens instructions when the export gives no Section (STL <Instruction>
# calls): the return value and the IEC timer/counter outputs. Any other name without a Section is shown with :=.
SML_OUTPUT_PARAMS = {"RET_VAL", "OUT", "Q", "ET", "CV", "QU", "QD", "ENO"}


def sml_call(el, probs=None):
    """Render an <Access Scope="Call"> body (<CallInfo> or <Instruction>) as call text with every parameter.

    Real TIA exports hold an SCL call as <Instruction> (instructions, and FB instances whose name is the
    preceding operand) or <CallInfo Name> (blocks), each with tokens and <Parameter Name> elements that hold the
    argument, and no Section (so an InOut argument cannot be told from an input). STL calls hold
    <Parameter Name Section> with one operand and no tokens. Anything else is added to probs."""
    probs = probs if probs is not None else []
    if el is None:
        probs.append("a call with no <CallInfo> or <Instruction>")
        return "?()"
    kind = lname(el)
    if kind not in ("CallInfo", "Instruction"):
        probs.append("a call written as <%s>" % kind)
        return "?%s#%s()" % (kind, sml_raw(el))
    name = el.attrib.get("Name")
    inst = kid(el, "Instance")
    head = ""
    if inst is not None:
        comps = [c.attrib.get("Name") for c in inst.iter() if lname(c) == "Component"]
        local = inst.attrib.get("Scope") == "LocalVariable"
        head = ("#" if local else "") + ".".join(
            ('"%s"' % c if i == 0 and not local else c) for i, c in enumerate(comps))
    elif name:
        head = '"%s"' % name if kind == "CallInfo" else name
    tmpl = ["%s=%s" % (x.attrib.get("Name"), text_of(x)) for x in kids(el, "TemplateValue")]
    if tmpl:
        head += " (*%s*)" % ", ".join(tmpl)
    params = kids(el, "Parameter")
    has_tokens = any(lname(c) in ("Token", "Blank", "NewLine") for c in list(el))
    if has_tokens:
        body = []
        for c in list(el):
            n = lname(c)
            if n in ("Instance", "TemplateValue"):
                continue
            if n == "Parameter":
                arg = sml_tokens_render(list(c), probs)
                body.append(c.attrib.get("Name", "?") + arg)
            else:
                body.append(sml_tokens_render([c], probs))
        return head + "".join(body)
    args = []
    for prm in params:
        pname = prm.attrib.get("Name", "?")
        sec = (prm.attrib.get("Section") or "").lower()
        vals = [sml_access(a, probs) for a in kids(prm, "Access")]
        other = [lname(c) for c in list(prm) if lname(c) not in ("Access", "StringAttribute")]
        if other:
            probs.append("parameter %s holds %s" % (pname, ", ".join("<%s>" % o for o in other)))
        if not vals:
            continue
        val = vals[0]
        out = sec in ("output", "return") or (not sec and pname.upper() in SML_OUTPUT_PARAMS)
        args.append("%s %s %s" % (pname, "=>" if out else ":=", val))
    other = [lname(c) for c in list(el) if lname(c) not in ("Instance", "TemplateValue", "Parameter")]
    if other:
        probs.append("a call holds %s" % ", ".join("<%s>" % o for o in other))
    return "%s(%s)" % (head, ", ".join(args))


def sml_tokens_render(items, probs):
    """SCL text of tokens, blanks, line breaks, comments and operands (as in <StructuredText>)."""
    out = []
    for c in items:
        n = lname(c)
        if not isinstance(c.tag, str):
            continue
        if n == "Token":
            out.append(c.attrib.get("Text", ""))
        elif n == "Blank":
            out.append(" " * max(0, min(gm.to_int(c.attrib.get("Num", "1"), 1), 200)))
        elif n == "NewLine":
            out.append("\n" * max(0, min(gm.to_int(c.attrib.get("Num", "1"), 1), 50)))
        elif n == "LineComment":
            out.append("//" + (text_of(c) or ""))
        elif n == "Comment":
            out.append("(*" + (text_of(c) or "") + "*)")
        elif n == "Access" and c.attrib.get("Scope") == "Call":
            body = [x for x in list(c) if isinstance(x.tag, str)]
            out.append(sml_call(body[0] if body else None, probs))
        elif n == "Access":
            out.append(sml_access(c, probs))
        elif n == "Text":
            out.append(c.text or "")
        else:
            probs.append("<%s>" % n)
            out.append("<not read: %s>" % n)
    return "".join(out)


def sml_structured_text(st, warnings, where):
    probs = []
    text = sml_tokens_render(list(st), probs)
    if probs:
        warnings.append("%s: SCL elements not read exactly: %s (export as .scl source for exact text)." % (
            where, ", ".join(sorted(set(probs)))))
    return text.replace("\r\n", "\n").replace("\r", "\n")


def sml_tokens_text(el, problems=None):
    """Text of a GRAPH action (tokens, blanks and operands), without nested networks. An element it does not
    know is shown as <not read: name> and added to problems (when given); its contents are not joined in."""
    probs = problems if problems is not None else []
    out = []
    for c in list(el):
        n = lname(c)
        if not isinstance(c.tag, str):
            continue
        if n == "Token":
            out.append(c.attrib.get("Text", ""))
        elif n == "Blank":
            out.append(" " * max(0, min(gm.to_int(c.attrib.get("Num", "1"), 1), 80)))
        elif n == "NewLine":
            out.append(" ")
        elif n == "Access":
            out.append(sml_access(c, probs))
        elif n in ("FlgNet", "Comment", "Title", "Qualifier", "LineComment"):
            continue
        else:
            out.append(" <not read: %s> " % n)
            probs.append("<%s>" % n)
    return re.sub(r"[ \t]+", " ", "".join(out)).strip()


# STL in SimaticML: each <StlStatement> holds <StlToken Text> (the instruction, by name: "Assign" is "=",
# "Rise"/"Fall" are FP/FN) and its operand as <Access>. EMPTY_LINE and COMMENT mark a blank or comment-only
# line. The instruction groups follow the STEP 7 STL instruction set (as in stl_source.py of the STL source
# reader); an instruction outside them gets access "unknown".
STL_TOKEN_NAMES = {"ASSIGN": "=", "RISE": "FP", "FALL": "FN"}
STL_MARKERS = {"EMPTY_LINE", "COMMENT"}
STL_READ = {"A", "AN", "O", "ON", "X", "XN", "U", "UN", "L", "LC", "LAR1", "LAR2"}
STL_WRITE = {"=", "S", "R", "T", "TAR1", "TAR2", "FR", "SP", "SE", "SD", "SS", "SF", "SI", "SV", "SA",
             "CU", "CD", "ZV", "ZR"}
STL_EDGE = {"FP", "FN"}


# STL operands that are constants, not tags: numbers (with exponent), TRUE/FALSE, 16#.., W#16#.., T#.., 'text'
STL_LITERAL_RE = re.compile(r"^(?:[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|(?i:true|false)|\d+#\S*|[A-Za-z_]+#\S*|'.*')$", re.S)


def sml_stl(sl, problems=None):
    """STL network text and its operand references. Returns (text, refs)."""
    probs = problems if problems is not None else []
    lines, refs = [], []

    def ref(tag, access, instr):
        if tag and not tag.startswith("?") and not STL_LITERAL_RE.match(tag):
            refs.append({"tag": tag, "access": access, "instr": instr})
    for stmt in descendants(sl, "StlStatement"):
        toks = []
        op = None
        for c in list(stmt):
            n = lname(c)
            if not isinstance(c.tag, str):
                continue
            if n == "StlToken":
                raw = c.attrib.get("Text", "")
                if raw.upper() in STL_MARKERS:
                    continue
                op = STL_TOKEN_NAMES.get(raw.upper(), raw)
                toks.append(op)
            elif n == "Access" and c.attrib.get("Scope") == "Call":
                body = [x for x in list(c) if isinstance(x.tag, str)]
                el = body[0] if body else None
                toks.append(sml_call(el, probs))
                for prm in kids(el, "Parameter") if el is not None else []:
                    sec = (prm.attrib.get("Section") or "").lower()
                    pname = prm.attrib.get("Name", "")
                    for a in kids(prm, "Access"):
                        tag = sml_access(a)
                        if sec == "inout":
                            ref(tag, "read", "CALL"), ref(tag, "write", "CALL")
                        elif sec in ("output", "return") or (not sec and pname.upper() in SML_OUTPUT_PARAMS):
                            ref(tag, "write", "CALL")
                        else:
                            ref(tag, "read", "CALL")
            elif n == "Access":
                tag = sml_access(c, probs)
                toks.append(tag)
                o = (op or "").upper()
                if o in STL_READ:
                    ref(tag, "read", op)
                elif o in STL_WRITE:
                    ref(tag, "write", op)
                elif o in STL_EDGE:
                    ref(tag, "read", op), ref(tag, "write", op)
                else:
                    ref(tag, "unknown", op)
            elif n == "LineComment":
                toks.append("//" + (text_of(c) or ""))
            else:
                probs.append("<%s>" % n)
                toks.append("<not read: %s>" % n)
        lines.append(" ".join(x for x in toks if x))
    return "\n".join(lines), refs


SML_ARRAY_RE = re.compile(r"^\s*array\s*\[", re.I)
# where a SimaticML interface holds its start values, by kind of block or type (the scope of their record)
SML_START_SCOPES = {"SW.Blocks.GlobalDB": "data block", "SW.Blocks.InstanceDB": "instance data block",
                    "SW.Blocks.ArrayDB": "array data block", "SW.Blocks.FB": "function block",
                    "SW.Blocks.FC": "function", "SW.Blocks.OB": "organization block",
                    "SW.Types.PlcStruct": "PLC data type"}


def sml_start_values(iface, summaries=None):
    """Every <StartValue> under a SimaticML <Interface>, at any depth: [(path, value, types)]. path is the member
    path as SCL writes it (.Conveyor.Speed, .Steps[2], .Stations[1].Enabled); value is the text as written, with
    the element's attributes (ConstantName, Informative ...) and any child elements it holds, so a change to any of
    them is a change of the value; types are the data types named along the path (for safety withholding).

    sml_members stops listing members four levels down; this walk does not stop, so a start value deep in a
    structure is still compared. An element the walk does not know (other than a comment) is kept in the path as
    <Name>, so two start values never merge into one."""
    out = []

    def place(chain):
        parts = []
        for i, (k, text, dt) in enumerate(chain):
            if k == "m":
                parts.append([".%s" % text, ""])
            elif k == "x":
                parts.append([".<%s>" % text, ""])
            else:
                arrays = [j for j in range(i) if chain[j][0] == "m" and SML_ARRAY_RE.match(chain[j][2] or "")]
                if len(arrays) == 1:
                    # TIA writes the index of an array of structures at each leaf member: Stations[1].Enabled
                    parts[arrays[0]][1] += "[%s]" % text
                elif not arrays and parts:
                    parts[-1][1] += "[%s]" % text
                else:
                    # no member to put it on, or arrays nested in arrays: the index path as written, not placed
                    parts.append([" (element path %s)" % text, ""])
        return "".join(a + b for a, b in parts)

    def value(el):
        sm = (summaries or {}).get(el)
        text = sm.get("text") if sm else el.text
        kids = sm.get("kids") if sm else [lname(c) for c in el if isinstance(c.tag, str)]
        v = text if text is not None else ""
        extra = ["%s=%s" % (k.split("}", 1)[-1], el.attrib[k]) for k in sorted(el.attrib)]
        if kids:
            fp = sm["fp"] if sm else tag_data.fingerprint(el)
            extra.append("holds %s, not read (fingerprint %s)" % (", ".join("<%s>" % n for n in kids), fp))
        return v + (" [%s]" % "; ".join(extra) if extra else "")

    def walk(el, chain):
        for c in el:
            if not isinstance(c.tag, str):
                continue
            n = lname(c)
            if n == "StartValue":
                types = set(t.upper() for _k, _t, dt in chain if dt for t in type_names(dt.replace('"', "")))
                out.append((place(chain), value(c), types))
            elif n == "Member":
                walk(c, chain + [("m", c.attrib.get("Name", ""), c.attrib.get("Datatype", ""))])
            elif n == "Subelement":
                walk(c, chain + [("i", c.attrib.get("Path", ""), None)])
            elif n in ("Sections", "Section"):
                walk(c, chain)   # a structured member's own sections (a UDT member) belong to that member
            elif n not in ("Comment", "AttributeList"):
                walk(c, chain + [("x", n, None)])
    walk(iface, [])
    return out


def sml_start_record(name, scope, iface, summaries, ctx):
    """The tag data record (tag_data.py) of the start values one SimaticML block or PLC data type holds. A block or
    type with none still gets one, so start values that appear or go are seen. A start value under a member whose
    data type has a name suggesting a safety function is kept in a separate safety-rated record (fingerprint only);
    withhold_across moves the start values of types withheld later the same way (start_value_safety)."""
    vals = sml_start_values(iface, summaries) if iface is not None else []
    plain, held = [], []
    for path, v, types in vals:
        hit = ctx.name_is_suspected(*sorted(types)) if types else None
        (held if hit else plain).append((path, v, types, hit))
    recs = [_start_rec(name, scope, plain)]
    if held:
        recs.append(_start_rec(name, scope, held, "a member's data type has a name suggesting a safety function "
                                                  "(%s)" % held[0][3]))
    return recs


def _start_rec(name, scope, vals, safety=None):
    values, types = {}, {}
    for path, v, ts, *_ in vals:
        key, n = path, 1
        while key in values:   # the same place twice: each is compared, none hides the other
            n += 1
            key = "%s #%d" % (path, n)
        values[key] = (v, None, None, None, None)
        types[key] = ts
    fp = tag_data.fingerprint_text("\0".join("%s\1%s" % (k, values[k][0]) for k in values))
    rec = {"name": name, "scope": scope if not safety else scope + " (safety-rated part)", "where": "start values",
           "data_type": None, "formats": {"StartValue": fp}, "start_values": True}
    if safety:
        rec["safety"] = safety
    else:
        rec["values"], rec["values_format"], rec["_path_types"] = values, "StartValue", types
    return rec


def start_value_safety(projects):
    """The end of withholding for SimaticML start values (sml_start_record): the start values of a PLC data type
    withheld as safety-related, and those under a member whose type is withheld or excluded in any file of the run,
    are kept by fingerprint only, in a safety-rated record of their own."""
    held = set()
    for pr in projects:
        held |= set((d.get("name") or "").upper() for d in pr.get("data_types") or [] if d.get("safety"))
        held |= set((e.get("name") or "").split("/")[-1].upper() for e in pr.get("excluded_safety") or [])
    held.discard("")
    for pr in projects:
        recs = pr.get("_tag_data")
        if not recs:
            continue
        out = []
        for rec in recs:
            types = rec.pop("_path_types", None)
            if types is None:
                out.append(rec)
                continue
            if rec["scope"] == "PLC data type" and rec["name"].upper() in held:
                tag_data.make_safety(rec, "the start values of a data type withheld as safety-related")
                out.append(rec)
                continue
            moved = [k for k, ts in types.items() if ts & held]
            if not moved:
                out.append(rec)
                continue
            keep = [(k, v[0], types[k]) for k, v in rec["values"].items() if k not in moved]
            gone = [(k, rec["values"][k][0], types[k]) for k in moved]
            reason = "under a member whose data type (%s) is withheld or excluded as safety-related" % sorted(
                set(t for k in moved for t in types[k] & held))[0]
            main = _start_rec(rec["name"], rec["scope"], keep)
            main.pop("_path_types", None)
            out += [main, _start_rec(rec["name"], rec["scope"], gone, reason)]
        pr["_tag_data"] = out


def parse_simaticml(path_, root, ctx, summaries=None):
    """summaries: elements summarised while streaming a big file (their content is gone), see tag_data.on_drop."""
    project = new_project(path_, "siemens-simaticml")
    project["_tag_data"] = []   # start values (sml_start_record), compared under Tag data
    eng = kid(root, "Engineering")
    project["target"] = compact({"tia_version": eng.attrib.get("version") if eng is not None else None})
    for blk in list(root):
        kind = lname(blk)
        if not kind.startswith("SW."):
            continue
        al = kid(blk, "AttributeList")
        name = text_of(kid(al, "Name")) if al is not None else None
        lang = text_of(kid(al, "ProgrammingLanguage")) if al is not None else None
        number = text_of(kid(al, "Number")) if al is not None else None

        if kind == "SW.Tags.PlcTagTable":
            if ctx.facts:
                project.setdefault("_rest", {})["tag table", name] = export_facts.digest(blk)
            for t in descendants(blk, "SW.Tags.PlcTag"):
                tal = kid(t, "AttributeList")
                project["tags"].append(compact({
                    "name": text_of(kid(tal, "Name")), "scope": "tag table:" + (name or ""),
                    "data_type": text_of(kid(tal, "DataTypeName")), "address": text_of(kid(tal, "LogicalAddress")),
                    "description": ml_text(t, "Comment"), "source": "plc tag table"}))
            for t in descendants(blk, "SW.Tags.PlcUserConstant"):
                tal = kid(t, "AttributeList")
                # its value is compared (diff_exports tag_view): a start value written with ConstantName takes it
                project["tags"].append(compact({"name": text_of(kid(tal, "Name")), "scope": "constant",
                                                "data_type": text_of(kid(tal, "DataTypeName")), "constant": True,
                                                "value": text_of(kid(tal, "Value"))}))
            continue

        iface = path(al, "Interface") if al is not None else None
        sections = []
        if iface is not None:
            for s in descendants(iface, "Section"):
                if lname(s) == "Section" and s.attrib.get("Name"):
                    sections.append((s.attrib["Name"], sml_members(s)))

        if kind == "SW.Types.PlcStruct":
            project["_tag_data"] += sml_start_record(name or "", SML_START_SCOPES[kind], iface, summaries, ctx)
            members = [m for _, ms in sections for m in ms]
            e = compact({"name": name, "description": ml_text(blk, "Comment"), "members": members})
            if ctx.facts:
                project.setdefault("_rest", {})["data type", name] = export_facts.digest(blk)
            e["_source"] = blk   # withhold_safety_types: the whole element, and the types it names
            e["_refs"] = sorted(set(n for m in members for n in type_names(m.get("data_type"))))
            project["data_types"].append(e)
            continue

        fail = (lang or "").upper().startswith("F_")
        if fail:
            exclude(project, "block", name, "F-block (fail-safe, language %s)" % lang, "vendor-flagged", content=blk)
            continue
        hit = ctx.name_is_suspected(name)
        if hit:
            exclude(project, "block", name, "name suggests a safety function (%s)" % hit, "suspected", content=blk)
            continue

        if kind.startswith("SW.Blocks.") and al is not None:
            ev = []
            for attr in ("HeaderAuthor", "HeaderFamily"):
                v = text_of(kid(al, attr))
                if v:
                    ev.append("%s=%s" % (attr, v))
            if name and LIBRARY_NAME_RE.match(name):
                ev.append("name matches a vendor library prefix")
            if (text_of(kid(al, "IsKnowHowProtected")) or "").lower() == "true":
                ev.append("know-how protected (usually supplied by a vendor or OEM)")
            flag_third_party(project, "block", name, ev)
            if kind in SML_START_SCOPES:
                project["_tag_data"] += sml_start_record(name or "", SML_START_SCOPES[kind], iface, summaries, ctx)
            elif iface is not None and any(lname(d) == "StartValue" for d in iface.iter() if isinstance(d.tag, str)):
                mark_not_read(project, "%s start values" % name,
                              "%s holds start values in a kind of block (%s) whose start values Rungstone does not "
                              "compare, so a change to one is not shown." % (name, kind))

        facts = export_facts.simaticml_block(blk, ml_text(blk, "Title"), ml_text(blk, "Comment")) if ctx.facts else None
        if kind in ("SW.Blocks.GlobalDB", "SW.Blocks.InstanceDB", "SW.Blocks.ArrayDB"):
            inst_of = text_of(kid(al, "InstanceOfName")) if al is not None else None
            for _, ms in sections:
                for m in ms:
                    t = dict(m)
                    t["name"] = '"%s".%s' % (name, m["name"])
                    t["scope"] = "db:" + name
                    project["tags"].append(t)
            project["routines"].append(compact({"id": name, "program": None, "name": name, "kind": kind.split(".")[-1],
                                                "number": number, "instance_of": inst_of, "_facts": facts,
                                                "description": ml_text(blk, "Comment"), "networks": []}))
            continue

        entry = {"id": name, "program": None, "name": name, "kind": kind.split(".")[-1], "number": number, "_facts": facts,
                 "language": lang, "title": ml_text(blk, "Title"), "description": ml_text(blk, "Comment"),
                 "interface": [{"section": s, "members": ms} for s, ms in sections if ms]}
        nets = []
        graph_nets = []
        for i, cu in enumerate(descendants(blk, "SW.Blocks.CompileUnit")):
            cal = kid(cu, "AttributeList")
            src = path(cal, "NetworkSource") if cal is not None else None
            clang = text_of(kid(cal, "ProgrammingLanguage")) if cal is not None else None
            net = {"number": i + 1, "language": clang, "title": ml_text(cu, "Title"), "comment": ml_text(cu, "Comment")}
            if src is not None and len(src):
                body = list(src)[0]
                bn = lname(body)
                where = "%s network %d" % (name, i + 1)
                if bn == "StructuredText":
                    net["text"] = sml_structured_text(body, project["warnings"], where)
                elif bn == "FlgNet":
                    g = gm.flgnet_graph(body, i + 1, clang or lang, sml_access, title=net.get("title"), comment=net.get("comment"))
                    graph_nets.append(g)
                    net["graph"] = g
                elif bn == "Graph":
                    gs = gm.sml_graph_networks(body, i + 1, sml_access, sml_tokens_text)
                    graph_nets.extend(gs)
                    net["graph"] = gs[0]
                    net["extra_graphs"] = gs[1:]
                elif bn == "StatementList":
                    probs = []
                    net["text"], net["refs"] = sml_stl(body, probs)
                    if probs:
                        project["warnings"].append("%s: STL elements not read exactly: %s." % (
                            where, ", ".join(sorted(set(probs)))))
                else:
                    project["warnings"].append("%s: network source %s not decoded." % (where, bn))
                    mark_not_read(project, "%s network %s" % (name, net.get("number")),
                                  "network source %s is not decoded, so this network was not read." % bn)
            nets.append(net)
        # graph networks: exact text and references now that every network of the block is known. A GRAPH
        # chart is followed by its condition / operation networks, numbered <chart>.<k>
        final = []
        for net in nets:
            g = net.pop("graph", None)
            extra = net.pop("extra_graphs", [])
            group = [net]
            if g is not None:
                net["text"], net["refs"] = gm.describe(graph_nets, g)
                net["graph"] = g
                for x in extra:
                    sub_entry = {"number": x["number"], "language": x.get("language"), "title": x.get("title"),
                                 "graph": x}
                    sub_entry["text"], sub_entry["refs"] = gm.describe(graph_nets, x)
                    group.append(sub_entry)
            for e in group:
                for gp in (e.get("graph") or {}).get("gaps", []):
                    project["warnings"].append("%s network %s: %s" % (name, e["number"], gp))
                m = SIEMENS_SAFETY_RE.search(e.get("text") or "")
                if m:
                    exclude(project, "network", "%s network %s" % (name, e["number"]), "calls safety instruction %s" % m.group(1),
                            "vendor-flagged", content=e.get("text"))
                    e = {"number": e["number"], "text": "[withheld: safety instruction %s]" % m.group(1), "withheld": True}
                final.append(compact(e))
        entry["networks"] = final
        if facts and any(e.get("withheld") for e in final):
            facts["uses"] = {}   # nothing of a withheld network is shown
        project["routines"].append(compact(entry))
    return project


# --------------------------------------------------------------------------
# IEC / SCL textual declarations and bodies (SCL source, ST source, TwinCAT)
# --------------------------------------------------------------------------

# [ \t]* rather than \s*: \s* would let each line start of a long blank (comment-blanked) region scan to its end,
# so the search would cost the square of the region; a header is always on a line of its own text.
BLOCK_START_RE = re.compile(
    r'^[ \t]*(FUNCTION_BLOCK|FUNCTION|ORGANIZATION_BLOCK|DATA_BLOCK|TYPE|PROGRAM|INTERFACE|METHOD|ACTION|PROPERTY)\s+'
    r'(?:(?:ABSTRACT|FINAL|PUBLIC|PRIVATE|PROTECTED|INTERNAL)\s+)*'
    r'("[^"]+"|[A-Za-z_][\w.]*)', re.I | re.M)
VAR_START_RE = re.compile(r"^\s*(VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR_TEMP|VAR_GLOBAL|VAR_EXTERNAL|VAR_STAT|VAR_INST|VAR)\b(.*)$", re.I)
DECL_RE = re.compile(
    r'^\s*("[^"]+"|[A-Za-z_]\w*)\s*(\{[^}]*\})?\s*(?:AT\s+(%[A-Z]+(?:[\d.]+|\*)))?\s*:\s*([^;:=]+?)\s*(?::=\s*[^;]*)?;\s*(?://\s*(.*)|\(\*\s*(.*?)\s*\*\)|/\*\s*(.*?)\s*\*/)?\s*$',
    re.I)


PRAGMA_RE = re.compile(r"\{[^{}\n]*\}")
HEADER_OOP_RE = re.compile(r"\bEXTENDS\s+([\w.]+(?:\s*,\s*[\w.]+)*)|\bIMPLEMENTS\s+([\w.]+(?:\s*,\s*[\w.]+)*)", re.I)


def decl_meta(text):
    """Header facts from a declaration: EXTENDS / IMPLEMENTS and {pragmas}.

    Only names and pragma text are kept (no initial values). Used by the lock-in report:
    inheritance, interfaces and attribute pragmas are what tie code to CODESYS-style runtimes.
    """
    out = {}
    if not text:
        return out
    up = text.upper()
    decl_part = text[:up.rfind("END_VAR")] if "END_VAR" in up else text
    m = BLOCK_START_RE.search(text)
    if m:
        line_end = text.find("\n", m.start())
        header = text[m.start():line_end if line_end >= 0 else len(text)].strip()
        out["header"] = strip_end_comment(header)
        for em in HEADER_OOP_RE.finditer(out["header"]):
            if em.group(1):
                out["extends"] = [x.strip() for x in em.group(1).split(",")]
            if em.group(2):
                out["implements"] = [x.strip() for x in em.group(2).split(",")]
    pr = [p for p in PRAGMA_RE.findall(decl_part) if not p.startswith("{*")]
    if pr:
        out["pragmas"] = sorted(set(pr))
    return out


def type_kind(text):
    """struct / union / enum / alias for a TYPE ... END_TYPE declaration."""
    body = mask_code(text, names=True)
    if re.search(r"\bUNION\b", body, re.I):
        return "union"
    if re.search(r"\bSTRUCT\b", body, re.I):
        return "struct"
    if re.search(r":\s*\(", body):
        return "enum"
    return "alias"


def enum_values(text):
    """[name, value or None] for each value of an enum TYPE (TYPE E : (a := 0, b := SHL(1, 2)) INT; END_TYPE),
    in order. Values may hold parentheses; only commas outside them separate values."""
    body = strip_comments(text)
    m = re.search(r":\s*\(", body)
    if not m:
        return []
    parts, cur, depth = [], [], 0
    for ch in body[m.end():]:
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    parts.append("".join(cur))
    out = []
    for part in parts:
        name, _, value = part.strip().partition(":=")
        if name.strip():
            out.append([name.strip(), " ".join(value.split()) or None])
    return out


def strip_end_comment(header):
    """One line, with no white space at its ends, without the comment that ends it."""
    if header.endswith("*)"):
        m = re.search(r"//.*|\(\*.*\*\)$", header)
    else:
        m = re.search(r"//.*", header)
    return header[:m.start()].rstrip() if m else header


VAR_SECTION_RE = linear_re.SpanRegex("<<section>>", re.I | re.M, section=linear_re.Span(
    r"^[^\S\n]*VAR\w*\b", r"[\s\S]*?^[^\S\n]*END_VAR\b"))
VAR_GLOBAL_SECTION_RE = linear_re.SpanRegex("<<section>>", re.I | re.M, section=linear_re.Span(
    r"^[^\S\n]*VAR_GLOBAL\b", r"[\s\S]*?^[^\S\n]*END_VAR\b"))


# One scanner for IEC / SCL declaration text. At each point the earliest of a (* comment *), a // comment, a
# {pragma}, a 'string' or a "quoted name" (SCL names, IEC WSTRING) wins, so // or (* inside a quoted name or a
# string is not a comment, and a quote inside a comment opens nothing.
LINE_SPANS = {"single": linear_re.Span("'", r"(?:[^'$\n]|\$[^\n])*'", body=r"(?:[^'$\n]|\$[^\n])*"),
              "double": linear_re.Span('"', r'(?:[^"$\n]|\$[^\n])*"', body=r'(?:[^"$\n]|\$[^\n])*')}
CODE_TOKEN_RE = linear_re.SpanRegex(r"(?P<comment><<paren>>|<<slash>>|//[^\n]*)|(?P<pragma>\{[^{}]*\})"
                                    r"|(?P<string><<single>>)|(?P<name><<double>>)", paren=linear_re.PAREN_COMMENT,
                                    slash=linear_re.SLASH_COMMENT, **LINE_SPANS)


def _blank(s):
    return re.sub(r"[^\n]", " ", s)


def mask_code(text, names=False):
    """The text with comments, pragmas and 'strings' overwritten by spaces (same length, so offsets stay).
    "Quoted names" stay as they are, or with names=True keep only their quotes."""
    def one(m):
        if m.lastgroup == "name":
            return '"' + _blank(m.group(0)[1:-1]) + '"' if names else m.group(0)
        if m.lastgroup == "string":
            return "'" + _blank(m.group(0)[1:-1]) + "'"
        return _blank(m.group(0))
    return CODE_TOKEN_RE.sub(one, text)


def strip_comments(text, end=None, pragmas=True):
    """The text without its comments (and pragmas), each replaced by one space; strings and quoted names stay.
    With end, only comments that start before that offset go (a comment after a declaration's ; is its description)."""
    def one(m):
        if m.lastgroup in ("string", "name") or (m.lastgroup == "pragma" and not pragmas) \
                or (end is not None and m.start() >= end):
            return m.group(0)
        return " "
    return CODE_TOKEN_RE.sub(one, text)


TYPE_DECL_START_RE = re.compile(r'\s*("[^"]+"|[A-Za-z_]\w*)\s*(?:EXTENDS\s+[\w.]+(?:\s*,\s*[\w.]+)*\s*)?:', re.I)


def split_type_block(chunk, raw=False):
    """[(name, text)] for each declaration of a TYPE ... END_TYPE block that declares several types
    (TYPE a : STRUCT ... END_STRUCT; b : (x, y); c : INT; END_TYPE); each text is a one-type TYPE block.
    None when the block declares one type or its form is not recognised (the caller reads it whole)."""
    masked = mask_code(chunk)
    t = re.search(r"\bTYPE\b", masked, re.I)
    ends = list(re.finditer(r"\bEND_TYPE\b", masked, re.I))
    if not t or not ends or ends[-1].start() < t.end():
        return None
    lead, start, stop = chunk[:t.start()], t.end(), ends[-1].start()
    decls, pos = [], start
    while True:
        m = TYPE_DECL_START_RE.match(masked, pos, stop)
        if not m:
            if masked[pos:stop].strip():
                return None   # something else: the SCL form (TYPE "name" without a colon) or text not understood
            break
        nxt = re.match(r"\s*(STRUCT|UNION)\b", masked[m.end():stop], re.I)
        if nxt:   # up to the matching END_STRUCT / END_UNION, nested ones counted
            kw, depth, end = nxt.group(1).upper(), 0, None
            for k in re.finditer(r"\b(END_)?%s\b" % kw, masked[m.end():stop], re.I):
                depth += -1 if k.group(1) else 1
                if depth == 0:
                    end = m.end() + k.end()
                    break
            if end is None:
                return None
            semi = re.match(r"\s*;", masked[end:stop])
            end = end + semi.end() if semi else end
        else:     # up to the first ; outside brackets
            depth, end = 0, None
            for i in range(m.end(), stop):
                c = masked[i]
                if c in "([":
                    depth += 1
                elif c in ")]":
                    depth -= 1
                elif c == ";" and depth <= 0:
                    end = i + 1
                    break
            if end is None:
                return None
        decls.append((m.group(1).strip('"'), chunk[pos:end]))
        pos = end
    if len(decls) < 2:
        return None
    out = [(name, (lead if i == 0 else "") + "TYPE\n" + body.strip("\n") + "\nEND_TYPE\n")
           for i, (name, body) in enumerate(decls)]
    if not raw:
        return out
    # raw: also the text each type owns in the block, the pieces covering all of it: the first from the block's
    # start, each up to its own end, the last to the block's end (comments between types belong to the next one)
    ends, k = [], start
    for _name, body in decls:
        k = chunk.index(body, k) + len(body)
        ends.append(k)
    cuts = [0] + ends[:-1] + [len(chunk)]
    return [(n, t, chunk[cuts[i]:cuts[i + 1]]) for i, (n, t) in enumerate(out)]


def type_entries(name, text):
    """data_types entries for a TYPE block: one per type it declares."""
    parts = split_type_block(text, raw=True)
    return [type_entry(n, t, src) for n, t, src in parts] if parts else [type_entry(name, text)]


def type_entry(name, text, source=None):
    """A data_types entry for a TYPE / DUT declaration: struct and union members, enum values. Private keys, used by
    withhold_safety_types and removed by it: _source (all the text the type owns), _refs (the types it names), _unread
    (its declaration lines not read) and each member's _text."""
    kind = type_kind(text)
    decls = parse_decls(struct_as_var(text), keep_text=True) if kind in ("struct", "union") else Decls()
    e = compact({"name": name, "kind": kind,
                 "members": [d for sec, d in decls if not sec.startswith("VAR_GLOBAL")],
                 "values": enum_values(text) if kind == "enum" else None,
                 "pragmas": decl_meta(text).get("pragmas")})
    e["_source"] = text if source is None else source
    e["_unread"] = decls.unread
    e["_refs"] = sorted(text_type_refs(text, kind, e.get("members") or []))
    return e


TYPE_WORDS = {"ARRAY", "OF", "POINTER", "TO", "REF_TO", "REFERENCE", "STRUCT", "UNION", "END_STRUCT", "END_UNION"}


def type_names(t):
    """The type names a declared type refers to, as written: every name outside brackets and an initial value
    (REF_TO X, POINTER TO X, REFERENCE TO X, ARRAY[..] OF ARRAY[..] OF X, "X", STRING(20), Lib.X and X)."""
    t = re.sub(r":=[\s\S]*", "", str(t or ""))
    while True:
        u = re.sub(r"\[[^\[\]]*\]|\([^()]*\)", " ", t)
        if u == t:
            break
        t = u
    out = set()
    for tok in re.findall(r'"[^"]+"|[A-Za-z_][\w.]*', t):
        tok = tok.strip('"')
        if tok and tok.upper() not in TYPE_WORDS:
            out.add(tok)
            if "." in tok:
                out.add(tok.rsplit(".", 1)[1])
    return out


def text_type_refs(text, kind, members):
    """The types a TYPE text refers to: its members' types, what it EXTENDS, and the type an alias (or a
    declaration of a form not read) stands for."""
    refs = set()
    for m in members:
        refs |= type_names(m.get("data_type"))
    masked = mask_code(text)
    for ext in re.findall(r"\bEXTENDS\s+([\w.]+(?:\s*,\s*[\w.]+)*)", masked, re.I):
        refs |= type_names(ext.replace(",", " "))
    if kind not in ("struct", "union", "enum"):
        t = re.search(r"\bTYPE\b", masked, re.I)
        d = t and TYPE_DECL_START_RE.match(masked, t.end())
        if d:
            rhs = re.split(r";|\bEND_TYPE\b", masked[d.end():], 1, flags=re.I)[0]
            refs |= type_names(rhs)
        else:
            refs |= type_names(re.sub(r"(?i)\b(?:TYPE|END_TYPE|VERSION|TITLE)\b.*", " ", masked))
    return refs


def struct_as_var(text):
    """A TYPE ... STRUCT / UNION ... END_TYPE text with the outer STRUCT/UNION read as a VAR block, so
    parse_decls() lists its members (nested STRUCTs stay nested)."""
    text = comments_on_one_line(text)   # STRUCT or END_STRUCT in a comment is not the type's own
    m = re.search(r"^[ \t]*.*?:\s*(STRUCT|UNION)\b[^\n]*$|^[ \t]*(STRUCT|UNION)\b[^\n]*$", text, re.I | re.M)
    if not m:
        return text
    kw = (m.group(1) or m.group(2)).upper()
    ends = [e for e in re.finditer(r"^[ \t]*END_%s\b.*$" % kw, text, re.I | re.M)]
    if not ends:
        return text
    e = ends[-1]
    return text[:m.start()] + "VAR" + text[m.end():e.start()] + "END_VAR" + text[e.end():]


# comments, pragmas, 'strings' and "quoted names": blanked (same length) before looking for ; and keywords
DECL_CUT_RE = re.compile(r"^\s*(?:VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR_TEMP|VAR_GLOBAL|VAR_EXTERNAL|VAR_STAT|VAR_INST|VAR)\b"
                         r"(?:\s+(?:CONSTANT|RETAIN|PERSISTENT|NON_RETAIN)\b)*|;|\bEND_(?:VAR|STRUCT)\b\s*;?|:\s*STRUCT\b",
                         re.I)


HEADER_VAR_RE = re.compile(r"\b(?:VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR_TEMP|VAR_GLOBAL|VAR_EXTERNAL|VAR_STAT|VAR_INST|VAR)\b",
                           re.I)


def mask_decl(text):
    """Comments, pragmas, strings and quoted names blanked (the one scanner, mask_code), offsets kept."""
    return mask_code(text, names=True)


COMMENT_MARK_RE = re.compile(r"\(\*|\*\)|/\*|\*/")
COMMENT_START_RE = linear_re.SpanRegex(
    r"//[^\n]*|<<string>>|<<name>>|\{[^{}]*\}|\(\*|/\*", string=linear_re.SINGLE_QUOTED_LINE,
    name=linear_re.Span('"', r'(?:[^"$\n]|\$[^\n])*"', body=r'(?:[^"$\n]|\$[^\n])*'))
COMMENT_CLOSE = {"(*": "*)", "/*": "*/"}


def comment_ends(text):
    """{offset of a (* or /*: offset after the mark that closes it}, a comment inside another counted in."""
    ends, open_ = {}, {"*)": [], "*/": []}
    for m in COMMENT_MARK_RE.finditer(text):
        mark = m.group(0)
        if mark in COMMENT_CLOSE:
            open_[COMMENT_CLOSE[mark]].append(m.start())
        elif open_[mark]:
            ends[open_[mark].pop()] = m.end()
    return ends


def comments_on_one_line(text):
    """Declaration text with no comment or pragma over several lines, for the readers that go line by line: one that
    follows a ; is written on that line, as the description of what it follows, and any other is blanked. So a
    declaration commented out over several lines is never a line of its own. The number of lines stays. A nested
    comment that does not close is read up to its first closing mark; one that never closes is left as it is."""
    if "\n" not in text or not ("(*" in text or "/*" in text or "{" in text):
        return text
    ends, out, done, pos, never = None, [], 0, 0, set()
    code = ""   # the last character of code before pos on its line
    starts = linear_re.Scanner(COMMENT_START_RE, text)
    while True:
        m = starts.search(pos)
        between = text[pos:m.start() if m else len(text)]
        line = between.rsplit("\n", 1)[-1].rstrip()
        code = line[-1:] if line or "\n" in between else code
        if not m:
            return "".join(out) + text[done:]
        mark, end = m.group(0), m.end()
        if mark in COMMENT_CLOSE:
            if ends is None:
                ends = comment_ends(text)
            end = ends.get(m.start())
            if end is None:
                i = -1 if mark in never else text.find(COMMENT_CLOSE[mark], m.end())
                if i < 0:
                    never.add(mark)
                    pos, code = m.end(), "("
                    continue
                end = i + 2
        elif mark[0] in "'\"":
            code = mark[0]
        whole, pos = text[m.start():end], end
        if "\n" not in whole:
            continue
        lines = whole.count("\n")
        if code == ";" and mark in COMMENT_CLOSE:
            inner = " ".join(COMMENT_MARK_RE.sub(" ", whole[2:-2]).split())
            whole = "%s %s %s" % (mark, inner, COMMENT_CLOSE[mark]) + "\n" * lines
        else:
            whole = "\n" * lines
        out += [text[done:m.start()], whole]
        done, code = end, ""


def decl_lines(text):
    """The lines of a declaration part with each VAR header, declaration (up to its ;) and END_VAR / END_STRUCT on
    a line of its own, so a block written on one line (VAR a : BOOL; b : INT; END_VAR) reads exactly like the
    same block written over several. A comment after a ; stays with its declaration; lines that hold one thing
    are returned as they are."""
    text = comments_on_one_line(text)
    masked = mask_decl(text)
    out = []
    for raw, m in zip(text.split("\n"), masked.split("\n")):
        head = BLOCK_START_RE.match(m)
        sec = head and HEADER_VAR_RE.search(m, head.end())
        if sec:   # PROGRAM p VAR x : INT; END_VAR: the section starts a line of its own
            out.append(raw[:sec.start()].strip())
            raw, m = raw[sec.start():], m[sec.start():]
        cuts, pos = [], 0
        while True:
            c = DECL_CUT_RE.search(m, pos)
            if not c:
                break
            if c.group(0).lstrip().upper().startswith("END_"):
                cuts.append(c.start())          # END_VAR on a line of its own
            rest = re.search(r"\S", m[c.end():])
            header = not c.group(0).lstrip().upper().startswith(("END_", ";", ":"))
            if header and rest and ":" not in m[c.end():].split(";")[0]:
                rest = None                     # VAR DB_SPECIFIC: a word of the header, not a declaration
            if rest:                            # more code after it: that code starts the next line, and a
                cuts.append(c.end() + rest.start())   # comment just after the ; stays with its declaration
            pos = max(c.end(), pos + 1)   # a VAR header matches only at the start of the line (^)
        pieces, last = [], 0
        for k in sorted(set(x for x in cuts if 0 < x < len(raw))):
            pieces.append(raw[last:k])
            last = k
        pieces.append(raw[last:])
        for piece in pieces:
            piece = piece.strip()
            lead = re.match(r"(?:\(\*.*?\*\)\s*)+(?=\S)", piece)
            if lead and not mask_decl(piece[lead.end():]).strip() == "":
                piece = piece[lead.end():]
            if piece or len(pieces) == 1:
                out.append(piece)
    return out


# One declaration may name several variables (a, b : BOOL := TRUE;): each is a variable of that type and start value.
# Matched on masked text (comments, pragmas, strings and quoted names blanked), so names may run over several lines.
NAME_ITEM = r'(?:"[^"\n]*"|[A-Za-z_]\w*)(?:\s+AT\s+%[A-Za-z]+(?:[\d.]+|\*))?'
NAME_LIST_RE = re.compile(r"(?:^|;|\bSTRUCT\b)[ \t]*(%s(?:\s*,\s*%s)+)" % (NAME_ITEM, NAME_ITEM), re.I | re.M)
NAME_ITEM_RE = re.compile(NAME_ITEM, re.I)
LIST_COLON_RE = re.compile(r"\s*:(?!=)")
LIST_STRUCT_RE = re.compile(r"\s*((?:ARRAY\s*\[[^\];\[]*\]\s*OF\s*)?)STRUCT\b", re.I)
# what ends a list's declaration: its ; or, when it has none, the next declaration's line
LIST_END_RE = re.compile(r'[()\[\];]|^[ \t]*(?:"[^"\n]*"|[A-Za-z_]\w*)(?:[ \t]*,[ \t]*(?:"[^"\n]*"|[A-Za-z_]\w*))*[ \t]*:(?!=)',
                         re.I | re.M)
SECTION_HEAD_RE = re.compile(r"^[ \t]*(?:VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR_TEMP|VAR_GLOBAL|VAR_EXTERNAL|VAR_STAT|VAR_INST|VAR)\b"
                             r"(?:[ \t]+(?:CONSTANT|RETAIN|PERSISTENT|NON_RETAIN)\b)*", re.I | re.M)
SECTION_END_RE = re.compile(r"\bEND_VAR\b", re.I)


NEST_MARKS = {"(*": "\ue0f0\ue0f1", "*)": "\ue0f2\ue0f3", "/*": "\ue0f4\ue0f5", "*/": "\ue0f6\ue0f7"}
NEST_BACK = {ord(b): a for k, v in NEST_MARKS.items() for a, b in zip(k, v)}
NEST_SCAN_RE = re.compile(r"//[^\n]*|'(?:[^'$\n]|\$[^\n])*'|\"(?:[^\"$\n]|\$[^\n])*\"|\(\*|/\*")


def protect_nested(text):
    """The text with the comment marks inside a nested comment, (* a (* b *) c *), written as private characters (same
    length; unprotect() writes them back), so that every reader here takes it as the one comment CODESYS and TwinCAT
    read. A comment that is not closed when read as nested stays as it is and ends at its first *)."""
    pairs = {}
    for o, c in (("(*", "*)"), ("/*", "*/")):
        if text.count(o) < 2:
            continue
        stack, nested = [], False
        for m in re.finditer("%s|%s" % (re.escape(o), re.escape(c)), text):
            if m.group(0) == o:
                stack.append(m.start())
            elif stack:
                nested = nested or len(stack) > 1
                pairs[stack.pop()] = m.end()
        if not nested:   # no comment here holds another
            pairs = {k: v for k, v in pairs.items() if text[k:k + 2] != o}
    if not pairs or "\ue0f0" <= max(text) and re.search("[\ue0f0-\ue0f7]", text):
        return text
    out, done, pos, none_left = [], 0, 0, set()
    while True:
        m = NEST_SCAN_RE.search(text, pos)
        if not m:
            break
        pos, o = m.end(), m.group(0)
        if o not in ("(*", "/*"):
            continue
        end = pairs.get(m.start())
        if end is None:                # not closed as nested, or nothing nested in the text
            j = -1 if o in none_left else text.find("*)" if o == "(*" else "*/", pos)
            if j < 0:
                none_left.add(o)
            pos = j + 2 if j >= 0 else pos
            continue
        inner = text[pos:end - 2]
        if o in inner:
            c = "*)" if o == "(*" else "*/"
            out += [text[done:pos], inner.replace(o, NEST_MARKS[o]).replace(c, NEST_MARKS[c])]
            done = end - 2
        pos = end
    return "".join(out) + text[done:]


def unprotect(text):
    return text.translate(NEST_BACK) if text else text


def split_name_lists(text):
    """The text with each declaration in a VAR section that names several variables written as one declaration per
    name (a, b : INT := 1; as a : INT := 1; and b : INT := 1;), so every reader sees them as it sees declarations
    written apart. A list of STRUCTs keeps its first name only (see _split_lists)."""
    return unprotect(_split_lists(protect_nested(text))[0])


STATEMENT_RE = re.compile(
    r'(?P<head>^[ \t]*VAR(?:_[A-Z_]+)?\b(?:[ \t]+(?:CONSTANT|RETAIN|PERSISTENT|NON_RETAIN)\b)*(?:[^\n:;,]*$)?)'
    r'|(?P<kw>\b(?:END_(?:STRUCT|UNION|VAR)|STRUCT|UNION)\b|^[ \t]*(?:BEGIN|TYPE)\b)'
    r'|(?P<name>^[ \t]*(?:"[^"\n]*"|[A-Za-z_]\w*)(?:[ \t]*,[ \t]*(?:"[^"\n]*"|[A-Za-z_]\w*))*[ \t]*:(?!=))|[()\[\];]|:(?!=)',
    re.I | re.M)
STATEMENT_NAME_RE = re.compile(r'\s*("[^"]+"|[A-Za-z_]\w*)\s*(?:AT\s+\S+\s*)?:', re.I)


def statement_ends(masked):
    """Offsets in masked declaration text at which a declaration ends or a section or structure begins or ends."""
    out, depth, colon = [0], 0, False
    for m in STATEMENT_RE.finditer(masked):
        t = m.group(0)
        if m.lastgroup in ("head", "kw"):
            out.append(m.end())
            depth, colon = 0, False
        elif t in ("(", "["):
            depth += 1
        elif t in (")", "]"):
            depth = max(0, depth - 1)
        elif depth == 0 and t == ";":
            out.append(m.end())
            colon = False
        elif depth == 0:
            if m.lastgroup == "name" and colon:   # the declaration above has no ;
                out.append(m.start())
            colon = True
    return out


class DeclText:
    """The lines of one declaration part, to find the whole declarations a range of its lines belongs to."""

    def __init__(self, lines):
        self.text = protect_nested("\n".join(lines))
        self.masked = mask_code(self.text, names=True)
        self.ends = statement_ends(self.masked)
        self.lines = [0]
        for l in lines:
            self.lines.append(self.lines[-1] + len(l) + 1)

    def around(self, first, last):
        """The text of lines first to last (last not included), with the rest of a declaration that begins above them
        or ends below them. Nothing for an empty range between two declarations."""
        a, b = self.lines[first], min(self.lines[last], len(self.text))
        k = bisect.bisect_right(self.ends, a) - 1
        inside = bool(self.masked[self.ends[k]:a].strip())
        a = self.ends[k] if inside else a
        if first == last and not inside:
            return ""
        k = bisect.bisect_right(self.ends, b) - 1
        if self.masked[max(a, self.ends[k]):b].strip() or first == last:
            b = self.ends[k + 1] if k + 1 < len(self.ends) else len(self.text)
        return self.text[a:b]


def start_values(text):
    """{name: (its start value or None, its declaration)} for each variable declared in a declaration text."""
    text, _ = _split_lists("VAR\n" + protect_nested(text) + "\nEND_VAR")
    ends = statement_ends(mask_code(text, names=True))
    out = {}
    for a, b in zip(ends, ends[1:]):
        one = strip_comments(text[a:b])
        m = STATEMENT_NAME_RE.match(one)
        if not m:
            continue
        masked, value, depth, first = mask_code(one, names=True), None, 0, None
        for t in re.finditer(r"[()\[\]]|:=", masked):
            if t.group(0) in ("(", "["):
                depth += 1
            elif t.group(0) in (")", "]"):
                depth -= 1
            elif depth <= 0:
                value = one[t.end():]
                break
            elif first is None:
                first = t.start()
        if value is None and first is not None and not re.match(r"\s*\(", masked[m.end():]):   # t : TON(PT := T#1s);
            value = one[masked.rfind("(", 0, first):]
        if value is not None:
            value = re.sub(r"\s*\n\s*", " ", value.strip()[:-1].strip()) if value.strip().endswith(";") else None
        out[m.group(1)] = (value, one)
    return out


def _split_lists(text):
    """(text, {line index: [name, ...]}): split_name_lists(); and for each a, b : STRUCT head, which is written with
    its first name, the other names (parse_decls gives each the same members)."""
    if "," not in text:
        return text, {}
    masked = mask_code(text, names=True)
    out, others, pos, line = [], {}, 0, 0
    notes = linear_re.Scanner(CODE_TOKEN_RE, text)
    budget = 200000 + 8 * len(text)   # a list whose copies would pass this stays as it is, and is said as not read

    def emit(piece):
        nonlocal line
        out.append(piece)
        line += piece.count("\n")

    sec = SECTION_HEAD_RE.search(masked)
    while sec:
        end = SECTION_END_RE.search(masked, sec.end())
        stop = end.start() if end else len(masked)
        part = masked[sec.end():stop]
        base, at = sec.end(), 0
        while True:
            m = NAME_LIST_RE.search(part, at)
            if not m:
                break
            at = m.end()
            colon = LIST_COLON_RE.match(part, m.end())
            if not colon:
                continue
            items = [(m.start(1) + i.start(), m.start(1) + i.end()) for i in NAME_ITEM_RE.finditer(m.group(1))]
            names = []
            for i, j in items:
                w = re.match(r'"[^"]*"|\w+', text[base + i:base + j]).group(0)
                names.append((w, " ".join(text[base + i + len(w):base + j].split())))
            if not any(a for _, a in names[:-1]):   # one address, after the last name, is every name's
                names = [(n, names[-1][1]) for n, _ in names]
            heads = [n + (" " + a if a else "") for n, a in names]
            start, gap = m.start(1), " " if colon.end() - 1 > m.end() else ""
            struct = LIST_STRUCT_RE.match(part, colon.end())
            if struct:
                size, tail, after = 0, " : " + " ".join(struct.group(0).split()), struct.end()
            else:
                semi, depth, k = None, 0, colon.end()
                while semi is None:
                    t = LIST_END_RE.search(part, k)
                    if not t:
                        break
                    c, k = t.group(0), t.end()
                    if c in ("(", "["):
                        depth += 1
                    elif c in (")", "]"):
                        depth -= 1
                    elif c != ";":
                        break                 # another declaration starts: this one was never closed
                    elif depth <= 0:
                        semi = t.start()
                if semi is None:              # never closed: each name with the first line, the last with the rest too
                    after = part.find("\n", colon.end())
                    after = len(part) if after < 0 else after
                    tail = gap + text[base + colon.end() - 1:base + after]
                else:
                    after = semi + 1
                    tail = gap + text[base + colon.end() - 1:base + after]
                    note = re.compile(r"[ \t]*").match(text, base + after).end()
                    c = notes.match(note)
                    eol = masked.find("\n", c.end()) if c else -1
                    if c and c.lastgroup == "comment" and c.end() <= base + len(part) and \
                            not masked[c.end():eol if eol >= 0 else len(masked)].strip():
                        tail += " " + c.group(0)     # the comment after the ; describes every name
                        after = c.end() - base
                size = len(names) * len(tail)
            budget -= size
            if budget < 0:
                break
            emit(text[pos:base + start])
            if text[masked.rfind("\n", 0, base + start) + 1:base + start].strip():
                emit("\n")                    # a pragma, a comment's end or a header before the names
            if struct:
                others[line] = [n for n, _ in names[1:]]
                emit(names[0][0] + tail)
            else:
                emit("\n".join(h + tail for h in heads))
            pos = base + after
            # from the ; or STRUCT that ends this one: another list may follow on the same line
            at = after - (6 if struct else 1 if part[after - 1] == ";" else 0)
        if budget < 0 or not end:
            break
        sec = SECTION_HEAD_RE.search(masked, end.end())
    out.append(text[pos:])
    return "".join(out), others


class Decls(list):
    """The (section, decl) pairs parse_decls() read; unread: the number of lines in the VAR sections that hold code of
    a form it does not read (nothing on them is in the list)."""
    unread = 0


def note_unread(project, where, decls):
    """List the declaration lines parse_decls() could not read as not read, and warn of names that share an address."""
    shared = {}
    for _, d in decls:
        if d.get("address") and "*" not in d["address"]:
            shared.setdefault(d["address"].upper(), []).append(d["name"])
    for address, names in shared.items():
        said = SHARED_ADDRESS % (where, ", ".join(names), address)
        if len(names) > 1 and said not in project["warnings"]:
            project["warnings"].append(said)
    n = getattr(decls, "unread", 0)
    said = {"item": "%s declarations" % where, "reason": UNREAD_DECLS % (n, "" if n == 1 else "s")}
    if n and said not in (project.get("not_read") or []):   # a text with no block header is read twice
        mark_not_read(project, **said)
    return decls


SHARED_ADDRESS = ("%s: %s are declared with the one address %s, so they are the same memory: writing one changes the "
                  "others. Check that this is meant.")


def reading_warnings(pr):
    """The warnings of a parsed file that say something in it was not read. One about what the code says (names that
    share an address) is no gap: everything was read."""
    end = SHARED_ADDRESS.rsplit("%s", 1)[1]
    return [w for w in pr.get("warnings") or [] if not w.endswith(end)]


UNREAD_DECLS = ("%d declaration line%s of a form Rungstone does not read: what is declared there is not in the lists of "
                "variables, tags or members, and is not checked.")


def loose_decl(line):
    """A declaration DECL_RE does not match only because of its comments and pragmas (a pragma before the name, a
    comment before the colon, two comments after the ;): the same declaration without them, its first comment after
    the ; kept."""
    end = decl_scan(line)[0]
    if end < 0:
        return None
    after = [m.group(0) for m in CODE_TOKEN_RE.finditer(line) if m.lastgroup == "comment" and m.start() > end]
    rest = CODE_TOKEN_RE.sub(lambda m: " " if m.lastgroup == "comment" else m.group(0), line[end + 1:])
    opened = re.match(r"\s*(?:\(\*|/\*)(.*)$", rest)      # a comment that ends on a later line
    if rest.strip() and not opened:
        return None
    note = re.sub(r"^(?://|\(\*|/\*)\s*|\s*(?:\*\)|\*/)$", "", after[0]) if after else (opened.group(1) if opened else "")
    return " ".join(strip_comments(line[:end + 1]).split()) + (" // " + " ".join(note.split()) if note.strip() else "")


def parse_decls(text, keep_text=False):
    """Return list of (section, decl) from VAR...END_VAR blocks of IEC/SCL text. keep_text: each decl also holds
    "_text", the declaration as read (for the fingerprints of a withheld data type; never printed). The list's
    unread counts the lines it could not read."""
    out = Decls()
    section = None
    struct_stack = []
    pending, pending_at, scan, nested = [], 0, None, False
    reread_until = -1   # lines before this index are being read a second time, after an unclosed declaration

    def head_only(first, gap):
        """Keep a declaration's name and type only, with a gap the parse warnings show."""
        hm = DECL_HEAD_RE.match(first)
        rest = mask_code(first, names=True)[hm.end():]
        cut = min([i for i in (rest.find(":="), rest.find(";")) if i >= 0] or [len(rest)])
        out.append((section, compact({"name": ".".join(struct_stack + [hm.group(1)]),
                                      "data_type": first[hm.end():hm.end() + cut].strip(), "gap": gap})))
        return hm.group(1)

    def unclosed(where, bracket):
        """A declaration that never reached its ;."""
        return head_only(pending[0], ("declaration not closed: a bracket opened in it is not closed before %s; "
                                      if bracket else "declaration not closed by ';' before %s; ") % where
                         + "only its name and type are read")

    def close_struct():
        """At the end of a STRUCT: a, b : STRUCT gives every other name the first one's members."""
        first, others, at = struct_open.pop()
        prefix = ".".join(struct_stack)
        struct_stack.pop()
        block = out[at:]
        for n in others:
            if len(out) + len(block) > max_decls:
                out.unread += 1
                continue
            new = ".".join(struct_stack + [n])
            for sec, d in block:
                d = dict(d, name=new + d["name"][len(prefix):])
                if d["name"] == new and d.get("_text"):
                    d["_text"] = n + d["_text"][len(first):]
                out.append((sec, d))

    # each VAR header, declaration and END_VAR on a line of its own (a block written on one line reads the same), and
    # each name of a list on its own (a, b : BOOL;)
    kept = protect_nested(text)
    has_nested = kept is not text and kept != text
    text, others_of = _split_lists("\n".join(raw.strip() for raw in decl_lines(kept)))
    lines_in, struct_open, max_decls = text.split("\n"), [], 100000 + len(text)
    code = mask_code(text).split("\n")
    k = 0
    while k < len(lines_in):
        line = lines_in[k]
        k += 1
        if not line:
            continue
        if pending:   # a declaration that runs over several lines: join until its ;
            end_kw = re.match(r"^END_(VAR|STRUCT)\b", line, re.I)
            region_end = nested and k - 1 >= reread_until
            if end_kw or region_end or len(pending) >= 2000 or (DECL_HEAD_RE.match(line) and scan.depth <= 0 and not scan.mode):
                # never closed: a new declaration (not inside a comment), the end of the section, or too long
                name = unclosed("the end of its section" if end_kw else
                                "the end of the unclosed declaration before it" if region_end else
                                "the next declaration" if len(pending) < 2000 else "2000 lines", scan.depth > 0)
                if nested:
                    # already a second reading: the declarations inside it keep their name and type, each line
                    # is read at most twice, and the line that ended it is read next
                    for x in pending[1:]:
                        if DECL_HEAD_RE.match(x):
                            head_only(x, "declaration inside the unclosed declaration %s; only its name and type "
                                         "are read" % name)
                    pending, nested = [], False
                    k -= 1
                    continue
                pending, reread_until = [], k - 1
                k = pending_at + 1      # read every line after its first again, on its own
                continue
            pending.append(line)
            if not scan.feed(line):
                continue
            joined = "\n".join(pending)
            # comments inside the value go; a comment after the ; stays as the description
            line, pending = " ".join(x.strip() for x in strip_comments(joined, scan.end, pragmas=False).split("\n")), []
        elif section is not None and DECL_HEAD_RE.match(line) and decl_open(line) \
                and not re.search(r":\s*(ARRAY\s*\[[^\]]*\]\s*OF\s*)?(STRUCT|UNION)\b", mask_code(line), re.I):
            pending, pending_at, nested, scan = [line], k - 1, k - 1 < reread_until, DeclScan()
            scan.feed(line)
            continue
        m = VAR_START_RE.match(line)
        if m and section is None:
            section = m.group(1).upper() + ("_" + m.group(2).strip().upper().split()[0] if m.group(2).strip() and not m.group(2).strip().startswith("//") else "")
            continue
        if re.match(r"^END_VAR\b", line, re.I):
            while struct_open:
                close_struct()
            section = None
            continue
        if section is None:
            continue
        if re.match(r"^END_STRUCT", line, re.I):
            if struct_open:
                close_struct()
            continue
        sm = re.match(r'^("[^"]+"|[A-Za-z_]\w*)\s*(\{[^}]*\})?\s*:\s*((?:ARRAY\s*\[[^\]]*\]\s*OF\s*)?)STRUCT\b(.*)$',
                      line, re.I)
        if sm:
            comment = sm.group(4).split("//", 1)[1].strip() if "//" in sm.group(4) else None
            arr = " ".join(sm.group(3).split())
            out.append((section, compact({"name": ".".join(struct_stack + [sm.group(1)]),
                                          "data_type": (arr + " STRUCT") if arr else "STRUCT", "description": comment,
                                          "_text": line if keep_text else None})))
            struct_open.append((sm.group(1), others_of.get(k - 1) or [], len(out) - 1))
            struct_stack.append(sm.group(1))
            continue
        # strings in an initial value may hold ; or : (s : STRING := 'a;b';): match with them blanked
        dm = DECL_RE.match(line) or DECL_RE.match(LINE_STRING_RE.sub(lambda q: "'" + "_" * (len(q.group(0)) - 2) + "'", line))
        if not dm and code[k - 1].strip():
            loose = loose_decl(line)
            dm = DECL_RE.match(loose) if loose else None
            line = loose if dm else line
            if not dm and not m and code[k - 1].strip() != ";":
                out.unread += 1
        if dm:
            out.append((section, compact({"name": ".".join(struct_stack + [dm.group(1)]), "data_type": dm.group(4).strip(),
                                          "address": dm.group(3), "description": dm.group(5) or dm.group(6) or dm.group(7),
                                          "retain": section.endswith("_RETAIN") and not section.endswith("_NON_RETAIN") or None,
                                          "persistent": "PERSISTENT" in section or None,
                                          "constant": "CONSTANT" in section or None,
                                          "nonzero_init": nonzero_literal_init(line) or None,
                                          "_text": line if keep_text else None})))
    while struct_open:
        close_struct()
    if has_nested:
        out[:] = [(sec, dict((k, unprotect(v) if isinstance(v, str) else v) for k, v in d.items())) for sec, d in out]
    return out


LINE_STRING_RE = linear_re.SpanRegex("<<single>>", single=LINE_SPANS["single"])
DECL_HEAD_RE = re.compile(r'^("[^"]+"|[A-Za-z_]\w*)\s*(\{[^}]*\})?\s*(?:AT\s+%\S+\s*)?:(?!=)')


def decl_scan(text):
    """(offset of the ; that ends a declaration, or -1; bracket depth at that point or at the end), outside
    comments, strings and quoted names."""
    depth = 0
    for i, c in enumerate(mask_code(text, names=True)):
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == ";" and depth <= 0:
            return i, depth
    return -1, depth


SCAN_TOKEN_RE = linear_re.SpanRegex(r"\(\*|/\*|//|\{|<<single>>|<<double>>|[()\[\];]", **LINE_SPANS)
SCAN_CLOSE = {"(*": "*)", "/*": "*/", "{": "}"}


class DeclScan:
    """decl_scan for a declaration fed one line at a time, so a long or unclosed one is read once: bracket depth,
    an open comment or pragma carried from line to line, and the offset of the ending ; once seen."""

    def __init__(self):
        self.depth, self.mode, self.size, self.end = 0, None, 0, -1

    def feed(self, line):
        i, search, unclosed = 0, SCAN_TOKEN_RE.first.search, SCAN_TOKEN_RE.unclosed
        while i < len(line) and self.end < 0:
            if self.mode:
                j = line.find(SCAN_CLOSE[self.mode], i)
                if self.mode == "{":
                    b = line.find("{", i)
                    if b >= 0 and (j < 0 or b < j):   # {a{b}: only the inner one is a pragma
                        i = b + 1
                        continue
                if j < 0:
                    break
                i, self.mode = j + len(SCAN_CLOSE[self.mode]), None
                continue
            m = search(line, i)
            if not m:
                break
            t, i = m.group(0), m.end()
            if t in unclosed:   # a quote that is never closed: a Scanner reads the rest
                i, scan = m.start(), SCAN_TOKEN_RE.scanner(line)
                search, unclosed = lambda _, at: scan.search(at), ()
                continue
            if t in SCAN_CLOSE:
                self.mode = t
            elif t == "//":
                break
            elif t in ("(", "["):
                self.depth += 1
            elif t in (")", "]"):
                self.depth -= 1
            elif t == ";" and self.depth <= 0:
                self.end = self.size + m.start()
        self.size += len(line) + 1
        return self.end >= 0


def decl_open(text):
    """True while a declaration has not reached its ;."""
    return decl_scan(text)[0] < 0


def nonzero_literal_init(line):
    """True if a declaration line initialises to a non-zero numeric literal. Only this flag is kept, never the value."""
    if "{" in line or "(*" in line or "/*" in line:   # a := in an attribute or a comment is no start value
        line = strip_comments(line)
    m = re.search(r":=\s*([^;]*);", line)
    if not m:
        return False
    v = re.sub(r"^(?:[A-Z]*INT|[A-Z]*REAL|[BDL]?WORD|BYTE)#", "", m.group(1).strip(), flags=re.I).replace("_", "")
    try:
        b = re.fullmatch(r"(2|8|16)#([0-9A-F]+)", v, re.I)
        return (int(b.group(2), int(b.group(1))) if b else float(v)) != 0
    except ValueError:
        return False


def text_safety_match(body):
    """The first PLCopen safety block, safety data type or Siemens safety instruction in a text, or None. The
    experimental writers apply the same test to everything they copy."""
    return PLCOPEN_SAFETY_RE.search(body) or SAFE_TYPE_RE.search(body) or SIEMENS_SAFETY_RE.search(body)


def text_block_safety(project, ctx, kind, name, body, f_prefix=True, element=None, tail="", lead=""):
    """Return True if this textual block must be excluded.  f_prefix: an F_ name counts (Siemens only). The
    fingerprint is taken from element when given (an XML object, digested without its GUIDs and line ids), else
    from lead, body and tail (the text above and below the block it may own: iec_text_chunks)."""
    fp_of = (lead + "\0" if lead else "") + body + tail if element is None else element
    m = text_safety_match(body)
    if m:
        exclude(project, kind, name, "uses safety function/type %s" % m.group(0), "vendor-flagged", content=fp_of)
        return True
    hit = ctx.name_is_suspected(name, f_prefix=f_prefix)
    if hit:
        exclude(project, kind, name, "name suggests a safety function (%s)" % hit, "suspected", content=fp_of)
        return True
    return False


# --- every line of a source text is read or listed under not read ---------------------------------------------------
# The readers take what they know out of the text: \0 is written over each part taken, and what is left (not blank,
# not a comment or pragma) is listed as not read, so that text no reader takes is never "no change".
VAR_WORD_RE = re.compile(r"\b(VAR(?:_[A-Z]+)*|END_VAR)\b", re.I)
VAR_KINDS = {"VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "VAR_TEMP", "VAR_GLOBAL", "VAR_EXTERNAL", "VAR_STAT", "VAR_INST"}
BLOCK_KINDS = "FUNCTION_BLOCK|FUNCTION|ORGANIZATION_BLOCK|PROGRAM|METHOD|ACTION|PROPERTY"
LEFT_RE = re.compile(r"[^\0]+")
# every space Unicode has (a no-break space pasted with the text is no code), a byte-order mark, a zero-width space
LEFT_BLANK = "".join(chr(c) for c in range(0x3001) if chr(c).isspace()) + ";\ufeff\u200b"
MAX_LEFT = 20
TEXT_NOT_READ = ("Text no reader takes%s: it is outside the blocks, declaration sections and statements Rungstone "
                 "reads, so it was not read and a change in it is not found. It is not quoted, as it may belong to a "
                 "block that is withheld as safety-related. Check it in the vendor tool.")


# the names of the jump labels an SCL body uses, which the body itself shows
LABEL_RE = re.compile(r"(?im)^[ \t]*LABEL\b[\w\s,;]*?\bEND_LABEL\b")


def taken(text):
    return re.sub(r"[^\n]", "\0", text)


def take_sections(masked, kinds):
    """The masked text with each VAR ... END_VAR section of these kinds written over with \\0."""
    out, pos, start, kind = [], 0, None, None
    for m in VAR_WORD_RE.finditer(masked):
        word = m.group(1).upper()
        if word != "END_VAR":
            if start is None:
                start, kind = m.start(), word
        elif start is not None:
            if kind in kinds:
                out += [masked[pos:start], taken(masked[start:m.end()])]
                pos = m.end()
            start = None
    return "".join(out) + masked[pos:]


def take_header(masked, head_end):
    """The masked text between a block's header and its body, with its header line, its known declaration sections
    and its other lines that are no code (attributes, the rest of a header) written over with \\0."""
    masked = LABEL_RE.sub(lambda m: taken(m.group(0)), masked)
    eol = masked.find("\n", head_end)
    eol = len(masked) if eol < 0 else eol
    var = VAR_WORD_RE.search(masked, head_end, eol)
    cut = var.start() if var else eol
    line = masked[:cut]
    out = [line if ":=" in line else taken(line)]
    unknown = False   # inside a section that is not read
    for part in re.split(r"(\0+)", take_sections(masked[cut:], VAR_KINDS)):
        if not part or part[0] == "\0":
            out.append(part)
            continue
        for ln in part.splitlines(True):
            word = VAR_WORD_RE.search(ln)
            unknown = unknown or bool(word and word.group(1).upper() != "END_VAR")
            code = unknown or (re.search(r";|:=", ln) and not HEADER_ATTR_RE.match(ln))
            out.append(ln if code else re.sub(r"[^\n]", " ", ln) if not ln.strip() else taken(ln))
            unknown = unknown and not re.search(r"\bEND_VAR\b", ln, re.I)
    return "".join(out)


def take_after(masked):
    """The masked text after a block's end, with the global lists and lone END_ keywords written over with \\0."""
    return BLOCK_END_RE.sub(lambda m: taken(m.group(0)), take_sections(masked, {"VAR_GLOBAL"}))


def left_over(rest, first_line=1):
    """[(first line, last line, unknown section keywords)] of what the readers left of a masked text."""
    rest = re.sub(r"\{[^{}\n]*\}", lambda m: _blank(m.group(0)), rest)   # {attribute 'x' := '{a}'}: its strings are blank
    out, line, pos = [], first_line, 0
    for m in LEFT_RE.finditer(rest):
        piece = m.group(0)
        if not piece.strip(LEFT_BLANK):
            continue
        a = m.start() + len(piece) - len(piece.lstrip(LEFT_BLANK))
        b = m.start() + len(piece.rstrip(LEFT_BLANK))
        first = line + rest.count("\n", pos, a)
        last = first + rest.count("\n", a, b)
        line, pos = last, b
        words = [w.upper() for w in VAR_WORD_RE.findall(piece) if w.upper() != "END_VAR"]
        if out and first <= out[-1][1]:
            out[-1] = (out[-1][0], last, out[-1][2] + words)
        else:
            out.append((first, last, words))
    return out


def list_left_over(project, item, left):
    """Each piece of left_over as an entry under not read, named by its lines."""
    left = sorted(left)
    for k, (first, last, words) in enumerate(left):
        more = len(left) - k
        if k >= MAX_LEFT and more > 1:
            mark_not_read(project, "%s lines %d-%d" % (item, first, left[-1][1]),
                          TEXT_NOT_READ % (" (%d separate places)" % more))
            return
        names = ", ".join(sorted(set(words)))
        mark_not_read(project, "%s line%s" % (item, " %d" % first if first == last else "s %d-%d" % (first, last)),
                      TEXT_NOT_READ % (" (%s)" % names if names else ""))


UNCLOSED_NOT_READ = ("The comment or pragma that opens on line %d is never closed, so all text after it is part of it and "
                     "was not read as code or declarations; a change in it is not found. Close it, or check the file in "
                     "the vendor tool.")


def list_unclosed(project, item, text, opens):
    """An unclosed comment (st_reader.strip_comments' unclosed) with text after it, as an entry under not read."""
    if not opens:
        return
    at = opens[0]
    close = text.find({"(*": "*)", "/*": "*/"}.get(text[at:at + 2], "}"), at + 2)
    if not text[close + 2 if close >= 0 else at + 2:].strip(LEFT_BLANK):
        return   # (* a (* b *) at the end: closed where comments do not nest, and nothing follows
    first = text.count("\n", 0, at) + 1
    last = first + text.count("\n", at, len(text.rstrip(LEFT_BLANK)))
    mark_not_read(project, "%s line%s" % (item, " %d" % first if first == last else "s %d-%d" % (first, last)),
                  UNCLOSED_NOT_READ % first)


def mask_nested(text):
    """mask_decl, with a comment inside a comment read as part of it, as CODESYS and TwinCAT do. A comment that is not
    closed that way ends at its first *) (list_unclosed says so)."""
    opens, masked = [], mask_decl(text)
    if text.count("(*") < 2 and text.count("/*") < 2:
        return masked
    blanked = st_reader.blank_comments(text, opens)
    return masked if opens else "".join([" " if b == " " else a for a, b in zip(masked, blanked)])


def declaration_left_over(text):
    """left_over for a declaration part on its own (TwinCAT, PLCopen interface text): a header and its sections."""
    masked = mask_nested(text)
    m = re.search(r"\S", masked)
    if not m:
        return []
    return left_over(take_header(masked, m.start()))


def list_declaration(project, name, text):
    """What no reader takes of a TwinCAT declaration part, as entries under not read."""
    opens = []
    st_reader.blank_comments(text, opens)
    list_unclosed(project, "%s declaration" % name, text, opens)
    list_left_over(project, "%s declaration" % name, declaration_left_over(text))


PART_NOT_READ = ("Part <%s> of <%s>: no reader takes it, so it was not read and a change in it is not found. Check it in "
                 "the vendor tool.")


def list_unknown_parts(project, item, el, known):
    """Each child element of el that no reader takes (its name is not in known) and that holds something, as an
    entry under not read."""
    seen = set()
    for c in el:
        n = lname(c) if isinstance(c.tag, str) else None
        if n is None or n in known or n in seen or not (len(c) or c.attrib or (c.text or "").strip()):
            continue
        seen.add(n)
        mark_not_read(project, "%s <%s>" % (item, n), PART_NOT_READ % (n, lname(el)))


CONFIG_STMT_RE = re.compile(r"(?im)^[ \t]*(?:CONFIGURATION[ \t]+\w+|RESOURCE\s+\w+(?:\s+ON\s+[\w.]+)?|END_RESOURCE\b|"
                            r"END_CONFIGURATION\b|TASK\s+\w+\s*\([^)]*\)|"
                            r"PROGRAM\s+(?:RETAIN\s+|NON_RETAIN\s+)?\w+\s*(?:WITH\s+\w+\s*)?:\s*[\w.]+(?:\s*\(\s*\))?)")
CONFIG_RE = linear_re.SpanRegex("<<block>>", re.I | re.M | re.S, block=linear_re.Span(
    r"^[ \t]*CONFIGURATION\b", r".*?^[ \t]*END_CONFIGURATION\b[^\n]*"))
RESOURCE_RE = linear_re.SpanRegex("<<block>>", re.I | re.M | re.S, block=linear_re.Span(
    r"^[ \t]*RESOURCE\s+\w+\b", r".*?^[ \t]*END_RESOURCE\b[^\n]*"))
RESOURCE_NAME_RE = re.compile(r"\s*RESOURCE\s+(\w+)", re.I)
TASK_DECL_RE = re.compile(r"^[^\S\n]*TASK\s+(\w+)\s*\(([^)]*)\)", re.I | re.M)
TASK_PROG_RE = re.compile(r"^[^\S\n]*PROGRAM\s+(?:RETAIN\s+|NON_RETAIN\s+)?(\w+)\s*(?:WITH\s+(\w+)\s*)?:\s*(\w+)", re.I | re.M)


def parse_configuration(project, text, left=None):
    """IEC CONFIGURATION / RESOURCE / TASK blocks: tasks and program instances, plus globals.

    Returns the text with each configuration blanked out (newlines kept, so line numbers stay right),
    so 'PROGRAM inst WITH task : type;' isn't mistaken for a program body. left: a list, given what is not read
    of them (left_over).
    """
    lines = [0, 1]   # up to this offset, this line

    def take(m):
        block = m.group(0)
        if left is not None:
            lines[:] = [m.start(), lines[1] + text.count("\n", lines[0], m.start())]
            rest = CONFIG_STMT_RE.sub(lambda x: taken(x.group(0)), take_sections(mask_nested(block), VAR_KINDS))
            left.extend(left_over(rest, lines[1]))
        tasks = {}
        for tm in TASK_DECL_RE.finditer(st_reader.blank_comments(block)):
            args = dict((k.strip().upper(), v.strip()) for k, v in
                        (a.split(":=", 1) for a in tm.group(2).split(",") if ":=" in a))
            tasks[tm.group(1)] = {"name": tm.group(1), "interval": args.get("INTERVAL"),
                                  "priority": args.get("PRIORITY"), "programs": []}
        for pm in TASK_PROG_RE.finditer(st_reader.blank_comments(block)):
            t = tasks.setdefault(pm.group(2) or "(default)", {"name": pm.group(2) or "(default)", "programs": []})
            t["programs"].append(pm.group(3))
        project["tasks"].extend(compact(t) for t in tasks.values())
        cname = re.match(r"\s*CONFIGURATION\s+(\w+)", block, re.I)
        config = cname.group(1) if cname else "CONFIGURATION"
        # a resource's globals are named with their resource (global:Plant/CPU1), the configuration's own with the
        # configuration: the same name in two resources is two variables
        parts = [(config + "/" + RESOURCE_NAME_RE.match(r.group(0)).group(1), r.group(0)) for r in RESOURCE_RE.finditer(block)]
        parts.append((config, RESOURCE_RE.sub(lambda r: re.sub(r"[^\n]", " ", r.group(0)), block)))
        for where, text_ in parts:
            for _, d in note_unread(project, where, parse_decls(text_)):
                t = dict(d)
                t["scope"] = "global:" + where
                project["tags"].append(t)
        return re.sub(r"[^\n]", " ", block)
    if not CONFIG_RE.search(text):
        return text
    out, pos = [], 0
    for c in CONFIG_RE.finditer(st_reader.blank_comments(text)):   # one commented out is none
        out += [text[pos:c.start()], take(re.compile(r"(?s).*").match(text, c.start(), c.end()))]
        pos = c.end()
    return "".join(out) + text[pos:]


STL_BLOCK_NO_RE = re.compile(r"^([^\S\n]*(?:ORGANIZATION_BLOCK|FUNCTION_BLOCK|FUNCTION|DATA_BLOCK|TYPE)\s+)(OB|FB|FC|DB|UDT)\s+(\d+)\b",
                             re.I | re.M)
STL_LOGIC_KINDS = ("ORGANIZATION_BLOCK", "FUNCTION_BLOCK", "FUNCTION")


def stl_interfaces(starts_text):
    """{BLOCK: {PARAM: section}} for the FBs and FCs of an STL source, so CALL parameters get a direction."""
    out = {}
    for kind, name, chunk, _ in starts_text:
        if kind in ("FUNCTION_BLOCK", "FUNCTION"):
            out[name.upper()] = dict((d["name"].upper(), sec) for sec, d in parse_decls(chunk))
            if kind == "FUNCTION":
                out[name.upper()]["RET_VAL"] = "VAR_OUTPUT"   # a function's return value
    return out


def stl_block(project, entry, name, head_lines, body, interfaces):
    """Code section of an OB/FB/FC in an STL source: networks with their statements and references."""
    head = "\n".join(textsniff_strip(l) for l in head_lines)
    entry["language"] = "STL"
    entry.pop("lines", None)
    if re.search(r"^[^\S\n]*KNOW_HOW_PROTECT\b", head, re.I | re.M):
        entry["protected"] = True
        mark_not_read(project, name, "has the KNOW_HOW_PROTECT block property, so it is treated as know-how "
                                     "protected and its code was not read.")
        return
    local = set()
    for sec in entry.get("interface") or []:
        for m in sec.get("members") or []:
            local.add(m["name"].split(".")[0].upper())
    if entry["kind"] == "function":
        local.add("RET_VAL")
    nets, problems = stl_source.networks(body, interfaces, local, name)
    entry["networks"] = nets
    project["warnings"].extend(problems)


def textsniff_strip(line):
    return stl_source.split_comment(line)[0]


def block_starts(text):
    """The block header matches of IEC / SCL source text. Headers are found outside comments (a comment that says
    "Function Block : Name" is not a block), and a byte-order mark is not text before a header."""
    return list(BLOCK_START_RE.finditer(st_reader.blank_comments(text).replace("\ufeff", " ")))


LEAD_LINE_RE = re.compile(r"[ \t]*(?:\{[^{}\n]*\}|//[^\n]*|\(\*(?:(?!\*\))[^\n])*\*\))?[ \t\r]*\n")


def lead_above(text, pos):
    """The length of the lines just above pos, a line start, that are blank or hold one pragma or comment only."""
    begin = pos
    while begin:
        above = text.rfind("\n", 0, begin - 1) + 1
        if not LEAD_LINE_RE.fullmatch(text, above, begin):
            break
        begin = above
    return pos - begin


def iec_text_chunks(text, starts=None, gaps_out=None, masked=None):
    """[(KIND, name, text, first line)] for each block of IEC / SCL source text; None when it has no block header.
    starts: block_starts(text), when the caller has it already. gaps_out: a list, given each block's gap (below),
    block by block, as (the gap's text, whether the block's text starts with it). masked: st_reader.blank_comments
    (text), when the caller has it already."""
    if starts is None:
        starts = block_starts(text)
    if not starts:
        return None
    out = []
    # each block starts at the start of its header's line (the match can begin at blank lines above it)
    line_starts = [text.rfind("\n", 0, m.start(1)) + 1 for m in starts]
    # A block's gap: everything between the end of the definition before it (its last END_ keyword) and its
    # header, blank lines or not, text after that keyword on its line included. An {attribute} pragma there applies
    # to the block below, however far below it is, and a comment there has no certain owner, so the gap is never
    # part of the block above. A TYPE's text starts with its gap; any
    # other block keeps its text from its header line (line numbers of its code count from there) and is given
    # the gap beside it. Both neighbours count the gap's comments (parse_iec_text), so a change there is found
    # when either is withheld or excluded.
    if masked is None:
        masked = st_reader.blank_comments(text)
    leads = []
    for i, m in enumerate(starts):
        floor = line_starts[i - 1] if i else 0
        ends = list(re.finditer(r"\bEND_[A-Z_]+\b", masked[floor:line_starts[i]], re.I))
        if ends:
            lead = line_starts[i] - (floor + ends[-1].end())
        elif i:   # the block before has no end keyword: the pragma, comment and blank lines just above
            lead = lead_above(text, line_starts[i])
        else:     # the first block: all text above it that is not a declaration (VAR_GLOBAL ... END_VAR)
            lead = line_starts[i]
        leads.append(lead)
    gaps, line_no, counted = [], 1, 0
    for i, m in enumerate(starts):
        begin = line_starts[i]
        line_no += text.count("\n", counted, begin)   # counted from the last block on: linear in the text
        counted = begin
        typ = m.group(1).upper() == "TYPE"
        end = line_starts[i + 1] - leads[i + 1] if i + 1 < len(starts) else len(text)
        chunk = text[begin - (leads[i] if typ else 0):max(end, begin)]
        gaps.append((text[begin - leads[i]:begin], typ))
        out.append((m.group(1).upper(), m.group(2).strip('"'), chunk, line_no))
    if gaps_out is not None:
        gaps_out[:] = gaps
    return out


def block_end(kind, chunk_masked):
    """(end of the header, start of the block's END_ keyword, end of that keyword) in a block's masked text. A
    block that holds others (an FB with methods) has its text up to the first of them, and no END_ of its own."""
    h = BLOCK_START_RE.search(chunk_masked)
    at = h.end() if h else 0
    own = r"|\bEND_%s\b" % kind if kind != "BODY" else ""
    e = re.compile(r"(?im)^[ \t]*END_(?:%s)\b%s" % (BLOCK_KINDS, own)).search(chunk_masked, at)
    if not e:
        return at, len(chunk_masked), len(chunk_masked)
    return at, e.start(), e.end()


def body_parts(chunk, masked, end, first_line):
    """(declaration lines, body lines) of a block's text up to its END_ keyword: the body starts after BEGIN (SCL,
    STL) or after the last END_VAR (IEC), on the same line when code follows there. No declaration lines when it
    has neither: the body then runs from the header."""
    b = re.compile(r"(?im)^[ \t]*BEGIN\b").search(masked, 0, end)
    if b:
        at = b.end()
    else:
        at = max([m.end() for m in re.compile(r"\bEND_VAR\b", re.I).finditer(masked, 0, end)] or [0])
    if at:
        eol = masked.find("\n", at, end)
        rest = masked[at:end if eol < 0 else eol]
        if not rest.strip(LEFT_BLANK):
            at = end if eol < 0 else eol + 1
        else:
            at += len(rest) - len(rest.lstrip(LEFT_BLANK))
    number = first_line + chunk.count("\n", 0, at)
    body = [{"number": number + i, "text": ln.rstrip()} for i, ln in enumerate(chunk[at:end].splitlines())]
    while body and not body[-1]["text"].strip():
        body.pop()
    return chunk[:at].splitlines(), body, at


def parse_iec_text(path_, text, ctx, fmt):
    project = new_project(path_, fmt)
    if fmt == "siemens-stl":
        text = STL_BLOCK_NO_RE.sub(lambda m: m.group(1) + m.group(2).upper() + m.group(3), text)
    left = []   # what no reader takes, listed under not read at the end
    text = parse_configuration(project, text, left)
    opens = []
    search = st_reader.blank_comments(text, opens).replace("\ufeff", " ")    # as block_starts finds the headers
    if not getattr(ctx, "declarations_only", False):
        list_unclosed(project, os.path.basename(path_), text, opens)
    starts = list(BLOCK_START_RE.finditer(search))
    # a global variable list exported as text (VAR_GLOBAL ... END_VAR outside any POU, as CODESYS writes a GVL):
    # its variables are global tags, named after the file
    pre = text[:starts[0].start()] if starts else text
    globals_ = [d for sec, d in note_unread(project, os.path.basename(path_), parse_decls(pre))
                if sec.startswith("VAR_GLOBAL")]
    for d in globals_:
        t = dict(d)
        t["scope"] = "global:" + os.path.splitext(os.path.basename(path_))[0]
        project["tags"].append(t)
    if not starts and globals_:
        list_left_over(project, os.path.basename(path_), left + left_over(take_after(mask_nested(text))))
        return project
    all_masked = mask_nested(text)
    gaps = []
    starts_text = iec_text_chunks(text, starts, gaps, search)
    if starts_text is None:
        project["warnings"].append("No FUNCTION_BLOCK/FUNCTION/PROGRAM/... header found; treated as one body.")
        starts_text = [("BODY", os.path.basename(path_), text, 1)]
    interfaces = stl_interfaces(starts_text) if fmt == "siemens-stl" else {}
    in_unit = UNIT_RE.search(search) if re.search(r"^[^\S\n]*IMPLEMENTATION\b", text, re.I | re.M) else None
    for k, (kind, name, chunk, first_line) in enumerate(starts_text):
        # where the block's text is in the file: a TYPE's starts with its gap, any other at its header's line
        at_header = text.rfind("\n", 0, starts[k].start(1)) + 1 if starts else 0
        gap = gaps[k][0] if gaps else ""
        offset = at_header - (len(gap) if gap and gaps[k][1] else 0)
        chunk_line = first_line - text.count("\n", offset, at_header)
        masked = all_masked[offset:offset + len(chunk)]
        head_end, end, after = block_end(kind, masked)
        if k and gap.strip():    # the first block's: TEXT_BEFORE_NOT_READ
            left += left_over(all_masked[at_header - len(gap):at_header], first_line - gap.count("\n"))
        left += left_over(take_after(masked[after:]), chunk_line + chunk.count("\n", 0, after))
        # the comment lines between this block's end and the block after it have no certain owner: the block
        # after has them (iec_text_chunks), and this block's fingerprint covers them too, so a change there is
        # found when either is withheld or excluded ({pragmas} belong to the block after and are left out)
        nxt = gaps[k + 1][0] if k + 1 < len(gaps) else ""
        tail = re.sub(r"(?m)^[ \t]*(\{[^{}\n]*\}[ \t]*)+\r?$", "", nxt).strip()
        tail = ("\0" + tail) if tail else ""
        # a block other than a TYPE: its gap is beside its text (its fingerprint and its pragmas take it)
        lead = gaps[k][0] if gaps and not gaps[k][1] else ""
        if getattr(ctx, "declarations_only", False) and kind not in ("TYPE", "DATA_BLOCK"):
            if not text_block_safety(project, ctx, kind.lower(), name, chunk, f_prefix=fmt.startswith("siemens"),
                                     tail=tail, lead=lead):
                project["routines"].append({"id": name, "name": name, "kind": kind.lower()})
            continue
        # the block's own text, and what follows its END_ keyword before the next header: a global list there is read
        own = chunk[:end]
        decls = parse_decls(struct_as_var(own) if fmt == "siemens-stl" and kind in ("TYPE", "DATA_BLOCK") else own)
        trailing = [dict(d, scope="global:" + name) for s, d in note_unread(project, name, parse_decls(chunk[after:])) if s.startswith("VAR_GLOBAL")]
        if kind == "TYPE":
            if fmt != "siemens-stl":   # VAR_GLOBAL after the type; the type's own lines are counted by type_entry
                note_unread(project, name, decls)
            entries = type_entries(name, chunk)
            if entries and tail:
                entries[-1]["_source"] = entries[-1]["_source"] + tail
            project["data_types"] += entries
            project["tags"] += trailing   # globals declared after the type, before the next block header
            continue
        if kind == "DATA_BLOCK":
            # STEP 7 Classic writes a DB's variables as STRUCT ... END_STRUCT, with no VAR section
            head = re.split(r"^[^\S\n]*BEGIN\b", own, maxsplit=1, flags=re.M)[0]   # start values follow BEGIN
            inst = INSTANCE_DB_RE.search(st_reader.strip_comments(head))
            if inst and not decls:
                # an instance data block names its function block instead of declaring variables
                project.setdefault("instance_dbs", {})[name] = inst.group(1).strip('"')
            for _, d in note_unread(project, name, decls if decls or decls.unread else parse_decls(struct_as_var(head))):
                t = dict(d)
                t["name"] = '"%s".%s' % (name, d["name"])
                t["scope"] = "db:" + name
                project["tags"].append(t)
            project["tags"] += trailing
            continue
        if text_block_safety(project, ctx, kind.lower(), name, chunk, f_prefix=fmt.startswith("siemens"), tail=tail,
                             lead=lead):
            continue
        note_unread(project, name, decls)
        head_lines, body, body_at = body_parts(chunk, masked, end, chunk_line)
        if kind == "INTERFACE":
            left += left_over(take_header(masked[:end], head_end), chunk_line)
        elif body_at:
            left += left_over(take_header(masked[:body_at], head_end), chunk_line)
        global_decls = [d for s, d in decls if s.startswith("VAR_GLOBAL")]
        for d in global_decls:
            t = dict(d)
            t["scope"] = "global:" + name
            project["tags"].append(t)
        project["tags"] += trailing
        sections = {}
        for s, d in decls:
            if not s.startswith("VAR_GLOBAL"):
                sections.setdefault(s, []).append(d)
        entry = {"id": name, "program": None, "name": name, "kind": kind.lower(),
                 "language": "SCL" if fmt in ("siemens-scl", "siemens-stl") else "ST",
                 "interface": [{"section": s, "members": ms} for s, ms in sections.items()],
                 "lines": body}
        entry.update(decl_meta(lead + ("\n".join(head_lines) if body_at else chunk.split("\n", 1)[0])))
        if kind == "INTERFACE":
            entry.pop("lines", None)
        elif fmt == "siemens-stl" and kind in STL_LOGIC_KINDS:
            stl_block(project, entry, name, head_lines, body, interfaces)
        elif not fmt.startswith("siemens") and any(textsniff.CODESYS23_BODY_RE.match(b["text"]) for b in body):
            m = next(textsniff.CODESYS23_BODY_RE.match(b["text"]) for b in body if textsniff.CODESYS23_BODY_RE.match(b["text"]))
            entry["language"] = m.group(1).upper()
            entry["content_digest"] = text_digest("\n".join(b["text"] for b in body))
            entry.pop("lines", None)
            mark_not_read(project, name, "%s body in a CODESYS V2.3 export (experimental check: the line %s is taken as its start; this layout is not publicly documented): Rungstone does not "
                                         "read this layout, so its logic was not read (not analysed as Structured "
                                         "Text). Check it in the vendor tool." % (entry["language"], m.group(0).strip()))
        elif not fmt.startswith("siemens") and textsniff.is_il_body([b["text"] for b in body]):
            entry["language"] = "IL"
            entry["content_digest"] = text_digest("\n".join(b["text"] for b in body))
            entry.pop("lines", None)
            mark_not_read(project, name, IL_NOT_READ)
        elif textsniff.is_sfc_text("\n".join(b["text"] for b in body)):
            entry["language"] = "SFC"
            entry["content_digest"] = text_digest("\n".join(b["text"] for b in body))
            entry.pop("lines", None)
            mark_not_read(project, name, SFC_TEXT_NOT_READ)
        else:
            # Positive evidence: the body is analysed only when the ST/SCL reader (st_reader, the one simulate.py
            # runs) reads its statements, so a body the reader can read is never refused here.
            body_text = "\n".join(b["text"] for b in body)
            profiled, skipped = body_text, 0
            if not body_at and kind != "BODY":
                # no declarations, so the body runs from the block header: leave the header and its block
                # attribute lines out of the statement count
                rest = [b["text"] for b in body]
                while rest and not rest[0].strip():
                    rest = rest[1:]  # the header match starts at the blank lines before it
                rest = rest[1:]
                while rest and HEADER_ATTR_RE.match(rest[0]):
                    rest = rest[1:]
                profiled, skipped = "\n".join(rest), len(body) - len(rest)
            try:
                known, unknown, samples = st_reader.read_statements(profiled)
                reason = None if st_reader.reads_as_st(profiled) else NOT_ST_NOT_READ % (
                    entry["language"], entry["language"], unknown, known + unknown,
                    "; ".join("'%s'" % x for x in samples))
            except st_reader.NestedTooDeep as e:
                reason = NESTED_NOT_READ % (entry["language"], body[min(skipped + e.where, len(body) - 1)]["number"])
            if reason:
                entry["language"] = "unrecognised"
                entry["content_digest"] = text_digest(body_text)
                entry.pop("lines", None)
                mark_not_read(project, name, reason)
            unended = st_reader.unended_places(profiled)
            if unended:
                shown = ["%s at line %d" % (kw, body[skipped + line]["number"]) for kw, line, _ in unended[:5]]
                mark_not_read(project, "%s unended blocks" % name, UNENDED_NOT_READ % (
                    len(unended), ", ".join(shown) + (" and %d more" % (len(unended) - 5) if len(unended) > 5 else ""),
                    UNENDED_INNER if any(inner for _, _, inner in unended) else ""))
        project["routines"].append(compact(entry))
    if in_unit:   # what the unit itself declares is listed as a whole
        mark_not_read(project, in_unit.group(1), UNIT_NOT_READ)
    elif not getattr(ctx, "declarations_only", False):
        list_left_over(project, os.path.basename(path_), left)
    # Declared blocks against the blocks found: a block whose header has other text before it on its line is
    # not found, and must not leave the file reading as complete.
    ends = {}
    for m in BLOCK_END_RE.finditer(search):
        ends[m.group(1).upper()] = ends.get(m.group(1).upper(), 0) + 1
    heads = {}
    for m in starts:
        heads[m.group(1).upper()] = heads.get(m.group(1).upper(), 0) + 1
    missing = sum(max(0, n - heads.get(k, 0)) for k, n in ends.items())
    lead = ""
    if starts:
        lead = UNIT_RE.sub(" ", search[:search.rfind("\n", 0, starts[0].start(1)) + 1]).strip()
    # A fully parsed leading global list is a declaration, not unread logic.
    # Keep the warning for any extra text or unsupported declaration syntax.
    if globals_ and re.fullmatch(r"(?is)VAR_GLOBAL\s+(?:[a-z_]\w*\s*(?:,\s*[a-z_]\w*\s*)*:\s*[a-z_]\w*\s*"
                                    r"(?::=\s*(?:TRUE|FALSE|[+-]?\d+(?:\.\d+)?)\s*)?;\s*)+END_VAR", lead):
        if len(globals_) == lead.count(";") + lead.count(","):
            lead = ""
    if missing:
        mark_not_read(project, os.path.basename(path_), BLOCKS_MISSING_NOT_READ % missing)
    elif lead:
        first = starts[0].group(2).strip('"')
        if starts[0].group(1).upper() == "TYPE" or any(e.get("name") == first for e in project.get("excluded_safety") or []):
            # the text belongs to the first block (iec_text_chunks), which may be withheld: not quoted
            mark_not_read(project, os.path.basename(path_), TEXT_BEFORE_NOT_READ_UNQUOTED % len(lead))
        else:
            mark_not_read(project, os.path.basename(path_), TEXT_BEFORE_NOT_READ % re.sub(r"\s+", " ", lead)[:60])
    return project


# --------------------------------------------------------------------------
# PLCopen XML
# --------------------------------------------------------------------------

def po_type(var):
    t = kid(var, "type")
    if t is None or not len(t):
        return None
    inner = list(t)[0]
    n = lname(inner)
    if n == "derived":
        return inner.attrib.get("name")
    if n == "array":
        base = po_type_from(kid(inner, "baseType"))
        dims = ",".join("%s..%s" % (d.attrib.get("lower"), d.attrib.get("upper")) for d in kids(inner, "dimension"))
        return "ARRAY[%s] OF %s" % (dims, base)
    if n in ("string", "wstring"):
        return n.upper() + ("[%s]" % inner.attrib["length"] if inner.attrib.get("length") else "")
    if n == "pointer":
        return "POINTER TO %s" % po_type_from(kid(inner, "baseType"))
    return n


def po_type_from(el):
    if el is None or not len(el):
        return None
    inner = list(el)[0]
    return inner.attrib.get("name") if lname(inner) == "derived" else lname(inner)


def po_doc(el):
    d = kid(el, "documentation")
    return text_of(d)


def po_vars(iface):
    sections = []
    if iface is None:
        return sections
    for sec in list(iface):
        n = lname(sec)
        if not n.endswith("Vars"):
            continue
        ms = []
        for v in kids(sec, "variable"):
            ms.append(compact({"name": v.attrib.get("name"), "data_type": po_type(v), "address": v.attrib.get("address"),
                               "description": po_doc(v),
                               "retain": sec.attrib.get("retain") == "true" or sec.attrib.get("persistent") == "true" or None,
                               "persistent": sec.attrib.get("persistent") == "true" or None,
                               "constant": sec.attrib.get("constant") == "true" or None}))
        sections.append({"section": n, "members": ms})
    return sections


def po_body(body):
    """Return (language, lines|networks)."""
    if body is None or not len(body):
        return None, None
    lang_el = list(body)[0]
    lang = lname(lang_el)
    if lang == "addData":
        cfc = [d for d in kids(lang_el, "data") if (d.attrib.get("name") or "").lower().endswith("/cfc")]
        if cfc:
            inner = kids(cfc[0])
            holder = inner[0] if len(inner) == 1 and lname(inner[0]) == "CFC" else cfc[0]
            return "CFC", [gm.plcopen_graph(holder, "CFC")]
        names = sorted(set(d.attrib.get("name") or "?" for d in kids(lang_el, "data")))
        return "addData (%s)" % ", ".join(names) if names else "addData", None
    if lang == "ST":
        txt = text_of(lang_el) or ""
        return lang, [{"number": i + 1, "text": l.rstrip()} for i, l in enumerate(txt.splitlines())]
    if lang == "IL":
        return lang, None
    if lang in ("FBD", "LD", "SFC"):
        extra = []   # macro step bodies: networks of their own, numbered 1.1, 1.2, ...
        main = gm.plcopen_graph(lang_el, lang, 1, extra)
        return lang, [main] + [x for x in extra if x]
    return lang, None


def po_networks(project, graphs, name, program=None):
    """Network entries (text, references, graph) for PLCopen graphs; SFC inline ST bodies become routines."""
    if not graphs or not isinstance(graphs[0], dict) or "nodes" not in graphs[0]:
        return graphs
    nets = graph_networks(project, graphs, name, program, set(), "body", safety_re=PLCOPEN_SAFETY_RE)
    withheld = set(str(n.get("number")) for n in nets if n.get("withheld"))
    for g in graphs:
        if g.get("language") == "SFC" and str(g.get("number")) not in withheld:
            sfc_bodies(project, g, program, name if not program else "%s.%s" % (program, name), PLCOPEN_SAFETY_RE)
    return nets


def po_attributes(el):
    """CODESYS attribute pragmas exported as addData Attributes, rendered as {attribute 'x'}."""
    out = []
    for ad in kids(el, "addData"):
        for a in descendants(ad, "Attribute"):
            n, v = a.attrib.get("Name"), a.attrib.get("Value")
            if n:
                out.append("{attribute '%s'%s}" % (n, " := '%s'" % v if v else ""))
    return sorted(set(out)) or None


def po_codesys_meta(pou, iface):
    """EXTENDS / IMPLEMENTS / pragmas from CODESYS addData (inheritance, attributes, plain-text interface)."""
    meta = {}
    for holder in [x for x in (pou, iface) if x is not None]:
        for ad in kids(holder, "addData"):
            for d in kids(ad, "data"):
                dn = (d.attrib.get("name") or "").lower()
                if dn.endswith("/pouinheritance") or dn.endswith("/interfaceinheritance"):
                    ext = [text_of(e) for e in descendants(d, "Extends") if text_of(e)]
                    imp = [text_of(e) for e in descendants(d, "Implements") if text_of(e)]
                    if ext:
                        meta["extends"] = ext
                    if imp:
                        meta["implements"] = imp
                elif dn.endswith("/interfaceasplaintext"):
                    for k, v in decl_meta(text_of(d) or "").items():
                        if k == "pragmas":
                            meta["pragmas"] = sorted(set(meta.get("pragmas", []) + v))
                        else:
                            meta.setdefault(k, v)
        attrs = po_attributes(holder)
        if attrs:
            meta["pragmas"] = sorted(set(meta.get("pragmas", []) + attrs))
    return meta


def po_plain_text(holder):
    """The plain-text copies of a declaration that CODESYS and TwinCAT write beside its elements: in the addData of
    holder (a POU, a variable list, a section of an interface), or, for a method, as an element of its own."""
    out = [text_of(d) or "" for ad in kids(holder, "addData") for d in kids(ad, "data")
           if (d.attrib.get("name") or "").lower().endswith("/interfaceasplaintext")]
    return out + ([text_of(d) or "" for d in kids(holder, "InterfaceAsPlainText")] if lname(holder) != "data" else [])


PLAIN_DISAGREES = ("The export holds this interface twice, as XML elements and as plain text, and the two do not agree "
                   "(%s). Rungstone lists the variables of the XML elements. Which of the two an import uses is for the "
                   "vendor tool: check it there, or export again.")


def po_check_plain(project, name, iface, holder=None):
    """List an interface as not read when its plain-text copy declares other names or types than its elements do.
    holder: the POU, method or action of the interface. In real exports VAR_STAT is the globalVars of the
    interface, and VAR_INST is in the text only, so that is no disagreement."""
    places = [x for x in [holder, iface] + (list(iface) if iface is not None else []) if x is not None]
    for text in sorted(set(t for x in places for t in po_plain_text(x))):
        decls = parse_decls(text)
        plain = dict((d["name"].upper(), d) for _, d in decls if "." not in d["name"])
        inst = set(d["name"].upper() for sec, d in decls if sec.startswith("VAR_INST"))
        xml = dict(((v.get("name") or "").upper(), v) for s in po_vars(iface) for v in s["members"])

        def simple(d):
            t = (d.get("data_type") or "").upper()
            return t if re.fullmatch(r"[A-Z_]\w*", t) else None
        said = []
        for what, names in (
                ("only in the plain text", [plain[n]["name"] for n in plain if n not in xml and n not in inst]),
                ("only in the elements", [xml[n]["name"] for n in xml if n and n not in plain
                                          and not n.startswith("UML_SC_")]),     # TwinCAT adds it for a UML state chart
                ("of another type", [xml[n]["name"] for n in xml if n in plain and simple(xml[n]) and simple(plain[n])
                                     and simple(xml[n]) != simple(plain[n])])):
            if names:
                said.append("%s: %s%s" % (what, ", ".join("`%s`" % n for n in names[:8]),
                                          " and %d more" % (len(names) - 8) if len(names) > 8 else ""))
        if said:
            mark_not_read(project, "%s plain-text interface" % name, PLAIN_DISAGREES % "; ".join(said))
        note_unread(project, "%s plain-text interface" % name, decls)


def po_global_containers(root):
    """{id(globalVars element): the scope name of its variables}. A named list (a CODESYS GVL, which CODESYS
    exports inside a resource's addData) is its name, the name code qualifies its variables with (GVL_IO.bPump).
    A nameless list is the configuration and resource it is declared in, joined with "/" (Plant/CPU1, or Plant for
    the configuration's own globals): the same name in two resources is two variables. "" for a nameless list
    outside any configuration. A list name the file uses in more than one place gets that place before it
    (Plant/CPU1/GVL_Cell and Plant/CPU2/GVL_Cell): two lists are never one."""
    found = []

    def walk(el, where):
        n = lname(el)
        if n in ("configuration", "resource"):
            where = where + [el.attrib.get("name") or "(unnamed %s)" % n]
        elif n == "globalVars":
            found.append((el, el.attrib.get("name"), "/".join(where)))
        for c in el:
            if isinstance(c.tag, str):
                walk(c, where)
    walk(root, [])
    places_of = {}
    for _, name, where in found:
        if name:
            places_of.setdefault(name, set()).add(where)
    out = {}
    for el, name, where in found:
        if not name:
            out[id(el)] = where
        elif len(places_of[name]) > 1 and where:
            out[id(el)] = where + "/" + name
        else:
            out[id(el)] = name
    return out


def po_global_places(root):
    """{id(globalVars element): where the list is, in full}: its configuration and resource, then its name when it
    has one (Plant/CPU1/GVL_Cell), whatever other lists the file holds. A list's identity across two versions: the
    name po_global_containers gives depends on whether another list of that name is in the same file, so a list
    keeps this place when a list of its name is added or removed elsewhere (diff_exports matches by it)."""
    out = {}

    def walk(el, where):
        n = lname(el)
        if n in ("configuration", "resource"):
            where = where + [el.attrib.get("name") or "(unnamed %s)" % n]
        elif n == "globalVars":
            out[id(el)] = "/".join(where + ([el.attrib["name"]] if el.attrib.get("name") else []))
        for c in el:
            if isinstance(c.tag, str):
                walk(c, where)
    walk(root, [])
    return out


# the last four are read wherever they are in the file
PO_ANY = {"addData", "documentation", "globalVars", "pou", "dataType", "task"}
PO_KNOWN = {"project": {"fileHeader", "contentHeader", "types", "instances"}, "types": {"dataTypes", "pous"},
            "instances": {"configurations"}, "configurations": {"configuration"},
            "configuration": {"resource", "globalVars"}, "resource": {"task", "globalVars"}, "task": {"pouInstance"},
            "pou": {"interface", "body", "actions", "transitions"},
            "interface": {"returnType", "inputVars", "outputVars", "inOutVars", "localVars", "tempVars", "externalVars",
                          "globalVars"}}


def po_left_over(project, root, bodies, withheld):
    """What parse_plcopen does not take, as entries under not read: a part it does not know, and a body with code
    in it that it did not read (a second body, a body in vendor data). bodies: ids of the body elements read; withheld: of
    the POUs withheld as safety-related, which are listed as such."""
    def walk(el, where, vendor):
        if id(el) in withheld:
            return
        n = lname(el)
        if n == "body":
            if id(el) not in bodies and len(el):
                mark_not_read(project, "%s <body>" % where, PART_NOT_READ % ("body", "further or vendor data"))
            return
        name = el.attrib.get("name")
        if name and n != "data":
            where = "%s.%s" % (where, name) if where else name
        if n in PO_KNOWN and not vendor:
            list_unknown_parts(project, where or n, el, PO_KNOWN[n] | PO_ANY)
        for c in el:
            if isinstance(c.tag, str):
                walk(c, where, vendor or n == "data")
    walk(root, "", False)


def parse_plcopen(path_, root, ctx):
    project = new_project(path_, "plcopen-xml")
    hdr = kid(root, "fileHeader")
    ch = kid(root, "contentHeader")
    project["target"] = compact({"product": hdr.attrib.get("productName") if hdr is not None else None,
                                 "name": ch.attrib.get("name") if ch is not None else None})
    for dt in descendants(root, "dataType"):
        bt = kid(dt, "baseType")
        members = []
        if bt is not None:
            for v in descendants(bt, "variable"):
                members.append(compact({"name": v.attrib.get("name"), "data_type": po_type(v), "description": po_doc(v)}))
        bk = lname(list(bt)[0]) if bt is not None and len(bt) else None
        bk = {"struct": "struct", "union": "union", "enum": "enum"}.get(bk, "alias" if bk else None)
        values = [[v.attrib.get("name"), v.attrib.get("value")] for v in descendants(list(bt)[0], "value")
                  if v.attrib.get("name")] if bk == "enum" else None
        e = compact({"name": dt.attrib.get("name"), "kind": bk, "members": members, "values": values,
                     "description": po_doc(dt), "pragmas": po_attributes(dt)})
        if ctx.facts:
            project.setdefault("_rest", {})["data type", dt.attrib.get("name")] = export_facts.digest(dt)
        e["_source"] = dt   # withhold_safety_types: the whole element, and every type it names
        e["_refs"] = sorted(set(n for m in members for n in type_names(m.get("data_type"))) |
                            set(n for x in descendants(dt, "derived") for n in type_names(x.attrib.get("name"))))
        project["data_types"].append(e)

    bodies, withheld = [], []   # the body elements read, the POUs withheld (po_left_over)
    for pou in descendants(root, "pou"):
        name = pou.attrib.get("name")
        ptype = pou.attrib.get("pouType")
        iface = kid(pou, "interface")
        raw = ET.tostring(pou, encoding="unicode")
        if text_block_safety(project, ctx, "pou", name, raw, f_prefix=False, element=pou):  # PLCopen XML: CODESYS-family, F_ is an ordinary prefix
            withheld.append(pou)
            continue
        po_check_plain(project, name, iface, pou)
        bodies.append(kid(pou, "body"))
        lang, content = po_body(kid(pou, "body"))
        entry = {"id": name, "program": None, "name": name, "kind": ptype, "language": lang,
                 "description": po_doc(pou), "interface": [s for s in po_vars(iface) if s["members"]]}
        entry.update(po_codesys_meta(pou, iface))
        if ctx.facts:
            entry["_facts"] = export_facts.plcopen_pou(pou)
        if lang == "ST":
            entry["lines"] = content
        elif content:
            entry["networks"] = po_networks(project, content, name)
        if lang not in (None, "ST"):
            entry["content_digest"] = content_digest(kid(pou, "body"))
        project["routines"].append(compact(entry))
        # CODESYS properties: Get/Set accessors
        for prop in descendants(pou, "Property"):
            for acc_name in ("GetAccessor", "SetAccessor"):
                acc = kid(prop, acc_name)
                if acc is None:
                    continue
                slang, scontent = po_body(kid(acc, "body"))
                bodies.append(kid(acc, "body"))
                sid = "%s.%s.%s" % (name, prop.attrib.get("name"), acc_name[:3])
                se = {"id": sid, "program": name, "name": "%s.%s" % (prop.attrib.get("name"), acc_name[:3]),
                      "kind": "property", "language": slang}
                if slang == "ST":
                    se["lines"] = scontent
                project["routines"].append(compact(se))
        # actions, transitions, CODESYS methods
        for sub_name in ("action", "transition", "Method", "method"):
            for sub in descendants(pou, sub_name):
                b = kid(sub, "body")
                if b is None or sub.attrib.get("name") is None:
                    continue
                po_check_plain(project, "%s.%s" % (name, sub.attrib["name"]), kid(sub, "interface"), sub)
                slang, scontent = po_body(b)
                bodies.append(b)
                sid = "%s.%s" % (name, sub.attrib.get("name"))
                se = {"id": sid, "program": name, "name": sub.attrib.get("name"), "kind": sub_name.lower(), "language": slang}
                if sub_name in ("Method", "method"):
                    se.update(po_codesys_meta(sub, kid(sub, "interface")))
                    se.pop("header", None)
                if slang == "ST":
                    se["lines"] = scontent
                elif scontent:
                    se["networks"] = po_networks(project, scontent, sub.attrib.get("name"), name)
                if slang not in (None, "ST"):
                    se["content_digest"] = content_digest(b)
                project["routines"].append(compact(se))

    # CODESYS interfaces (INTERFACE objects) live in vendor addData, outside <pous>
    for itf in descendants(root, "Interface"):
        if not itf.attrib.get("name"):
            continue
        meta = po_codesys_meta(itf, kid(itf, "interface"))
        methods = sorted(m.attrib.get("name") for m in descendants(itf, "Method") if m.attrib.get("name"))
        project["routines"].append(compact({"id": itf.attrib["name"], "program": None, "name": itf.attrib["name"],
                                            "kind": "interface", "methods": methods, "extends": meta.get("extends")}))
    if ctx.facts:
        project.setdefault("_rest", {})["the export's part outside its blocks and types", None] = export_facts.digest(
            *[c for c in list(root) if lname(c) not in ("fileHeader", "contentHeader", "types")])
    places = po_global_containers(root)
    full = po_global_places(root)
    for gv in descendants(root, "globalVars"):
        # a variable of a configuration or resource is named with it (global:Plant/CPU1): the same name in two
        # resources is two variables, never one
        scope = "global:" + places[id(gv)] if places.get(id(gv)) else "global"
        # where the list is in full, when its scope name leaves part of that out (a named list in a resource)
        place = full.get(id(gv)) if full.get(id(gv)) and full.get(id(gv)) != places.get(id(gv)) else None
        gv_attrs = po_attributes(gv)
        if ctx.facts:
            lists = project.setdefault("_rest", {})
            key = ("global variable list", places.get(id(gv)) or "(no name)")
            lists[key] = lists.get(key, "") + export_facts.digest(gv)
        for v in kids(gv, "variable"):
            project["tags"].append(compact({"name": v.attrib.get("name"), "scope": scope, "place": place,
                                            "data_type": po_type(v),
                                            "address": v.attrib.get("address"), "description": po_doc(v),
                                            "retain": gv.attrib.get("retain") == "true" or gv.attrib.get("persistent") == "true" or None,
                                            "persistent": gv.attrib.get("persistent") == "true" or None,
                                            "constant": gv.attrib.get("constant") == "true" or None,
                                            "pragmas": gv_attrs}))
    for task in descendants(root, "task"):
        progs = [x for x in (pi.attrib.get("typeName") or pi.attrib.get("name") for pi in descendants(task, "pouInstance")) if x]
        project["tasks"].append(compact({"name": task.attrib.get("name"), "interval": task.attrib.get("interval"),
                                         "priority": task.attrib.get("priority"), "programs": progs}))
    po_left_over(project, root, set(id(b) for b in bodies), set(id(p) for p in withheld))
    return project


# --------------------------------------------------------------------------
# IEC 61499 function block types (.fbt: Eclipse 4diac, IEC 61499-2 XML)
# --------------------------------------------------------------------------

def st61499_lines(st_el):
    """ST algorithm text without the ALGORITHM name ... END_ALGORITHM wrapper, with original line numbers."""
    txt = (text_of(st_el) if st_el is not None else None) or (st_el.attrib.get("Text") if st_el is not None else "") or ""
    raw = txt.splitlines()
    out = []
    for i, l in enumerate(raw, 1):
        if re.match(r"^\s*(ALGORITHM\s+\w+|END_ALGORITHM)\s*$", l, re.I):
            continue
        out.append({"number": i, "text": l.rstrip()})
    while out and not out[0]["text"].strip():
        out.pop(0)
    while out and not out[-1]["text"].strip():
        out.pop()
    return out


def parse_61499(path_, root, ctx):
    project = new_project(path_, "iec61499-fbt")
    name = root.attrib.get("Name")
    iface = kid(root, "InterfaceList")
    events, sections = [], []
    for kind, tag in (("event_input", "EventInputs"), ("event_output", "EventOutputs")):
        el = kid(iface, tag) if iface is not None else None
        for e in kids(el, "Event") if el is not None else []:
            events.append(compact({"name": e.attrib.get("Name"), "kind": kind, "type": e.attrib.get("Type"),
                                   "with": [w.attrib.get("Var") for w in kids(e, "With")]}))
    for sec_name, tag in (("VAR_INPUT", "InputVars"), ("VAR_OUTPUT", "OutputVars"), ("VAR_IN_OUT", "InOutVars")):
        el = kid(iface, tag) if iface is not None else None
        ms = [compact({"name": v.attrib.get("Name"), "data_type": v.attrib.get("Type"), "description": v.attrib.get("Comment")})
              for v in kids(el, "VarDeclaration")] if el is not None else []
        if ms:
            sections.append({"section": sec_name, "members": ms})
    body = kid(root, "BasicFB") or kid(root, "SimpleFB")
    raw = ET.tostring(root, encoding="unicode")
    # 4diac names the IEC 61131-3 functions it wraps F_<NAME> (F_ADD, F_NOT_BOOL), so in IEC 61499 the F_ prefix is
    # not taken as a safety name; the other safety names still apply to the rest of the name
    plain = name[2:] if (name or "")[:2].upper() == "F_" else name
    if text_block_safety(project, ctx, "fbtype", plain, raw):
        project["excluded_safety"][-1]["name"] = name
        return project
    if body is not None:
        iv = kid(body, "InternalVars")
        if iv is not None:
            sections.append({"section": "VAR", "members": [
                compact({"name": v.attrib.get("Name"), "data_type": v.attrib.get("Type"), "description": v.attrib.get("Comment")})
                for v in kids(iv, "VarDeclaration")]})
        ecc = kid(body, "ECC")
        states = []
        if ecc is not None:
            for st in kids(ecc, "ECState"):
                states.append(compact({"name": st.attrib.get("Name"), "actions": [
                    compact({"algorithm": a.attrib.get("Algorithm"), "output": a.attrib.get("Output")}) for a in kids(st, "ECAction")]}))
            trans = [compact({"source": t.attrib.get("Source"), "destination": t.attrib.get("Destination"),
                              "condition": t.attrib.get("Condition")}) for t in kids(ecc, "ECTransition")]
        else:
            trans = []
        project["routines"].append(compact({"id": name, "program": None, "name": name,
                                            "kind": "function_block", "language": "61499-" + lname(body),
                                            "interface": sections, "events": events,
                                            "ecc": compact({"states": states, "transitions": trans})}))
        for alg in kids(body, "Algorithm"):
            project["routines"].append(compact({"id": "%s.%s" % (name, alg.attrib.get("Name")), "program": name,
                                                "name": alg.attrib.get("Name"), "kind": "algorithm", "language": "ST",
                                                "lines": st61499_lines(kid(alg, "ST"))}))
            list_unknown_parts(project, "%s.%s" % (name, alg.attrib.get("Name")), alg, {"ST"})
        list_unknown_parts(project, name, body, {"InternalVars", "ECC", "Algorithm", "Attribute"})
    else:
        net = kid(root, "FBNetwork")
        entry = {"id": name, "program": None, "name": name, "kind": "composite" if net is not None else "service",
                 "language": "61499-FBNetwork" if net is not None else None, "interface": sections, "events": events}
        if net is not None:
            fbs = ["%s : %s" % (f.attrib.get("Name"), f.attrib.get("Type")) for f in kids(net, "FB")]
            conns = []
            for grp in ("EventConnections", "DataConnections"):
                el = kid(net, grp)
                for c in kids(el, "Connection") if el is not None else []:
                    conns.append("%s -> %s" % (c.attrib.get("Source"), c.attrib.get("Destination")))
            entry["networks"] = [{"number": 1, "text": "FBs: %s. Connections: %s" % ("; ".join(fbs), "; ".join(conns)),
                                  "summarized": True}]
        project["routines"].append(compact(entry))
    return project


# --------------------------------------------------------------------------
# Beckhoff TwinCAT native (.TcPOU / .TcGVL / .TcDUT)
# --------------------------------------------------------------------------

def member_signature(decl):
    """One line for a METHOD or PROPERTY declaration: its header and its parameters, comments left out."""
    body = strip_comments(protect_nested(decl or ""))
    head = next((" ".join(l.split()) for l in body.splitlines() if l.strip()), "")
    params = ["%s %s : %s" % (sec, d.get("name"), d.get("data_type")) for sec, d in parse_decls(body)]
    return head + (" (%s)" % "; ".join(params) if params else "")


def twincat_itf_members(obj):
    """'METHOD name' / 'PROPERTY name' -> signature for the methods and properties of a TwinCAT interface. A
    property also records which accessors (Get, Set) it has."""
    out = {}
    for m in kids(obj, "Method"):
        if m.attrib.get("Name"):
            out["METHOD " + m.attrib["Name"]] = member_signature(text_of(kid(m, "Declaration")))
    for p in kids(obj, "Property"):
        if p.attrib.get("Name"):
            acc = [a for a in ("Get", "Set") if kid(p, a) is not None]
            out["PROPERTY " + p.attrib["Name"]] = member_signature(text_of(kid(p, "Declaration"))) + \
                (" [%s]" % ", ".join(acc) if acc else "")
    return out


# What a TwinCAT implementation element holds, and how much of it is read. ST is text and read in full. The
# graphical editors save a serialized object archive (XmlArchive) whose element meaning Beckhoff does not
# publish, so nothing in it is read or guessed: each one becomes a gap on its POU, method, action or property.
TC_READ = {"ST": "full",
           "NWL": "not read",
           "CFC": "not read",
           "UML": "not read",
           "SFC": "partly: the chart is not read; step actions and transitions kept as their own Action and "
                  "Transition objects are read when written in ST"}
TC_POU_PARTS = {"Method", "Action", "Transition", "Property"}
TC_POU_NOISE = {"Declaration", "Implementation", "LineIds", "ObjectProperties"}


def tc_not_read(project, where, what):
    """Record a part of a TwinCAT object that is not read, so it is never left out silently."""
    msg = "%s: %s" % (where, what)
    if msg not in project["warnings"]:
        project["warnings"].append(msg)


def parse_twincat(path_, root, ctx):
    project = new_project(path_, "beckhoff-twincat")
    langs = {}
    for obj in list(root):
        kind = lname(obj)
        name = obj.attrib.get("Name")
        decl = text_of(kid(obj, "Declaration")) or ""
        if kind == "GVL":
            list_declaration(project, name, decl)
            list_unknown_parts(project, name, obj, TC_POU_NOISE)
            for s, d in note_unread(project, name, parse_decls(decl)):
                t = dict(d)
                t["scope"] = "global:" + name
                project["tags"].append(t)
            continue
        if kind == "DUT":
            project["data_types"] += type_entries(name, decl)
            continue
        if kind == "Itf":
            meta = decl_meta(decl)
            methods = sorted(m.attrib.get("Name") for m in kids(obj, "Method") if m.attrib.get("Name"))
            props = sorted(m.attrib.get("Name") for m in kids(obj, "Property") if m.attrib.get("Name"))
            project["routines"].append(compact({"id": name, "program": None, "name": name, "kind": "interface",
                                                "methods": methods, "properties": props,
                                                "extends": meta.get("extends"),
                                                "members_sig": twincat_itf_members(obj)}))
            for m in kids(obj, "Method") + kids(obj, "Property"):
                note_unread(project, "%s.%s" % (name, m.attrib.get("Name")),
                            parse_decls(strip_comments(protect_nested(text_of(kid(m, "Declaration")) or ""))))
            continue
        if kind == "Task":
            project["tasks"].append(twincat_tto_task(obj))
            continue
        if kind != "POU":
            tc_not_read(project, name or os.path.basename(path_),
                        "TwinCAT <%s> object, not read (Rungstone reads POUs, methods, properties, actions, "
                        "transitions, GVLs, DUTs, interfaces and tasks)" % kind)
            if kind != "Visu":   # a visualization is a screen, no logic: named in the warnings (and by the project)
                mark_not_read(project, "%s <%s>" % (name or os.path.basename(path_), kind),
                              PART_NOT_READ % (kind, lname(root)))
            continue
        raw = ET.tostring(obj, encoding="unicode")
        if text_block_safety(project, ctx, "pou", name, raw, f_prefix=False, element=obj):  # TwinCAT: F_ is the ordinary function prefix
            continue

        def add(el, rid, sub_kind, prop_type=None):
            impl = kid(el, "Implementation")
            d = text_of(kid(el, "Declaration")) or ""
            list_declaration(project, rid, d)
            if len(kids(el, "Implementation")) > 1:
                mark_not_read(project, "%s <Implementation>" % rid, PART_NOT_READ % ("Implementation", "a second one"))
            sections = {}
            for s, dd in note_unread(project, rid, parse_decls(d)):
                sections.setdefault(s, []).append(dd)
            e = {"id": rid, "program": name if rid != name else None, "name": el.attrib.get("Name"), "kind": sub_kind,
                 "interface": [{"section": s, "members": ms} for s, ms in sections.items()]}
            e.update(decl_meta(d))
            if rid != name:
                e.pop("header", None)
            if prop_type:
                e["property_type"] = prop_type
            bodies = list(impl) if impl is not None else []
            st = kid(impl, "ST") if impl is not None else None
            if st is not None:
                e["language"] = "ST"
                e["lines"] = [{"number": i + 1, "text": l.rstrip()} for i, l in enumerate((text_of(st) or "").splitlines())]
                langs["ST"] = TC_READ["ST"]
            elif bodies:
                lang = lname(bodies[0])
                e["language"] = lang
                e["content_digest"] = content_digest(impl)
                if lang in TC_READ:
                    gap = gm.twincat_gap(lang)
                    langs[lang] = TC_READ[lang]
                else:
                    gap = ("implementation element <%s> is not one Rungstone knows (ST, NWL, SFC, CFC, UML); nothing "
                           "in it is read." % lang)
                    langs[lang] = "not read"
                e["graph_gaps"] = [gap]
                tc_not_read(project, rid, gap)
            used = st if st is not None else (bodies[0] if bodies else None)
            for extra in bodies:
                if extra is not used:
                    tc_not_read(project, rid, "further implementation element <%s>, not read" % lname(extra))
                    mark_not_read(project, "%s <%s>" % (rid, lname(extra)), PART_NOT_READ % (lname(extra), "Implementation"))
            project["routines"].append(compact(e))

        m = re.search(r"^[^\S\n]*(FUNCTION_BLOCK|FUNCTION|PROGRAM)", decl, re.I | re.M)
        add(obj, name, m.group(1).lower() if m else "pou")
        for sub in list(obj):
            sk = lname(sub)
            if sk in ("Method", "Action", "Transition"):
                add(sub, "%s.%s" % (name, sub.attrib.get("Name")), sk.lower())
            elif sk == "Property":
                pdecl = text_of(kid(sub, "Declaration")) or ""
                pm = re.search(r"^[^\S\n]*PROPERTY\b[^:\n]*:\s*([^;\n/]+)", pdecl, re.I | re.M)
                accessors = kids(sub, "Get") + kids(sub, "Set")
                for acc in accessors:
                    acc.attrib.setdefault("Name", "%s.%s" % (sub.attrib.get("Name"), lname(acc)))
                    add(acc, "%s.%s.%s" % (name, sub.attrib.get("Name"), lname(acc)), "property",
                        pm.group(1).strip() if pm else None)
                for other in list(sub):
                    if lname(other) not in ("Get", "Set") and lname(other) not in TC_POU_NOISE:
                        tc_not_read(project, "%s.%s" % (name, sub.attrib.get("Name")),
                                    "property part <%s>, not read" % lname(other))
                        mark_not_read(project, "%s.%s <%s>" % (name, sub.attrib.get("Name"), lname(other)),
                                      PART_NOT_READ % (lname(other), "Property"))
            elif sk == "Folder" and not len(sub):
                continue   # an editor folder: groups methods in the tree, holds no code
            elif sk not in TC_POU_NOISE:
                tc_not_read(project, name, "POU part <%s>, not read" % sk)
                mark_not_read(project, "%s <%s>" % (name, sk), PART_NOT_READ % (sk, "POU"))
    if langs:
        project["language_support"] = dict(sorted(langs.items()))
    return project


GUID_VALUE_RE = re.compile(r"^\{?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}?$")
DIGEST_SKIP_ELEMENTS = {"LineIds", "LineId", "ObjectProperties"}
DIGEST_SKIP_ATTRS = {"Id", "Guid", "GUID", "ObjectId", "creationDateTime", "modificationDateTime"}


def content_digest(el, exact=False):
    """sha256 (first 16 hex) of an XML subtree's real content: element names, attributes and text, in
    document order, without line-id tables, GUIDs and timestamps (they change on every save). Used for
    implementations Rungstone cannot show as text (LD/FBD/SFC/CFC), so that any change to them is seen.
    exact: text is taken as written (only whitespace-only text between elements is left out), not folded."""
    import hashlib
    h = hashlib.sha256()

    def walk(e):
        n = lname(e)
        if n in DIGEST_SKIP_ELEMENTS:
            return
        h.update(("<%s" % n).encode("utf-8"))
        for k in sorted(e.attrib):
            v = e.attrib[k]
            kn = k.split("}", 1)[-1]
            if kn in DIGEST_SKIP_ATTRS or GUID_VALUE_RE.match(v or ""):
                continue
            h.update((" %s=%s" % (kn, v)).encode("utf-8"))
        if exact:
            text = e.text or ""
            h.update((">%d:" % len(text) + (text if text.strip() or not len(e) else "")).encode("utf-8"))
        else:
            h.update((">" + " ".join((e.text or "").split())).encode("utf-8"))
        for c in list(e):
            walk(c)
            if exact:
                tail = c.tail or "" if (c.tail or "").strip() else ""
                h.update(("~%d:" % len(tail) + tail).encode("utf-8"))
            else:
                h.update(" ".join((c.tail or "").split()).encode("utf-8"))
        h.update(("</%s>" % n).encode("utf-8"))
    walk(el)
    return h.hexdigest()[:16]


def twincat_tto_task(obj):
    """A PLC task object (.TcTTO): cycle time in microseconds, priority, the POUs it calls."""
    ct = text_of(kid(obj, "CycleTime"))
    calls = [text_of(kid(pc, "Name")) for pc in kids(obj, "PouCall")]
    interval = ("%g ms" % (int(ct) / 1000.0)) if ct and ct.isdigit() else ct
    return compact({"name": obj.attrib.get("Name"), "interval": interval, "priority": text_of(kid(obj, "Priority")),
                    "programs": [c for c in calls if c], "source": "PLC task object"})


def twincat_side(name):
    """Split a mapping owner + variable path into (is_plc, readable path)."""
    parts = [p for p in (name or "").split("^") if p]
    is_plc = bool(parts) and parts[0] == "TIPC"
    if parts and parts[0] in ("TIPC", "TIID", "TIRT", "TINC", "TIXC"):
        parts = parts[1:]
    return is_plc, "/".join(parts)


def parse_twincat_system(path_, root, ctx):
    """TwinCAT system manager XML (.tsproj, or an .xti item): real-time tasks and I/O mapping links.

    Only names, cycle settings and which PLC variable is linked to which device channel are kept.
    CycleTime in the system manager is in units of 100 ns.
    """
    project = new_project(path_, "beckhoff-twincat-system")
    for t in descendants(root, "Task"):
        name = text_of(kid(t, "Name")) or t.attrib.get("Name")
        ct = t.attrib.get("CycleTime")
        if not name:
            continue
        interval = None
        if ct and ct.isdigit():
            interval = ("%g ms" % (int(ct) / 10000.0)) if int(ct) % 10 == 0 else "%s x 100 ns" % ct
        project["tasks"].append(compact({"name": name, "interval": interval, "priority": t.attrib.get("Priority"),
                                         "source": "real-time task"}))
    for oa in descendants(root, "OwnerA"):
        a_plc, a_path = twincat_side(oa.attrib.get("Name"))
        for ob in kids(oa, "OwnerB"):
            b_plc, b_path = twincat_side(ob.attrib.get("Name"))
            for ln in kids(ob, "Link"):
                va, vb = ln.attrib.get("VarA") or "", ln.attrib.get("VarB") or ""
                plc_owner, dev_owner = a_path, b_path
                if b_plc and not a_plc:
                    plc_owner, dev_owner, va, vb = b_path, a_path, vb, va
                image, _, var = va.rpartition("^")
                device = "/".join(p for p in [dev_owner] + vb.split("^") if p)
                direction = "input" if "input" in image.lower() else "output" if "output" in image.lower() else None
                project["io_links"].append(compact({"plc": var, "image": image or None, "device": device,
                                                    "direction": direction, "owner": plc_owner}))
    # a TwinSAFE project the system project references (its folder sits beside the PLC project): named as excluded
    # here too, so it is reported even when its folder is not part of the input
    for pr_el in descendants(root, "Project"):
        ref = pr_el.attrib.get("PrjFilePath") or ""
        if ref.lower().endswith(".splcproj"):
            exclude(project, "project", ref, "TwinSAFE project referenced by the system project; not read",
                    "vendor-flagged")
    if not project["tasks"] and not project["io_links"] and not project["excluded_safety"]:
        project["warnings"].append("%s: no tasks or I/O mapping links found." % os.path.basename(path_))
    return project


# --------------------------------------------------------------------------
# TwinCAT PLC project file (.plcproj): which object files are part of the project, and its libraries
# --------------------------------------------------------------------------

# TwinCAT PLC object files Rungstone reads, and ones it recognises but does not read (reported, never dropped).
# The not-read list is the PLC object types Beckhoff's source control page names ("Project Files", TE1000);
# any other type a .plcproj lists for compilation is reported as a type not known to Rungstone.
TC_READ_EXT = (".tcpou", ".tcgvl", ".tcdut", ".tcio", ".tctto")
TC_NOT_READ_EXT = {".tcvis": "visualization", ".tcvmo": "visualization manager", ".tcgtlo": "global text list",
                   # seen in real projects (an independent run over 16 public TwinCAT 3 projects), not in that page:
                   # named by their type only, never read
                   ".tctlo": "text list", ".tcipo": "image pool", ".tctleo": "TwinCAT object (.TcTLEO)",
                   ".tccd": "TwinCAT object (.TcCD)"}
TC_OBJECT_EXT = TC_READ_EXT + tuple(TC_NOT_READ_EXT)
# Files read in folder mode, and folders never searched: Rungstone's own state and translations, TwinCAT build
# output and library caches, tool folders
PLC_EXT = (".l5x", ".xml", ".scl", ".st", ".exp", ".db", ".udt", ".tsproj", ".xti", ".fbt", ".rll", ".lad",
           ".awl", ".l5k", ".il", ".plcproj", ".splcproj") + TC_OBJECT_EXT
# A TwinSAFE project (.splcproj) sits in its own folder, usually next to the PLC project, with its safety logic
# (.sal) and target configuration (TargetSystemConfig.xml and the like). The whole folder is safety logic: the
# .splcproj stands for it and is reported as excluded; nothing else in that folder is read.
TWINSAFE_EXT = (".splcproj", ".sal", ".tsc")
SKIP_DIRS = {".git", ".rungstone", "_Boot", "_CompileInfo", "_Libraries", "__pycache__", "node_modules"}
PLCPROJ_LIB_ITEMS = {"PlaceholderReference": "placeholder", "LibraryReference": "library"}


def msbuild_path(include):
    """An MSBuild item path (backslashes, %XX escapes) as a relative path with forward slashes."""
    p = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), include or "")
    return p.replace("\\", "/").strip()


def file_fingerprint(path_):
    """sha256 of a file's bytes, first 16 hex digits: tells whether excluded content changed, nothing more."""
    h = hashlib.sha256()
    with open(path_, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def walk_files(folder):
    """Every file under folder, sorted, outside SKIP_DIRS."""
    out = []
    for dp, dns, fns in os.walk(folder):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
        out += [os.path.join(dp, f) for f in sorted(fns)]
    return out


def plcproj_listing(path_, root):
    """(files listed, libraries) from a .plcproj. files: [(relative path, item kind)]."""
    files, libs, pinned = [], [], {}
    for group in kids(root, "ItemGroup"):
        for item in list(group):
            k = lname(item)
            inc = item.attrib.get("Include")
            if k == "PlaceholderResolution":
                pinned[inc] = text_of(kid(item, "Resolution"))
            elif k in PLCPROJ_LIB_ITEMS:
                libs.append(compact({"name": inc, "kind": PLCPROJ_LIB_ITEMS[k],
                                     "resolution": text_of(kid(item, "DefaultResolution")),
                                     "namespace": text_of(kid(item, "Namespace")),
                                     "parameters": plcproj_lib_parameters(item) or None}))
            elif inc is not None:
                # an Include may hold several paths separated by ";" (escaped ones are %3B) and wildcards
                for part in inc.split(";"):
                    if part.strip():
                        files.append((msbuild_path(part), k))
    for lib in libs:
        if pinned.get(lib["name"]):
            lib["resolution_set"] = pinned.pop(lib["name"])
    for name, res in sorted(pinned.items()):   # a resolution for a placeholder the file does not list
        libs.append(compact({"name": name, "kind": "placeholder resolution", "resolution_set": res}))
    return files, libs


def plcproj_lib_parameters(item):
    """Library parameters set in the project ({"List.Key": value}): they change what the library compiles to
    (array sizes, limits), so a change to one is a change to the program."""
    out = {}
    for params in kids(item, "Parameters"):
        for prm in kids(params, "Parameter"):
            key = text_of(kid(prm, "Key"))
            if not key:
                continue
            ln = prm.attrib.get("ListName")
            out["%s.%s" % (ln, key) if ln else key] = text_of(kid(prm, "Value")) or ""
    return out


def plcproj_settings(root):
    """(compiler defines, {setting: value}) from a .plcproj. Compiler defines switch {IF defined(...)} code in
    and out. The other settings are the PropertyGroup values and the ProjectExtensions block (project options;
    compared by a fingerprint of its content, so a change is named but not shown)."""
    defines, settings = [], {}
    for pg in kids(root, "PropertyGroup"):
        cond = pg.attrib.get("Condition")
        for el in list(pg):
            k = lname(el)
            if k == "CompilerDefines":
                defines += [d.strip() for d in re.split(r"[,;]", text_of(el) or "") if d.strip()]
                continue
            key = "%s [%s]" % (k, cond.strip()) if cond else k
            settings[key] = (text_of(el) or "").strip()
    ext = kid(root, "ProjectExtensions")
    if ext is not None:
        raw = re.sub(r"\s+", " ", ET.tostring(ext, encoding="unicode"))
        settings["ProjectExtensions (project options)"] = "fingerprint " + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return sorted(set(defines)), settings


def plcproj_listed(text):
    """Lowercased relative paths (forward slashes) a .plcproj's text lists, or None when it is not a project
    file. Used where the project folder is not on disk (git revisions)."""
    try:
        root = safe_xml.fromstring(text)
    except Exception:
        return None
    if lname(root) != "Project":
        return None
    return {os.path.normpath(rel).replace(os.sep, "/").lower() for rel, _ in plcproj_listing("", root)[0]}


def plcproj_scope(path_):
    """{lowercased real path: path} of the files a .plcproj lists that exist inside its folder (matched without
    case: TwinCAT runs on Windows, where names are not case-sensitive). None when it is not a project file."""
    try:
        root = safe_xml.fromstring(read_text(path_))
    except Exception:
        return None
    if lname(root) != "Project":
        return None
    base = os.path.dirname(os.path.abspath(path_))
    on_disk = {os.path.relpath(f, base).replace(os.sep, "/").lower(): f for f in walk_files(base)}
    files, _ = plcproj_listing(path_, root)
    rels = [os.path.normpath(rel).replace(os.sep, "/").lower() for rel, k in files if k == "Compile"]
    real_base = os.path.realpath(base)
    # a listed file that is a link leading outside the project folder is not part of it (reported by parse_plcproj)
    return {os.path.realpath(on_disk[r]).lower(): on_disk[r] for r in rels
            if r in on_disk and os.path.realpath(on_disk[r]).startswith(real_base + os.sep)}


def parse_plcproj(path_, root, ctx):
    """A TwinCAT PLC project file (MSBuild XML): the object files that make up the project, which of them
    Rungstone reads, listed files that are missing, object files in the folder that the project does not list
    (TwinCAT does not compile them), and library references. Nothing in another file is read here."""
    project = new_project(path_, "beckhoff-twincat-plcproj")
    base = os.path.dirname(os.path.abspath(path_))
    listing_only = getattr(ctx, "listing_only", False)
    on_disk = {} if listing_only else {
        os.path.relpath(f, base).replace(os.sep, "/").lower(): f for f in walk_files(base)}
    files, libs = plcproj_listing(path_, root)
    real_base = os.path.realpath(base)
    for el in [g for g in kids(root, "ItemGroup")] + [i for g in kids(root, "ItemGroup") for i in list(g)]:
        for attr in ("Condition", "Exclude", "Remove"):
            if el.attrib.get(attr):
                project["warnings"].append(
                    "%s: %s %s=\"%s\" is not evaluated: the items are listed as if it were absent, so a file "
                    "TwinCAT leaves out under that %s may be read here." % (
                        os.path.basename(path_), lname(el) + (" " + el.attrib["Include"] if el.attrib.get("Include") else ""),
                        attr, el.attrib[attr], attr))
    listed, rows = set(), []
    for rel, item in files:
        ext = os.path.splitext(rel)[1].lower()
        norm = os.path.normpath(rel).replace(os.sep, "/")
        row = {"path": rel, "item": item}
        if re.search(r"[*?]|\$\(|@\(", rel):
            row["status"] = "not read: wildcard or property in the path, not expanded"
            project["warnings"].append("%s lists %s, a wildcard or MSBuild property that Rungstone does not expand: "
                                       "the files it stands for are not read." % (os.path.basename(path_), rel))
        elif os.path.isabs(rel) or re.match(r"^[A-Za-z]:", rel) or norm.startswith("../") or norm == "..":
            row["status"] = "not read: outside the project folder"
            project["warnings"].append("%s lists %s, which is outside the project folder: not read." % (
                os.path.basename(path_), rel))
        elif item == "Folder":
            continue
        elif item == "SubObject":
            row["status"] = "not read: SubObject item, not a file"
        elif item != "Compile" and ext not in TWINSAFE_EXT:
            row["status"] = "not read: %s item, not PLC code" % item
            if norm.lower() in on_disk:
                listed.add(norm.lower())
        elif not listing_only and norm.lower() not in on_disk:
            row["status"] = "missing"
            if item == "Compile":
                project["warnings"].append("%s lists %s, but the file is not in the folder given: not read." % (
                    os.path.basename(path_), rel))
        elif not listing_only and not os.path.realpath(on_disk[norm.lower()]).startswith(real_base + os.sep):
            listed.add(norm.lower())
            row["status"] = "not read: a link that leads outside the project folder"
            project["warnings"].append("%s is a link to %s, outside the project folder: not read." % (
                rel, os.path.realpath(on_disk[norm.lower()])))
        else:
            listed.add(norm.lower())
            if ext in TWINSAFE_EXT:
                row["status"] = "not read: TwinSAFE safety project, excluded"
                exclude(project, "file", rel, "TwinSAFE safety project file", "vendor-flagged")
            elif ext in TC_READ_EXT:
                row["status"] = "read"
            elif ext in TC_NOT_READ_EXT:
                row["status"] = "not read: %s" % TC_NOT_READ_EXT[ext]
                project["warnings"].append("%s: %s object, not read." % (rel, TC_NOT_READ_EXT[ext]))
            else:
                row["status"] = "not read: object type not known to Rungstone"
                project["warnings"].append("%s: listed for compilation but its type (%s) is not one Rungstone "
                                           "reads; not read." % (rel, ext or "no extension"))
        rows.append(row)
    unlisted = sorted(on_disk[k] for k in on_disk if k not in listed and k.endswith(TC_OBJECT_EXT))
    if listing_only:
        project["warnings"].append("%s was read on its own (not in its project folder): listed files were not "
                                   "checked against the folder." % os.path.basename(path_))
    for f in unlisted:
        rel = os.path.relpath(f, base).replace(os.sep, "/")
        project["warnings"].append("%s is in the project folder but %s does not list it: TwinCAT does not compile "
                                   "it, and Rungstone does not read it when given the folder." % (
                                       rel, os.path.basename(path_)))
    name = None
    for pg in kids(root, "PropertyGroup"):
        name = name or text_of(kid(pg, "Name"))
    defines, settings = plcproj_settings(root)
    project["project_listing"] = compact({
        "name": name, "files": rows, "libraries": libs, "compiler_defines": defines, "settings": settings,
        "not_listed": [os.path.relpath(f, base).replace(os.sep, "/") for f in unlisted]})
    if not rows and not libs:
        project["warnings"].append("%s: no files or libraries listed." % os.path.basename(path_))
    return project


def plcproj_above(folder, levels=8):
    """The .plcproj files in the nearest folder above `folder` that holds one (a subfolder of a TwinCAT project
    given on its own is still governed by the project's file list), or []."""
    d = os.path.abspath(folder)
    for _ in range(levels):
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
        try:
            names = sorted(os.listdir(d))
        except OSError:
            break
        hits = [os.path.join(d, n) for n in names if n.lower().endswith(".plcproj") and os.path.isfile(os.path.join(d, n))]
        if hits:
            return hits
        if os.path.isdir(os.path.join(d, ".git")):
            break
    return []


# A folder that also holds one of these is a PLC or system project folder, not a TwinSAFE project's own folder:
# there only the TwinSAFE files themselves are left out
PROJECT_FOLDER_EXT = (".plcproj", ".tsproj", ".sln", ".tspproj")


def twinsafe_folders(files):
    """Real, lowercased folders that hold a TwinSAFE project file (.splcproj) and no PLC or system project."""
    dirs = {}
    for f in files:
        d = os.path.realpath(os.path.dirname(os.path.abspath(f))).lower()
        kinds = dirs.setdefault(d, set())
        if f.lower().endswith(".splcproj"):
            kinds.add("safety")
        elif f.lower().endswith(PROJECT_FOLDER_EXT):
            kinds.add("project")
    return {d for d, k in dirs.items() if k == {"safety"}}


def expand_inputs(paths):
    """Files to read: files as given; folders searched for PLC project files outside SKIP_DIRS. Below a folder
    that holds a TwinCAT .plcproj, only the object files that project lists are read (TwinCAT compiles only
    those); the .plcproj itself is read too and reports every file it leaves out. A folder given inside a
    TwinCAT project uses the .plcproj above it. A folder holding a TwinSAFE project (.splcproj) is safety logic:
    only the .splcproj is passed on (it is reported as excluded), nothing else in that folder is read."""
    out = []
    for p in paths:
        if p.lower().endswith(".plcproj") and os.path.isfile(p):
            # a project file named on its own stands for its project: it and the object files it lists
            sc = plcproj_scope(p)
            out.append(p)
            out += sorted((f for f in (sc or {}).values() if f.lower().endswith(PLC_EXT)), key=lambda f: f.lower())
            continue
        if not os.path.isdir(p):
            out.append(p)
            continue
        everything = walk_files(p)
        found = [f for f in everything if f.lower().endswith(PLC_EXT)]
        safety = twinsafe_folders(everything)
        projs = [f for f in found if f.lower().endswith(".plcproj")]
        above = [] if projs else plcproj_above(p)
        scopes = []
        for f in projs + above:
            sc = plcproj_scope(f)
            if sc is not None:
                scopes.append((os.path.realpath(os.path.dirname(os.path.abspath(f))).lower(), sc))
        out += above
        for f in found:
            # the file's own name is not resolved: a link is judged where it sits, then by what it leads to
            here = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(f))), os.path.basename(f)).lower()
            if any(here.startswith(d + os.sep) for d in safety) and not f.lower().endswith(".splcproj"):
                continue
            if f.lower().endswith(TC_OBJECT_EXT):
                real = os.path.realpath(f).lower()
                gov = [sc for d, sc in scopes if here.startswith(d + os.sep)]
                if gov and not any(real in sc for sc in gov):
                    continue
            out.append(f)
    return out


# --------------------------------------------------------------------------
# Ladder neutral text / RSLogix 500 ASCII and CSV I/O maps
# --------------------------------------------------------------------------

LADDER_HINT_RE = re.compile(r"\b(XIC|XIO|OTE|OTL|OTU|TON|TOF|RTO|CTU|CTD|MOV|ONS|OSR|EQU|GRT|LES|NEQ|SOR|EOR)\b")
RUNG_PREFIX_RE = re.compile(r"^\s*(?:rung\s*)?(\d+)\s*[:.)]\s*|^\s*(\d{1,4})\s+(?=[A-Z]{2,5}[\s(])", re.I)
COMMENT_LINE_RE = re.compile(r"^\s*(//|#|;|\(\*|RC:|rung comment:?)\s*(.*?)\s*(\*\))?\s*$", re.I)
SLC_ADDR_RE = re.compile(r"(?<![\w:])#?([IOSBTCRNFLAD]|ST|MG|PD)(\d{0,3}):(\d+)(?:\.(\d+))?(?:/(\d+))?|(?<![\w:])B(\d+)/(\d+)")
SLC_FILE_TYPES = {"I": "input image", "O": "output image", "S": "status", "B": "BOOL file", "T": "TIMER",
                  "C": "COUNTER", "R": "CONTROL", "N": "INT", "F": "REAL", "L": "LONG", "ST": "STRING",
                  "A": "ASCII", "D": "BCD", "MG": "MESSAGE", "PD": "PID"}


def parse_neutral_text(path_, text, ctx):
    project = new_project(path_, "ladder-text")
    rungs = []
    pending = []          # (is_rung_comment, text)
    header = []
    after_last = []       # lines since the last rung that are neither a comment nor a rung
    routine = os.path.splitext(os.path.basename(path_))[0]
    for line_no, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        cm = COMMENT_LINE_RE.match(raw)
        if cm and not LADDER_HINT_RE.search(raw[:cm.start(2)]):
            is_rc = cm.group(1).lower().startswith(("rc", "rung"))
            if is_rc or not LADDER_HINT_RE.search(cm.group(2) or ""):
                if is_rc and not rungs:
                    header.extend(t for rc, t in pending if not rc)
                    pending = [(rc, t) for rc, t in pending if rc]
                pending.append((is_rc, cm.group(2)))
                continue
        line = raw.strip()
        num = None
        pm = RUNG_PREFIX_RE.match(line)
        if pm:
            num = int(pm.group(1) or pm.group(2))
            line = line[pm.end():].strip()
        if not LADDER_HINT_RE.search(line) and not re.search(r"[A-Z]{2,6}\(", line) \
                and not textsniff.MNEMONIC_RE.match(line):
            pending.append((False, line))
            if not re.fullmatch(r"\W*(?:\d+\W+)?END\W*", line, re.I):   # the end mark of a ladder listing
                after_last.append((line_no, line_no, []))
            continue
        if not textsniff.is_ladder_rung(line):
            # positive evidence: every rung must be SOR ... EOR or INSTRUCTION(...) text; anything else (a
            # mnemonic list with function codes, another vendor's text) is not read rather than read in part
            return not_read_project(path_, "instruction-list-text", MNEMONIC_NOT_READ + " The line %r is not a "
                                    "ladder rung in either form." % line[:60])
        rungs.append(compact({"number": num if num is not None else len(rungs), "text": line,
                              "comment": " ".join(t for _, t in pending) if pending else None}))
        pending = []
        after_last = []
    if rungs and after_last:   # a line above a rung is kept as its comment; below the last one nothing takes it
        list_left_over(project, os.path.basename(path_), after_last)
    body = "\n".join(r["text"] for r in rungs)
    if ctx.name_is_suspected(routine):
        exclude(project, "routine", routine, "name suggests a safety function", "suspected", content=body)
        return project
    m = ROCKWELL_SAFETY_RE.search(body)
    if m:
        exclude(project, "routine", routine, "contains safety instruction %s" % m.group(1), "vendor-flagged",
                content=body)
        return project
    project["routines"].append(compact({"id": routine, "program": None, "name": routine, "language": "RLL",
                                        "kind": "routine", "description": " ".join(header) or None, "rungs": rungs}))
    seen = set()
    for m in SLC_ADDR_RE.finditer(body):
        addr = m.group(0).lstrip("#")
        if addr in seen:
            continue
        seen.add(addr)
        ftype = m.group(1) or "B"
        project["tags"].append({"name": addr, "scope": "data table",
                                "data_type": SLC_FILE_TYPES.get(ftype, ftype) + (" bit" if (m.group(5) or m.group(7)) else ""),
                                "source": "address in code (type inferred from file letter)"})
    return project


CSV_NAME_COLS = ("tag name", "tagname", "tag", "name", "symbol", "symbol name", "variable")
CSV_ADDR_COLS = ("address", "plc address", "io address", "i/o address", "logical address", "item", "opc item",
                 "data source", "source", "connection", "alias", "alias for")
CSV_DESC_COLS = ("description", "desc", "comment", "label", "tag description", "text", "meaning")


CSV_TIME_COLS = ("time", "timestamp", "time stamp", "date", "datetime", "date/time", "date time", "eventtime",
                 "event time", "event timestamp", "occurred", "time of event")


def find_header(rows):
    for i, row in enumerate(rows[:30]):
        low = [c.strip().strip(";").lower() for c in row]
        if any(c in CSV_DESC_COLS for c in low) and any(c in CSV_NAME_COLS + CSV_ADDR_COLS for c in low):
            return i, low
    return None, None


def xlsx_rows(path_):
    """Rows of every sheet in an .xlsx I/O list (values only, formulas not evaluated or run)."""
    try:
        import openpyxl
    except ImportError:
        return None
    wb = openpyxl.load_workbook(path_, read_only=True, data_only=True)
    rows = []
    for ws in wb.worksheets:
        for r in ws.iter_rows(values_only=True):
            rows.append(["" if v is None else str(v) for v in r])
        rows.append([])
    wb.close()
    return rows


def parse_csv_map(path_, text, ctx, rows=None):
    project = new_project(path_, "io-map-csv" if rows is None else "io-map-xlsx")
    if rows is None:
        try:
            rows = list(csv.reader(io.StringIO(text)))
        except csv.Error as e:
            # a field over the csv module's limit (128 KiB): not an I/O list; the limit is left as it is
            project["format"] = "unknown"
            project["warnings"].append("%s was not read as an I/O list: %s." % (os.path.basename(path_), e))
            return project
    hi, header = find_header(rows)
    if hi is None:
        why = "CSV has no recognisable header (need a description/comment column plus a name or address column)."
        project["warnings"].append(why)
        return mark_not_read(project, os.path.basename(path_), why + " Nothing in it was read.")

    def col(names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    time_cols = [c for c in header if c in CSV_TIME_COLS]
    if time_cols:
        # positive evidence for an I/O list is a list of signals; a time column makes it a log (alarm or event
        # history, a trend), where a tag appears once per event: not read rather than read as tags
        why = ("CSV with a %r column: an alarm, event or trend log, not an I/O list, so nothing in it was read as "
               "tags. Give an I/O list (one row per signal) instead." % time_cols[0])
        pr = new_project(path_, "event-log-csv")
        pr["warnings"].append(why)
        return mark_not_read(pr, os.path.basename(path_), why)
    ci_name, ci_addr, ci_desc = col(CSV_NAME_COLS), col(CSV_ADDR_COLS), col(CSV_DESC_COLS)
    # the columns the reader takes nothing from, by their header, and the rows it takes no signal from
    spare = [(i, h) for i, h in enumerate(header) if i not in (ci_name, ci_addr, ci_desc)]
    left = [r for r in rows[:hi] if any(c.strip() for c in r)]
    for row in rows[hi + 1:]:
        if not any(c.strip() for c in row):
            continue
        get = lambda i: row[i].strip() if i is not None and i < len(row) and row[i].strip() else None
        name, addr, desc = get(ci_name), get(ci_addr), get(ci_desc)
        if not (name or addr):
            left.append(row)
            continue
        project["tags"].append(compact({"name": name or addr, "address": addr if name else None, "description": desc,
                                        "scope": "io map", "source": "io map: " + os.path.basename(path_)}))
        if ctx.facts:
            project["tags"][-1]["_columns"] = dict((h or "column %d" % (i + 1), get(i)) for i, h in spare)
            beyond = [c.strip() for c in row[len(header):] if c.strip()]
            if beyond:
                project["tags"][-1]["_columns"]["cells past the last header"] = ", ".join(beyond)
    if ctx.facts:
        project["_rest"] = {("rows of the I/O list with neither a name nor an address, or above its header", None):
                            json.dumps([[c.strip() for c in r] for r in left])}
    return project


# --------------------------------------------------------------------------
# Detection and driver
# --------------------------------------------------------------------------

def read_text(p):
    """File text; see _shared/textdecode.py for the encoding order (UTF-16 only with a BOM or its byte pattern)."""
    return lone_cr(textdecode.read_text(p))


def read_text_enc(p):
    """(text, encoding used)."""
    text, enc = textdecode.read_text_enc(p)
    return lone_cr(text), enc


def lone_cr(text):
    """A file with CR-only line ends (classic Mac) reads like one with LF ends: the readers split lines at LF."""
    return text.replace("\r", "\n") if "\r" in text and "\r\n" not in text else text


S7200_NOT_READ = ("S7-200 (STEP 7-Micro/WIN) statement list: \"Network n\" lines and one instruction per line "
                  "without ';' (the STL form in the S7-200 System Manual, A5E00307987-04). Rungstone has no reader for "
                  "it, so nothing in this file was read or analysed (it is not read as SCL or as S7-300/400 STL).")
LIBRARY_LIST_NOT_READ = ("CODESYS V2.3 library reference (experimental check: LIBRARY ... END_LIBRARY with NumOfPOUs, not "
                        "checked against a document): it lists the library's POU names only, with no code or "
                        "declarations, so there is nothing in it to read. Give Rungstone the library's own export.")
MNEMONIC_NOT_READ = ("Instruction or mnemonic list (experimental check: the mnemonic set is not checked against vendor "
                     "documentation). One instruction per line, with no SOR ... EOR rungs and no "
                     "INSTRUCTION(operand) form): Rungstone reads Rockwell ladder neutral text and RSLogix 500 ASCII "
                     "only, so nothing in this file was read or analysed.")


def parse_file(p, ctx):
    """_parse_file, then: every block, AOI and data type the export gives no name gets a placeholder name (see
    name_unnamed), every routine body that no reader read is marked not read, and a warning is added when the
    file's encoding had to be guessed (see _shared/textdecode.py)."""
    pr = withhold_safety_types(name_unnamed(_parse_file(p, ctx)), ctx)
    for d in (pr.get("data_types") or []) if isinstance(pr, dict) else []:
        if isinstance(d, dict):
            if d.get("_unread"):
                mark_not_read(pr, "type %s declarations" % d.get("name"),
                              UNREAD_DECLS % (d["_unread"], "" if d["_unread"] == 1 else "s"))
            _strip_private(d)   # the one place private keys are removed: every format, every entry
    # a declaration read only in part (parse_decls "gap") is said where the user looks
    for g in decl_gaps(pr):
        pr.setdefault("warnings", []).append(g)
    marked = set(n.get("item") for n in pr.get("not_read") or [])
    for r in pr.get("routines", []):
        rid = r.get("id")
        if rid in marked or r.get("lines") or r.get("networks") or r.get("rungs") or not r.get("content_digest"):
            continue
        if r.get("language") == "IL":
            mark_not_read(pr, rid, IL_NOT_READ)
        elif r.get("graph_gaps"):
            mark_not_read(pr, rid, " ".join(r["graph_gaps"]))
        else:
            mark_not_read(pr, rid, "%s body: Rungstone has no reader for it, so its logic was not read (a content "
                                   "fingerprint shows when it changes)." % (r.get("language") or "This"))
    w = textdecode.not_utf8_warning(p)
    if w and isinstance(pr, dict) and w not in pr.setdefault("warnings", []):
        pr["warnings"].append(w)
    return pr


# Fingerprints of withheld data types are keyed with a random value made for each run and never printed, so a
# printed one cannot be matched against a guess (a member name, a type) outside the run that made it. Both sides of a
# comparison are read in one run; RUN_ID (not secret) tells a comparison of results saved by different runs.
RUN_KEY = os.urandom(32)
RUN_ID = hashlib.sha256(os.urandom(16)).hexdigest()[:12]


def keyed(content):
    """The run's keyed fingerprint (16 hex) of a text or an XML element (taken exactly, as _exact_fp)."""
    import hmac
    if ET.iselement(content):
        content = _exact_fp(content)
    if not isinstance(content, str):
        content = json.dumps(content, sort_keys=True, default=str)
    return hmac.new(RUN_KEY, content.replace("\r\n", "\n").encode("utf-8", "surrogatepass"),
                    hashlib.sha256).hexdigest()[:16]


def _strip_private(d):
    """Remove every private key (one starting with _: _source, _refs, members' _text) from a data type entry and its
    members. parse_file does it for every entry of every file, so none reaches an output (an XML element in
    _source would also stop JSON output)."""
    for k in [k for k in d if str(k).startswith("_")]:
        d.pop(k, None)
    for m in d.get("members") or []:
        if isinstance(m, dict):
            for k in [k for k in m if str(k).startswith("_")]:
                m.pop(k, None)


def _type_info(d):
    """What withholding a type needs, taken while its source is at hand: the keyed fingerprint of everything the
    type owns (its whole source: text, or the export element) and of each member by its place (the member's own
    declaration text included), and the types it names."""
    src = d.get("_source")
    if src is None:
        src = dict((k, v) for k, v in d.items() if not k.startswith("_"))
    return {"fingerprint": keyed(src if (ET.iselement(src) or isinstance(src, str)) else json.dumps(src, sort_keys=True)),
            "places": [["%s[%d]" % (lab, i), keyed(json.dumps(x, sort_keys=True, default=str))]
                       for lab, xs in (("Member", d.get("members") or []), ("Value", d.get("values") or []))
                       for i, x in enumerate(xs, 1)],
            "refs": dict((r.upper(), r) for r in d.get("_refs") or []),
            "member_names": [m.get("name") or "" for m in d.get("members") or [] if isinstance(m, dict)],
            "value_names": [v[0] if isinstance(v, list) else v for v in d.get("values") or []]}


def _withhold(pr, i, reason, confidence, info):
    d = pr["data_types"][i]
    pr["data_types"][i] = {"name": d.get("name"), "safety": reason}
    pr.setdefault("excluded_safety", []).append(
        {"kind": "data type", "name": d.get("name"), "reason": reason, "confidence": confidence,
         "fingerprint": info["fingerprint"], "places": info["places"], "run": RUN_ID,
         "member_keys": sorted(set(member_key(n) for n in info.get("member_names") or [] if n))})
    if info.get("value_names"):   # an enumeration's values: constants in code, never tags (dependency_map)
        pr["excluded_safety"][-1]["value_keys"] = sorted(set(member_key(n) for n in info["value_names"] if n))


def member_key(name):
    """A member name as a check of this run can look it up (member_key(x) in member_keys) without the name being
    kept: keyed with the run's key, so a printed key confirms no guess. The first part of a dotted name,
    without letter case."""
    return keyed("member:" + str(name).split(".")[0].lower())


def _f_prefix(pr):
    return not (pr.get("format") or "").startswith(("beckhoff", "plcopen", "iec-"))


def withhold_safety_types(pr, ctx):
    """The one rule for the definition of a data type excluded as safety-related, in every format: its name stays
    (as an excluded AOI's, block's or program's does), and nothing else of it is emitted. Its data_types entry
    keeps only the name and why ({"name", "safety"}); an excluded_safety entry ("data type") carries a keyed
    fingerprint (see keyed) of everything the definition owns and one per member by its place (Member[1], ...), so
    any change is still found and said by place (diff_exports), never by member name, type, value or description.

    Rockwell (.L5X and .L5K): the UDTs whose instances are excluded (l5x_safety_types: a name suggesting a safety
    function, or a member holding an excluded UDT or AOI), fingerprinted exactly from the export. Other formats, on
    the types a definition names (_refs: its members' types through ARRAY OF, REF_TO, POINTER TO and REFERENCE TO,
    what it EXTENDS, what an alias stands for): a type whose name suggests a safety function (an F_ name in Siemens
    only, as for blocks); one that names a safety type or block (SAFEBOOL and the other SAFE types, PLCopen SF_
    blocks, Siemens safety instructions) or any type whose name suggests a safety function, wherever it is defined;
    and one that names a type or block withheld or excluded in this file. withhold_across does the same across the
    files of one run. The private keys the readers add (_source, _refs, members' _text) are removed by parse_file
    after this."""
    if not isinstance(pr, dict):
        return pr
    dts = pr.get("data_types") or []
    held = pr.pop("_withheld_types", None)
    if held is not None:   # Rockwell: decided and fingerprinted by l5x_safety_types
        for i, d in enumerate(dts):
            w = held.get(d.get("name"))
            if w is not None:
                _withhold(pr, i, w["reason"], w["confidence"],
                          {"fingerprint": keyed(w["fingerprint"]), "places": [[p, keyed(f)] for p, f in w["places"]],
                           "member_names": w["member_names"]})
        return pr
    f_prefix = _f_prefix(pr)
    infos = [_type_info(d) for d in dts]
    why, here = {}, set((d.get("name") or "").upper() for d in dts)
    for d, info in zip(dts, infos):
        n = d.get("name") or ""
        hit = ctx.name_is_suspected(n, f_prefix=f_prefix)
        refs = sorted(info["refs"].values())
        m = text_safety_match(" ".join(refs))
        # a type defined elsewhere (another file, a library) is judged by its name, as instances are; one defined
        # here is judged by its definition (withhold_across)
        named = [r for r in refs if r.upper() not in here and ctx.name_is_suspected(r, f_prefix=f_prefix)]
        if hit:
            why[n.upper()] = ("name suggests a safety function (%s)" % hit, "suspected")
        elif m:
            why[n.upper()] = ("a member uses safety function/type %s" % m.group(0), "vendor-flagged")
        elif named:
            why[n.upper()] = ("holds data of %s, whose name suggests a safety function" % named[0], "suspected")
    pr["_type_info"] = {}   # by entry: a name defined twice in a file keeps both definitions
    for i, (d, info) in enumerate(zip(dts, infos)):
        pr["_type_info"][i] = ((d.get("name") or "").upper(), info)
    withhold_across([pr], why, final=False)
    return pr


# Types and function blocks every IEC 61131-3 / CODESYS / TIA runtime has, so naming one says nothing about safety
# (withhold_across, unknown=True)
BUILTIN_TYPES = frozenset("""BOOL BIT BYTE WORD DWORD LWORD SINT INT DINT LINT USINT UINT UDINT ULINT REAL LREAL TIME LTIME
DATE LDATE TIME_OF_DAY TOD LTOD LTIME_OF_DAY DATE_AND_TIME DT LDT LDATE_AND_TIME STRING WSTRING CHAR WCHAR XWORD UXINT XINT
PVOID ANY ANY_INT ANY_NUM ANY_REAL ANY_BIT ANY_STRING ANY_DATE S5TIME DTL VARIANT STRUCT ARRAY POINTER IEC_TIMER
IEC_COUNTER IEC_LTIMER TON TOF TP TONR LTON LTOF LTP R_TRIG F_TRIG CTU CTD CTUD SR RS""".split())


def withhold_across(projects, why=None, final=True, unknown=False):
    """The holder rule across the files of one run, and the end of withholding: a data type that names a type or
    block withheld or excluded in any of the files (one TwinCAT .TcDUT per type) is withheld too, until nothing
    more is. why: {NAME: (reason, confidence)} already decided (withhold_safety_types). Rockwell exports are
    self-contained and decided by l5x_safety_types. final: remove the private _type_info (the run's last pass;
    parse_project.main and dependency_map.load_projects make it). unknown: part of the project could not be read
    (diff_exports.consult_tree), so a type naming a type nothing read defines (other than BUILTIN_TYPES) may hold
    safety-related data: it is withheld."""
    why = dict(why or {})
    spelled = {}
    for pr in projects:
        for e in pr.get("excluded_safety") or []:
            n = (e.get("name") or "").split("/")[-1]
            if n:
                spelled.setdefault(n.upper(), n)
                why.setdefault(n.upper(), None)
        for i, (n, _info) in (pr.get("_type_info") or {}).items():
            spelled.setdefault(n, pr["data_types"][i].get("name"))
    if unknown:
        known = set(BUILTIN_TYPES) | set(spelled)
        for pr in projects:
            for k in ("data_types", "routines", "aois"):
                known |= set((x.get("name") or "").upper() for x in pr.get(k) or [] if isinstance(x, dict))
        for pr in projects:
            for i, (n, info) in (pr.get("_type_info") or {}).items():
                gone = sorted(info["refs"][r] for r in info["refs"] if r not in known and r.split(".")[-1] not in known)
                if n not in why and gone:
                    why[n] = ("names %s, which nothing that could be read defines (part of the project could not be "
                              "read), so whether it holds safety-related data is not known" % gone[0], "suspected")
    grew = True
    while grew:
        grew = False
        for pr in projects:
            for i, (n, info) in (pr.get("_type_info") or {}).items():
                if n in why:
                    continue
                inner = sorted(r for r in info["refs"] if r in why)
                if inner:
                    why[n] = ("holds data of %s, excluded as safety-related" % spelled.get(inner[0], info["refs"][inner[0]]),
                              (why[inner[0]] or (None, "suspected"))[1])
                    grew = True
    for pr in projects:
        left = {}
        for i, (n, info) in (pr.pop("_type_info", None) or {}).items():
            # every definition of a name withheld or excluded anywhere is withheld: a name defined twice, once as
            # a safety type, is ambiguous, and ambiguity resolves to withheld
            if n in why and "safety" not in pr["data_types"][i]:
                reason, confidence = why[n] or (
                    "another definition of %s that was read is withheld or excluded as safety-related (a name "
                    "defined more than once is withheld)" % spelled.get(n, n), "suspected")
                _withhold(pr, i, reason, confidence, info)
            elif not final:
                left[i] = (n, info)
        if left:
            pr["_type_info"] = left
    if final:
        start_value_safety(projects)
    return projects


def name_unnamed(pr):
    """A block, a block's interface variable, an AOI, AOI parameter or local tag, or a data type the export gives
    no name (templates, generated or damaged files) gets a placeholder name, "(unnamed 1)" and so on, and a
    warning, so every command can list it instead of failing."""
    def placeholder(kind):
        return placeholder_name(pr, kind)
    for r in pr.get("routines") or []:
        if not r.get("name") or not r.get("id"):
            name = r.get("name") or placeholder(r.get("kind") or "block")
            r["name"] = name
            r["id"] = r.get("id") or ("%s/%s" % (r["program"], name) if r.get("program") else name)
        for sec in r.get("interface") or []:
            for m in sec.get("members") or []:
                if not m.get("name"):
                    m["name"] = placeholder("variable of %s" % r["name"])
    for a in pr.get("aois") or []:
        if not a.get("name"):
            a["name"] = placeholder("AOI")
        for p in (a.get("parameters") or []) + (a.get("local_tags") or []):
            if not p.get("name"):
                p["name"] = placeholder("parameter or local tag of AOI %s" % a["name"])
    for d in pr.get("data_types") or []:
        if not d.get("name"):
            d["name"] = placeholder("data type")
    for t in pr.get("tasks") or []:
        if not t.get("name"):
            t["name"] = placeholder("task")
    return pr


def project_names(pr):
    """Every name the project holds so far: blocks and their variables, AOIs and their parameters and local tags,
    data types and their members, tags, tasks and programs."""
    out = set()

    def add(items):
        for x in items or []:
            if isinstance(x, dict) and isinstance(x.get("name"), str):
                out.add(x["name"])
    add(pr.get("routines"))
    for r in pr.get("routines") or []:
        if isinstance(r.get("program"), str):
            out.add(r["program"])
        for sec in r.get("interface") or []:
            add(sec.get("members"))
    add(pr.get("aois"))
    for a in pr.get("aois") or []:
        add(a.get("parameters"))
        add(a.get("local_tags"))
    add(pr.get("data_types"))
    for d in pr.get("data_types") or []:
        add(d.get("members"))
    add(pr.get("tags"))
    add(pr.get("tasks"))
    add(pr.get("programs"))
    return out


def placeholder_name(pr, kind):
    """The next "(unnamed N)" name for this project, with a warning saying what had no name. PLCopen and TIA allow
    such a name in quotes: a number a real name in the project already uses is skipped, so a placeholder never
    stands for, or is compared with, a real element of that name."""
    n = 1 + sum(1 for w in pr.get("warnings") or [] if w.startswith("A ") and "has no name; it is listed as" in w)
    taken = project_names(pr)
    while "(unnamed %d)" % n in taken:
        n += 1
    name = "(unnamed %d)" % n
    pr.setdefault("warnings", []).append("A %s in this file has no name; it is listed as %s." % (kind, name))
    return name


def decl_gaps(pr):
    """'<where> <name>: <gap>' for each declaration of a parsed file read only in part."""
    out = []
    for where, decls in [("tag", pr.get("tags") or [])] + \
            [("type " + str(t.get("name")), t.get("members") or []) for t in pr.get("data_types") or []] + \
            [(str(r.get("name")), [m for s in r.get("interface") or [] for m in s.get("members") or []])
             for r in pr.get("routines") or []]:
        for d in decls:
            if isinstance(d, dict) and d.get("gap"):
                out.append("%s %s: %s" % (where, d.get("name"), d["gap"]))
    return out


def _parse_file(p, ctx):
    ext = os.path.splitext(p)[1].lower()
    name = os.path.basename(p)
    if ext == ".splcproj":
        # stands for its whole folder (see expand_inputs); none of it is read
        pr = new_project(p, "twinsafe")
        folder = os.path.dirname(os.path.abspath(p))
        pname = "%s/%s" % (os.path.basename(folder), os.path.basename(p))
        if getattr(ctx, "listing_only", False):
            # git mode: the file was copied on its own; git lists the folder's other changed files itself
            files = {os.path.basename(p): file_fingerprint(p)}
            exclude(pr, "project", pname, "TwinSAFE safety project (its folder is not read)", "vendor-flagged",
                    content=files)
            pr["excluded_safety"][-1]["files"] = files
            return pr
        files = {os.path.basename(folder) + "/" + os.path.relpath(f, folder).replace(os.sep, "/"): file_fingerprint(f)
                 for f in walk_files(folder)}
        n = len(files)
        exclude(pr, "project", pname,
                "TwinSAFE safety project (its folder, %d file%s, is not read)" % (n, "" if n == 1 else "s"),
                "vendor-flagged", content=files)
        # fingerprints of the files' bytes only, so that diff and review can say which files changed (as the
        # what-changed report does for excluded safety content); nothing in them is read or shown
        pr["excluded_safety"][-1]["files"] = files
        return pr
    if ext in (".sal", ".tsc"):
        pr = new_project(p, "twinsafe")
        try:
            with open(p, "rb") as f:
                data = f.read()
        except OSError:
            data = None
        exclude(pr, "file", name, "TwinSAFE safety project file", "vendor-flagged", content=data)
        return pr
    if ext in (".acd", ".rss", ".ap17", ".ap18", ".ap19", ".ap20", ".zap17", ".zap18", ".project", ".s7p"):
        return not_read_project(p, "binary-project",
            "%s is a binary/native project archive and cannot be read directly. Export it from the vendor IDE "
            "(Studio 5000: Save As .L5X; TIA Portal: Openness XML export or 'Generate source' to .scl; "
            "CODESYS/TwinCAT: Export PLCopenXML; RSLogix 500: Save As .SLC/ASCII or print to text)." % name)
    if ext in (".xlsx", ".xlsm"):
        rows = xlsx_rows(p)
        if rows is None:
            return not_read_project(p, "io-map-xlsx-unread",
                                    "Reading .xlsx needs openpyxl (not installed); save the I/O list as CSV instead.")
        return parse_csv_map(p, "", ctx, rows=rows)
    text = read_text(p)
    head = text.lstrip()[:4000]
    if head.startswith("<"):
        try:
            summaries = None
            if os.path.getsize(p) > STREAM_BYTES:
                # stream big exports and drop tag data subtrees while parsing; what each one held is summarised
                # (fingerprint and values, see tag_data.py) before it is dropped
                summaries = {}
                root = safe_xml.parse_file(p, drop=("Data", "DefaultData", "DataValue", "Structure", "ArrayMember",
                                                    "StartValue"), on_drop=tag_data.on_drop(summaries))
            else:
                root = safe_xml.fromstring(text)
        except safe_xml.UnsafeXMLError as e:
            return not_read_project(p, "refused-xml", str(e))
        except ET.ParseError as e:
            return not_read_project(p, "unknown-xml", "XML parse error: %s" % e)
        rn = lname(root)
        if rn == "RSLogix5000Content":
            return parse_l5x(p, root, ctx, summaries)
        if rn == "Document" and any(lname(c).startswith("SW.") for c in root):
            return parse_simaticml(p, root, ctx, summaries)
        if rn == "project" and "plcopen" in (root.tag + text[:500]).lower():
            return parse_plcopen(p, root, ctx)
        if rn == "FBType":
            return parse_61499(p, root, ctx)
        if rn == "TcPlcObject":
            return parse_twincat(p, root, ctx)
        if rn in ("TcSmProject", "TcSmItem"):
            return parse_twincat_system(p, root, ctx)
        if rn == "Project" and ext == ".plcproj":
            return parse_plcproj(p, root, ctx)
        return not_read_project(p, "unknown-xml", "Unrecognised XML root <%s>, so nothing in %s was read. If this is "
                                "an HMI/SCADA file, give it to dependency_map.py --hmi instead." % (rn, name))
    if ext == ".csv":
        return parse_csv_map(p, text, ctx)
    if ext == ".l5k" or textsniff.is_l5k(text):
        return parse_l5k(p, text, ctx)
    if textsniff.is_s7200_stl(text):
        return not_read_project(p, "siemens-s7200-stl", S7200_NOT_READ)
    # a POU source: a block header and its END_xxx, or (a declarations-only export) a header and a VAR section;
    # or a global variable list exported as text (VAR_GLOBAL ... END_VAR with no header)
    if (BLOCK_START_RE.search(text) and (
            re.search(r"\bEND_(FUNCTION_BLOCK|FUNCTION|PROGRAM|ORGANIZATION_BLOCK|DATA_BLOCK|TYPE|ACTION|METHOD)\b", text, re.I)
            or VAR_SECTION_RE.search(text))) \
            or VAR_GLOBAL_SECTION_RE.search(text):
        if textsniff.is_stl_source(text):
            return parse_iec_text(p, text, ctx, "siemens-stl")
        s7 = re.compile(r"\bBEGIN\b|ORGANIZATION_BLOCK|DATA_BLOCK|\{\s*S7_")   # not one in a comment
        fmt = "siemens-scl" if ext in (".scl", ".db", ".udt", ".awl") or (s7.search(text) and s7.search(
            textsniff.COMMENT_RE.sub(" ", textsniff.settle_comments(text)))) else "iec-st"
        return parse_iec_text(p, text, ctx, fmt)
    if re.match(r"\s*LIBRARY\b", text) and re.search(r"^[^\S\n]*NumOfPOUs\s*:", text, re.M) and \
            re.search(r"^[^\S\n]*END_LIBRARY\b", text, re.M):
        return not_read_project(p, "codesys-library-list", LIBRARY_LIST_NOT_READ)
    if LADDER_HINT_RE.search(text):
        if not any(textsniff.ROCKWELL_LADDER_RE.search(l) for l in text.splitlines()):
            return not_read_project(p, "instruction-list-text", MNEMONIC_NOT_READ)
        return parse_neutral_text(p, text, ctx)
    if textsniff.is_mnemonic_list(text):
        return not_read_project(p, "instruction-list-text", MNEMONIC_NOT_READ)
    return not_read_project(p, "unknown", "Could not identify the format of %s, so nothing in it was read." % name)


def flag_safety_refs(pr):
    """Mark standard-logic items that read safety signals or call excluded logic.

    The item stays in scope (it is standard logic), but every workflow must
    say that the signal comes from, or the call goes to, safety logic that was
    excluded and must be re-created by the safety team on the target.
    """
    names = set()
    fmt = pr.get("format") or ""
    name_rx = SAFETY_NAME_NO_F_RE if fmt.startswith(("beckhoff", "plcopen", "iec-")) else SAFETY_NAME_RE
    for t in pr["tags"]:
        n = (t.get("name") or "").split(".")[-1].strip('"')
        if t.get("safety") or name_rx.search(n):
            names.add(n)
    for e in pr["excluded_safety"]:
        names.add(e["name"].split("/")[-1].split(" ")[0])
    names.discard("")
    if not names:
        return
    rx = re.compile(r"(?<![\w.])(%s)(?![\w])" % "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)), re.I)
    for r in pr["routines"]:
        for key in ("rungs", "lines", "networks"):
            for item in r.get(key, []):
                hits = sorted(set(m.group(1) for m in rx.finditer(item.get("text") or "")))
                if hits and not item.get("withheld"):
                    item["safety_refs"] = hits


def project_stats(pr):
    code_chars = 0
    rungs = lines = nets = 0
    for r in pr["routines"]:
        for x in r.get("rungs", []):
            rungs += 1
            code_chars += len(x.get("text", "")) + len(x.get("comment", "") or "")
        for x in r.get("lines", []):
            lines += 1
            code_chars += len(x.get("text", "")) + 1
        for x in r.get("networks", []):
            nets += 1
            code_chars += len(x.get("text", "") or "") + len(x.get("comment", "") or "") + len(x.get("title", "") or "")
    decl_chars = sum(len(json.dumps(t)) for t in pr["tags"]) + sum(len(json.dumps(d)) for d in pr["data_types"])
    decl_chars += sum(len(json.dumps(r.get("interface", []))) for r in pr["routines"])
    return {"routines": len(pr["routines"]), "rungs": rungs, "st_lines": lines, "networks": nets,
            "tags": len(pr["tags"]), "data_types": len(pr["data_types"]), "aois": len(pr["aois"]),
            "code_chars": code_chars, "declaration_chars": decl_chars,
            "excluded_safety_items": len(pr["excluded_safety"])}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--output", help="write JSON here instead of stdout")
    ap.add_argument("--pretty", action="store_true", help="indent JSON")
    ap.add_argument("--allow-suspected", action="append", default=[], metavar="NAME",
                    help="release a name-heuristic safety exclusion after an engineer confirmed it is NOT safety-rated "
                         "(exact program/routine/block name; repeatable). Vendor-flagged safety cannot be released.")
    args = ap.parse_args(argv)
    textdecode.reset()  # encoding warnings are per run
    ctx = Ctx(args.allow_suspected)
    projects = []
    for f in expand_inputs(args.files):
        projects.append(parse_file(f, ctx))
    withhold_across(projects)
    for pr in projects:
        flag_safety_refs(pr)
        pr.pop("_tag_data", None)   # tag data values stay out of the model (see the note below)
        pr.pop("_parts", None)   # fingerprints of the parts not read (l5x_parts.py), for diff only
        pr["stats"] = project_stats(pr)
        for k in [k for k, v in pr.items() if v in (None, [], {})]:
            del pr[k]
    out = {"tool": "rungstone/parse_project", "projects": projects,
           "excluded_safety": [dict(e, file=pr["file"]) for pr in projects for e in pr.get("excluded_safety", [])],
           "third_party": [dict(e, file=pr["file"]) for pr in projects for e in pr.get("third_party", [])],
           "note": "Tag data values are intentionally omitted. Items under excluded_safety were not emitted and must not be analysed or translated. "
                   "Items under third_party look like vendor, OEM or library code: before translating one, add a high-risk review item asking the engineer to confirm its license allows porting."}
    if not out["third_party"]:
        del out["third_party"]
    not_read = not_read_items(projects)
    out["coverage"] = coverage(projects)
    if not_read:
        out["not_read"] = not_read
        out["note"] += (" Items under not_read were not read (a format or language Rungstone has no reader for, "
                        "or source-protected logic): nothing about them is known, and they must be reported as not read.")
    s = json.dumps(out, indent=2 if args.pretty else None, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(s)
        tot = [pr.get("stats", {}) for pr in projects]
        sys.stderr.write("wrote %s: %d file(s), %d routines, %d tags, %d safety exclusions, %d possible library items, "
                         "%d not read\n" % (
            args.output, len(projects), sum(t.get("routines", 0) for t in tot), sum(t.get("tags", 0) for t in tot),
            len(out["excluded_safety"]), len(out.get("third_party", [])), len(not_read)))
    else:
        sys.stdout.write(s + "\n")


if __name__ == "__main__":
    main()
