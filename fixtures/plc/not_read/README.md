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
| STL mnemonics used to tell STL statements from SCL (English and German) | Siemens, *Statement List (STL) for S7-300 and S7-400 Programming*, Edition 03/2003, A5E00706960-01, appendix A: every mnemonic in the set is in its table |
| Rockwell `.L5K`: `IE_VER := ...;` version line, `CONTROLLER` ... `END_CONTROLLER` | Rockwell, *Logix5000 Controllers Import/Export Reference Manual*, 1756-RM084K-EN-P, May 2005, chapter 2. The copy was hosted by a third party, because Rockwell's site refused automated reads. The newer edition was not read. |
| IEC Instruction List: operator set (`LD`, `ST`, `S`, `R`, `AND`, `OR`, `JMP`, `CAL`, `RET`, ...) | CODESYS online help and Beckhoff TwinCAT 3 help, "Modifiers and operators in IL". That IL lines do not end with `;` is taken from their examples, since neither page states it. |
| Vendor mnemonic lists (`LD X0`, `OUT Y0`, ...) | **Experimental.** Not checked against vendor documentation. The output says so. |
| CODESYS V2.3 graphical bodies (`_LD_BODY` and similar) | **Experimental.** The layout is not publicly documented. The output says so. |

Every check only decides that a file is *not read*. None of them reads logic.
