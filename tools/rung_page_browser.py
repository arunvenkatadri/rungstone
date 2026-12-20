"""
rung_page_browser.py - open what-changed pages in headless Chrome and measure what a person would see.

For each page and each window width it loads two things:
- the page itself, unchanged, with Chrome's console logging and a network log on: any request other than the
  page's own file:// load, and any console error, is a finding;
- a measuring copy: the same HTML with the Content-Security-Policy meta removed and a small script added that
  measures every drawing (getBoundingClientRect / getBBox, real font metrics) and writes the results into the
  DOM, read back with --dump-dom. The CSP is the only change, and it does not affect layout.

Measured per drawing: whether it needs sideways scrolling inside its panel, text that overlaps other text,
text that sticks out of its instruction box, anything outside the SVG's own box; per page: sideways scrolling
of the whole page. Hostile names: the parsed page must hold no <script>, no on* attribute, no javascript: URL,
no <foreignObject>, <iframe>, <object> or <embed>, and no element or attribute that did not come from the page
template.

  python3 -I tools/rung_page_browser.py PAGE.html [...] [--widths 1500,1024,600] [--chrome PATH] [--json OUT]
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

MEASURE = r"""
<script>
(function(){
  function R(e){var r=e.getBoundingClientRect();return [r.left,r.top,r.right,r.bottom];}
  function ov(a,b,s){return a[0]<b[2]-s&&b[0]<a[2]-s&&a[1]<b[3]-s&&b[1]<a[3]-s;}
  function ins(a,b,s){return a[0]>=b[0]-s&&a[1]>=b[1]-s&&a[2]<=b[2]+s&&a[3]<=b[3]+s;}
  var out={page:{scrollW:document.documentElement.scrollWidth,innerW:window.innerWidth},drawings:[]};
  var svgs=document.querySelectorAll('.draw svg:not(.layer)');
  for(var i=0;i<svgs.length;i++){
    var s=svgs[i],d=s.parentNode,sr=R(s),f=[];
    var card=s.closest('.panel'); var head=card?card.querySelector('.phead').textContent:'';
    var h3=card; while(h3&&h3.tagName!=='H3'){h3=h3.previousElementSibling;}
    var texts=s.querySelectorAll('text'),tb=[];
    for(var j=0;j<texts.length;j++){var r=R(texts[j]);tb.push(r);
      if(!ins(r,sr,0.5))f.push('text outside the drawing: '+texts[j].textContent);
      var g=texts[j].closest('g');
      if(g){var box=g.querySelector('rect[rx]');
        if(box&&!(texts[j].getAttribute('y')<box.getAttribute('y'))){var br=R(box);
          if(!ins(r,br,0.5))f.push('text sticks out of its box: '+texts[j].textContent);}}}
    for(var a=0;a<tb.length;a++)for(var b=a+1;b<tb.length;b++)
      if(ov(tb[a],tb[b],1))f.push('texts overlap: '+texts[a].textContent+' / '+texts[b].textContent);
    // the layer over the drawing: badges and ghost labels must not cover the drawing's text, and must stay inside
    // the drawing panel's scroll area
    var lay=d.querySelector('svg.layer');
    if(lay){
      var dr=R(d),sw=d.scrollWidth,lb=lay.querySelectorAll('g.badge rect');
      for(var k=0;k<lb.length;k++){var br=R(lb[k]),it=lb[k].parentNode.getAttribute('data-item');
        for(var j=0;j<texts.length;j++)if(ov(br,tb[j],1))f.push('badge '+it+' covers text: '+texts[j].textContent);
        var gl=lay.querySelectorAll('text.ghost-label');
        for(var j=0;j<gl.length;j++)if(ov(br,R(gl[j]),1))f.push('badge '+it+' covers ghost label: '+gl[j].textContent);
        if(br[1]<dr[1]-0.5||br[3]>dr[3]+0.5||br[0]<dr[0]-d.scrollLeft-0.5||br[2]>dr[0]-d.scrollLeft+sw+0.5)
          f.push('badge '+it+' outside its drawing panel');}
      var lr=R(lay);if(Math.abs(lr[0]-sr[0])>0.5||Math.abs(lr[1]-sr[1])>0.5)f.push('layer not aligned with the drawing');
    }
    out.drawings.push({head:head,routine:h3?h3.textContent:'',w:sr[2]-sr[0],avail:d.clientWidth,
      scroll:d.scrollWidth>d.clientWidth+1,clipped:sr[2]>card.getBoundingClientRect().right+1&&!(d.scrollWidth>d.clientWidth+1),
      findings:f});
  }
  // sentences: readable size, not cut off, inside their panel
  out.sentences={n:0,findings:[]};
  var says=document.querySelectorAll('ol.items li .say');
  for(var i=0;i<says.length;i++){var e=says[i],r=R(e),li=e.closest('li'),pn=e.closest('.panel');out.sentences.n++;
    var fs=parseFloat(getComputedStyle(e).fontSize);
    if(fs<11)out.sentences.findings.push('sentence text '+fs+'px: '+e.textContent.slice(0,60));
    if(e.scrollWidth>e.clientWidth+1&&getComputedStyle(e).overflow!='visible')out.sentences.findings.push('sentence cut off: '+e.textContent.slice(0,60));
    if(pn&&r[2]>pn.getBoundingClientRect().right+1)out.sentences.findings.push('sentence wider than its panel: '+e.textContent.slice(0,60));
    var nm=li.querySelector('.num');if(nm&&ov(R(nm),r,1))out.sentences.findings.push('number covers its sentence: '+e.textContent.slice(0,60));}
  var pre=document.createElement('pre');pre.id='rs-measure';pre.textContent=JSON.stringify(out);
  document.body.appendChild(pre);
})();
</script>
"""

ALLOWED_TAGS = set("html head meta title style body main h1 h2 h3 div span b i p a ul ol li table tr td th pre code svg "
                   "rect path text g title details summary".split())


def hostile_check(html_text):
    """Problems in the page's markup that would let a name in a PLC file act as markup or script."""
    from html.parser import HTMLParser
    probs = []

    class P(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag not in ALLOWED_TAGS:
                probs.append("element <%s> in the page" % tag)
            for k, v in attrs:
                if k.lower().startswith("on"):
                    probs.append("event attribute %s on <%s>" % (k, tag))
                if v and re.match(r"\s*(javascript|data|vbscript):", v, re.I):
                    probs.append("script URL in %s of <%s>" % (k, tag))
                if k in ("href", "src", "xlink:href") and v and not v.startswith("#"):
                    probs.append("link to %s in <%s>" % (v, tag))
    P().feed(html_text)
    return probs


def chrome(args, timeout=120):
    return subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                           "--disable-extensions", "--disable-background-networking", "--disable-sync",
                           "--disable-component-update", "--metrics-recording-only"] + args,
                          capture_output=True, text=True, timeout=timeout)


_BASE = {}
# Chrome's own background services (time sync, account and CSP-report endpoints); they appear when loading an
# empty local page too, at random, so they are not the page's requests.
CHROME_SERVICES = re.compile(r"^https?://([a-z0-9-]+\.)*(google\.com|gstatic\.com|googleapis\.com|withgoogle\.com)/")


def chrome_own_requests(tmp):
    """Requests headless Chrome makes by itself (loading an empty local page): subtracted from a page's."""
    if "urls" not in _BASE:
        blank = os.path.join(tmp, "blank.html")
        open(blank, "w").write("<!DOCTYPE html><title>x</title>")
        urls = set()
        for i in range(2):
            nl = os.path.join(tmp, "base%d.json" % i)
            chrome(["--user-data-dir=" + os.path.join(tmp, "base%d" % i), "--log-net-log=" + nl,
                    "--virtual-time-budget=3000", "--dump-dom", "file://" + blank])
            if os.path.exists(nl):
                urls |= set(u.split("?")[0] for u in re.findall(r'"url":"([^"]+)"', open(nl, errors="replace").read()))
        _BASE["urls"] = urls
    return _BASE["urls"]


def check(page, widths):
    text = open(page, encoding="utf-8").read()
    res = {"page": page, "hostile": hostile_check(text), "widths": {}}
    tmp = tempfile.mkdtemp(prefix="rs-browser-")
    try:
        m = re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>', "", text, count=1)
        m = m.replace("</body>", MEASURE + "</body>")
        mp = os.path.join(tmp, "measure.html")
        open(mp, "w", encoding="utf-8").write(m)
        for w in widths:
            prof = os.path.join(tmp, "prof%d" % w)
            netlog = os.path.join(tmp, "net%d.json" % w)
            p = chrome(["--user-data-dir=" + prof, "--window-size=%d,900" % w, "--enable-logging=stderr", "--v=0",
                        "--log-net-log=" + netlog, "--virtual-time-budget=3000", "--dump-dom",
                        "file://" + os.path.abspath(page)])
            console = [l for l in p.stderr.splitlines() if "CONSOLE" in l or "Uncaught" in l]
            net = []
            if os.path.exists(netlog):
                raw = open(netlog, encoding="utf-8", errors="replace").read()
                own = chrome_own_requests(tmp)
                net = sorted(set(u for u in re.findall(r'"url":"([^"]+)"', raw)
                                 if not u.startswith("file://") and not u.startswith("data:")
                                 and u.split("?")[0] not in own and not CHROME_SERVICES.search(u)))
            q = chrome(["--user-data-dir=" + prof + "m", "--window-size=%d,900" % w, "--virtual-time-budget=3000",
                        "--dump-dom", "file://" + mp])
            mm = re.search(r'<pre id="rs-measure">(.*?)</pre>', q.stdout, re.S)
            meas = json.loads(__import__("html").unescape(mm.group(1))) if mm else None
            res["widths"][w] = {"console": console, "network": net, "measure": meas,
                                "error": None if mm else (q.stderr[-400:] or "no measure output")}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("pages", nargs="+")
    ap.add_argument("--widths", default="1500,1024,600")
    ap.add_argument("--chrome")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    global CHROME
    CHROME = a.chrome or CHROME
    widths = [int(x) for x in a.widths.split(",")]
    allres = [check(p, widths) for p in a.pages]
    bad = 0
    for r in allres:
        print(r["page"])
        if r["hostile"]:
            bad += 1
            print("  markup:", r["hostile"][:5])
        for w, x in r["widths"].items():
            ms = x["measure"] or {"drawings": [], "page": {}}
            f = [(d["head"][:40], y) for d in ms["drawings"] for y in d["findings"]]
            sc = [d["head"][:40] for d in ms["drawings"] if d["scroll"]]
            cl = [d["head"][:40] for d in ms["drawings"] if d["clipped"]]
            pw = ms["page"].get("scrollW", 0) > ms["page"].get("innerW", 0)
            print("  %5d px: %d drawings, %d need sideways scroll, %d clipped, %d text findings, page wider than "
                  "window: %s, console: %d, network: %s %s" % (w, len(ms["drawings"]), len(sc), len(cl), len(f), pw,
                                                             len(x["console"]), x["network"] or "none",
                                                             x["error"] or ""))
            sn = ms.get("sentences") or {"n": 0, "findings": []}
            print("         %d sentences, %d sentence findings" % (sn["n"], len(sn["findings"])))
            for y in f[:6] + sn["findings"][:3]:
                print("      ", y)
            bad += bool(f or cl or sn["findings"] or x["console"] or x["network"] or x["error"])
    if a.json:
        json.dump(allres, open(a.json, "w"), indent=1)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
