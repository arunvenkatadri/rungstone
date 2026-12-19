#!/bin/bash
# run_codex.sh NAME MODEL "PROMPT" -- Codex CLI --oss against local Ollama, Rungstone Codex edition installed in isolated CODEX_HOME, tripwire proxy
S="$(cd "$(dirname "$0")" && pwd)"; NAME=$1; MODEL=$2; shift 2
for v in $(env | grep -o -E "^(CODEX|OPENAI)[A-Z_]*"); do unset $v; done
export CODEX_HOME="$S/codex-home"
export HTTPS_PROXY=http://127.0.0.1:18888 HTTP_PROXY=http://127.0.0.1:18888 NO_PROXY=localhost,127.0.0.1
"$S/reset_work.sh"; cd /tmp/rslocal/work; start=$(date +%s)
codex exec --disable plugins --oss --local-provider ollama -m "$MODEL" --json -s workspace-write --skip-git-repo-check -C /tmp/rslocal/work "$*" > "$S/out_$NAME.jsonl" 2> "$S/err_$NAME.txt" &
echo $! > "$S/pids_codex.txt"; wait; rm -f "$S/pids_codex.txt"
echo "elapsed $(( $(date +%s) - start ))s" >> "$S/err_$NAME.txt"
