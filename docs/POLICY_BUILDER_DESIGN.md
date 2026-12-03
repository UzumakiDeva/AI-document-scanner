# Policy Builder: create a policy from form input (system design)

Status: approved and implemented (phases 1 and 2). Decisions: the generated PDF is a clean generic layout; uploaded PDF policies stay
exactly as they are (no conversion into the builder, so the old phase 3 import is dropped); a cost note is shown before compiling.

**As built, where it differs from the text below**
- Compilation is **whole-policy**, not per item: the app prints the user's wording with its assigned ids (`policy_input.to_text`) and calls the
  existing `compile_policy`, so the id guard, repair retry, meaning check and hash cache are reused unchanged. An unchanged wording costs 0 calls;
  any edit recompiles the policy (one read plus one check). There is no `compile-item` endpoint.
- Endpoints: `POST /api/policies/builder`, `POST /api/policies/builder/estimate`, `GET|PUT /api/policies/{id}/input`, `POST /api/policies/{id}/edit`.
- UI: `#/write` (new) and `#/write/<id>` (edit a draft); the policy page offers "Edit wording" on drafts and "Edit as new version" on saved ones.
- Code: `core/policy_input.py`, additions to `core/policy_library.py` and `api/policies.py`, `tests/test_policy_builder.py`.
- Not yet done: a live run against the real model (the UI was checked without submitting, so no tokens were spent), the live-eval equivalence check
  against the practice packs, and paste-a-block splitting.

## 1. Problem

Today a policy only enters the system as a PDF. The user must author that document elsewhere, upload it, and wait for
`policy_agent.compile_policy` to turn the prose into a `PolicySpec`. The user already knows the form fields, documents and rules;
the PDF is only a transport format.

**Goal:** the user enters the policy as inputs in the app. The app produces (a) the machine-readable `PolicySpec` and (b) a
readable policy document, from the same input. No policy PDF has to be written by hand.

## 2. Design principle: no static matching

The application must not contain a fixed list of rule types, field types, document types or rule templates that a policy has to
fit. A future policy can say anything; the system must not be limited by what we anticipated.

Therefore:

- **The user states every rule, field and document in their own words.** The builder has no rule catalogue, no
  "Minimum age" template, no preset field list, no parameter forms per rule kind.
- **The model does the interpretation** (words → expression tree, document description → document type, field label → field),
  exactly as it does today for PDFs. This is the "perception by model" half of DESIGN §1.
- **Plain Python still does every judgement on a case** (`agents/rules.py` runs the expression tree). Nothing about how a case is
  verified changes.
- **What stays fixed is the grammar, not the content.** The expression language (`core/expr.py`: facts, aggregates, `every`/`any_of`,
  `same`, ~17 operations) is the only vocabulary rules are compiled into. It is generic, not rule-specific. If a future rule needs an
  operation the grammar lacks, the compiler marks it `expr: null` and it goes to `needs_review` (never approximated); adding one operation
  to `expr.py` then opens it to all policies.

Note on what exists today: `default_doc_types.json` (six standard document types) is already in the repo. The builder does not extend
or depend on it; it is the model, not a list, that declares document types for a new policy (the six stay recognised as they are now).

## 3. Core decision: structured input, model-compiled, code-validated

```
                         ┌───────────────────────────► policy.pdf  (user's own wording, laid out; for people)
 Form (free text) ─► PolicyInput ─► compile per item (model) ─► validators (code) ─► spec.json ─► existing pipeline
                                         ▲                         │
                                         └── repair retry ◄────────┘   + English read-back check (model) + person confirms
```

Options considered:

| Option | Verdict |
|---|---|
| A. Form → generated PDF → existing upload path | Works, but the model re-reads a document we just generated from data we already hold, and ids/structure are guessed from prose. |
| **B. Form (free text per item) → PolicyInput → model compiles each item with ids assigned by the app → code validators → spec** | **Chosen.** No static rules; each item compiles on its own so errors are local; ids come from the app, not guessed. |
| C. Deterministic compiler from templates | Rejected: it is exactly the static matching the product must not have. |

Why compile per item rather than the whole document: the user sees which sentence failed ("this rule could not be expressed, it will
go to a person"), an edit recompiles only that item, and cost scales with what changed.

## 4. Data model: `PolicyInput`

Stored at `out/policies/<id>/input.json`.

```
PolicyInput
  header:       { title, lender, product, version_label, effective_date, purpose_text? }
  definitions:  [ { term, meaning } ]               free text ("Submission date: the 'Received on' box…", "Required months: …")
  form_fields:  [ { key, label, notes? } ]          label as printed on the form; the model infers type/options from label + notes
  documents:    [ { key, name, requirement } ]      requirement in words ("utility bill or bank letter, applicant's name, dated within 3 months…")
  rules:        [ { key, category: eligibility|verification, text, evidence? } ]   rule in words; evidence = which documents it reads, optional hint
```

- `key` is an internal stable id. The app assigns the public ids `AF-nn / RD-nn / EL-nn / VR-nn` in display order, writes them into
  `input.json` once, and never renumbers within a version (a deleted item leaves a gap).
- No type dropdowns, no threshold fields, no "pick a template". Numbers live inside the user's sentence; the model copies them
  exactly (the existing compile prompt already requires that), and the read-back check confirms.
- A user may also paste a block of text ("add these five rules") and the app splits it into items; the splitting is model work too,
  and the user sees the resulting list before anything compiles.

## 5. Compilation (reuses the existing agent, one change: the input arrives structured)

`policy_agent` gains `compile_input(input, ledger)`. It reuses `SYSTEM`, the golden few-shot, `complete_json`, the repair retry and the
guards, with these differences:

1. **Ids are given, not discovered.** The prompt receives `{"AF-01": "Full name", …, "EL-01": "The applicant is at least 21…"}`. The existing
   guard `spec.ids() == wanted ids` becomes exact by construction (the app, not the text, defines the set), so a model can't drop or invent a rule.
2. **Per-item cache**, keyed by hash(item text + the definitions it depends on): editing one rule recompiles that rule only; unchanged items cost 0 tokens
   (same mechanism as the existing policy hash cache, finer grain).
3. **Document types, facts and metrics are model-declared** from the documents and rules the user wrote, as today. The user never edits facts.
4. **Validation is code and unchanged**: `PolicySpec._consistent` + `expr.validate` (unknown fact, wrong type, owner clash, non-boolean rule).
   Failures go back to the model once with the error, then surface to the user against the specific item.
5. **Meaning check unchanged**: `verify_restatements` prints each tree in English and a second cheap model call says whether it still means the
   user's sentence. Differences are flagged on the review page; saving is the confirmation.
6. **Anything the grammar cannot express** → `expr: null` + `note`; the item is shown as "this rule will always go to a person". Same as today.
7. **Sensitive handling unchanged**: the model sets `sensitive` for third-party / protected-category facts; the review page asks for confirmation.

Result: a rule nobody has thought of yet works the day a user types it, as long as the grammar can express it; if it cannot, it degrades
safely and visibly, and the fix is one grammar operation, not a catalogue entry per rule.

## 6. Backend

| Piece | Responsibility |
|---|---|
| `core/policy_input.py` | pydantic `PolicyInput`, id assignment, canonical JSON (for hashing) |
| `agents/policy.py` `compile_input` | as section 5 |
| `core/policy_document.py` | renders `policy.pdf` from `PolicyInput` using the user's wording verbatim (header, definitions, A1 form table, A2 documents table, Part B rules) via `pymupdf.Story` (already a dependency). Layout only, no interpretation, so it can't differ from what the user typed |
| `core/policy_library.py` | `create_from_input`, `update_draft_input`, `clone_to_draft`; writes `input.json`, `spec.json`, `policy.pdf`, `meta.json` with `source: "builder"` (absent = upload). Lifecycle, immutability of published policies, in-use deletion rule, version diff are unchanged because they read `spec.json` |

For builder policies the duplicate-detection `sha` hashes the canonical `PolicyInput`. Uploaded PDF policies stay as they are (view-only).

### API (additive)

| Method / path | Purpose |
|---|---|
| `POST /api/policies/builder` | create a draft from `PolicyInput` + name; compiles; returns the usual `describe()` view |
| `PUT /api/policies/{id}/input` | replace a draft's input and recompile changed items (409 if published) |
| `POST /api/policies/{id}/compile-item` | compile/recompile one item, return its restatement, errors and cost; used while typing a rule |
| `POST /api/policies/{id}/edit` | clone a published builder policy into a new draft (next version on save) |
| `GET /api/policies/{id}/pdf`, `publish`, `delete`, `GET` | unchanged |

No catalogue endpoint exists, because there is no catalogue.

## 7. UI (Policies page)

"Add a policy" offers **Upload a policy PDF** (today) or **Write a policy** (new). Writing is one page with four lists, each a plain list of
text rows with add / remove / reorder:

1. **Basics**: title, lender, product, effective date, definitions (term + meaning).
2. **Application form**: one row per field (label).
3. **Required documents**: one row per document (name + requirement in words).
4. **Rules**: one row per rule: category + sentence. After a short pause (or "Check this rule"), the row shows how the system understood it in plain
   English (the existing restatement), the facts it will read, and one of: *understood*, *please check this*, or *can't be checked automatically: goes to a person*.

Then the existing review page (restated rules, flagged/sensitive confirmations, diff against the previous version, token usage) and "Looks right, save policy".
Drafts autosave. A cost note appears before compile ("about N model calls"), consistent with the Usage pages.

## 8. Safety, fairness, privacy

- Policy text is data: it can't change how the compiler or evaluator behaves; the evaluator is code reading a validated tree.
- Protected-attribute and third-party facts require the policy to state them and are confirmed by a person before saving (as today).
- Everything user-written is HTML-escaped in the generated PDF; the UI keeps the `textContent`-only rule.
- No model call ever decides a case outcome; it only translates policy words into the tree, once, with a second model check and a human confirmation.
- Same non-goals as today: no login/roles, storage is files on disk, the system never approves or declines.

## 9. Testing

1. **Equivalence with the PDF path** (live, `evals/`): enter policy v1 as `PolicyInput` using v1's wording; the compiled rules must evaluate
   identically to `evals/golden/policy_v1_spec.json` on all practice packs (`evals.run_all` score unchanged). Repeat for v2 and v3 text.
2. **Offline unit tests with the fake model** (existing style): given ids are exactly the compiled ids; a dropped or invented item is rejected;
   one failing item reports against its key; per-item cache hit costs 0 calls; an edit recompiles only that item.
3. **Novel-rule test**: a rule outside everything seen before, expressible in the grammar, compiles and evaluates correctly; one that is not
   expressible becomes `expr: null` and evaluates to `needs_review`.
4. **Guards**: duplicate ids, unknown fact, owner clash, editing a published policy returns 409, uploaded policies can't be edited.
5. **Document rendering**: the generated PDF contains the user's text verbatim, escaped, with the assigned ids.
6. **Browser check** of the write → check rule → review → save flow (as in `UI_BUGS.md`).

## 10. Phasing

| Phase | Scope |
|---|---|
| 1 | `PolicyInput`, `compile_input` with given ids and per-item cache, document renderer, create/update/compile-item/edit API, library `source` flag, offline tests |
| 2 | The "Write a policy" UI with live per-rule understanding, autosave, clone-to-edit, version diff |
| 3 | Paste-a-block splitting, import of an uploaded PDF policy into the builder (spec → input items with the original sentences), `PolicyInput` JSON export/import |

## 11. Risks and decisions

| Risk | Mitigation |
|---|---|
| The model mis-translates a typed rule | Same defences as the PDF path: exact thresholds copied, validators, English read-back by a second call, human confirmation before saving. |
| A rule needs something the grammar lacks | Visible "goes to a person" status; add one operation to `expr.py` and recompile. Track these to see which operations to add. |
| Each compile costs tokens | Per-item cache; only changed items recompile; token usage shown per policy as now. |
| Free text is less structured than a form | Intentional (that is what keeps the product open-ended); the live restatement gives the structure back to the user for checking. |

**Decisions needed:**
1. Should the generated PDF follow a specific lender layout, or a clean generic one?
2. Should uploaded PDF policies be convertible into the builder (phase 3)?
3. Is a cost/time note before compiling acceptable (compile needs a model, unlike the template idea)?
