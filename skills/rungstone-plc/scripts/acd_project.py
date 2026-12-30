"""
acd_project.py - EXPERIMENTAL: what acd_source.py reads of a Rockwell .ACD, as a project for diff_exports.py and
review_change.py. parse_project.py calls it for an .ACD given to one of those two by name.
"""

import os
import xml.etree.ElementTree as ET  # Element building only; nothing is parsed as XML here

import acd_source
import parse_project as pp


def acd_safety(got, ctx):
    """Why an .ACD holds safety content, as text, or None. An .ACD's safety marking is not read, so one sign anywhere
    refuses the whole file. A sign in a name alone can be released by the engineer (--allow-suspected)."""
    why = list(got["safety"])
    names = [n for o in got["owners"] for n in [o["name"]] + [r["name"] for r in o["routines"]]] + got["tasks"]
    for o in got["owners"]:
        for r in o["routines"]:
            m = pp.ROCKWELL_SAFETY_RE.search("\n".join(r.get("rungs") or r.get("lines") or []))
            if m:
                why.append("%s/%s contains safety instruction %s" % (o["name"], r["name"], m.group(1)))
    hits = sorted(set(n for n in names if ctx.name_is_suspected(n)))
    if hits:
        why.append("these names suggest safety functions: %s (if an engineer confirms one is not safety-rated, "
                   "--allow-suspected NAME releases it)" % ", ".join(hits[:10]) +
                   (" and %d more" % (len(hits) - 10) if len(hits) > 10 else ""))
    return "; ".join(why) or None


def parse_acd(path_, ctx):
    """EXPERIMENTAL. Rockwell .ACD: its rungs and structured text (acd_source.py) as the element tree an .L5X export gives
    for them, read by pp._parse_l5x. The coverage is always partial: what else an .ACD holds is listed as not read."""
    try:
        got = acd_source.read(path_, acd_source.mode(path_)["untested"])
        why = acd_safety(got, ctx)
        if why:
            raise acd_source.NotRead("it holds safety content, and an .ACD does not tell this reader which parts are safety "
                                     "logic: " + why)
    except acd_source.NotRead as e:
        acd_source.mode(path_)["refused"].append(os.path.basename(path_))
        return pp.not_read_project(path_, "rockwell-acd-unread", "Rockwell .ACD refused, so nothing in it was read: %s.%s"
                                % (e, acd_source.WAY_OUT))
    root = ET.Element("RSLogix5000Content")
    ctrl = ET.SubElement(root, "Controller")
    places = {True: ET.SubElement(ctrl, "AddOnInstructionDefinitions"), False: ET.SubElement(ctrl, "Programs")}
    closed, other = [], []
    for o in got["owners"]:
        owner = ET.SubElement(places[o["aoi"]], "AddOnInstructionDefinition" if o["aoi"] else "Program", Name=o["name"])
        rts = ET.SubElement(owner, "Routines")
        for r in o["routines"]:
            rid = "%s%s/%s" % ("AOI:" if o["aoi"] else "", o["name"], r["name"])
            if r.get("protected"):
                closed.append(rid)
                continue
            if r["type"] not in acd_source.LOGIC:
                other.append((rid, r["type"]))
                continue
            rt = ET.SubElement(rts, "Routine", Name=r["name"], Type=r["type"])
            content = ET.SubElement(rt, "RLLContent" if r["type"] == "RLL" else "STContent")
            for i, t in enumerate(r["rungs"] if r["type"] == "RLL" else r["lines"]):
                if r["type"] == "RLL":
                    ET.SubElement(ET.SubElement(content, "Rung", Number=str(i)), "Text").text = t
                else:
                    ET.SubElement(content, "Line", Number=str(i)).text = t
    project = pp._parse_l5x(path_, root, ctx)
    project["format"] = acd_source.FORMAT
    for k in ("_covered", "_tag_els", "_type_els"):
        project.pop(k, None)
    project["_acd"] = {"version": got["version"], "untested": got["untested"]}
    project["target"] = {"software_revision": got["version"]}
    pp.mark_not_read(project, acd_source.ITEM, acd_source.NOTE)
    for rid in closed:
        pp.mark_not_read(project, rid, "source-protected (encrypted); its logic cannot be read.")
    for rid, kind in other:
        pp.mark_not_read(project, rid, "%s routine: this reader takes ladder and structured text only from an .ACD." % kind)
    return project
