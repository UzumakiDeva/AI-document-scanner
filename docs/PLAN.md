# Precheck Loan Application Review — Foundation Plan (DRAFT, for discussion)

## Context
Hackathon prototype: take one loan application pack (PDFs) + a policy PDF → decision-ready case (structured JSON in the answer-key format + readable report + simple underwriter UI). Never approves/declines; every finding cites file+page (+rule ID); missing/unreadable/conflicting evidence → `needs_review` (except VR rules, where mismatch = `not_satisfied`). Policy is an input per case (a revised policy is held back for judging), so rules must NOT be hard-coded. Source: problem-statement docx + `starter_kit/` (policy_v1.pdf, document_types.pdf, result_schema.json, sample_response.json, 7 practice packs PK-01..07 with answer keys — PK-08 is absent).

## Key design principles
1. LLM does perception only (classify, extract values w/ page, read scans); **deterministic Python does all judgement** (date windows, averages, age, 10% tolerance, 8x income, name matching). Reproducible calculations, consistent results, cheap.
2. Policy → compiled once per case into a structured **Policy Spec** (JSON: fields AF-*, docs RD-*, rules EL/VR-* with required facts + rule kind + params). Rules evaluated from spec by a small library of generic checkers (threshold, age-at-date, date-window, match-names, tolerance, returned-payment). A revised policy changes the spec, not the code.
3. Fact store: every extracted fact = `{name, value, file, page, confidence}`. Rules consume only facts; no fact → `needs_review`. Findings without a source are dropped.
4. Report and UI are rendered from the same results JSON.
5. Scans are image-only PDFs → vision/OCR path; digital PDFs → text layer (cheap path).

## Agents (one per feature, thin LLM wrappers + deterministic cores)
| Agent | Feature | LLM? |
|---|---|---|
| `ingest` | PDF → per-page text / images, scan detection, page numbering gaps | no (pdftotext/PyMuPDF, OCR/vision for scans) |
| `policy_agent` | Parse policy PDF → Policy Spec (validated vs JSON schema, cached by policy hash) | yes |
| `doc_review_agent` (M1) | type, belongs_to, relevant, date/period, issuer, legible, complete | yes (+ rules for relevant/duplicate/complete) |
| `extraction_agent` | Extract only the facts the Policy Spec needs, per doc type, with page | yes |
| `form_agent` (M2) | AF-* field present/missing/unreadable; RD-* status + satisfied_by | hybrid |
| `rules_agent` (M3) | Run each EL/VR rule via deterministic checkers; produce values, calculation string, reason | no (LLM only for narrative reason, optional) |
| `report_agent` (M5) | Results JSON → readable report (HTML/MD) | template; LLM optional |
| `orchestrator` | Pipeline, status (processing/completed/failed), retries, cost/context control | no |
| `export` (M7) | Validate against `result_schema.json`, write answer-key-format file | no |
| `eval` | Score output vs practice answer keys (+ `also_acceptable`) | no |

## Proposed layout (tracked in codebase)
```
app/ agents/ core/(models, facts, checkers, policy_spec, schema) pipeline/ api/ (FastAPI) ui/ (simple web)
tests/ evals/ (scorer vs answer keys) docs/ (design notes for judging)
PROGRESS.md   <- implementation tracker (checklist per step, status, date)
```
git init + commit per step; `PROGRESS.md` is the in-repo tracker.

## Step-by-step implementation (each step = commit + PROGRESS.md tick)
0. Repo bootstrap: git, Python project, PROGRESS.md, config, `.env` for API key.
1. Models + schema: pydantic models mirroring `result_schema.json`; validator; load sample/answer keys.
2. Eval harness first: scorer comparing a result to answer key (enables TDD against PK-01..07).
3. Ingest agent: page extraction, scan detection, page-gap detection.
4. Policy agent → Policy Spec for policy_v1; golden-test vs hand-written spec.
5. Doc review agent (M1) incl. duplicate detection; eval on documents section.
6. Extraction agent + fact store.
7. Form/required-docs agent (M2).
8. Rules engine + checkers (M3); eval on policy_results.
9. Orchestrator, status tracking, cost/context controls (route text vs vision, cache by file hash).
10. Export (M7) + report (M5).
11. UI (M6): upload pack+policy, status, results tables, report, file/page citations, download JSON.
12. Robustness: revised-policy dry run (tweak thresholds/IDs), re-run same pack, failure paths, fairness check (no protected attributes).
13. Design doc for judging (agent split, policy representation, consistency, cost).

## Verification
Eval harness over PK-01..07 (per-section accuracy, needs_review vs wrong-answer cost); schema validation on every export; unit tests for each checker; end-to-end UI run on a pack; re-run under an edited policy.

## Decisions (confirmed with user)
- LLM: Claude API (PDF/vision input for scans; no OCR install).
- Stack: Python + FastAPI + simple HTML/JS UI.
- Policy: LLM compiles policy PDF → Policy Spec; generic checkers execute it; unknown rule shapes → needs_review.

- Models: tiered — Haiku 5.5 for doc classification; Sonnet 5.5 for policy compile, extraction, scans.
- PK-08 missing: proceed with PK-01..07, note gap in PROGRESS.md.
- Rule `reason` text: templated from calculation (deterministic).
- Cost: per-file calls, cache by file hash (and policy spec by policy hash), text-first, vision only for scans.

## Cost-effectiveness (top priority, per user)
- Tier 0 (free): pdftotext + deterministic parsers/regex/layout rules for digital PDFs (synthetic docs are templated); filename never trusted, but page text keywords classify obvious types without any LLM call.
- Tier 1 (Haiku 5.5): only documents/fields Tier 0 can't resolve with confidence; ONE combined call per file (classify + metadata + needed facts) with strict JSON output, not separate agents-per-call.
- Tier 2 (Sonnet 5.5): only scans (vision, downscaled ~150dpi grayscale), low-confidence escalations, and the one-time policy compile.
- Policy compile once per policy hash, cached on disk; file results cached by file hash + policy-spec hash; re-runs under a revised policy reuse doc review/extraction where facts needed are unchanged (extract the superset once).
- Prompt caching for shared instructions/schema; Batch API optional for offline evals.
- Rules, calculations, completeness, duplicates, report, export = zero LLM cost.
- Per-case budget guard + cost/token ledger (shown in UI and PROGRESS/eval output); hard cap aborts to needs_review rather than overspend. Eval reports cost per pack.

## Still open
None blocking.
