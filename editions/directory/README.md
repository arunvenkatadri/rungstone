# Rungstone

Rungstone is a set of three skills for industrial controls engineers. They read PLC, HMI, SCADA and
historian exports that you give them and help you understand, translate, check and map dependencies in
control logic across vendors (Rockwell, Siemens, CODESYS, Beckhoff, OpenPLC, IEC 61499), carry that work
through to HMI and SCADA screens, tags and alarms, and find out offline why a line stopped.

- `rungstone-plc`: understand, translate, trace, check and compare PLC code; lock-in reports; CODESYS to open IEC 61131-3 migration drafts; unit-test drafts.
- `rungstone-hmi-scada`: explain screens, rebind tags, draft tag and alarm databases, alarm cleanup.
- `rungstone-ops`: why a line stopped, plant questions, shift and downtime reports from exported data.

> **Not for use on a production system without review and testing by a qualified engineer.** Provided as
> is, without warranty.

## Rules

1. **Read-only.** The skills never connect to or write to a controller, device or network address. They
   write files for the vendor IDE, and the engineer reviews them and puts them into service.
2. **Safety logic is excluded.** Safety-rated logic (e-stops, safety relays, GuardLogix safety tasks,
   Siemens F-blocks, PLCopen `SF_*`, TwinSAFE) is detected, left out of every workflow, and named in a
   visible notice.
3. **Nothing is called "verified".** Behaviour traced by hand is labelled "traced by reading, not simulated
   or hardware-tested".
4. **Every meaning is labelled** `confirmed`, `comment`, `io_map`, `inferred` or `unknown`.
5. **The engineer approves** every flagged change before anything is called final.
6. **Customer files are read as text** and never run. Source and know-how protection are never opened or
   worked around.
7. **Only your files.** The skills read the files and text you give them and write results only where
   you ask. Everything they produce is a draft for a qualified engineer.

Project page: https://github.com/arunvenkatadri/rungstone

MIT license. See [LICENSE](LICENSE). Product and company names are trademarks of their owners and are used
only to describe file formats; Rungstone is not affiliated with any of them.
