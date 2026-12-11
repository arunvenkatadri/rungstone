# Contributing to Rungstone

All tooling is Python 3.9+ standard library and works only on the files in this repository.

- **Unit tests** live in `tests/`. Run them with Python's built-in `unittest` test discovery from the repository root.
- **Shared code** lives in `shared/`. `tools/sync_shared.py` copies it into each skill's `scripts/_shared/` folder
  (its `--check` option only reports stale copies). Never edit `scripts/_shared/` directly.
- **Standalone `.skill` packages** are built into `dist/` by `tools/build_skills.py`.
- **Directory edition (skills only).** `plugins/rungstone/` is the folder submitted to the Claude plugin directory
  (the portal reads `main` and takes one submission per repository and folder). `tools/build_directory.py`
  regenerates it: the manifest with a skills-only description, the icon, the license, `README.md` and
  `PRIVACY.md` from `editions/directory/`, and the three skills with their reference docs. Each `SKILL.md` there
  comes from `editions/directory/skills/`, a variant that does the work by reading instead of running scripts;
  keep its frontmatter and its read-only and safety rules identical to the main `SKILL.md`. Reference lines that
  tell Claude to run a script are rewritten by `PATCHES` in the build, which fails when one no longer matches.
  Never edit `plugins/rungstone/` by hand: change the sources, rerun the build and commit the folder.
  `tests/test_directory_lint.py` fails when the folder is out of date or breaks a directory rule (file types,
  450 KiB of text, script paths, command lines, installs, secrets wording), and
  `.github/workflows/directory.yml` runs the tests and the build check on every push and pull request.
- **Manifests** are checked with the Claude Code plugin validator in strict mode.
- **OpenPLC compile check (optional, needs Docker).** `tools/matiec/Dockerfile` builds OpenPLC's own copy of the
  MatIEC compiler into an image named `rungstone-matiec`. `tools/compile_openplc.py` then compiles OpenPLC
  translations with `iec2c` and `gcc` inside that image, with networking off. This is the one exception to the
  standard-library rule, it is for maintainers only, and the skills never call it. The matching test runs when
  `RUNGSTONE_COMPILE=1` is set.

Rules for changes:

- Keep every skill self-contained, `SKILL.md` files under 500 lines, and every file under 256 KiB.
- New fixtures must be original content written for this repository.
- Scripts must work offline, use only the files they are given, and read customer files as text only.
