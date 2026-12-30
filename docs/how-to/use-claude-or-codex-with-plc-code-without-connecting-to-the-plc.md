# How do I use Claude or Codex with PLC code without connecting to the PLC?

## Answer

Export the project from the vendor software to a file, and give that file to Rungstone in Claude Code, Codex
or another supported assistant: Rungstone reads exported files only and never connects to or writes to a PLC
or plant network. The AI model itself runs on your provider's servers, so whatever the assistant reads is sent
there (Rungstone has no mode that runs the model on your machine); where that is not allowed, the command
line below runs the same scripts with no AI model.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. `doctor` checks the copy and runs every command once on the
fixtures with this process's network calls refused.

```sh
python3 -m rungstone doctor
```

Output (exit code 0: every check passed; the lines that name the version and this machine's
Python are trimmed, and `<repo>` stands for the folder of the copy):

````text
[... 2 lines trimmed ...]
| Check | Result | Detail |
|---|---|---|
[... 1 line trimmed ...]
| Rungstone scripts | ok | <repo>/skills/rungstone-plc/scripts |
| Workbench binds to 127.0.0.1 only | ok | listened on 127.0.0.1; 0.0.0.0 refused |
| Self-test: parse | ok | exit 0 |
| Self-test: check | ok | exit 0 |
| Self-test: motion | ok | exit 0 |
| Self-test: diff | ok | exit 0 |
| Self-test: diff (graphical, SVG) | ok | exit 0 |
| Self-test: diff (ladder page) | ok | exit 0 |
| Self-test: review | ok | exit 0 |
| Self-test: what-changed (mixed, with gaps) | ok | exit 1 |
| Self-test: changelog-draft | ok | exit 1 |
| Self-test: deps | ok | exit 0 |
| Self-test: simulate run | ok | exit 0 |
| Self-test: simulate compare | ok | exit 0 |
| Self-test: tests | ok | exit 0 |
| Self-test: lockin | ok | exit 0 |
| Self-test: experimental-l5x-rungs | ok | exit 0 |
| Self-test: migrate | ok | exit 0 |
| Self-test: experimental-plcopen | ok | exit 0 |
| Self-test: git-setup --check | ok | exit 1 |
| Network calls attempted | none | every command above ran with network calls refused |

No AI model is used. Each command ran in this Python process with its socket calls refused; git children are covered by git_safe.py, not by this check (see docs/no-ai-mode.md).
````

`git-setup --check` exits 1 in the self-test because the copy is not set up for readable `git diff`; the
self-test expects that. `what-changed` and `changelog-draft` exit 1 although they run with `--exit-zero`: the
fixture they compare holds TwinCAT graphical bodies Rungstone does not read, and `--exit-zero` never hides input
that was not read.

## In Claude Code or Codex

In Claude Code, with the Rungstone plugin set up as the README's [Install](../../README.md#install) section
says (the standard edition has the scripts and the `/rungstone:` commands), for example:

```
/rungstone:understand fixtures/plc/timers_hmi/Fill_Station.L5X
```

Codex: the Codex package (`rungstone-codex-<version>.zip` from the releases) holds the same three skills with
their scripts and no slash commands; ask in plain words, for example "Use Rungstone to explain
Fill_Station.L5X".

## What Rungstone does not read or do here

- It never reads live values from a controller and never writes to one. It produces files for the vendor
  software; an engineer reviews them, approves every flagged change, and loads them.
- What the assistant reads (file content, script output, reports) goes to the model provider; see
  [Where your data goes](../../README.md#where-your-data-goes). The command line makes no network connections of its own: see
  [What "no network connections" covers](../no-ai-mode.md#what-no-network-connections-covers), including what it
  does not cover (files on network shares).
- Binary projects (`.ACD`, `.RSS`, `.ap*`, `.project`) cannot be read; export them first. Safety-rated logic
  Rungstone detects, by structural marking or name, is left out with a visible notice; detection can miss a block. Not for use on a production system without review and testing by a qualified engineer.

## Next

[How do I read a Studio 5000 L5X export without Studio 5000?](read-a-studio-5000-l5x-export-without-studio-5000.md)
