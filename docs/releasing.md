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

Tag the merge commit on `main` as `v<version>` (the same version as plugin.json) and push the tag. Every tag run
and every manual run has a concurrency group of its own, named by its run id (`directory-release-<run id>`). GitHub
cancels a pending run only for a newer run in the same group, and no other run is ever in that group, so no other
run (the run the merge started, later pushes, pull requests, another tag or a manual run) can cancel or displace
the tag run. Release runs therefore do not wait for each other. If two run at once, both build on the same
`directory` commit; the push is not forced, so only the first to push gets in and the other fails at the push,
and the gate (step 5) refuses any version that is not above the one published. Push one release tag at a time all
the same, and wait for its run to finish before the next.

## 5. Directory publish (automatic, owner checks it)

The tag run checks out the tag's commit and runs the unit tests and the directory build there. Then the release
gate stops the run before anything is pushed if:

- the tag does not equal `v` plus plugin.json's version at that commit;
- the commit the run built is not the tag's commit;
- the tag is not on `main`;
- the version is not strictly above the version on the `directory` branch, compared as numbers part by part
  (0.10.0 is above 0.9.0), or either version is not `MAJOR.MINOR.PATCH`. An equal version is refused too (with
  its own message when the edition changed under it), so an old tag, re-run or newly pushed on an old commit,
  cannot publish an older or the same edition over a newer one.

Then it pushes the `directory` branch, without force. The owner checks that the run passed and that the `directory` branch's
plugin.json shows the new version.

**If the tag run was cancelled, or failed for a reason outside the code** (a runner or network fault, or the push
was rejected because another release run pushed first), first look at the `directory` branch's plugin.json. Re-run
the run from its page on GitHub (re-run all jobs) only while that version is still below the tag's. The re-run
builds the tag's commit again on the current `directory` branch with the same gate, and the gate refuses it once
the same or a newer version is published; in that case there is nothing to re-run, and a fix needs a new version.

**If it cannot be re-run** (and the published version is still below the tag's), start the workflow by hand from `main` (Actions, *directory edition*, *Run workflow*,
branch `main`) and give the tag, `v<version>`, as the input. The manual run checks out that tag, not `main`'s head,
and the gate also refuses unless `main` still points at the tag's commit. So it publishes exactly what the tag
holds, or nothing; the version rule above applies to it as well.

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

## 10. PyPI (automatic when the GitHub release is published; owner sets it up once and approves each run)

`.github/workflows/publish-pypi.yml` runs only when a GitHub release is published, or by hand from a tag. It stops
unless it runs on the tag `v<version>` (plugin.json's version at that commit) and that commit is on `main`. It builds the wheel and the sdist, runs
`tools/check_package.py` on them, waits for the owner's approval in the `pypi` environment, and uploads exactly those
two files. PyPI never accepts the same version twice, so a mistake needs a new version.

**Before the first release after this file is on `main`, in this order (owner, once):**

1. In this repository's settings, *Environments*, create `pypi`. Add yourself as a required reviewer, and under
   *Deployment branches and tags* allow only tags matching `v*`. Do this first: GitHub creates a missing environment
   by itself on the first run, with no reviewer.
2. On PyPI, signed in with two-factor authentication, open *Your account*, *Publishing*, and add a pending publisher
   for GitHub: project `rungstone`, owner `arunvenkatadri`, repository `rungstone`, workflow `publish-pypi.yml`,
   environment `pypi`. No API token is made or stored. A pending publisher does not hold the name: it is taken only by
   the first upload.

**On each release (owner):** open the run the release started, read the *build* job's result, and approve the `pypi`
step. If you skip the setup, the upload step fails and nothing is published.

**By hand:** Actions, *publish to PyPI*, *Run workflow*, and choose the tag `v<version>` under *Use workflow from*. A run
from a branch stops before it builds anything.
