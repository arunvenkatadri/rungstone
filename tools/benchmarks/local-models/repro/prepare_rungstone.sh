#!/bin/bash
# prepare_rungstone.sh COMMIT DEST [--read-only] : export Rungstone at COMMIT from this local repository into DEST
# (git archive; nothing is fetched) and build the Codex edition there with tools/build_codex.py, as the
# recorded runs did. Rounds 1 and 2 read DEST/dist/codex/rungstone/skills; round 3's plugin variant uses
# --read-only. Commits: round 1 8befcb2, round 2 35b4c66, round 3 plugin variant a66a90f.
set -e
C="$1"; D="$2"
[ -n "$C" ] && [ -n "$D" ] || { echo "usage: prepare_rungstone.sh COMMIT DEST [--read-only]" >&2; exit 2; }
[ -e "$D" ] && { echo "refused: $D exists; remove it or choose another folder" >&2; exit 2; }
REPO="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
git -C "$REPO" cat-file -e "$C^{commit}" || { echo "refused: commit $C is not in this repository" >&2; exit 2; }
mkdir -p "$D"
git -C "$REPO" archive "$C" | tar -x -C "$D"
(cd "$D" && python3 -I tools/build_codex.py >/dev/null)
git -C "$REPO" rev-parse --short=7 "$C^{commit}" > "$D/.rungstone-commit"
[ "$3" = "--read-only" ] && chmod -R a-w "$D"
echo "Rungstone $(cat "$D/.rungstone-commit") in $D"
