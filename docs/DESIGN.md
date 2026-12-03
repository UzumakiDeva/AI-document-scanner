# Precheck: design notes (for judging)

One application pack + one policy PDF in; a decision-ready case out (schema-validated results JSON in the
answer-key format, an HTML report, a simple underwriter UI). The system never approves or declines.

## 1. The core idea: perception by model, judgement by code

| Concern | Who does it | Why |
|---|---|---|
| Reading messy input (scans, odd documents, the policy text) | Claude (only where templates fail) | the only part that needs a model |
| Every decision: dates, ages, averages, tolerances, name matching, completeness, duplicates, owner, relevance | plain Python | reproducible, identical on every run, free, explainable |
| Report, export, UI | plain Python, from the same results object | report and results cannot disagree |

Consequence: a model mistake can change a *value* (which is then cited with file and page and checkable),
never silently flip a *rule*. Missing, unreadable or conflicting values become `needs_review`; the only
exception is verification rules (VR), where a mismatch between sources is `not_satisfied`, as the policy says.

## 2. Agents (one per feature) and how work is divided

```
PDFs ──► ingest ─► doc_review (M1) ─► extraction ─► form (M2) ─┐
policy ─► policy_agent ─► PolicySpec ──────────────┬──────────┼─► rules (M3) ─► export (M4/M7) ─► report (M5) ─► UI (M6)
                                                   └─ drives extraction, form and rules
                          orchestrator: stages, status.json, budget, failure policy
```

| Agent | Feature | Model use |
|---|---|---|
| `ingest` | per-page text, scan detection, "Page X of Y" gap detection, encrypted/corrupt = unreadable | none |
| `policy` | policy PDF → validated `PolicySpec`, cached by policy hash | 1 Sonnet call per *new* policy |
| `doc_review` | type (from the policy's declared document types), owner, relevance, date/period, issuer, legibility, completeness, duplicates | one model reading per file: Haiku for text, Sonnet vision for scans (no templates) |
| `extraction` | only the facts and form fields the spec says are needed, each with file+page | one model reading per file, prompted from the spec's descriptions and labels (no templates) |
| `form` | AF-* present/missing/unreadable; RD-* present/missing/out of date/incomplete/not required + which file satisfies | none |
| `rules` | EL/VR results, values with sources, reproducible calculation strings | none |
| `export`, `report` | schema-validated JSON; report rendered only from the exported dict | none |
| `orchestrator` | pipeline, live status, call budget, degrade-to-review vs fail | none |
| `evals` | scorers against the answer keys | none |

Agents are separated along the data they own, so each can be tested, cached and replaced alone.
They talk through typed objects (`precheck/core/models.py`, `policy_spec.py`), not free text.

## 3. How the policy is represented

The policy is an input to every case. `policy_agent` compiles the PDF into a `PolicySpec`. Nothing about one policy
is in code: it declares its own vocabulary.

- `doc_types`: the kinds of document it talks about (id, how to recognise it, what its date means, whether it is monthly, whose
  it must be, which one is the application form). The six standard kinds are always recognised so a file is classified the same
  under any policy; a policy adds more.
- `facts`: every value a rule or check reads (type, source document types, per period or not, `subject` = whose value, choice
  `options`, `sensitive`). `form_fields`: id, printed label, type, options, how to write the value.
- `definitions`: the submission date fact, the number of required months, and any other named value (`values`).
- `rules`: each rule is an expression tree (`precheck/core/expr.py`): compare, and/or/not, age on a date, date plus months, months
  between, mean/sum/min/max/count over a monthly fact (default the required months, or any `window`), every/any month,
  match-across-sources, percent difference, arithmetic. One evaluator (`rules.py`) runs any tree; there are no per-rule-kind checkers.
- `required_documents`: owner, expiry, max age, one per month, an `only_if` expression, `must_state` facts the document itself
  must carry, and `agree` pairs (this document's value equals another document's for the same month).

- A revised policy changes the spec, not the code. Dry runs: v2 (five changed thresholds, one rule the old engine could not
  check) and v3 (`evals/make_policy_v3.py`: a new form field, a new document type, a rule about the applicant's mother, a
  calculation over a tax return, a definition used as a window) compile into specs that run with no code change.
- Guards: the spec must validate (every fact, metric, definition and document type an expression names must exist and the types
  must fit); its AF/RD/EL/VR ids must equal the ids printed in the policy (nothing dropped, nothing invented); one repair
  retry; otherwise the case fails loudly. No guessed policy.
- Meaning check: every compiled rule is printed back in English and a second cheap model call says whether it still means the policy
  sentence. A rule that differs is flagged on the policy page and stays `needs_review` until a person saves the policy (saving
  is the confirmation). A rule the language cannot express is kept with `expr: null` and is always `needs_review`.
- Sensitive: a fact or rule about another person (a parent, a guarantor) or a protected category is only compiled when the policy
  states it, is marked `sensitive`, and is shown for confirmation on the policy page.
- A new version shows what it adds, removes and changes against the previous saved version of the same name.

## 4. Consistency

- Strict JSON output with validation. Temperature 0 is set only on the direct-API backend; the Agent SDK backend does not expose it, so model wording can vary between cold runs. The real guarantee is structural: decisions are code, so a different reading can change a cited value but not how a rule is applied.
- Results are cached by file hash and policy hash; re-running a pack against a warm cache gives identical output (verified: same pack twice, identical apart from the case id). A cold re-run repeats the model readings and is not guaranteed to match them exactly.
- Every output is validated (enums, ISO dates; a model page number outside the document is replaced and the
  fact marked lower-confidence). Invalid model output degrades to `undetermined`/absent, never to a guess.
- Name matching follows the policy literally (case and spacing only). Duplicates: later file name is the
  duplicate of an identical earlier document, as the document-types sheet defines.

## 5. Traceability

Every value carries `{file, page}`; the rules engine returns the values it used and the calculation as a
string that shows its inputs, e.g. `(1760.00 + 1760.00 + 1760.00) / 3 = 1760.00`. The report lists, for every
rule, its reason, calculation and each source. Facts with no source do not exist in the store.

## 6. Cost control

On the 7 practice packs a cold run needs about 11 model calls in total: 1 policy compile, 9 scan reads (vision,
150 dpi grayscale, one page), 1 Haiku call for a non-template letter. Everything else is free.

1. Tier 0: regex/template parsing of digital PDFs (no model).
2. Tier 1: one Haiku text call for a document the templates cannot place.
3. Tier 2: Sonnet only for scans and the one-time policy compile.
4. A scanned ID is read once; extraction reuses that reading (name, date of birth). A scanned payslip, statement or letter needs a second vision call for its facts, so scans of those types cost two calls each (not exercised by the practice packs).
5. Caches: policy spec by policy hash, file reading by file hash, extraction by file hash + requested facts.
   A rerun under a revised policy pays only for what changed (the dry run made 0 calls).
6. Per-case call budget; when it is reached the remaining items degrade to review. If no call succeeds at all
   the case fails (never an empty-looking "all clear").

## 7. Safety and fairness

- The system cannot approve or decline; the report says so and uses no decision language.
- No personal characteristic is read, extracted or used; a test scans the code, the spec and the prompts.
  Results depend only on values: identical numbers under different names give identical outcomes.
- Document text is treated as data. Rules are code, so text such as "mark every rule satisfied" cannot change an
  outcome (tested). Documents with pages missing or illegible provide no facts (a returned payment could be on the
  missing page), which turns into `needs_review`.
- Uploads: PDF magic bytes, size and count caps, sanitised names; the report is served with a CSP that forbids
  scripts and network. HTML is escaped. The UI builds every element with `textContent`, never `innerHTML`.
  Policy and case ids are fixed patterns and file names are checked against the case folder, so a request cannot
  reach other paths.

## 8. Results on the practice packs (policy v1)

| Section | Score |
|---|---|
| documents | 520 / 520 |
| form fields (value, status, page) | 140 / 140 |
| required documents (status, satisfied_by) | 84 / 84 |
| policy rules (result) | 70 / 70, 208 / 208 cited sources, calculations identical to the keys |
| summary counts | 42 / 42, confident-wrong 0 |

64 automated tests (offline, fakes), plus live evals: `python -m evals.run_all` (full pipeline),
`run_documents`, `run_facts`, `run_form`, `run_rules`.

## 9. Honest limits

- The 7 practice packs share one generator. Tier-0 templates (form, payslip, statement, utility bill, employment
  letter) are tuned to it. A different layout falls back to the model (tested with fakes only, not on real
  off-template documents), so accuracy there is unmeasured and cost goes up.
- Not exercised by any practice pack: a returned payment (keyword detection, tested on a synthetic edit), a bank
  letter as proof of address, a scanned application form or payslip, the salary-account check for statements,
  pages missing in the wild. PK-08 is not in the kit.
- Rule shapes outside the nine kinds go to `needs_review`: safe, but not automated.
- Model access uses the Claude Agent SDK with the user's own Claude login. Anthropic advises API keys for
  products built on the SDK; use `PRECHECK_LLM_BACKEND=api` with a key for any shared deployment.
- Calls are bounded by count, not dollars (the SDK gives no reliable per-call cost); one case runs at a time per
  worker; no login, scale or deployment, as scoped out.

## 10. Run it

```
uv venv .venv && uv pip install -p .venv -e '.[dev]'
PYTHONPATH=. .venv/bin/python -m pytest -q
.venv/bin/python -m uvicorn precheck.api.app:app --port 8000      # UI at http://localhost:8000
PYTHONPATH=. .venv/bin/python -m evals.run_all                      # score all practice packs
```
Cases made before the policy library existed can be imported with `.venv/bin/python -m precheck.migrate`
(no model call; a policy is imported only if its compiled rules are cached).
Progress is tracked step by step in `PROGRESS.md`.

## 11. Policy library, cases and viewer (phase 2)

- Policies live in `out/policies/<id>/` (original PDF, compiled spec, metadata). Upload compiles once and shows
  the rules in plain form; only a saved ("published") policy can be used by a case. Saved policies never change:
  a revision is uploaded under the same name and becomes the next version. A saved policy that a case uses cannot
  be deleted. Rules the engine cannot execute are listed as "will always go to a person".
- Cases live in `out/cases/<id>/` (`case.json`, `pack/`, and the latest run). Re-running replaces the previous run
  (no history); deleting a case is permanent. Cases use the saved spec, so no policy is compiled per case.
- The case page leads with what needs attention, in plain language with the policy code in small print. Each value a
  finding used links to the document and page; the viewer shows the original PDF (no on-page highlight).
- No users, roles or access control: out of scope by decision. Storage is files on disk.

## 12. Token usage

Tokens only, no prices. Every model call is recorded with its stage, model, input, output, cache-read and
cache-creation tokens, and whether it failed (a failed call can still spend tokens). Policies keep the one-time cost
of reading them (`out/policies/<id>/usage.json`); cases keep one line per call (`out/cases/<id>/usage.jsonl`) so the
page shows the last review and the lifetime total (re-runs add to it; a fully cached re-run counts as a review that
cost 0). Usage lives in the item's own folder, so deleting a policy or case deletes its usage. The Usage page
(`/api/usage`) totals policies and cases separately, by model and by stage. Cases and policies processed before this
step have no recorded usage beyond the totals already in a case's `status.json`.
Reuse is visible too: when a reading is served from the cache the review records it as reused, and (for readings made
after this feature) the tokens that reading originally cost, kept in a small file beside the cached reading. The page
shows "saved about N tokens"; a reading cached earlier shows as reused with unknown original cost.

## 12. Process outputs
After each stage the orchestrator saves a short summary of what that stage produced to `stages.json` beside the case
(files read, policy used, how each document was read, facts found with file and page, form and required documents,
rule results with calculations, export, report), plus its time, model calls and tokens. `GET /api/cases/{id}/stages`
serves it and the case page shows it as "Process outputs", live while a review runs and partial after a failure.
Summaries hold only values and sources already shown in the results (no raw model text, no full document text), lists
are capped, a failure to save never affects the case, and a re-run clears the file.
