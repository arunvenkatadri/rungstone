# TwinCAT real-pattern fixture

Two versions of a small cell project, written for Rungstone's tests (original content; no third-party code). An
independent reviewer ran Rungstone over 16 public, open-licence TwinCAT 3 projects and reported patterns the
first fixture (`twincat_project`) did not have. This folder reproduces those patterns in authored files so the
fixes stay tested. The files are not exported from TwinCAT and are not a customer project.

Patterns reproduced:

- Real file habits: `.TcPOU`, `.TcGVL`, `.TcTTO` and `.plcproj` files start with a UTF-8 BOM and use CRLF line
  endings (`.gitattributes` keeps those bytes as written).
- A TwinSAFE project in a sibling folder (`CellSafety/`, with a `.splcProj`, a `TargetSystemConfig.xml` and a
  `.sal` file), referenced only by the system project `Cell.tsproj`. Its content is placeholder text; it must
  never be read and must be reported as excluded.
- In `PLC1.plcproj`: `CompilerDefines`, a library placeholder with `Parameters` (`Param.MaxSuites`,
  `Param.MaxTests`), a `SubObject` item, a `None` item for the `.tmc` file and a `ProjectExtensions` block.
- The `F_` function prefix TwinCAT uses for ordinary functions (`F_Scale`, and the `F_GetVersion` family under
  `Version/`).
- Methods that set a default return value, `RETURN` early on an error, then set the real result (`M_Open`,
  `M_Send`), and one that overwrites a value with no path in between (`M_Close`, a real finding).
- Method locals with the same name in sibling methods: `M_Send`'s `i` is unused and its `bLatch` is only ever
  set TRUE (real findings), while `M_Close` uses and clears its own.
- Bit writes to a word in a qualified global list (`GVL_IO.wStatus.0 := ...`).

`v2/Cell` changes: compiler define `HAS_ROBOT` added; library parameter `MaxSuites` removed and `MaxTests` set
to 200; the project options in `ProjectExtensions` changed.
