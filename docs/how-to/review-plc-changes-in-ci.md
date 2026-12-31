# How do I run PLC code review in CI?

## Answer

Keep the text exports of the PLC project in a git repository, and run Rungstone's command line on each pull request. It
needs Python 3.9 or later, no AI model and no secrets. An example GitHub Actions workflow is included; from the top
folder of the repository that holds your exports:

```
git clone https://github.com/arunvenkatadri/rungstone ../rungstone
mkdir -p .github/workflows
cp ../rungstone/examples/ci/rungstone-what-changed.yml .github/workflows/
```

Use this workflow, also in place of an older copy: before it used Rungstone's GitHub Action, the same file had a compare
step of its own that succeeded when safety-related items changed or a file was not read.

Then, in the copied file, set `exports` to the folder your exports are in and replace `FULL_COMMIT_SHA` with the commit of a
Rungstone release after 0.2.1, the first with the action; the file says how to look it up. Until such a release exists, use the
command below. Commit the file. On each pull request it compares
the exports, writes counts to the job summary and keeps the report and a page of before and after rung drawings as
artifacts of the run. It posts no comments. In another CI system, run the command below with your own two commits.

## Command line (no AI model)

This is the command the action runs, here on two commits of Rungstone's own repository. Run it from the top folder of
the repository.

```sh
python3 -m rungstone what-changed --git 14eca2f~1 14eca2f --path fixtures/plc -o .rungstone/examples/pr.md --html .rungstone/examples/pr.html
```

Output (exit code 1: something changed, needs attention or could not be read):

````text
wrote .rungstone/examples/pr.md
````

The report is in `.rungstone/examples/pr.md` and the page in `.rungstone/examples/pr.html`. The page is experimental.

| Exit code | Meaning | In the example workflow |
|---|---|---|
| 0 | nothing to flag in what Rungstone reads and compares | the job succeeds; when no changed file was recognised as a PLC export, the summary says so and that nothing was compared |
| 1 | something changed, needs attention or could not be read | the usual result for a change: the job succeeds when everything recognised as a changed PLC export was compared, and fails when exports changed outside the folder, safety-related items changed, or a changed file was not read or may be an export that was not compared |
| 2, 3, 4, 5 | usage error; input error or nothing it can read; network call refused; internal error | the job fails |

To stop a job on findings in the code itself, use `check`, which exits 1 when it has a finding at or above `--fail-on`
or when part of the input was not read: see
[How do I check structured text for common mistakes?](check-structured-text-for-common-mistakes.md).

## In Claude Code or Codex

CI needs no assistant. With one, the AI provider processes the files the assistant reads. To get the same report in Claude Code with the Rungstone plugin:

```
/rungstone:what-changed git 14eca2f~1 14eca2f fixtures/plc
```

In Codex, ask in plain words, for example "Use Rungstone to report what changed between 14eca2f~1 and 14eca2f under
fixtures/plc".

## What Rungstone does not read or do here

- The action is a review aid. It recognises exports as they come out of the engineering tool, under any file name. It does
  not find PLC logic that has been reshaped, encoded, quoted inside another file or packed (for example Base 64 or
  hex text, a Markdown table or block quote, an export inside an SVG drawing), and it is not a control against a person hiding
  a change.
- Some ordinary files turn the job red: a Markdown page with a line of PLC code outside a code fence, a short `.txt` list, and
  file types that are not on the action's list, such as `.cfg`, `.conf` and a `.csv` that no reader recognises. Fence the code,
  or set `accept-not-compared` in the workflow: [When the step fails](../review-every-commit.md#when-the-step-fails) says
  which word to use and what else it then accepts.
- A job that succeeds means that every export that was recognised as changed was compared, or that none was recognised,
  nothing more. The engineer who owns the change decides. The same section says
  what counts as a PLC export.
- Binary projects (`.ACD`, `.ap*`, `.project`) in the repository are listed as not read, and a change to one fails the job
  unless the workflow accepts it: commit text exports next to them.
- The workflow reads the exports on the CI runner. If they may not be there, run the same command on a machine you
  choose.
- The action is tried on GitHub's `ubuntu-24.04` runner on sample changes, and the example workflow was run there once: try it
  on a branch first.
- Safety-rated logic Rungstone detects is left out and named in the report; detection can miss a block.

## Next

[Reviewing every commit of a PLC exports repository](../review-every-commit.md) explains each step of the workflow and
has a local loop and a git hook.
