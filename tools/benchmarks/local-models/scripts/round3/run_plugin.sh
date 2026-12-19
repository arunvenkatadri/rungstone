#!/bin/bash
R="$(cd "$(dirname "$0")" && pwd)"
source "$R/env3.sh"; export PYTHONDONTWRITEBYTECODE=1 R3_ERRLOG="$R/errors_plugin.jsonl" R3_PLUGIN=${RS:-/tmp/rs-main}-r3
echo $$ > "$R/pids_harness.txt"
cd /tmp/rs-r3/work-plugin/harness
M=qwen3-coder:30b; N=${N:-2}
for L in 1 2 3 4; do t=$(date +%s); echo "$(date +%T) plugin L$L start"; python3 "$R/run3.py" $L --attempts $N --rounds 0 --model $M --workers 1; echo "$(date +%T) plugin L$L done $(( $(date +%s)-t ))s"; done
echo PLUGIN DONE
