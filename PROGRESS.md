# Implementation progress

Setup: `uv venv .venv && uv pip install -p .venv pydantic jsonschema pytest`; run `PYTHONPATH=. .venv/bin/python -m pytest` (no pip/venv on this box; uv is used).

Plan: see `docs/PLAN.md`. Update this file with every commit.
Principles: LLM = perception only; deterministic code = judgement; cost-first (Tier0 parsers -> Haiku -> Sonnet); every finding cites file+page.
LLM auth: `precheck.core.llm.make_client` uses ANTHROPIC_API_KEY, else the Claude OAuth token (read-only from ~/.claude/.credentials.json). OAuth smoke test on 2025-12-01 got HTTP 429 on Haiku and Sonnet (no rate-limit headers): token not usable for direct API calls from this app; an API key is needed for live runs.
Known gap: practice kit has PK-01..07 only (PK-08 absent).

| # | Step | Status |
|---|------|--------|
| 0 | Repo bootstrap, PROGRESS.md | DONE |
| 1 | Pydantic models mirroring result_schema.json | DONE (tests/test_models.py: all 7 keys + sample validate) |
| 2 | Eval harness vs answer keys | DONE (`python -m evals.score RESULT KEY`; honours also_acceptable, reports confident-wrong + source coverage) |
| 3 | Ingest agent | DONE (text-first, scan detection, "Page X of Y" gap detection, lazy 150dpi grayscale render; 8 tests pass; practice packs have no gaps so gap logic is unit-tested only) |
| 4 | Policy agent -> PolicySpec | DONE (PolicySpec + hand-written golden v1 + hash-cached compile with ID-set guard and one repair retry; 14 tests pass with a fake client; NOT yet run against the live API: no ANTHROPIC_API_KEY set) |
| 5 | Doc review agent (M1) | TODO |
| 6 | Extraction agent + fact store | TODO |
| 7 | Form / required docs agent (M2) | TODO |
| 8 | Rules engine + checkers (M3) | TODO |
| 9 | Orchestrator, caching, budget guard | TODO |
| 10 | Export (M7) + report (M5) | TODO |
| 11 | UI (M6) | TODO |
| 12 | Robustness: revised policy, failures, fairness | TODO |
| 13 | Design doc for judging | TODO |
