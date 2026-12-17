# TwinCAT diff fixture

Two versions of the same small conveyor project, written for Rungstone's tests (original content).
`v1/` is the starting point; `v2/` is the same project after one change set:

- `FB_Conveyor`: the downstream-full permissive is removed from the motor command, the jam timer
  preset moves from 3 s to 5 s, and a horn output is added.
- `FB_StackLight` is new; `MAIN` calls it.
- `GVL_IO`: new horn output `bHorn`; `nPartCount` goes from INT to DINT.
- `GVL_Param`: `tJamClear` initial value changes from T#5S to T#8S (declaration only).
- `ST_ConveyorStatus`: `nParts` INT to DINT, new member `bHornOn`.
- `PlcTask.TcTTO`: cycle time 10000 us to 5000 us.
- `Line.tsproj`: task cycle 10 ms to 5 ms; `bStartButton` moves from channel 1 to channel 3; `bHorn` is
  linked to a new output channel.
- `FB_EStopMonitor` changes too. Its name marks it as safety-related, so it is excluded and never compared.
