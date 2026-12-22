# How do I read a Studio 5000 L5X export without Studio 5000?

## Answer

Rungstone reads the `.L5X` file directly: `parse` summarises what the export holds, and `parse --json` gives
every routine's rung text with its comments, the tasks, and the tags with their aliases and descriptions. In
Claude Code, `/rungstone:understand` goes further and explains what the logic does, rung by rung, with a
signal table where every meaning is labelled by its source.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The file is a fixture written for Rungstone.

```sh
python3 -m rungstone parse fixtures/plc/timers_hmi/Fill_Station.L5X
```

Output (exit code 0):

````text
# Parse summary

## `fixtures/plc/timers_hmi/Fill_Station.L5X`

- Format: `rockwell-l5x`
- Target: name `Fill_Station`, type `Controller`, software revision `33.01`
- Controller: name `Fill_Station`, processor `1769-L33ER`, revision `33.11`, description `Bottle fill station - line 3`

| Item | Count |
|---|---|
| routines | `1` |
| rungs | `7` |
| st lines | `0` |
| networks | `0` |
| tags | `10` |
| data types | `0` |
| aois | `0` |
| code chars | `476` |
| declaration chars | `1792` |
| excluded safety items | `0` |

Tag data values are intentionally left out. `--json` gives the full parse.
````

The rungs and tags themselves:

```sh
python3 -m rungstone parse fixtures/plc/timers_hmi/Fill_Station.L5X --json
```

Output (exit code 0; the JSON is trimmed after the first tags):

````text
{
 "tool": "rungstone/parse_project",
 "projects": [
  {
   "file": "fixtures/plc/timers_hmi/Fill_Station.L5X",
   "format": "rockwell-l5x",
   "target": {
    "name": "Fill_Station",
    "type": "Controller",
    "software_revision": "33.01"
   },
   "controller": {
    "name": "Fill_Station",
    "processor": "1769-L33ER",
    "revision": "33.11",
    "description": "Bottle fill station - line 3"
   },
   "tasks": [
    {
     "name": "MainTask",
     "type": "CONTINUOUS",
     "priority": "10",
     "programs": [
      "MainProgram"
     ]
    }
   ],
   "routines": [
    {
     "id": "MainProgram/MainRoutine",
     "program": "MainProgram",
     "name": "MainRoutine",
     "language": "RLL",
     "kind": "routine",
     "rungs": [
      {
       "number": 0,
       "text": "XIC(Start_PB)ONS(Start_OS)XIO(Fill_Active)OTL(Fill_Active);",
       "comment": "Operator start latches the fill cycle"
      },
      {
       "number": 1,
       "text": "XIC(Fill_Active)TON(Fill_Timer,?,?);",
       "comment": "Fill for the preset time. Preset is adjustable from the HMI."
      },
      {
       "number": 2,
       "text": "XIC(Fill_Active)XIO(Fill_Timer.DN)XIO(Tank_Full)OTE(Fill_Valve);"
      },
      {
       "number": 3,
       "text": "XIC(Fill_Active)[XIC(Fill_Timer.DN) ,XIC(Tank_Full) ]OTU(Fill_Active)OTE(Cycle_Done);",
       "comment": "End of fill on time or high level"
      },
      {
       "number": 4,
       "text": "XIO(Stop_PB)OTU(Fill_Active);"
      },
      {
       "number": 5,
       "text": "XIC(Cycle_Done)CTU(Batch_Count,?,?);"
      },
      {
       "number": 6,
       "text": "XIC(HMI_Reset_Count)RES(Batch_Count);"
      }
     ],
     "main": true
    }
   ],
   "tags": [
    {
     "name": "Start_PB",
     "scope": "controller",
     "tag_type": "Alias",
     "alias_for": "Local:1:I.Data.0",
     "external_access": "Read/Write",
     "description": "Start pushbutton",
     "source": "l5x"
    },
    {
     "name": "Stop_PB",
     "scope": "controller",
     "tag_type": "Alias",
     "alias_for": "Local:1:I.Data.1",
     "external_access": "Read/Write",
     "description": "Stop pushbutton, wired normally closed",
     "source": "l5x"
    },
[... 139 lines trimmed ...]
````

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:understand fixtures/plc/timers_hmi/Fill_Station.L5X
```

The assistant gives a summary, the machine sequence by rung, a signal table (each meaning labelled confirmed,
from a comment, from the I/O map, inferred or unknown) and open questions for the plant. Codex plugins have no
slash commands: ask in plain words, for example "Use Rungstone to explain what Fill_Station.L5X does". The
command line gives no explanations: those come from the assistant.

## What Rungstone does not read or do here

- `.ACD` project files are binary and cannot be read: save the project as `.L5X` in the vendor software first.
  `.L5K` exports are read too (FBD, SFC and add-on instruction definitions only from `.L5X`); see
  [STL source and L5K](../../README.md#stl-source-and-l5k).
- `parse` leaves tag data values out, as the output says (timer presets held in tag data show as `?` in rung
  text). `diff`, `review` and `what-changed` compare them; see
  [Tag data in diff, review and what-changed](../no-ai-mode.md#tag-data-in-diff-review-and-what-changed).
- Safety-rated logic (GuardLogix safety programs, safety tags and instructions) is excluded and listed by name.
- It never connects to the controller, so nothing here says what is running in the PLC. Graphical routines are
  read as graphs; drawings are redrawings by Rungstone, not the editor's view. See the README's
  [Limits](../../README.md#limits).

## Next

[How do I find what writes a tag across PLC and HMI?](find-what-writes-a-tag-across-plc-and-hmi.md)
