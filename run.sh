#!/usr/bin/env bash
# The compare step of the Rungstone GitHub Action (action.yml). It takes its settings from environment variables only.
# The same comparison as a workflow to copy: examples/ci/rungstone-what-changed.yml.
set -u +e
out=$(mktemp -d "$RUNNER_TEMP/rungstone-review.XXXXXX") || exit 1
echo "report-folder=$out" >> "$GITHUB_OUTPUT"
# summary.md in the report folder is the same text as the job summary
summary() { printf '%s\n' "$@" | tee -a "$out/summary.md" >> "$GITHUB_STEP_SUMMARY"; }
stop() { summary "## Rungstone what-changed: not run" "" "$1"; echo "::error::$2"; exit 1; }

cd "$REPO" || stop "The repository-path input is not a folder." "repository-path is not a folder"
if ! base=$(git rev-parse -q --verify --end-of-options "$BASE^{commit}") ||
   ! head=$(git rev-parse -q --verify --end-of-options "$HEAD^{commit}"); then
  stop "The base or the head commit is not in this checkout. Check out with fetch-depth 0; outside a pull request, set the base and head inputs." \
    "the base or the head commit is not in this checkout (fetch-depth: 0; outside a pull request, set base and head)"
fi
# compare from where the pull request branched off, as GitHub's own diff of a pull request does
base=$(git merge-base "$base" "$head") ||
  stop "The base and head commits have no common ancestor." "the base and head commits have no common ancestor"
# a wrong exports folder would compare nothing: stop instead
found=""
for rev in "$base" "$head"; do
  found="$found$(git ls-tree -r --name-only "$rev" -- "$EXPORTS" | head -n 1)"
done
[ -n "$found" ] || stop "No file is under the exports path at either commit. Set the exports input to the folder that holds the exports." \
  "the exports input matches no file at either commit"

rungstone="$ACTION_PATH/rungstone"
# Error text can name files from the exports. GitHub reads a log line that starts with :: as a command, so commands are
# off while Rungstone runs, until the same random word appears again.
word="rungstone-$(python3 -I -c 'import secrets; print(secrets.token_hex(16))')" || stop "Python 3 did not start." "python3 did not start"
echo "::stop-commands::$word"
# the JSON report (for the summary's counts) and the visual page, then the Markdown report
python3 "$rungstone" what-changed --git "$base" "$head" --repo "$REPO" --path "$EXPORTS" \
  --json -o "$out/what-changed.json" --html "$out/what-changed.html"
code=$?
python3 "$rungstone" what-changed --git "$base" "$head" --repo "$REPO" --path "$EXPORTS" -o "$out/what-changed.md"
code_md=$?
echo
echo "::$word::"
case "$code_md" in 0|1) ;; *) code=$code_md ;; esac
echo "exit-code=$code" >> "$GITHUB_OUTPUT"

# The summary is fixed text and numbers read from the JSON report. It holds no text from the exports
# (no names, comments or messages), so nothing in an export can change what it says.
python3 -I - "$out/what-changed.json" "$code" "$base" "$head" > "$out/summary.md" <<'PY'
import json, re, sys
path, code, base, head = sys.argv[1:5]
sha = lambda v: v[:12] if re.fullmatch(r"[0-9a-f]{7,64}", v) else "(not shown)"
print("## Rungstone what-changed: %s -> %s" % (sha(base), sha(head)))
print()
try:
    with open(path, encoding="utf-8") as f:
        r = json.load(f)
    s = r["summary"]
except (OSError, ValueError, KeyError, TypeError):
    print("Exit code %d. No report was written: see this step's log." % int(code))
    sys.exit(0)
def n(*keys):
    v = s
    for k in keys:
        v = v.get(k) if isinstance(v, dict) else None
    return v if isinstance(v, int) and not isinstance(v, bool) else "?"
if int(code) not in (0, 1):
    print("**Exit code %d: this is not a finished comparison.** Nothing could be read, or Rungstone stopped. Do not take "
          "the counts below as a review; see this step's log." % int(code))
    print()
print("Exit code %d. This summary shows counts only. The attention list, the review questions and "
      "everything that could not be read or compared are in what-changed.md and what-changed.html in "
      "this run's artifact. The report describes the change; it does not say whether the change is right." % int(code))
print()
print("| In the report | Count |")
print("|---|---|")
for label, keys in (("Needs the engineer's attention", ("attention",)), ("Review questions", ("questions",)),
                    ("Files not read", ("gaps", "not_read")), ("Files or parts read in part", ("gaps", "partly_read")),
                    ("Safety-related items excluded", ("gaps", "safety_excluded")),
                    ("Kinds of content never compared by Rungstone", ("gaps", "never_compared")),
                    ("Textual POUs / routines changed", ("textual_routines_changed",)),
                    ("Graphical POUs / routines changed", ("graphical_routines_changed",)),
                    ("POUs / routines added", ("routines_added",)), ("POUs / routines removed", ("routines_removed",)),
                    ("Tags added", ("tags_added",)), ("Tags removed", ("tags_removed",)), ("Tags changed", ("tags_changed",)),
                    ("Data type changes", ("data_types_changed",)), ("Declarations changed", ("declarations_changed",)),
                    ("Task changes", ("tasks_changed",)), ("I/O mapping changes", ("io_links_changed",))):
    print("| %s | %s |" % (label, n(*keys)))
PY
cat "$out/summary.md" >> "$GITHUB_STEP_SUMMARY"
case "$code" in
  0|1) exit 0 ;;
  *) echo "::error::rungstone what-changed exited with $code (2 usage, 3 input or nothing it can read, 4 network refused, 5 internal error)"; exit 1 ;;
esac
