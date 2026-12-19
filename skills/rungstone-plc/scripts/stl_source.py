"""STEP 7 Classic STL (statement list) source: networks, statements, operands and calls.

Read-only. Used by parse_project.py for the code section (BEGIN ... END_xxx) of an OB, FB or FC in a
STEP 7 V5.x STL source file (.awl). Block structure, declarations and data blocks are read by
parse_project.py itself.

Sources the format details were checked against:
- Siemens, "Programming with STEP 7" V5.4, Edition 03/2006, A5E00706944-01, chapter 13 (STL source
  files): NETWORK and TITLE = lines, statements ended by ';', several statements on one line, '//'
  comments, labels, and the source-file CALL forms "CALL FC1 (p1 := I0.0, p2 := I0.1);" and
  "CALL FB10, DB100 (...);" (which may run over several lines).
- Siemens, "Statement List (STL) for S7-300 and S7-400 Programming", A5E00706960-01 (title page:
  Edition 03/2003; imprint: 03/2006), appendix A (every STL instruction, English and German mnemonics). Which operand an
  instruction reads or writes is taken from that manual's description of each instruction group.

What this does not do: it does not follow indirect addressing ("A I [MD 2]", "L DBW [AR1,P#0.0]") or the
address registers, so an operand reached that way gives a warning and no reference. The open data block is
followed only within a block, from an "OPN DB n" (or "OPN "symbol"") to the next call, label or fully qualified
DB access (DB11.DBD 0, "DB_Motor".x). The reference manual A5E41492943-AA, 04/2017, documents OPN (5.2, p.72)
but not what a fully qualified access does to the DB register, so after one the open DB is not determined. CDB
swaps the shared DB with the instance DB opened by "OPN DI n" (5.3, p.73); with no known instance DB, the open
DB is not determined after it. A DBX/DBB/DBW/DBD access while the DB is known is a tag of that DB
("%DB10.DBX0.0"); anywhere else, and for every DIX/DIB/DIW/DID access, which DB it reaches is not known, so it
gives a warning and no reference.
It never runs or simulates the code.
"""

import re

# operand is read
READ_OPS = {"A", "AN", "O", "ON", "X", "XN", "U", "UN", "L", "LC", "LAR1", "LAR2"}
# operand is written
WRITE_OPS = {"=", "S", "R", "T", "TAR1", "TAR2", "FR",
             # timers (English SP SE SD SS SF, German SI SV SE SS SA) and counters (CU CD, German ZV ZR)
             "SP", "SE", "SD", "SS", "SF", "SI", "SV", "SA", "CU", "CD", "ZV", "ZR"}
# edge instructions: the edge memory bit is read and written
EDGE_OPS = {"FP", "FN"}
# operand is a jump label, a constant or nothing that is a tag
LABEL_OPS = {"JU", "JC", "JCN", "JCB", "JNB", "JBI", "JNBI", "JO", "JOS", "JZ", "JN", "JP", "JM", "JPZ", "JMZ",
             "JUO", "JL", "LOOP", "SPA", "SPB", "SPBN", "SPBB", "SPBNB", "SPBI", "SPBIN", "SPO", "SPS", "SPZ", "SPN",
             "SPP", "SPM", "SPPZ", "SPMZ", "SPU", "SPL"}
OPEN_OPS = {"OPN", "AUF"}
CALL_OPS = {"UC", "CC"}

AREA = (r"PIB|PIW|PID|PQB|PQW|PQD|PEB|PEW|PED|PAB|PAW|PAD|IB|IW|ID|QB|QW|QD|EB|EW|ED|AB|AW|AD|MB|MW|MD|"
        r"LB|LW|LD|DBX|DBB|DBW|DBD|DIX|DIB|DIW|DID|I|Q|E|A|M|L|T|C|Z")
ABS_RE = re.compile(r"^(%s)\s*(\d+(?:\.\d+)?)$" % AREA, re.I)
DB_ABS_RE = re.compile(r"^DB\s*(\d+)\s*\.\s*(DB[XBWD])\s*(\d+(?:\.\d+)?)$", re.I)
BLOCK_RE = re.compile(r"^(OB|FB|FC|DB|DI|SFB|SFC|UDT)\s*(\d+)$", re.I)
SYMBOL_RE = re.compile(r'^"[^"]+"(?:\.[#"\w.\[\], ]+)?$')
QUALIFIED_SYMBOL_RE = re.compile(r'^"[^"]+"\s*\.')
LOCAL_RE = re.compile(r"^#[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")
NAME_RE = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")
CONST_RE = re.compile(
    r"^(?:[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?|[+-]?\d+\.\d+|(?:[A-Z0-9_]+#)+[^\s]*|TRUE|FALSE|'[^']*'|P#.*)$", re.I)
LABEL_RE = re.compile(r"^([A-Za-z_]\w{0,3})\s*:(?!=)\s*")
NETWORK_RE = re.compile(r"^\s*NETWORK\s*$", re.I)
TITLE_RE = re.compile(r"^\s*TITLE\s*=\s*(.*)$", re.I)


def split_comment(line):
    """(code, comment) for one source line: '//' outside double-quoted symbols and single-quoted text."""
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == "/" and line[i:i + 2] == "//":
            return line[:i], line[i + 2:].strip()
    return line, None


def split_top(text, sep, parens=True):
    """Split on sep outside quotes (and outside parentheses unless parens is False: STL nesting "A(" ... ")"
    runs over several statements, so statements are split on ';' at any depth)."""
    out, depth, q, cur = [], 0, None, []
    for ch in text:
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch in "([" and parens:
            depth += 1
        elif ch in ")]" and parens:
            depth -= 1
        elif ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur))
    return out


def norm_block(s):
    m = BLOCK_RE.match(s.strip())
    return (m.group(1).upper() + m.group(2)) if m else s.strip()


# status word bits read by bit logic ("A OV", "O OS", "AN BR", "A ==0"): not tags. German BR is BIE.
STATUS_BITS = {"OV", "OS", "BR", "BIE", "UO", "==0", "<>0", ">0", "<0", ">=0", "<=0"}
DB_REL_RE = re.compile(r"^(DBX|DBB|DBW|DBD|DIX|DIB|DIW|DID)\s*(\d+(?:\.\d+)?)$", re.I)


def operand(s, local_names, db=None):
    """(token, kind) for an operand. kind: 'tag', 'const', 'indirect', 'db-unknown' or 'other'.

    db: the shared data block known to be open (OPN DB n earlier in the block, with no call or label since),
    or None. A DBX/DBB/DBW/DBD access is a tag of that DB (%DB10.DBX0.0); with no known DB, and for every
    DIX/DIB/DIW/DID access (the instance DB), the target is not known: kind 'db-unknown'."""
    s = re.sub(r"\s+", " ", s.strip())
    if not s:
        return None, "other"
    if "[" in s and not SYMBOL_RE.match(s):
        return s, "indirect"
    # absolute addresses in the form the SimaticML reader gives them (%I0.1, %MW10, %DB1.DBX0.0, %T2)
    m = DB_ABS_RE.match(s)
    if m:
        return "%%DB%s.%s%s" % (m.group(1), m.group(2).upper(), m.group(3)), "tag"
    m = DB_REL_RE.match(s)
    if m:
        area = m.group(1).upper()
        if db and area.startswith("DB"):
            return ("%%%s.%s%s" if db.upper().startswith("DB") else "%s.%s%s") % (db, area, m.group(2)), "tag"
        return "%s %s" % (area, m.group(2)), "db-unknown"
    m = ABS_RE.match(s)
    if m:
        return "%" + m.group(1).upper() + m.group(2), "tag"
    if CONST_RE.match(s):
        return s, "const"
    if LOCAL_RE.match(s) or SYMBOL_RE.match(s):
        return s, "tag"
    if NAME_RE.match(s):
        # a bare name in a source file is a block-local variable when the block declares it
        return ("#" + s if s.split(".")[0].upper() in local_names else s), "tag"
    return s, "other"


def call_refs(stmt, interfaces, local_names, problems, where, db=None):
    """References and call record of 'CALL block[, instance] [(params)]'."""
    rest = stmt[4:].strip()
    params_text = None
    p = rest.find("(")
    if p >= 0:
        params_text = rest[p + 1:rest.rfind(")")] if ")" in rest else rest[p + 1:]
        rest = rest[:p]
    head = [x.strip() for x in split_top(rest, ",") if x.strip()]
    block = norm_block(head[0]) if head else ""
    inst = norm_block(head[1]) if len(head) > 1 else None
    refs = []
    if block.startswith("#"):
        refs.append({"tag": block, "access": "write", "instr": "CALL"})   # multi-instance: the instance is updated
    if inst:
        refs.append({"tag": inst, "access": "write", "instr": "CALL"})    # instance DB is updated
    callee = interfaces.get(block.strip('"').upper())
    params = []
    for part in split_top(params_text or "", ","):
        if ":=" not in part:
            continue
        name, actual = part.split(":=", 1)
        name = name.strip()
        tok, kind = operand(actual, local_names, db)
        params.append({"name": name, "actual": tok})
        if kind == "db-unknown":
            problems.append("%s: CALL %s parameter %s is %s, and which data block is open is not known; it gives no "
                            "reference." % (where, block, name, tok))
            continue
        if kind == "indirect":
            problems.append("%s: CALL %s parameter %s uses indirect addressing; its target is not known." % (where, block, name))
            continue
        if kind != "tag":
            continue
        sec = callee.get(name.upper()) if callee else None
        if sec == "VAR_INPUT":
            refs.append({"tag": tok, "access": "read", "instr": "CALL"})
        elif sec == "VAR_OUTPUT":
            refs.append({"tag": tok, "access": "write", "instr": "CALL"})
        elif sec == "VAR_IN_OUT":
            refs.append({"tag": tok, "access": "read", "instr": "CALL"})
            refs.append({"tag": tok, "access": "write", "instr": "CALL"})
        else:
            # the called block is not in these files, so the direction of the parameter is not known
            refs.append({"tag": tok, "access": "unknown", "instr": "CALL"})
    return refs, compact_call(block, inst, params, callee is not None)


def compact_call(block, inst, params, known):
    c = {"block": block}
    if inst:
        c["instance"] = inst
    if params:
        c["params"] = params
    if not known:
        c["interface_known"] = False
    return c


def statement_refs(stmt, interfaces, local_names, problems, where, state=None):
    """(refs, call or None) for one statement (label already removed).

    state: {"db": open shared DB or None}, carried from statement to statement of a block and updated here
    (OPN DB sets it; OPN with an indirect or unknown DB, a call and a jump label clear it), and "di": the open
    instance DB (OPN DI sets it). CDB swaps the two (A5E41492943-AA, 5.3 p.73). With no state, a DB-relative
    access gives no reference."""
    if state is None:
        state = {"db": None, "di": None}
    if not stmt:
        return [], None
    up = stmt.upper()
    if up.startswith("CALL") and (len(up) == 4 or not up[4].isalnum()):
        res = call_refs(stmt, interfaces, local_names, problems, where, state.get("db"))
        state["db"] = state["di"] = None   # the called block may open other DBs
        return res
    parts = stmt.split(None, 1)
    op = parts[0].upper()
    rest = parts[1] if len(parts) > 1 else ""
    if op in ("CDB", "TDB"):
        # "The instruction swaps the data block registers" (A5E41492943-AA, 5.3 p.73); TDB is the German mnemonic
        state["db"], state["di"] = state.get("di"), state.get("db")
        return [], None
    if op.endswith("(") or op in (")", ")MCR") or not rest:
        return [], None
    if op in ("L", "T") and rest.strip().upper() in ("STW", "DBNO", "DBLG", "DINO", "DILG"):
        return [], None
    if op in LABEL_OPS or (op != "=" and re.match(r"^[+\-*/=<>]+[IDR]?$", op)):
        return [], None
    if op in OPEN_OPS:
        if "[" in rest:
            state["db"] = state["di"] = None
            problems.append("%s: %s %s opens a data block that is not known from the file." % (where, op, rest.strip()))
            return [], None
        blk = norm_block(rest)
        if re.match(r"^DI\d+$", blk):   # OPN DI opens the instance DB; the shared DB stays as it was
            state["di"] = "DB" + blk[2:]
        else:
            state["db"] = blk if re.match(r"^DB\d+$", blk) or SYMBOL_RE.match(blk) else None
        return [{"tag": blk, "access": "read", "instr": op}], None
    if op in CALL_OPS:
        state["db"] = state["di"] = None
        return [], {"block": norm_block(rest), "interface_known": False}
    if rest.strip().upper() in STATUS_BITS and op in READ_OPS:
        return [], None
    tok, kind = operand(rest, local_names, state.get("db"))
    if kind == "db-unknown":
        problems.append("%s: %s %s: the open data block is not determined here (not known: no OPN DB before it in "
                        "this block, or a call, a label, a fully qualified DB access or a CDB with no known instance DB in "
                        "between), so it gives no reference." % (where, op, tok))
        return [], None
    if kind == "indirect":
        problems.append("%s: %s %s uses indirect addressing; its target is not known." % (where, op, tok))
        return [], None
    if kind != "tag":
        return [], None
    if DB_ABS_RE.match(re.sub(r"\s+", " ", rest.strip())) or QUALIFIED_SYMBOL_RE.match(rest.strip()):
        # A fully qualified DB access (DB11.DBD 0, "DB_Motor".x). The STL reference documents OPN (5.2) but not
        # what such an access does to the DB register, so from here the open DB is not determined: a later
        # DBX/DBB/DBW/DBD access gives a warning, never a reference to a DB that may be the wrong one.
        state["db"] = None
    if op in READ_OPS:
        return [{"tag": tok, "access": "read", "instr": op}], None
    if op in WRITE_OPS:
        return [{"tag": tok, "access": "write", "instr": op}], None
    if op in EDGE_OPS:
        return [{"tag": tok, "access": "read", "instr": op}, {"tag": tok, "access": "write", "instr": op}], None
    return [], None


def networks(lines, interfaces, local_names, rid):
    """Networks of an STL code section.

    lines: [{"number", "text"}] after BEGIN. interfaces: {BLOCK: {PARAM: section}} for blocks in the same
    files. local_names: upper-case names the block declares. Returns (networks, problems)."""
    nets, problems = [], []
    cur = None
    state = {"db": None, "di": None}
    buf, buf_line = "", None

    def new(number):
        return {"number": number, "language": "STL", "statements": [], "refs": [], "comments": []}

    def flush_statements(text, line_no):
        nonlocal cur
        if cur is None:
            cur = new(len(nets) + 1)
            nets.append(cur)
        for raw in split_top(text, ";", parens=False)[:-1]:
            s = re.sub(r"\s+", " ", raw.strip())
            if not s:
                continue
            label = None
            m = LABEL_RE.match(s)
            if m and not s.upper().startswith(("CALL",)):
                label, s = m.group(1), s[m.end():].strip()
                state["db"] = state["di"] = None   # a jump target: which DBs are open depends on the path taken
            where = "%s network %d" % (rid, cur["number"])
            refs, call = statement_refs(s, interfaces, local_names, problems, where, state)
            idx = len(cur["statements"])
            cur["statements"].append({"line": line_no, "text": (label + ": " if label else "") + s})
            cur["refs"].extend(dict(r, stmt=idx) for r in refs)
            if call:
                cur.setdefault("calls", []).append(call)

    for ln in lines:
        code, comment = split_comment(ln["text"])
        if NETWORK_RE.match(code) and not buf.strip():
            cur = new(len(nets) + 1)
            nets.append(cur)
            continue
        t = TITLE_RE.match(code)
        if t and not buf.strip():
            if cur is None:
                cur = new(len(nets) + 1)
                nets.append(cur)
            cur["title"] = t.group(1).strip()
            continue
        if comment and not code.strip() and cur is not None and not cur["statements"] and not buf.strip():
            cur["comments"].append(comment)
        if not code.strip():
            continue
        if not buf.strip():
            buf_line = ln["number"]
        buf += " " + code
        if ";" in code:
            parts = split_top(buf, ";", parens=False)
            done = ";".join(parts[:-1]) + ";"
            flush_statements(done, buf_line)
            buf = parts[-1]
            buf_line = ln["number"] if buf.strip() else None
    if buf.strip():
        problems.append("%s: text after the last ';' was not read: %s" % (rid, buf.strip()[:60]))
    out = []
    for n in nets:
        net = {"number": n["number"], "language": "STL",
               "text": "\n".join(s["text"] + ";" for s in n["statements"])}
        if n.get("title"):
            net["title"] = n["title"]
        if n["comments"]:
            net["comment"] = "\n".join(n["comments"])
        if n["refs"]:
            net["refs"] = n["refs"]
        if n.get("calls"):
            net["calls"] = n["calls"]
        if n["statements"]:
            net["first_line"] = n["statements"][0]["line"]
        out.append(net)
    return out, problems
