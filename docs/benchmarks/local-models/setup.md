# Setup used for the local-model tests (December 2026)

Everything below was measured on 17 and 18 December 2026 on one machine.

## Hardware and operating system

| Item | Value |
|---|---|
| Machine | Apple M2 Max, 96 GB unified memory (Metal reported 72 GiB usable by the GPU) |
| Operating system | macOS 15.7.9 |
| Python | 3.9.6 (macOS system Python) for the Rungstone scripts and the benchmark harness |

## Model server

| Item | Value |
|---|---|
| Server | Ollama 0.35.1, Homebrew arm64 build, Metal, listening on 127.0.0.1:11434 |
| Server settings | `OLLAMA_NO_CLOUD=1`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_CONTEXT_LENGTH=40960` (round 1) or `65536` (rounds 2 and 3), `OLLAMA_KEEP_ALIVE` 60 min (round 1) or 2 h |
| GPU use | `ollama ps` showed 100 % GPU for both models |
| Not used | An x86_64 Ollama 0.31.1 build that was also installed ran on the CPU only under Rosetta and was not used for any result |

## Models

| | Round 1 | Rounds 2 and 3 |
|---|---|---|
| Ollama tag | `qwen3:32b` | `qwen3-coder:30b` |
| Ollama model ID | `030ee887880f` | `06c1097efce0` (manifest sha256 `06c1097efce0431c2045fe7b2e5108366e43bee1b4603a7aded8f21689e90bca`) |
| Weights blob | not recorded (the model was removed before round 2) | `sha256:1194192cf2a187eb02722edcc3f77b11d21f537048ce04b67ccf8ba78863006a`, 18,556,688,736 bytes |
| Architecture | dense, 32.8B parameters | qwen3moe, 30.5B parameters, 128 experts with 8 active |
| Quantization | Q4_K_M | Q4_K_M |
| Native context | 40,960 tokens | 262,144 tokens |
| Context used | 40,960 | 65,536 |
| Sampling (Ollama model file) | temperature 0.6 | temperature 0.7, top_k 20, top_p 0.8, repeat_penalty 1.05 |
| Resident size | 31 GB at 40,960 context | 25 GB at 65,536 context |
| Source | Ollama library (already installed) | Ollama library, `ollama pull qwen3-coder:30b` on 18 December 2026 |

Model weights are not part of this data set.

## Agents

| Item | Value |
|---|---|
| Claude Code | 2.1.346, pointed at Ollama's Anthropic-compatible `/v1/messages` endpoint with `ANTHROPIC_BASE_URL=http://127.0.0.1:11434`, `ANTHROPIC_AUTH_TOKEN=ollama`, an empty `ANTHROPIC_API_KEY`, and every model variable (`ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_OPUS_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL`) set to the Ollama tag |
| Claude Code traffic settings | `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_TELEMETRY=1`, `DISABLE_ERROR_REPORTING=1`, `DISABLE_AUTOUPDATER=1`, `CLAUDE_CODE_ATTRIBUTION_HEADER=0`, `API_TIMEOUT_MS=1800000`, `API_FORCE_IDLE_TIMEOUT=0` |
| Claude Code isolation | a separate `CLAUDE_CONFIG_DIR`, `--strict-mcp-config` (no MCP servers), the plugin loaded with `--plugin-dir` |
| Claude Code, rounds 1 and 2 | headless `claude -p`, stream-json output, permission prompts turned off, at most 30 turns (exact flags in `tools/benchmarks/local-models/scripts/round1_2/run_claude.sh`) |
| Claude Code, round 3 | the benchmark's own call: no tools, no MCP servers, no skills, no settings sources, no session persistence, an empty temporary folder, the benchmark's one-line system prompt, `CLAUDE_CODE_MAX_OUTPUT_TOKENS=64000` for Levels 2 to 4 |
| Codex CLI | 0.177.4, `codex exec --oss --local-provider ollama` (Ollama's `/v1/responses` endpoint), a separate `CODEX_HOME`, sandbox `workspace-write`; `config.toml` in `tools/benchmarks/local-models/scripts/round1_2/codex_config.toml` |
| Codex plugins | Round 1: one smoke test and one task run with Rungstone installed as a Codex plugin; every other Codex run with `--disable plugins` and the Rungstone Codex edition copied into the work folder's `.agents/skills` |

Anthropic's [LLM gateway documentation](https://code.claude.com/docs/en/llm-gateway) says Anthropic does not endorse, maintain or audit third-party gateway products and does not support routing Claude Code to non-Claude models through any gateway.
It does not separately address a direct connection to a local model server such as Ollama; this setup is outside what that documentation describes as supported.

## Rungstone versions

| Round | Rungstone commit | How it was loaded |
|---|---|---|
| 1 | `8befcb2` | Claude Code `--plugin-dir`; Codex edition built with `tools/build_codex.py` |
| 2 | `35b4c66` | the same, copied out of the repository with `git archive` |
| 3, plugin variant | `a66a90f` | Claude Code `--plugin-dir`, read-only copy |

## Round 3 benchmark and compiler

| Item | Value |
|---|---|
| Benchmark | Francesco Nobili, claude-plc-benchmark, https://github.com/francesconobili1598/claude-plc-benchmark (MIT licence), commit `c76be86` |
| Compiler | STruC++ 0.8.1 (GPL-3.0), official release asset `strucpp-darwin-arm64.zip` from https://github.com/Autonomy-Logic/STruCpp/releases/tag/v0.8.1, 22,711,991 bytes, sha256 `f4d8be358138216887f8ca3d338ab985b4add7463b70bc551f6397572ed6ae0d` (matches the digest published on the release) |
| C++ compiler | Apple clang 17.0.0 (clang-1700.0.13.5), called as `/usr/bin/g++` |
| Harness change | `g++.exe` to `g++` and `bench.exe` to `bench` in `harness/run_tests.py` and `harness/ladder.py`, as the benchmark README says to do on macOS. No other change to his files. |
| Toolchain check before any model run | reference programs 15/15, 34/34, 44/44, 39/39; his published Claude programs Level 1 attempt 3 at 15/15 and Level 4 attempt 4 at 39/39 |

## Outbound-connection monitoring

Two monitors ran during every model run. Neither needs administrator rights; no packet capture was done.

1. **Blocking proxy.** A small Python server on 127.0.0.1:18888 (`tools/benchmarks/local-models/scripts/monitor/tripwire_proxy.py`)
   logs the first line of every request it receives and answers 403. Every agent ran with `HTTPS_PROXY` and
   `HTTP_PROXY` pointed at it and `NO_PROXY=localhost,127.0.0.1`, so a client that honours the proxy settings and
   tries to reach a non-local host is logged and refused.
2. **Socket monitor.** `lsof` polls every 0.2 s over the Ollama server process, the agent or harness process and
   all their child processes (`monitor/connmon.sh`), and logs any socket whose remote end is not loopback.

Positive controls were run before each round: a request to example.com through the proxy was logged as
`CONNECT example.com:443`, and a Python process holding a socket to 1.1.1.1:443 was logged by the socket monitor.

What this does not cover: a connection shorter than about 0.2 s that ignores the proxy settings, DNS lookups
(made by the operating system's resolver, which was not monitored), and any software on the machine outside the
monitored process trees. The counts are for these runs and these settings only.
