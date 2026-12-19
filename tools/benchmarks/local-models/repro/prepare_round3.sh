#!/bin/bash
# prepare_round3.sh : the steps of ../scripts/round3/prepare.sh after the clone, for a benchmark clone and a
# STruC++ release asset that you fetched yourself (see LOCAL_MODELS.md). Nothing is downloaded here.
#   /tmp/rs-r3/bench                               Francesco Nobili's claude-plc-benchmark at commit c76be86
#   /tmp/rs-r3-strucpp-dl/strucpp-darwin-arm64.zip  STruC++ v0.8.1 release asset
# The run scripts expect these fixed /tmp paths, as on the test machine.
set -e
B=/tmp/rs-r3
[ -d "$B/bench/.git" ] || { echo "refused: no benchmark clone in $B/bench; clone it yourself first" >&2; exit 2; }
HEAD="$(git -C "$B/bench" rev-parse --short=7 HEAD)"
[ "$HEAD" = c76be86 ] || { echo "refused: $B/bench is at $HEAD, not c76be86" >&2; exit 2; }
[ -z "$(git -C "$B/bench" status --porcelain)" ] || { echo "refused: $B/bench has local changes" >&2; exit 2; }
Z="$B-strucpp-dl/strucpp-darwin-arm64.zip"
[ -f "$Z" ] || { echo "refused: $Z not found; download the release asset yourself first" >&2; exit 2; }
SUM="$(shasum -a 256 "$Z" | cut -d' ' -f1)"
[ "$SUM" = f4d8be358138216887f8ca3d338ab985b4add7463b70bc551f6397572ed6ae0d ] || { echo "refused: $Z sha256 $SUM is not the recorded one" >&2; exit 2; }
for W in work work-plugin; do [ -e "$B/$W" ] && { echo "refused: $B/$W exists; remove it first" >&2; exit 2; }; done
[ -e "$B-strucpp" ] && { echo "refused: $B-strucpp exists; remove it first" >&2; exit 2; }
cd "$B"
chmod -R a-w bench                       # the clone is never written to
for W in work work-plugin; do
  cp -R bench $W && chmod -R u+w $W
  # the macOS change his README asks for: g++.exe -> g++, bench.exe -> bench
  sed -i '' 's/"g++.exe"/"g++"/; s/"bench.exe"/"bench"/g' $W/harness/run_tests.py $W/harness/ladder.py
  # start from empty results (his runners resume from files that exist)
  rm -rf $W/results/attempt_0* $W/results/runs.jsonl $W/results/run_log.txt $W/results/level*/attempt_0* $W/results/level*/runs.jsonl
  # inputs read-only; only results/ stays writable
  for d in spec sim tests reference level2 level3 level4 harness; do chmod -R a-w $W/$d; done
  chmod u+w $W/harness $W/level4
done
mkdir -p "$B-strucpp" && cd "$B-strucpp" && unzip -q "$Z"
echo "prepared $B/work, $B/work-plugin and $B-strucpp"
