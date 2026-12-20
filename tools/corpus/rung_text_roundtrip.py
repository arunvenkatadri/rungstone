"""
rung_text_roundtrip.py - lay out every Rockwell rung of the given files as the visual page does, and check the rule.

For each L5X or L5K file given, every rung of every routine (add-on instruction logic included) is laid out with
rung_page.rung_text_html, the function the page uses. The rule: the text a browser shows (every text node of the
markup, read here with html.parser, not with the page's own code) with layout whitespace (ASCII space, tab, CR,
LF only) removed must equal the rung text with the same removed, character for character. A rung the page shows as one line is counted with its
reason. Exits 1 when a laid-out rung breaks the rule.

  python3 -I tools/corpus/rung_text_roundtrip.py FILE [FILE ...] [--json OUT]

The files are read as text only, through Rungstone's own reader; nothing in them is run.
"""

import argparse
import collections
import html.parser
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "skills", "rungstone-plc", "scripts"))

import parse_project  # noqa: E402
import rung_page  # noqa: E402

WS = re.compile(r"[ \t\r\n]+")   # layout whitespace, as the page counts it: ASCII space, tab, CR, LF


class Text(html.parser.HTMLParser):
    def __init__(self):
        html.parser.HTMLParser.__init__(self, convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def shown_text(markup):
    p = Text()
    p.feed(markup)
    p.close()
    return "".join(p.parts)


def rungs_of(path):
    ctx = parse_project.Ctx([])
    pr = parse_project.parse_file(path, ctx)
    for r in pr.get("routines") or []:
        if (r.get("language") or "").upper() != "RLL":
            continue
        for x in r.get("rungs") or []:
            if x.get("text") is not None and not x.get("withheld"):
                yield r.get("name"), x.get("number"), x["text"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    ap.add_argument("files", nargs="+")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    res = {"files": 0, "files_failed": [], "rungs": 0, "laid_out": 0, "one_line": collections.Counter(),
           "broken": [], "deepest": 0, "longest": 0}
    for f in a.files:
        try:
            got = list(rungs_of(f))
        except Exception as ex:  # a file the reader refuses is not a rung of this check
            res["files_failed"].append("%s: %s" % (f, ex))
            continue
        res["files"] += 1
        for routine, number, text in got:
            res["rungs"] += 1
            markup, why = rung_page.rung_text_html(text)
            if markup is None:
                res["one_line"][re.sub(r"\(.*", "(...)", why)] += 1
                continue
            res["laid_out"] += 1
            res["longest"] = max(res["longest"], len(text))
            res["deepest"] = max([res["deepest"]] + [ln["depth"] for ln in rung_page.rung_lines(text)])
            if WS.sub("", shown_text(markup)) != WS.sub("", text):
                res["broken"].append({"file": f, "routine": routine, "rung": number})
    res["one_line"] = dict(res["one_line"])
    out = json.dumps(res, indent=1)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            fh.write(out)
    print(json.dumps({k: v for k, v in res.items() if k != "files_failed"}, indent=1))
    print("files the reader refused: %d" % len(res["files_failed"]))
    return 1 if res["broken"] else 0


if __name__ == "__main__":
    sys.exit(main())
