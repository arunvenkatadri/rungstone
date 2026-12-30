# How do I read a TIA Portal export without TIA Portal?

## Answer

Rungstone reads SimaticML `.xml` block exports, `.scl` source and STEP 7 Classic `.awl` source as files:
`parse` summarises each block, and `parse --json` gives the block interface and each network as logic with
every operand read or written. LAD and FBD networks are read as graphs; SCL, STL and GRAPH inside SimaticML
are experimental.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The file is a fixture written for Rungstone: a LAD function block.

```sh
python3 -m rungstone parse fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml
```

Output (exit code 0):

````text
# Parse summary

## `fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml`

- Format: `siemens-simaticml`
- Target: tia version `V18`

| Item | Count |
|---|---|
| routines | `1` |
| rungs | `0` |
| st lines | `0` |
| networks | `2` |
| tags | `0` |
| data types | `0` |
| aois | `0` |
| code chars | `334` |
| declaration chars | `354` |
| excluded safety items | `0` |

Tag data values are intentionally left out. `--json` gives the full parse.
````

The interface and the networks:

```sh
python3 -m rungstone parse fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml --json
```

Output (exit code 0; the JSON is trimmed after the first network's references):

````text
{
 "tool": "rungstone/parse_project",
 "projects": [
  {
   "file": "fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml",
   "format": "siemens-simaticml",
   "target": {
    "tia_version": "V18"
   },
   "routines": [
    {
     "id": "FB_Conveyor",
     "name": "FB_Conveyor",
     "kind": "FB",
     "number": "10",
     "language": "LAD",
     "interface": [
      {
       "section": "Input",
       "members": [
        {
         "name": "Start",
         "data_type": "Bool"
        },
        {
         "name": "Stop",
         "data_type": "Bool"
        },
        {
         "name": "Jam",
         "data_type": "Bool"
        }
       ]
      },
      {
       "section": "Output",
       "members": [
        {
         "name": "Motor",
         "data_type": "Bool"
        },
        {
         "name": "JamAlarm",
         "data_type": "Bool"
        }
       ]
      },
      {
       "section": "Static",
       "members": [
        {
         "name": "JamTimer",
         "data_type": "TON_TIME"
        }
       ]
      }
     ],
     "networks": [
      {
       "number": 1,
       "language": "LAD",
       "title": "Motor",
       "comment": "Run with seal-in, stop and jam interlock",
       "text": "(* order: data flow (the export does not store an execution order) *)\n#Motor := (#Start OR #Motor) AND NOT #Stop AND NOT #JamAlarm",
       "refs": [
        {
         "tag": "#Start",
         "access": "read",
         "instr": "contact"
        },
        {
         "tag": "#Motor",
         "access": "read",
         "instr": "contact"
        },
        {
         "tag": "#Stop",
         "access": "read",
         "instr": "contact (negated)"
        },
        {
         "tag": "#JamAlarm",
         "access": "read",
         "instr": "contact (negated)"
        },
        {
         "tag": "#Motor",
         "access": "write",
         "instr": "coil"
[... 391 lines trimmed ...]
````

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:understand fixtures/plc/graphical/siemens/FB_Conveyor_LAD_v1.xml
```

The assistant explains what the block does and can draw the networks (redrawings, not the editor's view).
Codex plugins have no slash commands: ask in plain words, for example "Use Rungstone to explain
FB_Conveyor_LAD_v1.xml".

## What Rungstone does not read or do here

- A TIA Portal project (`.ap*`) is binary and cannot be read: export the blocks as SimaticML or generate SCL
  source first.
- SimaticML SCL, STL and GRAPH are experimental; GRAPH alarm settings are not read. STL indirect addressing is
  listed as a warning and not followed, and STL source blocks with `KNOW_HOW_PROTECT` are not read.
- The start values of data blocks in a SimaticML export are compared by `diff`, `review` and `what-changed`, and left out
  of `parse` output. A LAD or FBD export holds no positions,
  and the order of a network is taken from its data flow, as the output says.
- Fail-safe (F-) blocks are excluded and listed by name. See [Supported formats](../../README.md#supported-formats),
  [STL source and L5K](../../README.md#stl-source-and-l5k) and the README's [Limits](../../README.md#limits).

## Next

[How do I find what writes a tag across PLC and HMI?](find-what-writes-a-tag-across-plc-and-hmi.md)
