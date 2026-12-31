# Fixtures for the ladder page (`diff --ladder-html`)

Written for Rungstone's tests (original content). None is a real project file.

- `v1/Filler.L5X`, `v2/Filler.L5X`: one program before and after a change. Routine `Fill` holds a rung with
  branches nested three deep (a leg added inside, a series contact removed), a timer whose preset changed, an
  unchanged counter, a rung whose comment alone changed, six unchanged rungs, a rung whose text is broken on
  purpose (never closed, and changed), a rung with a safety instruction (withheld), one removed rung and one added
  rung with an add-on instruction. `Purge` was removed, `Rinse` added, `Rate` (Structured Text) changed and `Idle`
  did not change.
- `v1/Filler_rungs.txt`, `v2/Filler_rungs.txt`: the first ten rungs (of each version) of `Fill` as ladder text.
