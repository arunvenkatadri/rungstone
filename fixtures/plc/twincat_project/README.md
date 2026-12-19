# TwinCAT project folder fixture

Two versions of a small pick-and-place PLC project folder, written for Rungstone's tests (original content).
The files follow the documented TwinCAT 3 layout: a `.plcproj` (MSBuild XML) listing the object files, and
`.TcPOU`, `.TcGVL`, `.TcDUT`, `.TcIO`, `.TcTTO` and `.TcVIS` files with `<TcPlcObject>` roots. They were not
exported from TwinCAT and are not a customer project.

The graphical bodies (`FB_StackLamp` in LD, the `PRG_Sequence` SFC chart, the CFC action `A_Release`) hold
placeholder `XmlArchive` content only. Rungstone does not read that archive (its element meaning is not
published), so the placeholders only need to exist and to change between versions; their inner structure is
not meant to match what TwinCAT writes.

`v1/PickCell`:

- `PickCell.plcproj` lists every file below except `POUs/FB_Spare.TcPOU`, which TwinCAT would not compile
  (reported, not read, in folder mode). Libraries: `Tc2_MC2` (version set to 3.3.48.0) and `Tc2_Standard`.
- `FB_AxisMove`: ST body, methods `M_Start` and `M_Reset`, properties `P_Busy` (get) and `P_Velocity`
  (get and set), action `A_Stop`; implements `I_Resettable`.
- `FB_StackLamp`: LD body (not read) and an ST method.
- `PRG_Sequence`: SFC chart (not read), ST action `A_Grip`, CFC action `A_Release` (not read), ST transition
  `T_Gripped`.
- `_CompileInfo/` holds a file that must never be read (build output folder).

`v2/PickCell` is the same project after one change set:

- `M_Start` no longer checks `NOT bError` before starting a move.
- `FB_JamCheck` is new, listed in the project and called from `MAIN`; `GVL_IO` gets `bJamEye`.
- `T_Gripped` also needs `GVL_IO.bGripClosed`.
- The LD body of `FB_StackLamp` and the CFC action `A_Release` change (only their fingerprints can show it).
- `Tc2_MC2` is set to 3.3.52.0; `Tc3_EventLogger` is added.
- `PlcTask` cycle time 2 ms to 1 ms.
