"""
superset_check.py - does the head's what-changed report say at least everything main's says, on every input?

For each pair of inputs it runs change_report.py from two copies of the scripts (main's and the head's), with
python3 -I from an empty folder, and lists every attention item, review question and element line of the graphical
section (and each network's summary line) that main's report has and the head's lacks, counted as a multiset.
Each such item is then explained by one of the classes below, or listed as UNEXPLAINED. A class is a mechanical
check against the two reports (never a judgement): for example E7 holds only when the head shows every rung text
main shows removed or added in that routine and names every name main's item gives.

  python3 tools/superset_check.py MAIN_SCRIPTS OUT [--head HEAD_SCRIPTS] [--pairs PAIRS.json] [--jobs N]

MAIN_SCRIPTS is a folder holding main's skills/rungstone-plc/scripts (for example from
`git worktree add /tmp/main <rev>`). Paths may be relative to the current folder. PAIRS.json is a list of {"set", "name", "fmt", "a", "b"}: two files or
folders per pair; without it, the before/after pairs under fixtures/plc are used. Results already in OUT are reused.
Writes OUT/superset.json, OUT/classified.json, OUT/unexplained.json and OUT/errored.json, prints counts by set
and format, and exits 1 when anything is unexplained or a run failed on either side.

Classes:
  E1  the same files not compared (the annotation worded differently)
  E2  an element removed and added in main, kept in the head (the same net count in that network)
  E3  the same network reported, and every name main's item gives is named there by head items of the same kind:
      attention items by attention items, element lines by element lines, review questions by questions of the
      same category, at the same place
  E4  the same connection, its element keys aside (the same net count of this wire added minus removed)
  E5  main asked about instruction names (mnemonics) as if they were tags
  E6  the same operand change, worded by the operand's name
  E7  the same routine, rungs paired differently: the head shows every rung text main shows removed or added there,
      and every name main's item gives
  E8  a rung removed and added in main, one changed rung in the head
  E9  main listed a label or a routine or task name (a control-flow operand) as a tag
  E10 identical copies paired differently; the head marks the copies that cannot be told apart; the same rung text
  E11 main listed rungs whose text did not change as removed or added because one rung on a side could not be
      read; the same rung text change in both, and the head states the unread rung
  E12 branch legs reordered: the head gives both orders; the rung holds the same instructions before and after
  E13 a network removed and one added in main; the head reports it moved, its text unchanged
  E14 an input that differs only by a control-flow instruction; the head lists that instruction and its wires
  E15 a rung text not read on a side: the head says so and shows the text change
  E16 branch legs reordered and an edit: the head gives the new order and names every instruction that differs
  E17 main says a block's operand changed, but the rung text (the same in both reports) holds that block unchanged
  E18 main's safety net found something no sentence named (a vague card); the head has no net finding at that
      place, reports that network, and names there every element the net named, by its kind and name together
  S   a network's summary line worded differently
"""

import argparse
import collections
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIX = os.path.join(ROOT, "fixtures", "plc")
CTX_ = {}

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.\[\]:]*")
STOP = set("contact coil block input output in out left right rail wire added removed changed parameter arg1 arg2 arg3 "
           "arg4 arg5 arg6 set reset was now from to the of a an and or not true false step transition sfc condition "
           "AND OR NOT XOR".split())

def norm(s):
    s = re.sub(r"\(Q\d+\)|\*\*Q\d+\*\*", "", s or "")
    return " ".join(s.split())

def where_key(w):
    """(routine, kind, number) from 'P/R rung 1', 'Main body 1', 'P/R rung 1-3'."""
    m = re.match(r"^(.*) (rung|body|sheet|network|chart|step|transition)s? ([\w.\-]+)$", w or "")
    return (m.group(1), m.group(3)) if m else (w, None)

def names(text):
    out = set()
    for t in re.findall(r"`([^`]*)`", text) or [text]:
        base = t.split(" [", 1)[0] if t.count("[") and " [" in t else t
        for n in NAME.findall(base if base.strip() else t):    # a nameless element (an SFC transition): its context
            if n.lower() not in STOP or (len(n) == 1 and n.isupper()):    # tag A, not the article
                n = n.rstrip(":.,")
                while n.count("]") > n.count("["):
                    n = n[:-1]
                out.add(re.sub(r"\.(?:in|out|sfc|condition|leg\d+|in\d+|out\d+)$", "", n))
    return out

CTX = re.compile(r" \[(?:[^\[\]]|\[[^\]]*\])*\]")


def strip_ctx(t):
    """An element key without what tells twins apart: its connections in brackets and its number."""
    return re.sub(r" #\d+", "", CTX.sub("", t))


def wire(raw):
    m = re.match(r"^\s*- wire (added|removed): (.*)$", raw)
    return (m.group(1), strip_ctx(m.group(2))) if m else None


def mnemonics(md):
    """Names the rung texts of a report use as instructions (FRD( ...), not as tags."""
    return set(re.findall(r"\b([A-Za-z_]\w*)\(", "\n".join(l for l in md.splitlines() if re.match(r"^[-+ ] [\w.]+: ", l))))


CTL = re.compile(r"\b(?:JMP|LBL|JSR|FOR|SFP|SFR|EVENT|JXR)\(\s*([A-Za-z_]\w*)", re.I)


def control_names(md):
    """Labels, routine and task names that control-flow instructions take in a report's rung texts."""
    return set(CTL.findall("\n".join(l for l in md.splitlines() if re.match(r"^[-+ ] [\w.]+: ", l))))


def param_change(raw):
    """(block, old, new) of a question about a changed operand or parameter, however the operand is named."""
    m = re.search(r"(?:Parameter `[^`]*` of|The [\w ]+? operand of|The Preset of) (.+?) changed \((.*) -> (.*?)\)\.", raw)
    return (m.group(1), m.group(2), m.group(3)) if m else None


def facts(js):
    d = json.load(open(js))
    if "_error" in d:
        return None
    items = []
    for x in d.get("attention", []):
        items.append(("attention", norm("%s | %s" % (x.get("where"), x.get("why"))), where_key(x.get("where")), x.get("why") or ""))
    for q in d.get("questions", []):
        t = q["question"]
        if t.startswith("The graphical (") and " changed (" in t:
            t = re.sub(r" changed \(.*?\)\. The questions above", " changed (...). The questions above", t)
        items.append(("questions", norm("%s | %s | %s" % (q.get("category"), q.get("where"), t)), where_key(q.get("where")), t))
    md = open(js[:-5] + ".md", encoding="utf-8").read() if os.path.exists(js[:-5] + ".md") else ""
    sec = md.split("## Graphical logic changes", 1)[1].split("\n## ", 1)[0] if "## Graphical logic changes" in md else ""
    routine, net = None, None
    for l in sec.splitlines():
        m = re.match(r"^### (.*) \(([^)]*)\)$", l)
        if m:
            routine = m.group(1)
            continue
        m = re.match(r"^- (\w+) ([\w.\-]+)[: ]", l)
        if m:
            net = m.group(2)
            items.append(("summary", norm(l), (routine, net), l))
            continue
        if l.startswith("  - "):
            items.append(("elements", norm(l), (routine, net), l))
    return items

def routine_texts(md):
    """Per routine of the graphical section: (removed rung texts, added rung texts, every name in them), numbers aside."""
    sec = md.split("## Graphical logic changes", 1)[1].split("\n## ", 1)[0] if "## Graphical logic changes" in md else ""
    out, routine = {}, None
    for l in sec.splitlines():
        m = re.match(r"^### (.*) \(([^)]*)\)$", l)
        if m:
            routine = m.group(1)
            out[routine] = (collections.Counter(), collections.Counter(), set(), set(), {})
            continue
        m = re.match(r"^([-+]) [\w.\-]+: (.*)$", l)
        if m and routine:
            out[routine][0 if m.group(1) == "-" else 1][" ".join(m.group(2).split())] += 1
            out[routine][2].update(NAME.findall(m.group(2)))
            out[routine][3].add(l.split(":", 1)[0][2:])
            out[routine][4][(m.group(1), l.split(":", 1)[0][2:])] = m.group(2)
    return out


def item_names(raw):
    """Names an item gives, with the old and new values of a changed operand or parameter."""
    key = re.match(r"^\s*(?:- (?:changed |added |removed )?)?((?:contact|coil|block|step|transition) .+?)(?:: | changed| was )", raw)
    n = names(raw) if "`" in raw or not key else names("`%s`" % key.group(1))
    pc = param_change(raw) or re.search(r"parameter \w+ (.+?) -> (.+)$", raw)
    if pc:
        for v in (pc[1:] if isinstance(pc, tuple) else pc.groups()):
            n |= set(NAME.findall(v))
    return set(x for x in n if x.lower() not in STOP or (len(x) == 1 and x.isupper())) - {"Parameter", "What"}


TWIN = re.compile(r"((?:contact|coil|block|step|transition|input|output|jump|label|return)\s+[^`#]*?)\s*#\d+")


def twin_base(raw):
    """The element a twin (an identical copy, numbered #n) is a copy of: its key, the connections and number aside."""
    m = TWIN.search(raw)
    return " ".join(CTX.sub("", m.group(1)).split()) if m else None


def twin_bases_said(lines):
    """Base keys of the elements a network's lines add, remove or mark as identical copies."""
    out = set()
    for l in lines:
        m = re.match(r"^\s*- (?:added|removed) (.*)$", l) or re.match(r"^\s*- (.*?) has \d+ identical copies", l)
        if m:
            out.add(" ".join(re.sub(r" #\d+", "", CTX.sub("", m.group(1))).split()))
    return out


def same_instructions(texts, num):
    """The rung (or rungs a-b) holds the same multiset of instructions with operands before and after."""
    nums = num.split("-")
    old = collections.Counter(); new = collections.Counter()
    for (sign, n), t in texts.items():
        if n in nums or (len(nums) == 2 and nums[0].isdigit() and nums[1].isdigit() and n.isdigit()
                         and int(nums[0]) <= int(n) <= int(nums[1])):
            (old if sign == "-" else new).update(re.findall(r"[A-Za-z_]\w*\([^()]*\)", t))
    return bool(old) and old == new


CF = r"(?:LBL|JMP|JSR|SBR|RET|UID|UIE|NOP|MCR|TND|AFI|EOT|FOR|BRK|JXR|SFP|SFR|EVENT)#\d+\.out"


def control_flow_only(raw, w, head):
    """Main's 'input ... now comes from' line differs only by a control-flow instruction the head lists, added or
    removed, in the same network (with the wires to and from it)."""
    m = re.match(r"^\s*- input (.*?) now comes from: (.*) \(was: (.*)\)$", raw)
    if not m:
        return False
    tok = lambda e: set(re.findall(r"[A-Za-z_][\w.\[\]#]*", e)) - {"AND", "OR", "NOT"}
    diff = tok(m.group(2)) ^ tok(m.group(3))
    cf = set(t for t in diff if re.match(CF + "$", t))
    lines = [h[3] for h in head if h[2] == w and h[0] == "elements"]
    if not cf or not all(any(re.search(r"(?:added|removed) block %s \(control-flow instruction" % c.split("#")[0], l)
                             for l in lines) for c in cf):
        return False
    wired = set()
    for l in lines:
        if "wire " in l:
            wired |= set(re.sub(r"\.(?:in|out)$", "", n) for n in re.findall(r"(?:contact|coil|block) ([A-Za-z_][\w.\[\]]*)", l))
    return diff - cf <= wired | {"TRUE"}


def moved(w, head):
    """The head says this network moved, from or to the number main reports as removed or added."""
    if not w[1]:
        return False
    return any(re.search(r"moved from \w+ %s to|to \w+ %s\b|^\W*\w+ %s: moved from|\b\w+ %s moved from" % ((re.escape(w[1]),) * 4), h[3])
               for h in head if h[2][0] == w[0])


def reorder_and_edit(raw, w, head, texts):
    """The head says this rung's legs run in a new order, and every instruction that differs between the old and
    the new rung text is named by a head line at this rung; main's item names nothing the head lines or the rung
    text do not."""
    hl = [h[3] for h in head if h[2] == w]
    if not w[1] or not any("in a different order" in l for l in hl):
        return False
    old, new = collections.Counter(), collections.Counter()
    for (sign, n), t in texts.items():
        if n == w[1]:
            (old if sign == "-" else new).update(re.findall(r"[A-Za-z_]\w*\([^()]*\)", t))
    if not old or not new:
        return False
    said = set()
    for l in hl:
        if "in a different order" not in l:
            said |= names(l)
    for ins in (old - new) + (new - old):
        ops = [o.strip() for o in ins[ins.index("(") + 1:-1].split(",") if re.match(r"[A-Za-z_]", o.strip())]
        if ops and not any(o in said for o in ops):
            return False
    text_names = set()
    for (sign, n), t in texts.items():
        if n == w[1]:
            text_names |= set(NAME.findall(t))
    return item_names(raw) <= said | text_names


def unchanged_block(raw, w, texts):
    """Main says a block's operand changed, but the rung's text (the same in both reports) holds the same
    instructions of that kind, with the same operands, before and after."""
    pc = param_change(raw)
    if not pc or not w[1]:
        return False
    op = pc[0].split(" [")[0].split(" ")[-1].upper()
    old, new = collections.Counter(), collections.Counter()
    for (sign, n), t in texts.items():
        if n == w[1]:
            (old if sign == "-" else new).update(
                i for i in re.findall(r"([A-Za-z_]\w*\([^()]*\))", t) if i.split("(")[0].upper() == op)
    return bool(old) and old == new


def e5(raw, w, mn, htext):
    """Main's 'no longer appear' item names only instruction names or control-flow operands beyond what a head
    item in the same place names, or names nothing else."""
    said = re.findall(r"`([^`]*)`", raw.split(" no longer appear", 1)[0])
    rest = set(n for n in said if n not in mn)
    if not rest:
        return bool(said)
    return any(rest <= set(re.findall(r"`([^`]*)`", h.split(" no longer appear", 1)[0]))
               for h in htext[w] if "no longer appear" in h)


NET_KINDS = ["in var", "out var", "inout var", "macro step", "jump step", "action block", "left rail", "right rail",
             "block", "contact", "coil", "comment", "element", "step", "stop", "transition", "action", "branch",
             "connector", "continuation", "label", "jump", "return"]
NET_ELEMENT = re.compile(r"^(?:.*the safety net found: )?(%s)(?: (.*))? was (?:removed|added) or changed and no sentence "
                         r"names it$" % "|".join(re.escape(k) for k in NET_KINDS))


NET_KIND_WORDS = {"in var": "input", "out var": "output", "inout var": "in/out"}


NET_NOTHING = re.compile(r"^the network's (elements|connections|execution order)(?:, (elements|connections|execution "
                         r"order))*(?:, (elements|connections|execution order))? changed and no change was reported$")
ELEMENT_LINE = re.compile(r"^\s*- (?:added |removed |changed |comment .* (?:moved from|is now attached|is no longer "
                          r"attached))")
WIRE_LINE = re.compile(r"^\s*- (?:wire (?:added|removed): |input .* now comes from: |reconnected )")


NET_ANY = re.compile(r"the network's [\w, ]+ changed and no change was reported|could not say exactly what|safety net "
                     r"found")


def net_reasons(raw):
    """The safety net's reasons in an item, each as written: in brackets in a vague card's sentence, after "the
    safety net found:" in an element line. None when the item holds none that can be read."""
    m = re.search(r"could not say exactly what \((.*)\)\.", raw)
    if m:
        body = m.group(1)
    else:
        m = re.match(r"^\s*- the safety net found: (.*)$", raw)
        if not m:
            return None
        body = m.group(1)
    parts = [x.strip() for x in body.split("; ") if x.strip()]
    return parts or None


def net_finding_covered(raw, w, head):
    """Main's item is the safety net's (a vague card, its question, or a "the safety net found" line), and every
    reason in it is matched by something real in the head's element lines at that place, with no net finding of
    the head's own there:
      - "<kind> <name> was removed/added or changed and no sentence names it": a head line names that element by
        its kind and name together ("block TOFR_01", also in "block TOFR_01.ACC"; the net's "in var 100" is the
        report's "input 100"), never by its name alone, and never an element with no name;
      - "the network's elements/connections changed and no change was reported": the head has an element line
        (added, removed, changed, a comment moved) for elements and a wire line for connections.
    Any other reason (an execution order, a rung text, a kind this does not know) or an item whose reasons cannot be
    read is never explained here."""
    reasons = net_reasons(raw)
    if not reasons:
        return False
    here = [h[3] for h in head if h[2] == w]
    lines = [h[3] for h in head if h[2] == w and h[0] == "elements"]   # every reason below needs one of these
    if any(NET_ANY.search(h) for h in here):
        return False
    for r in reasons:
        x = NET_ELEMENT.match(r)
        if x:
            kind, name = x.group(1), (x.group(2) or "").strip()
            if not name:
                return False
            label = "%s %s" % (NET_KIND_WORDS.get(kind, kind), name)
            if not any(re.search(re.escape(label) + r"(?![\w])", l) for l in lines):
                return False
            continue
        x = NET_NOTHING.match(r)
        if x:
            what = set(g for g in x.groups() if g)
            if "execution order" in what:
                return False
            if "elements" in what and not any(ELEMENT_LINE.match(l) for l in lines):
                return False
            if "connections" in what and not any(WIRE_LINE.match(l) for l in lines):
                return False
            continue
        return False
    return True


def same_kind(k, t, w):
    """Where an item stands and what it is, for E3: an attention item, an element line (or a network's summary
    line) and a review question of one category are only matched with head items of the same kind at that place."""
    if k == "questions":
        return (k, w, t.split(" | ", 1)[0])
    return ("elements" if k == "summary" else k, w)


def classify(main, head):
    hcount = collections.Counter((k, t) for k, t, w, raw in head)
    mcount = collections.Counter((k, t) for k, t, w, raw in main)
    lacking = []
    for (k, t), v in mcount.items():
        for _ in range(v - min(v, hcount.get((k, t), 0))):
            lacking.append(next(x for x in main if x[0] == k and x[1] == t))
    if not lacking:
        return []
    hnames = collections.defaultdict(set)    # names the head says per (routine, number) and per routine
    hsame = collections.defaultdict(set)     # names the head says per place in items of one kind (and category)
    hwhere = set()
    for k, t, w, raw in head:
        hnames[w] |= names(raw)
        hnames[(w[0], None)] |= names(raw)
        hsame[same_kind(k, t, w)] |= names(raw)
        hwhere.add(w)
    hfiles = set()
    for k, t, w, raw in head:
        if t.startswith("files not compared"):
            hfiles |= set(re.findall(r"`([^`]*)`", raw))
    # E2: added/removed of one element in one network in main that cancel (head: kept)
    def base(raw):
        m = re.match(r"^\s*- (added|removed) (.*)$", raw)
        if m:
            return re.sub(r" #\d+$", "", strip_ctx(m.group(2))).strip()
        m = re.match(r"^`([^`\[]+?)(?: \[[^`]*)?` was (added|removed)", raw)
        if m:
            return m.group(1).strip()
        m = re.match(r"^Block `([^`\[]+?)(?: \[[^`]*)?` was (added|removed)", raw)
        if m:
            return "block " + m.group(1).strip()
        m = re.match(r"^(.+?) was (removed from|added to) the sequence", raw)
        return re.sub(r" #\d+$", "", strip_ctx(m.group(1))).strip() if m else None
    def sign(raw):
        if re.search(r"\badded\b|is now written", raw):
            return 1
        if re.search(r"\bremoved\b|no longer written", raw):
            return -1
        return 0
    net_m, net_h = collections.Counter(), collections.Counter()
    for src, ctr in ((main, net_m), (head, net_h)):
        for k, t, w, raw in src:
            b = base(raw)
            if b and k in ("elements", "questions"):
                ctr[(k, w, b)] += sign(raw)
    # E4: wires named by keys with connections in them: the same connection, the keys aside
    wm, wh = collections.Counter(), collections.Counter()
    for src, ctr in ((main, wm), (head, wh)):
        for k, t, w, raw in src:
            x = wire(raw)
            if x:
                ctr[(w, x)] += 1
    mn = CTX_["mnemonics"] | CTX_["control"]
    htext = collections.defaultdict(list)
    for k, t, w, raw in head:
        htext[w].append(raw.replace("(none)", "wired, not a constant"))
    out = []
    for k, t, w, raw in lacking:
        b = base(raw)
        x = wire(raw) if k == "elements" else None
        other = ("removed" if x[0] == "added" else "added", x[1]) if x else None
        tick = re.findall(r"`([^`]*)`", raw)
        if x and wm[(w, ("added", x[1]))] - wm[(w, ("removed", x[1]))] == wh[(w, ("added", x[1]))] - wh[(w, ("removed", x[1]))]:
            cls = "E4 the same connection (keys aside): same net count of this wire added minus removed in main and head"
        elif k in ("attention", "questions") and "no longer appear" in raw and tick and e5(raw, w, mn, htext):
            gone = set(re.findall(r"`([^`]*)`", raw.split(" no longer appear", 1)[0])) & mn
            cls = ("E9 main listed a label or routine/task name (a control-flow operand) as a tag"
                   if gone & CTX_["control"] and not gone & CTX_["mnemonics"] else "E5 main asked about instruction names (mnemonics), not tags")
        elif k in ("attention", "questions") and param_change(raw) and any(
                param_change(raw)[0].split(" ")[-1] in h and "%s -> %s" % param_change(raw)[1:] in h
                for h in htext[w]):
            cls = "E6 the same operand change, worded by the operand's name"
        elif t.startswith("files not compared") and set(re.findall(r"`([^`]*)`", raw)) <= hfiles:
            cls = "E1 same files not compared (annotation worded differently)"
        elif k == "summary":
            cls = "S summary line worded differently"
        elif b and k in ("elements", "questions") and net_m[(k, w, b)] == net_h[(k, w, b)] and w in hwhere:
            cls = "E2 removed and added in main, kept in head (same net count)"
        elif b and k == "attention" and net_m[("questions", w, b)] == net_h[("questions", w, b)] and w in hwhere:
            cls = "E2 removed and added in main, kept in head (same net count)"
        elif w in hwhere and names(raw) and names(raw) <= hsame[same_kind(k, t, w)]:
            cls = "E3 same network reported, every name main gives is named there by a head item of the same kind"
        elif raw.startswith(("This rung was added", "This rung was removed")) and w in hwhere:
            cls = "E8 removed and added in main, one changed rung in head"
        elif w[0] in CTX_["rt_main"] and w[0] in CTX_["rt_head"] and item_names(raw) and all(
                CTX_["rt_head"][w[0]][i][t] >= CTX_["rt_main"][w[0]][i][t] for i in (0, 1) for t in CTX_["rt_main"][w[0]][i]) and \
                item_names(raw) <= (hnames[(w[0], None)] | CTX_["rt_head"][w[0]][2]):
            cls = ("E7 same routine, rungs paired differently: the head shows every rung text main shows removed or "
                   "added there, and every name main's item gives")
        elif w[1] and w[0] in CTX_["rt_head"] and any(h[2] == w and re.search(r"in a different order|leg order", h[3]) for h in head) \
                and same_instructions(CTX_["rt_head"][w[0]][4], w[1]):
            cls = ("E12 branch legs reordered: the head says the legs run in a new order and gives both orders; main "
                   "listed the moved elements as removed and added; the rung holds the same instructions before and after")
        elif twin_base(raw) and param_change(raw) and any(
                h[2] == w and "in a different order" in h[3] and
                all(v in h[3] for v in param_change(raw)[1:]) for h in head):
            cls = ("E12 branch legs reordered: main read it as identical copies whose operands changed; the head says "
                   "the legs run in a new order and gives both orders, with these operands")
        elif w[0] in CTX_["rt_head"] and reorder_and_edit(raw, w, head, CTX_["rt_head"][w[0]][4]):
            cls = ("E16 branch legs reordered and an edit: the head gives the new order and states every instruction "
                   "that differs; main paired by place and listed moved elements as removed and added")
        elif w[0] in CTX_["rt_head"] and w[0] in CTX_["rt_main"] and CTX_["rt_main"][w[0]][:2] == CTX_["rt_head"][w[0]][:2] and \
                unchanged_block(raw, w, CTX_["rt_head"][w[0]][4]):
            cls = ("E17 main says a block's operand changed, but the rung text both reports show holds that block "
                   "unchanged (main paired it with another copy); the head reports the rung")
        elif raw.startswith(("This sheet was", "This network was", "This rung was", "This chart was")) and moved(w, head):
            cls = "E13 main reported a network removed and one added; the head reports it moved (its text unchanged)"
        elif k == "elements" and control_flow_only(raw, w, head):
            cls = ("E14 the input differs only by a control-flow instruction (not a condition); the head lists that "
                   "instruction added or removed, with what it does and its wires")
        elif w[1] and any(h[2] == w and "its rung text was not read" in h[3] for h in head) and w[0] in CTX_["rt_head"] and \
                any(n in CTX_["rt_head"][w[0]][3] for n in w[1].split("-")):
            cls = ("E15 the rung text could not be read on a side: the head says so plainly and shows the rung's text "
                   "change; main compared what it guessed")
        elif twin_base(raw) and w[0] in CTX_["rt_main"] and w[0] in CTX_["rt_head"] and CTX_["rt_main"][w[0]][:2] == CTX_["rt_head"][w[0]][:2] and \
                twin_base(raw) in twin_bases_said(h[3] for h in head if h[0] == "elements" and h[2] == w):
            cls = ("E10 identical copies paired differently: main reported a change to one copy (and a removal or "
                   "addition of another); the head reports copies removed or added and marks those that cannot be "
                   "told apart; both show the same rung text change")
        elif w[0] in CTX_["rt_main"] and w[0] in CTX_["rt_head"] and CTX_["rt_main"][w[0]][:2] == CTX_["rt_head"][w[0]][:2] and w[1] and not any(
                n in CTX_["rt_main"][w[0]][3] for n in w[1].split("-")) and CTX_["unread_head"].get(w[0]):
            cls = ("E11 main listed rungs whose text did not change as removed or added (one rung on a side could "
                   "not be read); both show the same rung text change, and the head states the unread rung")
        elif net_finding_covered(raw, w, head):
            cls = ("E18 main's safety net found something no sentence named; at that place the head's element lines "
                   "name every element the net named (and report the network), with no net finding of its own")
        else:
            cls = "UNEXPLAINED"
        out.append((cls, k, w, raw))
    return out


def fixture_pairs():
    fx = [("ai_change/before", "ai_change/after"), ("declaration_changes/v1", "declaration_changes/v2"),
          ("stl/v1", "stl/v2"), ("twincat_diff/v1", "twincat_diff/v2"), ("twincat_patterns/v1", "twincat_patterns/v2"),
          ("twincat_project/v1", "twincat_project/v2"),
          ("codesys_diff/Dosing_v1_PLCopen.xml", "codesys_diff/Dosing_v2_PLCopen.xml")]
    return [{"set": "fixtures", "name": "f%02d" % i, "fmt": a.split("/")[0], "a": os.path.join(FIX, a),
             "b": os.path.join(FIX, b)} for i, (a, b) in enumerate(fx)]


def run(scripts, a, b, js, empty):
    if os.path.exists(js):
        return
    try:
        p = subprocess.run([sys.executable, "-I", os.path.join(scripts, "change_report.py"), a, b, "-o", js,
                            "--md", js[:-5] + ".md"], cwd=empty, capture_output=True, text=True, timeout=1200)
        if p.returncode != 0 or not os.path.exists(js):
            json.dump({"_error": p.stderr[-800:], "_rc": p.returncode}, open(js, "w"))
    except subprocess.TimeoutExpired:
        json.dump({"_error": "timeout", "_rc": None}, open(js, "w"))


def explain(out, name):
    fm = facts(os.path.join(out, "main", name + ".json"))
    fh = facts(os.path.join(out, "head", name + ".json"))
    if fm is None or fh is None:
        return None
    CTX_.clear()
    CTX_.update(mnemonics=set(), control=set(), rt_main={}, rt_head={}, unread_head=collections.Counter())
    for who in ("main", "head"):
        p = os.path.join(out, who, name + ".md")
        md = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
        CTX_["mnemonics"] |= mnemonics(md)
        CTX_["control"] |= control_names(md)
        CTX_["rt_" + who] = routine_texts(md)
        if who == "head":
            routine = None
            for l in md.splitlines():
                m = re.match(r"^### (.*) \(([^)]*)\)$", l)
                if m:
                    routine = m.group(1)
                elif "its rung text was not read" in l:
                    CTX_["unread_head"][routine] += 1
    return classify(fm, fh)


def errored_side(out, who, name):
    with open(os.path.join(out, who, name + ".json"), encoding="utf-8") as f:
        return "_error" in json.load(f)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    ap.add_argument("main_scripts")
    ap.add_argument("out")
    ap.add_argument("--head", default=os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))
    ap.add_argument("--pairs")
    ap.add_argument("--jobs", type=int, default=6)
    args = ap.parse_args()
    # change_report runs from an empty folder: every path is made absolute here (relative to the current folder)
    args.main_scripts, args.out, args.head = (os.path.abspath(x) for x in (args.main_scripts, args.out, args.head))
    pairs = json.load(open(args.pairs)) if args.pairs else fixture_pairs()
    for p in pairs:
        p["a"], p["b"] = os.path.abspath(p["a"]), os.path.abspath(p["b"])
    for who, scripts in (("main", args.main_scripts), ("head", args.head)):
        if not os.path.isfile(os.path.join(scripts, "change_report.py")):
            ap.error("%s scripts folder %s holds no change_report.py" % (who, scripts))
    for who in ("main", "head"):
        os.makedirs(os.path.join(args.out, who), exist_ok=True)
    empty = tempfile.mkdtemp()

    def one(p):
        for who, scripts in (("main", args.main_scripts), ("head", args.head)):
            run(scripts, p["a"], p["b"], os.path.join(args.out, who, p["name"] + ".json"), empty)

    with concurrent.futures.ThreadPoolExecutor(args.jobs) as ex:
        list(ex.map(one, pairs))
    json.dump(pairs, open(os.path.join(args.out, "superset.json"), "w"), indent=1)
    by, tot, une, everything = collections.defaultdict(collections.Counter), collections.Counter(), [], []
    errored = []
    for p in pairs:
        key = (p["set"], p.get("fmt", "-"))
        by[key]["pairs"] += 1
        res = explain(args.out, p["name"])
        if res is None:    # a run that failed on either side is a failure, never explained
            by[key]["errors"] += 1
            errored.append((p["set"], p["name"], [who for who in ("main", "head") if errored_side(args.out, who,
                                                                                                  p["name"])]))
            continue
        for cls, k, w, raw in res:
            by[key]["%s %s" % (k, cls.split(" ")[0])] += 1
            tot[(k, cls)] += 1
            everything.append((p["set"], p["name"], cls.split(" ")[0], k, w, raw[:400]))
            if cls == "UNEXPLAINED":
                une.append((p["set"], p["name"], k, w, raw[:300]))
    for k in sorted(by):
        print(k, dict(by[k]))
    print()
    for k, v in sorted(tot.items()):
        print(v, k)
    json.dump(une, open(os.path.join(args.out, "unexplained.json"), "w"), indent=1)
    json.dump(everything, open(os.path.join(args.out, "classified.json"), "w"), indent=1)
    json.dump(errored, open(os.path.join(args.out, "errored.json"), "w"), indent=1)
    print("unexplained", len(une))
    print("errored pairs", len(errored), "".join("\n  %s %s: %s failed" % (s, n, " and ".join(w)) for s, n, w in errored))
    return 1 if une or errored else 0


if __name__ == "__main__":
    sys.exit(main())
