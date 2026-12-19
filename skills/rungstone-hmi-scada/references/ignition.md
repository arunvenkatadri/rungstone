# Ignition (Inductive Automation)

Read when the SCADA/HMI is Ignition 8.x (Perspective or Vision) or 7.9.

## Getting exports

| Want | Ask for |
|---|---|
| Tags + tag alarms | Tag Browser > select provider/folder > Export > JSON (8.x) or XML (7.9). |
| Perspective screens, project scripts, named queries | Project export: Gateway Config > Projects > More > Export (the whole project as `.zip`), or Designer File > Export. Give the `.zip` as it is, or the project folder. Tags are not in a project export: ask for the tag export as well. |
| Vision windows | Project export. Vision windows are stored as binary or serialized files; Rungstone lists them as gaps and does not read them. Ask for screenshots plus object lists. |
| Scripts | In the project export (`.py` files) and on tags (tag event scripts, in the tag export) - all text. |
| Alarm history | Alarm Journal query export (CSV) or the journal database table - see `alarm-management.md`. |

## Tags

- Tag paths: `[provider]Folder/Sub/Tag` (e.g. `[default]Fill/TankFull`). These are **Ignition tags**, not PLC tags.
- OPC tags point at the PLC through `opcServer` + `opcItemPath`:
  - Allen-Bradley Logix driver: `ns=1;s=[DeviceName]TagName`, program scope `ns=1;s=[Dev]Program:Main.Tag`.
  - Siemens drivers: the **Symbolic** driver uses symbolic paths (DB and member names); the legacy S7 drivers use
    absolute addressing (`[Dev]DB10,INT2`, `[Dev]I0.0`). Syntax depends on the driver and its version - confirm
    before import; Rungstone writes the mapping symbol as given and flags it.
  - Modbus driver: `[Dev]HR1` style addresses; zero/one-based offsets per device setting.
- `valueSource` codes in the JSON: `opc` (OPC), `memory`, `expr` (Expression), `db` (Query), `derived`,
  `reference`. Only `opc` tags, and `derived`/`reference` tags whose `sourceTagPath` leads to an OPC tag, touch
  the PLC. Memory, expression and query tags are HMI-internal - listed as `not_plc`. Any other code is a gap.
- `readOnly` / security on the tag decides whether screens can write.
- **UDTs.** Definitions sit in the `_types_` folder (`tagType` `UdtType`); instances (`UdtInstance`) name their
  definition in `typeId` and carry `parameters`. A bound property is written
  `{"bindType": "parameter", "binding": "ns=1;s=[{Device}]{Prefix}_Active"}`. Rungstone takes the members from the
  definition (and its parent definition), lets the instance's own members override them, and fills each
  `{Parameter}` from the instance, then the definition's default, then the built-ins `InstanceName`,
  `ParentInstanceName`, `RootInstanceName`, `PathToParentFolder`, `TagName` and `PathToTag`. `{{` and `}}` are
  literal braces.
  - **Nested instances.** An instance inside a definition (or inside another instance) gets its parameters from
    the instance around it: a value such as `{BaseOffset}` on the inner instance is filled from the outer one,
    level by level. A parameter of the outer instance is not visible inside the inner one unless it is passed.
  - **Offsets and formats.** `{Param+10}`, `{Param*2}` (operators `( ) ^ unary- * / % + -`) and
    `{Param|0000}` are computed as the manual describes. A result with a fraction and no format, an expression
    Rungstone cannot read, a parameter that is null, or one that is not defined is reported as a gap and the
    address is listed as not resolved: the address is never guessed.
  - **Overrides.** Properties on an instance member replace the definition's; alarms are merged by alarm name
    and property by property, and event scripts by `eventid` (the manual: complex structures "will be merged
    with inherited definitions"). An override that leaves out `enabled` keeps the definition's disabled mark.
    An alarm built this way is marked **experimental** (`status`, `reading`), and the migration lists it for
    review: no real export with alarm overrides on an instance has been present to check the merge against.
  - **Definitions** are listed apart from the tags, under `udt_definitions` (records `UdtType`, and members
    marked `udt_definition`, each with its alarms and event scripts), with their bindings unfilled. They are not
    tags on the gateway: they are not in the tag count (`summary.tags` counts live tags, `summary.udt_definitions`
    the definition records), not readers or writers in the cross-reference, not in the binding check, and the
    migration does not write them.
  - A member written with only its name and members (its type comes from the definition) is read as a folder of
    members. When the definition is not in the supplied files, its members' value source is "not stated".
  - A plain string property containing `{Param}` (no `bindType` `parameter`) is not a parameter binding; it is
    kept as written and reported, and gives no PLC address. A definition that is not in the supplied files is a gap. Several tag export
    files given together share their definitions (a definitions-only file and an instances file).
- **Nodes Rungstone cannot place.** A tag node with no name (for example a single tag node saved on its own,
  as in a gateway's resource folders) is not read and is listed as a gap: a tag's path is built from its name,
  and no name is made up. A property whose value is not of the type the export layout uses (a list where text is
  expected, for example) is not read and is named in one gap per file. No input stops the run.
- **Reference and derived tags** read (and write) the tag in `sourceTagPath`. Relative paths are resolved:
  `[.]` is the tag's own folder, `..` goes up one folder, `[~]` is the provider root.
- **Bound alarm properties** (`{"bindType": "Expression", "value": "{[.]HI SP}"}` on `setpointA`, for example)
  are kept as text under `bound`; the setpoint is not computed.
- **Enabled state.** An alarm whose `enabled` is false, or whose tag has `enabled` or `alarmEvalEnabled` false,
  is marked `disabled` with the reason; a bound or unexpected `enabled` value is marked `disabled_state` (not
  settled). An alarm `mode` the manual does not list, a tag or alarm property Rungstone does not read, and a tag
  path defined twice are reported as gaps.
- **Tag event scripts** (`eventScripts`: `eventid` such as `valueChanged`, and `script`) are read as Python text,
  with `[.]` and `[~]` paths resolved against the tag's folder.

Retargeting = rewrite `opcItemPath` (and the device name). Views and scripts that use `[default]...` paths do not
change when the Ignition tag keeps its name.

## Project export

A project export holds the project's resources, not the gateway's: no tags, devices or database connections.
Rungstone reads the `.zip` in memory (nothing is extracted or written) or the project folder. A folder or `.zip`
is read as a project only on positive evidence: a `project.json` with Ignition project keys (`title`, `parent`,
`enabled`, `inheritable`, ... and no others), or resource folders with a `resource.json` under
an Inductive Automation module folder or `ignition`. A `project.json` from another tool (an Nx workspace, for example) does not make a folder a
project. Inside a project folder, JSON tag exports (for example in a gateway-resources or Docker folder next to
the project) are read as tag exports; other files outside resource folders are listed as one gap per folder.

| File | Read as |
|---|---|
| `project.json` | title, description, parent project, enabled, inheritable |
| `resource.json` in each resource folder | scope (G gateway, C client, A all), version, restricted, overridable, the files it lists, last modification (actor, time). A listed file missing from the export is a gap. |
| `view.json` in the Perspective module folder | Perspective view: components, bindings, event scripts, navigation (as below) |
| `.py` files | Python script text (project library, and event scripts in 8.3) |
| `.sql` in a `named-query` folder | Named query: statements, `:name` parameters, `{name}` QueryString parameters (inserted into the SQL as text, reported), tables (common table expression names left out), and whether it writes the database (`INSERT`/`UPDATE`/`DELETE`/`MERGE`/DDL anywhere in the text; `EXEC`/`CALL` is "unknown"). Read by pattern, not a SQL parser. |
| named query `resource.json` attributes | **Experimental**: query type (`UpdateQuery` marks the query as writing), declared parameters and their types, database, enabled. The manual lists these settings but not their spelling in `resource.json`. A named query with no SQL file is listed with "not in the export". Parameters declared and not used, or used and not declared, are reported. |
| any other JSON resource | **Experimental**: the manual does not describe these layouts. Only tag paths (`[provider]Folder/Tag`) and string values under keys ending in `script` are picked out, each marked experimental; the file is also listed as a gap. |
| binary or serialized files (`data.bin`, Vision windows, images), and other text files | Gap, not read |

The resource folder path gives the module folder (Perspective, Vision, or the core `ignition` folder), the
resource type and the resource name, for example `views/Fill/Overview` in the Perspective module folder. Pass the tag
export in the same run so that tag paths in views and scripts resolve to PLC addresses.

## Perspective view.json

```
root.children[]: { type: "ia.display.label" | "ia.input.button" | "ia.input.numeric-entry-field" | ...,
                   meta: {name}, props: {text}, position,
                   propConfig["props.value"].binding = {type: "tag", config: {tagPath, bidirectional}}
                                                    | {type: "expression", config: {expression: "{[default]A} > 5"}}
                   events.component.onActionPerformed = {type: "script", config: {script: "..."}} | {type: "nav", ...} }
```

A **bidirectional** tag binding on an input component is a write.

Scripts elsewhere in a view are read as **experimental** (the manual describes these scripts but not their keys
in `view.json`): property change scripts (`onChange`), binding transforms of type script (`transforms[].code`),
message handlers (`scripts.messageHandlers`) and custom methods (`scripts.customMethods`), on the view and on
each component. Each is a script record with `status: experimental`, its kind and a pointer to where it sits. Button scripts usually write with
`system.tag.writeBlocking([paths], [values])` / `writeAsync`; reads use `readBlocking`.

## Alarms on tags

Modes: Equality, Not Equal, Above/Below Setpoint (AboveValue/BelowValue), Between/Outside, Out of Range,
Bad Quality, Any Change, Bit State, On Condition. Priorities: Diagnostic, Low, Medium, High, Critical (0–4 in the
journal). Useful properties: `setpointA/B`, `deadband`, `timeOnDelaySeconds`, `timeOffDelaySeconds`, `label`,
`displayPath`, `notes`, `ackMode`, shelving.

Journal export columns typically include `eventtime`, `source`, `displaypath`, `priority`, `eventtype`
(0 active, 1 clear, 2 ack), `eventflags`. Map the numeric event types as listed.

## Scripts

Jython 2.7. Read as text. Flag side effects that matter for migration and safety review: `system.db.*`
(database writes), network calls (the `net` functions of `system`), `system.util.execute` (runs programs), `system.file.write*`,
`system.opc.write*` (direct OPC writes that bypass tags).

## How each part was checked

Each part was checked against the Ignition 8.1 and 8.3 user manual (page names in the table) and tested on
files written for Rungstone from it (`fixtures/hmi/ignition_project`, `fixtures/hmi/ignition_review`). The
`ignition_review` files reproduce patterns found in public Ignition exports made by other people
(nested UDTs, split definition and instance files, Docker and Nx folders next to a project, string entries in
views); those exports were read without changes as a check, and none of them is copied. None was checked
against a running gateway.

| Part | Checked against |
|---|---|
| `valueSource` codes, `opcItemPath`, `sourceTagPath`, `readOnly`, `typeId`, `parameters`, `eventScripts` (`eventid`, `script`) | Manual: Tag Properties, User Defined Types - UDTs; authored files |
| Bound properties (`bindType` `parameter` / `Expression`), `_types_` folder, UDT instance with `parameters` | Manual: Exporting and Importing Tags (JSON example), system.tag.configure examples; authored files and the manual's own JSON example |
| Built-in parameters, `{{ }}` escapes | Manual: UDT Parameters (pre-defined parameters), Tag Properties (OPC Item Path) |
| Parameter offsets, operators and `|` formats; null and undefined parameters kept as not resolved | Manual: UDT Parameters (Parameter References: offsets and formatting, operators; a parameter that does not exist is shown as the literal text); authored files |
| Nested instances taking parameters from the enclosing instance | Manual: UDT Parameters, Nested UDTs (UDT Definitions page); authored files; nested definitions seen in public exports |
| Alarms and event scripts merged on override | Manual: Exporting and Importing Tags ("Event Scripts and Alarm configurations will be merged with inherited definitions"); merge key (`name`, `eventid`) from the export layout in the same page's example; authored files. **Experimental for alarms**: checked on an authored reproduction only. No real export with alarm overrides on an instance member was found in the public exports searched (20 projects: the reviewer's 12 and the 8 used here); merged alarms carry `status: experimental` |
| Nameless and malformed tag nodes | Single nameless tag nodes seen in public gateway resource folders; a test removes every key of every node of the authored tag files, and gives each a value of another type, and checks that the reader, the cross-reference and the binding check never stop |
| Definitions in a separate file | Manual: Exporting and Importing Tags (definitions exported from the `_types_` folder); split files seen in public exports; authored files |
| Project detection on `project.json` keys and `resource.json` folders | Manual: resource.json File, Project Export and Import; Nx and Docker folders seen in public exports; authored files |
| Instance members overriding definition members, parent definitions | Manual: User Defined Types - UDTs (Parent Data Type; Override Instance Properties: an instance inherits the definition's members and properties, may override property values, and cannot add members). Whether an export writes only the overridden properties on an instance member is not stated; the reader merges property by property, which gives the same result either way |
| Relative paths `[.]`, `..`, `[~]` | Manual: Tag Paths |
| Alarm `enabled`, tag `enabled` and `alarmEvalEnabled`, alarm `mode` names | Manual: Tag Properties (General: `enabled`, Alarms: `alarmEvalEnabled`), Alarm Properties (`enabled`, `mode`); authored files. That a disabled tag's alarms are not evaluated is read from the `enabled` description ("will not return a value"), not stated for alarms |
| What a project export contains, tags not included | Manual: Project Export and Import |
| `project.json` and `resource.json` fields | Manual: resource.json File; field spelling from the manual's 8.3 `resource.json` examples |
| `view.json` file name | Manual (8.3): version control guidance naming `view.json` and `session-props/props.json`; the reading of views is the existing reader, unchanged |
| `.py` script files | Manual (8.3): 8.1 to 8.3 Upgrade Guide, event scripts stored as `.py` files |
| Named queries stored as SQL and JSON, `:paramName`, `{QueryString}` parameters, query types | Manual: Named Queries (Named Query File Location, Parameter types Value / QueryString / Database), Named Query Workspace (Query, Scalar Query, Update Query). The file names inside the folder are not documented: any `.sql` file there is read |
| Named query `resource.json` attributes | **Experimental**: the settings are in the manual, their key names in `resource.json` are not; authored files and public exports |
| View `onChange`, script transforms, message handlers, custom methods | **Experimental**: the scripts are described in the manual (Perspective: Property Change Scripts, Transforms, Component Message Handlers, Custom Methods); their `view.json` keys are not; authored files and public exports |
| Other JSON resources (alarm pipelines, transaction groups, session properties, ...) | **Experimental**: layouts not documented; tag paths and script text picked out by pattern only |
| Vision windows, `data.bin`, images | Not documented as text: listed as gaps, not read |
