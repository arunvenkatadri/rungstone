# Rungstone

PLC code review from exported project files: compares two exports of a project and asks review questions about what
changed in the logic.

This package is the command line. It uses no AI model, makes no network calls of its own and never connects to a PLC or
plant network.

```
pip install rungstone
rungstone diff before.L5X after.L5X
rungstone review before.L5X after.L5X
rungstone what-changed before.L5X after.L5X -o report.md
```

It reads Rockwell `.L5X` and `.L5K`, Siemens SimaticML, `.scl` and `.awl`, PLCopen XML (CODESYS), TwinCAT 3 project
folders and Structured Text. Binary project files (`.ACD`, `.ap1x`, `.project`) have to be exported first. The report
names every file it could not read.

Rungstone lists what changed and asks questions. It does not say whether a change is right: the engineer who owns the
change decides. Safety-rated logic it detects is left out and named; detection can miss a block. Not for use on a
production system without review and testing by a qualified engineer. Provided as is, without warranty.

`rungstone doctor` runs every command on small sample files that come with the package. The commands, exit codes and
limits are in the [command line guide](https://github.com/arunvenkatadri/rungstone/blob/main/docs/no-ai-mode.md).

The same project is a plugin for Claude and Codex; with those, the AI provider processes the files the assistant reads.
Install steps are in the [repository](https://github.com/arunvenkatadri/rungstone).
