# Test packs: new values and additional documents

Manual test packs for the two new features. Synthetic data only. Every pack is the practice pack **PK-03** (applicant
Owen Hartley, submission date 2026-10-05) plus one change, so the standard results are the same in all of them and only
the new feature differs. Regenerate with `.venv/bin/python evals/make_new_feature_packs.py` (it rebuilds the pack
folders and keeps this README).

**Baseline (Z0, an unchanged PK-03), policy v1:** 8 files, form complete, 2 required documents not met, 0 rules not
satisfied, 3 rules needing review. Every pack below keeps the same standard results, except where a pack says that a
rule changes because a new source disagrees (A7).

## The two features
- **New values (A packs).** The review offers a new labelled value **only if it answers a fact that one of the policy's
  rules uses** (for example employment start date, used by EL-04) and the policy does not read that fact from this kind
  of document. Anything no rule could use is never shown. Using an offer adds it as another source of that fact for every
  case of the policy; if it disagrees with the other sources the rule becomes *Needs review*.
- **Additional documents (B packs).** Files that are not a standard type are offered as document kinds. Requiring a kind
  adds a presence / owner / expiry / age check for every case of the policy. No rule reads these.

## Setup (once)
1. Start the app (`.venv/bin/python -m uvicorn precheck.api.app:app --port 8000`) and open http://localhost:8000.
2. Policies: upload `starter_kit/policy_v1.pdf`, name it, **publish** it.
3. For each pack: New case, pick the policy, select **all PDFs** in the pack folder, wait for the review.
4. These tests need the real model. Discovery is on by default in the app (`PRECHECK_DISCOVER_FIELDS=off` disables it).

## Packs

| Pack | What was added | What to do | Expected |
|---|---|---|---|
| **Z0** baseline | nothing | Create the case | Nothing offered. No "Additional fields" or "Additional documents" section. Reference numbers above |
| **A1** payslip extras | Payslips print `Overtime pay`, `Tax code`, `Cost centre` | Open the case | **Nothing is offered**: no rule uses any of these |
| **A2** form extras | Form prints `Number of dependants`, `Preferred contact time`, `Existing customer`, `Referral code` | Open the case | **Nothing is offered**, same reason |
| **A3** statement extras | Statements print `Overdraft limit`, `Average daily balance` | Open the case | **Nothing is offered**. Transaction descriptions are never offered either |
| **A4** protected labels | Payslip prints gender, nationality, religion, marital status, `Cost centre` | Open the case | **Nothing is offered**. The protected labels appear nowhere |
| **A5** extras everywhere | Extras on the form, payslips and statements | Open the case | **Nothing is offered** |
| **A6** start date agrees | Both payslips print `Date joined: 12 Apr 2021` (the form says the same) | Click **Use and re-run** on *Date joined* | Offered under "Values a rule could use": answers *Employment start date*, used by **EL-04**. After using it, EL-04 stays *Satisfied* and its values cite the payslips as extra sources. It shows under "Added fields" as "Used by rules" |
| **A7** start date conflicts | Both payslips print `Date joined: 03 Feb 2025` (the form says 12 Apr 2021) | Click **Use and re-run** | Offered as in A6. After using it, EL-04 becomes **Needs review**: the sources disagree, which is the engine's normal handling of contradictory evidence |
| **A8** employment type | Both payslips print `Employment type: Permanent` | Click **Use and re-run** | Offered: answers *Employment type*, used by **EL-03**. EL-03 stays Satisfied |
| **A9** date of birth | Payslips print `Date of birth: 05 Nov 1992` | Open the case | The model may decline (it reads the fact as "date of birth on the photo ID") and offer nothing; offering it would also be acceptable |
| **B1** tax return present | `tax_return_owen_2025.pdf` (Owen Hartley, assessed 30 Jun 2026) | "Other kinds of document found" shows *Tax return*. Click **Require and re-run** | Status **Provided**, satisfied by `tax_return_owen_2025.pdf`. In `results.json` the file is `other` / `relevant: yes` in `documents` and listed under `additional_documents` |
| **B2** missing, insurance offered | `insurance_certificate.pdf` only, no tax return | Add *Tax return* with the *Require another kind of document* form; then require the offered insurance kind | Tax return: **Missing** ("No tax return in the pack"). Insurance: **Provided** |
| **B3** someone else's | `tax_return_mira.pdf` (Mira Castellan) | Require *Tax return* with **Applicant's own** | **Missing**: the file belongs to another person. Add a kind with **Any person**: **Provided** |
| **B4** old and expired | `tax_return_owen_2022.pdf` (assessed 31 May 2023), `vehicle_registration.pdf` (expired 31 Dec 2025) | In *Require another kind of document*: *Tax return* with **Dated within 12 months**; *Vehicle registration certificate* with **Date must not be past** ticked | Tax return: **Out of date** ("more than 12 months before submission"). Vehicle registration: **Out of date** ("Expired on 2025-12-31, before the submission date 2026-10-05"). Without the options both would be **Provided** |
| **B5** three kinds, all valid | Tax return 2025-26, insurance certificate (expires 31 Dec 2026), vehicle registration (expires 31 Mar 2027) | Require all three | Three offers; after requiring, three **Provided** statuses, each citing its file |
| **C1** both features | Payslip extras + tax return + insurance certificate | Require the offered kinds | Document kinds work; the payslip extras are not offered |

## Checks that apply to every pack
- **Verdicts.** Rule results, required documents and application form match the baseline (A7 is the one deliberate
  exception).
- **`results.json`** validates against the result schema (the export refuses otherwise). Without amendments it has no
  `additional_fields` / `additional_documents` keys.
- **Only rule-relevant values are offered**, and the card says which rule uses it.
- **Shared per policy.** After using a value or requiring a kind in one case, re-run another case of the same policy:
  it applies there without asking again.
- **Ignore.** Click **Ignore** on an offer: it disappears for every case of the policy.
- **Report.** "Printable report" has an *Additional documents* section when kinds are required, and unmet extra
  documents are listed under "Needs your attention".
- **No empty sections.** A case with no offers and no required kinds shows only a small collapsed
  "Require another kind of document" link.
- **Cost.** Re-running the same case costs nothing in tokens (everything is cached); the first review costs one model
  reading per file.

## Known limits to keep in mind while reviewing
- Which values the model ties to a rule fact depends on the real model, and it is deliberately cautious (A9).
- Document kinds are checked for presence, owner, expiry and age only. Values inside them are not extracted and no rule
  reads them. One file is matched to one required kind.
- The case list's "needs attention" flag and `summary` counts do not include additional documents (the schema defines
  those counts); they appear on the case page and in the report.
