# PLCopen XML import trial (about 15 minutes, OpenPLC Editor and/or CODESYS)

**What this is:** four POU files written by an experimental Rungstone feature, in PLCopen TC6 XML 2.01. They are
**untested drafts**: nobody has opened or imported them in any PLC editor yet, and that is what this trial is for.
Each file passed `xmllint` against PLCopen's own TC6 2.01 schema, and Rungstone's reader reads each one back as the
logic it was written from. Neither check shows that an editor accepts it. Use a scratch project on a PC that is not
connected to a controller. All logic in these files is made-up test content from the Rungstone repository, with no
safety logic.

**Files** (folder `reports/plcopen-import-trial/`):

| File | What it is |
|---|---|
| `1_LD_Motor_roundtrip_DRAFT.xml` | A ladder POU read from a repository fixture and written back (positions kept from the fixture) |
| `2_FBD_Heater_roundtrip_DRAFT.xml` | A function block diagram POU read from the same fixture and written back |
| `3_Conveyor_LD_new_DRAFT.xml` | A new ladder POU written from a model: seal-in rung, TON, a set coil. Layout generated |
| `4_Heater_FBD_new_DRAFT.xml` | A new FBD function block written from a model: LT, TON, AND. Layout generated |

Each file is a complete project holding one POU (plus nothing else), with no configuration or tasks.

## Steps

**OpenPLC Editor or Beremiz** (both open TC6 2.01 project files directly):

1. Open each file as a project. *Note any message.*
2. Open the POU. Does it draw? Are the elements and wires where you would expect, or piled up?
3. Build / compile the project. For files 1 and 2, expect errors only about missing configuration or tasks, if any.

**CODESYS** (Project > Import PLCopenXML, with a scratch project open):

1. Import each file. Screenshot the import dialog, and note whether it lists the POU.
2. Open the imported POU. For the LD files, note whether CODESYS shows it as LD and whether it asks about LD/LD2.
3. Build. Copy any errors.

## What to check (yes / no / message)

- [ ] The file opened (OpenPLC/Beremiz) or imported (CODESYS) without errors. If not, the exact message.
- [ ] The POU's variables came through (names and types).
- [ ] Files 1 and 2: same elements and wires as the original POU (`LD_Motor`, `FBD_Heater`) in
      `fixtures/plc/graphical/plcopen/Batch_v1.xml`.
- [ ] Files 3 and 4: the logic matches the model (`new_ld_model.json`, `new_fbd_model.json` in the same folder).
- [ ] How the generated layout (files 3 and 4) looks: readable, overlapping, or not drawn.
- [ ] Build errors or warnings (copy the text).

## What to send back

1. The ticks and messages above, with screenshots of any dialog or error.
2. The editor and its version.
3. If the editor can export PLCopen XML: an export of the imported POU from the scratch project, so we can compare
   it with what we wrote.

Please do not send anything from a real project. Delete the scratch project when you are done.
