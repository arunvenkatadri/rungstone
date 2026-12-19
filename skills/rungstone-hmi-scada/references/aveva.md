# AVEVA InTouch and System Platform

> **No scripts here.** Where this page names a script (`dependency_map`, `migrate_tags`, `parse_hmi`, `verify_bindings`), it describes a Rungstone script that is not part of these skills. Do that step by reading the files yourself, as the skill's workflow says, and never say the tool ran.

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
  other keyword is a gap: list it and say its records were not read. An attribute name that AVEVA does not
  document for that keyword (pages 315615-315632) is also a gap: its values are not read. AVEVA's own
  spellings `InitialDis`, `DConversion` and `LoLoAlarmInhibititor` are read as the attributes they name.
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
  `ROCTimeBase`); `AlarmValueDeadband`; `AlarmComment` is the alarm text (an empty `AlarmComment` leaves the
  message empty: the tag's `Comment` is not used in its place). Lo and LoLo alarm when the value is **below**
  the limit, Hi and HiHi when it is above (Configure value alarms, 321253). An empty priority or limit takes
  AVEVA's documented default (priority 1, limit 0) and the alarm says so in `defaults_applied`. A tag's
  `...AlarmDisable` = 1 disables that limit; the alarm is kept, marked `disabled`. A value that is not one AVEVA
  documents (an `AlarmState` of `Bogus`, a disable flag of `2`) is a gap: an unknown state drops that alarm
  with the reason, an unknown disable flag marks the alarm possibly disabled (`disabled_state`). An alarm group row has its own `...AlarmDisable` flags; AVEVA lists them but does not
  say how they apply to the tags in the group, so a group flag on a tag's alarm is **experimental**: report
  that the group's flag is set, not that the alarm is disabled.
- **Priorities** run 1 to 999 with **1 the most severe**. AVEVA's documentation shows four ranges only as an
  example (1-249, 250-499, 500-749, 750-999); a site's own ranges come from its alarm philosophy. Any mapping
  to another platform's priority names is a review item.

AVEVA's own attribute lists disagree in small places (the `:IOInt` table lists `AlarmComment` twice; the
`:IODisc` example row writes `InitialDis` and `DConversion` where the table says `InitialDisc` and
`Conversion`). Read whatever names the file's keyword row uses.

A tag, access name or alarm group defined twice is a gap; both records are kept and each alarm is mapped to its
own row. A value starting with `;` after a record is kept as written and reported: AVEVA documents `;` comment
lines, not comments after a record.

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
- **I/O.** `<attribute>.InputSource` (read) and `<attribute>.OutputDest` (write; AVEVA's pages also write it
  `<attribute>.Output.Dest`, which is read the same way) hold
  `DIObject.ScanGroup.Item`: the device integration object, its scan group, then the PLC item. Both set to the
  same item = read/write. `---Auto---` or a reference starting `<IODevice>` is I/O auto assignment: the DI
  object and scan group are assigned in the IDE and are not in the file, so the PLC address is a gap. A
  two-part `Object.Attribute` value is a reference to another Galaxy object, not to a PLC. An attribute with
  an input and no output column is read-only in the file; its output may be locked in the template, so the
  tag says a PLC write, if any, is not known.
- **Limit alarms**: `<attribute>.LimitAlarmed` (the whole feature), `<attribute>.HiHi|Hi|Lo|LoLo.Alarmed`,
  `.Limit`, `.Priority`, `.DescAttrName` (the message, or `me.<attribute>` naming a string attribute that holds
  it), `<attribute>.LimitAlarm.ValueDeadband` and `.LimitAlarm.TimeDeadband`. **State alarms**:
  `<attribute>.Alarmed`, `.ActiveAlarmState` (the alarming state), `.AlarmSourceAttr` (an attribute that reads
  the PLC's own alarm bit), `.BooleanAlarm.TimeDeadband`, `.Priority`, `.DescAttrName`, `.Category`. Priority 1 to
  999, 1 most urgent. An alarm whose `Alarmed` or `LimitAlarmed` is false is kept and marked `disabled`; with
  no `Alarmed` column, or (for a limit alarm) no `LimitAlarmed` column, its enabled state is not in the file: a
  value locked in the template is left out of the dump, so the column's absence says nothing about the value. With no alarm message set, AVEVA's pages differ on
  what is shown (the object's `ShortDesc` on one page, the attribute description on another); the output says so.
- An `AlarmSourceAttr` of `me.<attribute>` takes the PLC address of that attribute's input; a value whose first
  part is a DI object used by I/O references in the same file is read as `DIObject.ScanGroup.Item`; anything
  else is a gap (the alarm's PLC source is not known).
- Every column Rungstone does not read is named in a gap, per template.
- **Object scripts** (QuickScript .NET): `<script>.ExecuteText` (and `StartupText`, `OnScanText`,
  `OffScanText`, `ShutdownText`, `DeclarationsText`), `<script>.Expression`, `<script>.TriggerType`,
  `<script>.TriggerPeriod`. Line
  breaks are written as `\n` (a literal backslash-n as `\\n`). In the script, `;` ends a statement, `=`
  assigns and `==` compares, a line starting with `'` and anything inside `{ }` is a comment. `Me` is the
  owning object; `MyContainer` and `MyArea` are the instance's Container and Area columns when the row gives
  them; `MyPlatform`, `MyEngine` and `MyHost` resolve at run time: report them as written. `IF ... THEN`,
  `ELSEIF ... THEN` and `ELSE` before a statement are passed over to find its assignment. Script library
  code is not exported. Reads and writes are found by pattern, not by a full QuickScript parser: a write made
  through a method call or on the line of a `WHILE` or `FOR` header is not found, so the writes list is a lower
  bound. Check any script that matters by reading it.
- Columns whose cells hold XML (`<UDAInfo>`, `<ExtensionInfo>`, `<CmdData>`) have no public layout: list
  them as not read.

**Tracing to the PLC.** A script that writes `Obj.Attr` reaches the PLC only through that attribute's
`OutputDest`; a script that reads `Obj.Attr` sees the PLC value through its `InputSource`. A Galaxy object
writing an item that the PLC logic also writes is a competing writer, exactly as for an HMI button.

## How each part was checked

Every part was checked against AVEVA's own documentation (InTouch HMI and System Platform pages on AVEVA's
documentation site, page numbers in brackets) and tested only on files written for Rungstone from it. None was
checked against a real InTouch application or Galaxy, and no real export was found in public.

| Part | Checked against |
|---|---|
| DBDump keywords, keyword rows, record name in the keyword column, `:mode`, defaults, `:RESET`, `;` comment lines, continuation, blank strings | AVEVA documentation [315603, 315605-315607, 315617, 315633, 315634, figures 316004 315973 315987 316005]; authored files |
| Attribute names per keyword, unknown names reported | AVEVA documentation [315615, 315616, 315619-315632]; authored files |
| Access names, item names, `ItemUseTagname`, `ReadOnly`, tag types, accepted values and defaults | AVEVA documentation [315615, 315618]; authored files |
| Alarm states, limits, Lo/LoLo below and Hi/HiHi above, priorities (1 most severe), deviation, rate of change, deadband, tag-level disables | AVEVA documentation [315618, 319323, 319331, 321253, 319341, 321256]; authored files |
| Alarm group disable flags applied to a tag's alarms | **Experimental**: the flags are documented [315616], how they apply to the tags in the group is not; migration writes such alarms disabled or not at all |
| A value starting with `;` after a record | Not documented: kept as written and reported |
| Galaxy dump layout: comments, `:TEMPLATE=`, `:Tagname` header, one column per attribute, Object Wizard columns, `\n` in scripts, quoting | AVEVA documentation [248985, 248987, 248989, figure 249466, 661621]; authored files |
| I/O references `.InputSource`, `.OutputDest` and `.Output.Dest`, `DIObject.ScanGroup.Item`, auto assignment | AVEVA documentation [248608, 248612, 248623, 248991]; authored files |
| Alarm and script column names (`.LimitAlarmed`, `.Limit`, `.Priority`, `.Alarmed`, `.DescAttrName`, `.ActiveAlarmState`, `.AlarmSourceAttr`, `.Category`, `LimitAlarm.ValueDeadband`, `LimitAlarm.TimeDeadband`, `BooleanAlarm.TimeDeadband`, `.ExecuteText` ...) | AVEVA attribute documentation [266783, 264919, 267698, Object Scripts tab]; that the dump's headers use these names follows from "one column per attribute", but no public page shows a full header with them |
| Galaxy Lo/LoLo below the limit | AVEVA [266783]: the limit rows say the value "must exceed" the limit, the deadband row says Lo and LoLo clear when the value increases above the limit; read as below, the same as InTouch [321253] |
| `AlarmSourceAttr` read as a PLC address through a DI object named elsewhere in the file | Inferred from the file, said in `alarm_source_basis`; otherwise a gap |
| General columns (`Area`, `Container`, `ShortDesc`, `IODevice` ...) as header names | AVEVA [248987] says general columns such as these come first; the exact header spellings are not shown |
| QuickScript: `;` ends a statement, `'` line comments, `{ }` comments, `=` assigns and `==` compares, `IF ... THEN ... ELSEIF ... ELSE ... ENDIF`, `Me` and relative references | AVEVA documentation [247043, 247154, 247147, 247148, 248888]; read by pattern, not a full parser (writes list is a lower bound); authored files |
| Migration of alarms: direction, disabled alarms, deviation and rate of change, setpoint 0 | Ignition 8.1 Tag Alarm Properties (`mode`, `enabled`); the WinCC and FactoryTalk drafts are Rungstone's own simplified CSV layouts. Disabled or possibly disabled alarms are written disabled (Ignition) or not written (CSV drafts), each with a review item; deviation and rate of change are never written; priority ranges are AVEVA's example [319323] and every remap is a review item |
| Migration of InTouch tag types | AVEVA [316419, 316354, 316355, 316356]: Discrete to Boolean, Integer (32 bit) to a 32-bit integer, Real (32 bit) to a 32-bit float, Message to a string; Indirect, Group Var, Hist Trend and Tag ID tags are not mapped (a review item) |
| Migration of values the file does not state | Rungstone's rule, not a vendor format: a limit taken from AVEVA's default [315618], or an alarm whose condition or state the file does not give, is not written (high review item); a priority that is empty, defaulted or not recognised, a missing alarm text, an unknown data type or access, and a missing WinCC acquisition cycle are written with a review item naming the value used and where it comes from; the access then is read-only. Items that repeat per tag or per alarm (access, type, priority remaps, alarm texts, deadbands) are one item per file naming each tag or alarm |
| File encoding | Not documented by AVEVA: a byte order mark decides; UTF-16 without one only when the bytes show its pattern (zero bytes, or UTF-16 line breaks); then UTF-8, then cp1252. Anything else than UTF-8 or a byte order mark is a guess, reported as a gap here and as a warning by every reader that uses the shared decoder |
| `<UDAInfo>`, `<ExtensionInfo>`, `<CmdData>` cells | Not documented: not read, listed as gaps |

## Scripts in Rungstone

`parse_hmi` detects both formats by content and returns them as the same tag, alarm and script records
the other platforms use, plus the access names, alarm groups and Galaxy objects, and a `gaps` list of
everything it did not read. `verify_bindings` and `dependency_map` (as HMI/SCADA inputs) take the CSV files directly.
`migrate_tags`, for every target (Ignition JSON, WinCC CSV, FactoryTalk CSV): Lo/LoLo limits alarm below
the limit and Hi/HiHi above it (Ignition BelowValue/AboveValue; a note or condition text in the CSV drafts);
deviation and rate-of-change alarms are not written (a review item each); a setpoint of 0 is written as 0; a
disabled alarm, or one whose enabled state the file does not settle, is written with `enabled` false in
Ignition and left out of the CSV drafts (which have no enabled column), with a review item each; every numeric
priority remap is a review item. An alarm never comes out more enabled, or with a different limit, than it
went in. A value the file does not state is never written as if it were stated: a limit the file leaves empty
(AVEVA's default 0 would apply in InTouch) and a state alarm whose alarm state is not in the file are not
written, with a high review item each; a priority that is empty (AVEVA's default 1), missing (Galaxy) or not
recognised is written at the level shown in a high review item that names the assumed value and where it comes
from; a missing alarm text, data type or access is handled the same way (access not stated: read-only). InTouch
tag types are mapped from AVEVA's documented types (Discrete, Integer 32 bit, Real 32 bit, Message). A Galaxy
limit alarm whose `LimitAlarmed` is not in the dump is treated like one with no `Alarmed`: written disabled in
Ignition, left out of the CSV drafts, with a review item each. A WinCC discrete alarm (trigger tag and trigger
bit) is written as a bit alarm (Ignition `Bit` mode with `bitPosition`).
Each alarm is written on the tag it names, never on another tag that reads the same PLC address (an InTouch and
a Galaxy dump of one plant share addresses). Only when the named tag is not in the files is the address used, and
only when exactly one tag reads it: that match is an inference, with a high review item. When several tags read
the address the alarm is put on none of them, with a high review item.
