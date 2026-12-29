#!/usr/bin/env bash
# Review every commit in a range on your own machine: one what-changed report, one visual page and one
# changelog draft per commit, each commit against its first parent.
#
# Run it inside the repository that holds your PLC exports:
#   bash /path/to/rungstone-main/examples/ci/review-commits.sh main..feature plc
#   bash /path/to/rungstone-main/examples/ci/review-commits.sh v1.4..v1.5 plc ../review
#
# Arguments: a git range (anything `git rev-list` takes), the exports folder from the top of the repository
# (default plc), and the folder for the reports (default .rungstone/reports, the one folder inside the repository
# Rungstone may write to; add .rungstone/ to .gitignore). A relative report folder is taken from the top of the
# repository. It only reads the repository and writes only into that folder. A changelog draft that already
# exists is kept, never overwritten. It exits 1 if git or any comparison fails, also when a commit and its parent hold
# no file there that Rungstone can read, and 2 on a usage error.
set -u
range=${1:?give a range of commits, for example main..feature}
exports=${2:-plc}
out=${3:-.rungstone/reports}
tool="$(cd "$(dirname "$0")/../.." && pwd)/rungstone"
top=$(git rev-parse --show-toplevel) || { echo "review-commits: not inside a git repository" >&2; exit 2; }
cd "$top" || exit 2
revs=$(git rev-list --reverse "$range") || { echo "review-commits: git could not list the range $range" >&2; exit 2; }
if [ -z "$revs" ]; then
  echo "review-commits: the range $range holds no commits" >&2
  exit 2
fi
first=${revs%%$'\n'*}
last=${revs##*$'\n'}
start=$(git rev-parse -q --verify "$first~1") || start=$first
if [ -z "$(git ls-tree -r --name-only "$start" -- "$exports" | head -n 1)$(git ls-tree -r --name-only "$last" -- "$exports" | head -n 1)" ]; then
  echo "review-commits: no file is under $exports at either end of $range; give the exports folder" >&2
  exit 2
fi
mkdir -p "$out"
status=0
for c in $revs; do
  short=$(git rev-parse --short "$c") || { status=1; continue; }
  python3 "$tool" what-changed --git "$c~1" "$c" --path "$exports" --html "$out/$short.html" -o "$out/$short.md"
  code=$?
  case $code in
    0|1) draft="$out/$short-changelog-draft.md"
         if [ -e "$draft" ]; then
           echo "$short: kept the existing $draft"
         else
           # 0 or 1: the draft is written (1 when part of the input was not read, which --exit-zero never hides)
           python3 "$tool" changelog-draft --git "$c~1" "$c" --path "$exports" -o "$draft" --exit-zero
           dcode=$?
           if [ "$dcode" -gt 1 ]; then
             echo "$short: changelog-draft failed (exit $dcode)" >&2
             status=1
           fi
         fi
         echo "$short: $(git log -1 --format=%s "$c") -> $out/$short.md (exit $code)" ;;
    *) echo "$short: rungstone what-changed exited with $code (2 usage, 3 input or nothing it can read, 4 network refused, 5 internal error)" >&2
       status=1 ;;
  esac
done
exit $status
