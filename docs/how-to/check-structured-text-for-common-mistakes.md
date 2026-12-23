# How do I check structured text for common mistakes?

## Answer

`check` reads the code and lists likely bugs and risky patterns, each with where it is, why it matters and a
suggested fix: assignments overwritten later in the same scan, latches never cleared, variables read but never
written, timers called conditionally, unguarded division and more. Findings are things to check, not proof of a
bug; nothing is run.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The folder is a TwinCAT 3 project written for Rungstone; `check`
takes `.st`, `.scl`, `.TcPOU`, PLCopen XML and `.L5X` files or folders the same way.

```sh
python3 -m rungstone check fixtures/plc/twincat_patterns/v2
```

Output (exit code 1: there is a finding at or above `--fail-on`, which is `high` by default):

````text
# Static analysis: `v2`

> Static analysis of the files supplied. Findings are things to check, not proof of a bug; nothing was run.

**Not assessed (safety logic, excluded):** `CellSafety\\CellSafety.splcProj` (escaped), `CellSafety/CellSafety.splcProj`

1 high, 1 medium, 2 low.

| # | Severity | Finding | Where | Detail | Fix |
|---|---|---|---|---|---|
| 1 | high | Assignment overwritten later in the same scan | `FB_Comm.M_Close line 6` | `M_Close is assigned on line 5 and again on line 6.` | `Combine them into one assignment, or make one conditional.` |
| 2 | medium | Set to TRUE and never cleared | `FB_Comm.M_Send line 5` | `bLatch is only ever assigned TRUE.` | `Add the reset condition, e.g. on a reset button with the cause gone.` |
| 3 | low | Read but never written by the code supplied | `MAIN line 4` | `rRaw` | `Confirm who writes it.` |
| 4 | low | Local variable never used | `FB_Comm.M_Send` | `i : INT` | `Remove it, or use it where intended.` |

## Why these matter

- **Local variable never used.** Clutter that hides intent.
- **Assignment overwritten later in the same scan.** Both assignments run every scan and nothing reads the variable in between, so the first one has no effect.
- **Set to TRUE and never cleared.** Every assignment sets it TRUE, so once set it stays set until a restart or download (a fault that can never be reset).
- **Read but never written by the code supplied.** Normally set from the HMI, SCADA or comms; if not, it never changes.

## Limits

- Static analysis of the files supplied: values written by the HMI, SCADA, comms or other controllers are invisible, and indirect addressing or pointers can hide readers and writers.
- Findings are things to check, not proof of a bug. Nothing was run.
````

`--fail-on medium`, `low` or `none` sets which findings make the exit code 1, so the same command can gate a CI
job.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:check fixtures/plc/twincat_patterns/v2
```

The assistant runs the same check and reads the code around each high and medium finding. Codex plugins have
no slash commands: ask in plain words, for example "Use Rungstone to check the ST in twincat_patterns/v2".

## What Rungstone does not read or do here

- It sees only the files given: values written by the HMI, SCADA, comms or other controllers are invisible.
- No findings does not mean there are no bugs. In the review on public projects, most findings of one rule
  (`overwritten_assignment`) were false or came from misread formats before those were fixed; its current
  findings have been sampled only in part (the L5K ones not at all), and the other rules' findings have not
  been sampled (apart from 4diac files). Treat each finding as a question. See the
  README's [Limits](../../README.md#limits).
- Bodies Rungstone's Structured Text reader cannot read, Instruction List and textual SFC are listed as not
  read, never checked as something else; `check` does not run on STL. Safety logic is excluded (here, the
  TwinSAFE project, as the output says).

## Next

[How do I review a change an AI assistant made to PLC code?](review-a-change-an-ai-assistant-made.md)
