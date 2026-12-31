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
2. stops with an error when `EXPORTS` holds no file in either commit, so a wrong folder name does not give an
   empty report that reads as "no differences" (`what-changed` itself also stops, with exit 3, on a `--path`
   that matches no file, or when neither commit holds a file there that it can read);
3. runs `what-changed --git <base> <head> --path <exports folder>` twice, comparing the exports where the pull
   request branched off (the merge base of its base and head commits, as GitHub's own diff of a pull request
   does) with those at its head commit: once with `--json --html` for the JSON report and the visual page, once
   with `-o` for the Markdown report. Only the changed files under `--path` are compared, but every PLC file of
   the tree at each commit is read to decide which data types are withheld as safety-related (see
   [no-ai-mode.md](no-ai-mode.md)), so the full history checkout matters: a clone without some file contents
   withholds more and says which files it could not read;
4. writes a job summary that holds only fixed text and numbers read from the JSON report: the exit code, the
   two commit ids, and how many attention items, review questions, files not read, files read in part,
   safety-related items excluded, kinds of content never compared, changed, added and removed POUs or routines,
   tag, data type, declaration, task and I/O mapping changes the report has. It holds no text from the exports
   (no names, comments or messages) and nothing copied from the Markdown report, so nothing written in an export
   can change what the summary says, whichever Rungstone commit is pinned. The attention list itself, the
   questions and the list of what could not be read or compared are in the report in the artifact;
5. keeps the `.md` report, the `.json` report, the `.html` page and the drawings as an artifact of the run (30 days; change
   `retention-days` to suit your records).

What it does not do, by design:

- **It posts no comments** on the pull request and changes nothing in the repository.
- **It needs no secrets.** It asks only for `contents: read`, and both checkouts drop the token afterwards
  (`persist-credentials: false`; Rungstone also refuses a repository whose git config pulls in other files,
  which a kept token would add).
- **It pins every action by its full commit sha**, and Rungstone by a full commit sha too. Update them on
  purpose, after reading what changed, not automatically. The example pins the Rungstone commit that added
  `changelog-draft` and the report's escaping of export text. The job summary does not depend on either.
- **It runs on `pull_request`, not `pull_request_target`**, so a pull request from a fork runs with a
  read-only token and no secrets. Such a pull request can also change the workflow file in its own branch;
  that is the accepted model for `pull_request`, and the reason never to switch this example to
  `pull_request_target`. The pull request's commit ids reach the shell as environment variables, not pasted
  into the script.

Where the data goes: the workflow runs on the runner GitHub gives your repository's own CI run. The exports are
read there, and the report and page are written there and kept only as artifacts of that run, in your GitHub
account, with the access your repository already has. Rungstone itself makes no network calls and sends the
exports to no AI model or other service. If your exports may not be on GitHub at all, use the local loop below
on a machine you choose.

Exit codes: `what-changed` returns 1 when anything changed, needs attention or could not be read, which is the usual
result for a pull request that changes exports, so the workflow treats 0 and 1 as success. 2 (usage), 3 (input, for
example a revision that does not exist, or no file on either side that Rungstone can read), 4 (a network call was
refused) and 5 (internal error) fail the job, and so does an `EXPORTS` path with no file in either commit; the
artifact is still kept when a report was written. The job's colour therefore says whether the report was written, not
anything about the change.

A README, an image or another file that is no control project file never changes the exit code. Which files count, and
`--exclude` to leave paths out, are described in [no-ai-mode.md](no-ai-mode.md#which-files-count).

What was tested and what was not: Rungstone's own tests (`tests/test_changelog_draft.py`) run the compare
step's shell, as written in the example, against a git repository built from the repository's sample exports,
and check the job summary (that it holds none of an export's text, also when that text is shaped like report
sections or HTML), a wrong `EXPORTS`, the
files written and how each exit code from 0 to 5 is handled; they also check that the workflow asks for read
permission only, uses no secrets and pins every action by a full sha. The merge base is computed by git as on
any clone with full history. The workflow itself has not
been run on GitHub by these tests: checkout, the artifact upload and the job summary page on GitHub are not
covered. Try it on a branch of your repository before relying on it.

### The same as an action

[`examples/ci/rungstone-action.yml`](../examples/ci/rungstone-action.yml) does the same with fewer lines: this repository
is also a GitHub Action ([`action.yml`](../action.yml), [`run.sh`](../run.sh),
[`action_summary.py`](../action_summary.py)). Copy the file to `.github/workflows/`,
set `exports` to your exports folder, and replace `FULL_COMMIT_SHA` with a Rungstone commit you have read that has
`action.yml` at its top. Everything above about permissions, the job summary and where the data goes holds for it too.
One thing differs: the action's step fails when something that changed was not compared, and the workflow above does not.

| Input | Default | What it is |
|---|---|---|
| `exports` | none, required | the folder of exports, from the top of the repository; `.` compares the whole repository |
| `repository-path` | the workspace | where your repository is checked out |
| `base`, `head` | the pull request's commits | the two commits to compare; set both outside a pull request |
| `accept-not-compared` | nothing | what may pass although it was not compared: any of the words below, with spaces between |
| `artifact-name` | `rungstone-what-changed` | use a different one for each use in a run |
| `retention-days` | 30 | how long the artifact is kept |

**When the step fails.** The words and codes are those of the [command line](no-ai-mode.md#which-files-count): **Nothing was
analysed** with exit code 3, **Not everything was analysed** with exit code 1. The summary says which it was and why, with a
count for each, and the step fails unless `accept-not-compared` names every reason that applies:

| Word | What was not compared |
|---|---|
| `no-change` | no PLC export under `exports` changed, so there was nothing to compare |
| `outside` | changed files outside `exports` that look like PLC exports |
| `safety` | safety-related items that changed; Rungstone names them and does not compare their content |
| `not-read` | changed files that could not be read (cut off, or a binary project such as `.ACD`), and changed files with a part that was not read |

An accepted reason still stands in the summary and as a warning on the run, and the exit code stays the same. For example,
a repository that also holds other work needs `accept-not-compared: no-change`, or a pull request that changes only a README
fails. A `paths:` filter on the workflow is no substitute: the workflow then does not run for an export outside those paths.

A file outside `exports` looks like a PLC export when it has an extension Rungstone compares (an `.xml` with another
program's root does not count), is a binary project named in `action_summary.py` or part of a TwinSAFE project, or is a text,
table or JSON file whose content says so. A changed submodule counts too, because its files are not in the checkout. Every
other changed file outside `exports`, also one of a type Rungstone does not know, is only counted in the summary;
`outside-exports.json` in the artifact names them all.

A change that was compared in full passes with exit code 1, whatever it changes: the step's colour says whether everything
that changed was compared, not whether the change is right. The engineer who owns the change decides that.

The outputs are `exit-code` (0, 1 and 3 as above; 2, 4 and 5 as on the command line, always a failed step), `coverage`
(`complete`, `partial` or `none`) and `report-folder` (the report, the page, the JSON files and the summary, on the runner).
The step also fails, without an exit code, when `exports` matches no file, when a commit is not in the checkout, and on a
word `accept-not-compared` does not know. It needs Python 3.9 or later on the runner and is tried on `ubuntu-24.04` only.

## Every commit in a range, on your own machine

[`examples/ci/review-commits.sh`](../examples/ci/review-commits.sh) runs `what-changed` and `changelog-draft`
for each commit in a range, each commit against its first parent. From anywhere inside your exports
repository (it works from the repository's top folder):

```
bash /path/to/rungstone-main/examples/ci/review-commits.sh main..feature plc
bash /path/to/rungstone-main/examples/ci/review-commits.sh v1.4..v1.5 plc ../review
```

The arguments are a range of commits (anything `git rev-list` takes), the exports folder, and the folder for the
reports (default `.rungstone/reports`; add `.rungstone/` to `.gitignore`). For each commit it writes
`<short id>.md`, `<short id>.html` and `<short id>-changelog-draft.md` (a draft that already exists is kept),
and prints one line with the commit's subject and the exit code. It stops with exit 2 outside a git repository,
on a range git cannot read or that holds no commits, and when the exports folder holds no file at either end of
the range; it exits 1 when any comparison fails. The loop at its heart is:

```
revs=$(git rev-list --reverse "$range") || exit 2
for c in $revs; do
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
so it never blocks or changes a commit; when Rungstone cannot run (a wrong `EXPORTS`, a refused repository) or
refuses to write the draft, it prints the reason and exits 1 (git shows the message; the commit stays as made).
The review loop does the same: a draft it could not write is reported with the reason, and the loop exits 1. Read the hook before you install it, as with any hook. Remove the file
to stop it.

## A changelog draft for each change

`changelog-draft` takes the same inputs as `what-changed` and writes a short, dated changelog entry in Markdown
for the engineer to edit:

```
# from the Rungstone folder (see no-ai-mode.md), with --repo pointing at your exports repository
python3 -m rungstone changelog-draft --git HEAD~1 HEAD --repo ../plant-exports --path plc -o ../review/HEAD-draft.md
python3 -m rungstone changelog-draft ../review/before ../review/after
python3 -m rungstone changelog-draft --report ../review/what-changed.json      # from a saved what-changed --json
```

The draft has:

- a heading with the date (`--date YYYY-MM-DD`, default today) and the two versions compared, marked draft;
- **What changed**: per POU or routine in plain words (lines and rungs changed, networks and elements added and
  removed, what each changed part writes, what now drives each changed coil or output), then tags, data types,
  declarations, tasks and I/O mapping, Rockwell tag data (each tag whose data changed, with the values compared;
  safety-rated tag data is never shown), the number of parts of the export Rungstone does not read that changed,
  outputs written and what else reads them. When some of the input was not read, or changed parts were not read,
  it starts by saying that the list covers only what Rungstone read;
- **Questions before this entry is kept**: every item of the report's attention list as a question, then the
  report's other review questions;
- **Could not read or compare**: everything the report lists as not read, read in part, changed but not read by
  Rungstone, excluded as safety-related or never compared, word for word.

It is made from the what-changed report alone, with no comparison of its own, and drops nothing from the
attention list or the not-read list (`tests/test_changelog_draft.py` checks every item of each sample change).
It says it is a draft: it describes what changed in what Rungstone read and never says the change is right.

Text taken from the exports (names, comments, descriptions, values, rung and code lines, file paths) is shown in
the draft, and in the what-changed Markdown report, as code spans or code blocks sized to it. Characters a reader
cannot see, and backslashes, are written as escapes, and "(escaped)" follows the span, outside it. Headings, lists
and tables come only from Rungstone. The rule, how it is tested and what it does not cover (letters that look
alike, for one) are in [no-ai-mode.md](no-ai-mode.md#text-from-the-exports-in-the-markdown-reports). Read the
report as the description of a change, not as text the exports could not shape.

It writes only to a new file named with `-o`, or to the screen: any existing file, and any symbolic link, is
refused, and the file is created exclusively, so it never overwrites or appends. It is refused when the target's
real path (links resolved, and the same folder whatever its letter case) lies inside an input of this run
(except the input's top-level `.rungstone/` folder; in git mode the input is the repository's whole work tree)
or inside a git directory (a `.git` folder in any letter case, or a bare repository); the report itself is never
written over. With `--report`, the inputs are the folders a file-mode report names; a git-mode report does not
say where its repository is, so only the git-directory rule applies there. Other folders, including the
`.rungstone/` folder of any repository and folders that merely hold exports, are written to. On macOS and
Linux the folders are opened one by one without following links, and checked again just before the file is
created in them; what remains there is that someone who can move a folder on the path after that last check
could still move the new draft with it. On Windows (no directory descriptors in Python) the file is only created
exclusively: a folder on the path swapped for a link or junction after the checks is not detected. If an AI agent keeps your changelog, compare its entry with the draft and with the report; copy what you
keep into the changelog yourself. No AI model is needed to run it.

With the assistant, `/rungstone:changelog-draft git HEAD~1 HEAD` does the same.
