# Loan-policy test run: results and findings

Four new policies (home, education, gold, business), seven synthetic packs each (28 packs), run against the real model
with the policy as the only source of document types, fields, facts and rules. Submission date 2026-10-05 in every pack.

- Regenerate: `.venv/bin/python evals/make_loan_policy_packs.py` (policies in `loan_tests/policies/`, packs in `loan_tests/packs/<loan>/`, expectations in `loan_tests/expected/<loan>/`)
- Compile and print what each policy was read as: `PYTHONPATH=. .venv/bin/python evals/compile_loan_policies.py`
- Run one loan: `PYTHONPATH=. .venv/bin/python -m evals.run_loan_packs home` (also `education`, `gold`, `business`). Results are in `loan_tests/out/cases/<pack>/results.json`.
- Re-tally the saved results against the expectations: `PYTHONPATH=. .venv/bin/python loan_tests/out/tally.py`

Scenarios per loan: 1 happy path · 2 missing documents + foreign-loan documents mixed in · 3 stale/expired · 4 someone else's
documents · 5 conflicts + threshold failures (one ID is a scan) · 6 conditional document required but missing + form gaps ·
7 conditional document required and provided.

## Scoreboard (against my expectations, after fixing three of my own wrong expectations)

| Loan | Matches | Useful as a review? |
|---|---|---|
| Gold | 7 / 7 | **Yes, all seven.** Right statuses, right rule results, calculations shown (e.g. `0.75 x 3650.00 = 2737.50`, `\|62.00 - 52.00\| / 52.00 = 19.2%`) |
| Home | 3 / 7 on the assertions, **0 / 7 clean** | No: the valuation report is never accepted, so a perfect pack shows 2 false "missing" and a review flag |
| Education | 1 / 7 | No: a wrong **not satisfied** on a correct pack, and wrong persons accepted for the guarantor |
| Business | 3 / 7 on the assertions, **0 / 7 clean** | No: four documents falsely "missing" on a perfect pack and 7 of 12 rules sent to review |

"Matches" only counts what each pack asserted. Home H2/H4/H6, education E6 and business B2/B4/B6 also carry the false results
described below, so I do not count them as useful.

## What the policy-as-source change got right
- All four policies compiled with the exact id sets, 10–12 rules each, correct thresholds and operators, and conditional
  documents compiled as expressions (`loan > 0.8 x valued amount`, `loan > 100000`, `scholarship > 0`, `source = Purchased`).
- A 6-month window (business) was read correctly. New document types per loan were recognised, with no code change.
- Verification rules failed correctly when sources disagree (gold G5: DOB, weight), thresholds failed with the numbers shown,
  blank form fields were found (H6, E6, G6, B6), and expired / over-age documents were caught (gold G3, home H3 for ID and bill).
- Scanned IDs were read (H5, E5, G5, B5).
- Foreign documents (an admission letter in a home pack, a marksheet in a business pack) were marked not relevant.

## Defects found, most serious first

1. **Documents that name no person are rejected, and everything that depends on them fails** (home, business).
   Valuation reports (named by property), business bank statements, profit and loss, tax return, collateral valuation and
   business utility bills come back `belongs_to: unknown`, `relevant: unknown`. A required document is only accepted when
   the file is relevant, so the app reports them **missing**; the facts read from them are dropped, so EL-03/EL-04/EL-06/VR-02/VR-05
   go to *needs review* ("Annual turnover not found in the pack") even though the value is printed on the page.
   Effect on a perfect pack: home H1/H7 show RD-07 missing, RD-09 treated as required, EL-03 review; business B1/B7 show
   RD-04 to RD-08 missing and 7 rules in review. The registration certificate (which names the owner) was accepted, which shows the cause is the
   owner test, not the document type. Nothing in the policy can say "this document belongs to the application through the business name / property address".
2. **A policy that uses a standard type for two people merges them** (education). The policy distinguishes the student's and
   the guarantor's ID and payslips, but the compiled spec reuses `photo_id` and `payslip` for both. Consequences on the
   happy pack E1/E7: **VR-01 is *not satisfied*** (form name compared with the guarantor's ID name), EL-01 *needs review*
   (two dates of birth), VR-04 *needs review* ("guarantor name on id not found"). VR-01 is a confident wrong answer on a correct pack.
3. **"Any person's" owner accepts the wrong person** (education). RD-06 compiled with `owner: any` and was satisfied by the **student's** ID
   when the guarantor's ID was missing (E2) or expired (E3, where the guarantor's expired card should be out of date).
   In E4 a payslip for someone who is not the guarantor was accepted and EL-04 came out *satisfied*. The policy said the guarantor's, not the student's, and not anyone's.
4. **The reason for "not required" states the condition as if it were the cause** (gold, business, home).
   Business B2 (loan $80,000): *"loan amount is more than 100000, so no collateral valuation is needed"*. Gold G5 (source Inherited): *"source of jewellery is equal to
   \"Purchased\", so no purchase invoice is needed"*. The decision is right; the sentence says the opposite and would mislead an underwriter.
5. **When a condition cannot be evaluated the document is treated as required and missing** (home H2/H4/H6, because the valued amount is unreadable).
   Cautious and explained, but it is a knock-on of defect 1 and reads as an applicant failure.
6. Smaller:
   - A policy that has no payslips (gold) still came out with `required_months: 1`: the model invented a value for something the policy never defines. Harmless here, since no rule uses it.
   - Two of three payslips present gives **incomplete**, not missing. That is sensible; my first expectation was wrong, not the app.
   - A payslip in a gold pack counts as `relevant: yes` because it is a standard type and the applicant's, though the gold policy never asks for it (`not_relevant` 1, not 2).
   - Compile flags (EL-05 business, EL-06 home) say "returned items checked only in the required months, policy says all/unpaid". That is a fair flag. In the app saving the policy confirms it. In this run I confirmed it the same way.

## Usefulness of the written explanations
- Useful: gold reasons, calculation strings, and the "which month is missing" wording for payslips (*"no guarantor's payslip for 2026-08"*).
- Not useful: the document-status reasons for defect 1 are long and use internal language ("the pack records whether each belongs to the business and whether it is relevant as unknown ...").
  They do end with a clear action, but 12 such items on a perfect pack is noise an underwriter would stop reading.

## Per-pack outcome

| Pack | Matches expectations? | Notes |
|---|---|---|
| H1 happy | No | RD-07 missing, RD-09 required, EL-03 review (defect 1) |
| H2 missing + foreign | Yes (plus noise) | RD-04 incomplete, RD-07/08 missing, 2 foreign documents not relevant; RD-09, EL-05, VR-02 review as knock-ons |
| H3 stale | Partly | ID and bill out of date; valuation reported missing instead of out of date (defect 1) |
| H4 someone else's | Yes (plus noise) | Wrong payslip and agreement caught; valuation false missing |
| H5 conflicts | Partly | EL-05, EL-06, VR-01/02/03 correct; EL-03 review instead of not satisfied |
| H6 insurance missing + form gaps | Yes (plus noise) | Form incomplete, RD-09 missing correct; RD-07 false missing |
| H7 insurance provided | No | Same as H1 |
| E1 happy | No | VR-01 wrongly not satisfied (defect 2) |
| E2 missing + foreign | Partly | RD-06 wrongly present (defect 3) |
| E3 stale | Partly | Guarantor's expired ID not caught (defect 3) |
| E4 someone else's | Partly | Marksheet caught; payslips of another person accepted (defect 3) |
| E5 conflicts | Mostly | 7 rules correct; VR-04 review (defect 2) |
| E6 scholarship missing + gaps | Yes (plus noise) | RD-08 missing, form incomplete; VR-01/EL-01 noise (defect 2) |
| E7 scholarship provided | No | Same as E1 |
| G1-G7 | Yes | All correct |
| B1 happy | No | Defect 1 |
| B2 missing + foreign | Yes (plus noise) | Missing items right; other documents falsely missing |
| B3 stale | Partly | Registration and ID out of date right; P&L and bill "missing" |
| B4 someone else's | Yes (plus noise) | Certificate and statement caught; rest false |
| B5 conflicts | Partly | EL-01, VR-03, VR-04 right; rest review |
| B6 collateral missing + gaps | Yes (plus noise) | RD-08 missing, form incomplete right |
| B7 collateral provided | No | Same as B1 |

Cost: 8–23 model calls and 14–36 s per pack, four loans in parallel; no pack failed.

---

# After the fixes (second run, same 28 packs): 28 / 28 match

| Loan | Before | After |
|---|---|---|
| Gold | 7 / 7 | 7 / 7 |
| Home | 3 / 7 (0 clean) | 7 / 7 |
| Education | 1 / 7 | 7 / 7 |
| Business | 3 / 7 (0 clean) | 7 / 7 |

Left over, and correct: when a pack lacks the valuation report (H2), the insurance condition cannot be tested, so RD-09 stays *missing* with that reason;
EL-05/EL-06 go to review when a month's statement or payslip is absent.

## What changed in the app
1. **Documents about no person are tied to the applicant through what the application itself states** (`precheck/agents/doc_review.py`). The reading now also returns
   the people and organisations a document is about and the addresses / numbers on it. A business statement, profit and loss, valuation report or tax return counts as the applicant's when its business, property address or number
   appears on the application form or on one of the applicant's own documents (the registration certificate). Documents that name people, none of them the applicant, are someone else's.
2. **Policies that treat two people's copies of one kind differently are kept apart** (`policy_spec.py`, `policy.py`, `doc_review.py`). A document type can now declare a `subject` (guarantor) and
   `same_kind_as` (photo_id); the compiler is told to declare them, a spec that serves two owners with one type is rejected so the compile retries, and the name on the document decides
   which type it is. Where one kind carries several people, only the person the application names counts, so another person's payslip is no longer accepted as the guarantor's.
3. **A requirement's own owner is now enforced** (`form.py`): it was read by nothing before. "Applicant" now needs a document tied to the applicant; "any" also makes the type acceptable from anyone. The compiler prompt says to use "any" only when the policy says so.
4. **"Not required" reasons** now say *Needed only if loan amount is more than 100000 (loan amount 80000); that does not apply, so no collateral valuation is needed*.
5. **Name order** no longer matters when matching a document to the applicant: one reading came back "Nambiar Priya", which made the whole home pack "someone else's".

Tests: 5 new in `tests/test_ownership.py`; suite 170 passed, 1 failed. The failure (`test_ingest`, an unexpected extra practice-pack file) fails identically without these changes.
Practice packs PK-01..07, live: documents, form fields and required documents unchanged; EL-07 shows *needs review* on every pack because the cached v1 policy still carries an unconfirmed meaning-check flag (saving the policy in the app clears it); that too is the same without these changes.

---

# Parent-age policy (family-sponsored education loan): 10 packs

Policy `loan_tests/policies/family_loan_policy_v1.pdf`; generator `evals/make_parent_age_packs.py`; run `PYTHONPATH=. .venv/bin/python -m evals.run_loan_packs family`.
Rules: father no more than 65 and mother no more than 62 **at maturity** (submission date + loan term from the form); student at least 18; loan at most $30,000; form-vs-card checks for student, father and mother.

**Supported: yes.** The compiler declared separate father and mother ID types (same kind as the student's photo ID), the age rules compiled to `age on (submission + term months)`, and the calculation is shown
(`2026-10-05 + 60 months = 2031-10-05; age on 2031-10-05 = 63: required at most 62`). Boundaries are right (exactly 65 passes, 63 against 62 fails).

**Defect found and fixed:** with two role types of one kind, the first run labelled the mother's card as the father's (RD-06 missing, VR-02 wrongly *not satisfied* on a happy pack). The fix (`doc_review.py`,
`_role_on_form`) picks the role by the label that stands before the person's name on the application form, whatever order the card prints the name in ("Iyer Rajan" = "Rajan Iyer"). 10 / 10 packs now match; the other 28 packs still match.

**Known limit:** when the form does not name the person (blank father's name, F7) or the card carries a different surname (F6), the card cannot be tied to father or mother. The app then reports that parent's ID *missing* and sends the age rule and
the comparison to review; it never uses an unlinked person's age. Safe, but the "missing" wording is a little misleading when a card is in fact in the pack.
