# Keeping PLC exports in git, and reviewing each change

Software teams keep code in git and review every change as a diff. A controls team can do the same with the
text exports of its PLC projects, and Rungstone can show each change as a report and as a page with the changed
rungs drawn before and after. Rungstone only reads the repository: it never checks anything out, never changes
the working tree or the index, never runs hooks, and writes nothing into the repository.

## Set up

1. **Export in a text format Rungstone reads**: Studio 5000 `.L5X` (whole controller or per program),
   CODESYS/OpenPLC PLCopen XML, TIA Portal SimaticML or `.scl`, TwinCAT `.TcPOU`/`.TcGVL`/`.TcDUT` (see the
   README's supported formats). Binary projects (`.ACD`, `.ap*`, `.project`) can be committed too, but they are
   only listed as not read.
2. **Keep one folder of exports**, for example `plc/`, always exported the same way and with the same scope, so
   two commits compare like with like. Do not hand-edit the exports.
3. **One change, one commit.** Export after each change you want reviewed on its own, commit with a message
   that says what changed and why, and keep the changelog entry in the same commit. A commit that holds three
   unrelated edits gives a report that mixes them.
4. Optional: `python3 -m rungstone git-setup --write` makes plain `git diff` show TwinCAT and PLCopen files as
   readable text (see [git-diff-review.md](git-diff-review.md)).

## Review a commit

```
# the last commit
python3 -m rungstone what-changed --git HEAD~1 HEAD --path plc --html .rungstone/reports/HEAD.html -o .rungstone/reports/HEAD.md

# any two commits, tags or branches
python3 -m rungstone what-changed --git v1.4 v1.5 --path plc --html .rungstone/reports/v1.5.html -o .rungstone/reports/v1.5.md

# a commit against what is in the folder now (exported, not committed yet)
python3 -m rungstone what-changed --git HEAD --path plc --html .rungstone/reports/uncommitted.html
```

Run these from the repository's top folder. Open the `.html` file in a browser. The reports go under
`.rungstone/`, the one folder inside the repository a report may be written to (Rungstone never reads it as an
export); add the line `.rungstone/` to `.gitignore` so the reports are not committed. A report can also go
anywhere outside the repository, for example `--html ../review/HEAD.html`.
`--path` names folders or files relative to the repository's top folder (no wildcards). A `--path` that matches no
file in either revision (or in the working tree, with one revision) stops the command with an input error (exit 3)
rather than a report that would read as "no differences" for files it never looked at.
`--repo <folder>` points at a repository other than the current folder. Outside a git repository the command
stops and says so. A repository that is a partial clone, or whose config pulls in other files, is refused (see
[git-diff-review.md](git-diff-review.md)).

To review every commit of a branch one by one, run the command once per commit with `<commit>~1 <commit>`.
[review-every-commit.md](review-every-commit.md) has copy-paste recipes: a loop over a range of commits, an
example GitHub Actions workflow for pull requests, an optional git hook you install yourself, and
`changelog-draft`, which drafts the changelog entry for a commit from the same comparison.

## Reading the page

The top of the page lists every changed rung and network with a link down to it, then what needs the
engineer's attention and everything that could not be read or compared. Under each pair of drawings the
sentences about that rung are numbered, and each number also sits on the element it is about in the drawings;
the attention questions about an element are numbered under its sentence (1a, 1b). A removed element leaves a
dashed ghost ("was here") in the after drawing and an added one a dashed slot ("added here") in the before
drawing where its neighbours are the same on both sides; a removed branch leg leaves a dashed ghost leg.
Branch legs and instructions that now run in another order have their own sentence (Rungstone does not work
out whether the result changes), with an attention question when what moved touches the same tag; a rung that
moved is said as a move; a rung the comparison could not explain says "this rung changed and Rungstone could not
say exactly what: read the rung text" and is in the attention list; control-flow instructions (AFI, JMP, JSR, MCR...) are drawn light blue with an inner frame,
and adding, removing or moving one is an attention question that says what it does. Rungs and networks that
are not drawn are shown as text, with the numbers beside the rows. If the numbered sentences and the marks in a
drawing do not match, the rung says so and asks you to read its rung text, which is always under the drawings:
laid out one branch leg per line, before and after side by side, with the drawing's marks and numbers on its
instructions, and the exact one-line text under it for copying.
[review-ai-changes.md](review-ai-changes.md) describes what is drawn and how.

## How the files are read

The two revisions are read with git's plumbing commands only (`ls-tree`, `cat-file`, `diff --name-status`
between two commits) into a temporary folder outside the repository, which is removed afterwards. Every git
call runs with the repository's own commands switched off (hooks, filters, fsmonitor, external diff, pager) and
every network transport refused. With one revision, the working-tree files are read as plain files.

The report and page describe what changed in what Rungstone reads, and list everything it could not read or
compare. They do not say whether a change is right: the engineer who owns the change decides, under the site's
change procedure.
