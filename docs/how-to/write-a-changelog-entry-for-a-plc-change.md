# How do I write a changelog entry for a PLC change?

## Answer

Give `changelog-draft` the export before and after the change, and it writes a short dated changelog entry in
Markdown: what changed per POU or routine and in tags and data, every item that needs the engineer's attention
as a question, and everything that was not read or not compared. It is a draft for the engineer to edit and own:
it does not say whether the change is right, it is not a record that anyone reviewed it, and Rungstone never
writes into the changelog itself.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The two folders are fixtures written for Rungstone: a press cell
in which the door condition and a guard interlock were removed, among other edits. `--date` sets the entry's
date (the default is today).

```sh
python3 -m rungstone changelog-draft fixtures/plc/ai_change/before fixtures/plc/ai_change/after --date 2026-12-21
```

Output (exit code 1: something changed, needs attention or could not be read or compared; trimmed in the
middle, and the closing line kept):

````text
## 2026-12-21: `fixtures/plc/ai_change/before` -> `fixtures/plc/ai_change/after` (draft)

**Draft for the engineer to edit.** Rungstone wrote it from the what-changed report of this change. It says what changed in what Rungstone read and asks the report's questions; it does not say whether the change is right, and it is not a record that anyone reviewed it. Edit it, answer or remove the questions, and copy what you keep into the changelog yourself: Rungstone never writes there.

### What changed

As far as Rungstone read: some files or parts were not read or not compared (see *Could not read or compare*), and what they hold is not in this list.

- **`PRG_Press`** (`ST`): line 1-2 changed (writes `GVL.bPressDown`, `tDwell`).
- **`FB_Lamp_LD`** (`LD/FBD/IL`): not read, so not compared: `TwinCAT stores this LD/FBD/IL network implementation as a serialized object archive (XmlArchive) whose element meaning is not published; no contacts, coils, boxes or wires are read from it, so reads and writes in it are missing from this analysis. Export the POU as PLCopen XML from TwinCAT to get its graph.`; its graphical content changed but is not read (see *Could not read or compare*).
- **`LD_Infeed`** (`LD`): body `1`: `2 elements, 7 wires`; added: `contact GVL.bJogCmd`; removed: `contact GVL.bGuardInterlock`; what drives `coil GVL.bInfeedMotor.in` changed: `(GVL.bInfeedStart OR bRunning) AND NOT GVL.bStopPB AND GVL.bGuardInterlock` before, `(GVL.bInfeedStart OR bRunning OR GVL.bJogCmd) AND NOT GVL.bStopPB` now; what drives `coil bRunning.in` changed: `(GVL.bInfeedStart OR bRunning) AND NOT GVL.bStopPB AND GVL.bGuardInterlock` before, `(GVL.bInfeedStart OR bRunning OR GVL.bJogCmd) AND NOT GVL.bStopPB` now; network 1.1.1-1.1.2 as text: writes `GVL.bInfeedMotor`, `bRunning`.
- **Tags and data**: tag `bAiTestMode` added (`global:GVL`, `BOOL`); tag `bJogCmd` added (`global:GVL`, `BOOL AT %IX0.5`); data type `ST_PressRecipe` changed: `iStrokes` `INT` -> `SINT`; declarations of `DUT` `ST_PressRecipe` changed (initial values, comments or pragmas included); declarations of `GVL` `GVL` changed (initial values, comments or pragmas included).
- Outputs the changed logic writes: `GVL.bInfeedMotor` (physical output); `GVL.bPressDown` (physical output).
- `bRunning`, written by the changed logic in `LD_Infeed network 1.1.1,1.1.2`, is also read by `LD_Infeed network 1`.
- `GVL.bInfeedMotor`, written by the changed logic in `LD_Infeed network 1.1.1,1.1.2`, is read by nothing else Rungstone read.
- `GVL.bPressDown`, written by the changed logic in `PRG_Press line 1,2`, is also read by `PRG_Press line 1`, `PRG_Press line 3`.
- `tDwell`, written by the changed logic in `PRG_Press line 1,2`, is also read by `PRG_Press line 2 (.q)`.

### Questions before this entry is kept

Every item the report lists under *Needs the engineer's attention*. The list comes from names and rules and can miss a change. Answer each one in your own words, or say who will.

1. **`files not compared`**: ``These files changed, or could not be checked on both sides, and this report did not compare them: `FB_Lamp_LD.TcPOU`, `Press_HMI_Screen.xml`, `Press_Cell.project`. Review each in its own tool; see *Could not read or compare*.`` Who looks at this, and was it intended?
2. **`LD_Infeed network 1.1.1-1.1.2`**: ``This change touches `GVL.bGuardInterlock`, whose name reads like a safety signal. Is it a safety-rated signal? If so, the safety team reviews the change and the logic stays with them.`` (Q1)
3. **`LD_Infeed body 1`**: `` `GVL.bGuardInterlock` was removed from this body. Was dropping it as a condition intended, and what now stops the outputs it gated when it is not met? `` (Q4)
[... 35 lines trimmed ...]

_Drafted by Rungstone from the what-changed report (12 attention item(s), 14 review question(s)); `traced by reading, not simulated or hardware-tested`._
````

The trimmed part holds the rest of the attention questions, the report's other review questions and the full
*Could not read or compare* list. The draft is
built from the same comparison as `what-changed`, so `--report FILE` can also make it from a saved
`what-changed --json` report, and `--git REV [REV]` reads two revisions of exports kept in git. `-o FILE`
writes it to a new file only: never over an existing file or through a symbolic link, never inside an input
folder (with `--git`, inside the repository's working tree) except that folder's top-level `.rungstone/`, never
inside a `.git` folder or a bare repository, and never appended to a changelog. With file or folder inputs, a
path elsewhere in a repository is not refused: choose where the draft goes.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:changelog-draft fixtures/plc/ai_change/before fixtures/plc/ai_change/after
```

The assistant runs the what-changed report and the draft, presents the draft as written (no attention question
or unread item dropped), and saves it under `.rungstone/reports/`. Codex plugins have no slash commands: ask in
plain words, for example "Use Rungstone to draft a changelog entry for the change between ai_change/before and
ai_change/after".

## What Rungstone does not read or do here

- The entry says what changed in what Rungstone read. Files and parts it could not read or compare are listed,
  not described; here a binary project archive, an HMI screen and a native TwinCAT ladder body.
- The attention questions come from names and rules and can miss a change. Answering them, deciding what goes
  into the changelog and signing off the change stay with the engineer under the site's change procedure.
- Safety-rated logic Rungstone detects is left out and listed for the safety team; detection can miss a block. Everything in the draft is traced by reading, not
  simulated or hardware-tested. See [review-every-commit.md](../review-every-commit.md#a-changelog-draft-for-each-change)
  and [review-ai-changes.md](../review-ai-changes.md#what-it-is-not).

## Next

[How do I see whether a timer preset or setpoint changed?](see-whether-a-timer-preset-or-setpoint-changed.md)
