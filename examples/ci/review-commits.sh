#!/usr/bin/env bash
# Review every commit in a range on your own machine: one what-changed report, one visual page and one
# changelog draft per commit, each commit against its first parent.
#
# Run it from the top folder of the repository that holds your PLC exports:
#   bash /path/to/rungstone-main/examples/ci/review-commits.sh main..feature plc
#   bash /path/to/rungstone-main/examples/ci/review-commits.sh v1.4..v1.5 plc ../review
#
# Arguments: a git range (anything `git rev-list` takes), the exports folder (default plc), and the folder for
# the reports (default .rungstone/reports, the one folder inside the repository Rungstone may write to; add
# .rungstone/ to .gitignore). It only reads the repository and writes only into that folder.
set -u
range=${1:?give a range of commits, for example main..feature}
exports=${2:-plc}
out=${3:-.rungstone/reports}
tool="$(cd "$(dirname "$0")/../.." && pwd)/rungstone"
mkdir -p "$out"
status=0
for c in $(git rev-list --reverse "$range"); do
  short=$(git rev-parse --short "$c")
  python3 "$tool" what-changed --git "$c~1" "$c" --path "$exports" --html "$out/$short.html" -o "$out/$short.md"
  code=$?
  case $code in
    0|1) python3 "$tool" changelog-draft --git "$c~1" "$c" --path "$exports" -o "$out/$short-changelog-draft.md" --exit-zero
         echo "$short: $(git log -1 --format=%s "$c") -> $out/$short.md (exit $code)" ;;
    *) echo "$short: rungstone what-changed exited with $code (2 usage, 3 input, 4 network refused, 5 internal error)"
       status=1 ;;
  esac
done
exit $status
