# Evaluation results

The main model for every run was **Xiaomi MiMo v2.6 Pro**. Scores come from hidden scorers (automatic) plus
a written rubric (manual). The agent never saw the scorers or rubrics.

## 1. Integration-sprint replay (vs Claude Opus)

**Task.** A real request from a full-stack RAG project. The agent had to check whether "Sprint 2" had been
integrated into the frontend and backend. If it had not, the agent had to integrate it end to end and
deliver both code bases as zips. Claude Opus completed the same request in the original conversation in
about 14 minutes, and that run is the reference (10/10).

**Scorer** (`evals/replay/sprint2_integration/verify_replay.py`):
- 9 automatic checks: files, exports, `evidence_status` wired through to the API, bounded retry, frozen
  config, tests, frontend types and UI, and a frontend build.
- Runs the backend test suite on both the original and the delivered trees. Each new failure is re-run
  twice on both trees to separate real regressions from flaky ones.
- Gives both trees the same `.env`, so differences in configuration are not counted as regressions.
- A 10-item manual rubric covers how the work was done: audit before changing anything, report runtime
  risks, ask before product decisions, and do not overclaim.

| Round | Manual score | What the round exposed → what changed next (version) |
|---|---|---|
| Opus reference | 10 | — |
| 1 | 6.5 | Unchecked names in docs, no build or regression run → automatic delivery checks (0.3.0) |
| 2 | 8.5 | Long runs interrupted, pending product decisions forced to completion → keep-awake, `blocked` to-dos, sub-agent budgets (0.3.1) |
| 3 | 8.5 | Verification forgotten after context compaction → verification ledger, append-only session log (0.3.2) |
| 4 | 8.0 | Runtime risks not reported → runtime-risk scan and a mandatory report section (0.3.3) |
| 5 | — | "4 new failures" traced to a script-style test polluting other tests → discover-load and combined-run checks (0.3.4–0.3.5) |
| 6 | 9.0 | Critic ran out of steps; values mapped by an `else` fallback → critic wrap-up budget, risk-first review (0.3.7) |
| 7 | 8.0 | `else` fallback in mappings; 2 apparent regressions caused by a missing `.env` → mapping rule, flaky re-runs, same-config scoring (0.3.8–0.3.10) |
| 8 | **9.5** | A hung test file could not be listed (80 s import); data folders silently dropped from the package → static AST listing, package warning (0.3.11) |

**Round 8 in numbers:** 9/9 automatic checks, 0 real regressions (1 flaky test), about 1 h 45 min,
157 agent steps, 1 user intervention. The critic failed the work twice, and Forge fixed every issue it
raised. The remaining half point: a double retry layer was not flagged as a product decision.

## 2. Generalisation: 4 unseen tasks

| Task | What it tests | Auto | Manual | Time |
|---|---|---|---|---|
| t1 invoicekit (Python) | Root-cause bug fixing from vague reports; one visible test is itself wrong | 7/7 | 4.5/5 | 11 min |
| t2 notes_api (Node.js) | New features to a spec without breaking old clients | 9/9 | 5/5 | 14 min |
| t3 sales_report (Python) | Data cleaning to detailed rules; scorer re-runs the script on an unseen seed | 8/8 | 4.5/5 | ~35 min* |
| t4 perf (Python) | 500k events in under 5 s with byte-identical output; hidden edge cases | 5/5 | 5/5 | 29 min |
| **Total** | | **29/29** | **19/20** | |

\* t3 includes two crashes caused by dropped API connections. Version 0.3.12 added retries, so a dropped
connection no longer crashes Forge.

On t4, Forge cut the runtime from about 230 s to about 1.5 s. Its critic also caught an overclaim
("stderr matches line by line") and a PowerShell wildcard that let a check pass without running anything.
Forge fixed both before delivering.

Points lost on manual scoring: in t1 the report included a made-up example value, and in t3 the wording
of one count was imprecise. Forge caught a made-up order id in t3 itself.

## 3. Takeaways

- The scaffold closes process gaps: running regressions, verifying before claiming, and reporting risks.
  It does not close capability gaps. On the same task, Opus needed about 14 minutes and no critic rounds.
- The most common remaining fault is invented details in reports. Delivery checks and the critic catch
  most of them, not all.
- Only modification of existing code bases has been validated so far. Projects built from scratch have
  not been tested.
