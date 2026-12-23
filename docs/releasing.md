# Releasing Rungstone

The steps, in order. Each says who does it: **owner** (the repository owner, by hand) or **automatic** (GitHub
Actions, `.github/workflows/directory.yml`). Nothing is published by a merge to `main` or by a pull request: the
directory edition is published only by a `v<version>` tag run, or by a manual run of the workflow from `main` that
names that tag. Both build the tag's commit.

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

Tag the merge commit on `main` as `v<version>` (the same version as plugin.json) and push the tag. The tag run has
its own concurrency group (`directory-release`), so the run the merge started, later pushes to `main` and pull
request runs cannot cancel or displace it. Only another release run (a second tag or a manual run) waits in the
same group, so push one release tag at a time.

## 5. Directory publish (automatic, owner checks it)

The tag run checks out the tag's commit and runs the unit tests and the directory build there. Then the release
gate stops the run before anything is pushed if:

- the tag does not equal `v` plus plugin.json's version at that commit;
- the commit the run built is not the tag's commit;
- the tag is not on `main`;
- the built edition differs from the `directory` branch while its version equals the one already published there.

Then it pushes the `directory` branch. The owner checks that the run passed and that the `directory` branch's
plugin.json shows the new version.

**If the tag run was cancelled, or failed for a reason outside the code** (a runner or network fault), re-run that
same run from its page on GitHub (re-run all jobs). It runs again on the tag's commit with the same gate.

**If it cannot be re-run**, start the workflow by hand from `main` (Actions, *directory edition*, *Run workflow*,
branch `main`) and give the tag, `v<version>`, as the input. The manual run checks out that tag, not `main`'s head,
and the gate also refuses unless `main` still points at the tag's commit. So it publishes exactly what the tag
holds, or nothing.

**If the gate refused, or the tests or build failed on the tag's commit,** the tag holds something that must not be
published. Do not move or reuse the tag: fix the cause on `main` in a new pull request with a new version, and tag
that. The same applies once `main` has moved past the tag and the tag run did not publish: release a new version.

## 6. GitHub release (owner)

Build the packages (step 2) from the tag's commit and create the GitHub release for the tag with the five files
from `dist/`: `rungstone-plc.skill`, `rungstone-hmi-scada.skill`, `rungstone-ops.skill`,
`rungstone-codex-<version>.zip` and `rungstone-grok-<version>.zip`. The release notes in
`docs/releases/<version>.md` use links relative to the repository, which do not work on a release page: for the
release body, use a copy whose links point at the files at the tag (`https://github.com/<owner>/<repo>/blob/v<version>/...`).
The Grok guide's download link works only once this release has its Grok file.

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
