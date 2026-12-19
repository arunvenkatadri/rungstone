#!/bin/bash
# Prepare round 3: Nobili's benchmark at the tested commit, write-protected work copies, and STruC++ v0.8.1.
# Usage: prepare.sh [BASE]   (default /tmp/rs-r3). The STruC++ zip must already be in $BASE-strucpp-dl.
set -e
B=${1:-/tmp/rs-r3}
mkdir -p "$B" && cd "$B"
git clone https://github.com/francesconobili1598/claude-plc-benchmark.git bench
git -C bench checkout c76be86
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
# STruC++ v0.8.1, official release asset strucpp-darwin-arm64.zip (22,711,991 bytes,
# sha256 f4d8be358138216887f8ca3d338ab985b4add7463b70bc551f6397572ed6ae0d)
shasum -a 256 "$B-strucpp-dl/strucpp-darwin-arm64.zip"
mkdir -p "$B-strucpp" && cd "$B-strucpp" && unzip -q "$B-strucpp-dl/strucpp-darwin-arm64.zip"
