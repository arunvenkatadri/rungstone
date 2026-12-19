#!/bin/bash
R="$(cd "$(dirname "$0")" && pwd)"
source "$R/env3.sh"; export PYTHONDONTWRITEBYTECODE=1 R3_ERRLOG="$R/errors_plain.jsonl"
echo $$ > "$R/pids_harness.txt"
cd /tmp/rs-r3/work/harness
M=qwen3-coder:30b
t=$(date +%s); echo "$(date +%T) L1 start"; python3 "$R/run3.py" 1 --attempts 5 --rounds 3 --model $M --workers 1; echo "$(date +%T) L1 done $(( $(date +%s)-t ))s"
t=$(date +%s); echo "$(date +%T) L2 start"; python3 "$R/run3.py" 2 --attempts 5 --rounds 3 --model $M --workers 1; echo "$(date +%T) L2 done $(( $(date +%s)-t ))s"
t=$(date +%s); echo "$(date +%T) L3 start"; python3 "$R/run3.py" 3 --attempts 5 --rounds 3 --model $M --workers 1; echo "$(date +%T) L3 done $(( $(date +%s)-t ))s"
t=$(date +%s); echo "$(date +%T) L4 start"; python3 "$R/run3.py" 4 --attempts 5 --rounds 3 --model $M --workers 1; echo "$(date +%T) L4 done $(( $(date +%s)-t ))s"
echo PLAIN DONE
