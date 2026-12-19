#!/bin/bash
# connmon.sh LOG PIDFILE : every 0.2 s, list non-loopback sockets of the PIDs in PIDFILE and all their descendants.
LOG="$1"; PIDFILE="$2"; : > "$LOG"
desc(){ for p in $(pgrep -P "$1"); do echo $p; desc $p; done; }
while true; do
  pids=""; for r in $(cat "$PIDFILE" 2>/dev/null); do pids="$pids $r $(desc $r)"; done
  pids=$(echo $pids | tr ' ' ','); [ -z "$pids" ] && { sleep 0.2; continue; }
  lsof -nP -a -p "$pids" -i 2>/dev/null | awk 'NR>1' | grep -v -E '(127\.0\.0\.1|\[::1\]|localhost|\*:)' | sed "s/^/$(date +%H:%M:%S) /" >> "$LOG"
  sleep 0.2
done
