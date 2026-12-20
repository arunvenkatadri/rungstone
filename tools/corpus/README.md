# Corpus run: Rungstone over public PLC projects

These scripts run Rungstone's command line over PLC, HMI and SCADA files from public repositories, so a change
can be compared before and after on real exports, not only on the authored fixtures. They are a maintainer
tool: nothing here runs in CI, on install, or from the test suite, and none of it is in the plugin editions.

What is kept in this repository is only `manifest.json`: for each of 148 public repositories its URL, the
commit used, its SPDX licence as GitHub reported it when the corpus was chosen (December 2026), and the format
it was chosen for. No file, excerpt or path from those repositories is committed, and no result from a run
should be committed or posted either. Fixtures that reproduce a pattern seen in the corpus are written by
hand.

## Running it

Everything goes into one folder outside this checkout (the scripts refuse a folder inside it). It needs git
and Python 3.9 or later, nothing else.

```sh
DEST=$HOME/rungstone-corpus          # any folder outside the checkout
python3 -I tools/corpus/reclone.py "$DEST"        # fetch the repositories at the manifest commits (a few hundred MB)
python3 -I tools/corpus/select_files.py "$DEST"   # choose the files to run on: writes $DEST/run.json
python3 -I tools/corpus/run.py --rungstone . --dest "$DEST" --name before
# ... change Rungstone, or check out another branch ...
python3 -I tools/corpus/run.py --rungstone . --dest "$DEST" --name after
python3 -I tools/corpus/summary.py "$DEST" before after
```

`--rungstone` can point at any Rungstone checkout, so two checkouts can be compared without switching
branches. `--only FORMAT` and `--project ID` limit a run; `--jobs` sets how many projects run at once.

`reclone.py` fetches each repository at the commit in the manifest with the 20 commits before it (some files
are compared with an earlier revision), as a sparse checkout of PLC, HMI and SCADA file types only. A
repository that has been deleted or rewritten since is reported and skipped.

## What the run does

For each chosen file: `parse`, `check`, `deps`, a file compared with itself (`diff F F`, which should show no
change), `lockin` and the graph redrawing (`graphics.py`). For a file with an earlier revision: `diff` and
`review` of the two. For a folder project (TwinCAT, several files): `parse`, `check`, `deps`, `diff` and
`lockin` of the folder. Each run records the exit code, whether Python printed a traceback, a timeout,
time, peak memory and the output.

`summary.py` counts per format: crashes, timeouts, files refused or not recognised, parser warnings,
routines read, safety items excluded, check findings by severity and by rule, graph gaps, self-diffs that
reported a change, and revision pairs that reported no change. A count going down is not proof of a fix and a
count going up is not proof of a fault: read a sample of what moved.

`rung_text_roundtrip.py FILE ...` lays out every rung of the given L5X and L5K files as the what-changed page
does and checks the page's rule on each: the text a browser shows, whitespace removed, equals the rung text,
whitespace removed. It prints how many rungs were laid out and why the others are shown as one line, and exits 1
when a laid-out rung breaks the rule. Run it with `python3 -I` from an empty folder, with the files as arguments.

## Treat every fetched file as untrusted data

- Nothing from a fetched repository is ever run. `run.py` starts `python3 -I` on Rungstone's own scripts with
  the corpus files as arguments, from a working folder inside `DEST`; `-I` keeps Python from importing
  anything from the current folder or the environment.
- `reclone.py` and `select_files.py` switch off git hooks, LFS filters, fsmonitor and symbolic links, and
  allow only https.
- Run the scripts as a normal user, not in a folder that holds anything else you care about.

## Updating the manifest

When the manifest changes, record the date in `selected`, keep each entry to the five fields above, and
include only repositories whose licence allows the files to be read and tested. Leave out a repository with
no licence. A repository that contains safety-rated logic can stay: Rungstone excludes that logic itself,
and the run counts what was excluded.
