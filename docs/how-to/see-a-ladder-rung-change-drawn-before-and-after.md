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

Output (exit code 1: something changed or needs attention):

````text
wrote .rungstone/examples/Mixer.md
````

Open `.rungstone/examples/Mixer.html` in a browser. The page holds no scripts and loads nothing from the
network. Side-by-side SVG drawings of each changed network are written to `.rungstone/examples/Mixer-drawings/`. The Markdown
report in `Mixer.md` is the same with or without `--html`. Inside a git repository, `.rungstone/` is the one
folder in it a report may be written to; add it to `.gitignore`.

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
- Safety-rated logic is excluded (here `Mixer/Guarding`, listed on the page as not compared). See
  [The visual page](../review-ai-changes.md#the-visual-page---html) and
  [exports-in-git.md](../exports-in-git.md#reading-the-page).

## Next

[How do I review PLC changes in git?](review-plc-changes-in-git.md)
