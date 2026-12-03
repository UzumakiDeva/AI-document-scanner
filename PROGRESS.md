# Implementation progress

Setup: `uv venv .venv && uv pip install -p .venv pydantic jsonschema pytest`; run `PYTHONPATH=. .venv/bin/python -m pytest` (no pip/venv on this box; uv is used).

Plan: see `docs/PLAN.md`. Update this file with every commit.
Principles: LLM = perception only; deterministic code = judgement; cost-first (Tier0 parsers -> Haiku -> Sonnet); every finding cites file+page.
LLM access (decided 2025-12-01): default backend is the Claude Agent SDK (`claude-agent-sdk`, bundled unmodified Claude Code binary, user's own Claude login; app never touches tokens). Direct API use of the OAuth token is NOT allowed by Anthropic policy (got 429), so that code was removed. `PRECHECK_LLM_BACKEND=api` + ANTHROPIC_API_KEY remains as an alternative. Policy caveat: Anthropic advises API keys for products built on the Agent SDK; fine for this personal prototype, use an API key for any shared deployment.
Known gap: practice kit has PK-01..07 only (PK-08 absent).

| # | Step | Status |
|---|------|--------|
| 0 | Repo bootstrap, PROGRESS.md | DONE |
| 1 | Pydantic models mirroring result_schema.json | DONE (tests/test_models.py: all 7 keys + sample validate) |
| 2 | Eval harness vs answer keys | DONE (`python -m evals.score RESULT KEY`; honours also_acceptable, reports confident-wrong + source coverage) |
| 3 | Ingest agent | DONE (text-first, scan detection, "Page X of Y" gap detection, lazy 150dpi grayscale render; 8 tests pass; practice packs have no gaps so gap logic is unit-tested only) |
| 4 | Policy agent -> PolicySpec | DONE (PolicySpec + hand-written golden v1 + hash-cached compile with ID-set guard and one repair retry; 14 tests pass with a fake client; live compile of policy_v1.pdf via Agent SDK verified: 10/10 rules match golden kind+params) |
| 5 | Doc review agent (M1) | DONE (live eval `python -m evals.run_documents`: documents 520/520 on PK-01..07; 10 LLM calls for 7 packs = 9 Sonnet vision scans + 1 Haiku text; everything else Tier-0 template parsing, cached by file hash; 18 tests pass offline) |
| 6 | Extraction agent + fact store | DONE (`python -m evals.run_facts`: facts+form fields 278/278 vs keys incl. file+page, 0 extra LLM calls on practice packs; spec-driven, LLM fallback only for facts templates can not give, tested with fakes; 23 tests pass) |
| 7 | Form / required docs agent (M2) | DONE (`python -m evals.run_form`: 161/161 vs keys; deterministic, zero LLM; also checks statement account vs salary account, illegible/missing-page docs => incomplete; 27 tests pass) |
| 8 | Rules engine + checkers (M3) | DONE (`python -m evals.run_rules`: policy_results 70/70, sources cited 208/208, calculations identical to keys, confident_wrong 0; zero LLM; 11 edge-case tests: boundaries, conflicts, missing evidence, VR mismatch precedence, unknown rule kind; 37 tests pass) |
| 9 | Orchestrator, caching, budget guard | DONE (`run_case` -> status.json + validated results.json; stages, degrade-to-review on LLM failure/budget, hard fail if model unreachable or policy uncompilable; `python -m evals.run_all`: 520/520 docs, 140/140 form, 84/84 required docs, 70/70 rules, 42/42 summary, confident_wrong 0 on all 7 packs; 42 tests pass) |
| 10 | Export (M7) + report (M5) | DONE (export schema-validated; `report.html` rendered only from the exported results dict, attention list first, every finding with file+page, HTML-escaped, no decision language; tables scroll on narrow screens; 46 tests pass) |
| 11 | UI (M6) | DONE (FastAPI `precheck/api/app.py` + `precheck/ui/index.html`: upload pack+policy, live stage progress, report in-page, download results JSON, re-run same pack under revised policy, recent cases; PDF-only/size/count caps, sanitised names, report CSP; run: `.venv/bin/python -m uvicorn precheck.api.app:app`; verified live in browser on PK-06 (3 rules not satisfied = key) and at 375px width; 52 tests pass. Note: iframe `sandbox` attribute blanked the report in the pane, dropped; CSP forbids scripts/network instead) |
| 12 | Robustness: revised policy, failures, fairness | DONE (live: v2 policy PDF [5 changed thresholds + 1 unknown new rule] compiled in 2 calls, spec == hand-edited spec, all 7 packs identical results order-insensitively, new rule -> needs_review; offline tests: corrupt/encrypted PDFs, someone else's payslip, missing page, illegible scan, returned payment, prompt injection, no form, no protected attributes in code/spec/prompts, name-invariance; hardened: encrypted PDF unreadable, no facts from illegible or page-missing docs; prompts say document text is data + ignore personal characteristics; 64 tests pass; practice eval unchanged 520/140/84/70/42) |
| 13 | Design doc for judging | DONE (`docs/DESIGN.md` + README: agent split, policy representation, consistency, traceability, cost, safety, results, honest limits, run guide) |


## Phase 2: policy library, case handling, document viewer (see docs/PLAN_V2.md)

| # | Step | Status |
|---|------|--------|
| 14 | Policy library backend | DONE |
| 15 | Case storage and handling backend | DONE |
| 16 | Documents list + file serving for viewer | DONE |
| 17 | UI: cases home, new case, policies page | DONE |
| 18 | UI: case detail, source links, documents panel | DONE |
| 19 | Tests, migration, browser check, docs | DONE |
| 20 | Token usage per policy and per case (tokens only; last run + lifetime; removed with the item) | DONE |
| 21 | Process outputs: per-stage summaries (stages.json), /stages endpoint, case page panel | DONE |

## Phase 3: LangGraph, LangSmith, evals (see docs/PLAN_V3.md)

| # | Step | Status |
|---|------|--------|
| 22 | LangSmith tracing with default-deny masking | DONE |
| 23 | LangGraph engine, per-case checkpoints, resume after failure (legacy engine kept behind a flag) | DONE |
| 24 | Parallel document review and extraction; thread-safe ledger; atomic caches | DONE |
| 25 | LangSmith dataset + experiment runner with accuracy and cost feedback | DONE (dataset uploaded; first live experiment not yet run) |
| 26 | Additional fields: new labelled values on any document are proposed, approved once per policy (amendments), collected and shown; underwriter can type values in; never read by a rule (Phase A; custom document types not yet) | DONE |
| 27 | Additional documents: unplaced files are offered as document kinds, required per policy (amendments), checked for presence/owner/expiry/age, exported in `additional_documents` (Phase B) | DONE |
| 28 | Policy-driven everything: no templates, no fixed checkers | DONE. Document types, form-field labels, facts (subject, options, sensitive), definitions and rules (one expression language, one evaluator) all come from the compiled policy; doc review and extraction are model-only; restatement check + flagged rules wait for a person; policy diff; v3 dry run. Live (`python -m evals.run_all`, model-only, full cold run): documents 512/514, form_fields 140/140, required_documents 83/84, policy_results 70/70, summary 42/42, 0 confident-wrong; 109 model calls for 7 packs (was ~11). The two document misses are the PK-05 photo file renamed in this environment. Not done: a compiled document catalogue (duplicate/relevance/name-match conventions are still code), scanned-policy reading, quantifiers over documents, budget estimate |
