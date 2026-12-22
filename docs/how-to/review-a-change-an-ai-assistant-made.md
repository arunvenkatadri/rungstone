# How do I review a change an AI assistant made to PLC code?

## Answer

Export the project before and after the change (whoever made it), and `what-changed` writes one report for a
person to review: what needs the engineer's attention first (interlocks, permissives, stops, guards,
safety-related items), everything that could not be read or compared, the changes themselves, what they can
reach, and the review questions. It describes the change and never says it is right: the engineer decides.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The two folders are fixtures written for Rungstone: a press cell
in which the door condition and a guard interlock were removed, among other edits.

```sh
python3 -m rungstone what-changed fixtures/plc/ai_change/before fixtures/plc/ai_change/after
```

Output (exit code 1: something changed, needs attention or could not be read; 0 would mean no differences in
what Rungstone reads and compares; trimmed after the first part of *Could not
read or compare*, and the closing section kept):

````text
# What changed: fixtures/plc/ai_change/before -> fixtures/plc/ai_change/after

This report describes what changed between the two exports. It does not say whether the change is right: the engineer who owns the change reviews it and decides. Everything in it is traced by reading, not simulated or hardware-tested.

Text from the exports (or Rungstone's words quoting it) in 3 place(s) held line breaks, control characters or characters that Markdown or HTML would read as markup. This report shows such text on one line (⏎ where a break was, � for a control character) with that markup escaped, so it shows as written and adds nothing to the report: altered for display. The JSON report and the exports have the text as read.

- Needs the engineer's attention: **12**
- Could not read or compare: **4** item(s) (2 file(s) not read, 2 read in part, 0 safety-related item(s) excluded, 0 part(s) changed that Rungstone does not read), listed under *Could not read or compare*
- Logic: 1 textual and 2 graphical POU(s)/routine(s) changed, 0 added, 0 removed
- Data: 2 tag(s) added, 0 removed, 0 changed; 1 data type change(s); 2 declaration(s) changed; 0 task change(s); 0 I/O mapping change(s)
- Review questions: 14

## Needs the engineer's attention

Changes that touch interlocks, permissives, stops, guards, bypasses, safety-related items, I/O addresses, tasks or time values. Look at these first. This list comes from names and rules: a signal with an unusual name, or a change written in a way the rules do not recognise, does not appear here, so it does not replace reading every change below.

1. **files not compared**: These files changed, or could not be checked on both sides, and this report did not compare them: `FB_Lamp_LD.TcPOU`, `Press_HMI_Screen.xml`, `Press_Cell.project`. Review each in its own tool; see *Could not read or compare*.
2. **LD_Infeed network 1.1-1.2**: This change touches `GVL.bGuardInterlock`, whose name reads like a safety signal. Is it a safety-rated signal? If so, the safety team reviews the change and the logic stays with them. (Q1)
3. **LD_Infeed body 1**: `GVL.bGuardInterlock` was removed from this body. Was dropping it as a condition intended, and what now stops the outputs it gated when it is not met? (Q4)
4. **LD_Infeed body 1**: `GVL.bJogCmd` was added. Where does it sit: a contact in series adds a condition, but one in a parallel leg can switch the output on even when the conditions in series with that leg are not met. Can it bypass an interlock or a stop? (Q5)
5. **LD_Infeed body 1**: What drives coil GVL.bInfeedMotor (input in) changed: `(GVL.bInfeedStart OR bRunning) AND NOT GVL.bStopPB AND GVL.bGuardInterlock` before, `(GVL.bInfeedStart OR bRunning OR GVL.bJogCmd) AND NOT GVL.bStopPB` now. It no longer reads `GVL.bGuardInterlock`. It now also reads `GVL.bJogCmd`. Does every condition that should stop it still stop it, in every mode (auto, manual, fault, restart)? (Q6)
6. **LD_Infeed body 1**: What drives coil bRunning (input in) changed: `(GVL.bInfeedStart OR bRunning) AND NOT GVL.bStopPB AND GVL.bGuardInterlock` before, `(GVL.bInfeedStart OR bRunning OR GVL.bJogCmd) AND NOT GVL.bStopPB` now. It no longer reads `GVL.bGuardInterlock`. It now also reads `GVL.bJogCmd`. Does every condition that should stop it still stop it, in every mode (auto, manual, fault, restart)? (Q7)
7. **LD_Infeed network 1.1-1.2**: `GVL.bGuardInterlock` no longer appears in the logic that writes `bRunning`. Was removing it as a condition intended, and what now stops `bRunning` when that condition is not met? (Q8)
8. **LD_Infeed network 1.1-1.2**: `GVL.bGuardInterlock` no longer appears in the logic that writes `GVL.bInfeedMotor`. Was removing it as a condition intended, and what now stops `GVL.bInfeedMotor` when that condition is not met? (Q9)
9. **PRG_Press line 1-2**: `GVL.bDoorClosed` no longer appears in the logic that writes `GVL.bPressDown, tDwell`. Was removing it as a condition intended, and what now stops `GVL.bPressDown, tDwell` when that condition is not met? (Q10)
10. **PRG_Press line 1-2**: A time value changed (T#2S -> T#5S). What sets the new value, and does anything downstream (alarm delays, HMI text, other timers) assume the old one? (Q13)
11. **GVL GVL**: The declaration of `bJogCmd` changed; the name reads like a stop, interlock, permissive, guard or bypass signal.
12. **global:GVL bJogCmd**: Tag `bJogCmd` was added; its name reads like a stop, interlock, permissive, guard or bypass signal.

## Could not read or compare

### Not read

Files Rungstone could not read, so nothing in them was compared.

- `Press_HMI_Screen.xml` (both): Unrecognised XML root \<Display>, so nothing in Press_HMI_Screen.xml was read. If this is an HMI/SCADA file, give it to dependency_map.py --hmi instead. The file's bytes differ between before and after, so it changed: review it in its own tool.
- `Press_Cell.project` (both): Press_Cell.project is a binary/native project archive and cannot be read directly. Export it from the vendor IDE (Studio 5000: Save As .L5X; TIA Portal: Openness XML export or 'Generate source' to .scl; CODESYS/TwinCAT: Export PLCopenXML; RSLogix 500: Save As .SLC/ASCII or print to text). The file's bytes differ between before and after, so it changed: review it in its own tool.

### Read in part

Files or parts of the logic that were read only in part; what was not read was not compared.

- `FB_Lamp_LD.TcPOU` (both): FB_Lamp_LD: TwinCAT stores this LD/FBD/IL network implementation as a serialized object archive (XmlArchive) whose element meaning is not published; no contacts, coils, boxes or wires are read from it, so reads and writes in it are missing from this analysis. Export the POU as PLCopen XML from TwinCAT to get its graph. The file's bytes differ between before and after, so it changed: review it in its own tool.
- `FB_Lamp_LD` (both): graphical (LD/FBD/IL) content changed (fingerprint fba0917c29c05b95 -> 0d08a19082194c08) but is not read: open both versions in the vendor editor, or export the POU as PLCopen XML for an element-by-element comparison

[... 135 lines trimmed ...]
## How this report was made

- Rungstone read the two exports (files and folders) and compared what it read. Nothing was written to a PLC, and the input files were not changed.
- The report lists changes and questions. It does not say whether the change is right, and it is traced by reading, not simulated or hardware-tested.
- Drawings are Rungstone's redrawings of the exported graph, not the vendor editor view.
- Safety-rated logic is excluded from every Rungstone workflow.
````

The trimmed part holds the rest of *Could not read or compare*, the text and graph changes line by line and
wire by wire, tags and declarations, what else the change can reach, the 14 review questions and the sha256 of
every input. `-o FILE` writes the report to a file, and `--git REV [REV]` reads two revisions of exports kept
in git.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:what-changed fixtures/plc/ai_change/before fixtures/plc/ai_change/after
```

The assistant presents the report as written, attention list first; anything it adds from its own reading is
marked as such. Codex plugins have no slash commands: ask in plain words, for example "Use Rungstone to review
what changed between ai_change/before and ai_change/after".

## What Rungstone does not read or do here

- The attention list comes from names and rules, so it can miss a change; read every change in the report.
- Rockwell tag data (presets, setpoints, UDT and AOI members, module configuration) is compared, value by
  value or by a fingerprint; the start values of data blocks in a SimaticML export are not, so a change held
  only there is not in the report. See [Tag data in diff, review and what-changed](../no-ai-mode.md#tag-data-in-diff-review-and-what-changed) and the README's [Limits](../../README.md#limits).
- Binary project archives (here `Press_Cell.project`), native TwinCAT graphical bodies and files in formats it
  does not read are listed with whether their bytes changed, and not compared.
- It is not a simulation, a test, a sign-off or a safety review: safety-rated logic is excluded and goes to the
  safety team. See [review-ai-changes.md](../review-ai-changes.md#what-it-is-not) and
  [what is read per vendor](../review-ai-changes.md#what-is-and-is-not-read-per-vendor).

## Next

[How do I see a ladder rung change drawn before and after?](see-a-ladder-rung-change-drawn-before-and-after.md)
