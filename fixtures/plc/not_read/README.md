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
