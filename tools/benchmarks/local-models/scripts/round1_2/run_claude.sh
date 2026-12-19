#!/bin/bash
for v in $(env | grep -o -E "^CLAUDE[A-Z_]*"); do unset $v; done
# run_claude.sh NAME MODEL "PROMPT"  -- Claude Code against local Ollama, plugin from repo, isolated config, tripwire proxy
S="$(cd "$(dirname "$0")" && pwd)"; NAME=$1; MODEL=$2; shift 2
"$S/reset_work.sh"; cd /tmp/rslocal/work
export CLAUDE_CONFIG_DIR="$S/claude-home"
export ANTHROPIC_BASE_URL=http://127.0.0.1:11434 ANTHROPIC_AUTH_TOKEN=ollama ANTHROPIC_API_KEY=""
export ANTHROPIC_MODEL=$MODEL ANTHROPIC_DEFAULT_SONNET_MODEL=$MODEL ANTHROPIC_DEFAULT_OPUS_MODEL=$MODEL ANTHROPIC_DEFAULT_HAIKU_MODEL=$MODEL CLAUDE_CODE_SUBAGENT_MODEL=$MODEL
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1 DISABLE_AUTOUPDATER=1
export CLAUDE_CODE_ATTRIBUTION_HEADER=0
export API_TIMEOUT_MS=1800000 API_FORCE_IDLE_TIMEOUT=0
export HTTPS_PROXY=http://127.0.0.1:18888 HTTP_PROXY=http://127.0.0.1:18888 NO_PROXY=localhost,127.0.0.1
start=$(date +%s)
claude -p "$*" --plugin-dir ${RS:-/tmp/rs-main} --strict-mcp-config --output-format stream-json --verbose --permission-mode bypassPermissions --max-turns 30 > "$S/out_$NAME.jsonl" 2> "$S/err_$NAME.txt" &
echo $! > "$S/pids_claude.txt"; wait
echo "elapsed $(( $(date +%s) - start ))s" >> "$S/err_$NAME.txt"
