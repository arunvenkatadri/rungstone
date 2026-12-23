# Releasing Rungstone

The steps, in order. Each says who does it: **owner** (the repository owner, by hand) or **automatic** (GitHub
Actions, `.github/workflows/directory.yml`). Nothing is published by a merge to `main`: the directory edition is
published only by a `v<version>` tag or a manual run of the workflow from `main`.

## 1. Release pull request (owner, or a contributor the owner asks)

- Set the new `version` in `.claude-plugin/plugin.json`. It is the only place the version is set; the release
  gate, the directory, Codex and Grok builds and `python3 -m rungstone --version` read it from there.
- Add `docs/releases/<version>.md` and list it in [docs/releases/README.md](releases/README.md). Every claim names
  the test or recorded run in this repository that shows it, and the known limits are stated.
- Point the download link in [docs/grok-bot.md](grok-bot.md) at the new release.
- `tests/test_release_version.py` fails when any of these disagree.

## 2. Checks (owner runs them locally; automatic on the pull request)

- Full suite: `python3 -m unittest discover -s tests -p 'test_*.py'`.
- The four builds: `python3 tools/build_directory.py`, `python3 tools/build_skills.py`,
  `python3 tools/build_codex.py`, `python3 tools/build_grok.py`. Each exits 0.
- GitHub checks on the pull request: `build` (suite and directory build) and `matiec` (MatIEC compile). Read their
  results on the pull request; do not merge on a red or missing check.

## 3. Merge (owner)

Merge the release pull request into `main`.

## 4. Tag (owner)

Tag the merge commit on `main` as `v<version>` (the same version as plugin.json) and push the tag.

## 5. Directory publish (automatic, owner checks it)

The tag push runs the workflow: unit tests, the directory build, then the release gate, which stops the run if
the tag does not equal `v` plus plugin.json's version, if the tag is not on `main`, or if the built edition
changed while its version equals the one already on the `directory` branch. Then it pushes the `directory`
branch. The owner checks that the run passed and that the `directory` branch's plugin.json shows the new version.
If the run failed, fix the cause on `main`; a manual run of the workflow from `main` publishes again.

## 6. GitHub release (owner)

Build the packages (step 2) and create the GitHub release for the tag with the five files from `dist/`:
`rungstone-plc.skill`, `rungstone-hmi-scada.skill`, `rungstone-ops.skill`, `rungstone-codex-<version>.zip` and
`rungstone-grok-<version>.zip`. Use the release notes from `docs/releases/<version>.md`. The Grok guide's
download link works only once this release has its Grok file.

## 7. Directory appeal (owner)

Each push of the `directory` branch is a new submission. The directory's automated policy check refuses any text
change in a plugin with commands, on PLC and file-format terms the skills cannot drop, so every release needs one
appeal: in the directory portal, open the refused submission and appeal the decision (one appeal per decision).
Say what changed, that the flagged lines are PLC and vendor terms and not links or commands, and name the
`directory` commit the workflow pushed.

## 8. Portal description (owner)

If the listing text changed, update the description in the directory portal. The portal text is not in this
repository, so no test reads it: check it by hand against the README's *Where your data goes* section (read-only,
never connects to a PLC or plant network, and what the assistant reads is sent to whichever provider or cloud runs
the model) and against the claims `test_no_local_claims` in `tests/test_wording_lint.py` refuses in the repository's own text.

## 9. Full edition and other listings (owner, when they should carry the release)

- The `full` branch (hooks and the historian connector) is updated by merging `main` into it; its plugin.json
  version and the historian server's `SERVER_VERSION` are set there.
- The Codex listing takes `rungstone-codex-<version>.zip` through OpenAI's own portal.
