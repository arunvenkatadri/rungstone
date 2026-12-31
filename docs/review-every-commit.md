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

[`examples/ci/rungstone-what-changed.yml`](../examples/ci/rungstone-what-changed.yml) is the workflow to use. Copy it to
`.github/workflows/` in the repository that holds your exports, set `exports` to the exports folder, and replace
`FULL_COMMIT_SHA` with the commit of a Rungstone release after 0.2.1, the first with the action (the file says how to look it
up; until such a release exists there is no commit to put there). It checks out your
repository with its full history and runs Rungstone's GitHub Action ([`action.yml`](../action.yml),
[`run.sh`](../run.sh), [`action_summary.py`](../action_summary.py)) at a fixed commit. A copy of this workflow made before
the action existed has its own compare step, which succeeds when safety-related items changed, when a file was not read and
when exports changed outside the folder: replace it with the current file. On each pull request the action:

1. stops with an error when `exports` holds no file in either commit, so a wrong folder name does not give an
   empty report that reads as "no differences" (`what-changed` itself also stops, with exit 3, on a `--path`
   that matches no file, or when neither commit holds a file there that it can read);
2. runs `what-changed --git <base> <head> --path <exports folder>` twice, comparing the exports where the pull
   request branched off (the merge base of its base and head commits, as GitHub's own diff of a pull request
   does) with those at its head commit: once with `--json --html` for the JSON report and the visual page, once
   with `-o` for the Markdown report. Only the changed files under `--path` are compared, but every PLC file of
   the tree at each commit is read to decide which data types are withheld as safety-related (see
   [no-ai-mode.md](no-ai-mode.md)), so the full history checkout matters: a clone without some file contents
   withholds more and says which files it could not read;
3. looks at every other changed file, in and outside the exports folder, to tell whether it is a PLC export;
4. writes a job summary that holds only fixed text and numbers: what was not compared and why, the exit code, the two
   commit ids, and counts from the report. It holds no text from the exports (no names, comments or messages) and nothing
   copied from the Markdown report, so nothing written in an export can change what the summary says. The attention list
   itself, the questions and the list of what could not be read or compared are in the report in the artifact;
5. keeps the `.md` report, the `.json` report, the `.html` page, the drawings and `not-compared.json` (the names of the
   changed files that were not taken) as an artifact of the run for 30 days.

| Input | Default | What it is |
|---|---|---|
| `exports` | none, required | the folder of exports, from the top of the repository; `.` compares the whole repository |
| `accept-not-compared` | nothing | what may pass although it was not compared: any of the words below, with spaces between |
| `repository-path` | the workspace | where your repository is checked out |
| `base`, `head` | the pull request's commits | the two commits to compare; set both outside a pull request |
| `artifact-name` | `rungstone-what-changed` | use a different one for each use in a run |
| `retention-days` | 30 | how long the artifact is kept |

### When the step fails

The step fails when something that changed was not compared. The words and codes are those of the
[command line](no-ai-mode.md#which-files-count): **Nothing was analysed** with exit code 3, **Not everything was analysed**
with exit code 1. The summary says which it was and why, with a count for each. `accept-not-compared` lets the step pass
when it names every reason that applies; the summary still says them, the run shows a warning, and the exit code stays:

| Word | What was not compared |
|---|---|
| `outside` | PLC exports that changed outside `exports` |
| `safety` | safety-related items that changed; Rungstone names them and does not compare their content |
| `not-read` | changed files that could not be read (cut off, or a binary project such as `.ACD`), changed files with a part that was not read, and changed files that may be PLC exports |

**No changed file was recognised as a PLC export.** A pull request that changes only a README, a program or a picture passes
with exit code 0, as the command line gives for it. Its summary starts with **No changed file was recognised as a PLC export,
and nothing was compared**, with the number of changed files that were looked at; the first row of the counts and the notice on
the run say the same, and `coverage` is `none`. Every changed file, in any folder, is sorted by its type and content:

- **Recognised as a PLC export:** the name has an extension Rungstone compares or is a binary project's, the file is part of a
  TwinSAFE project, or one of Rungstone's readers recognises its content, whatever its name. An export saved as `notes.md` or
  `logo.png` is recognised, and so is one with other line breaks, on one line, with the same mark before every line, or as the
  fenced block that makes up most of a Markdown file.
- **Not recognised as one:** a whole picture, PDF, font, Word, PowerPoint or OpenDocument file, or an empty file; or text of a
  type that holds no PLC code (documents, settings, program source; the list is in `action_summary.py`) in which no reader
  recognises an export and no line looks like PLC code. A `.txt` must also be mostly sentences. Code quoted in a Markdown
  document (fences, code spans, tables) does not count unless one fenced block is most of the file, and code quoted in a
  Python program does not count.
- **Not known, which fails as `not-read`:** a type that is not in the list, a table that no reader recognises, an archive, a
  picture or office file that is not whole or has something else in it, other binary files, XML with an unknown root, a
  submodule, a link, a Git LFS pointer, and what is left when more than 3000 changed files have to be looked at.

**Ordinary files that turn the step red.** These fail although they may hold no export:

- **A Markdown page with a line of PLC code outside a fence or code span**, such as `Motor := Start AND NOT Stop;` or a rung
  line. Put the code in a fence or a code span and the page passes. A page that is mostly one fenced program still fails.
- **A short `.txt` list**, such as tag names with addresses or package names: it is not mostly sentences. As a table in a
  Markdown page with some text it passes.
- **File types that are not in the list**, such as `.cfg` and `.conf`, a `.csv` that no reader recognises, and XML from other
  tools. These fail every time.

In a check on about 600 ordinary files of the listed document and program types, 3 failed. To accept such a file, first look
at its name in `not-compared.json` in the artifact. If it is under `not_read`, the word is `not-read`; if it is under
`outside_exports`, as for a rung line or a page that is mostly one program, the word is `outside`. Set it as
`accept-not-compared: not-read`, or both words with a space between. It then holds for every pull request, not for that one
file: `not-read` also accepts exports that could not be read, and `outside` also accepts real exports outside the folder.

A `paths:` filter on the workflow is no substitute: the workflow then does not run for an
export outside those paths.

A change that was compared in full passes with exit code 1, whatever it changes: the step's colour says whether everything
that was recognised as a changed PLC export was compared, not whether the change is right. The engineer who owns the change
decides that.

The outputs are `exit-code` (0, 1 and 3 as above; 2, 4 and 5 as on the command line, always a failed step), `coverage`
(`complete`, `partial` or `none`, of what was recognised as a PLC export) and `report-folder` (the report, the page, the JSON files and the summary, on the runner).
The step also fails when no file under `exports` is one that Rungstone compares, and, without an exit code, when `exports`
matches no file, when a commit is not in the checkout, and on a word `accept-not-compared` does not know. It needs Python 3.9
or later on the runner and is tried on `ubuntu-24.04` only.

### Limits

The action is a review aid. It recognises exports as they come out of the engineering tool, under any file name. It does not
find PLC logic that has been reshaped, encoded, quoted inside another file or packed: for example as Base 64 or hex text, as
YAML or INI values, in a Markdown table, block quote or code span, as text in a program, a web page or a Word file, inside an
SVG drawing, or in a text format that no Rungstone reader knows. It is not a
control against a person hiding a change: whoever can change the exports can usually change the workflow too. A person has to
read the changed files of a pull request, also when the step is green.

### What it does not do, and where the data goes

What it does not do, by design:

- **It posts no comments** on the pull request and changes nothing in the repository.
- **It needs no secrets.** It asks only for `contents: read`, and the checkout drops the token afterwards
  (`persist-credentials: false`; Rungstone also refuses a repository whose git config pulls in other files,
  which a kept token would add).
- **It pins every action by its full commit sha**, this repository's too. Update them on purpose, after reading what
  changed, not automatically.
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

Which files count for `what-changed` itself is described in [no-ai-mode.md](no-ai-mode.md#which-files-count).

What was tested and what was not: `.github/workflows/action.yml` in this repository runs the action on a GitHub runner on
changes made from the sample exports, one for each outcome above, and `tests/test_action.py` runs the same cases without
GitHub. The example workflow itself was run once on GitHub, on a pull request that added an export. No self-hosted, Windows or
macOS runner was tried. Try it on a branch of your repository before relying on it.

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
