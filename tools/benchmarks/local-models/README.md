# Local-model tests: scripts and raw model outputs

Companion to [`docs/benchmarks/local-models/`](../../../docs/benchmarks/local-models/), which has the results
tables, the exact setup, the scoring rubrics and how to reproduce. These files live under `tools/` because they
are maintainer material: the monitors open sockets and the run scripts set agent permission flags, and the model
outputs are quoted exactly as the models wrote them. Nothing here is part of any packaged edition.

- `scripts/monitor/`: blocking proxy (`tripwire_proxy.py`), socket monitor (`connmon.sh`), process-list helpers.
- `scripts/round1_2/`: Claude Code and Codex run scripts, per-run work-folder reset, Codex `config.toml`, the
  batch scripts with every prompt. Round 1 ran the same scripts by hand per task with `qwen3:32b`; its batch
  script covers the last three tasks.
- `scripts/round3/`: `prepare.sh`, `env3.sh`, `run3.py`, `run_plain.sh`, `run_plugin.sh`, `summarize.py`. They
  drive Francesco Nobili's runners from https://github.com/francesconobili1598/claude-plc-benchmark at commit
  `c76be86` (MIT licence); his files are not copied here.
- `outputs/`: one JSON record per run or model call. Machine-identifying paths are replaced with placeholders
  (`<home>`, `<scratch>`, `<tmp>`, `<a private folder outside the test>`); nothing else was changed.

The scripts were written for one Mac and refer to folders under `/tmp`; read them before running them.
