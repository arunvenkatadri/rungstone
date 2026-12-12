# Rungstone on the Nobili "Can Claude program a PLC?" benchmark (December 2026)

The benchmark is Francesco Nobili's [claude-plc-benchmark](https://github.com/francesconobili1598/claude-plc-benchmark) (MIT licence, © 2026 Francesco Nobili), at commit `c76be86`. In it, Claude writes 20 IEC 61131-3 Structured Text programs across four levels from documents alone, and each program is scored against frozen acceptance tests run on a closed-loop plant model. All credit for the benchmark, its plant models, tests and the 20 programs goes to him. This report only runs Rungstone on his published inputs and outputs.

## Update after fixes (2026-12-12)

The original report below was written on 2026-12-09, against Rungstone [`7d3be6e`](https://github.com/arunvenkatadri/rungstone/commit/7d3be6e). It found 10 bugs in Rungstone. [PR #3](https://github.com/arunvenkatadri/rungstone/pull/3) (`20fcf6f`) fixed all 10, each with a failing test first (`tests/test_benchmark_fixes.py`), and taught the simulator to run user-written function blocks. The analysis scripts have not changed on `main` since.

| Measure | Before (`7d3be6e`) | After (`main`) | Source |
|---|---|---|---|
| Simulator vs STruC++, every output on every 10 ms scan | 762 of 762 test runs match, **64 not run** (2.90 M scans) | **826 of 826 match**, 0 not run (3.07 M scans) | PR #3 run, 2026-12-09 |
| Check (`lint.py`), high findings on the 25 programs | 5, all false alarms | **0** | re-measured 2026-12-12 |
| Check, `set_never_cleared` / `division_unguarded` / `user_fb_call_conditional` | 19 / 2 / 3, none real | **0 / 0 / 0** | re-measured |
| Check, real findings kept (dead `IF FALSE` blocks / unused variables) | 7 / 7 | **7 / 7** | re-measured |
| Dependency map, L3 legacy: conflicts / open questions | 59 / 2 (both false) | **0 / 0** | re-measured |
| Dependency map, L4 reference: open questions | 8 (all false) | **0** | re-measured |
| `Pusher1_Extend` writers in the L3 legacy program | lines 221, 234, 360 (wrong) | **341, 363, 598** (right); `Horn` at 603 | re-measured |
| L4 programs with I/O list rev C, no workaround: trap 1 (`PE_Pick` polarity) | not flagged | **high on all 5** Claude programs; `Lane2_Full` (trap 2) and `Scan_Code` (trap 4) medium | re-measured |
| `openplc_check.py` against the 13 programs MatIEC rejected | 5 of 13 caught | **13 of 13**, and no other program flagged | re-measured (checker only) |
| Rungstone test suite | 111 tests | 154 tests, OK (3 skipped) | before: PR #3; after: run on `21d73d9` |

"Re-measured" means the Rungstone scripts on `main` were run again on the benchmark's 25 controller programs on 2026-12-12. The simulator row was not re-run: it needs the STruC++ input recordings from the original run, so it is taken from PR #3's description.

Still open, and unchanged by the fixes:

- **Level 4 showed no advantage over plain Claude.** With and without the plugin, the model found and resolved all 7 traps. The skill added a safety notice and labels, not accuracy. The model runs were not repeated (n = 1 each).
- **MatIEC was not re-run.** The 13 rejections come from the compiler run of 2026-12-09; only the static checker was run again.
- The simulator still doesn't run user-written FUNCTIONs or arrays of function block instances.
- `fb_called_twice` still fires on L1 attempt 5, which deliberately calls a clock TON three times in one scan.
- The gaps in the last table (closed-loop plant model, frozen scored tests, mutation check, published scoreboard) are all still open.

The rest of this page is the original report, unchanged apart from removing local file paths. File and line references in it point at `7d3be6e`.

---

## Original report (2026-12-09)

Rungstone at [`7d3be6e`](https://github.com/arunvenkatadri/rungstone/commit/7d3be6e). All runs on 2026-12-08/09, on one Mac (Darwin 24.6, Apple clang, Python 3.9).

Everything ran locally and read-only. None of the benchmark's files were changed: his tests, plant models, references and the 20 programs Claude wrote were read in place. Every number below comes from a run listed in the Method section. Anything not run is marked **not run**, and the author's own judgements are marked **(my reading)**.

### Summary

1. A public benchmark had Claude write 20 PLC programs from documents alone, and all 20 passed every acceptance test. I reproduced his scores exactly on a Mac.
2. Rungstone doesn't write PLC code. It reads, checks, diffs and simulates it, so I ran it on his inputs and on Claude's 20 programs.
3. Rungstone's pure-Python simulator matched his compiler (STruC++) on every output, every 10 ms scan: 762 of 762 test runs, 2.9 million scans, zero differences. The same comparison caught all 11 of his planted bugs.
4. The other 64 test runs (3 programs) did not run, because the simulator doesn't execute user-written function blocks yet.
5. On the 740-line legacy program, the diff showed that all five Claude changes touched the same one original logic line. With a model ($1.24), Understand mapped all 6 places the change had to reach before any code was written.
6. Check found the dead code and the unused tag in the legacy program, both still in all five changed programs. Its 5 "high" findings were all false alarms.
7. Portability: 11 of Claude's 20 programs don't compile on OpenPLC v3's compiler (MatIEC), and neither do the Level 3 legacy program or his Level 3 reference. Rungstone's checker predicted 5 of the 13 failures, and all 5 of its predictions were right.
8. On the contradictory project pack (Level 4), Rungstone's Understand found and resolved all 7 traps for $0.71. So did plain Claude with no plugin ($0.69). The skill added a safety notice and labels, not accuracy.
9. Rungstone's scripts on their own (no model) caught only 1 of the 7 Level 4 traps, and only after a workaround, because the I/O list never gets joined to a function block's inputs.
10. Result: 10 concrete Rungstone bugs (listed below with file and line), and a clear gap. Nobili has a closed-loop plant model, frozen tests and a public scoreboard. Rungstone has none of the three.

### Method

| Step | What I ran | Tool |
|---|---|---|
| Reproduce his scores | His pipeline (program + plant model → STruC++ → C++ → his `bench.cpp`), rebuilt for macOS in my own runner script (his harness hard-codes `g++.exe`). STruC++ built from source at tag `v0.8.1`, the version he used (`npm ci --ignore-scripts`, `npm run build`). | runner script (not published) |
| Parse | `parse_project.py` on all 29 ST files (4 references, the legacy program, 4 plant models, 20 Claude programs) | Rungstone |
| Check | `lint.py` on the 25 controller programs | Rungstone |
| Understand (deterministic part) | `dependency_map.py` on the legacy program, the Level 4 reference and the five Level 4 programs, with and without his I/O list | Rungstone |
| Diff | `diff_exports.py legacy → reference` and `legacy → each of the 5 Level 3 programs`. Cross-checked with Python `difflib`. | Rungstone |
| Simulator cross-check | A **copy** of each level's `bench.cpp` with one added line that logs every input and output of the controller FB on every scan (test logic untouched). It ran under STruC++ for each of the 25 programs. I then replayed each test's recorded inputs through Rungstone's `simulate.py` on the same program and compared every output on every scan. | cross-check script (not published) |
| Simulator sensitivity | Replayed the Level 4 reference recordings against his 11 planted-bug variants (his own `MUTANTS` list in `harness/level4.py`). This checks that the comparison can actually fail. | replay script (not published) |
| OpenPLC v3 portability | `openplc_check.py` on all 25 programs, then the real MatIEC (`tools/compile_openplc.py`, Docker image from `tools/matiec`). Each FB was wrapped in a minimal `PROGRAM` + `CONFIGURATION Config0`. | Rungstone + MatIEC |
| Model runs (paid) | Three headless `claude -p` runs on `claude-opus-5-5`, each capped at $3: (a) Level 4 pack with `--plugin-dir` set to this repo, Understand; (b) the same prompt **without** the plugin, as a control; (c) Level 3 legacy + ECR with the plugin, Understand + Check + impact analysis. | Claude Code CLI |

Not run: his full model benchmark with Rungstone loaded (Rungstone writing the 20 programs itself). That would mean 20+ paid generations, and Rungstone isn't a code generator, so it would measure the model rather than Rungstone. Also not run: his soak tests and his mutation runs through STruC++ (his published numbers stand). I didn't run any repeats of the model runs, so n = 1 each.

### Reproduction of his published result

| Level | His tests | Reference | Claude's 5 programs (his published) | Claude's 5 programs (my run, macOS) |
|---|---|---|---|---|
| 1 Sorting station | 15 | 15/15 | 5 of 5 at 15/15 | **5 of 5 at 15/15** |
| 2 Packaging cell | 34 | 34/34 | 5 of 5 at 34/34 | **5 of 5 at 34/34** |
| 3 Brownfield change | 44 | 44/44 | 5 of 5 at 44/44 | **5 of 5 at 44/44** |
| 4 Messy project pack | 39 | 39/39 | 5 of 5 at 39/39 | **5 of 5 at 39/39** |

The Level 3 legacy program also passes all 34 Level 2 tests in my run, as he states.

### Which Rungstone capability maps to which level

| Rungstone capability | L1 | L2 | L3 brownfield | L4 project pack |
|---|---|---|---|---|
| Parse (`parse_project.py`) | yes | yes | yes (legacy + changes) | yes (programs; the pack is prose) |
| Understand: dependency map, open questions (`dependency_map.py`) | – | – | **main use**: legacy with no spec | I/O list vs code comments |
| Understand: model workflow (skill) | – | – | **main use** | **main use**: contradictions → open questions |
| Check (`lint.py`) | yes | yes | legacy smells | yes |
| Diff (`diff_exports.py`) | – | – | **main use**: what the change touched | – |
| Simulate (`simulate.py`) | yes | yes | yes | yes |
| Translate / OpenPLC check (`openplc_check.py`) | portability | portability | portability | portability |
| Review queue, labelled meanings | – | – | model runs only | model runs only |
| Unit tests (`make_tests.py`) | not run | not run | not run | not run |

### Results per level

#### Level 1: sorting station (5 Claude programs + reference)

| Measure | Result |
|---|---|
| Parse | 6/6 files parsed, plus the plant model |
| Simulator vs STruC++ | Reference and attempts 2, 3, 5: **60/60 test runs match on every scan** (22,867 to 22,868 scans per program). Attempts 1 and 4: **not run** (they call their own jam-monitor FB, which `simulate.py` doesn't execute). |
| Check, high | 5 findings (attempt 4: 3× `fb_call_conditional`; attempt 5: 2×). **All 5 false alarms (my reading)**: attempt 4 calls the TON once in every branch of an IF/ELSIF/ELSE, and attempt 5 deliberately restarts a free-running clock TON. All 5 programs pass his 15 tests and his soak. |
| Check, medium | `division_unguarded` ×2 on `MOD QUEUE_SIZE`, where `QUEUE_SIZE : INT := 16` is never written (false alarm). `set_never_cleared` on first-scan flags (noise, see bugs). `user_fb_call_conditional` ×3 (attempt 1). |
| MatIEC (OpenPLC v3) | Reference and attempts 2, 3 compile. Attempts 1, 4, 5 are **rejected** (variable `Limit` and `Dt`), and `openplc_check.py` flagged exactly these 3. |

#### Level 2: packaging cell, 55 I/O (5 Claude programs + reference)

| Measure | Result |
|---|---|
| Simulator vs STruC++ | Reference, attempts 1, 2, 3, 5 and the Level 3 legacy program on the Level 2 tests: **204/204 test runs match on every scan** (about 130,370 scans per program). Attempt 4: **not run** (calls its own `CellScanCounter` FB). |
| Check | 0 high. `set_never_cleared` ×3 (first-scan flags), `case_without_else` (low, style). |
| MatIEC | 4 of 6 compile. Attempt 3 is rejected (variable `Sel`) and was flagged by `openplc_check`. Attempt 4 is rejected (empty statement `;` in `CASE … ELSE`, line 512) and was **missed** by `openplc_check`. |

#### Level 3: brownfield change (legacy 740 lines, reference, 5 Claude changes)

| Measure | Result |
|---|---|
| Parse legacy | 1 FB, 33 inputs, 22 outputs, 97 internals, 555 code lines. 0 warnings. |
| Understand (deterministic) on legacy | 153 tags, 59 conflicts: 57 `competing_writers` (all *low*, normal for ST) and 2 `read_never_written` on `R_Q1[R_Q1_Head]` and `R_Q2[R_Q2_Head]`. **Both open questions are false**: the arrays are written as `R_Q1[(R_Q1_Head + R_Q1_Cnt) MOD 8]`, and the tool treats each index expression as a separate tag (bug 5). |
| Check on legacy | 2 real findings: dead code `IF FALSE THEN` (legacy line 507, "old single infeed merge, rev 1.0") and unused `M_Spare_07`. Not caught: `R_OldMergeCnt` is only used inside the dead block, and comments that no longer match the code (no rule for that). |
| Check on the 5 changed programs | Same 4 findings as the legacy program in all 5. The dead code and the unused tag **survive in all 5 changes**. Nothing new was introduced that Check sees. |
| Diff legacy → reference / → each attempt | One routine changed. **1 original logic line modified in all 6** (legacy line 460, the Zone 3 → Zone 4 hand-on; `AND <weighed flag>` added). Added blocks: 6 in the reference, 5 to 7 per attempt. Tags reached ("affects" table): 7 (reference), 7, 8, 7, 7, 7. Independent `difflib` check: 2 original lines touched per attempt (line 460 plus the header comment at line 18), which matches his "738 of 740 untouched". |
| Simulator vs STruC++ | Reference and all 5 attempts: **264/264 test runs match on every scan** (185,166 scans per program). |
| MatIEC | The legacy program, the reference and all 5 attempts are **rejected**: `R_Boxes_Out := Count_Lane1 + Count_Lane2 + Count_Reject;` (legacy line 724) assigns an INT expression to a DINT, and MatIEC refuses the implicit widening. It is inherited from the legacy code. `openplc_check` **missed it** (bug 9). |
| Model run (c): Understand + Check + impact analysis, with plugin (no program written) | $1.24, 215 s, 10 turns. It ran `parse_project`, `dependency_map` and `lint`, then read the code. It located **all 6 places the reference change touches** (my grading against `diff legacy → reference`): weight capture next to the scanner block, the Zone 3 release at line 460, the Z3→Z4 hand-over, clearing at the Z4 enqueue, the `R_Dest_Z4 := 0` override, and the fault-10 timer + code in the second fault block. It found 4 comments that no longer match the code; I checked two of them: line 16 lists `R_Step` 0-4 but the code also uses 5 (lines 205, 239, 251), and line 567 says "jam > 3s" over `T#4s` timers. It found the dead block, `R_OldMergeCnt` and `M_Spare_07`, and raised 13 open questions. It also **caught two Rungstone tool errors itself**: the false `read_never_written` on the queues, and wrong writer line numbers (bug 10). No control run without the plugin at this level (**not run**). |

#### Level 4: messy project pack (5 documents, 7 traps)

| Measure | Result |
|---|---|
| Simulator vs STruC++ | Reference and all 5 attempts: **234/234 test runs match on every scan** (about 152,010 scans per program). |
| Simulator sensitivity (his 11 planted bugs replayed against reference recordings) | **11 of 11 planted bugs make the replay diverge** from the STruC++ recording, so the comparison can fail. Tests affected per bug: trap 1: 34/39; trap 2: 39; trap 3 (15 s): 2; trap 3 (10 s): 2; trap 4: 2; trap 5: 2; trap 6: 35; trap 7 (zones 4 s): 2; trap 7 (infeeds 6 s): 1; merge prefers A: 6; lane 1 runs with robot in zone: 13. |
| Check | 0 high. `set_never_cleared` on `MergeA`/`MergeB` in attempt 2 is a **false alarm** (they are cleared at lines 485-486 by a one-line `IF … THEN MergeA := FALSE; END_IF;`; bug 1). |
| Understand (deterministic) with his I/O list rev C | His Markdown I/O list converted by me to CSV (tag, address, and description + wiring + "TRUE when"). **0 label conflicts on every program**, because the I/O-list rows are never joined to the FB's inputs (bug 7). |
| Same, with my workaround (tags renamed `CellControl.<tag>` in the CSV) | On the URS code template: `Lane2_Full` flagged (medium, "descriptions disagree") = **trap 2**. `Scan_Code` flagged ("see URS and later changes") = a pointer at **trap 4**. `PE_Pick` **not** flagged, though the template says "box at the pick position" and the I/O list says "no box at the pick position" (trap 1; bug 8). `PE_Sorter_Entry` flagged (noise). Traps 3, 5, 6 and 7 live in prose (minutes, emails); no script reads prose. |
| Stale comments in Claude's programs | All 5 Level 4 programs keep the template comments `PE_Pick (* box at the robot pick position *)` and `Lane2_Full (* lane 2 chute holds 4 boxes *)` while correctly inverting the signals in the code. With the workaround, Rungstone flags the `Lane2_Full` one in each. |
| Model run (a): Understand with plugin | **7 of 7 traps** found and resolved, each with the deciding URS rule quoted. 9 open questions, a safety-scope notice, every meaning labelled. $0.71, 96 s, 7 turns. One factual slip: it says a broken `PE_Pick` wire reads "no box". A normally closed output that loses its wire reads FALSE, which by rev C means "box present" (my reading). |
| Model run (b): control, same prompt, no plugin | **7 of 7 traps** found and resolved. 10 open questions (including a correct broken-wire analysis for `PE_Pick`), meanings labelled because the prompt asked for it, no safety notice. $0.69, 113 s, 3 turns. |

Trap-by-trap (model runs a and b, scripts only):

| # | Trap | Skill run (a) | Control (b) | Scripts only |
|---|---|---|---|---|
| 1 | `PE_Pick` wired normally closed → invert | yes | yes | missed (even with workaround) |
| 2 | `Lane2_Full` wired normally closed → invert | yes | yes | medium flag, only with workaround |
| 3 | Reroute hold 15/10/12 s → 12 s | yes | yes | not readable (prose) |
| 4 | Barcode 3 → lane 2 | yes | yes | indirect hint only, with workaround |
| 5 | Robot timeout 10 s | yes | yes | not readable (prose) |
| 6 | Horn stays 3 s (no authority) | yes | yes | not readable (prose) |
| 7 | Jam 6 s on zone eyes only | yes | yes | not readable (prose) |

### What Rungstone caught that a code-writer would not

- **Portability.** Claude wrote for STruC++ (OpenPLC v4), and that's what was tested. MatIEC (OpenPLC v3, still the common runtime) rejects 11 of the 20 programs. Rungstone's checker named the exact line for 5 of them before any compile. Nothing in his benchmark looks at this.
- **The change's footprint.** Diff states that one original logic line changed and which outputs and internal tags the change writes. That's the reviewer's question on a brownfield change, and his benchmark shows it only as a line count in the README.
- **Legacy debris carried forward.** The dead `IF FALSE` block and the unused `M_Spare_07` are in all 5 changed programs. That's correct per the change request ("change nothing else"), but a reviewer wants them listed.
- **A map before the change.** In model run (c), Understand gave line-level touch points for all 6 places the change had to reach. It also listed the stale comments in the legacy program (`R_Step` 5 undocumented; "jam > 3s" over 4 s timers) and 13 questions for the plant. None of these comments were fixed in Claude's 5 changes: the change request said "change nothing else", and the tests can't see comments.
- **Stale comments.** All 5 Level 4 programs keep interface comments that now say the opposite of the signal. The tests can't see comments. Rungstone flags one of the two, and only with a workaround.
- **An independent simulator.** Every program that Rungstone can simulate produced the same outputs as STruC++ on every scan. That's a second opinion on the compiler, which his benchmark doesn't have.

### What the code-writer benchmark catches that Rungstone does not

- **Behaviour against a machine.** His closed-loop plant model (boxes, eyes, pushers, robot) is what proves the programs work. Rungstone's simulator is open loop: inputs come from a scenario file, and here I had to borrow his recorded inputs. Rungstone can't tell whether a change meets a requirement.
- **Prose requirements.** 4 of the 7 Level 4 traps are only in meeting minutes and emails. Rungstone's scripts don't read them, and the model reads them equally well with or without the skill.
- **Test-suite strength.** He plants bugs to prove the tests can fail (Level 4: 11 of 11 caught). Rungstone's evals have no equivalent.

### Bugs found in Rungstone (concrete, with file and line)

| # | File:line | Bug | Evidence |
|---|---|---|---|
| 1 | `skills/rungstone-plc/scripts/lint.py:233` | The assignment regex only matches assignments at the start of a line. `IF c THEN x := FALSE; END_IF;` on one line is not seen, so `set_never_cleared` fires falsely. | L4 attempt 2, `MergeA`/`MergeB` (cleared at lines 485-486) |
| 2 | `lint.py:193-197` | `fb_call_conditional` (high) fires when a timer is called once in every branch of IF/ELSIF/ELSE, i.e. effectively every scan. | L1 attempt 4, `SorterJamMon` lines 22, 25, 31 |
| 3 | `lint.py:214-221` | `division_unguarded` treats a variable with a constant initialiser that is never written as an unguarded divisor. | L1 attempt 2, `MOD QUEUE_SIZE` (`QUEUE_SIZE : INT := 16`) |
| 4 | `lint.py:250-255` | `set_never_cleared` fires on the standard first-scan flag (`IF NOT init THEN init := TRUE; …`). 17 of 19 hits across the 25 programs are this pattern, and the other 2 are bug 1. **0 of 19 are real.** | every reference and 8 Claude programs |
| 5 | `skills/rungstone-plc/scripts/dependency_map.py:207-213` | `Index.resolve` doesn't strip an array subscript before the symbol lookup. Each index expression becomes its own tag, giving false `read_never_written` conflicts and open questions. | L3 legacy: 2 of 2 open questions false; L4 reference: 8 of 8 false (`q1[q1h]`, `rel[n - 1]`, `z_now[n]`, ...) |
| 6 | `dependency_map.py:944` | `competing_writers` (low) on every ST variable assigned in more than one place. That's normal in ST and buries real findings. | L3 legacy: 57 of 59 conflicts |
| 7 | `dependency_map.py:244` vs `:260` | I/O-map CSV rows are indexed as global tags (`pe_pick`), and FB interface members as `cellcontrol.pe_pick`. They're never joined, so an I/O list has no effect on IEC ST function blocks: no label checks, no wiring checks. | L4: 0 label conflicts on 6 programs; renaming the CSV rows to `CellControl.<tag>` makes them appear |
| 8 | `dependency_map.py:806` (`contradiction`) and `OPPOSITES` at `:798` | No negation handling ("box at …" vs "no box at …", "full" vs "not full") and no normally open / normally closed wiring pair. A polarity flip with the same nouns passes as agreeing. | trap 1 (`PE_Pick`) not flagged even with the workaround |
| 9 | `skills/rungstone-plc/scripts/openplc_check.py` (`check()`, from line 238) | No rule for MatIEC's strict typing (an INT expression assigned to DINT) or for an empty statement `;` in a CASE branch. Recall against real MatIEC is **5 of 13** rejections (precision 5 of 5). | L3 legacy line 724 and all 6 descendants; L2 attempt 4 line 512 |
| 10 | `dependency_map.py:529-541` (`line_of`) | Finds each token's line with a plain substring `body.find(tok)` and a per-token cursor, not the position the parser matched. `Pusher1_Extend` matches inside `Pusher1_Extended`, so line numbers (and which line is a read or a write) are wrong for any ST name that is a prefix of another. | L3 legacy: `Pusher1_Extend` writers reported at 221, 234, 360 (those lines only read `Pusher1_Extended`). The real writes are 341, 363, 598, and 341 is reported as a read. `Horn` write reported at 261, really at 603. Found by the model in run (c), confirmed by me. |

Smaller notes:

- `simulate.py` doesn't execute user-defined FB calls. This is documented, but it cost 3 of 20 programs here (64 test runs **not run**).
- `diff_exports.py` reports `tags_added: 0` in its summary while listing 7 added declarations. FB-local declarations aren't counted as tags, which reads as "nothing added".
- `parse_project.py` excluded nothing as safety logic. **(My reading: correct.)** `EStop_OK` and the guard inputs are status inputs from a safety relay, and his README says the e-stop here is "the standard PLC side only".
- Parser: **0 parse failures** on 29 files.

### What his benchmark has that Rungstone lacks

| His benchmark | Rungstone today |
|---|---|
| Closed-loop plant model per level, in ST, compiled with the program | Open-loop simulator; scenarios are hand-written input timelines |
| Frozen acceptance tests (git tags + SHA-256 hashes) and a reference that passes 100% | `evals/*/evals.json` with prose expectations; no frozen scored suite |
| Mutation check proving the tests can fail | none |
| Public scoreboard per level: pass rate, program length, time and cost per run | none published |
| Real compiler in the loop (STruC++ → C++ → run) | `openplc_check.py` is static; MatIEC compile is a dev-only Docker script |
| Isolation evidence (the model's own context report) | none |
| Stress tests (39,000 random boxes) and demo traces for a video | none |
| A README that opens with one result table and a short limits section | Long README, no headline number |
