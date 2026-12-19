#!/bin/bash
# keep pids.txt = ollama serve pid + current agent pid
S="$(dirname "$0")"
while true; do { pgrep -f "ollama serve"; cat "$S/pids_claude.txt" 2>/dev/null; cat "$S/pids_codex.txt" 2>/dev/null; } > "$S/pids.txt.tmp"; mv "$S/pids.txt.tmp" "$S/pids.txt"; sleep 0.5; done
