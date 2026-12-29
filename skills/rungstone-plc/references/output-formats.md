# Output formats (rungstone-plc)

Use these exactly. Engineers compare outputs across jobs and paste them into tickets;
consistent headings and columns matter more than prose.

## Common blocks

**Scope & estimate** (before any job that `estimate.py` marks CONFIRM, or > ~20 routines):
paste the estimator table, then one line: "Proceed with all of it, or narrow the scope
(e.g. one program / routine list)?" Wait for the answer.

**Safety notice** — the block from `safety-exclusion.md`, at the top of every output,
whenever anything was excluded. Otherwise the one-line "no safety-rated logic detected"
note.

**Meaning basis** — every stated meaning of a signal carries one of:

| Basis | Use when |
|---|---|
| `confirmed` | the engineer told you in this session |
| `comment` | a rung, tag, declaration or network comment says it (quote it) |
| `io_map` | an I/O list / module point comment / tag-table comment says it |
| `inferred` | deduced from use; add the reason ("drives O:2/15 seal-in, so likely master run") |
| `unknown` | no evidence; say so and add an open question |

Never upgrade `inferred` to fact in later prose. Write "probably", "likely" for inferred
statements in narrative text.

**Not read** — whenever a script returns a non-empty `not_read` list (a file Rungstone has no
reader for, such as STEP 7 STL source, `.L5K`, IL or a mnemonic list, or a routine or block it could
not read), add a `## Not read` section listing each item and why, near the top. When `coverage.status` is `none`, the answer's first line is "Nothing was analysed" and no finding, count or "nothing found" is reported; when it is `partial`, the first line is "Not everything was analysed". Any statement that
a tag is unused, unwritten or unchanged covers only what was read; say so.

**Location references** — `Program/Routine rung N`, `Routine line N`, `Block network N`,
`file.csv row N`. Rung numbers are the source's own numbering.

## 1. Understand

```
# <Project or routine> — what it does
<Safety notice>

## Summary
3–8 sentences: machine purpose, main modes, what starts/stops it, key interlocks. Mark inferences.

## Machine sequence
| Step | What happens | Triggered by | Rungs/lines | Basis |
|---|---|---|---|---|
| 1 | Operator presses Start; master run seals in | I:1/14 rising, I:1/15 closed | file 2 rung 0 | comment |

## Signal table
| Address / tag | Meaning | How we know | Used in |
|---|---|---|---|
| I:1/14 | Start pushbutton (NO) | comment "Master start / stop" + user statement → confirmed | rung 0 |
| N7:1 | Low-level cutoff for tank 1 | inferred (compared with N7:0 in GRT/LEQ, rungs 2–3) | rungs 2, 3 |

## Open questions for the plant
1. <question> — why it matters — where (location).
```
Order open questions by impact. Always include: signals read but never written
(from `dependency_map.py`), unknown meanings, ambiguous normally-open / normally-closed wiring, analog ranges,
anything you inferred that changes behavior if wrong.

## 2. Translate

Deliverables (write files; do not paste huge code blocks into chat — show a short excerpt):
1. Target code file(s): `.scl` (S7-1500), `.L5X` partial export (Logix), `.st` (IEC), or for
   OpenPLC/Beremiz one `.st` file with `CONFIGURATION Config0` plus `plc.xml` (from
   `st_to_plcopen.py`) and a Modbus register table, each with the DRAFT header from the platform
   reference. OpenPLC output must be clean in `openplc_check.py` before you present it. IEC 61499: the
   scan-body `.st`, `<Name>.fbt` and `<Name>_App.fbt` from `st_to_61499.py`, clean in
   `iec61499_check.py`, plus the list of HMI tags that need communication FBs.
2. `mapping.csv` in `.rungstone/` (and a copy next to the code) with columns:
   `old_address,old_symbol,old_description,old_type,new_symbol,new_address,new_type,basis,notes`
   — one row per source signal, including internal bits/registers, timers, counters.
   Every source signal appears exactly once. Unused or excluded signals get a row with
   `notes` = "not used" / "safety - excluded".
3. Review queue items in `.rungstone/review_queue.json` (via `state.py queue add`).

Chat summary format:

```
# Translation: <source> → <target>   (DRAFT — nothing is final until you approve the review queue)
<Safety notice>
Files: out/FB_TwoTank.scl, out/TwoTank_tags.csv, .rungstone/mapping.csv

## Mapping (excerpt or full if ≤ 40 rows)
| Old | Meaning (basis) | New symbol | New address | Type old→new | Notes |
|---|---|---|---|---|---|

## Review queue
| ID | Risk | Location | Issue | Proposed fix | Status |
|---|---|---|---|---|---|
| R1 | high | rung 1 | Analog scaling: SLC 1746-NI4 4–20 mA raw 3277..16384 → S7 0..27648 (inferred module) | NORM_X(0,raw,27648) → SCALE_X(0,·,1000); confirm module + range | open |

Approve with e.g. "approve R2 R3", "edit R1: use 0..32767", "reject R4: keep 16-bit". High-risk items block export.
```

Rank items high → medium → low, then by source order. Each item: one issue, one concrete
proposed fix (code or setting), the source location. Use `translation-pitfalls.md` for
default risk levels.

## 3. Verify

Scenario plan first (always), then results.

```
# Verification plan: <source> vs <target>
<Safety notice>
| ID | Category | Preconditions | Stimulus (time → action) | Observe | Expected (source behavior) |
|---|---|---|---|---|---|
| S1 | normal | tanks full, I:1/15=1 | 0 ms Start=1; 200 ms Start=0 | O:2/15, O:4.0 | master runs; valve 1 opens |
```
Categories to cover: normal cycle, each fault/permissive loss, reset, power cycle (mid-cycle),
overflow/limits, missing or stuck inputs, edge timing (one-shots, timer boundaries).
Write the plan as `scenarios.json` (schema `scenario.schema.json`) when a simulator will run it.

Results (only when `simulate.py compare` or another simulator actually ran):

```
# Verification results — simulated, not hardware-tested
| ID | Verdict | Detail |
|---|---|---|
| S1 | match | 500 scans, all observed signals equal |
| S4 | differs | first at 3010 ms: Fill_Timer elapsed source 3000, target 0 (power cycle: TON not retained) |
| S6 | not run | PID instruction at rung 9 not supported by simulator |
Simulator approximations: <list from simulate.py output>
```
If nothing ran: title the section "Verification plan — NOT RUN (no simulator available)" and
give no verdicts at all. Never write "verified", "passes", or "equivalent" without a run.

## 4. Dependency map

Use `dependency_map.py --md` output as the base, then add interpretation:

```
# Dependency map: <files>
<Safety notice>
Summary line (counts by conflict type).

## Conflicts (most severe first)
| Severity | Type | Tag | Detail | Evidence |
## Open questions
## Cross-reference (every tag: readers, writers, systems)
```
Conflict types: `label_mismatch`, `competing_writers`, `read_never_written`, `broken_link`,
`translation_break` / `translation_watch`. For each high conflict add one sentence of
plain-English consequence ("the HMI shows elapsed fill time from Fill_Timer.ACC; after
translation that value no longer exists — rebind to Fill_Elapsed_ms").

## 5. Lock-in report

Use `portability.py --md` output as the base, then put your reading on top:

```
# Lock-in report: <project>
<Safety notice>
> Rough planning estimate from static analysis ... Not a quote.   (keep this line)

## What drives the effort
3-5 bullets, biggest first: finding, where, what moving it involves, hours per target.

## Summary
| Target | Moves as-is | Needs rework | No equivalent | Rough effort |
## What ties it to <platform>     (full findings table from the script)
## How to move each one
## By POU
## Libraries referenced
## Tasks
## What this report does not see
```
Ratings are `as-is`, `rework` or `no equivalent`. Hours are always a range ("40-150 h") and
never a single number. Don't add a recommendation row.

## 6. Check (static analysis)

```
# Static analysis: <files>
<Safety notice>
> Findings are things to check, not proof of a bug; nothing was run.
Summary line: n high, n medium, n low.

## Fix first          (high findings: location, what goes wrong on the machine, the fix)
## All findings       | # | Severity | Finding | Where | Detail | Fix |
## Limits
```

`overwritten_assignment` (two unconditional writes, nothing reading the first value in between) decides a read by
position. A name is a read only where it is a source: a right-hand side, a condition, an input operand by the
instruction's operand roles, or an input or in-out binding. A destination operand, an output binding (`=>`) and an
`S=` / `R=` target are writes. An operand of a Logix instruction whose roles are not modelled, or a destination
that is an expression, leaves the answer open: the finding stays, with a note saying so. A call between the two
writes counts only if its body is in the files given and reads the variable before writing it. The rule assumes
nothing outside the code given (another task, another core, an HMI) reads the variable in between. Known gaps:
the cases below count the first value as possibly read, so a real overwrite there is not reported.
- A write in every branch of an IF or CASE does not cover a read after the block.
- A ladder destination other than a coil (MOV, COP and the like) runs only when its rung is true, so it never
  covers a later read.
- After a RETURN, EXIT or JMP in a callee, a later write there no longer covers a read that follows it.

## 7. Diff

```
# Changes: <old> -> <new>        (file names, folder names or git revisions)
<Safety line: safety logic is not compared>
## In plain English   (one bullet per change: what it does on the machine)
## What the changes reach   | Tag | Changed in | Also read by |
                      ((as X): read under the name X; (may read: XYZ): an instruction whose direction is not known;
                      (another element: Arr[5]) or (may be another element: Arr[i]): arrays are followed as a
                      whole, so this read may not be of the element that was written)
## Logic changes      (per POU/routine: ```diff blocks with the old and new rung/line)
## Tags and global variables / Data types / Tasks / I/O mapping
                      (data types: members and types, member order, enum values (implicit ones numbered), pragmas)
## Add-On Instruction definitions   (L5X: revision, description, scan modes executed, parameter order; each
                      parameter's type, usage, Required, Visible, ExternalAccess, Dimensions, Constant, Radix and
                      description; local tags. The AOI's logic is under Logic changes)
## Declarations       (```diff blocks per POU, GVL, DUT and TYPE, also for ST / SCL / .EXP source: initial
                      values, member order, enum base types and defaults, comments, pragmas)
## Library code
## Not compared       (also each declaration read by name and type only, per version and file)
```

For git revisions, name the files that changed (added, removed, renamed, changed) under the title.

## 7b. Review a change

```
# Review questions: <old> -> <new>
These are questions, not findings: nothing here says the change is right or wrong.
The engineer who owns the change answers them and decides.
## The change               (plain English, one bullet per change)
## Safety-related items and signals
## Conditions that no longer gate something
## What drives outputs
## I/O mapping and addresses
## Timers and time values
## Tasks and cycle times
## Types, sizes and retained data
## Removed items something may still use
   **Q<n>** (<where>): <question ending in ?>   + the ```diff lines it is about
## Not looked at
```

Leave out empty sections. Questions you add from your own reading say so ("from reading the code").
Never write a verdict: no "looks good", "fine", "correct", "acceptable" or "ready".

## 7c. Review what changed (one report)

```
# What changed: <before> -> <after>
(one paragraph: it describes what changed and does not say whether the change is right; the engineer who
 owns the change decides; traced by reading, not simulated or hardware-tested)
(counts of: needs attention, could not read or compare, logic, data, review questions)
## Needs the engineer's attention   (numbered: changes touching interlocks, permissives, stops, guards,
                                     bypasses, safety-related items, I/O, tasks, time values, and files
                                     that changed but were not compared, each with where and its Q<n>;
                                     found by names and rules, and says it can miss a change)
## Could not read or compare        (### Not read / ### Read in part / ### Safety-related logic (excluded on
                                     purpose) / ### Never compared: every item, with whether its bytes differ)
## Textual logic changes            (per POU/routine: ```diff blocks)
## Graphical logic changes          (element by element and wire by wire, the before and after drawing of each
                                     changed network when one was made, and the network as text)
## Tags, data types and declarations
## What else the change can reach   (outputs written, | Tag | Changed in | Also read by |, removed items the
                                     after version still names)
## Review questions                 (Q<n>, as in 7b)
## Inputs                           | Side | File | Format | Read | sha256 |
## How this report was made
```

Keep the order: attention first, then the gaps, then the changes. Never shorten or drop a gap: a file that
was not read is a part of the change nobody reviewed. If nothing needs attention, say only that the rules
found nothing to flag; the list comes from names and rules and can miss a change. Never write a verdict.

## 8. Unit tests

List the files written, the FB under test, per scenario the number of assertions and what it
checks, any notes from `make_tests.py` (signals not observable, values still changing at a
checkpoint), how to add and run the tests, and the "simulated, not hardware-tested" label for the
expected values.

## 9. Migrate (CODESYS to open IEC 61131-3)

Use the report the migration writes (`PORTABILITY.md`) as the base, then put your reading on top:

```
# Migration draft: <project> -> plain IEC 61131-3 (OpenPLC, Beremiz, 4diac)
<Safety notice>
> Draft for engineer review. No claim that it behaves like the original.   (keep this line)
Output folder: <folder> (new; the source was read only)

## Summary            | Constructs translated | Need a decision | Manual work | TODO markers |  + per-POU result
## Questions for the engineer   (high risk first; each with its Mn id, where, and what the answer changes)
## What was done      (the construct table from the report, grouped: OOP, language, types, libraries, config)
## Test harness       | Block | Scenarios | Simulator comparison | Tests |   label: simulated, not hardware-tested
## Per target         (OpenPLC Runtime, OpenPLC Editor / Beremiz, Eclipse 4diac: what to open, what is left)
## What this does not see
```
Say plainly when a comparison was "not run" and why, that a match on starter scenarios only
covers those input sequences, and that every `TODO(Mn)` must be resolved before the file compiles.

## Export

`/rungstone:export` (or `export.py`) copies approved deliverables to `export/<timestamp>/`
with a `MANIFEST.md` listing files, sha256, approved/rejected review items, open medium/low
items, and the verification label. Refused while any high-risk item is open.
