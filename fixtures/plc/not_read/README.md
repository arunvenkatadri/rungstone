# Not-read fixtures

Small files written for Rungstone's tests (original content). Each is a format or language that
Rungstone has no reader for. The tests check that every command reports each one under "Not read"
and never analyses it as another language.

- `Conveyor_STL.awl`: STEP 7 Classic STL source (an FB with networks, its instance DB, and OB 1
  calling it). Before this fixture, it was parsed as SCL.
- `Line.L5K`: Rockwell L5K text export (header, `IE_VER`, a controller with a tag, a program with a
  ladder routine, a task). Before this fixture, it was parsed as IEC Structured Text.
- `Dosing_IL.st`: IEC source with one ST function block and one Instruction List (IL) function block.
  Before, the IL body was parsed as ST.
- `Dosing_IL_PLCopen.xml`: PLCopen XML with an IL body and an ST program. Before, the IL body was
  parsed as ST.
- `Press_mnemonics.txt`: a vendor instruction (mnemonic) list. Before, it was parsed as ladder text.

## How each check was made

All the tests use files authored for Rungstone. None was run on real customer or vendor files.

| Check | Checked against |
|---|---|
| STEP 7 STL source: block keywords, `BEGIN`, `NETWORK`, statements ended by `;`, `//` comments, `.awl` extension, source-file `CALL` form | Siemens, *Programming with STEP 7* V5.4, Edition 03/2006, A5E00706944-01, chapter 13 (STL source files) |
| STL mnemonics used to tell STL statements from SCL (English and German) | Siemens, *Statement List (STL) for S7-300 and S7-400 Programming*, A5E00706960-01 (title page: Edition 03/2003; imprint: 03/2006), appendix A: every mnemonic in the set is in its table |
| Rockwell `.L5K`: `IE_VER := ...;` version line, `CONTROLLER` ... `END_CONTROLLER` | Rockwell, *Logix5000 Controllers Import/Export Reference Manual*, 1756-RM084K-EN-P, May 2005, chapter 2. The copy was hosted by a third party, because Rockwell's site refused automated reads. The newer edition was not read. |
| IEC Instruction List: operator set (`LD`, `ST`, `S`, `R`, `AND`, `OR`, `JMP`, `CAL`, `RET`, ...) | CODESYS online help and Beckhoff TwinCAT 3 help, "Modifiers and operators in IL". That IL lines do not end with `;` is taken from their examples, since neither page states it. |
| IEC Instruction List, form: a label on its own line, `CAL fb(` with its parameters on the following lines (`IN := x,`, `Q => y`) | The same CODESYS and Beckhoff help pages (their CAL examples). Every code line must be an IL operator line, a label, or part of an open CAL parameter list. |
| S7-200 (STEP 7-Micro/WIN) statement list: `Network n // comment` lines, one instruction per line without `;`, operands after a comma (`S Q0.3, 1`, `MOVB 100, SMB34`), mnemonics `LD`, `A`, `O`, `=`, `EU`, `CALL`, `MOVW` ... | Siemens, *S7-200 Programmable Controller System Manual*, Edition 08/2008, A5E00307987-04, the STL examples in the instruction chapters. The `ORGANIZATION_BLOCK` / `SUBROUTINE_BLOCK` framing of a Micro/WIN `.awl` export is not in that manual and is not relied on: the check uses the network and statement form only. |
| IEC textual SFC: `INITIAL_STEP name:`, `STEP name:`, `TRANSITION ... FROM` | **Experimental.** Not checked against a document (the IEC standard is not public). Taken as SFC whenever a step or transition header appears in a POU body; the output says the check is experimental. Wrongly matching only means a body is not read. |
| Structured Text and SCL (positive evidence): Rungstone's ST/SCL reader (`st_reader.py`, the one `simulate.py` runs) must read the body's statements, at most one in ten unread | Rungstone's own rule, not a vendor document: there is one reader, so a body it can read is never refused. It reads assignments (`:=`, `+=`, `-=`, `S=`, `R=`, `REF=`), slices and absolute addresses (`#x.%X0`, `%QD42`), calls with or without parameters (also an output bound to nothing, `Error =>,`, and the Logix enumerated operands written as words, `Units per sec`, `Units per sec2` and `Units per sec3`, and no other run of words), SCL's integer division `a DIV b`, variables named `Return`, `Exit` or `Continue`, IF/CASE (also with string labels)/FOR/WHILE/REPEAT, REGION, `__TRY`, jumps and labels. Tested on every ST and SCL file in the repository, on the authored samples and on the 1,576-file corpus run in PR #33. A body it cannot read is not read, never read in part. |
| Ladder text (positive evidence): every rung is RSLogix 500 ASCII `SOR ... EOR`, or only `INSTRUCTION(operands)` with `[ , ]` branches | The forms Rungstone already read; a line such as `MOV(021) #10 D0` (a function code, then operands) is neither, so the file is not read. |
| Alarm, event or trend log saved as CSV: a `Time`, `Timestamp`, `Date` (or similar) column | Rungstone's own rule, not a vendor document: an I/O list has one row per signal, a log one row per event. Not read as tags. |
| Vendor mnemonic lists (`LD X0`, `OUT Y0`, ...) | **Experimental.** Not checked against vendor documentation. The output says so. |
| CODESYS V2.3 graphical bodies (`_LD_BODY` and similar) | **Experimental.** The layout is not publicly documented. The output says so. |
| Blocks in a text source: every `END_FUNCTION_BLOCK`, `END_FUNCTION`, `END_PROGRAM`, `END_ORGANIZATION_BLOCK`, `END_DATA_BLOCK`, `END_TYPE`, ... must have a header Rungstone found, and text before the first header is listed | Rungstone's own rule, not a vendor document: a block whose header has other text before it on its line was dropped with no note. Now the file is listed as not read in part, so it never reads as complete. Byte-order marks before a header are ignored. |
| Unit structure (`UNIT name;` with an `IMPLEMENTATION` section): the unit's uses and interface | **Experimental.** Not checked against a document; seen in the corpus run of PR #33. The functions in the unit are read as ST where the reader reads them; the unit itself is listed as not read. |
| CODESYS V2.3 library reference (`LIBRARY`, `NumOfPOUs:`, `END_LIBRARY`): POU names only, no code | **Experimental.** Not checked against a document; seen in the corpus run of PR #33. The output says so. |

Every check above except the ST/SCL and ladder rows only decides that a file is *not read*; those two decide
that a body *is* read, and anything that fails them is reported as not read. None of the not-read checks reads logic.

The table of samples in `tests/test_language_table.py` (authored, in the real form of each language) is run in
both directions: every not-read form is refused, and the ST, SCL, RSLogix 500 ASCII, neutral text and I/O list
forms stay read.
