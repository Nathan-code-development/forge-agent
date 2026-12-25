# Forge — a model-agnostic autonomous coding agent

[![DOI](https://zenodo.org/badge/github/1505811536.svg)](https://doi.org/10.5281/zenodo.25623326)

**English** · [中文说明](docs/GUIDE_zh.md) · [Evaluation results](docs/RESULTS.md) · [Project site](https://www.nathanwebsite.com:3005/)

Forge is a terminal agent that does engineering work on your own machine. It runs commands, reads and
edits files, runs tests, and has an independent critic check the work before it reports back.
It works with **any OpenAI-compatible or Anthropic model** (MiMo, DeepSeek, Qwen, Kimi, local Ollama,
Claude, GPT…). The core uses only the Python standard library.

The question behind the project: **how close can a weaker model get to a frontier model if the
scaffold around it supplies the discipline: planning, verification and honest reporting?**
Forge was measured against hidden scorers rather than demos. Results are summarised below and in full in
[docs/RESULTS.md](docs/RESULTS.md).

## Results at a glance (main model: Xiaomi MiMo v2.6 Pro)

| Benchmark | Result |
|---|---|
| Replay of a real multi-module integration sprint (8 rounds, hidden scorer) | 6.5 → **9.5 / 10**; Claude Opus reference: 10 |
| Same replay, automatic checks / real regressions (final round) | **9/9**, **0** |
| 4 unseen generalisation tasks, automatic checks | **29 / 29** |
| 4 unseen generalisation tasks, manual rubric | **19 / 20** |
| Performance task (500k events, output must be byte-identical) | 230 s → **≈1.5 s** |
| Forge's own unit tests | 102 |

**Known gap:** Forge occasionally invents small details in its final report. The critic and delivery checks
catch most of these, but not all of them. A scaffold improves process; it does not make a weaker model as
capable as a frontier one.

## How it works

```
 user task ─► Agent loop (plan → act → observe)
                 │  to-do list · loop detection · context compaction (hand-off summary)
                 │  tools: shell · files · search · web · test_matrix · package · remote_run …
                 ▼
            Delivery checks ── claims without evidence? untested changes? runtime risks?
                 ▼
            Critic sub-agent ── re-checks the riskiest claims independently → PASS / FAIL
                 ▼  (FAIL → back to the loop)
            Final report with a mandatory "runtime risks" section
```

- **Agent core** (`forge/agent.py`): plan–act loop, to-do nudges, repeated-action detection, compaction,
  append-only session log (`sessions/<id>.log.jsonl`), and three permission modes: ask, edit and auto.
- **Verification** (`forge/checks.py`, critic in `agent.py`): flags claims with no matching tool evidence,
  verification gaps and runtime risks. Runtime risks include dependencies that are commented out but still
  imported, missing model directories, and live credentials in `.env`, which are reported by key name only.
- **Regression tooling** (`forge/tools/devops.py`): `test_matrix` runs each test file in isolation against
  a saved baseline. It detects cross-file pollution (`sys.exit`, stubbed `sys.modules`) through a load
  check and a combined run. When a test file hangs, it lists the test ids statically with `ast` and runs
  them in batches.
- **Skills** (`forge/skills/*/SKILL.md`): reusable working procedures, e.g. integration audits,
  multi-user isolation testing and load testing.
- **Providers** (`forge/providers/`): OpenAI-compatible and Anthropic, with retry and back-off on dropped
  connections.

## Quick start

```bash
git clone https://github.com/Nathan-code-development/forge-agent.git
cd forge-agent
pip install -e .
cp forge.example.toml ~/.forge/forge.toml   # set base_url / model
cp .env.example ~/.forge/.env               # put your API key here (never commit it)
forge doctor                                # checks prerequisites
forge                                       # interactive session
```

On Windows you can double-click `install_windows.bat`, then `start_forge.bat`.
The full Chinese guide is in [docs/GUIDE_zh.md](docs/GUIDE_zh.md).

## Evaluation suite

- `evals/tasks/`: small, self-checking tasks (`forge eval`).
- `evals/replay/sprint2_integration/`: the scorer for the integration replay. It re-runs each new failure
  twice on both trees to separate real regressions from flaky ones, and gives both trees the same `.env`.
  (The project code it was run on is private and not included.)
- `evals/generalization/`: four unseen tasks. `tasks/` is what the agent sees; `hidden/` holds the
  scorers and rubrics the agent never sees.

```bash
python evals/generalization/hidden/t1_invoicekit/score.py --workdir <folder-where-the-agent-worked>
```

## Safety

- API keys live in `~/.forge/.env`, never in the repo. The repo's `.gitignore` excludes `.env`, `forge.toml` and session logs.
- Dangerous operations (e.g. recursive deletes, force pushes) still ask for confirmation in auto mode.
- Forge does not type passwords, solve CAPTCHAs or make payments.

## Citation

If you use Forge in your work, please cite:

Ni, L. (2026). *Forge Agent: a model-agnostic autonomous coding agent with hidden-test evaluation*. Zenodo. https://doi.org/10.5281/zenodo.25623326

## Licence

MIT © 2026 Lisheng Ni
