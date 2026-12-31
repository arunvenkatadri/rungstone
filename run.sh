#!/usr/bin/env bash
# The compare step of the Rungstone GitHub Action (action.yml). It takes its settings from environment variables only.
# A workflow to copy that uses it: examples/ci/rungstone-what-changed.yml.
set -u +e
out=$(mktemp -d "$RUNNER_TEMP/rungstone-review.XXXXXX") || exit 1
echo "report-folder=$out" >> "$GITHUB_OUTPUT"
# summary.md in the report folder is the same text as the job summary
summary() { printf '%s\n' "$@" | tee -a "$out/summary.md" >> "$GITHUB_STEP_SUMMARY"; }
stop() { summary "## Rungstone what-changed: not run" "" "$1"; echo "::error::$2"; exit 1; }

# what the workflow accepts as a pass although it was not compared; a word that is not known is not passed over
set -f
for w in ${ACCEPT//,/ }; do
  case "$w" in
    outside|safety|not-read) ;;
    *) stop "The accept-not-compared input holds a word that is not one of outside, safety, not-read." \
         "accept-not-compared takes only outside, safety and not-read" ;;
  esac
done
set +f

cd "$REPO" 2>/dev/null || stop "The repository-path input is not a folder." "repository-path is not a folder"
if ! base=$(git rev-parse -q --verify --end-of-options "$BASE^{commit}" 2>/dev/null) ||
   ! head=$(git rev-parse -q --verify --end-of-options "$HEAD^{commit}" 2>/dev/null); then
  stop "The base or the head commit is not in this checkout. Check out with fetch-depth 0; outside a pull request, set the base and head inputs." \
    "the base or the head commit is not in this checkout (fetch-depth: 0; outside a pull request, set base and head)"
fi
# compare from where the pull request branched off, as GitHub's own diff of a pull request does
base=$(git merge-base "$base" "$head" 2>/dev/null) ||
  stop "The base and head commits have no common ancestor." "the base and head commits have no common ancestor"
# a wrong exports folder would compare nothing: stop instead
found=""
for rev in "$base" "$head"; do
  found="$found$(git ls-tree -r --name-only "$rev" -- "$EXPORTS" 2>/dev/null | head -n 1)"
done
[ -n "$found" ] || stop "No file is under the exports path at either commit. Set the exports input to the folder that holds the exports." \
  "the exports input matches no file at either commit"

rungstone="$ACTION_PATH/rungstone"
# Error text can name files from the repository. GitHub reads a log line that starts with :: as a command, so commands are
# off while Rungstone runs, until the same random word appears again.
word="rungstone-$(python3 -I -c 'import secrets; print(secrets.token_hex(16))')" || stop "Python 3 did not start." "python3 did not start"
echo "::stop-commands::$word"
# the JSON report (for the summary) and the visual page, then the Markdown report
python3 "$rungstone" what-changed --git "$base" "$head" --repo "$REPO" --path "$EXPORTS" \
  --json -o "$out/what-changed.json" --html "$out/what-changed.html"
code=$?
python3 "$rungstone" what-changed --git "$base" "$head" --repo "$REPO" --path "$EXPORTS" -o "$out/what-changed.md"
code_md=$?
case "$code_md" in 0|1) ;; *) code=$code_md ;; esac
# the job summary, and whether the step passes: action_summary.py
python3 -I "$ACTION_PATH/action_summary.py" "$out" "$code" "$base" "$head" "$REPO" "$EXPORTS" "$ACCEPT"
made=$?
echo
echo "::$word::"
# four lines of fixed words: the exit code, the coverage, pass or fail, and what to say in the log
{ read -r code; read -r coverage; read -r result; read -r line; } 2>/dev/null < "$out/step"
rm -f "$out/step"
if [ "$made" != 0 ] || [ -z "${result:-}" ]; then
  echo "exit-code=5" >> "$GITHUB_OUTPUT"
  stop "Rungstone stopped before the summary was finished (exit code 5): see this step's log." \
    "the summary could not be made (5 internal error)"
fi
printf 'exit-code=%s\ncoverage=%s\n' "$code" "$coverage" >> "$GITHUB_OUTPUT"
cat "$out/summary.md" >> "$GITHUB_STEP_SUMMARY"
if [ "$result" != pass ]; then echo "::error::$line"; exit 1; fi
if [ "$code" = 0 ] && [ -n "$line" ]; then echo "::notice::$line"
elif [ -n "$line" ]; then echo "::warning::$line Accepted by the accept-not-compared input."; fi
exit 0
