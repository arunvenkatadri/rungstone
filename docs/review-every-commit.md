# Reviewing every commit of a PLC exports repository

A controls team that keeps its PLC exports in git (see [exports-in-git.md](exports-in-git.md)) can get a review
of each commit or pull request the way a code-review site shows one for software: the `what-changed` report
(`.md`), the visual page with changed ladder rungs drawn before and after (`.html`), and a changelog draft. This
page gives three copy-paste recipes and the changelog draft:

- [On every pull request, in GitHub Actions](#on-every-pull-request-in-github-actions)
- [Every commit in a range, on your own machine](#every-commit-in-a-range-on-your-own-machine)
- [After each commit, with a git hook you install yourself](#after-each-commit-with-a-git-hook-you-install-yourself)
- [A changelog draft for each change](#a-changelog-draft-for-each-change)

Each recipe runs the command line from a copy of the Rungstone repository (see
[no-ai-mode.md](no-ai-mode.md)); no AI model is involved. Rungstone only reads the repository. It never checks
anything out, never runs hooks, and never writes into the repository except under `.rungstone/` when you point
a report there.

The report describes what changed and asks questions. It never says whether a change is right, and a recipe
that ran to the end means the report was written, nothing more: the engineer who owns the change decides.

## On every pull request, in GitHub Actions

[`examples/ci/rungstone-what-changed.yml`](../examples/ci/rungstone-what-changed.yml) is an example workflow.
Copy it to `.github/workflows/` in the repository that holds your exports and set `EXPORTS` to the exports
folder. On each pull request it:

1. checks out your repository with its full history, and a copy of Rungstone at a fixed commit;
2. runs `what-changed --git <base> <head> --path <exports folder> --html ... -o ...`, comparing the exports at
   the pull request's base commit with those at its head commit;
3. puts the report's *Needs the engineer's attention* list and its *Could not read or compare* list in the
   run's job summary, as the report wrote them;
4. keeps the `.md` report, the `.html` page and the drawings as an artifact of the run (30 days; change
   `retention-days` to suit your records).

What it does not do, by design:

- **It posts no comments** on the pull request and changes nothing in the repository.
- **It needs no secrets.** It asks only for `contents: read`, and both checkouts drop the token afterwards
  (`persist-credentials: false`; Rungstone also refuses a repository whose git config pulls in other files,
  which a kept token would add).
- **It pins every action by its full commit sha**, and Rungstone by a full commit sha too. Update them on
  purpose, after reading what changed, not automatically.
- **It runs on `pull_request`, not `pull_request_target`**, so a pull request from a fork runs with a
  read-only token and no secrets. The pull request's commit ids reach the shell as environment variables, not
  pasted into the script.

Where the data goes: the workflow runs on the runner GitHub gives your repository's own CI run. The exports are
read there, and the report and page are written there and kept only as artifacts of that run, in your GitHub
account, with the access your repository already has. Rungstone itself makes no network calls and sends the
exports to no AI model or other service. If your exports may not be on GitHub at all, use the local loop below
on a machine you choose.

Exit codes: `what-changed` returns 1 when anything changed, needs attention or could not be read, which is the
usual result for a pull request that changes exports, so the workflow treats 0 and 1 as success. 2 (usage), 3
(input, for example a revision that does not exist), 4 (a network call was refused) and 5 (internal error) fail
the job; the artifact is still kept when a report was written. The job's colour therefore says whether the
report was written, not anything about the change.

What was tested and what was not: Rungstone's own tests (`tests/test_changelog_draft.py`) run the compare
step's shell, as written in the example, against a git repository built from the repository's sample exports,
and check the job summary, the files written and how each exit code from 0 to 5 is handled; they also check that the workflow
asks for read permission only, uses no secrets and pins every action by a full sha. The workflow itself has not
been run on GitHub by these tests: checkout, the artifact upload and the job summary page on GitHub are not
covered. Try it on a branch of your repository before relying on it.

## Every commit in a range, on your own machine

[`examples/ci/review-commits.sh`](../examples/ci/review-commits.sh) runs `what-changed` and `changelog-draft`
for each commit in a range, each commit against its first parent. From the top folder of your exports
repository:

```
bash /path/to/rungstone-main/examples/ci/review-commits.sh main..feature plc
bash /path/to/rungstone-main/examples/ci/review-commits.sh v1.4..v1.5 plc ../review
```

The arguments are a range of commits (anything `git rev-list` takes), the exports folder, and the folder for the
reports (default `.rungstone/reports`; add `.rungstone/` to `.gitignore`). For each commit it writes
`<short id>.md`, `<short id>.html` and `<short id>-changelog-draft.md`, and prints one line with the commit's
subject and the exit code. The loop at its heart is:

```
for c in $(git rev-list --reverse "$range"); do
  short=$(git rev-parse --short "$c")
  python3 "$tool" what-changed --git "$c~1" "$c" --path "$exports" --html "$out/$short.html" -o "$out/$short.md"
  ...
done
```

A root commit has no parent to compare with and is reported as an input error; a merge commit is compared
with its first parent.

## After each commit, with a git hook you install yourself

Rungstone never installs hooks. If you want a report after every commit without running anything by hand,
[`examples/git-hooks/post-commit`](../examples/git-hooks/post-commit) is a sample `post-commit` hook. To use it,
copy it to `.git/hooks/post-commit` in your exports repository, make it executable, and set `RUNGSTONE` (the
`rungstone` folder of your copy) and `EXPORTS` at its top. After each commit it writes the report, the page and
a changelog draft for that commit under `.rungstone/reports/`. A post-commit hook runs after the commit is made,
so it never blocks or changes a commit. Read the hook before you install it, as with any hook. Remove the file
to stop it.

## A changelog draft for each change

`changelog-draft` takes the same inputs as `what-changed` and writes a short, dated changelog entry in Markdown
for the engineer to edit:

```
python3 -m rungstone changelog-draft --git HEAD~1 HEAD --path plc -o .rungstone/reports/changelog-draft.md
python3 -m rungstone changelog-draft exports/before exports/after
python3 -m rungstone changelog-draft --report what-changed.json      # from a saved what-changed --json
```

The draft has:

- a heading with the date (`--date YYYY-MM-DD`, default today) and the two versions compared, marked draft;
- **What changed**: per POU or routine in plain words (lines and rungs changed, elements added and removed,
  what now drives each changed coil or output), then tags, data types, declarations, tasks and I/O mapping;
- **Questions before this entry is kept**: every item of the report's attention list as a question, then the
  report's other review questions;
- **Could not read or compare**: everything the report lists as not read, read in part, excluded as
  safety-related or never compared, word for word.

It is made from the what-changed report alone, with no comparison of its own, and drops nothing from the
attention list or the not-read list (`tests/test_changelog_draft.py` checks every item of each sample change).
It says it is a draft: it describes what changed in what Rungstone read and never says the change is right.

It writes only where `-o` says, or to the screen. It never writes into an existing changelog file (a file whose
name starts with `changelog` is refused), never into an export folder or a repository (except its
`.rungstone/` folder), and never appends to a file. If an AI agent keeps your changelog, compare its entry with
the draft and with the report; copy what you keep into the changelog yourself. No AI model is needed to run it.

With the assistant, `/rungstone:changelog-draft git HEAD~1 HEAD` does the same.
