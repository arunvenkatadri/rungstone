# Rungstone with a local model: how to repeat the December 2026 tests

This branch, `local-models`, holds the exact setup behind the local-model tests published in
[Running Rungstone on a local model: three rounds of tests](https://extelligence.ai/research/rungstone-local-model-tests/) (Extelligence
research, December 2026), and scripts to run the same rounds again on your own machine.

**It is experimental and unsupported.** Rungstone does not offer local models as a feature, and this branch does
not change that. It exists so other people can check our numbers. The results were not good enough to rely on
for the work Rungstone does:

| Round | Model | Headline result |
|---|---|---|
| 1 | `qwen3:32b` | 13 graded runs of six of Rungstone's own eval tasks through Claude Code and the Codex CLI: 0 to 6.5 of the expected points per task; 7 answers stated something wrong about the logic as fact |
| 2 | `qwen3-coder:30b` | 26 graded runs (the same tasks plus a Sorter migration and a graphical change review): 8 ended without an answer, 6 of them at the first tool call; 5 answers called a change that removed an interlock or a Stop contact OK or safe to deploy |
| 3 | `qwen3-coder:30b` | Francesco Nobili's public PLC benchmark, 20 programs: 0 of 20 passed all their acceptance tests, first try or after up to 3 fix rounds; 16 of 20 first tries did not compile. The published Claude Opus 5.5 result on the same benchmark is 20 of 20 on the first try |

Outbound connections: the two monitors saw no connection to a non-local address from the model server, the
agents or the scripts they ran, with one exception. In round 1, the Codex CLI with Rungstone installed as a
Codex plugin tried to reach github.com, api.github.com and chatgpt.com at every start; those attempts were
blocked by the proxy and stopped when Codex's plugins feature was turned off. What the monitors cannot see is
listed under [The two monitors](#the-two-monitors).

The data: [`docs/benchmarks/local-models/`](docs/benchmarks/local-models/) (results CSVs, [`setup.md`](docs/benchmarks/local-models/setup.md),
[`rubrics.md`](docs/benchmarks/local-models/rubrics.md)) and [`tools/benchmarks/local-models/`](tools/benchmarks/local-models/)
(the recorded scripts and every model output). The same files are on `main`; this branch adds this guide,
`tools/benchmarks/local-models/repro/` and `tests/test_local_models_repro.py`.

Anthropic's [LLM gateway documentation](https://code.claude.com/docs/en/llm-gateway) says Anthropic does not
endorse, maintain or audit third-party gateway products and does not support routing Claude Code to non-Claude models through any gateway.
It does not separately address a direct connection to a local model server such as Ollama, which is what these
tests did; that setup is outside what the documentation describes as supported.

## Read this before you run anything

- **Nothing is downloaded or installed for you.** You install the agents and Ollama, pull the models, clone the
  benchmark and fetch the compiler yourself, with the commands below. The scripts in `repro/` check that those
  things are present and refuse to run if they are not.
- **The model server must be on loopback.** The scripts talk to a model server at `http://127.0.0.1:11434` only,
  and `repro/serve.sh` starts Ollama bound to that address only. Every entry script refuses to run if
  `OLLAMA_HOST` or `RS_LM_SERVER` names any other address (host names, `localhost` included, are refused), if
  `CODEX_OSS_BASE_URL` is set, or if the server listens on anything other than `127.0.0.1:11434`.
- **The agents run with permission prompts off.** Rounds 1 and 2 ran Claude Code with
  `--permission-mode bypassPermissions` and the Codex CLI with sandbox `workspace-write`, in a scratch folder
  under `/tmp`. Run them in a user account and on a machine where that is acceptable, and read the scripts first.
- **Fixed paths.** The recorded scripts use the folders they used on the test machine: `/tmp/rslocal/work`
  (deleted and recreated before every round 1 and 2 run), `/tmp/rs-main`, `/tmp/rs-r3`, `/tmp/rs-r3-strucpp`.
- **Never run by CI or on install.** No workflow refers to these scripts, and nothing in them is part of any
  Rungstone edition (the directory edition, the `.skill` packages, the Codex or Grok packages).
- **Your logs identify your machine.** The monitor logs in your run folder hold your user name, process IDs and
  any addresses seen. Replace those before you share them.

## Requirements

What the published runs used, from [`setup.md`](docs/benchmarks/local-models/setup.md). Other hardware or newer
versions may give different results.

| Item | Used for the published runs |
|---|---|
| Machine | Apple M2 Max, 96 GB unified memory (Metal reported 72 GiB usable by the GPU), macOS 15.7.9 |
| Python | 3.9.6 (macOS system Python); the scripts use the standard library only |
| Model server | Ollama 0.35.1, Homebrew arm64 build, Metal. An x86_64 build runs on the CPU only under Rosetta; `serve.sh` refuses one |
| Claude Code | 2.1.346 |
| Codex CLI | 0.177.4 |
| Rounds 1 and 2 | Rungstone at commit `8befcb2` (round 1) and `35b4c66` (round 2), exported from this repository |
| Round 3 | Nobili's claude-plc-benchmark at commit `c76be86`; STruC++ 0.8.1 (`strucpp-darwin-arm64.zip`); Apple clang 17.0.0 as `/usr/bin/g++`; Rungstone `a66a90f` for the plugin variant |
| Disk and memory | about 18.6 GB for the `qwen3-coder:30b` weights, plus the `qwen3:32b` weights for round 1; 25 GB (`qwen3-coder:30b` at 65,536 context) or 31 GB (`qwen3:32b` at 40,960) resident while serving |

Install Ollama, Claude Code and the Codex CLI at those versions yourself, by the method each project documents.
`python3 -I tools/benchmarks/local-models/repro/check.py server 2` prints the versions it finds next to the
recorded ones once the server is up.

All commands below run from the top of a checkout of this branch:

```sh
git clone --branch local-models https://github.com/arunvenkatadri/rungstone.git
cd rungstone
R=tools/benchmarks/local-models/repro
```

## Step 1: start the model server and pull the model yourself

`serve.sh` runs Ollama in the foreground with the server settings recorded for that round, bound to
`127.0.0.1:11434` only. Leave it running in its own terminal. Set `OLLAMA` to the arm64 binary if the first
`ollama` on your `PATH` is another build.

```sh
OLLAMA=/opt/homebrew/bin/ollama $R/serve.sh 2      # rounds 2 and 3; use 1 for round 1
```

It sets `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`, `OLLAMA_FLASH_ATTENTION=1`, and
`OLLAMA_CONTEXT_LENGTH=40960` with `OLLAMA_KEEP_ALIVE=60m` for round 1, or `OLLAMA_CONTEXT_LENGTH=65536` with
`OLLAMA_KEEP_ALIVE=2h` for rounds 2 and 3.

In a second terminal, pull the model yourself (this is the download; the scripts never pull):

| Round | Pull | Size | Model ID recorded |
|---|---|---|---|
| 2 and 3 | `OLLAMA_HOST=127.0.0.1:11434 ollama pull qwen3-coder:30b` | 18,556,688,736 bytes (about 18.6 GB), Q4_K_M | `06c1097efce0` |
| 1 | `OLLAMA_HOST=127.0.0.1:11434 ollama pull qwen3:32b` | Q4_K_M; the download size was not recorded (the model was already installed) | `030ee887880f` |

A library tag can later point at different weights. The entry scripts compare the model ID on your server with
the recorded one and print a note when they differ. Check `ollama ps` shows 100 % GPU once a run has started.

## Step 2: the settings each agent runs with

The entry scripts run the recorded run scripts unchanged, so these are the settings of the published runs.

**Claude Code** (`scripts/round1_2/run_claude.sh` for rounds 1 and 2, `scripts/round3/env3.sh` for round 3).
Every variable whose name starts with `CLAUDE` is unset first, then:

```sh
CLAUDE_CONFIG_DIR=<run folder>/claude-home          # a separate, empty configuration folder
ANTHROPIC_BASE_URL=http://127.0.0.1:11434           # Ollama's Anthropic-compatible /v1/messages endpoint
ANTHROPIC_AUTH_TOKEN=ollama                         # a placeholder
ANTHROPIC_API_KEY=""
ANTHROPIC_MODEL, ANTHROPIC_DEFAULT_OPUS_MODEL, ANTHROPIC_DEFAULT_SONNET_MODEL,
ANTHROPIC_DEFAULT_HAIKU_MODEL, CLAUDE_CODE_SUBAGENT_MODEL = the Ollama tag
CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1 DISABLE_AUTOUPDATER=1
CLAUDE_CODE_ATTRIBUTION_HEADER=0 API_TIMEOUT_MS=1800000 API_FORCE_IDLE_TIMEOUT=0
HTTPS_PROXY=http://127.0.0.1:18888 HTTP_PROXY=http://127.0.0.1:18888 NO_PROXY=localhost,127.0.0.1
```

Rounds 1 and 2 call `claude -p "<prompt>" --plugin-dir <Rungstone export> --strict-mcp-config --output-format
stream-json --verbose --permission-mode bypassPermissions --max-turns 30`. Round 3 uses the benchmark's own
call (no tools, no MCP servers, no skills, no settings sources, no session persistence, an empty temporary
folder, his one-line system prompt, `CLAUDE_CODE_MAX_OUTPUT_TOKENS=64000` for Levels 2 to 4), through
`scripts/round3/run3.py`.

**Codex CLI** (`scripts/round1_2/run_codex.sh`, rounds 1 and 2 only). Every variable whose name starts with
`CODEX` or `OPENAI` is unset, `CODEX_HOME` is a separate folder holding `scripts/round1_2/codex_config.toml` as
`config.toml`, the same three proxy variables are set, and the call is
`codex exec --disable plugins --oss --local-provider ollama -m <tag> --json -s workspace-write --skip-git-repo-check -C /tmp/rslocal/work "<prompt>"`.
The Rungstone Codex edition is copied into the work folder's `.agents/skills` before every run
(`scripts/round1_2/reset_work.sh`).

One line differs from the recorded `run_codex.sh`: the copy in your run folder also sets
`CODEX_OSS_BASE_URL=http://127.0.0.1:11434/v1` after the unset loop, so Codex is pointed at the loopback address
explicitly instead of its built-in default. The repository's copy of the script is not changed.

## The two monitors

Each entry script starts both monitors in its run folder before the first run and stops them after the last.
To run them by hand: `python3 -I $R/monitors.py start <run folder> [round12|round3]`, and
`python3 -I $R/monitors.py stop <run folder>`.

1. **Blocking proxy** (`scripts/monitor/tripwire_proxy.py`) on `127.0.0.1:18888`. Every agent runs with
   `HTTPS_PROXY` and `HTTP_PROXY` pointed at it and `NO_PROXY=localhost,127.0.0.1`. It logs the first line of
   every request it receives to `proxy.log` and answers 403, so a client that honours the proxy settings and
   tries to reach a non-local host is logged and refused.
2. **Socket monitor** (`scripts/monitor/connmon.sh`, with `mon_wrap.sh` or `mon_wrap_round3.sh` keeping the
   process list). `lsof` runs every 0.2 s over the Ollama server process, the agent or harness process and all
   their child processes, and logs any socket whose remote end is not loopback to `connmon.log`.

Neither needs administrator rights and no packets are captured. Before the first run the entry script sends a
`CONNECT example.com:443` request to the proxy and checks it was logged; that request goes to the proxy on
127.0.0.1 only. The second positive control in `setup.md`, a Python process holding a socket to 1.1.1.1:443, is
a real outbound connection, so it runs only when you add `--socket-control`. A run stops if a control is not
caught. Control lines go to `controls.log`, so `proxy.log` and `connmon.log` hold only what the round did.

They do not see a connection shorter than about 0.2 s that ignores the proxy settings, DNS lookups (made by the
operating system's resolver, which is not monitored), or any software on the machine outside the monitored
process trees. A zero count means these monitors saw nothing in that run with those settings, and no more.

## Round 2 (Rungstone's tasks, `qwen3-coder:30b`)

```sh
OLLAMA=/opt/homebrew/bin/ollama $R/serve.sh 2       # terminal 1, leave running
$R/prepare_rungstone.sh 35b4c66 /tmp/rs-main        # git archive from this repository + Codex edition build
python3 -I $R/round2.py --check                     # server, model, versions, Rungstone commit
python3 -I $R/round2.py --list                      # the 26 runs, with their prompts
python3 -I $R/round2.py [--socket-control]          # about 1 hour of model time on the test machine
```

`round2.py` runs the 26 graded batch B runs of `round2_runs.csv` with the prompts recorded in
`outputs/round2_batch_B.jsonl` (13 Codex, 13 Claude Code, each from a fresh copy of the fixtures), in the order
of those records. `--only <run_id>` repeats single runs; `--harness claude` or `codex` keeps one agent. Batch A
is not repeated: it ran in one shared work folder and was not graded. Its scripts are kept in
`scripts/round1_2/` for reference.

## Round 1 (Rungstone's tasks, `qwen3:32b`)

```sh
OLLAMA=/opt/homebrew/bin/ollama $R/serve.sh 1       # context 40,960
$R/prepare_rungstone.sh 8befcb2 /tmp/rs-main        # remove a round 2 export first
python3 -I $R/round1.py --check
python3 -I $R/round1.py [--socket-control]          # about 2.2 hours of model time on the test machine
```

`round1.py` runs the 13 graded runs of `round1_runs.csv` with the prompts in `outputs/round1.jsonl`. Three
differences from the test machine: the two smoke tests are not repeated (their prompts were not recorded);
every Codex run uses `--disable plugins`, whereas on the test machine one smoke test and one task run had
Rungstone installed as a Codex plugin (the setup that tried github.com, api.github.com and chatgpt.com); and the
Codex `config.toml` is the recorded one, which names `qwen3-coder:30b` and a 65,536 context window (the model is
set with `-m` on the command line; `setup.md` records no separate round 1 file).

## Round 3 (Francesco Nobili's benchmark)

Round 3 uses [claude-plc-benchmark](https://github.com/francesconobili1598/claude-plc-benchmark) by Francesco
Nobili (MIT licence, © 2026 Francesco Nobili) at commit `c76be86`. All credit for the benchmark, its documents,
plant models, acceptance tests and runners goes to him. None of his files are in this repository; fetch them
yourself from his repository:

```sh
mkdir -p /tmp/rs-r3
git clone https://github.com/francesconobili1598/claude-plc-benchmark.git /tmp/rs-r3/bench
git -C /tmp/rs-r3/bench checkout c76be86
```

Fetch the STruC++ 0.8.1 release asset `strucpp-darwin-arm64.zip` yourself from
https://github.com/Autonomy-Logic/STruCpp/releases/tag/v0.8.1 (STruC++ is GPL-3.0) into
`/tmp/rs-r3-strucpp-dl/`. The one used was 22,711,991 bytes with sha256
`f4d8be358138216887f8ca3d338ab985b4add7463b70bc551f6397572ed6ae0d`, which matches the digest published on
the release. Then:

```sh
$R/prepare_round3.sh        # checks the commit and the checksum, makes write-protected work copies,
                            # applies his macOS edit (g++.exe -> g++, bench.exe -> bench), unpacks STruC++
```

`prepare_round3.sh` is `scripts/round3/prepare.sh` without the clone. Before any model run, check the
toolchain with his own commands on his reference programs, as his README describes (`run_tests.py`,
`ladder.py 2`, `ladder.py 3`, `level4.py test` in `/tmp/rs-r3/work/harness`). On the test machine they scored
15/15, 34/34, 44/44 and 39/39, and his published Claude programs Level 1 attempt 3 and Level 4 attempt 4 scored
15/15 and 39/39.

```sh
OLLAMA=/opt/homebrew/bin/ollama $R/serve.sh 3                   # terminal 1, context 65,536
python3 -I $R/round3.py --check
python3 -I $R/round3.py [--socket-control]                      # plain: his protocol, about 4.5 hours
$R/prepare_rungstone.sh a66a90f /tmp/rs-main-r3 --read-only     # plugin variant only
python3 -I $R/round3.py --variant plugin --n 2                  # first tries only, about 1.5 hours
```

The plain variant is his protocol: 5 attempts per level, up to 3 fix rounds, `--workers 1`, through
`scripts/round3/run_plain.sh`. The plugin variant is outside his protocol (see "How round 3 differs from the
benchmark author's protocol" in [the data README](docs/benchmarks/local-models/README.md)); the published one
ran n = 2, 2, 1 and 0 on Levels 1 to 4. His runners resume from result files that exist, so `--resume` continues
a stopped run; the round in progress when it stopped runs again from the start.

## Where the results go and how to compare them

Each entry script writes to a new run folder, `/tmp/rs-lm-runs/<round>-<time>/` unless you set `--run-dir`:

| File | Contents |
|---|---|
| `round1_runs.csv`, `round2_runs.csv` | one row per run, the columns of the published CSV. Filled in: run, agent, model, task, prompt variant, maximum score, time and outcome (`answered`, `max_turns`, `died_tool_call_text`, `stalled`, `no_answer`, `not_finished`, set from the agent's output). Left empty for you: score and the other hand-graded columns |
| `round1.jsonl`, `round2.jsonl` | one record per run in the shape of `outputs/`: prompt, tool calls (inputs cut at 300 characters), final answer |
| `round3_rounds.csv`, `round3_tests.csv` | every model call and every acceptance test result, the columns of the published CSVs, from the benchmark's result files in `/tmp/rs-r3/work*/results` |
| `network.csv` | one row in the shape of `docs/benchmarks/local-models/network.csv`: proxy entries, non-loopback sockets (each counted once), controls |
| `out_*.jsonl`, `err_*.txt`, `run.log`, `proxy.log`, `connmon.log`, `controls.log` | the raw agent output and the monitor logs |

Grade rounds 1 and 2 by hand against [`rubrics.md`](docs/benchmarks/local-models/rubrics.md), then compare
row by row with the published file:

```sh
python3 -I $R/to_csv.py compare /tmp/rs-lm-runs/<run>/round2_runs.csv docs/benchmarks/local-models/round2_runs.csv
python3 -I $R/to_csv.py compare /tmp/rs-lm-runs/<run>/round3_rounds.csv docs/benchmarks/local-models/round3_rounds.csv
```

The CSV writer for round 3 was checked against the published runs: run over the result files those runs left,
`to_csv.py r3` writes files byte-identical to the published `round3_rounds.csv` and `round3_tests.csv`. Both
models sample at their Ollama model-file settings (temperature 0.6 for `qwen3:32b`, 0.7 for
`qwen3-coder:30b`), so repeated runs differ from ours and from each other.

## What was and was not run when this branch was made

On 19 December 2026, on an Apple M2 Max with 96 GB, with Ollama 0.35.1 (arm64) and `qwen3-coder:30b`
(`06c1097efce0`) already present, `round2.py --smoke` ran one short task (list a fixtures folder) end to end
through both agents, twice, with the server on 127.0.0.1:11434 only and both monitors on. Both times the proxy
control was caught and the logs held 0 proxy entries and 0 non-loopback sockets. Codex answered both times.
Claude Code wrote its tool call as text and ended the first time (the failure the post describes) and answered
the second time. The smoke task is not part of the data. No full round was run again, the socket control was
not run, and `round1.py` and `round3.py` were run only as far as their checks.

## Files on this branch

| Path | What it does |
|---|---|
| `tools/benchmarks/local-models/repro/serve.sh` | starts Ollama on 127.0.0.1:11434 with a round's settings |
| `tools/benchmarks/local-models/repro/prepare_rungstone.sh` | exports Rungstone at a commit from this repository and builds the Codex edition |
| `tools/benchmarks/local-models/repro/prepare_round3.sh` | prepares round 3 from the benchmark clone and the STruC++ zip you fetched |
| `tools/benchmarks/local-models/repro/round1.py`, `round2.py`, `round3.py` | the entry scripts, one per round (`round12.py` holds the shared part of rounds 1 and 2) |
| `tools/benchmarks/local-models/repro/monitors.py` | starts and stops the monitors by hand |
| `tools/benchmarks/local-models/repro/check.py` | the preflight checks |
| `tools/benchmarks/local-models/repro/to_csv.py` | writes and compares results in the published CSV shapes |
| `tools/benchmarks/local-models/repro/lm_common.py` | the loopback checks, the monitor control and the recorded settings |
| `tests/test_local_models_repro.py` | checks that the scripts parse, refuse a non-loopback server, and match `setup.md` |

Questions about these tests, or results from your own runs: research@extelligence.ai.
