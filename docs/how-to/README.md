# How-to: one question per page

Each page answers one question: a two-sentence answer, the exact command and its real output (run from the top
folder of this repository on its own fixtures, which were written for Rungstone), the plugin command for
Claude Code and the plain request for Codex, what Rungstone does not read or do for that task, and the next
page to read.

| Question | Command line | Claude Code |
|---|---|---|
| [How do I compare (diff) two L5X files?](diff-two-l5x-files.md) | `diff` | `/rungstone:diff` |
| [How do I review a change to a Siemens TIA Portal export?](review-a-tia-portal-export-change.md) | `diff`, `review` | `/rungstone:review` |
| [How do I diff Structured Text between two versions of a PLC program?](diff-structured-text.md) | `diff` | `/rungstone:diff` |
| [How do I run PLC code review in CI?](review-plc-changes-in-ci.md) | `what-changed --git` | `/rungstone:what-changed` |
| [How do I see what changed between two versions of a PLC program?](see-what-changed-between-two-versions.md) | `diff`, `review` | `/rungstone:diff` |
| [How do I review PLC changes in git?](review-plc-changes-in-git.md) | `diff --git`, `review --git` | `/rungstone:review` |
| [How do I make git diff readable for TwinCAT or PLCopen files?](make-git-diff-readable-for-twincat-or-plcopen.md) | `git-setup` | `/rungstone:git-diff` |
| [How do I read a Studio 5000 L5X export without Studio 5000?](read-a-studio-5000-l5x-export-without-studio-5000.md) | `parse` | `/rungstone:understand` |
| [How do I read a TIA Portal export without TIA Portal?](read-a-tia-portal-export-without-tia-portal.md) | `parse` | `/rungstone:understand` |
| [How do I find what writes a tag across PLC and HMI?](find-what-writes-a-tag-across-plc-and-hmi.md) | `deps` | `/rungstone:dependencies` |
| [How do I check structured text for common mistakes?](check-structured-text-for-common-mistakes.md) | `check` | `/rungstone:check` |
| [How do I review a change an AI assistant made to PLC code?](review-a-change-an-ai-assistant-made.md) | `what-changed` | `/rungstone:what-changed` |
| [How do I write a changelog entry for a PLC change?](write-a-changelog-entry-for-a-plc-change.md) | `changelog-draft` | `/rungstone:changelog-draft` |
| [How do I see whether a timer preset or setpoint changed?](see-whether-a-timer-preset-or-setpoint-changed.md) | `diff` | `/rungstone:diff` |
| [How do I see a ladder rung change drawn before and after?](see-a-ladder-rung-change-drawn-before-and-after.md) (experimental) | `what-changed --html` | `/rungstone:what-changed` |
| [How do I migrate a CODESYS project to plain IEC 61131-3?](migrate-a-codesys-project-to-plain-iec-61131-3.md) | `migrate` | `/rungstone:migrate` |
| [How do I write unit tests for a CODESYS or TwinCAT function block?](write-unit-tests-for-a-function-block.md) | `tests` | `/rungstone:tests` |
| [How do I use Claude or Codex with PLC code without connecting to the PLC?](use-claude-or-codex-with-plc-code-without-connecting-to-the-plc.md) | `doctor` | `/rungstone:understand` |

Every page works the same way for all of them: Rungstone reads exported files, never connects to or writes to
a PLC, and excludes safety-rated logic.

**How the pages are kept true.** `tests/test_how_to.py` runs every command-line example on these pages exactly
as written and checks its exit code, and that every output line shown is still printed. Long output is trimmed
where a page says so, and this repository's own folder is written `<repo>`. The examples write their files under
`.rungstone/examples/`, which the test clears. Each Claude Code plugin command shown was run once on these
fixtures when the pages were written; it starts an AI model whose wording differs from run to run, so its
output is not shown and the test checks only that the command exists. The Codex requests were not run. The
command line is described in [no-ai-mode.md](../no-ai-mode.md).
