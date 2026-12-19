# Rungstone

Rungstone is a set of three skills for industrial controls engineers. They read PLC, HMI, SCADA and
historian exports that you give them and help you understand, translate, check and map dependencies in
control logic across vendors (Rockwell, Siemens, CODESYS, Beckhoff, OpenPLC, IEC 61499), carry that work
through to HMI and SCADA screens, tags and alarms, and find out from exported data why a line stopped.

- `rungstone-plc`: understand, translate, trace, check and compare PLC code; motion reviews of standard servo-axis code: unread motion errors and hard-coded motion values (things to look at, traced by reading; safety motion functions excluded); lock-in reports; CODESYS to open IEC 61131-3 migration drafts; unit-test drafts.
- `rungstone-hmi-scada`: explain screens, rebind tags, draft tag and alarm databases, alarm cleanup.
- `rungstone-ops`: why a line stopped, plant questions, shift and downtime reports, and a PID loop review
  (data quality, behaviour and possible causes, read from the rows; no tuning values) from exported data.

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

## Where your data goes

Rungstone is read-only and never connects to a PLC or plant network. It works on the exported project files
you give it. It is made only of instructions and reference documents, with no scripts, so it makes no
network calls of its own. The AI model that follows these instructions does not run on your computer,
though: it runs on the servers of the company that provides your AI assistant, or of the cloud it runs
through (for example Amazon Bedrock or Google Cloud Vertex AI).

- **On your computer:** your project files and the results saved where you ask, apart from what the
  assistant reads or writes, which passes through the conversation.
- **Sent to whichever provider or cloud runs the model:** everything you type, and any file content the assistant reads, as part
  of the conversation. That can include PLC logic, tag names, comments, I/O lists and historian data.
- **What happens to it there** depends on your plan and the provider's terms, not on Rungstone. Rungstone
  makes no promise about how any provider handles, keeps or uses your data. Check your plan's terms
  yourself.
- **Options:** use an enterprise or business plan whose terms your company has reviewed and approved; use
  your assistant through Amazon Bedrock or Google Cloud Vertex AI where your company already has an
  agreement (your data then goes to that cloud provider; not tested with Rungstone); and share only what you are cleared to share under customer
  contracts, NDAs, site rules and export-control obligations.
- **Not suitable** where site, customer or company policy says PLC logic or plant data may not leave the
  site.

Project page: https://github.com/arunvenkatadri/rungstone

MIT license. See [LICENSE](LICENSE). Product and company names are trademarks of their owners and are used
only to describe file formats; Rungstone is not affiliated with any of them.
