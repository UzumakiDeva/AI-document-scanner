from pathlib import Path

from precheck.agents.extraction import FactStore
from precheck.agents.rules import evaluate_rule, run
from precheck.core.policy_spec import PolicySpec

SPEC = PolicySpec.model_validate_json(Path("evals/golden/policy_v1_spec.json").read_text())
RULE = {r.id: r for r in SPEC.rules}
MONTHS = ["2026-07", "2026-08", "2026-09"]


def store(**kw):
    """Baseline healthy case; override/remove facts via kwargs (None removes)."""
    s = FactStore()
    base = {"submission_date": "2026-10-05", "date_of_birth": "1989-03-14", "loan_term_months": 48,
            "loan_amount": 18000.0, "employment_type": "Permanent", "employment_start_date": "2019-06-03",
            "declared_net_monthly_income": 3150.0, "name_on_form": "Daniel Mercer", "name_on_id": "daniel  MERCER",
            "date_of_birth_on_form": "1989-03-14", "date_of_birth_on_id": "1989-03-14",
            "employer_on_form": "Northwind Freight Ltd"}
    base.update(kw)
    for k, v in base.items():
        if v is not None:
            s.add(k, v, "form.pdf", 1)
    for m in MONTHS:
        s.add("net_pay", kw.get("pay", 3150.0), f"pay_{m}.pdf", 1, m)
        s.add("employer_on_payslip", "northwind freight ltd", f"pay_{m}.pdf", 1, m)
        s.add("returned_items", 0, f"st_{m}.pdf", 1, m)
    return s


def res(rule_id, s):
    return evaluate_rule(SPEC, s, RULE[rule_id])


def test_healthy_case_all_satisfied():
    assert {r.result for r in run(SPEC, store())} == {"satisfied"}


def test_age_boundaries():
    assert res("EL-01", store(date_of_birth="2005-10-05")).result == "satisfied"      # exactly 21
    assert res("EL-01", store(date_of_birth="2005-10-06")).result == "not_satisfied"  # 20 years 364 days
    assert res("EL-02", store(date_of_birth="1965-10-05")).result == "satisfied"      # exactly 65 at 2030-10-05
    assert res("EL-02", store(date_of_birth="1964-10-05")).result == "not_satisfied"  # 66 at end of term
    r = res("EL-02", store(date_of_birth="1960-10-05", loan_term_months=72))
    assert r.result == "not_satisfied" and "age on 2032-10-05 = 72" in r.reason and "required at most 65" in r.reason and "= 2032-10-05" in r.calculation


def test_missing_payslip_needs_review_and_cites_available_values():
    s = store()
    s.facts = [f for f in s.facts if not (f.name == "net_pay" and f.period == "2026-08")]
    for rid in ("EL-05", "EL-06", "VR-02"):
        r = res(rid, s)
        assert r.result == "needs_review" and r.calculation is None, rid
    assert {v.name for v in res("EL-05", s).values} >= {"net_pay_2026_07", "net_pay_2026_09"}


def test_threshold_and_ratio_edges():
    assert res("EL-05", store(pay=2000.0)).result == "satisfied"        # at least 2,000
    assert res("EL-05", store(pay=1999.99)).result == "not_satisfied"
    assert res("EL-06", store(pay=2250.0, loan_amount=18000.0)).result == "satisfied"      # exactly 8x
    assert res("EL-06", store(pay=2250.0, loan_amount=18000.01)).result == "not_satisfied"


def test_contradictory_employment_type_is_needs_review_not_a_guess():
    s = store()
    s.add("employment_type", "Fixed-term contract", "letter.pdf", 1)
    r = res("EL-03", s)
    assert r.result == "needs_review" and "disagree" in r.reason
    assert res("EL-03", store(employment_type="Fixed-term contract")).result == "not_satisfied"
    assert res("EL-03", store(employment_type=None)).result == "needs_review"


def test_returned_payment_found_and_missing_statement():
    s = store()
    s.facts = [f for f in s.facts if not (f.name == "returned_items" and f.period == "2026-08")]
    s.add("returned_items", 2, "st_2026-08.pdf", 1, "2026-08")
    r = res("EL-07", s)
    assert r.result == "not_satisfied" and "2026-08 (2)" in r.reason
    s2 = store(); s2.facts = [f for f in s2.facts if not (f.name == "returned_items" and f.period == "2026-09")]
    assert res("EL-07", s2).result == "needs_review"


def test_verification_mismatch_is_finding_even_if_other_evidence_missing():
    r = res("VR-01", store(date_of_birth_on_id="1989-03-21"))
    assert r.result == "not_satisfied" and "1989-03-21" in r.reason
    assert res("VR-01", store(name_on_id=None)).result == "needs_review"
    # mismatch on one pair wins over a missing fact on the other
    assert res("VR-01", store(name_on_form="Someone Else", date_of_birth_on_id=None)).result == "not_satisfied"
    assert res("VR-03", store(employer_on_form="Other Ltd")).result == "not_satisfied"


def test_tolerance_exact_ten_percent_is_satisfied():
    assert res("VR-02", store(declared_net_monthly_income=3465.0)).result == "satisfied"      # exactly +10%
    r = res("VR-02", store(declared_net_monthly_income=3465.5))
    assert r.result == "not_satisfied" and r.calculation.endswith("%")


def test_unknown_rule_kind_and_errors_never_crash():
    spec = SPEC.model_copy(deep=True)
    spec.rules[0].expr = None
    assert evaluate_rule(spec, store(), spec.rules[0]).result == "needs_review"
    bad = store(date_of_birth="not a date")
    assert res("EL-01", bad).result == "needs_review"


def test_conflicting_submission_date_needs_review():
    s = store(); s.add("submission_date", "2026-11-05", "other.pdf", 2)
    assert res("EL-01", s).result == "needs_review"
