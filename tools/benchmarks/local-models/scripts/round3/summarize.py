import json, os, re, sys, glob
root = sys.argv[1]  # results dir
for lvl, sub in ((1, ""), (2, "level2"), (3, "level3"), (4, "level4")):
    d = os.path.join(root, sub)
    rows = []
    for a in sorted(glob.glob(os.path.join(d, "attempt_0*"))):
        rs = sorted(glob.glob(os.path.join(a, "round_*.json")), key=lambda p: int(re.search(r"round_(\d+)", p).group(1)))
        js = [json.load(open(p)) for p in rs]
        if not js: continue
        r0 = js[0]; tot = r0["total"]
        prose = []
        for p in sorted(glob.glob(os.path.join(a, "round_*_answer.md"))):
            t = open(p).read(); out = re.sub(r"```.*?```", "", t, flags=re.S).strip()
            if out: prose.append((os.path.basename(p), out[:200].replace("\n", " ")))
        rows.append(dict(att=os.path.basename(a), r0=f"{r0['passed']}/{tot}", r0c=r0["compiled"],
            best=max(j["passed"] for j in js), final=f"{js[-1]['passed']}/{tot}", rounds=len(js),
            compiled=sum(j["compiled"] for j in js), nocode=sum(1 for j in js if j.get("note") == "no code block"),
            wall=[j.get("wall_s") for j in js], r0wall=r0.get("wall_s"), out=[j.get("output_tokens") for j in js],
            stop=[j.get("stop_reason") for j in js], prose=prose))
    print(f"== Level {lvl}")
    for r in rows: print(json.dumps(r)[:700])
