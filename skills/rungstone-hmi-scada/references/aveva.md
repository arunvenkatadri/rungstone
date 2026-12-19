# AVEVA InTouch and System Platform

Read when the HMI/SCADA is AVEVA (Wonderware) InTouch HMI or System Platform (Application Server, Galaxy).
Both formats below are AVEVA's own CSV exports, read as text. The layouts come from AVEVA's public
documentation site. Rungstone's tests use files written for Rungstone by hand from that
documentation, not exports from a real InTouch application or Galaxy: say so when you report on a
customer file, and treat anything the file does that this page does not describe as a gap, not a guess.

## Getting exports

| Want | Ask for |
|---|---|
| InTouch tags, access names, alarm groups, alarm limits | Application Manager > select the application > File > DBDump (writes a `.csv`), or the `DBDump` command line. A managed InTouch application exports the same CSV from the Galaxy. |
| System Platform object instances, I/O, alarms, object scripts | IDE > select instances (or a template, for all its instances) > Galaxy > Export > Objects > Selected as CSV (the "Galaxy dump"). |
| InTouch windows, Galaxy graphics, `.aaPKG` object exports | Not readable here (binary). Ask for screenshots plus the tag and object exports above, and say the screens were not read. |

## InTouch DBDump CSV

```
:mode=ask
:IOAccess,Application,Topic,AdviseActive,DDEProtocol,...
FILL_PLC,DASABCIP,FILL_PLC,Yes,No,...
:AlarmGroup,Group,Comment,EventLogged,...,LoAlarmDisable,...
:IODisc,Group,Comment,...,AlarmState,AlarmPri,...,AccessName,ItemUseTagname,ItemName,ReadOnly,AlarmComment,...
"TankFull","FillLine","Tank high level",...,On,100,...,"FILL_PLC",No,"Tank_Full",Yes,"Check XV-301",...
:IOReal,Group,Comment,...,LoLoAlarmState,LoLoAlarmValue,LoLoAlarmPri,...,HiHiAlarmPri,...,AccessName,...
```

- A keyword row starts with `:` and names the section; its other cells name the **attributes** of the
  columns beneath it. Each record's name (tag, access name or alarm group) sits in the keyword's column.
  Read attributes **by the name in the keyword row**, never by position: AVEVA allows any order.
- Sections: `:IOAccess` (access names), `:AlarmGroup`, `:MemoryDisc :IODisc :MemoryInt :IOInt :MemoryReal
  :IOReal :MemoryMsg :IOMsg :GroupVar :HistoryTrend :TagID :IndirectDisc :IndirectAnalog :IndirectMsg`. Any
  other keyword is a gap: list it and say its records were not read.
- `;` starts a comment line, `\` at the end of a line continues it on the next line. `:mode=` is the import
  mode. `:KEYWORD=value` sets a default for that attribute's **empty** fields in later records, `:RESET` clears
  all defaults. `""` is a deliberate blank string and does not take the default.
- **PLC address** of an I/O tag = its `AccessName` + `ItemName` (if `ItemUseTagname` is Yes, the item is the
  tag name). The access name's `Application` and `Topic` (for example a DAServer and its topic) say which
  driver and PLC connection it uses; `DDEProtocol` No = SuiteLink, Yes = DDE, MX = Message Exchange. An access
  name used by a tag but missing from `:IOAccess` in the file is a gap (driver and topic unknown).
- Memory, Group Var, Hist Trend, Tag ID and indirect tags are HMI-internal: `not_plc`.
- `ReadOnly` Yes = the HMI cannot write the tag; No = the HMI may write it.
- **Alarms.** Discrete tags: `AlarmState` On or Off is the state that alarms (None = no alarm), `AlarmPri`.
  Analog tags: `LoLo/Lo/Hi/HiHi` each with `...AlarmState` (Yes/On = configured), `...AlarmValue` (limit),
  `...AlarmPri`; `MinorDev/MajorDev` deviation (percent from `DevTarget`); `ROC` rate of change (percent per
  `ROCTimeBase`); `AlarmValueDeadband`; `AlarmComment` is the alarm text. A tag's `...AlarmDisable` = 1
  disables that limit. An alarm group row has its own `...AlarmDisable` flags; AVEVA lists them but does not
  say how they apply to the tags in the group, so a group flag on a tag's alarm is **experimental**: report
  that the group's flag is set, not that the alarm is disabled.
- **Priorities** run 1 to 999 with **1 the most severe**. AVEVA's documentation shows four ranges only as an
  example (1-249, 250-499, 500-749, 750-999); a site's own ranges come from its alarm philosophy. Any mapping
  to another platform's priority names is a review item.

AVEVA's own attribute lists disagree in small places (the `:IOInt` table lists `AlarmComment` twice; the
`:IODisc` example row writes `InitialDis` and `DConversion` where the table says `InitialDisc` and
`Conversion`). Read whatever names the file's keyword row uses.

## System Platform Galaxy dump CSV

```
; Created on: ... from Galaxy: FillPlant
:TEMPLATE=<template name, which starts with a dollar sign>
:Tagname,Area,SecurityGroup,Container,ContainedName,...,IODevice,ShortDesc,...,Level.InputSource,Level.HiHi.Limit,...
FillTank3,Line3,Default,,,,,Fill tank 3,...,FILL_DI.Fast.Tank_Level,95.0,...
```

- Instances only (templates are never in it), grouped by template: a `:TEMPLATE=` line naming the template (template names start with a
  dollar sign), then a `:Tagname`
  header row naming the columns for that template's instances, then one row per instance. `;` lines are
  comments. A header starting with the infinity sign (shown as a yen sign in some code pages) is an Object
  Wizard value.
- Only **unlocked, configuration-time-writeable** attributes are exported. Anything locked in the template
  (often I/O references, alarm limits and scripts) is not in the file: say so, and ask for the template's
  settings if they matter.
- **I/O.** `<attribute>.InputSource` (read) and `<attribute>.OutputDest` (write) hold
  `DIObject.ScanGroup.Item`: the device integration object, its scan group, then the PLC item. Both set to the
  same item = read/write. `---Auto---` or a reference starting `<IODevice>` is I/O auto assignment: the DI
  object and scan group are assigned in the IDE and are not in the file, so the PLC address is a gap. A
  two-part `Object.Attribute` value is a reference to another Galaxy object, not to a PLC.
- **Limit alarms**: `<attribute>.HiHi|Hi|Lo|LoLo.Alarmed`, `.Limit`, `.Priority`, `.DescAttrName` (the
  message, or `me.<attribute>` naming a string attribute that holds it). **State alarms**: `<attribute>.Priority`,
  `.ActiveAlarmState` (the alarming state), `.DescAttrName`, `.Category`. Priority 1 to 999, 1 most urgent. With
  no alarm message set, AVEVA shows the object's `ShortDesc`.
- **Object scripts** (QuickScript .NET): `<script>.ExecuteText` (and `StartupText`, `OnScanText`,
  `OffScanText`, `ShutdownText`, `DeclarationsText`), `<script>.Expression`, `<script>.TriggerType`. Line
  breaks are written as `\n` (a literal backslash-n as `\\n`). In the script, `;` ends a statement, `=`
  assigns and `==` compares, a line starting with `'` and anything inside `{ }` is a comment. `Me` is the
  owning object; `MyContainer` and `MyArea` are the instance's Container and Area columns when the row gives
  them; `MyPlatform`, `MyEngine` and `MyHost` resolve at run time: report them as written. Script library
  code is not exported. Reads and writes are found by pattern, not by a full QuickScript parser: check any
  script that matters by reading it.
- Columns whose cells hold XML (`<UDAInfo>`, `<ExtensionInfo>`, `<CmdData>`) have no public layout: list
  them as not read.

**Tracing to the PLC.** A script that writes `Obj.Attr` reaches the PLC only through that attribute's
`OutputDest`; a script that reads `Obj.Attr` sees the PLC value through its `InputSource`. A Galaxy object
writing an item that the PLC logic also writes is a competing writer, exactly as for an HMI button.

## How each part was checked

Every part was checked against AVEVA's own documentation (InTouch HMI and System Platform pages on AVEVA's
documentation site, page numbers in brackets) and tested only on files written for Rungstone from it. None was
checked against a real InTouch application or Galaxy.

| Part | Checked against |
|---|---|
| DBDump keywords, keyword rows, record name in the keyword column, `:mode`, defaults, `:RESET`, comments, continuation, blank strings | AVEVA documentation [315603, 315605-315607, 315617, 315633, 315634, figures 316004 315973 315987 316005]; authored files |
| Access names, item names, `ItemUseTagname`, `ReadOnly`, tag types | AVEVA documentation [315615, 315618-315632]; authored files |
| Alarm states, limits, priorities (1 most severe), deviation, rate of change, deadbands, tag-level disables | AVEVA documentation [315618, 319323, 319341, 321256]; authored files |
| Alarm group disable flags applied to a tag's alarms | **Experimental**: the flags are documented [315616], how they apply to the tags in the group is not |
| Galaxy dump layout: comments, `:TEMPLATE=`, `:Tagname` header, one column per attribute, Object Wizard columns, `\n` in scripts, quoting | AVEVA documentation [248985, 248987, 248989, figure 249466, 661621]; authored files |
| I/O references `.InputSource` / `.OutputDest`, `DIObject.ScanGroup.Item`, auto assignment | AVEVA documentation [248608, 248612, 248623, 248991]; authored files. AVEVA's pages also write `.Output.Dest` once: only `.OutputDest` is read |
| Alarm and script column names (`.Limit`, `.Priority`, `.Alarmed`, `.DescAttrName`, `.ActiveAlarmState`, `.Category`, `.ExecuteText` ...) | AVEVA attribute documentation [266783, 264919, 267698, Object Scripts tab]; that the dump's headers use these names follows from "one column per attribute", but no public page shows a full header with them |
| QuickScript statements, comments, `Me` and relative references | AVEVA documentation [247154, 247043, 248888]; read by pattern, not a full parser; authored files |
| Migration to Ignition alarm modes (`Equality`, `AboveValue`, `BelowValue`) | Ignition 8.1 Tag Properties (alarm `mode`); priority ranges are AVEVA's example [319323] and every remap is a review item |
| File encoding | Not documented by AVEVA: read as UTF-8, then UTF-16, then cp1252 |
| `<UDAInfo>`, `<ExtensionInfo>`, `<CmdData>` cells | Not documented: not read, listed as gaps |

## Scripts in Rungstone

`parse_hmi.py` detects both formats by content and returns them as the same tag, alarm and script records
the other platforms use, plus the access names, alarm groups and Galaxy objects, and a `gaps` list of
everything it did not read. `verify_bindings.py` and `dependency_map.py` (as HMI/SCADA inputs) take the CSV files directly.
`migrate_tags.py` turns AVEVA Lo/LoLo limits into Ignition BelowValue alarms, Hi/HiHi into AboveValue,
writes no alarm where the target has no matching mode (deviation, rate of change: a review item each), and
makes every numeric priority remap a review item.
