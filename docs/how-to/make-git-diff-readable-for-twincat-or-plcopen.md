# How do I make git diff readable for TwinCAT or PLCopen files?

## Answer

`git-setup` adds a git "textconv" filter to one repository, so plain `git diff`, `git log -p` and git tools
that use git's own diff show TwinCAT files (and the PLCopen exports you name) as readable text without GUIDs and line-id tables. It
first prints what it would change and makes the change only when you run it again with `--write`.

## Command line (no AI model)

Run from the top folder of the repository. Without `--write` nothing is changed.

```sh
python3 -m rungstone git-setup
```

Output (exit code 0; `<repo>` stands for the repository's folder, and the line naming this machine's
Python is trimmed):

````text
# git textconv setup: `<repo>`

- gitattributes: `<repo>/.gitattributes`
- add lines:
  - `*.TcPOU diff=rungstone`
  - `*.TcGVL diff=rungstone`
  - `*.TcDUT diff=rungstone`
  - `*.TcTTO diff=rungstone`
  - `*.TcIO diff=rungstone`
  - `*.tsproj diff=rungstone`
  - `*.xti diff=rungstone`
  - `*.plcproj diff=rungstone`
[... 1 line trimmed ...]
- textconv now: None
- config change: True
- written: False
- note: Nothing changed. Run again with --write to make these changes.
````

Check whether the repository is set up:

```sh
python3 -m rungstone git-setup --check
```

Output (exit code 1: not set up yet):

````text
# git textconv check: `<repo>`

- patterns: none
- textconv: None
- textconv script found: False
- matches this copy: False
- ready: False
````

To make the change, run `python3 -m rungstone git-setup --write`, then `--check` again. Add
`--pattern "plc/*.xml"` (once per pattern) for the folder that holds CODESYS PLCopen exports; a bare `*.xml`
would catch unrelated files. `--remove` shows what it would undo, and `--remove --write` undoes it. The
`--write` and `--remove --write` forms were not run for this page, because they change the repository's own
settings; everything else above was.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:git-diff
```

The assistant shows the lines it would add and asks before writing anything. Codex plugins have no slash
commands: ask in plain words, for example "Use Rungstone to make git diff readable for the TwinCAT files in
this repository".

## What Rungstone does not read or do here

- It changes only `.gitattributes` and this repository's own git config, never the global one. Each person sets
  it up in their own clone, and again after Rungstone moves or is updated, since the setting names the script's
  path.
- The filter changes what diffs display, not the files. Pull request pages on hosted git services do not run
  textconv filters; use `diff --git` with the two branches for those.
- Native TwinCAT graphical bodies are shown as a one-line note and a content digest, not as text.
  Safety-related objects are not printed: a notice and a fingerprint show only that they changed. See [git-diff-review.md](../git-diff-review.md#readable-git-diff).

## Next

[How do I review PLC changes in git?](review-plc-changes-in-git.md)
