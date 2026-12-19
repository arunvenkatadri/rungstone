# STEP 7 Classic STL source fixtures

Written for Rungstone's tests (original content). None is a real project file, and the reader has been
tested on these files only.

- `Conveyor_STL.awl`: FB 10 (a seal-in with a multi-instance timer), its instance DB 10, and OB 1 calling
  it. Block numbers are written with a space (`FB 10`).
- `v1/Mixer.awl`, `v2/Mixer.awl`: one change set on a mixer. UDT20, FC20 (several statements on one line,
  a label, a compare and a conditional jump), FB30 (nesting, an edge, a CALL of FC20), DB30 (instance),
  DB40 (from UDT20) and OB1 (a multi-line CALL of FB30). v2 adds a condition, changes a limit and moves
  an output from `Q 4.1` to `Q 4.2`.

## How each part of the reader was checked

| Part | Checked against |
|---|---|
| Block structure: `ORGANIZATION_BLOCK`, `FUNCTION_BLOCK`, `FUNCTION fc : type`, `DATA_BLOCK` (from STRUCT, UDT or FB), `TYPE` ... `STRUCT`, `BEGIN`, `END_...`, `TITLE =`, block properties (`AUTHOR`, `FAMILY`, `NAME`, `VERSION`, `KNOW_HOW_PROTECT`), system attributes `{S7_... := '...'}` | Siemens, *Programming with STEP 7* V5.4, Edition 03/2006, A5E00706944-01, chapter 13 (format tables and the examples in 13.7) |
| Declarations `VAR_INPUT`, `VAR_OUTPUT`, `VAR_IN_OUT`, `VAR`, `VAR_TEMP` | the same chapter |
| Code section: `NETWORK`, `TITLE =`, `//` comments, statements ended by `;` (several on one line), labels, `CALL FC1 (p := I0.0, ...);` and `CALL FB10, DB100 (...);` over one or several lines | the same chapter, examples 13.7.2 to 13.7.4 |
| Instruction mnemonics (English and German) and which operand each instruction reads or writes | Siemens, *Statement List (STL) for S7-300 and S7-400 Programming*, A5E00706960-01 (title page: Edition 03/2003; imprint: 03/2006; the Siemens-hosted copy AWL_e.pdf), appendix A and the chapter for each instruction group |
| Block numbers written with a space (`FB 10`), as in sources generated from blocks | **Not confirmed**: the manual's examples write `FB10`. Both forms are accepted and read as `FB10`. |
| Bare local names without `#` in the code (`L ITEM_NOS`) | the example in 13.7.3; read as the block's local when the block declares it |

## What is not done

- Indirect addressing (`A I [MD 2]`, `L DBW [AR1,P#0.0]`) and the address registers are not followed. A
  statement that uses them is listed as a warning and gives no reference.
- The open data block is followed only within a block, from `OPN DB n` (or a quoted DB symbol) to the next
  CALL, UC, CC, jump label or fully qualified DB access (`L DB11.DBD 0`, `A "DB_Motor".Stop`): `A DBX 0.0`
  there is `%DB10.DBX0.0`. `CDB` swaps the shared DB with the instance DB opened by `OPN DI n` in the same block
  ("The instruction swaps the data block registers", 5.3, p.73), so `OPN DB 32; OPN DI 5; CDB; T DBW 2` writes
  `%DB5.DBW2`; with no known instance DB, the open DB is not determined after it. Anywhere else, after `OPN DB [...]`, and for every `DIX`/`DIB`/`DIW`/`DID` access,
  the open DB is not determined: a warning, and no reference, never a reference to a DB that may be the wrong
  one. That a call, a label or a fully qualified access leaves the DB register not determined is Rungstone's own
  conservative rule: the reference manual (A5E41492943-AA, 04/2017) documents `OPN` (5.2, p.72) and that a
  block end re-opens the caller's data blocks (`BEU`, 10.4, p.156), but not what a fully qualified access does
  to the DB register.
- Status word bits read by bit logic (`A OV`, `O OS`, `AN BR`, `A ==0`) are not tags.
- A CALL parameter takes its direction (read, write) from the called block only when that block is in the
  same file. Otherwise the direction is "unknown", and the dependency map treats it as a possible write.
- Absolute addresses are kept as written (German `E`/`A` areas are not renamed to `I`/`Q`). A symbol table
  (`.sdf`, `.asc`) is not read, so a quoted symbol is not joined with its absolute address.
- Lint rules, the simulator and unit tests do not run STL. Each says so in its output.
- A block with the `KNOW_HOW_PROTECT` property is not read.
