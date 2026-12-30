# How do I see a ladder rung change drawn before and after?

## Answer

Add `--html FILE` to `what-changed`, and it also writes one self-contained page that draws each changed ladder
rung before and after, side by side, with numbered sentences about each change. The page is experimental: its
drawings are built from the export and have not been compared with the vendor editor's view, so read the rung
text and the Markdown report alongside it.

## Command line (no AI model)

Run from the top folder of a Rungstone copy. The two files are `.L5X` fixtures written for Rungstone, in which
a `Jog` branch was removed from rung 0 of `Mixer/Interlocks`.

```sh
python3 -m rungstone what-changed fixtures/plc/graphical/rockwell/Mixer_v1.L5X fixtures/plc/graphical/rockwell/Mixer_v2.L5X --html .rungstone/examples/Mixer.html -o .rungstone/examples/Mixer.md
```

Output (exit code 1: something changed, needs attention or could not be read; 0 would mean no differences in
what Rungstone reads and compares):

````text
wrote .rungstone/examples/Mixer.md
````

Open `.rungstone/examples/Mixer.html` in a browser. The page holds no scripts and loads nothing from the
network. Side-by-side SVG drawings of each changed network are written to `.rungstone/examples/Mixer-drawings/`. The Markdown
report in `Mixer.md` is the same with or without `--html`. `what-changed` refuses to write a report inside an
input folder, or inside the repository with `--git`, except under that folder's top-level `.rungstone/`; add
`.rungstone/` to `.gitignore`.

To see the whole routine around the change, with the review questions beside the rungs, use `diff --ladder-html`
(also experimental):

```sh
python3 -m rungstone diff fixtures/plc/graphical/rockwell/Mixer_v1.L5X fixtures/plc/graphical/rockwell/Mixer_v2.L5X --ladder-html .rungstone/examples/Mixer-ladder.html -o .rungstone/examples/Mixer-diff.md
```

Output (exit code 1: there are changes):

````text
wrote .rungstone/examples/Mixer-diff.md
````

The page is `.rungstone/examples/Mixer-ladder.html`. [The ladder page](../no-ai-mode.md#the-ladder-page)
says what it draws and what it shows as text.

## In Claude Code or Codex

In Claude Code with the Rungstone plugin:

```
/rungstone:what-changed fixtures/plc/graphical/rockwell/Mixer_v1.L5X fixtures/plc/graphical/rockwell/Mixer_v2.L5X
```

The assistant writes the page to `.rungstone/reports/` and gives its path. Codex plugins have no slash
commands: ask in plain words, for example "Use Rungstone to show what changed between Mixer_v1.L5X and
Mixer_v2.L5X, with the rung page".

## What Rungstone does not read or do here

- The page is **experimental**. Rockwell `.L5X` rungs and PLCopen/OpenPLC ladder are drawn; other networks
  are shown as text with a note.
- Drawings are Rungstone's redrawings, not the editor's view; the export holds no positions.
- Tag data is not drawn on the rungs: a ladder timer preset shows as `?` in rung text. A change to it is
  listed in the *Tag data* section of the page and the report, and among the attention items when logic that
  was read uses the tag. See [Tag data in diff, review and what-changed](../no-ai-mode.md#tag-data-in-diff-review-and-what-changed).
- Safety-rated logic Rungstone detects is left out (here `Mixer/Guarding`, listed on the page as not compared);
  detection can miss a block. See
  [The visual page](../review-ai-changes.md#the-visual-page---html) and
  [exports-in-git.md](../exports-in-git.md#reading-the-page).

## Next

[How do I review PLC changes in git?](review-plc-changes-in-git.md)
