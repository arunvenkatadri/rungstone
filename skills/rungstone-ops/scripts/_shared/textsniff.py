"""
textsniff.py - recognise PLC text formats that look like another language.

A text file must go to the reader of its own language, or be reported as "not read",
never be handed to the reader of a language that merely looks similar.  These checks
run before the IEC/SCL and ladder-text readers:

  * STEP 7 (V5.x) STL source (.awl): the block keywords look like SCL, but the
    code section is a list of STL statements.  The format is described in
    Siemens "Programming with STEP 7" (V5.4, A5E00706944-01, chapter 13):
    every STL statement ends with ";", "NETWORK" starts a network, and the
    file extension is .AWL.
  * Rockwell .L5K (Logix ASCII import/export): an optional header, then
    "IE_VER := n.n;" and a CONTROLLER ... END_CONTROLLER component
    (Rockwell 1756-RM084K, chapter 2).
  * IEC 61131-3 Instruction List bodies inside an otherwise Structured Text
    file (.st, .exp, .il).
  * Instruction lists or mnemonic lists from other vendors' tools (one
    instruction per line, no parentheses): these look like ladder neutral
    text to a keyword search but are not.

Every function only reads the text it is given.
"""

import re

COMMENT_RE = re.compile(r"//[^\n]*|\(\*.*?\*\)", re.S)

# STEP 7 STL mnemonics, English (international) and German (SIMATIC), as the first word of a statement.
# Only used to tell an STL code section from SCL; the STL reader is skills/rungstone-plc/scripts/stl_source.py.
STL_OPS = {
    "A", "AN", "O", "ON", "X", "XN", "U", "UN", "=", "S", "R", "SET", "CLR", "NOT", "SAVE", "FP", "FN",
    "L", "T", "LAR1", "LAR2", "TAR1", "TAR2", "CAR", "TAK", "PUSH", "POP", "ENT", "LEAVE", "INC", "DEC",
    "JU", "JC", "JCN", "JCB", "JNB", "JBI", "JNBI", "JO", "JOS", "JZ", "JN", "JP", "JM", "JPZ", "JMZ", "JUO", "JL",
    "SPA", "SPB", "SPBN", "SPBB", "SPBNB", "SPBI", "SPBIN", "SPO", "SPS", "SPZ", "SPN", "SPP", "SPM", "SPPZ",
    "SPMZ", "SPU", "SPL", "LOOP", "BE", "BEC", "BEU", "BEA", "BEB", "CALL", "CC", "UC", "OPN", "AUF", "CDB", "TDB",
    "NOP", "BLD", "MCRA", "MCRD", "MCR(", ")MCR", "SD", "SE", "SF", "SP", "SS", "SA", "SI", "SV", "FR", "LC", "CU",
    "CD", "ZV", "ZR", "ITD", "ITB", "DTB", "DTR", "BTI", "BTD", "RND", "TRUNC", "INVI", "INVD", "NEGI", "NEGD",
    "NEGR", "SSI", "SSD", "SLW", "SRW", "SLD", "SRD", "RLD", "RRD", "AW", "OW", "XOW", "AD", "OD", "XOD", "UW",
    "UD", "A(", "AN(", "O(", "ON(", "X(", "XN(", "U(", "UN(", ")",
}
STL_ARITH_RE = re.compile(r"^(?:[+\-*/]|MOD|==|<>|>=|<=|>|<)[IDR]?$")
STL_BLOCK_RE = re.compile(r"^\s*(ORGANIZATION_BLOCK|FUNCTION_BLOCK|FUNCTION)\b(.*)$", re.I | re.M)
STL_LABEL_RE = re.compile(r"^[A-Za-z_]\w{0,3}\s*:(?!=)\s*")


def _code_section(chunk):
    """Text between BEGIN and the block's END_ keyword (None when there is no BEGIN)."""
    m = re.search(r"^\s*BEGIN\b", chunk, re.I | re.M)
    if not m:
        return None
    e = re.search(r"^\s*END_(ORGANIZATION_BLOCK|FUNCTION_BLOCK|FUNCTION)\b", chunk[m.end():], re.I | re.M)
    return chunk[m.end():m.end() + e.start()] if e else chunk[m.end():]


def stl_statement(stmt):
    """True when one statement (without its ';') is an STL instruction, not an SCL statement."""
    s = STL_LABEL_RE.sub("", stmt.strip(), count=1)
    if not s:
        return False
    word = s.split(None, 1)[0].upper()
    if word == "CALL":
        return True
    if ":=" in s:
        return False
    return word in STL_OPS or bool(STL_ARITH_RE.match(word))


def is_stl_source(text):
    """True when a STEP 7 block source has at least one logic block whose code section is STL.

    STL: a line that is only NETWORK, or statements (each ended by ';') that mostly start with an STL mnemonic.
    SCL has neither: its statements are assignments, calls with parentheses and control keywords."""
    blocks = list(STL_BLOCK_RE.finditer(text))
    for i, m in enumerate(blocks):
        end = blocks[i + 1].start() if i + 1 < len(blocks) else len(text)
        code = _code_section(text[m.start():end])
        if code is None:
            continue
        clean = COMMENT_RE.sub("", code)
        if re.search(r"^\s*NETWORK\s*$", clean, re.I | re.M):
            return True
        stmts = [s for s in (x.strip() for x in clean.split(";")) if s and not re.match(r"^TITLE\s*=", s, re.I)]
        if stmts and sum(1 for s in stmts if stl_statement(s)) * 2 >= len(stmts):
            return True
    return False


L5K_RE = re.compile(r"^\s*IE_VER\s*:=\s*[\d.]+\s*;", re.M)


def is_l5k(text):
    """Rockwell Logix ASCII export: IE_VER := n.n; and a CONTROLLER ... END_CONTROLLER component."""
    head = text[:20000]
    return bool(L5K_RE.search(head)) or (bool(re.search(r"^\s*CONTROLLER\s+\w+", head, re.M))
                                         and bool(re.search(r"^\s*END_CONTROLLER\b", text, re.M)))


# IEC 61131-3 Instruction List operators (with the N and C modifiers and the "(" deferral). Checked against the
# CODESYS and Beckhoff TwinCAT 3 help pages "Modifiers and operators in IL".
IL_OPS = (r"LDN?|STN?|S|R|ANDN?|&N?|ORN?|XORN?|NOT|ADD|SUB|MUL|DIV|MOD|GT|GE|EQ|NE|LE|LT|JMPC?N?|CALC?N?|CAL|"
          r"RETC?N?|\)")
IL_OP_RE = re.compile(r"^(?:[A-Za-z_]\w*\s*:\s*)?(%s)(?:\(|\s|$)" % IL_OPS, re.I)
IL_LABEL_RE = re.compile(r"^[A-Za-z_]\w*\s*:\s*$")


def _code_lines(lines):
    text = COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), "\n".join(lines))
    return [l.strip() for l in text.splitlines() if l.strip()]


def is_il_body(lines):
    """True when the code lines of a POU body are IEC Instruction List.

    Positive evidence: no line ends with ';' (IL has no statement terminator), and every code line is an IL
    operator line (an optional "label:" in front), a label on its own line, or a line of the parameter list of a
    CAL that opened a '(' and has not closed it yet ("IN := x," / "Q => y" / ")")."""
    code = _code_lines(lines)
    if not code:
        return False
    ops = 0
    in_call = False
    for s in code:
        if s.endswith(";"):
            return False
        if in_call:
            if s.count(")") > s.count("("):
                in_call = False
            continue
        m = IL_OP_RE.match(s)
        if m:
            ops += 1
            if m.group(1).upper().startswith("CAL") and s.count("(") > s.count(")"):
                in_call = True
            continue
        if IL_LABEL_RE.match(s):
            continue
        return False
    return ops > 0


# --------------------------------------------------------------------------------------------------------------
# Positive evidence for Structured Text and SCL: a body is analysed as ST/SCL only when its statements parse as
# ST/SCL statements. Anything else (IL, textual SFC, S7-200 STL, an unknown dialect) is reported as not read.
# --------------------------------------------------------------------------------------------------------------
_ST_COMMENTS_RE = re.compile(r"\(\*.*?\*\)|/\*.*?\*/|//[^\n]*|\{[^{}]*\}", re.S)
_ST_STRINGS_RE = re.compile(r"'(?:\$.|[^'$])*'|\"(?:\$.|[^\"$])*\"")


def _st_string(m):
    # A double-quoted token is a name in SCL ("DB".x) and a WSTRING in IEC ST; either way keep it name-shaped.
    return '"s"' if m.group(0).startswith('"') else "'s'"
_ST_LEAD_RE = re.compile(
    r"^(?:(?:ELS)?IF\b.*?\bTHEN\b|CASE\b.*?\bOF\b|(?:FOR|WHILE)\b.*?\bDO\b|ELSE\b|REPEAT\b|"
    r"END_(?:IF|CASE|FOR|WHILE|REPEAT|REGION)\b|REGION\b[^\n]*\n|__TRY\b|__CATCH\b(?:\s*\(\s*\w+\s*\))?|__FINALLY\b|__ENDTRY\b|"
    r"[\w#.+\-]+(?:\s*(?:,|\.\.)\s*[\w#.+\-]+)*\s*:(?!=))\s*", re.I | re.S)
_ST_LVALUE = r"[#\"\w][\w#\".\[\]\^, +\-*()]*?"
_ST_ASSIGN_RE = re.compile(r"^%s\s*(?::=|S=|R=|REF=)\s*\S" % _ST_LVALUE, re.S)
_ST_CALL_RE = re.compile(r"^[#\"\w][\w#\".\[\]\^]*\s*\(.*\)$", re.S)
_ST_ALONE_RE = re.compile(r"^(?:RETURN|EXIT|CONTINUE|(?:JMP|GOTO)\s+\w+|UNTIL\b.+)$", re.I | re.S)


def _strip_st_comments(text):
    """text with (* *) and /* */ comments (nested, as CODESYS allows), // line comments and {pragmas} replaced
    by a space. Strings are skipped over. An unterminated comment runs to the end, as a compiler reads it."""
    out, i, n = [], 0, len(text)
    while i < n:
        c, two = text[i], text[i:i + 2]
        if c in "'\"":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "$" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif two in ("(*", "/*"):
            close = "*)" if two == "(*" else "*/"
            depth, j = 1, i + 2
            while j < n and depth:
                if text[j:j + 2] == two:
                    depth, j = depth + 1, j + 2
                elif text[j:j + 2] == close:
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            out.append(" ")
            i = j
        elif two == "//":
            j = text.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
        elif c == "{":
            j = text.find("}", i)
            i = n if j < 0 else j + 1
            out.append(" ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def st_profile(body):
    """(known, unknown, samples) for the statements of an ST or SCL body (text after the declarations).

    A statement is known when, after its leading control keywords (IF ... THEN, ELSIF, ELSE, CASE ... OF,
    case labels, FOR/WHILE ... DO, REPEAT, END_xxx, REGION), it is empty, an assignment (:=, S=, R=, REF=), a
    call "name(...)", RETURN/EXIT/CONTINUE, a jump, or UNTIL. samples: the first unknown statements."""
    text = _ST_STRINGS_RE.sub(_st_string, _strip_st_comments(body))
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text)
    known = unknown = 0
    samples = []
    parts = text.split(";")
    for i, part in enumerate(parts):
        st = part.strip()
        while st:
            m = _ST_LEAD_RE.match(st)
            if not m or not m.group(0):
                break
            st = st[m.end():].strip()
        if not st:
            continue
        if i == len(parts) - 1 and re.fullmatch(r"(?:END_\w+\s*)*", st, re.I):
            continue
        if _ST_ASSIGN_RE.match(st) or _ST_CALL_RE.match(st) or _ST_ALONE_RE.match(st):
            known += 1
        else:
            unknown += 1
            if len(samples) < 3:
                samples.append(re.sub(r"\s+", " ", st)[:60])
    return known, unknown, samples


def is_st_body(body, max_unknown=0.1):
    """True when an ST/SCL body parses as ST/SCL statements: at most max_unknown of them unknown, and a body
    with code has at least one known statement."""
    known, unknown, _ = st_profile(body)
    if known + unknown == 0:
        return True
    return known > 0 and unknown <= max_unknown * (known + unknown)


# IEC 61131-3 textual SFC (INITIAL_STEP / STEP / TRANSITION FROM ... TO ... / ACTION inside a POU body).
SFC_TEXT_RE = re.compile(r"^\s*(INITIAL_STEP|STEP)\s+\w+\s*:|^\s*TRANSITION\b[^\n]*\bFROM\b", re.I | re.M)


def is_sfc_text(body):
    return bool(SFC_TEXT_RE.search(_ST_COMMENTS_RE.sub(" ", body)))


# S7-200 (STEP 7-Micro/WIN) statement list: "Network 1 // title" lines and one instruction per line with no ';'.
# Form checked against the S7-200 Programmable Controller System Manual, Edition 08/2008, A5E00307987-04 (the STL
# examples in the instruction set chapter: "Network1 //...", "LD I0.0", "A I0.1", "= Q0.0", "S Q0.3, 1").
S7200_NETWORK_RE = re.compile(r"^\s*Network\s+\d+\b", re.I | re.M)
S7200_OPS = {"LD", "LDN", "A", "AN", "O", "ON", "=", "S", "R", "NOT", "LPS", "LRD", "LPP", "LDS", "EU", "ED", "ALD",
             "OLD", "TON", "TOF", "TONR", "CTU", "CTD", "CTUD", "CALL", "MOVB", "MOVW", "MOVD", "MOVR", "JMP", "LBL",
             "ENI", "ATCH", "CRET", "RET", "END", "STOP", "LDI", "LDNI", "AI", "ANI", "OI", "ONI", "SI", "RI"}


def is_s7200_stl(text):
    """True for S7-200 STL: a "Network n" line, and instruction lines without ';' that start with an S7-200
    STL mnemonic."""
    if not S7200_NETWORK_RE.search(text):
        return False
    lines = [COMMENT_RE.sub("", l).strip() for l in text.splitlines()]
    ins = [l for l in lines if l and not S7200_NETWORK_RE.match(l)]
    hits = [l for l in ins if l.split()[0].upper() in S7200_OPS and not l.endswith(";")]
    return len(hits) >= 2


# CODESYS V2.3 .exp files hold graphical POU bodies as marker lines (_LD_BODY, _FBD_BODY, _SFC_BODY, _CFC_BODY)
# followed by element records. The layout is not publicly documented; only the marker is used, to refuse the body.
CODESYS23_BODY_RE = re.compile(r"^\s*_(LD|FBD|SFC|CFC)_BODY\b")


# Ladder neutral text and RSLogix 500 ASCII: SOR ... EOR, or INSTRUCTION(operands).
ROCKWELL_LADDER_RE = re.compile(r"\bSOR\b.*\bEOR\b|\b[A-Z][A-Z0-9]{1,5}\(")
MNEMONIC_RE = re.compile(r"^\s*(?:\d+\s+)?(LD|LDI|LDN|LDNOT|LDP|LDF|AND|ANI|ANDN|ANDNOT|OR|ORI|ORN|ORNOT|OUT|SET|RST|"
                         r"ANB|ORB|MPS|MRD|MPP|INV|PLS|PLF|MOV|END|TIM|CNT|KEEP|DIFU|DIFD)\b(?!\s*\()", re.I)


def _strip_instructions(line):
    """(line with every INSTRUCTION(...) removed, how many were removed). Parentheses are balanced, so
    CPT(X,(A+B)*2) is one instruction; an unbalanced line comes back unchanged with count 0."""
    out, i, n, count = [], 0, len(line), 0
    while i < n:
        m = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\(").match(line, i)
        if m and (i == 0 or not (line[i - 1].isalnum() or line[i - 1] == "_")):
            depth, j = 0, m.end() - 1
            while j < n:
                if line[j] == "(":
                    depth += 1
                elif line[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if depth:
                return line, 0
            count += 1
            i = j + 1
            continue
        out.append(line[i])
        i += 1
    return "".join(out), count


def is_ladder_rung(line):
    """Positive evidence that one line (its rung number already removed) is a ladder rung Rungstone reads:
    RSLogix 500 ASCII ("SOR ... EOR"), or Rockwell neutral text made only of INSTRUCTION(operands) with
    [ , ] branches and an optional closing ';'. "MOV(021) #10 D0" (an Omron mnemonic with its function code)
    is neither."""
    t = line.strip()
    if re.match(r"^SOR\b.*\bEOR$", t):
        return True
    rest, count = _strip_instructions(t)
    return count > 0 and re.fullmatch(r"[\s\[\],;]*", rest) is not None


def is_mnemonic_list(text):
    """True for an instruction/mnemonic list (LD X0 / OUT Y0 ...) that has no Rockwell ladder form at all."""
    lines = [l for l in text.splitlines() if l.strip()]
    if any(ROCKWELL_LADDER_RE.search(l) for l in lines):
        return False
    hits = sum(1 for l in lines if MNEMONIC_RE.match(l))
    return hits >= 2 and hits * 2 >= len(lines)
