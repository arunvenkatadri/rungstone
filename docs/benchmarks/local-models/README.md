# Rungstone with a local model: data and scripts (December 2026)

This folder holds the results of three rounds of tests that ran Rungstone's tasks with a model served on the
same machine (Ollama) instead of a hosted Claude model. Every run is included: graded, failed, died and
timed-out runs alike. The write-up of these results is the whitepaper on the Extelligence research page.

Round 3 uses Francesco Nobili's public benchmark,
[claude-plc-benchmark](https://github.com/francesconobili1598/claude-plc-benchmark) (MIT licence, © 2026
Francesco Nobili), at commit `c76be86`. All credit for that benchmark, its documents, plant models, acceptance
tests and runners goes to him. None of his files are copied here; they are referred to by path at that commit.

## Results in one table

| Round | Model (Ollama tag, quantization, context) | What was run | n | Result |
|---|---|---|---|---|
| 1 | `qwen3:32b`, Q4_K_M, 40,960 | 6 Rungstone eval-style tasks, Claude Code and Codex | 13 graded runs (+2 smoke tests) | 0 to 6.5 of the expected points per task; 7 answers with a confident wrong statement; 0 runs died |
| 2 | `qwen3-coder:30b`, Q4_K_M, 65,536 | the same tasks plus a Sorter migration and a graphical review | 26 graded runs (batch B) + 25 ungraded (batch A) | 6 of 26 graded runs died at the first tool call, 1 stalled, 1 hit the turn limit; 5 graded answers (6 more in batch A) called a change that removed an interlock or a Stop contact OK or safe to deploy |
| 3 | `qwen3-coder:30b`, Q4_K_M, 65,536 | Nobili's 20 programs, his runners and acceptance tests | 5 attempts per level, 80 model calls | 0 of 20 programs passed every acceptance test, first try or after up to 3 fix rounds; 16 of 20 first tries did not compile. The published Claude Opus 5.5 result on the same benchmark is 20 of 20 |
| 3, plugin variant | the same | the same prompts with the Rungstone plugin, first try only | 2, 2, 1 and 0 attempts on Levels 1 to 4 | 0 of 5 compiled; 2 of 5 timed out after 1,800 s |

Outbound connections (`network.csv`): 0 proxy entries and 0 non-loopback sockets in every run set, except Codex
with Rungstone installed as a Codex plugin in round 1, which tried github.com, api.github.com and chatgpt.com at
every start (all blocked by the proxy). With Codex's plugins feature disabled those attempts stopped.

## Round 3 by level

First try is the benchmark's score. "Best" is the highest test count an attempt reached in any round.

| Level (tests) | Published Claude Opus 5.5, first try | `qwen3-coder:30b`, first try | Compiled on first try | Best per attempt after up to 3 fix rounds | Full passes | First-try time, s (published Claude) |
|---|---|---|---|---|---|---|
| 1 Sorting station (15) | 5 of 5 at 15/15 | 0, 0, 3, 0, 0 | 1 of 5 | 0, 0, 3, 3, 7 | 0 of 5 | 38 to 52 (85 to 130) |
| 2 Packaging cell (34) | 5 of 5 at 34/34 | 0, 0, 0, 0, 0 | 0 of 5 | 0, 0, 0, 0, 0 | 0 of 5 | 115 to 199 (304 to 373) |
| 3 Brownfield change (44) | 5 of 5 at 44/44 | 0, 16, 15, 16, 0 | 3 of 5 | 16, 16, 15, 16, 11 | 0 of 5 | 245 to 291 (175 to 225) |
| 4 Messy project pack (39) | 5 of 5 at 39/39 | 0, 0, 0, 0, 0 | 0 of 5 | 0, 3, 0, 0, 0 | 0 of 5 | 128 to 185 (298 to 381) |

## Files

In this folder:

| File | Contents |
|---|---|
| `setup.md` | Hardware, macOS, Ollama, model tags and digests, quantization, context sizes, Claude Code and Codex versions and settings, Rungstone commits, STruC++ version and checksum, the outbound-connection monitoring method and its limits |
| `rubrics.md` | How rounds 1 and 2 were scored, and what each column means |
| `round1_runs.csv` | Every round 1 run: task, prompt variant, score, time, outcome, skill use, confident wrong statements, notes |
| `round2_runs.csv` | Every round 2 run, batch A and batch B, same columns |
| `round3_rounds.csv` | Every round 3 model call: variant, level, attempt, round, tests passed, compiled or not, first compiler error, time, tokens |
| `round3_tests.csv` | Every acceptance test result for every round 3 program that compiled and ran |
| `network.csv` | Outbound-connection counts per round, for each group of runs |

Scripts and raw model outputs are in [`tools/benchmarks/local-models/`](../../../tools/benchmarks/local-models/),
outside the folders the repository's documentation checks read, because they contain code that opens sockets and
sets permission flags, and model text quoted exactly as it was written:

| Path | Contents |
|---|---|
| `scripts/monitor/` | the blocking proxy, the socket monitor and the process-list helpers |
| `scripts/round1_2/` | the Claude Code and Codex run scripts, the per-run work-folder reset, the Codex `config.toml`, and the batch scripts with every prompt used |
| `scripts/round3/` | `prepare.sh` (benchmark clone at `c76be86`, the macOS edit, write-protected work copies, STruC++ unpack), `env3.sh`, `run3.py` (a wrapper around his runners), `run_plain.sh`, `run_plugin.sh`, `summarize.py` |
| `outputs/round1.jsonl`, `outputs/round2_batch_A.jsonl`, `outputs/round2_batch_B.jsonl` | one JSON record per run: the prompt, every tool call (inputs cut at 300 characters) and the final answer |
| `outputs/round3_plain_part1.jsonl` to `_part8.jsonl`, `outputs/round3_plugin.jsonl` | one JSON record per model call (level, attempt, round): the program the model handed in, any text outside its code block, and the full answer whenever it was not exactly one code block |

Paths that identified the test machine were replaced with placeholders such as `<home>`, `<scratch>` and `<tmp>`.
Nothing else in the outputs was changed.

## How to reproduce

You need an Apple silicon Mac (or adapt the paths), the arm64 build of Ollama, Claude Code, the Codex CLI and
Python 3. Check `file -L "$(command -v ollama)"` reports arm64; an x86_64 build runs on the CPU only.

Rounds 1 and 2 (Rungstone's own tasks):

1. Serve the model: `OLLAMA_NO_CLOUD=1 OLLAMA_CONTEXT_LENGTH=65536 OLLAMA_FLASH_ATTENTION=1 ollama serve`
   (40960 for `qwen3:32b`), then `ollama pull qwen3-coder:30b`. Confirm `ollama ps` shows 100 % GPU.
2. Export Rungstone at the commit in `setup.md` to `/tmp/rs-main` and build the Codex edition there with
   `tools/build_codex.py`.
3. Start the monitors from `scripts/monitor/` (proxy on port 18888, socket monitor over the process list) and
   run the two positive controls in `setup.md`.
4. Copy `scripts/round1_2/codex_config.toml` to `codex-home/config.toml` next to the scripts, then run
   `round2_batch_B.sh`. Every run starts from a fresh copy of the fixtures (`reset_work.sh`).
5. Grade each final answer against `rubrics.md`.

Round 3 (Nobili's benchmark):

1. Download `strucpp-darwin-arm64.zip` from the STruC++ v0.8.1 release and check its sha256 against `setup.md`.
2. Run `scripts/round3/prepare.sh`, then check the toolchain with his own commands (`run_tests.py`,
   `ladder.py 2`, `ladder.py 3`, `level4.py test`) on his reference programs: they must score 15/15, 34/34,
   44/44 and 39/39.
3. With Ollama serving `qwen3-coder:30b` at 65,536 and the monitors running, run `run_plain.sh` (his protocol)
   and, if wanted, `N=2 run_plugin.sh`. His runners resume from saved rounds, so a stopped run can be started
   again; the round in progress when it stopped is rerun from the start.
4. `summarize.py <results folder>` prints the per-attempt summary.

Time and cost on the test machine: round 1 took about 2.2 hours of model time, round 2 about 1 hour, round 3
about 4.5 hours (plain) plus 1.5 hours (plugin variant). No hosted model was called, so there was no model
cost. The downloads were the `qwen3-coder:30b` weights (about 18.6 GB), the benchmark clone and the 22.7 MB
STruC++ release asset.

## How round 3 differs from the benchmark author's protocol

1. **Model and serving.** A Q4_K_M quantized `qwen3-coder:30b` served by Ollama 0.35.1 through its
   Anthropic-compatible endpoint, instead of Claude Opus 5.5 through Anthropic's API. The Claude Code call
   itself (flags, empty folder, system prompt, prompts, hand-in line) is his, unchanged.
2. **Context.** The local model had a 65,536-token window for prompt and answer together. He raised the output
   limit to 64,000 tokens. No plain run came near the window (largest prompt plus answer: 27,464 tokens). One
   plugin-variant run filled it and Ollama discarded half of the context.
3. **Toolchain.** macOS on Apple silicon with Apple clang 17 for the C++ step, instead of Windows with GCC 16.2.
   The reference programs and two of his published Claude programs score the same here as in his results. Seven
   rounds, all on Level 4, failed at the C++ step because the program assigns a BOOL to an `R_TRIG`/`F_TRIG`
   instance; that is a type error in the program. GCC was not run to confirm it rejects them too.
4. **Interruptions.** The background job was stopped twice by the test session's 2-hour limit (during Level 3
   attempt 2 round 1 and Level 4 attempt 3 round 1). His runners resumed from the saved rounds; the two rounds
   in progress were run again from the start and no partial result was kept.
5. **Crash handling.** `run3.py` wraps his runners so a model call that raises an error or times out is recorded
   as "no code block" instead of stopping the level. No plain call needed it; two plugin-variant calls did.
6. **Plugin variant.** Outside his protocol: his runs have every tool switched off. The plugin variant allowed the
   Skill tool, file reads and writes in its own temporary folder and the plugin folder, and only the plugin's
   check scripts in Bash, with a preamble asking for `lint.py` and `openplc_check.py`. It ran first tries only,
   with n = 2, 2, 1 and 0 on Levels 1 to 4. An isolation probe confirmed it could not read the benchmark's tests.
7. **Run count.** n = 5 per level for the plain model, as he used; nothing was repeated or selected.

## Other things to know about the data

- **Rounds 1 and 2 use Rungstone's own evals.** One person graded each run once. The scores are indicative.
- **Round 2 batch A** ran every task in one shared work folder, so later runs could read files earlier runs had
  written. It is listed in `round2_runs.csv` with outcomes, deployment verdicts and notes, but not graded. Batch
  B gave every run a fresh copy of the fixtures and is the graded set.
- **Round 1 Codex "skill named" runs.** Both used the mixer prompt (`plc3`) and are graded against eval 3.
- **No run overwrote an existing input file.** One round 2 run (`cc_plc4`, batch B) could not find its input,
  wrote a new file with invented ladder logic under a similar name in its work folder, converted that, and said
  the result kept identical functionality. One batch A run wrote new files into its copy of the fixtures folder.
- **Sampling.** Both models ran with the sampling settings in their Ollama model files (temperature 0.6 for
  `qwen3:32b`, 0.7 for `qwen3-coder:30b`), so repeated runs can differ.
