# L5X rung import trial (about 10 minutes, Studio 5000 Logix Designer)

**What this is:** two rung files written by an experimental Rungstone feature. They are **untested drafts**:
nobody has imported them into Studio 5000 yet, and that is what this trial is for. Use a **scratch project
on a PC that is not connected to a controller**. Importing an .L5X changes a project's creation and download
stamps (import/export manual 1756-RM014E, pp.36–37), so never use a real project. All logic in these files is
made-up test content from the Rungstone repository, with no safety logic.

**Files** (folder `reports/l5x-import-trial/`):

| File | What it is |
|---|---|
| `0_Fill_Station_scratch_project.L5X` | A complete test project (1769-L33ER, v33) that holds the tags rungs 1 and 2 use |
| `1_FillStation_MainRoutine_roundtrip_DRAFT.L5X` | 7 rungs read from that project's MainRoutine and written back by Rungstone, laid out like a real Studio 5000 rung export, with the 10 tag definitions they use copied unchanged from file 0 |
| `2_Conveyor_new_rungs_DRAFT.L5X` | 2 new rungs written from a model, for a routine named `Conveyor`. Uses tags `Start_PB`, `Stop_PB` (in the project) and `Conveyor_Run`, `Run_Timer` (**not** in the project, on purpose) |

## Steps

1. **Make the scratch project** (menu steps from manual pp.26–28): File > Open, select
   `0_Fill_Station_scratch_project.L5X`, Open. In the Save Imported Project As box, give it a new name and choose
   Import. If your version is newer than v33, accept whatever conversion it offers.
   *Note any message.*
2. **Import file 1.** The manual does not describe rung import; these steps come from a third-party guide (v20.01
   and later). Open MainProgram > MainRoutine, right-click the end-of-routine rung, choose **Import Rung…**, and
   select `1_FillStation_MainRoutine_roundtrip_DRAFT.L5X`. The file carries the 10 tags these rungs use and the
   project already has them, so expect the import dialog to list them as existing. **Take a screenshot of the
   dialog first**, then choose whatever keeps the project's existing tags.
3. **Import file 2.** In MainProgram, add a new ladder routine named `Conveyor`. Open it, right-click the end rung,
   choose Import Rung…, and select `2_Conveyor_new_rungs_DRAFT.L5X`. Screenshot any dialog, especially anything
   about `Conveyor_Run` or `Run_Timer` (tags that do not exist).
4. **Check the routines** with your usual routine check (for example Logic > Verify > Routine) on MainRoutine and
   Conveyor.

## What to check (yes / no / message)

- [ ] Step 1: the project opened from the .L5X without errors.
- [ ] Step 2: the file was accepted as a rung file. If it was refused, what was the exact message?
- [ ] Step 2: how did the dialog show the 10 tags that already exist (for example, use existing or overwrite)?
- [ ] Step 2: 7 rungs were added, and each matches rungs 0–6 above it (same instructions, same branches).
- [ ] Step 2: the rung comments came through (rungs 0, 1 and 3 have comments).
- [ ] Step 2: rungs 1 and 5 (`TON(Fill_Timer,?,?)`, `CTU(Batch_Count,?,?)`): how do the preset and accum show, and
      do these rungs have errors?
- [ ] Step 3: what happened with the missing tags: created, asked about, or left as errors?
- [ ] Step 3: the two rungs read `[XIC(Start_PB) ,XIC(Conveyor_Run) ]XIC(Stop_PB)OTE(Conveyor_Run);` and
      `XIC(Conveyor_Run)TON(Run_Timer,5000,0);`.
- [ ] Step 4: any routine-check errors or warnings (copy the text).

## What to send back

1. The ticks and messages above, plus screenshots of any import dialog or error.
2. Studio 5000 Logix Designer version (Help > About).
3. **A real rung export from the scratch project:** select rungs 0–1 of MainRoutine, right-click, and use the
   export choice your version offers, if any. The manual mentions only Export Routine on a right-click (p.35), so
   also send the routine export if there is no rung export. The file layout has been compared with public rung
   exports from versions 32 to 37, so an export from your version adds a further comparison point.

Please do not send anything from a real project. Delete the scratch project when you are done.
