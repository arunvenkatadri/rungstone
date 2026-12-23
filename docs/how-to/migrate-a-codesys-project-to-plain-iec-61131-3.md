# How do I migrate a CODESYS project to plain IEC 61131-3?

## Answer

Export the project as PLCopen XML, and `migrate` writes a draft of it as plain IEC 61131-3 into a new folder:
Structured Text and PLCopen XML for OpenPLC and Beremiz, IEC 61499 types for Eclipse 4diac for blocks that call
no timer, edge or other block (none in this example), a mapping of every global, a portability report with a question wherever a decision or manual
work is needed, and a test harness that holds original and migrated blocks to the same tests. It is a draft for
an engineer to review; harness results are simulated, not hardware-tested.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The export is a fixture written for Rungstone. The output folder
must be new (or empty); the source is never changed.

```sh
python3 -m rungstone migrate fixtures/plc/codesys_palletizer/Palletizer_PLCopen.xml --out .rungstone/examples/migrated
```

Output (exit code 0):

````text
# CODESYS migration draft

Output folder: `.rungstone/examples/migrated`. Full report: `.rungstone/examples/migrated/PORTABILITY.md`.

This is a draft for an engineer to review. Harness results are simulated, not hardware-tested.

| Result | Count |
|---|---|
| translated | `10` |
| check | `13` |
| manual | `7` |
| not migrated | `1` |

- TODO markers left for an engineer: `16`
- OpenPLC check errors: `0`

| POU | Kind | Result |
|---|---|---|
| `FB_Conveyor` | `functionBlock` | `translated` |
| `FB_CycleLogger` | `functionBlock` | `manual work: interface only, body kept as a comment` |
| `FB_LayerCounter` | `functionBlock` | `translated` |
| `FB_PickAxis` | `functionBlock` | `manual work: interface only, body kept as a comment` |
| `FB_Station` | `functionBlock` | `abstract base: folded into the blocks that extend it` |
| `PLC_PRG` | `program` | `needs manual work: 4 TODO markers, the rest translated` |
| `PRG_Lamps` | `program` | `needs manual work: 1 TODO marker, the rest translated` |
| `PRG_SafetyMonitor` | `program` | `not migrated (safety)` |

| Harness block | Status | Compare |
|---|---|---|
| `FB_Conveyor` | `generated` | `{"match": 0, "differs": 0, "not run": 3}` |
| `FB_CycleLogger` | `skipped` | `null` |
| `FB_LayerCounter` | `generated` | `{"match": 3, "differs": 0, "not run": 0}` |
| `FB_PickAxis` | `skipped` | `null` |
````

The full report is `PORTABILITY.md` in the output folder. Exit code 1 would mean a harness comparison differs
or the OpenPLC check found errors in the output, or some of the input was not read.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:migrate fixtures/plc/codesys_palletizer/Palletizer_PLCopen.xml into migrated/Palletizer
```

The assistant walks through the portability report's questions with you. Codex plugins have no slash commands:
ask in plain words, for example "Use Rungstone to migrate Palletizer_PLCopen.xml to plain IEC 61131-3 in
migrated/Palletizer".

## What Rungstone does not read or do here

- A binary `.project` file cannot be read: export PLCopen XML from the project first.
- Safety logic is not migrated (here `PRG_SafetyMonitor`). Blocks it cannot translate keep their interface
  with the body as a comment, and TODO markers mark what is left to the engineer.
- "not run" in the harness means those scenarios did not run in the simulator (`PORTABILITY.md` says why);
  nothing was run on a controller. The 4diac types have not been opened in 4diac or run on its
  runtime. See
  [What is left to the engineer](../../skills/rungstone-plc/references/codesys-migration.md#3-what-is-left-to-the-engineer)
  and the README's [Limits](../../README.md#limits).

## Next

[How do I write unit tests for a CODESYS or TwinCAT function block?](write-unit-tests-for-a-function-block.md)
