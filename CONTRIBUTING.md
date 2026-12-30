# Contributing to Rungstone

All tooling is Python 3.9+ standard library and works only on the files in this repository.

- **Unit tests** live in `tests/`. Run them with Python's built-in `unittest` test discovery from the repository root.
- **Shared code** lives in `shared/`. `tools/sync_shared.py` copies it into each skill's `scripts/_shared/` folder
  (its `--check` option only reports stale copies). Never edit `scripts/_shared/` directly.
- **Standalone `.skill` packages** are built into `dist/` by `tools/build_skills.py`.
- **Directory edition (skills only).** `tools/build_directory.py` writes the files the plugin directory receives to
  `dist/directory/` (its `--branch` option also commits them to the local `directory` branch): the manifest, README,
  license, privacy note, images, and the three skills with their reference docs. Each `SKILL.md` there comes from
  `editions/directory/skills/`, a variant that does the work by reading instead of running scripts; keep its
  frontmatter and its read-only and safety rules identical to the main `SKILL.md`. Reference lines that tell
  Claude to run a script are rewritten by `PATCHES` in the build, which fails when one no longer matches. No
  `.py` or `.html` file ships, and non-image files stay under 450 KiB. On every pull request and
  push to `main`, `.github/workflows/directory.yml` runs the unit tests and builds it without publishing. It
  pushes the `directory` branch, which the directory tracks, only on a `v<version>` release tag or a manual run
  from `main` that names that tag; both build the tag's commit (see [docs/releasing.md](docs/releasing.md)). `tests/test_directory_lint.py` holds that tree to the directory's file rules.
- **Command line (no-AI mode).** `rungstone/` is the `python3 -m rungstone` entry point described in
  `docs/no-ai-mode.md`. Each subcommand calls a script's own `main()` and adds no analysis; put new logic in the
  script. Every command runs under `rungstone/netguard.py`, and every git call goes through
  `skills/rungstone-plc/scripts/git_safe.py` (never call git another way). `tests/test_cli.py` runs every
  subcommand on the fixtures; its independent audit-hook test checks that no command's own code makes a socket
  call, and `tests/test_git_safe.py` checks that git children run no repository-configured command and use no
  transport. Audit hooks do not see child processes, which is why git is covered separately. It is not part of the directory, `.skill`, Codex or
  Grok packages.
- **What Rungstone says it is.** The README, the manifests, the Codex and Grok packages, the directory listing and
  `llms.txt` introduce it with the same sentence and the same install commands (`tests/test_same_words.py`).
  `tools/assistant_check/` asks the AI assistants on your machine a fixed list of questions and records whether they
  mention Rungstone; read what it sends and costs at the top of its script first.
- **Manifests** are checked with the Claude Code plugin validator in strict mode.
- **OpenPLC compile check (optional, needs Docker).** `tools/matiec/Dockerfile` builds OpenPLC's own copy of the
  MatIEC compiler into an image named `rungstone-matiec`. `tools/compile_openplc.py` then compiles OpenPLC
  translations with `iec2c` and `gcc` inside that image, with networking off. This is the one exception to the
  standard-library rule, it is for maintainers only, and the skills never call it. The matching test runs when
  `RUNGSTONE_COMPILE=1` is set.

Rules for changes:

- Keep every skill self-contained, `SKILL.md` files under 500 lines, and every file under 256 KiB.
- New fixtures must be original content written for this repository.
- Scripts must make no network calls, use only the files they are given, and read customer files as text only.
