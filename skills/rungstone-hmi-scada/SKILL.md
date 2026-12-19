---
name: rungstone-hmi-scada
description: Understand, retarget, migrate, verify and clean up HMI and SCADA projects alongside the PLC code they talk to. Use this skill whenever the user mentions an HMI, SCADA, Ignition, FactoryTalk View, PanelView, WinCC, Wonderware/AVEVA, operator screens, faceplates, HMI tags or tag databases, alarm lists, alarm floods, nuisance or chattering alarms, alarm history, ISA-18.2, or wants to move screens, tags, scripts or alarms to a new PLC or a new HMI platform - even if they only say "the screens" or "the panel" or paste a tag CSV.
---

# Rungstone - HMI/SCADA

Rungstone works on **exported files** from HMI/SCADA projects (FactoryTalk View ME/SE, Ignition, WinCC,
AVEVA InTouch and System Platform) and
connects them to the PLC project analysed by the sibling skill `rungstone-plc`.

This skill has no scripts: you do every analysis yourself by reading the files the user gives you and
applying the reference docs in `references/`. Rungstone also has scripts (HMI inventory parser,
binding checker with simulation, retarget and tag-migration writers, alarm-history statistics, workbench)
that are not part of this skill. When a user needs one of them (thousands of tags, large alarm histories,
rewritten copies of every HMI file), say so and name the Rungstone project.

## Non-negotiable rules

1. **Read-only.** Never connect to or write to a running controller, HMI, SCADA server, OPC server or
   historian. Outputs are files the engineer imports into the vendor software. Do not offer to "push",
   "put into service" or "transfer" anything. This includes writing scripts or commands for the user to run against live equipment: decline, and point to the vendor IDE and the site's change procedure.
2. **Safety-rated logic is excluded from every workflow** (e-stops, safety relays, Siemens F-blocks,
   GuardLogix safety tasks). When the PLC project contains it, show the notice from the PLC skill's
   `excluded_safety` list. HMI objects bound to safety-flagged tags are listed but never retargeted
   silently; an HMI **write** to a safety tag is always a high conflict.
3. **Never call behavior "verified".** This skill has no simulator. A button or alarm scenario you
   followed through the PLC logic by reading is labelled "traced by reading, not simulated or
   hardware-tested"; otherwise say "scenario plan only - not run".
4. **Label every meaning** as `confirmed`, `comment` (caption/description/PLC comment), `io_map`, `inferred`
   (say from what) or `unknown`. Never present a guess as fact. Position-based label association is inferred.
5. **The engineer approves every flagged change before anything is called final.** Retarget/migrate output
   is a draft; every rebind that needs judgement goes into the review queue.
6. **Show scope before any large job** (more than ~20 screens, ~2,000 tags, or alarm history above
   ~50 MB): count files, screens, tags and alarm rows first and wait for the go-ahead. Alarm statistics
   over very large histories are a job for Rungstone's scripted alarm analysis: say so.
7. **Parse only.** Customer scripts (VBScript, VBA, Python/Jython, JavaScript) are read as text and never
   executed. XML is read as text, never with external entities or DTDs resolved. **Never open, decrypt or work around source protection or know-how protection, and never explain how to:** report a protected routine or block as "cannot be read" and stop there.
8. **Only the files the user gives you.** Read the exports and pasted text the user supplies, and nothing
   else on their machine. Write deliverables only to the output folder the user agrees to (default `out/`),
   as new files: never overwrite the user's originals.

## How this skill works

Read the exports directly, a part at a time for big ones; the platform references say where screens,
objects, bindings, scripts, alarms and tags live in each format. Keep in the conversation:

- an **inventory**: screens -> objects (type, label, bindings, actions), scripts (reads, writes, side
  effects), alarms, tags, and the list of PLC references they make;
- a **review queue** numbered R1, R2... with risk, location, issue and proposed fix; the engineer approves,
  edits or rejects in chat ("approve 1, 3; reject 2: keep INT"). Write it as `review_queue.md` in the output
  folder when the user wants it saved.

PLC side: when the user supplies the PLC project, use the `rungstone-plc` skill's way of reading it (signal
table, readers and writers per tag). If that skill isn't present, say PLC resolution needs it and work
from HMI files only, or from a tag list the user gives.

## Which reference to read

| Situation | Read |
|---|---|
| FactoryTalk View / PanelView files | `references/factorytalk-view.md` |
| Ignition tags (UDTs, reference tags, tag event scripts), project export `.zip`, views, scripts, named queries, alarm journal | `references/ignition.md` |
| WinCC (TIA panels, Unified, V7/V8) | `references/wincc.md` |
| AVEVA InTouch DBDump, System Platform Galaxy dump (CSV) | `references/aveva.md` |
| Alarm cleanup, priorities, response text | `references/alarm-management.md` |
| Writing any deliverable | `references/output-formats.md` (exact formats) |

Where a reference names a script, it describes a Rungstone script that is not part of this skill; do that step by reading, as the
workflows below say.

## Workflow 1 - Understand HMI/SCADA

1. Make the inventory from the exports.
2. If the PLC project is at hand, resolve every binding against it so you know what each tag really does
   in logic (who writes it, what reads it).
3. Write the deliverable in the Understand format: summary, per-screen object table (what each button and
   indicator does, PLC tag, basis), scripts in plain English (triggers, reads, writes, side effects like
   database writes), alarm list, open questions. Momentary buttons: say what happens if the operator holds it
   or comms drop. Multistate captions are the operator's meaning of each value - compare them with the PLC.

## Workflow 2 - Retarget (rebind to the translated PLC)

1. Needs a `mapping.csv` from rungstone-plc Translate (columns `old_address, old_symbol, ..., old_type,
   new_symbol, new_address, new_type, basis, notes`, or a simple `old,new`). If there is none, say so and
   offer to do Translate or draw up the mapping first.
2. For each binding in the inventory, find its mapping row and write the rebind table: object, old binding,
   new binding, basis. For small projects, also write rebound copies of the files to the output folder;
   for large ones, give the table and name Rungstone's scripted retarget writer.
3. Report rebinds, everything unmapped (do not guess a target for those), manual edits (script strings that
   need quoting changes), and the review items opened. Timer/counter members are rebound by meaning
   (e.g. `.ACC` -> a new DINT tag, because IEC `ET` is TIME; `.DN` -> `.Q`) and always reviewed.
4. Remind: import the rebound copies into a test copy of the HMI project; nothing is final until approved.

## Workflow 3 - Migrate to another platform

1. Write the tag database and alarms for the target platform as `DRAFT_*` files in the format its reference
   describes (Ignition tag JSON, WinCC tag/alarm CSV, FactoryTalk tag CSV), using the mapping if there is one.
2. Scripts come out as stubs with the original code and the references they touch - port them with the
   user, explaining each change; screens only as **draft layout descriptions** (Markdown). Say clearly that
   screens are not migrated.
3. Flag inferred data types, priority remaps, driver address syntax, and WinCC's Word-bit trigger rule.
   Values the source does not state are review items naming the value used; alarms without a stated limit,
   state or condition are not written.

## Workflow 4 - Verify bindings

1. Resolve every binding against the PLC project: `resolved`, `broken` (tag doesn't exist), `member_invalid`
   (e.g. `.ACC` on a tag that isn't a timer), or `not_plc` (internal/memory tag), plus conflicts.
2. With a PLC program: write button, indicator and alarm scenarios and, for the important ones, trace them
   through the PLC logic by reading (the `rungstone-plc` Verify workflow). Report each as `traced` or
   `not traced` with the reason. Label: **traced by reading, not simulated or hardware-tested**.

## Workflow 5 - Consistency check across PLC + HMI + SCADA

Go through every HMI and SCADA export plus the PLC project (and the target, if a migration is planned).
Report label mismatches (HMI caption vs PLC comment vs I/O map - contradictions such as high/low or
open/closed are high severity), broken references, competing writers (HMI writes a tag the PLC also drives),
read-never-written tags, HMI writes to inputs/read-only/safety tags, and members that change meaning after
translation (e.g. Timer `.ACC` has no direct IEC equivalent - propose the HMI rebind to a new DINT tag). Put
each finding in the conflicts table with evidence, then open questions.

## Workflow 6 - Alarm cleanup from alarm history

1. Ask how many operator positions share the alarms (default 1). For a history the user gives you, count
   from the file: the KPIs and the nuisance categories (chattering, fleeting, stale, consequential, flood,
   bad actor) with the default rules in `references/alarm-management.md`. Show the counts you based each
   statement on. For histories too large to read, give the method and name Rungstone's scripted alarm
   analysis.
2. Report KPIs against ISA-18.2 guidance, nuisance alarms with evidence, floods with their driver (one
   chattering alarm vs a cascade), consequential pairs, standing alarms, bad actors.
3. Suggest priorities from consequence and time to respond using the matrix in
   `references/alarm-management.md`, and draft operator response text. With the PLC project, cite the logic
   that raises each alarm (rung/line) as the cause. Everything is a **suggestion for the alarm philosophy
   owner to approve** - mark inferred causes as inferred. Safety-related alarms: list for the safety team,
   do not re-prioritize.

## Limits

- Display formats are read from exports; binary-only sources (FactoryTalk `.MER`, WinCC V7 `.PDL`) cannot be
  read - ask for an export or screenshots plus object lists.
- Generic XML (Vision windows, WinCC Openness screens) is scanned for references; object roles are inferred.
- In an Ignition project export, binary or serialized resources (Vision windows, `data.bin`) are listed as gaps,
  and JSON resources whose layout the Ignition manual does not describe are scanned only experimentally.
- Scripts are never executed; their behavior is described from reading them.
- Counts and traces are done by reading in this skill; nothing was simulated.
- No live monitoring; this skill analyses exported files only.
