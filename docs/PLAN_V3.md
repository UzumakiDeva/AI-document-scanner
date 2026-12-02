# Phase 3: LangGraph engine, LangSmith tracing and evals

Goal: orchestration, resume and parallelism from LangGraph; tracing and evals from LangSmith; **no change to
results, the API or the "never guess, needs_review instead" behaviour.**

## What changed
| Part | Where | Notes |
|---|---|---|
| Graph engine | `precheck/graph/` (`state`, `nodes`, `build`, `runtime`) | Same 8 stages. Each node is a thin call to the existing stage code. `run_case` keeps its signature. `PRECHECK_ENGINE=legacy` runs the old loop. |
| Checkpoint / resume | `out/cases/<id>/checkpoints.sqlite` | A failed run keeps its state. Re-running the same pack + policy resumes at the failed stage. Deleted on success, on "model unreachable", and with the case. |
| Parallel reading | `core/parallel.py`, `agents/doc_review.py`, `agents/extraction.py` | Per-file model readings in a worker pool. `PRECHECK_MAX_PARALLEL` (default 4, 1 = sequential). Results keep input order, so output equals the sequential run. |
| Thread-safe accounting | `core/llm.py` `Ledger` | Lock + `ledger.collect()` gives each reading's own cost. |
| Atomic caches | `core/atomic.py` | Concurrent cases never see half-written cache files. |
| Tracing | `core/tracing.py` | Off unless `LANGSMITH_TRACING=true`. See privacy below. |
| Evals | `evals/langsmith_dataset.py`, `evals/langsmith_eval.py` | Dataset `precheck-practice-packs`; experiments scored with `evals/score.py`. |

Not used: LangGraph `Send` fan-out. Parallelism lives inside the document-review and extraction nodes, so each
stage stays one node with one status/timing record.

## Tracing and privacy
Applicant data must never reach LangSmith. The client is **default-deny** (`tracing.context()`): only payloads
produced by our allow-list maskers (agent, model, text lengths, hash, output keys, summary counts) are sent; every
other span input/output, including LangGraph's own per-node state, becomes `{"redacted": true}`.
`run_case` applies this on every call. LangGraph's own spans are switched off (`tracing.untraced`): when a case runs
inside someone else's trace (a LangSmith experiment) its spans use that trace's client and would bypass the filter.
Each stage opens its own masked span instead, with the model-call spans nested under it. A stage span's output is
reduced to counts and verdicts (`tracing.stage_metrics`): files/pages, documents by type and method, facts found,
required documents by status, rule results with rule ids, plus seconds, model calls, tokens and warning count.
Never file names, people, issuers, dates, amounts, reasons or calculations. Inside an experiment the
top "Target" run (created by LangSmith) still holds the full results by design, which is why evals take synthetic
packs only. Token usage is attached to each model span (the Agent SDK does not report it).

Environment (the app does not read `.env` itself; start with `set -a; source .env; set +a`):
```
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=...
LANGSMITH_PROJECT=precheck
LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com   # EU region only
```

### Full mode (opt-in)
`PRECHECK_TRACE_FULL=true` sends every input and output of the case, each stage and each model call to LangSmith as-is
(document text, names, dates, amounts; strings capped at 50,000 characters; scan images are referenced by path, not
uploaded). Default is masked. Use it only where sending that data to your workspace is allowed. Launch entries in
`.claude/launch.json`: `precheck` (no tracing), `precheck-traced` (masked), `precheck-traced-full`.

## Evals
```
python -m evals.langsmith_dataset                         # once; idempotent (--dry-run to preview)
python -m evals.langsmith_eval --prefix baseline          # real model: costs tokens
python -m evals.langsmith_eval --prefix tiers --no-cache  # empty reading cache, so token cost is real
python -m evals.langsmith_eval --policy-pdf out/policy_v2.pdf --prefix policy-v2   # no accuracy (keys are for v1)
```
Feedback per pack: `accuracy`, `acc_<section>`, `source_traceability`, `confident_wrong`, `llm_calls`,
`input_tokens`, `output_tokens`, `reused_readings`, `tokens_saved_by_cache`. Experiment metadata records policy file,
models, backend, engine, parallelism, cache on/off and git commit. To compare model tiers set
`PRECHECK_MODEL_FAST` / `PRECHECK_MODEL_STRONG` for the run and use a different `--prefix`.
**Synthetic data only:** experiment outputs contain the full results, so only practice packs are accepted.

## Known caveats
- When the call budget runs out partway through a pack, which files are left for review can vary between runs
  (they become `needs_review`, never a guess). With enough budget results are identical.
- Resuming a failed run reuses the earlier stages' output. If the model was unreachable the checkpoint is dropped instead.
