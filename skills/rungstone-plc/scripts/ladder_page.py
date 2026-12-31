"""
ladder_page.py - the ladder comparison as one HTML page: every changed ladder routine, whole, before and after.

diff_exports.py calls page() when --ladder-html is given. The what-changed page (rung_page.py) shows the changed
rungs only; this one shows each changed, added or removed ladder routine from its first rung to its last, old on the
left and new on the right, with what changed marked in place and the review questions (review_change.py) in the row
of the rung they are about. The drawing, the marks, the numbered sentences and the rung text all come from
rung_page.py; nothing is compared again here.

What is drawn: rungs held as Logix rung text (Rockwell L5X and L5K, and rung text files in that form) and PLCopen XML
ladder bodies. Any other ladder (Siemens LAD, SLC 500 ASCII text, a rung that could not be read) is shown as its
text, with the reason, and counted. A rung with a safety instruction is named, never shown.

The rule the page is built on: each rung or network of a shown routine, on each side, is on the page exactly once,
as a drawing, as text, listed (an unchanged rung as one line of text, when there are too many to draw: MAX_FOLDED) or
as withheld. page() counts them against the parsed routine and raises RungLost when one is
missing or doubled, so a page that lost a rung is never written. What the page does not cover (other languages, tags,
data types, files not read) is named at its end, with the full text of the comparison.

One self-contained file: no scripts, no network references, inline SVG, everything from an export escaped.
"""

import difflib
import re

import graph_diff as gd
import graph_model as gm
import page_text as pt
import parse_project as pp
import review_change as rc
import rung_page as rp

e = rp.e
LADDER = ("RLL", "LD", "LAD")
CONTEXT = 2       # unchanged rungs left open on each side of a change; the rest of a longer run is folded
# What is drawn is bounded, so that a page about a long routine still opens. A changed rung is always drawn.
MAX_FOLDED = 200  # folded unchanged rungs drawn on one page; a run that does not fit is listed as its text instead
MAX_WHOLE = 400   # drawn rungs that are no card: of added and removed routines, or with a new comment or spelling only
SIDES = (("old", "Before"), ("new", "After"))
CSS = rp.CSS + """
.row{margin:0 0 10px}.row.same .panel,.row.text .panel,.row.withheld .panel{margin:0}
.row.same .phead{color:#57606a;font-weight:400}.badge.b-text{background:#ddf4ff}
details.fold{margin:0 0 10px;border:1px dashed #8c959f;border-radius:6px;padding:6px 10px;background:#fff}
details.fold>summary{cursor:pointer;color:#57606a}details.fold[open]>summary{margin-bottom:8px}
.li{margin:3px 0;font-family:ui-monospace,monospace;font-size:12px;overflow-wrap:anywhere}.li .comment{margin:2px 0}
table.count td,table.count th{padding:2px 10px;text-align:right}table.count td:first-child{text-align:left}
"""


class RungLost(Exception):
    """A rung or network of a routine is not on the page exactly once: the page must not be written."""


# --------------------------------------------------------------------------
# A routine as its rungs (or networks), and the rows that pair them
# --------------------------------------------------------------------------

class Unit(object):
    """One rung or network of one side. state: "read" (a graph), "text" (not read as a graph) or "withheld"."""
    def __init__(self, number, state, net=None, text="", comment=None, why=None, edit=None, kind="rung"):
        self.number, self.state, self.net, self.text = number, state, net, text
        self.comment, self.why, self.edit, self.kind = comment, why, edit, kind

    def key(self):
        if self.state == "read" and "text" not in self.net:
            return "net " + gd.norm_text(rp.net_text(self.net))
        return self.state + " " + gd.norm_text(self.text)


def is_ladder(r):
    lang = (r.get("language") or "").upper()
    return lang in LADDER or (not lang and bool(r.get("rungs")))


def units_of(r):
    """Every rung or network the parsed routine holds, in order, none left out."""
    out = []
    for x in (r or {}).get("rungs") or []:
        n, text = x.get("number"), x.get("text") or ""
        if x.get("withheld"):
            out.append(Unit(n, "withheld", text=text))
            continue
        net = gm.rll_graph(text, n, comment=x.get("comment"))
        gaps = net.get("gaps")
        out.append(Unit(n, "text" if gaps else "read", net, text, x.get("comment"), "; ".join(gaps or []) or None,
                        x.get("type")))
    if out:
        return out
    for x in (r or {}).get("networks") or []:
        n, g, comment = x.get("number"), x.get("graph"), x.get("comment") or x.get("title")
        if x.get("withheld"):
            out.append(Unit(n, "withheld", kind="network"))
        elif g:
            out.append(Unit(n, "read", g, comment=g.get("comment") or comment, kind=g.get("kind") or "network"))
        else:
            out.append(Unit(n, "text", text=x.get("text") or "", comment=comment, kind="network",
                            why="this network was read as text only"))
    return out


class Row(object):
    """One line of the page: a card (d, a difference graph_diff found) or a pair of units with none."""
    def __init__(self, old=None, new=None, d=None):
        self.old, self.new, self.d = old, new, d   # old, new: index into the side's units


def place_of(net, units, used):
    """The index of the unit a compared network is (the same object, or the same rung number and text)."""
    for i, u in enumerate(units):
        if i not in used and u.net is not None and (u.net is net or (
                "text" in net and u.number == net.get("number") and u.net.get("text") == net["text"])):
            used.add(i)
            return i
    raise RungLost("the comparison names %s %s, which the routine does not hold" % (net.get("kind"), net.get("number")))


def rows_of(ua, ub, diffs):
    """Rows covering both sides: the differences found, then everything else paired by its text, in the new
    version's order, with what the old version alone holds after the rung it followed there."""
    used_a, used_b, rows = set(), set(), []
    for d in diffs:
        o, n = d["_nets"]
        rows.append(Row(place_of(o, ua, used_a) if o is not None else None,
                        place_of(n, ub, used_b) if n is not None else None, d))
    left_a = [i for i in range(len(ua)) if i not in used_a]
    left_b = [j for j in range(len(ub)) if j not in used_b]
    sm = difflib.SequenceMatcher(None, [ua[i].key() for i in left_a], [ub[j].key() for j in left_b], autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        a, b = left_a[i1:i2], left_b[j1:j2]
        if op == "equal" or len(a) == len(b) and all(ua[i].state == ub[j].state for i, j in zip(a, b)):
            rows += [Row(i, j) for i, j in zip(a, b)]
        else:
            rows += [Row(i, None) for i in a] + [Row(None, j) for j in b]
    out = sorted((r for r in rows if r.new is not None), key=lambda r: r.new)
    for r in sorted((r for r in rows if r.new is None), key=lambda r: r.old):
        at = 0
        for k, x in enumerate(out):   # after the nearest earlier old rung that did not move away
            if x.old is not None and x.old < r.old and not (x.d or {}).get("moved_rung"):
                at = k + 1
        out.insert(at, r)
    return out


def check_rows(rows, ua, ub, where):
    for side, units, got in (("before", ua, [r.old for r in rows if r.old is not None]),
                             ("after", ub, [r.new for r in rows if r.new is not None])):
        if sorted(got) != list(range(len(units))):
            raise RungLost("%s: %d of %d rungs or networks of the %s version have a place on the page"
                           % (where, len(set(got)), len(units), side))


# --------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------

class LadderPage(rp.Page):
    def __init__(self, res, keep, labels):
        self.res = res
        self.questions = rc.review(res)["questions"]
        items = [{"where": q["where"], "why": q["question"], "ref": q["id"], "category": q["category"]}
                 for q in self.questions]
        rp.Page.__init__(self, {"attention": items, "questions": self.questions}, keep, labels)
        self.items = items
        self.count = dict((k, {"old": 0, "new": 0}) for k in ("rungs", "drawn", "text", "listed", "withheld"))
        self.text_units = []
        self.fold_left, self.whole_left = MAX_FOLDED, MAX_WHOLE
        self.asked = {"beside_rungs": 0, "routine": 0, "elsewhere": 0}
        self.done = set()        # id(question item) already on the page
        self.safety = dict((s["name"], s) for s in res.get("safety") or [])

    # ---- questions
    def sort_questions(self, k, diffs):
        """Before the cards of routine k are drawn: a question about a range of rungs goes to the first card in
        the range that marks what it names; one about a withheld rung is kept for that rung's row (its number can
        be another rung's number on the other side)."""
        held = []
        for a in self.items:
            w = a["where"] or ""
            if not w.startswith(k + " "):
                continue
            if a["category"] == "safety" and w in self.safety:
                self.att_where[w] = [x for x in self.att_where.get(w, []) if x is not a]
                held.append(a)
                continue
            m = re.match(r"(?:rung|network|line) (\d+)(?:\.\d+)*-(\d+)(?:\.\d+)*$", w[len(k) + 1:])
            if not m or any(self.card_where(k, d) == w for d in diffs):
                continue
            lo, hi = int(m.group(1)), int(m.group(2))
            near = [d for d in diffs if any(str(d.get(s)).isdigit() and lo <= int(d[s]) <= hi for s in ("new", "old"))]
            named = [d for d in near if any(rp.attention_ids(a, *(list(d["_nets"]) + [self.marks(d)])).values())]
            if near:
                d = (named or near)[0]
                self.att_where[w] = [x for x in self.att_where.get(w, []) if x is not a]
                moved = dict(a, why="(about %s) %s" % (w[len(k) + 1:], a["why"]))
                self.items[[id(x) for x in self.items].index(id(a))] = moved
                self.att_where.setdefault(self.card_where(k, d), []).append(moved)
                self.att_card[id(moved)] = id(d)
        return held

    @staticmethod
    def marks(d):
        if "_marks" not in d:
            d["_marks"] = rp.exact_marks(*d["_nets"], aliases=d.get("_aliases"))
        return d["_marks"]

    def question_list(self, items, bucket, with_where=True):
        if not items:
            return []
        self.asked[bucket] += len(items)
        self.done.update(id(a) for a in items)
        return ['<ul class="changes">%s</ul>' % "".join(
            '<li data-q="%s"><span class="num attention">%s</span> %s%s</li>' % (
                e(a["ref"]), e(a["ref"]), "<b>%s</b>: " % e(a["where"]) if with_where else "", rp.say_html(a["why"]))
            for a in items)]

    # ---- one row
    def tally(self, side, state, k, u):
        self.count["rungs"][side] += 1
        self.count[state][side] += 1
        if state == "text":
            w = "%s %s %s" % (k, u.kind, u.number)
            if w not in self.text_units:
                self.text_units.append(w)

    def cell(self, side, title, u, other, state, fmt, hl=None):
        """One side of a row that is no card: the drawing, the text, or why there is neither."""
        out = ['<div class="side"><div class="lab">%s: %s</div>' % (title, e(self.labels[0 if side == "old" else 1]))]
        if u is None:
            return out + ['<div class="none">Not in this version.</div></div>']
        out.append('<div data-unit="%s">' % side)
        if state == "withheld":
            s = self.safety.get("%s %s" % (self.routine_id, "%s %s" % (u.kind, u.number))) or {}
            out.append('<div class="none">Withheld: %s. Its content is not shown and not compared here%s.</div>' % (
                e(s.get("reason") or "safety-related"), e("; " + s["change"]) if s.get("change") else ""))
            return out + ["</div></div>"]
        comment = {"comment": u.comment}
        out.append(self.comment_html(comment, {"comment": other.comment} if other is not None else None))
        if u.edit:
            out.append('<div class="fallback">Rung type in the export: %s (not a plain rung; an online edit, say). '
                       'Rungstone does not compare the type.</div>' % e(u.edit))
        if state == "drawn":
            out.append('<div class="draw">%s</div>' % rp.draw_net(u.net, fmt, hl)[0])
        else:
            text = u.text if u.net is None or "text" in u.net else rp.net_text(u.net)
            out.append('<div class="draw"><pre>%s</pre></div>' % e(text or "(empty)"))
        return out + ["</div></div>"]

    def plain_row(self, k, row, ua, ub, fmts, whole=None, held=()):
        """A row graph_diff reported no difference for, or a rung of a routine that is new or gone as a whole."""
        pair = {"old": ua[row.old] if row.old is not None else None, "new": ub[row.new] if row.new is not None else None}
        have = [u for u in pair.values() if u is not None]
        why = None
        if any(u.state == "withheld" for u in have):
            state = "withheld"
        else:
            why = next((u.why for u in have if u.state == "text"), None)
            for side, u in pair.items():
                if u is not None and not why:
                    ok, no = rp.drawable(u.net, fmts[side])
                    why = None if ok else no
            state = "text" if why else "drawn"
        both = len(have) == 2
        differs = both and pair["old"].key() != pair["new"].key()
        u = pair["new"] or pair["old"]
        head = "%s %s" % (u.kind.capitalize(), u.number)
        if both and pair["old"].number != pair["new"].number:
            head += " (was %s)" % pair["old"].number
        if whole:
            badge, note = whole, ""
        elif state == "withheld":
            badge, note = "safety", ""
        elif differs and state == "text":
            badge, note = "changed", "the text differs; not compared element by element"
        elif differs:
            badge, note = "unchanged", "the text differs in spelling or spacing only: the same elements, connected the same way"
        elif not both:
            badge, note = "text", "in the %s version only, as text" % ("after" if pair["old"] is None else "before")
        else:
            badge, note = "unchanged", ""
        if both and pt.words(pair["old"].comment) != pt.words(pair["new"].comment):
            note += ("; " if note else "") + "the rung comment changed"
            badge = "comment" if badge == "unchanged" else badge
        if state == "drawn" and (whole or note):
            self.whole_left -= 1
            if self.whole_left < 0:
                state, why = "text", ("this page draws at most %d rungs of added or removed routines and of rungs where "
                                      "only the comment or the spelling differs" % MAX_WHOLE)
        cls = "same" if state == "drawn" else state
        out = ['<div class="row %s" data-old="%s" data-new="%s"><div class="panel net"><div class="phead">%s '
               '<span class="badge b-%s">%s</span> <span class="mono">%s</span></div>' % (
                   cls, "" if row.old is None else e(pair["old"].number), "" if row.new is None else e(pair["new"].number),
                   e(head), e({"comment": "changed"}.get(badge, badge)), e(badge), e(note))]
        if state == "text":
            out.append('<div class="fallback"><b>Not drawn, shown as text:</b> %s.</div>' % e(why))
        cells, widest = [], 0
        for side, title in SIDES:
            u = pair[side]
            if whole and u is None:
                continue
            hl = dict((x["id"], whole) for x in u.net["nodes"] if x["kind"] not in rp.RAILS) if whole and state == "drawn" else None
            cells += self.cell(side, title, u, pair["old" if side == "new" else "new"], state, fmts[side], hl)
            if u is not None:
                self.tally(side, state, k, u)
                got = re.search(r'<svg[^>]* width="(\d+)"', cells[-2] if state == "drawn" else "")
                widest = max(widest, int(got.group(1)) if got else 0)
        out += ['<div class="sides%s">' % (" stack" if widest > 680 or whole else "")] + cells + ["</div>"]
        if state == "drawn" and "text" in (pair["new"] or pair["old"]).net:
            out.append('<details class="raw"><summary>rung text</summary><code>%s</code></details>' % e((pair["new"] or pair["old"]).text))
        if held:
            out += ['<div class="pbody">'] + self.question_list(held, "beside_rungs") + ["</div>"]
        return out + ["</div></div>"]

    def card_row(self, k, row, ua, ub, fmts):
        """A row with a difference: the what-changed page's card, unchanged."""
        d = row.d
        self.marks(d)
        before = dict(self.stats)
        body = self.network_card(k, d, fmts["old"], fmts["new"])
        state = "drawn" if self.stats["drawn"] > before["drawn"] else "text"
        units = [(s, u) for s, u in (("old", ua[row.old] if row.old is not None else None),
                                     ("new", ub[row.new] if row.new is not None else None)) if u is not None]
        for side, u in units:
            self.tally(side, state, k, u)
        edits = ['<div class="fallback">Rung type in the export (%s): %s. Rungstone does not compare the type.</div>'
                 % ("before" if s == "old" else "after", e(u.edit)) for s, u in units if u.edit]
        here = [a for a in self.items if id(a) in self.placed and id(a) not in self.done]
        self.done.update(id(a) for a in here)
        self.asked["beside_rungs"] += len(here)
        return ['<div class="row changed" data-old="%s" data-new="%s">' % (
            "" if row.old is None else e(ua[row.old].number), "" if row.new is None else e(ub[row.new].number)),
            "".join('<span data-unit="%s"></span>' % s for s, _ in units)] + edits + body + ["</div>"]

    @staticmethod
    def is_quiet(row, ua, ub, fmts):
        """An unchanged rung that says nothing but that it is unchanged: these are folded, or listed."""
        if row.d is not None or row.old is None or row.new is None:
            return False
        o, n = ua[row.old], ub[row.new]
        return (o.state == n.state == "read" and o.key() == n.key() and pt.words(o.comment) == pt.words(n.comment)
                and rp.drawable(o.net, fmts["old"])[0] and rp.drawable(n.net, fmts["new"])[0])

    def listed_row(self, k, row, ua, ub):
        """An unchanged rung as one line: its number(s), its comment and its text."""
        o, n = ua[row.old], ub[row.new]
        self.tally("old", "listed", k, o)
        self.tally("new", "listed", k, n)
        edits = sorted(set(u.edit for u in (o, n) if u.edit))
        return '<div class="li"><span data-unit="old"></span><span data-unit="new"></span><b>%s %s%s</b>%s%s <code>%s</code></div>' % (
            e(n.kind.capitalize()), e(n.number), e(" (was %s)" % o.number) if o.number != n.number else "",
            e(" [rung type in the export: %s; not compared]" % ", ".join(edits)) if edits else "",
            self.comment_html({"comment": n.comment}, None), e(n.text if "text" in n.net else rp.net_text(n.net)))

    # ---- one routine
    def routine_section(self, k, status, entry=None):
        self.routine_id = k
        ro, fo = (self.keep["routines"]["old"].get(k) or (None, None)) if status != "added" else (None, None)
        rn, fn = (self.keep["routines"]["new"].get(k) or (None, None)) if status != "removed" else (None, None)
        ua, ub = units_of(ro), units_of(rn)
        # rung text is one form whichever file holds it, so an L5K or text-file rung is drawn as an L5X one is
        fmts = dict((s, "rockwell-l5x" if (r or {}).get("rungs") else f) for s, r, f in (("old", ro, fo), ("new", rn, fn)))
        diffs = dict(self.keep.get("drawings") or []).get(k) or [] if status == "changed" else []
        rows = rows_of(ua, ub, diffs)
        check_rows(rows, ua, ub, k)
        held = self.sort_questions(k, diffs)
        self.assign_cards(k, diffs)
        body, run = [], []

        def flush(last=False):
            """Write the run of unchanged rungs before a change, folding all but the nearest."""
            head, tail = CONTEXT if body else 0, 0 if last else CONTEXT
            end = max(head, len(run) - tail)
            mid = run[head:end]
            if len(mid) < 2:
                head = end = len(run)
            for r in run[:head]:
                body.extend(self.plain_row(k, r, ua, ub, fmts))
            if head < end and len(mid) <= self.fold_left:
                self.fold_left -= len(mid)
                body.append('<details class="fold"><summary>%d unchanged rungs (drawn inside)</summary>' % len(mid))
                for r in mid:
                    body.extend(self.plain_row(k, r, ua, ub, fmts))
                body.append("</details>")
            elif head < end:
                body.append('<details class="fold"><summary>%s unchanged rungs (listed inside as text, not drawn: this '
                            'page draws at most %d folded rungs)</summary>' % (format(len(mid), ","), MAX_FOLDED))
                body.extend(self.listed_row(k, r, ua, ub) for r in mid)
                body.append("</details>")
            for r in run[end:]:
                body.extend(self.plain_row(k, r, ua, ub, fmts))
            del run[:]
        for row in rows:
            if status == "changed" and self.is_quiet(row, ua, ub, fmts):
                run.append(row)
                continue
            flush()
            if row.d is not None:
                body += self.card_row(k, row, ua, ub, fmts)
            else:
                mine = []
                for a in list(held):
                    gone = " was removed (" in a["why"]
                    u = ua[row.old] if gone and row.old is not None else ub[row.new] if not gone and row.new is not None else None
                    if u is not None and u.state == "withheld" and a["where"] == "%s %s %s" % (k, u.kind, u.number):
                        mine.append(a)
                        held.remove(a)
                body += self.plain_row(k, row, ua, ub, fmts, None if status == "changed" else status, mine)
        flush(last=True)
        about = [a for a in self.items if id(a) not in self.done and (a["where"] == k or (a["where"] or "").startswith(k + " "))]
        out = ['<div class="routine" data-routine="%s"><h3>%s <span class="mono">(%s, %s)</span> <span class="badge b-%s">%s</span></h3>'
               % (e(k), e(k), e((rn or ro).get("language")), e(" / ".join(sorted(set(x for x in (fo, fn) if x))) or "?"),
                  e(status), e(status)),
               "<p>%d rung(s) or network(s) before, %d after.</p>" % (len(ua), len(ub))]
        if about:
            out.append('<div class="panel att"><div class="phead">Review questions about the routine, or about something '
                       'no single drawing marks</div><div class="pbody">')
            out += self.question_list(about, "routine") + ["</div></div>"]
        for g in (entry or {}).get("graph_gaps") or []:
            out.append('<div class="fallback"><b>Not read from the export:</b> %s</div>' % e(g))
        if "content_digest" in ((entry or {}).get("meta") or {}):
            out.append('<div class="fallback"><b>Compared by fingerprint only:</b> part of this routine changed that '
                       'Rungstone does not read.</div>')
        out += rp.iface_list(entry or {})
        if not (ua or ub):
            out.append('<div class="fallback"><b>No rung or network could be read in this routine</b>, so none is shown; '
                       'the full comparison below says what is known of it.</div>')
        return out + body + ["</div>"]

    # ---- the whole page
    def not_here(self, shown, full):
        res, both = self.res, self.keep["routines"]
        every = dict(both["old"])
        every.update(both["new"])
        changed = dict((c["routine"], c) for c in res["routines"]["changed"])
        moved = set(changed).union(x["routine"] for s in ("added", "removed") for x in res["routines"][s])
        other = sorted(k for k in moved if k not in shown)
        same = sorted((k for k, (r, _) in every.items() if k not in moved and is_ladder(r)), key=str)
        quiet = len([k for k, (r, _) in every.items() if k not in moved and not is_ladder(r)])
        out = ['<h2 id="not-here">Not drawn on this page</h2><div class="panel gaps"><div class="pbody">',
               "<p>This page draws ladder routines that changed. Everything else the comparison covers, and what it "
               "could not read or compare, is named here and in the full comparison below.</p><ul>"]
        out.append("<li>Changed routines in other languages (%d): %s</li>" % (len(other), e(", ".join(
            "%s (%s)" % (k, (every.get(k) or ({},))[0].get("language") or "?") for k in other) or "none")))
        out.append("<li>Ladder routines with no difference found (%d): %s</li>" % (len(same), e(", ".join(map(str, same)) or "none")))
        out.append("<li>Routines in other languages with no difference found: %d</li>" % quiet)
        sm = res["summary"]
        counts = ["%s: %d" % (n.replace("_", " "), v) for n, v in sorted(sm.items())
                  if isinstance(v, int) and not isinstance(v, bool) and v
                  and n not in ("routines_added", "routines_removed", "routines_changed", "items_changed")]
        out.append("<li>Other counts of the comparison: %s</li>" % e(", ".join(counts) or "none"))
        for s in res.get("safety") or []:
            out.append("<li>Safety-related, not shown: %s: %s (%s)</li>" % (e(s["name"]), e(s["change"]), e(s.get("reason"))))
        for x in res.get("not_compared") or []:
            out.append("<li>Not compared: %s</li>" % e(x))
        out.append("</ul></div></div>")
        rest = [a for a in self.items if id(a) not in self.done]
        out.append('<h2 id="questions">Review questions not about a ladder routine shown here (%d)</h2>' % len(rest))
        out += self.question_list(rest, "elsewhere") or ["<p>None.</p>"]
        out.append('<h2 id="full">Full comparison</h2><p>The same text <code>rungstone diff</code> prints.</p>'
                   '<div class="full"><pre>%s</pre></div>' % rp.ec(full))
        return out

    def nothing(self, top):
        """Nothing was analysed: no routine is shown, also when one side alone could be read."""
        res = self.res
        out = ["Safety-related, not shown: %s: %s (%s)" % (s["name"], s["change"], s.get("reason")) for s in res.get("safety") or []]
        out += list(res.get("not_compared") or [])
        self.asked["elsewhere"] = len(self.items)
        return rp.nothing_page("Ladder before and after: %s -> %s" % self.labels, top, [
            '<h2 id="not-here">Not read</h2><div class="panel gaps"><div class="pbody"><ul>%s</ul></div></div>' % "".join(
                "<li>%s</li>" % e(x) for x in out)], [(a["where"], a["why"], a["ref"]) for a in self.items], CSS)

    def render(self, full):
        top = pp.coverage_md(self.res.get("coverage"))
        if (self.res.get("coverage") or {}).get("status") == "none":
            return self.nothing(top)
        rts, both = self.res["routines"], self.keep["routines"]
        todo = [(c["routine"], "changed", c) for c in rts["changed"]] + \
            [(x["routine"], s, None) for s in ("added", "removed") for x in rts[s]]
        shown, body = [], []
        for k, status, entry in todo:
            sides = [both[s][k][0] for s in ("old", "new") if k in both[s]]
            if any(is_ladder(r) for r in sides):
                shown.append(k)
                body += self.routine_section(k, status, entry)
        c = self.count
        for side, _ in SIDES:
            if sum(c[n][side] for n in ("drawn", "text", "listed", "withheld")) != c["rungs"][side] or \
                    "".join(body).count('data-unit="%s"' % side) != c["rungs"][side]:
                raise RungLost("the rungs on the page do not add up to the rungs of the routines it shows")
        rest = self.not_here(set(shown), full)
        if len(self.done) != len(self.items):
            raise RungLost("%d review question(s) have no place on the page" % (len(self.items) - len(self.done)))
        title = "Ladder before and after: %s -> %s" % self.labels
        out = ["<h1>Ladder before and after: %s &rarr; %s</h1>" % tuple(map(e, self.labels)),
               '<p class="experimental">%s</p>' % e(NOTE)]
        out.append('<table class="count"><tr><th>Rungs and networks of the routines shown</th><th>Before</th><th>After</th></tr>%s</table>'
                   % "".join("<tr><td>%s</td><td>%d</td><td>%d</td></tr>" % (e(t), c[n]["old"], c[n]["new"]) for n, t in (
                       ("rungs", "all"), ("drawn", "drawn"), ("text", "not drawn, shown as text"),
                       ("listed", "unchanged, listed as one line of text each"),
                       ("withheld", "withheld as safety-related, not shown"))))
        if c["listed"]["new"]:
            out.append('<p class="fallback"><b>%s unchanged rungs are listed as text</b>, not drawn, so that the page stays '
                       'small enough to open: it draws at most %d folded rungs. Every rung with a change is drawn, or shown '
                       'as text with the reason.</p>' % (format(c["listed"]["new"], ","), MAX_FOLDED))
        out.append('<p>Review questions: %d beside the rungs they are about, %d under their routine, %d '
                   '<a href="#questions">about other things</a>. <a href="#not-here">What this page does not draw</a>.</p>'
                   % tuple(self.asked[n] for n in ("beside_rungs", "routine", "elsewhere")))
        out.append(self.legend())
        if self.rt_used:
            out += ["<details><summary>How the rung text is marked</summary>", self.rt_legend(), "</details>"]
        if not shown:
            out.append("<p><b>No ladder routine changed</b> in what was compared. See below for what was not.</p>")
        title = e(title)
        out[1:1] = pt.names_section()       # last: by now every name of the page has its number
        out[:0] = rp.coverage_panel(top)
        return pt.finish("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
                "<meta http-equiv=\"Content-Security-Policy\" content=\"%s\"><meta name=\"referrer\" content=\"no-referrer\">"
                "<title>%s</title><style>%s</style></head><body><main>%s</main></body></html>\n"
                % (rp.CSP, title, CSS, "\n".join(out + body + rest)))


NOTE = ("Rungstone's own redrawing of what the exports hold, not the vendor editor's view, and not compared with it: "
        "check anything important in the vendor software. The questions are for the engineer who owns the change; "
        "Rungstone does not say whether a change is right.")


def page(res, keep, full, labels):
    """(html text, stats) of the ladder page for a diff_exports result. keep: the graph differences and routines
    diff_exports.run kept; full: the comparison as text, printed at the end. Raises RungLost, writing nothing,
    when a rung or a question would be missing."""
    pt.reset()
    p = LadderPage(res, keep, labels)
    text = p.render(full)
    return text, dict(p.count, text_rungs=p.text_units, questions=dict(p.asked, total=len(p.items)),
                      words_and_drawing_disagree=p.stats["disagree"])
