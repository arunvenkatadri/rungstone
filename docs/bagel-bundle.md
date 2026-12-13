# Rungstone bundle for Bagel, format v1

A Rungstone bundle is a folder of CSV tables plus a `manifest.json` that indexes them. It carries what
Rungstone already knows about one project (signal meanings, where the PLC logic reads and writes each
signal, historian samples around the times of interest, alarms, and trips) so that Bagel can load each
table as a topic and answer questions with SQL instead of re-reading the PLC project.

The layout follows the Gantry evidence bundle that Bagel already reads (`bagel_mcp/source/gantry/evidence.py`):
same `tables` map, same column type names, same rule that the manifest is the bundle's word on its own
contents. Only the magic string and the header fields differ.

`skills/rungstone-ops/scripts/bagel_bundle.py` writes it. The writer only reads files: the PLC project
files, `.rungstone/project.json` and `tagmap.json`, and historian and alarm CSV files. It never opens a
connection to a controller, an OPC server, a historian server or any other device or network service.

The bundle reports what the files say. A trip's precursors are changes that came first in time, which is
evidence and not proof of cause, and the PLC project may not match what the controller was running.

## Folder

```
<bundle>/
  manifest.json
  tags.csv
  logic_citations.csv
  historian.csv
  alarms.csv
  trips.csv
```

All five tables are always present. A table with nothing to report has its header row and no data rows.
Files are UTF-8 without a byte-order mark, comma separated, with `\n` line ends and RFC 4180 quoting.

## manifest.json

```json
{
  "magic": "rungstone-bundle",
  "format_version": 1,
  "rungstone_version": "0.1.10",
  "generator": "rungstone/bagel_bundle",
  "created_at": "2026-12-12T10:00:00+00:00",
  "project": {"name": "Pump Station", "target": null},
  "sources": [
    {"role": "plc", "path": "Pump_Station.L5X", "sha256": "...", "recorded_sha256": "...", "changed_since_recorded": false}
  ],
  "time_note": "times are as written in the file (no time zone in the data; confirm site local time vs UTC)",
  "windows": [{"window": 1, "start": "2025-06-12T02:27:44", "end": "2025-06-12T02:30:14", "reasons": ["trip 1"]}],
  "trip_search": {"signal": "P101_Run", "direction": "falling", "level": null,
                  "lookback_s": 120.0, "baseline_s": 300.0, "post_s": 30.0},
  "notes": ["..."],
  "tables": {
    "tags": {"file": "tags.csv", "rows": 16, "columns": {"name": "string", "...": "..."}}
  }
}
```

| Key | Type | Meaning |
|---|---|---|
| `magic` | string | Always `rungstone-bundle`. A reader rejects a folder without it. |
| `format_version` | int | `1` for this document. A reader rejects versions it does not know. |
| `rungstone_version` | string or null | Rungstone release that wrote the bundle; null when the writer runs outside the plugin (a standalone skill package). |
| `generator` | string | `rungstone/bagel_bundle`. |
| `created_at` | string | ISO 8601 with UTC offset, when the bundle was written. |
| `project` | object | `name` and `target` from `.rungstone/project.json`; without a project file, name is the first PLC (or historian) file name without its extension. |
| `sources` | list | Every input file: `role` (`project`, `tagmap`, `plc`, `historian`, `alarms`), `path` (relative to the project folder, or the file name for files outside it), `sha256` of the bytes read now. For files listed in `project.json`, `recorded_sha256` is the hash recorded there and `changed_since_recorded` says whether they differ. |
| `time_note` | string | How historian and alarm times were read: as written in the file (no zone), or converted to UTC. |
| `windows` | list | The historian time windows, merged where they overlap: `window` (1-based id), `start`, `end`, `reasons` (`trip N`, `requested`). |
| `trip_search` | object or null | The trip search that produced `trips.csv`, or null when none was run. |
| `notes` | list of strings | Caveats a reader should show next to any answer. |
| `tables` | object | One entry per table: `file`, `rows` (data rows, header excluded) and `columns` (column name to type, in file order). |

Column types are the Gantry set: `string`, `int`, `float`, `bool`, `timestamp`, `json`. Booleans are written
`true` and `false`. An empty cell in an `int`, `float` or `bool` column is null; an empty cell in a `string`
column is the empty string. `timestamp` cells are ISO 8601 strings, with fractional seconds only when the
source had them, and in the zone `time_note` describes. `json` cells hold a JSON array or object as text.

## Tables

### tags

One row per signal: every tag in the PLC project, every entry in `tagmap.json`, and every historian column,
merged by name (case-insensitive).

| Column | Type | Content |
|---|---|---|
| `name` | string | Tag name as written in the PLC project, else as in the tag map, else as in the historian. |
| `meaning` | string | Tag map meaning when there is one, else the PLC description or I/O comment. |
| `meaning_basis` | string | `confirmed`, `comment`, `io_map`, `inferred` or `unknown` (the tag map's vocabulary). |
| `units` | string | Engineering units from the tag map's optional `units` field; empty when unknown. |
| `data_type` | string | PLC data type (`BOOL`, `REAL`, `TIMER`...), else the tag map's `data_type`; empty when unknown (often for aliases). |
| `scope` | string | `controller`, the program name, or empty. |
| `alias_for` | string | Alias target address, when the tag is an alias. |
| `source_file` | string | File that defines the tag: the PLC file, else `tagmap.json`, else the historian file. |
| `safety` | bool | The signal belongs to safety logic (by tag map, PLC safety flag or name). Rungstone never traces safety logic. |
| `in_historian` | bool | The historian file has a column (or tag) with this name. |

### logic_citations

One row per read or write of a tag in the PLC logic, from the same index `logic_trace.py` uses.

| Column | Type | Content |
|---|---|---|
| `tag` | string | The tag read or written (its base tag; see `member`). |
| `member` | string | Member or bit, such as `DN` or `0`, when the operand is `Tag.DN`; else empty. |
| `program` | string | Program, or empty for code outside programs. |
| `routine` | string | Routine, POU or block. |
| `kind` | string | `rung`, `line` or `network`. |
| `number` | int | Rung, line or network number as the source numbers it. |
| `role` | string | `read`, `write`, or `unknown` when the instruction could do either. `logic_trace.py` treats `unknown` as a writer. |
| `instruction` | string | Instruction that uses the operand (`XIC`, `OTE`, `MOV`...); empty for structured text. |
| `operand` | string | Operand as written. |
| `source_file` | string | PLC file name. |
| `logic` | string | The rung or line text. |

### historian

Samples inside the manifest's windows, one row per tag per timestamp, unchanged from the file (no
downsampling). Missing values in the file (empty, `NaN`, `Bad`...) are left out.

| Column | Type | Content |
|---|---|---|
| `window` | int | Window id from the manifest. |
| `ts` | timestamp | Sample time. |
| `tag` | string | Historian tag name. |
| `value` | float | Numeric value (booleans as 0 and 1); null when the value is text. |
| `value_text` | string | The text of a non-numeric value (a state name); empty for numeric samples. |
| `quality` | string | Quality code when the file has one; else empty. |

### alarms

Rows of the alarm or event log. When the manifest has windows, only rows inside a window are kept and
`window` names it; otherwise every row is kept and `window` is null.

| Column | Type | Content |
|---|---|---|
| `window` | int | Window id, or null. |
| `ts` | timestamp | Event time. |
| `source` | string | Source tag or alarm name. |
| `message` | string | Alarm or event text. |
| `priority` | string | Priority or severity as written. |
| `state` | string | State or transition as written (`ACT`, `ACK`, `RTN`...). |

### trips

One row per trip that `historian.py trip` finds on `trip_search.signal`.

| Column | Type | Content |
|---|---|---|
| `trip` | int | Trip number, 1-based, in time order (at most `--max-trips`, default 20). |
| `signal` | string | The signal searched. |
| `direction` | string | `falling` or `rising`. |
| `ts` | timestamp | Time of the trip sample. |
| `window` | int | Window id that covers the trip. |
| `nearest_precursor_tag` | string | Last discrete change or limit crossing before the trip. |
| `nearest_precursor_dt_s` | float | Its time relative to the trip, in seconds (negative = before). |
| `nearest_precursor_detail` | string | What changed, such as `1 -> 0`. |
| `earliest_change_tag` | string | First discrete change in the lookback. |
| `earliest_change_dt_s` | float | Its time relative to the trip. |
| `earliest_analog_tag` | string | First analog signal to leave its normal band. |
| `earliest_analog_dt_s` | float | Its time relative to the trip. |
| `simultaneous` | json | Changes within one sample of the trip; their order cannot be resolved. |
| `before` | json | Every change before the trip, oldest first. |
| `after` | json | Responses after the trip. |
| `alarms_in_window` | int | Alarm rows from the trip's lookback to its post window. |

## Reader rules

A reader (Bagel's Rungstone source) should:

- reject a folder whose `manifest.json` lacks `"magic": "rungstone-bundle"` or has a `format_version`
  other than 1;
- load each table with the declared column types, and reject a table whose header differs from its
  `columns`, whose row count differs from `rows`, or whose `file` points outside the bundle;
- show `notes` and `time_note` with any answer drawn from the bundle.

## Changes to the format

A change that a v1 reader would misread (a renamed or retyped column, a removed table) raises
`format_version`. Adding a table, a manifest key, or a column at the end of a table keeps version 1;
readers ignore what they do not know.
