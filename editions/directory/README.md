# Rungstone

**Rungstone** is a Claude plugin for industrial controls engineers. It reads PLC, HMI and SCADA
exports and helps you **understand, translate, check and map dependencies** in control logic across
vendors, carry that work through to **HMI/SCADA** screens, tags and alarms, and **troubleshoot stops
offline** from exported historian data.

It is read-only and offline by design. Rungstone produces files for the vendor IDE; the engineer
reviews them, approves every flagged change, and loads them.

> **Not for use on a production system without review and testing by a qualified engineer.** Provided as is, without warranty. See [Intended use and responsibility](#intended-use-and-responsibility).

## This edition

This is the **skills-only edition** listed in the Claude plugin directory. It holds three skills and
their reference docs, and nothing else: no scripts, no commands, no hooks, no servers. Claude does the
analysis by reading the files you give it and following the reference docs, and labels anything it
traces by hand "traced by reading, not simulated or hardware-tested".

The open source repository at https://github.com/arunvenkatadri/rungstone has the standard and full
editions. They add scripted tools (an export parser, a scan-cycle simulator, static analysis, an export
diff, a dependency map, OpenPLC and IEC 61499 checks, a unit-test generator, a lock-in report, historian
analysis and charts), slash commands and a local review workbench. Its README explains how to install them.

## Skills

| Skill | What it does |
|---|---|
| `rungstone-plc` | Understand PLC code (summary, machine sequence by rung, signal table with evidence, open questions). Translate to S7-1500 SCL, Rockwell Logix L5X, IEC Structured Text, OpenPLC Runtime / Beremiz, or IEC 61499 function blocks for Eclipse 4diac, with a mapping table and a ranked review queue. Verify with a scenario plan and scan-by-scan traces. Dependency map of readers, writers and conflicts across PLC + HMI + SCADA. Check for likely bugs, diff two exports in plain English, draft unit tests for function blocks (CfUnit, TcUnit or plain IEC), and a lock-in report for CODESYS, TwinCAT and IEC ST projects. |
| `rungstone-hmi-scada` | Explain screens, buttons, indicators and scripts. Rebind HMI tags to a translated PLC from the mapping table. Draft tag databases and alarms for another platform (screens as layout descriptions only). Check bindings and consistency across PLC + HMI + SCADA. Alarm cleanup from alarm history (ISA-18.2 style: floods, chattering, standing alarms, priorities, response text). |
| `rungstone-ops` | Find why a line stopped from historian and alarm exports plus the PLC logic: cause, evidence, logic cited, what to check first, what wasn't checked. Answer plant questions from exported data. Shift and downtime reports. |

## Safety and trust rules

These rules hold in every skill:

1. **Read-only.** Rungstone never connects to or writes to a running controller, device, or network
   address. Outputs are files for Studio 5000, TIA Portal, CODESYS, TwinCAT or the HMI tool, and the
   engineer loads them. This includes writing scripts or commands for the user to run against live
   equipment: Claude declines, and points to the vendor IDE and the site's change procedure.
2. **Safety logic is excluded.** Safety-rated logic is detected and excluded from every workflow, with a
   visible notice. That covers e-stops, safety relays, GuardLogix safety tasks and `Class="Safety"`,
   Siemens F-blocks, PLCopen `SF_*` blocks and TwinSAFE. Standard logic that reads a safety status is kept
   and flagged.
3. **No unearned "verified".** This edition has no simulator, so behavior is never called verified,
   simulated or tested. Hand traces are labelled **"traced by reading, not simulated or hardware-tested."**
4. **Every meaning is labelled** `confirmed`, `comment`, `io_map`, `inferred` or `unknown`. A guess is never
   presented as fact.
5. **The engineer approves** every flagged change (review queue: approve / edit / reject) before anything
   is called final. Deliverables stay drafts while any high-risk item is open.
6. **Scope is shown** before any large job.
7. **Parse only.** Nothing from customer files is ever run. **Source protection and know-how protection
   are never opened, decrypted or worked around, and Claude never explains how to:** a protected routine
   or block is reported as "cannot be read".
8. **Only your files.** The skills read the files and text you give Claude, and write deliverables only
   where you ask.

## Intended use and responsibility

Rungstone is an engineering aid for **qualified controls engineers**. It is not a certified tool and does
not replace engineering judgement, testing or commissioning.

- **Everything it produces is a draft.** Translated code, rebinds, alarm rationalizations and
  troubleshooting conclusions must be reviewed, compiled, tested offline and commissioned by a qualified
  engineer before they are used. The engineer of record stays responsible for what is loaded into a
  controller or HMI and for compliance with site procedures, codes and standards.
- **Not for safety functions.** Safety-rated logic is excluded on purpose. Rungstone must not be used to
  design, translate, verify or troubleshoot safety functions. Those need functional-safety engineering (for
  example IEC 61508, IEC 62061, ISO 13849) and validation on the target by a qualified safety engineer.
- **A trace is not a test.** A scan-by-scan trace done by reading models the logic, not the hardware, I/O,
  timing or process.
- **Your right to use the code.** Only use Rungstone on PLC, HMI and historian files you are allowed to
  analyse, copy and modify. Projects often belong to the plant owner or an OEM, and contracts or source
  protection may restrict them. That includes add-on instructions and library blocks from a vendor, an OEM
  or a third party: Translate flags code that looks like library code as a high-risk review item, so you
  confirm its license allows porting first.

The software is provided under the MIT license, "as is", without warranty of any kind (see [LICENSE](LICENSE)).

## Supported formats

| In | Out |
|---|---|
| Rockwell Studio 5000 / RSLogix 5000 `.L5X` (RLL, ST, FBD, SFC, AOIs, UDTs, I/O module comments) | S7-1500 SCL source (`.scl`) + tag table rows |
| RSLogix 500 / PLC-5 ladder text (ASCII export `SOR … EOR`, or neutral text) | Rockwell Logix partial-export `.L5X` |
| Siemens TIA Portal SimaticML `.xml` (SCL, LAD/FBD, STL, DBs, tag tables, UDTs) and SCL source `.scl` | IEC 61131-3 Structured Text (`.st`, or PLCopen XML) |
| PLCopen XML (CODESYS, Beckhoff, Beremiz), TwinCAT `.TcPOU/.TcGVL/.TcDUT`, IEC ST source, IEC 61499 `.fbt` | OpenPLC Runtime `.st` with a Modbus register table; IEC 61499 `.fbt` types for Eclipse 4diac |
| I/O lists (CSV) | `mapping.csv`, review queue, scenario plans, lock-in report, check findings, diffs, unit-test drafts |
| HMI/SCADA: FactoryTalk View exports, Ignition JSON/XML, WinCC exports, tag CSVs, scripts (read as text) | Rebind tables, draft tag/alarm databases, dependency maps, alarm reports |
| Historian and alarm/event CSV exports | Troubleshooting, shift and downtime reports |

Binary projects (`.ACD`, `.RSS`, `.ap1x`, `.project`) can't be read. Rungstone explains how to export them.

## Data handling

- **Claude sees your files.** Any file content or report that Claude reads becomes part of your
  conversation and is sent to Anthropic for processing under the terms of your Claude plan, like anything
  else you share with Claude. Before you use Rungstone on a project, check that this is allowed by your
  customer contracts, NDAs, site rules and any export-control obligations. If it isn't, don't load those files.
- **Nothing else runs.** This edition contains only instructions and reference docs. It runs no code,
  opens no connections, sends no telemetry, and reads nothing on your computer beyond what you give Claude.
- **Customer files are never executed.** HMI/SCADA scripts are read as text.

See [PRIVACY.md](PRIVACY.md).

## Limits

- Analysis covers only the files you supply. Indirect addressing, pointers and communications instructions
  can hide readers and writers.
- Very large exports are read in parts; for whole-plant projects the scripted tools in the repository are
  the better fit.
- Vendor-specific instructions (PID, motion, messaging, file/sequencer) are described, not traced.
- Translations are drafts. Analog scaling, PID, motion, retentive memory, fault behavior and protocols
  always go to the review queue.
- No live monitoring; this edition analyses exported files only.

## Trademarks

Product and company names used in this project, including the vendor and product names of the PLC, HMI,
SCADA and historian platforms it reads and writes, are trademarks of their respective owners. They are used
only to describe file formats and compatibility. Rungstone is an independent project and is not affiliated
with, sponsored by or endorsed by any of these companies, or by Anthropic.

## License

MIT. See [LICENSE](LICENSE).
