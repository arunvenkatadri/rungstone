#!/bin/bash
# serve.sh 1|2|3 : run Ollama in the foreground on 127.0.0.1:11434 only, with the server settings recorded in
# docs/benchmarks/local-models/setup.md for that round. Experimental and unsupported. It downloads nothing:
# pull the model yourself first. Set OLLAMA=/path/to/ollama to choose the binary.
H="$(cd "$(dirname "$0")" && pwd)"
case "$1" in
  1) CTX=40960; KA=60m ;;
  2|3) CTX=65536; KA=2h ;;
  *) echo "usage: serve.sh 1|2|3" >&2; exit 2 ;;
esac
python3 -I "$H/check.py" env || exit 2
OLLAMA="${OLLAMA:-$(command -v ollama)}"
[ -x "$OLLAMA" ] || { echo "refused: no ollama binary found; install Ollama yourself first" >&2; exit 2; }
if [ "$(uname -s)" = Darwin ] && ! file -L "$OLLAMA" | grep -q arm64; then
  echo "refused: $OLLAMA is not an arm64 build; an x86_64 build runs on the CPU only under Rosetta (set OLLAMA=)" >&2; exit 2
fi
if lsof -nP -iTCP:11434 -sTCP:LISTEN >/dev/null 2>&1; then
  echo "refused: something already listens on port 11434; stop it first" >&2; exit 2
fi
echo "starting $("$OLLAMA" --version 2>/dev/null | tail -1) on 127.0.0.1:11434, context $CTX, keep-alive $KA"
exec env OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 OLLAMA_FLASH_ATTENTION=1 \
  OLLAMA_CONTEXT_LENGTH=$CTX OLLAMA_KEEP_ALIVE=$KA "$OLLAMA" serve
