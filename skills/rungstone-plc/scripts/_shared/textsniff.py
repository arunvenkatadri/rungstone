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


# IEC 61131-3 Instruction List operators (with the N and C modifiers and the "(" deferral).
IL_OP_RE = re.compile(
    r"^(?:[A-Za-z_]\w*\s*:\s*)?(LDN?|STN?|S|R|ANDN?|&N?|ORN?|XORN?|NOT|ADD|SUB|MUL|DIV|MOD|GT|GE|EQ|NE|LE|LT|"
    r"JMPC?N?|CALC?N?|CAL|RETC?N?|\))(?:\(|\s|$)", re.I)


def is_il_body(lines):
    """True when the code lines of a POU body are IEC Instruction List rather than Structured Text.

    IL has one operator per line and no ';'. The body counts as IL only when its first code line is an IL
    operator, no line ends with ';', and no line other than a CAL holds ':=' (an ST assignment)."""
    code = []
    for l in lines:
        s = COMMENT_RE.sub("", l).strip()
        if s:
            code.append(s)
    if not code or not IL_OP_RE.match(code[0]):
        return False
    for s in code:
        if s.endswith(";"):
            return False
        if ":=" in s and not re.match(r"^(?:\w+\s*:\s*)?CAL", s, re.I):
            return False
    return sum(1 for s in code if IL_OP_RE.match(s)) * 2 >= len(code)


# CODESYS V2.3 .exp files hold graphical POU bodies as marker lines (_LD_BODY, _FBD_BODY, _SFC_BODY, _CFC_BODY)
# followed by element records. The layout is not publicly documented; only the marker is used, to refuse the body.
CODESYS23_BODY_RE = re.compile(r"^\s*_(LD|FBD|SFC|CFC)_BODY\b")


# Ladder neutral text and RSLogix 500 ASCII: SOR ... EOR, or INSTRUCTION(operands).
ROCKWELL_LADDER_RE = re.compile(r"\bSOR\b.*\bEOR\b|\b[A-Z][A-Z0-9]{1,5}\(")
MNEMONIC_RE = re.compile(r"^\s*(?:\d+\s+)?(LD|LDI|LDN|LDNOT|LDP|LDF|AND|ANI|ANDN|ANDNOT|OR|ORI|ORN|ORNOT|OUT|SET|RST|"
                         r"ANB|ORB|MPS|MRD|MPP|INV|PLS|PLF|MOV|END|TIM|CNT|KEEP|DIFU|DIFD)\b(?!\s*\()", re.I)


def is_mnemonic_list(text):
    """True for an instruction/mnemonic list (LD X0 / OUT Y0 ...) that has no Rockwell ladder form at all."""
    lines = [l for l in text.splitlines() if l.strip()]
    if any(ROCKWELL_LADDER_RE.search(l) for l in lines):
        return False
    hits = sum(1 for l in lines if MNEMONIC_RE.match(l))
    return hits >= 2 and hits * 2 >= len(lines)
