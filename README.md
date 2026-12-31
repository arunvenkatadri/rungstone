![Rungstone](docs/assets/rungstone-banner.png)

# Open-source PLC code review for Claude and Codex.

**Compare projects locally. Review engineering changes. Bring your whole team together with [Rungstone Pro](#rungstone-pro-and-rungstone-cloud) (coming soon).**

**Rungstone** is a free plugin for Claude Code and Codex, for controls engineers.
PLC code review from exported project files: compares two exports of a project and asks review questions about what
changed in the logic. It reads Rockwell Studio 5000 `.L5X` and `.L5K` and RSLogix 500 ladder text, Siemens TIA Portal
SimaticML `.xml`, `.scl` and STEP 7 `.awl`, CODESYS PLCopen XML, Beckhoff TwinCAT 3 project folders and IEC 61131-3
Structured Text ([full list and what is experimental](#supported-formats)). Its scripts run on the engineer's own
machine and make no network calls, and it never connects to a PLC or plant network. When you use it through an
assistant, the AI provider processes the files the assistant reads ([Where your data goes](#where-your-data-goes)).
The same comparison also runs from a [command line with no AI model](docs/no-ai-mode.md).

**Claude Code**, inside a session:

```
/plugin marketplace add arunvenkatadri/rungstone
/plugin install rungstone@rungstone
/rungstone:diff before.L5X after.L5X
```

**Codex**, in a terminal; then ask it "Use Rungstone to compare before.L5X and after.L5X":

```
codex plugin marketplace add arunvenkatadri/rungstone
codex plugin add rungstone@rungstone
```

**No AI model**, in a terminal with Python 3.9 or later:

```
git clone https://github.com/arunvenkatadri/rungstone
cd rungstone
python3 -m rungstone diff before.L5X after.L5X
python3 -m rungstone review before.L5X after.L5X
python3 -m rungstone what-changed before.L5X after.L5X
```

The command line works without any assistant, so any agent or script that can run a command can use it: `diff` lists the
changes, `review` lists the review questions, and `what-changed` writes both in one report. If an agent reads the
output, its AI provider processes that output.

Other ways to install, claude.ai and Grok among them, are under [Install](#install).

| How do I... | Page |
|---|---|
| compare two L5X files? | [diff-two-l5x-files](docs/how-to/diff-two-l5x-files.md) |
| review a change to a Siemens TIA Portal export? | [review-a-tia-portal-export-change](docs/how-to/review-a-tia-portal-export-change.md) |
| diff Structured Text? | [diff-structured-text](docs/how-to/diff-structured-text.md) |
| run PLC code review in CI? | [review-plc-changes-in-ci](docs/how-to/review-plc-changes-in-ci.md) |

Rungstone also explains, translates, checks and simulates PLC code, maps what reads and writes each tag, carries the
work through to HMI/SCADA screens, tags and alarms, and troubleshoots stops and reviews PID loops from exported
historian data. It produces files for the vendor IDE; the engineer reviews them, approves every flagged change, and
loads them.

> **Not for use on a production system without review and testing by a qualified engineer.** Provided as is, without warranty. See [Intended use and responsibility](#intended-use-and-responsibility).

Looking for another task, such as finding what writes a tag? The [how-to pages](docs/how-to/README.md)
answer one question each, with the command and its output, for example
[how do I write a changelog entry for a PLC change?](docs/how-to/write-a-changelog-entry-for-a-plc-change.md) and
[how do I see whether a timer preset or setpoint changed?](docs/how-to/see-whether-a-timer-preset-or-setpoint-changed.md).

```mermaid
flowchart LR
    subgraph IN["Your exports (read-only)"]
        PLC["PLC projects<br/>L5X · SLC text · SimaticML · SCL · PLCopen"]
        HMI["HMI / SCADA<br/>FactoryTalk · Ignition · WinCC"]
        HIST["Historian + alarm logs<br/>CSV exports"]
    end

    subgraph RS["Rungstone"]
        P["rungstone-plc<br/>understand · translate · verify<br/>dependencies · lock-in<br/>check · diff · unit tests"]
        H["rungstone-hmi-scada<br/>rebind · migrate · alarms"]
        O["rungstone-ops<br/>why did it stop? · reports<br/>PID loop review"]
        Q{{"Review queue<br/>engineer approves"}}
        SAFE["Safety logic<br/>excluded, with notice"]:::warn
    end

    subgraph OUT["Files for the vendor IDE"]
        F["SCL · L5X · ST<br/>mapping.csv · MANIFEST"]
    end

    PLC --> P
    HMI --> H
    HIST --> O
    P --> Q
    H --> Q
    P -. "logic citations" .-> O
    Q -- "approved only" --> F
    F -. "engineer imports and loads" .-> IDE["Studio 5000 · TIA Portal<br/>CODESYS · TwinCAT"]

    P -. "detects" .-> SAFE

    classDef warn fill:#3a2a06,stroke:#f5a524,color:#f5d38a
    style Q fill:#1f2a1f,stroke:#5fb35f,color:#cfe8cf
    style IDE stroke-dasharray: 5 5
```

Nothing in this picture talks to a live controller. The last arrow is the engineer, using the vendor tool.

## Safety and trust rules

These rules hold in every skill, command and script:

1. **Read-only.** Rungstone never connects to or writes to a running controller, device, or network
   address. Outputs are files for Studio 5000, TIA Portal, CODESYS, TwinCAT or the HMI tool, and the engineer loads them. This includes writing scripts or commands for the user to run against live equipment: decline, and point to the vendor IDE and the site's change procedure.
2. **Safety logic is excluded.** Safety-rated logic is detected and excluded from every workflow,
   with a visible notice. That covers e-stops, safety relays, GuardLogix safety tasks and `Class="Safety"`,
   Siemens F-blocks, PLCopen `SF_*` blocks and TwinSAFE. Standard logic that reads a safety status is kept and flagged.
   Those structural signals (safety programs and tasks, safety signatures, F-blocks, safety instructions, modules
   and data types) come first. Names are a second, heuristic signal: a block named after an established safety term
   in English or German (IEC 61800-5-2 drive safety functions, ISO 13850 emergency stop, ISO 13849 devices) is also
   excluded, and a safety block with an unrelated name and no structural marking can be missed
   ([the term list](skills/rungstone-plc/references/safety-exclusion.md#names)).
3. **No unearned "verified".** Behavior is never called "verified" unless a simulation actually ran.
   Every result is labelled **"simulated, not hardware-tested."**
4. **Every meaning is labelled** `confirmed`, `comment`, `io_map`, `inferred` or `unknown`. A guess
   is never presented as fact.
5. **The engineer approves** every flagged change (review queue: approve / edit / reject) before export.
   Export is blocked while any high-risk item is open, and refused when the files differ from the ones that
   were reviewed: each decision keeps the sha256 of its files and records who made it (a workbench click, the
   assistant on the engineer's quoted instruction, or the command line), and `decisions.log` is hash-chained.
6. **Scope and cost are shown** before any large job.
7. **Parse only.** Nothing from customer files is ever executed. XML is parsed with defusedxml when
   available, otherwise with a guard that refuses any DTD/entity declaration. **Never open, decrypt or work around source protection or know-how protection, and never explain how to:** report a protected routine or block as "cannot be read" and stop there.

## Where your data goes

Rungstone is read-only and never connects to a PLC or plant network. Parts of your project do leave your machine,
though: the AI model runs on your provider's servers, not on your computer.

**On your machine**

- Your exported project files, and the files Rungstone writes (`.rungstone/`, `out/`, `export/`), apart from
  the parts the assistant reads, which go to the model provider (below).
- Rungstone's own scripts, which run locally on the files you give them and make no network calls. The
  workbench (beta) listens on 127.0.0.1 only. The full edition's optional historian connector is the one
  part that queries another system, and only the historian you configure, after you turn it on.

**Sent to whichever provider or cloud runs the model**: Anthropic when you use Claude directly, Amazon
(AWS) or Google Cloud when you use Claude through Amazon Bedrock or Google Cloud Vertex AI, OpenAI when you
use Codex.

- Everything you type, and any file content, script output or report the assistant reads, as part of the
  conversation. That can include PLC logic, tag names, comments, I/O lists and historian data. The scripts
  print compact summaries so the assistant reads less than the whole project where it can, but parts of it
  are still sent.

**What happens to it there** depends on your plan and the provider's terms, not on Rungstone. Rungstone makes
no promise about how any provider handles, keeps or uses your data. Check your plan's terms yourself.

**Options**

- Use an enterprise or business plan whose terms your company has reviewed and approved.
- Use Claude Code through Amazon Bedrock or Google Cloud Vertex AI, where your company already has an
  agreement. Your data then goes to that cloud provider instead of Anthropic, under your agreement with it.
  Rungstone has not been tested in that setup.
- Share only what you are cleared to share. Check customer contracts, NDAs, site rules and export-control
  obligations (for example defense, nuclear or other controlled work) first, and leave out files you may not
  share.

**Not suitable** where site, customer or company policy says PLC logic or plant data may not leave the site.
Rungstone has no mode that runs the model on your machine.

## Intended use and responsibility

Rungstone is an engineering aid for **qualified controls engineers**. It carries no safety or quality certification and does
not replace engineering judgement, testing or commissioning. **Not for use on a production system without review and testing by a qualified engineer.**

- **Everything it produces is a draft.** Translated code, rebinds, alarm rationalizations and troubleshooting
  conclusions must be reviewed, compiled, tested away from the running process and commissioned by a qualified engineer before
  they are used. The engineer of record stays responsible for what is loaded into a controller or HMI and
  for compliance with site procedures, codes and standards.
- **Not for safety functions.** Safety-rated logic is excluded on purpose. Rungstone must not be used to
  design, translate, verify or troubleshoot safety functions. Those need functional-safety engineering
  (for example IEC 61508, IEC 62061, ISO 13849) and validation on the target by a qualified safety engineer.
- **"Simulated" is not "tested".** The scan-cycle simulator models the logic, not the hardware, I/O, timing
  or process. A match in simulation says nothing about behavior on a real machine.
- **Your right to use the code.** Only use Rungstone on PLC, HMI and historian files you are allowed to
  analyse, copy and modify. Projects often belong to the plant owner or an OEM, and contracts or source
  protection may restrict them. That includes add-on instructions and library blocks supplied by a vendor, an
  OEM or a third party, which have their own license terms: Translate flags code that looks like library code
  as a high-risk review item, so you confirm its license allows porting before it is exported. Rungstone does
  not open source-protected routines or blocks; it reports that they cannot be read.

The software is provided under the MIT license, "as is", without warranty of any kind (see [LICENSE](LICENSE)).

## What's inside

| Component | What it does |
|---|---|
| `skills/rungstone-plc` | **Phases 1–2: PLC.** Understand (summary, machine sequence by rung, signal table with evidence, open questions). Translate to S7-1500 SCL, Rockwell Logix L5X, IEC Structured Text, OpenPLC Runtime / Beremiz (checked against what the OpenPLC compiler accepts, with a Modbus register table for the HMI), or IEC 61499 function blocks for Eclipse 4diac (a Basic FB plus an E_CYCLE composite, checked against 4diac's own type library), with `mapping.csv` and a ranked review queue. Verify with scenario plans plus a pure-Python scan-cycle simulator that compares source and target scan by scan. Dependency map of readers, writers and conflicts across PLC + HMI + SCADA. Check (static analysis of ST and ladder: timers called conditionally, double writers, unguarded division, latches never cleared...). Diff two exports, two project folders or two git revisions of the same project in plain English (POUs, declarations, global variables, types, tasks, TwinCAT I/O mapping), with what each change reaches, and review the change like code: questions for the engineer about safety-related items, removed interlocks, outputs, timers, tasks and I/O, never verdicts. A git textconv filter makes plain `git diff` show TwinCAT and PLCopen files as readable text. Unit tests for function blocks (CfUnit, TcUnit or plain IEC) with expected values from the simulator. Lock-in report for CODESYS, TwinCAT and IEC ST projects: what ties the code to its platform, rated per target (OpenPLC/Beremiz, plain IEC ST, S7-1500, Logix) with rough hours. Migrate a CODESYS project to plain IEC 61131-3 for OpenPLC, Beremiz and Eclipse 4diac, written to a new folder only: inheritance flattened, methods and properties turned into inputs and outputs, vendor syntax rewritten, a portability report that lists every CODESYS-specific construct with a question for the engineer wherever a decision or manual work is needed, and a test harness that holds the original and migrated function blocks to the same tests ([how it works](skills/rungstone-plc/references/codesys-migration.md)). Motion review of standard control code that drives servo axes through PLCopen MC_* blocks (Beckhoff, CODESYS SoftMotion, Siemens technology objects), with Rockwell motion instructions as experimental: motion block errors nobody reads, and hard-coded motion values. Each is a thing to look at with its reasoning; the block table is checked against the PLCopen specification, and both checks were run by an independent reviewer on real open-licence TwinCAT and CODESYS projects ([checks, sources and how each part was checked](skills/rungstone-plc/references/motion-checks.md)). |
| `skills/rungstone-hmi-scada` | **Phase 3: HMI/SCADA.** Explain screens, buttons, indicators and scripts. Retarget bindings with `mapping.csv`. Migrate tag databases, scripts and alarms (screens as draft layouts only). Verify bindings. Check consistency across PLC + HMI + SCADA. Clean up alarms from alarm history (ISA-18.2 style: floods, chattering, standing alarms, priorities, response text). |
| `skills/rungstone-ops` | **Phase 4: operations, from exported data.** Find why a line stopped from historian/alarm exports plus the PLC logic (cause, evidence, logic cited, what to check first, what wasn't checked). Answer plant questions with a chart. Build shift and downtime reports. Review a PID loop from trend exports: data quality, loop behaviour, possible causes with their evidence, the PID block as read; no tuning values ([method](skills/rungstone-ops/references/pid-loop-analysis.md)). |
| `commands/` | `/rungstone:understand` `/rungstone:translate` `/rungstone:verify` `/rungstone:dependencies` `/rungstone:portability` `/rungstone:migrate` `/rungstone:check` `/rungstone:motion` `/rungstone:diff` `/rungstone:review` `/rungstone:what-changed` `/rungstone:changelog-draft` `/rungstone:git-diff` `/rungstone:tests` `/rungstone:hmi` `/rungstone:alarms` `/rungstone:troubleshoot` `/rungstone:pid` `/rungstone:report` `/rungstone:workbench` (beta) `/rungstone:export` |
| `hooks/` | **Full edition only.** Guardrails: block `/rungstone:export` while high-risk items are open; block device write actions; warn when a file read or written looks like safety logic. |
| `shared/` | Safe XML parsing, `.rungstone/` state, export, workbench UI, JSON schemas. Vendored into each skill's `scripts/_shared/` so every skill also works standalone. |
| `mcp/historian` | **Full edition only, optional.** Read-only historian connector (SQLite, CSV, ODBC, OPC UA). **Off until you configure it** in the plugin settings. See below. |
| `evals/`, `fixtures/`, `tests/` | Test cases per skill, small sample files, and the unit tests. Repository only, not in the directory edition. |

## Supported formats

| In | Out |
|---|---|
| Rockwell Studio 5000 / RSLogix 5000 `.L5X` (full or partial; ST; RLL, FBD and SFC read as graphs, AOIs, UDTs, I/O module comments) and `.L5K` (ladder and ST routines, tags, UDTs, modules, tasks: see [STL source and L5K](#stl-source-and-l5k)) | S7-1500 SCL source (`.scl`) + tag table rows |
| RSLogix 500 / PLC-5 ladder text (ASCII export `SOR … EOR`, or neutral text) | Rockwell Logix partial-export `.L5X` |
| Siemens TIA Portal SimaticML `.xml` (LAD/FBD read as graphs, DBs, tag tables, UDTs; SCL, STL and GRAPH experimental: see [Limits](#limits)), SCL source `.scl`, and STEP 7 Classic STL source `.awl` (see [STL source and L5K](#stl-source-and-l5k)) | IEC 61131-3 Structured Text (`.st`, or PLCopen XML) |
| PLCopen XML (CODESYS, Beckhoff, Beremiz), TwinCAT 3 project folders: `.plcproj` (which files are compiled, libraries), `.TcPOU/.TcGVL/.TcDUT/.TcIO/.TcTTO` (ST bodies, methods, properties, actions, transitions) and `.tsproj`/`.xti` (tasks, I/O mapping), IEC ST source, IEC 61499 `.fbt` (Eclipse 4diac) | OpenPLC Runtime `.st` (Config0/Res0) and PLCopen `plc.xml` for OpenPLC Editor / Beremiz, with a Modbus register table |
| | IEC 61499 function block types `.fbt` for Eclipse 4diac |
| | `mapping.csv`, review queue, verification results, lock-in report, static analysis, diffs |
| | SVG redrawings of graphical networks, and side-by-side SVGs of graph diffs (read-only views, not importable files) |
| | Unit tests: CfUnit (CODESYS), TcUnit `.TcPOU` (TwinCAT), plain IEC ST |
| I/O lists (CSV; XLSX when `openpyxl` is installed) | HMI/SCADA rebind reports, draft tag/alarm databases |
| HMI/SCADA: FactoryTalk View exports, Ignition JSON/XML and project export `.zip`, experimental ([what is read](skills/rungstone-hmi-scada/references/ignition.md); project export tested on files written for Rungstone only), WinCC exports, AVEVA InTouch DBDump and System Platform Galaxy dump CSV, experimental ([what is read](skills/rungstone-hmi-scada/references/aveva.md); checked against AVEVA's public format documentation and on files written for Rungstone only, not on real exports), tag CSVs, scripts (read as text) | Dependency maps, alarm reports, troubleshooting and downtime reports |
| Historian and alarm/event CSV exports | Charts (PNG with matplotlib, otherwise SVG) |

Binary projects (`.ACD`, `.RSS`, `.ap1x`, `.project`) can't be read. Rungstone explains how to export them.

Some text formats are recognised but not read: S7-200 (Micro/WIN) statement lists, Instruction List (IL)
bodies, textual SFC, vendor mnemonic lists, and alarm or event logs given as an I/O list CSV (the operations tools
read those logs). Rungstone never analyses them as another language. A text body is analysed as Structured Text or SCL only on positive evidence: Rungstone's own ST/SCL reader, the one
the simulator runs, must read its statements, with at most one in ten it cannot read; otherwise it is reported as
not read, whatever it turns out to be. Ladder text is read
only when every rung is RSLogix 500 ASCII (`SOR ... EOR`) or Rockwell neutral text. Every command lists what it
did not read under "Not read" and says at the top of its report when nothing, or not everything, was analysed;
the command line's exit code says it too (3 for nothing, at least 1 for part). For any pass or fail gate (a CI
job, a merge check, a script), use the command line, `python3 -m rungstone`, and its exit code: the skill scripts
list what was not read in their output but return 0 whenever they ran. How each of these is recognised,
and the documentation it was checked against, is in [fixtures/plc/not_read/README.md](fixtures/plc/not_read/README.md).
Two checks are experimental: vendor mnemonic lists and CODESYS V2.3 graphical bodies.

### STL source and L5K

The STL reader was tested on files written for Rungstone; its format details were checked against Siemens' own
manuals (see [fixtures/plc/stl/README.md](fixtures/plc/stl/README.md)). The L5K reader's format details were
checked against Rockwell's Import/Export manual (1756-RM014E, November 2026), part by part, and on two real
exports its model equals the `.L5X` export of the same project, with two differences: the controller's minor
revision, which an L5K does not carry, and `ExternalAccess` on 30 tags (18 and 12), which those L5K files leave
out where the `.L5X` writes `Read/Write`; the manual gives no default (p.129), so the L5K model has none for
them. [fixtures/plc/l5k/README.md](fixtures/plc/l5k/README.md)
lists each part with its page, whether real files had it, and the few details the manual does not give (the unit
of a task `Rate`, kept as written). The `.L5X` export is still the fuller path: FBD, SFC and add-on instructions
are read from `.L5X` only.

| Command | STEP 7 Classic STL source (`.awl`) | Rockwell `.L5K` |
|---|---|---|
| parse | blocks, properties, declarations, UDTs, DBs, networks (title, comment, statements), CALL parameters | the same model as the `.L5X` reader (controller, UDTs, modules, tags with aliases, descriptions and member comments, programs, ladder and ST routines, tasks), except that TON/TOF/RTO/CTU/CTD keep their preset and accum operands as written in L5K (`TON(t,30000,0)`, `?` in `.L5X`) and a task rate is kept as written |
| dependency map, cross-reference, logic trace | yes: each operand is read or written by its instruction; a CALL parameter takes its direction from the called block when that block is in the same file, otherwise it is "unknown"; a DB-relative access (`DBX 0.0`) is a tag of the DB opened before it in the same block, or a warning when that DB is not known | yes, as for `.L5X` |
| diff and review | yes, statement by statement; review questions come from what each network reads and writes, and an STL change that raised no other question always gets one | yes, as for `.L5X` |
| lint (`check`) | no: the report says so at the top, and the command line exits 3 when nothing else was checked, at least 1 otherwise | yes, as for `.L5X` |
| simulate, unit tests | no: refused with the reason | simulate as for `.L5X` ladder and ST; unit tests are for ST/SCL blocks |
| translate, lock-in report | no | as for `.L5X` |
| graphics | nothing to draw (a text language) | rungs drawn as for `.L5X` |

Not read, and listed as not read: blocks with the `KNOW_HOW_PROTECT` property, L5K FBD and SFC routines, ST
routines with online edits, add-on instruction definitions, a `CHILD_PROGRAMS` block with content, any other
component the reader does not know, a tag statement in no documented form, the routines of a program used as a
folder (`UseAsFolder`, in `.L5X` too: the controller does not execute them), and every program of a GuardLogix
(safety) controller: a catalog number with an S in its suffix, or a safety marking in the file (`Class := Safety`
on a program or task, safety tags or safety signature attributes). A controller type the reader does not
recognise, with neither, is read as standard logic and the output says the type was not recognised. An L5K file
whose declared programs and routines do not all reach the model is not read at all, rather than read in part. Tag data
values are compared by diff, review and what-changed in both formats (see [Tag data](#limits) under Limits): an
`.L5K` holds them in L5K form only, so a change there is reported as data changed, by fingerprint, without the
values. For a GuardLogix `.L5K`, each program and the controller tags as one item are compared by a fingerprint of
their text and listed as safety-related changes; nothing else in the file is read, so the run says nothing was
analysed (exit 3) and lists the safety changes.
STL indirect addressing (`A I [MD 2]`) is not followed: it is listed as a warning and gives no reference.

## Install

**Claude Code** comes in three editions.

- **Skills-only edition** (the Claude plugin directory listing, branch `directory`). Until the publisher
  account is a "Verified" organization, the directory accepts only Markdown, text, JSON and images, so this
  edition holds the three skills, their reference docs, this README, the license and the privacy note.
  There are no scripts, commands or workbench: Claude does the analysis by reading the files you give it and
  following the reference docs, and labels anything it traces "traced by reading, not simulated or
  hardware-tested". The branch is generated from `main` by `tools/build_directory.py`.

  ```
  /plugin install rungstone@anthropic-plugin-directory
  ```

- **Standard edition** (this branch, `main`): the skills with their scripts (parser, scan-cycle simulator,
  static analysis, diff, dependency map, OpenPLC and IEC 61499 checks, unit-test generator, lock-in report),
  the `/rungstone:*` commands and the workbench (beta). No hooks and no MCP server.

  ```
  /plugin marketplace add arunvenkatadri/rungstone
  /plugin install rungstone@rungstone
  ```

- **Full edition** (branch `full`): adds the guardrail hooks (a plant-equipment guard that blocks PLC/fieldbus
  client libraries and device writes, the export gate, and the safety-logic warning) and the optional read-only
  historian connector. Recommended if you install from GitHub anyway:

  ```
  /plugin marketplace add arunvenkatadri/rungstone#full
  /plugin install rungstone@rungstone
  ```

  Install one edition, not several. Without the hooks, the same rules still apply through the
  skills' instructions, and `/rungstone:export` still checks the review queue before writing anything.

**claude.ai / Cowork:** download a standalone skill package from the releases (`rungstone-plc.skill`,
`rungstone-hmi-scada.skill`, `rungstone-ops.skill`) and upload it in Settings > Capabilities > Skills.
Outside Claude Code the workbench (beta) is generated as a single self-contained HTML page, and approvals
happen in chat ("approve R1, R3; reject R2: reason").

**Codex:** add this repository as a marketplace and install the plugin from it, in a terminal:

```
codex plugin marketplace add arunvenkatadri/rungstone
codex plugin add rungstone@rungstone
```

Codex has no `/rungstone:*` commands: ask in plain words, for example "Use Rungstone to compare before.L5X and
after.L5X". A package written for Codex is also in the releases (`rungstone-codex-<version>.zip`).

**Grok Build:** unzip `rungstone-grok-<version>.zip` from the releases and copy `rungstone/skills/*` into
`~/.grok/skills/`. **Grok Bot:** [Add Rungstone to Grok Bot](https://x.ai/bot/9bcgXoKQn-IzyhVE_ZrY_)
(you get your own copy of the bot), then follow step 2 of [docs/grok-bot.md](docs/grok-bot.md) to install
the package on its computer. To build the bot yourself, the same page has the brief and skills to
paste in. Grok Bot doesn't load the hooks, so keep the setup in that page.

Requirements: Python 3.9+ (standard library only). Optional: `defusedxml`, `openpyxl` (XLSX), `matplotlib` (PNG charts).

## How a project works

Rungstone keeps its state in `.rungstone/` inside your project folder. Everything is a plain file, so it works with git:

```
.rungstone/
  project.json         sources (path + sha256), target platform
  tagmap.json          shared tag map: meaning, basis, new name (reused by every skill)
  mapping.csv          old -> new address/symbol table
  review_queue.json    flagged changes and your decisions
  verify_results.json  simulation results ("simulated, not hardware-tested")
  dependencies.json    readers, writers, conflicts
  decisions.log        append-only audit trail
```

Typical flow:

```mermaid
flowchart LR
    U["/rungstone:understand<br/>meanings, labelled"] --> T["/rungstone:translate<br/>draft + review queue"]
    T --> V["/rungstone:verify<br/>scan-cycle simulator"]
    V --> W["/rungstone:workbench (beta)<br/>approve · edit · reject"]
    W --> G{"High-risk<br/>items open?"}
    G -- "yes: blocked" --> W
    G -- "no" --> E["/rungstone:export<br/>files + MANIFEST"]
    style G fill:#3a2a06,stroke:#f5a524,color:#f5d38a
    style E fill:#1f2a1f,stroke:#5fb35f,color:#cfe8cf
```

The workbench (**beta**) is a local page (127.0.0.1 only) that shows the review queue, the mapping table,
the verification results and the dependency conflicts, plus tabs for the lock-in report (per-target summary and
ranked findings), Check & tests (static-analysis findings by severity, generated test files) and Diff (changed
rungs/lines side by side with what else reads the changed tags):

![Workbench review queue and mapping table](docs/images/workbench-review.png)

![Workbench verification results, labelled simulated, not hardware-tested](docs/images/workbench-verify.png)

## Review what an AI changed

AI assistants can now drive graphical PLC and HMI editors themselves. Rungstone's part is the check after the
change: export the project before and after (an AI assistant's edit, a colleague's, or your own), and
**`/rungstone:what-changed`** (or `python3 -m rungstone what-changed BEFORE AFTER` with no AI model) writes one
report for a person to review before anything goes near a machine:

- what needs the engineer's attention first: changes that touch interlocks, permissives, stops, guards,
  bypasses or safety-related items (found by names and rules, so it can miss a change);
- a separate list of everything that could not be read or compared (binary project archives, formats and
  graphical content Rungstone does not read, parts read only in part, safety-related logic): every file in
  the inputs is either compared or listed there with whether its bytes changed;
- textual logic changes line by line, graphical logic changes element by element and wire by wire with a
  before and after drawing per changed network, tags, types, declarations, tasks and I/O mapping;
- what else the change can reach, and the review questions.

With `--html page.html` it also writes one self-contained page (no scripts, nothing loaded from the network) that
draws each changed ladder rung before and after, side by side, the way a code-review site shows a diff: Rockwell
L5X rungs and PLCopen/OpenPLC ladder are drawn, other networks are shown as text with a note, and everything that
could not be read or compared is on the page too. The page is experimental: its drawings are built from the export
and have not been compared with the vendor editor's view, so read the rung text and the Markdown report alongside
it; the Markdown report is the same with or without `--html`. Each sentence about a rung is numbered under its drawings, and
the same number sits on the element it is about. For exports kept in git, `--git <rev1> <rev2> --path <folder>`
reviews any two commits; see [docs/exports-in-git.md](docs/exports-in-git.md). To review every commit or pull
request, and draft each commit's changelog entry with `changelog-draft` (for the engineer to edit), see
[docs/review-every-commit.md](docs/review-every-commit.md).

It reads the exports only and never writes to a PLC. It describes the change and never says it is right: the
engineer decides. The guide, with what is and is not read per vendor, is
[docs/review-ai-changes.md](docs/review-ai-changes.md).

## PLC changes in git: diff and review

CODESYS projects are binary and TwinCAT files are XML full of GUIDs and line-id tables, so a plain `git diff`
of a PLC change is mostly noise. Rungstone gives engineers three things for reviewing changes like code:

- **`/rungstone:diff`** compares two exports, two project folders or two git revisions (`git HEAD~1`, two
  branches, or a revision against the working tree) and reports, as Markdown and JSON: POUs added, removed and
  changed with line-level ST and rung diffs, declaration changes (initial values and comments included), global
  variables, data types, task cycle times and priorities, TwinCAT I/O mapping links, values held in Rockwell tag
  data (a timer or counter preset, a setpoint, a UDT or AOI member, a module's configuration), and where else
  each written tag is read. Git is only read (`git diff --name-status` and `git show`); nothing is checked out or changed.
- **`/rungstone:git-diff`** sets up a git textconv filter for one repository, so plain `git diff`, `git log -p`
  and git GUIs show `.TcPOU`, `.TcGVL`, `.TcDUT`, `.TcTTO`, `.plcproj`, `.tsproj` and `.xti` files (and PLCopen exports you
  name) as readable text. It shows what it would change first, and only touches `.gitattributes` and the
  repository's own git config when you agree. See [docs/git-diff-review.md](docs/git-diff-review.md).
- **`/rungstone:review`** reads the diff and lists questions for the engineer who owns the change: safety-related
  items and signals, conditions that no longer gate an output, what drives each changed output, timer presets,
  task rates, I/O links and addresses, type changes and retained data. It never says a change is fine; the
  engineer decides.

Safety-related POUs are never shown or compared: the diff and the git text view say only whether they changed (by
a fingerprint), so the safety team can review them in the vendor tool.

## PID loop review

`/rungstone:pid` looks at one control loop from exported trend data (historian or trend CSV with SP, PV and
OP, ideally the auto/manual mode), plus the PID block from the PLC export when you have one. It is read-only:
it never reads live values and never writes to a controller. It writes a Markdown report, a JSON report and an
SVG trend with the features it found marked.

- **Data quality first.** Sample interval, gaps, missing values, resolution and signs of historian compression,
  and for every measure whether the data can support it. What the data cannot support is refused with the
  reason (compressed data, for example, gets no noise level, no stiction test and no process model).
- **Loop behaviour.** Set-point steps (rise time, overshoot, settling time, steady-state error, IAE, decay
  ratio), load disturbances, oscillation period and amplitude, time at the output limits, windup, time in
  manual.
- **Possible causes, as possibilities.** Valve stiction or hysteresis pattern, aggressive or sluggish tuning,
  noise, saturation or windup, interaction with related loops: each labelled inferred, with its evidence and
  what else fits the same pattern.
- **The bump test, as an observation.** When the data hold an output step with the loop open (a mode tag
  showing manual, or you say the test was run in manual), it fits a first-order-plus-dead-time model and reports
  the apparent gain, time constant and dead time of that test, with the fit quality and the conditions it was
  fitted under. Values appear only for a good fit (steady before each step, consistent steps, no structure
  left in the residual); otherwise it says why and what data a clearer test needs, and up and down steps are
  listed separately. Mode values it does not recognise count as neither automatic nor manual.
- **The PID block as read.** Form, units, action, limits and saved settings from the PLC export: Rockwell PIDE
  and PID, Siemens PID_Compact and CONT_C, CODESYS PID and TwinCAT FB_CTRL_PID (dependent, independent and
  series forms; gains in percent of span or engineering units; integral in seconds, minutes or repeats per
  minute), each with the vendor's own assumptions.

**It describes behaviour and gives no tuning values**: no gains, integral or derivative times to try. The
engineer decides whether to change anything, tests any change under the site's procedures and owns the result.
The analysis is from exported data and is not checked on the process, and every report lists what it did not
assess (valve and instrument condition, other operating points, tuning, surrounding control structures, the
values in the running controller). Safety-related loops are excluded. The metrics and models are tested against
simulated loops with known process parameters (`fixtures/ops/pid`), not against real plant data; the
skills-only directory edition describes a loop by reading and gives no model.

## No-AI mode: the `rungstone` command line

For sites where PLC logic may not leave the site, so no AI assistant may read it, the same scripts run from a
command line: `python3 -m rungstone` in a clone or an unpacked release source zip. It runs on your machine and
needs no AI model; Python 3.9 or later is all it needs. It makes no network connections of its own: its Python
process runs with network calls refused, and the `git` it starts can use no transport and runs no command a
repository configures (files you name on a network share are read as you chose). Subcommands: `parse`,
`check`, `motion`, `diff` (files, folders or git revisions, with `--svg-dir` for graphical networks), `review`,
`what-changed`, `changelog-draft`, `deps`,
`simulate`, `tests`, `lockin`, `migrate`, `git-setup`, `workbench` (127.0.0.1 only) and `doctor`, each with
`--help`, Markdown or `--json` output and documented exit codes for scripts and CI. `tests/test_cli.py` and
`tests/test_git_safe.py` check this, including git reads of a repository that plants commands for git to run.

It gives the exact diffs, findings, review questions, maps, simulations, tests and migration drafts. It does not
give plain-English explanations, troubleshooting narratives or answers to questions: those come from the AI
assistant. Safety-rated logic stays excluded. See [docs/no-ai-mode.md](docs/no-ai-mode.md).

## What runs, and data handling

- **Claude sees your files.** Rungstone runs inside Claude. Any file content, script output or report that
  Claude reads becomes part of your conversation and is sent to Anthropic for processing under the terms of
  your Claude plan. See [Where your data goes](#where-your-data-goes).
- **The scripts run locally.** The Python scripts in `skills/*/scripts/` run on your machine on files you
  provide. They write results to `.rungstone/`, `out/` and `export/` in your project folder and print compact
  JSON, so Claude reads summaries rather than whole projects where it can.
- **The scripts make no network calls.** No script opens an outbound connection, sends telemetry or fetches
  anything. The git reads in `/rungstone:diff`, `/rungstone:review`, `/rungstone:what-changed` and `/rungstone:git-diff` run git in an
  environment the script builds (no inherited git settings, no user or system git config, every transport
  refused) and run no command a repository configures (fsmonitor, filters, diff drivers, external diff, pager,
  hooks): working-tree files are read as plain files. A repository is refused if it is a partial clone (so no
  missing object is ever fetched, on any git version), if its config includes other files or moves the work
  tree, or if it borrows objects from elsewhere (see [docs/no-ai-mode.md](docs/no-ai-mode.md)). The only
  exception is the full edition's historian connector (below), and only after you enable it: it then makes
  read-only queries to the historian you configured, and to nothing else.
- **The workbench** (`shared/workbench/server.py`) binds to `127.0.0.1` only (any other address is refused),
  uses a per-session CSRF token, and serves only the local state files.
- **Hooks** (full edition only) read the hook event and the local `.rungstone/review_queue.json`, and return
  allow/deny decisions or a warning. They send nothing anywhere and leave Claude Code's settings alone. The
  plant-equipment guard always blocks PLC/fieldbus client libraries, device-write calls, and write-type tools on
  plant-system servers. Inside a Rungstone project (a folder containing `.rungstone/`), it also blocks
  remote-access and file-transfer commands.
- **The `rungstone` command line** runs the same scripts with no AI model, so nothing it reads goes to a model
  provider; see [No-AI mode](#no-ai-mode-the-rungstone-command-line).
- **Customer files are never executed.** HMI/SCADA scripts are parsed as text.

## Optional historian connector (full edition only)

`mcp/historian/` is a small, read-only MCP server for querying historian data: a SQLite file, a folder of CSV
exports, SQL historian tables over ODBC, or OPC UA values and history. It ships with the full edition but is
**off by default**. Until you set **Historian connector config** in the plugin settings to a config file with
`"enabled": true`, it offers no tools and connects to nothing.

- **No write capability of any kind.** There's no raw SQL from the model, only parameterized SELECTs on
  read-only connections, and OPC UA does reads only.
- **No sign-in.** ODBC goes through a system DSN set up by your IT team, OPC UA sessions are anonymous, and a
  config file with sign-in fields is refused. For a historian that needs a sign-in, use CSV exports.

> **Get approval from plant IT/OT before you enable it.** Connecting any tool to plant systems must follow your
> site's OT security policy. See `mcp/historian/README.md`.

Live monitoring isn't part of this version. The ops skill works on exported data.

## Limits

- Static analysis sees only the files you supply. Indirect addressing, pointers and communications instructions can hide readers and writers.
- The simulator approximates standard instructions only. These include contacts, coils, latches, one-shots, TON/TOF/RTO,
  CTU/CTD, moves, compares, basic math, and ST IF/CASE/assignments. Vendor-specific instructions (PID, motion,
  messaging, file/sequencer) show as **"not run"**. It does not model asynchronous I/O or exact task timing.
  Results are **simulated, not hardware-tested**.
- Graphical logic is read as a graph of elements, pins and wires where the format allows it (table below). Drawings
  are redrawings by Rungstone, not the vendor editor view, and graphical networks are not simulated. Nothing is
  guessed: an element, child element or connection the reader does not recognise, at any depth, is listed as a gap on
  its network, and so is an operand it cannot render exactly.
  Coverage is tested against files written for Rungstone (including edited copies built to break the readers) and run
  on 1,576 PLC files and 101 project folders from public repositories (December 2026: 148 repositories cloned, 131 of
  them gave PLC files); per-format results are in the table after this one, and
  `tools/corpus/` fetches the same projects again to repeat the run.
- TwinCAT 3 project folders are read natively: give the PLC project folder (the one with the `.plcproj`), or the `.plcproj` itself, to
  understand, check, diff, review or the dependency map, as you would an export. ST is read in full, in POU bodies,
  methods, property accessors, actions and transitions, with GVLs, DUTs, interfaces and tasks. Only the files the
  `.plcproj` lists are read; listed files that are missing, files in the folder it does not list, and objects of a
  kind not read (visualizations, text lists) are reported, and a TwinSAFE project folder is excluded as safety
  logic (diff and review still say which of its files changed, from their bytes, and never read them). Library parameters and compiler defines are compared in diff and review. The tests run on project files
  written for Rungstone; the reader has also been run on 16 real public TwinCAT 3 projects by an independent
  reviewer, and the patterns found there are reproduced in authored fixtures.
  [docs/twincat-projects.md](docs/twincat-projects.md) says, part by part, which points were checked against
  Beckhoff's and Microsoft's documentation, against authored files, or on the real projects, and what was not
  confirmed.

- **Tag data** (values held in an export next to the declarations). What diff, review and what-changed do with
  each kind:

  | Held in | Compared value by value | Detected only (data changed, values not compared in detail) |
  |---|---|---|
  | Rockwell `.L5X`, Decorated data of controller and program tags, AOI and UDT instances, arrays, AOI parameter and local tag defaults, module configuration, input and output tags | BOOL, SINT, INT, DINT, LINT, REAL and other atomic values; TIMER, COUNTER and CONTROL members; strings; UDT and AOI members by path (`Mixer_Timer.PRE 5000 -> 3000`); array elements | anything in the data the reader does not take apart (it is never guessed); a change only in the L5K form of the data; a change only in how a value is written (its radix) |
  | Rockwell `.L5X`, other forms (`Message`, `Alarm` and other parameter forms) | no | yes, by a fingerprint of the data as written |
  | Rockwell `.L5K` tag values and module `ConfigData`, `InputData`, `OutputData` | no (the L5K form is not taken apart) | yes |
  | Safety-rated tag data (a `Class="Safety"` tag, the tags of an excluded safety program, the defaults of an excluded safety AOI, a safety module's tags, instances of an excluded AOI or of a UDT whose name looks safety-related, every tag of a possible GuardLogix `.L5K`) | never read; no value, member or use is shown | listed as a safety-related change, by fingerprint |
  | Any other part of a Rockwell `.L5X` no reader takes apart (module `ConfigData`, `ConfigScript`, a safety module's `SafetyScript`, connection `RPI`, tag `Radix`, `ForceData`, elements a later Logix version adds), and in `.L5K` attributes and components the reader does not map (message attributes, module configuration) | no | yes: listed under *Changed, not read by Rungstone* with its path in the file. Only export dates and similar, listed in [docs/no-ai-mode.md](docs/no-ai-mode.md#parts-of-a-rockwell-export-rungstone-does-not-read), are left out |
  | Siemens SimaticML start values (`<StartValue>`) of data blocks, block interfaces and PLC data types, at any depth: plain members, structure and UDT members, array elements, a start value added or removed, its `ConstantName` and other attributes | yes, by member path (`DB_Line.Conveyor.Speed 120 -> 95`); what logic reads them is not traced, so their use is said as not determined | a child element inside a `<StartValue>` (not read; its fingerprint is part of the value). Start values under a member whose type is withheld as safety-related are compared by fingerprint only |

  Values that also change while the controller runs (timer and counter accumulators and status bits, values the
  logic that was read writes at the same tag path, member, index and bit, AOI outputs, consumed tags, module input
  and output images) are listed in their own group, so edits stand out, and are attention items only when a preset
  or setting of the same tag also changed. A write through a computed index, or to another index or bit, does not
  put a change in that group. Fingerprints are of the data exactly as written.
  How a value is put in that group is in [docs/no-ai-mode.md](docs/no-ai-mode.md#tag-data-in-diff-review-and-what-changed).

| Format | Language | Read | Not read, or caveats |
|---|---|---|---|
| Rockwell L5X | RLL | fully (rung grammar) | instruction behaviour beyond contacts and coils is not modelled (shown as the instruction with its operands); the export holds no positions |
| Rockwell L5X | FBD sheets | fully (sheet elements) | no execution order in the export; values of unwired pins live in tag data: diff, review and what-changed compare them (see Tag data below), the drawings do not show them |
| Rockwell L5X | SFC | fully (chart elements) | presets and limits that are not expressions live in tag data: compared as tag data, not shown on the chart; conditions or bodies in another language than ST are gaps |
| Siemens SimaticML | LAD, FBD | fully (parts, calls, labels, jumps, operands including absolute addresses) | the export holds no positions |
| Siemens SimaticML | GRAPH | partly | interlocks, supervisions and pre/post operations read in the form real TIA exports use; supervision alarm texts are compared as part of the step; alarm settings are not read; anything else not recognised is a gap |
| PLCopen XML | LD, FBD | fully | execution order is stated only when every executing element has its own distinct id |
| PLCopen XML | SFC | partly | macro step bodies, negated and reference conditions are read; inline conditions or action bodies in FBD, LD or IL are gaps; divergence legs that can't be told apart are gaps |
| PLCopen XML (CODESYS) | CFC | partly | read like FBD; CODESYS-only elements are gaps |
| TwinCAT native `.TcPOU` | LD, FBD, IL, CFC, UML | not read | serialized object archive whose element meaning is not published: each body is listed as a gap on its POU, method or action in every command (parse, check, dependency map, diff, review), and a content fingerprint shows that it changed; export as PLCopen XML to read the graph |
| TwinCAT native `.TcPOU` | SFC | partly | step actions and transitions TwinCAT keeps as their own objects are read when written in ST; the chart (steps, order, branches, qualifiers) is a gap, as above |

Public projects, December 2026. A public project is not a customer project: these are mostly samples, libraries and
student or hobby work. Every PLC command was run on every PLC file and project folder in one recorded run of
`tools/corpus/` on commit 985f4f5 (10,275 runs, no crash, no timeout); file counts, refusals, parts not read and
`check` counts below come from that run (`check` on each file). "By hand" is how many files were read side by side
with the export in the December 2026 corpus review, on the code before #33; those readings were not repeated for this
version, and the files are named in that review's report, which is kept with the cloned files, not in this repository.

| Format | Result on public files | Files (projects) / by hand |
|---|---|---|
| Rockwell L5X (RLL, ST, FBD, SFC, AOI) | 113 files read in full; 7 not read (2 name a DTD and are refused, 2 are not well-formed XML, 3 hold no logic or tags). In the review, rung and ST text matched the export on every well-formed full export (compared automatically on all 120), and ladder, FBD and SFC graphs matched on the files read by hand. `check` gives 12 high findings. | 120 (23) / 8 |
| Rockwell L5K | Read since #35 (see [STL source and L5K](#stl-source-and-l5k)). All 22 files are read: 10 in full, 12 with parts listed as not read (add-on instruction definitions in 10, FBD routines in 8, one tag statement in a form the reader does not know). `check` gives 10 high findings, not sampled by hand. | 22 (5) / none since #35 |
| Siemens SimaticML LAD/FBD | 158 files read; 13 not read (11 not well-formed XML, 1 names a DTD and is refused, 1 holds no logic or tags). Networks matched on the files read by hand (V14 SP1 to V21). An InOut call parameter counts as read and written. `check` gives 14 high findings. | 171 (17) / 7 |
| Siemens SimaticML SCL | **Experimental.** Calls are read with their parameters, in the V17 and later form too. 16 files hold SCL and 6 of them hold calls. | in the 171 / 2 |
| Siemens SimaticML STL and GRAPH | **Experimental.** STL `CALL` lines are read with the block and parameter names (5 files hold them); GRAPH interlocks and supervisions are read; GRAPH alarm settings are not read (a warning says so). | in the 171 / 3 |
| Siemens SCL source | Statements are read, with data type `STRUCT` members; REGION titles are not taken as code. 265 files read in full, 2 in part, 4 not read. `check` gives 41 high findings, not sampled by hand (see below). | 271 (32) / 5 |
| Siemens STL / AWL source | Read since #35 (see [STL source and L5K](#stl-source-and-l5k)). 33 of the 51 files are read; 18 are listed as not read (7 S7-200 statement lists, 6 know-how-protected, 4 of a format Rungstone could not identify, 1 other). Indirect addressing is listed as a warning, not followed: 632 warnings, 584 for indirect operands and 48 for an `OPN DB[…]` or `OPN DI[…]` that opens a block not known from the file (the other 11 of the 643 warnings say why a file was not read). `check` does not run on STL. | 51 (7) / none since #35 |
| PLCopen XML (CODESYS, Beremiz) | 103 files read in full, 2 with Instruction List bodies reported as not read, 6 not read (2 name a DTD and are refused, 3 are not well-formed XML, 1 holds no logic or tags). In the review, graphical element counts matched the export on all but 4 of the PLCopen and OpenPLC files (compared automatically on all 187), and LD, FBD and SFC matched on the files read by hand. `check` gives 29 high findings. | 111 (20) / 3 |
| OpenPLC / Beremiz `plc.xml` | Same as PLCopen XML; 70 read in full, 6 with Instruction List bodies reported as not read. `check` gives 6 high findings. | 76 (16) / 3 |
| TwinCAT 3 (`.TcPOU/.TcGVL/.TcDUT/.TcIO`, project folders) | 213 files read in full, 13 in part, 77 not read (47 POUs whose only body is a native graphical one, listed as a gap; 28 `.tsproj`, `.TcTTO` and `.xti` files, which hold no logic; 2 others); the 39 project folders are read natively, 33 in full and 6 with parts listed as not read. In the review, ST matched the export line for line (compared automatically on 163 `.TcPOU` files). Native graphical POUs are not read (above). `check` gives 24 high findings. | 303 and 39 folders (26) / 5 |
| IEC ST source (`.st`, `.EXP`) | `TYPE` blocks are read with `STRUCT` members and enum values, every type in a block. Programs, `AT` addresses and tasks matched on the files read by hand. `check` gives 13 high findings, not sampled by hand (see below). STEP 7 STL saved as `.st` (9 files) is read as STL; bodies the ST reader cannot read (39 files), textual SFC (17) and `UNIT` files (5) are reported as not read. | 266 (33) / 5 |
| Files saved as `.st` or `.EXP` that the corpus tools did not take for IEC ST | 56 are refused; 26 turned out to be IEC ST (CODESYS 2.3 exports and others) and are read; 5 SIGMATEK class files are read in part, with the rest listed as not read. `check` gives 18 high findings on the 26. | 87 (11) / none |
| IEC 61499 `.fbt` (4diac) | All 98 read, including files that name a DTD (the DTD is never loaded); 4diac's `F_` function types are read, not taken for safety logic. `check` gives 33 findings, all medium. An independent reviewer read the 27 there were at an earlier commit of this change: 3 right, 5 wrong and 19 arguable (`set_never_cleared` looks at one algorithm at a time). | 98 (9) / 5 |
| Ignition exports | **Experimental.** Not in the recorded run: it reads Ignition files only beside a matching PLC export, and none of the 11 projects the corpus tools listed for Ignition held one. In the review, exports from 5 repositories were run through `deps` against an authored L5X. | none in the run / 5 repositories |

`overwritten_assignment` gave 1,474 high findings in the corpus review while STL and L5K were misread (fixed by #33
and #35) and before its false alarms on public code were fixed (#38); read by hand, at least 1,404 of them were false
or caused by a misread format. In the recorded run it gives 58 (SCL 20, PLCopen 17, L5K 10, IEC ST 5, TwinCAT 4,
L5X 2); the L5K ones are not sampled by hand. The other rules' findings have not been sampled, apart from
4diac above, so treat every finding as a question to check.

- Motion review has two checks (unread motion errors, hard-coded motion values). An independent review ran them on
  real open-licence TwinCAT and CODESYS projects; Siemens and Rockwell code was tested on authored files only, and
  Rockwell findings are experimental. Nothing was run on a machine or drive. Drive parameters, axis configuration
  and the drive's own fault reactions are not in an export. Findings are traced by reading, not simulated or hardware-tested, and safety motion
  functions (STO, SS1, SLS...) are excluded. No findings does not mean the code or the machine is free of motion
  problems.
- Translations are drafts. Analog scaling, PID, motion, retentive memory, fault behavior and protocols always go to the review queue.
- Safety-rated logic Rungstone detects is not analysed or translated, and detection, by structural marking or name, can miss a block. Safety functions must be engineered and tested by a qualified safety engineer.

On a public benchmark of 20 Claude-written PLC programs, the simulator matched the STruC++ compiler on all 826 test runs: see the [benchmark report](docs/benchmarks/nobili-claude-plc-benchmark-2026-12.md).

## Development

Tests, the shared-code sync, the standalone `.skill` build and plugin validation are described in
[CONTRIBUTING.md](CONTRIBUTING.md).

### Fixtures and rights

Every file in `fixtures/` was written for this repository. None is copied from a vendor, customer, or third-party
project, and all are released under this repository's MIT license:

| Folder | Contents | Origin |
|---|---|---|
| `fixtures/plc/timers_hmi` | Fill-station L5X, FactoryTalk-style tag CSV, IEC ST translation for simulation | authored for Rungstone |
| `fixtures/plc/estop` | GuardLogix-style conveyor cell L5X with a safety program and an e-stop routine | authored for Rungstone |
| `fixtures/plc/unwritten_bit` | CODESYS-style PLCopen XML mixer program | authored for Rungstone |
| `fixtures/plc/codesys_palletizer` | CODESYS-style PLCopen XML palletizer cell (inheritance, interfaces, motion, file logging, CFC, a safety POU) and unit-test scenarios for its layer counter | authored for Rungstone |
| `fixtures/plc/motion` | Motion review examples: PLCopen ST (including arrays of axes and blocks, axes held by reference), Siemens SCL, PLCopen XML FBD and SFC, Logix ladder L5X | authored for Rungstone |
| `fixtures/plc/twincat_gripper` | TwinCAT-style `.TcPOU` gripper block | authored for Rungstone |
| `fixtures/plc/twincat_project` | Two versions of a TwinCAT-style pick-and-place PLC project folder: `.plcproj` with libraries, POUs with methods, properties, actions and transitions, an LD and an SFC POU and a CFC action (placeholder archives, reported as not read), GVL, DUTs, interface, task, a visualization, and a file the project does not list | authored for Rungstone |
| `fixtures/plc/twincat_patterns` | Two versions of a TwinCAT-style cell project reproducing patterns found in real public projects: UTF-8 BOM and CRLF, a sibling TwinSAFE project referenced from the `.tsproj`, library parameters and compiler defines, `F_` functions, early-`RETURN` methods, method locals, bit writes | authored for Rungstone |
| `fixtures/plc/twincat_diff` | Two versions of a small TwinCAT-style conveyor project (POUs, GVLs, DUT, task, `.tsproj` with I/O mapping) for diff and review | authored for Rungstone |
| `fixtures/plc/declaration_changes` | Two versions of the declarations of a dosing skid: text STRUCT and enum types, a STEP 7 Classic UDT and `STRUCT` data block, a TwinCAT interface and a Logix AOI export, for diff and review | authored for Rungstone |
| `fixtures/plc/ai_change` | Two versions of a small press cell for `what-changed`: PLCopen XML with ST and LD, and three files Rungstone does not read (a TwinCAT native LD POU, a project archive stand-in, an HMI screen) | authored for Rungstone |
| `fixtures/plc/codesys_diff` | Two CODESYS-style PLCopen XML exports of a dosing skid for diff and review | authored for Rungstone |
| `fixtures/plc/graphical` | Two versions each of graphical logic: PLCopen XML (LD, FBD, SFC, CFC), L5X (RLL, FBD, SFC), SimaticML (LAD, FBD, GRAPH), a TwinCAT native LD POU, with hand-written expected graphs in the tests | authored for Rungstone |
| `fixtures/plc/siemens_export_forms` | SimaticML blocks in the forms real TIA Portal exports use: SCL and STL calls with parameters, STL instruction names, an LAD call with an InOut parameter, a box with an automatically typed input, GRAPH interlocks, supervisions and pre-operations in their wrappers | authored for Rungstone |
| `fixtures/plc/iec61499_fill` | Fill sequence with TON/R_TRIG/CTU, and the same logic rewritten for IEC 61499 | authored for Rungstone |
| `fixtures/plc/two_tank/openplc` | OpenPLC Runtime translation of the two-tank ladder, mapping for the simulator | authored for Rungstone |
| `fixtures/plc/two_tank` | SLC 500 two-tank ladder (RSLogix 500 ASCII style), SCL translation, scenarios | authored for Rungstone |
| `fixtures/plc/not_read` | IL bodies (IEC text and PLCopen) and a mnemonic list, reported as not read; `tests/test_language_table.py` adds S7-200 STL, IL with labels and multi-line CAL, textual SFC, Omron-style mnemonics and an alarm-log CSV, and the ST, SCL, STL, L5K and ladder forms that must stay read | authored for Rungstone |
| `fixtures/plc/stl` | STEP 7 Classic STL sources: a conveyor FB with its OB, and two versions of a mixer (UDT, FC, FB, DBs, OB) for diff and review | authored for Rungstone |
| `fixtures/plc/tag_data` | Three exports of one batch mixer L5X: as written, with values edited in tag data only (timer preset, setpoint, UDT and AOI members, string, message, module configuration, an AOI default, a safety tag), and as exported from a running controller | authored for Rungstone |
| `fixtures/plc/l5k` | Rockwell L5K: the Fill_Station project of `timers_hmi` transcribed to L5K, a case packer (UDT bit members, ST and FBD routines, an AOI), a GuardLogix controller | authored for Rungstone |
| `fixtures/hmi/*` | FactoryTalk, Ignition, WinCC-style exports, scripts, synthetic alarm history (seeded generator in `gen/`) | authored for Rungstone |
| `fixtures/hmi/aveva` | InTouch DBDump and System Platform Galaxy dump CSV for a fill line, written by hand from AVEVA's public format documentation | authored for Rungstone |
| `fixtures/hmi/ignition_project` | Ignition UDT tag export and project folder (zipped by the tests), written from the Ignition manual | authored for Rungstone |
| `fixtures/hmi/ignition_review` | Ignition nested UDTs, split definition and instance files, a project with named queries, view scripts and gateway-resource tags, and folders that are not projects; reproduce patterns seen in public exports, none copied | authored for Rungstone |
| `fixtures/ops/*` | Pump-station L5X, synthetic historian, alarm and downtime logs (seeded generator in `gen/`) | authored for Rungstone |
| `fixtures/ops/pid` | Simulated PID loops with known process parameters (well tuned, oscillating, sluggish, stiction, saturated, noisy, compressed, two bump tests), their reference metrics in `truth.json`, and PID blocks as L5X, SimaticML, ST and JSON (seeded generator in `../gen/`) | authored for Rungstone |

### Standards

Rungstone refers to ISA-18.2 / IEC 62682, EEMUA 191, IEC 61131-3 and functional-safety standards by name only.
The guidance in `skills/*/references/` is written in our own words, and the alarm KPI targets are the commonly
published values, which a site's alarm philosophy may override. No text from these standards is reproduced; get
them from ISA, IEC or EEMUA.

## Rungstone Pro and Rungstone Cloud

Everything in this repository is free and open source under the MIT license. Rungstone Pro (self-hosted) and Rungstone
Cloud (hosted) are coming soon. Nothing in this repository needs either of them.

## Trademarks

Product and company names used in this project, including the vendor and product names of the PLC, HMI, SCADA
and historian platforms it reads and writes, are trademarks of their respective owners. They are used only to
describe file formats and compatibility. Rungstone is an independent project and is not affiliated with,
sponsored by or endorsed by any of these companies, or by Anthropic.

## License

MIT. See [LICENSE](LICENSE).
