"""A policy that adds a document type, a form field, a definition and rules the old engine had no checker for."""
import copy
import json

import pytest

from precheck.agents import policy as P
from precheck.agents.extraction import FactStore
from precheck.agents.rules import evaluate_rule, run
from precheck.core import expr as X
from precheck.core.policy_spec import PolicySpec
from tests.test_policy import FakeClient, GOLD, TEXT

V3 = copy.deepcopy(GOLD)
V3["doc_types"] = [{"id": "tax_return", "name": "Tax return", "description": "annual income tax return",
                    "date_meaning": "tax year end, YYYY-MM-DD", "issuer_meaning": "tax authority"}]
V3["facts"] += [
    {"id": "mother_date_of_birth", "description": "Date of birth of the applicant's mother", "from_docs": ["application_form"],
     "type": "date", "subject": "mother", "sensitive": True},
    {"id": "annual_income", "description": "Total income on the tax return", "from_docs": ["tax_return"], "type": "number"}]
V3["form_fields"] += [{"id": "AF-11", "name": "Mother's date of birth", "label": "Mother's date of birth", "type": "date"}]
V3["definitions"]["values"] = {"max_age_gap": 50}
V3["rules"] += [
    {"id": "EL-90", "category": "eligibility", "text": "The applicant's mother is at least 50 on the submission date.",
     "expr": {"op": "gte", "args": [{"op": "age_on", "args": [{"fact": "mother_date_of_birth"}, {"fact": "submission_date"}]}, {"def": "max_age_gap"}]},
     "sensitive": True},
    {"id": "EL-91", "category": "eligibility", "text": "Annual income on the tax return is at least 12 times declared monthly income.",
     "expr": {"op": "gte", "args": [{"fact": "annual_income"}, {"op": "mul", "args": [12, {"fact": "declared_net_monthly_income"}]}]}},
    {"id": "EL-92", "category": "eligibility", "text": "Something the language cannot say.", "expr": None, "note": "needs a credit bureau"}]


def _store(**kw):
    s = FactStore()
    for k, v in {"submission_date": "2026-10-05", "mother_date_of_birth": "1960-01-01", "annual_income": 40000,
                 "declared_net_monthly_income": 3000}.items():
        if kw.get(k, v) is not None:
            s.add(k, kw.get(k, v), "form.pdf", 1)
    return s


def _res(spec, store):
    return {r.rule_id: r for r in run(spec, store)}


def test_new_facts_rules_types_and_definitions_validate_and_evaluate():
    spec = PolicySpec.model_validate(V3)
    assert {t.id for t in spec.doc_types} >= {"tax_return", "payslip"}   # declared + the standard catalogue
    r = _res(spec, _store())
    assert r["EL-90"].result == "satisfied" and r["EL-91"].result == "satisfied"
    assert r["EL-92"].result == "needs_review" and r["EL-92"].reason == "needs a credit bureau"
    assert _res(spec, _store(mother_date_of_birth="1990-01-01"))["EL-90"].result == "not_satisfied"
    assert _res(spec, _store(mother_date_of_birth=None))["EL-90"].result == "needs_review"
    assert _res(spec, _store(annual_income=30000))["EL-91"].result == "not_satisfied"
    assert spec.fact_ids_needed() >= {"mother_date_of_birth", "annual_income"}


def test_and_or_follow_the_rule_a_failure_wins_over_a_missing_value():
    spec = PolicySpec.model_validate(V3)
    both = {"op": "and", "args": [spec.rules[-3].expr, spec.rules[-2].expr]}
    rule = spec.rules[-3].model_copy(update={"expr": both})
    assert evaluate_rule(spec, _store(mother_date_of_birth="1990-01-01", annual_income=None), rule).result == "not_satisfied"
    assert evaluate_rule(spec, _store(annual_income=None), rule).result == "needs_review"


def test_a_bad_expression_is_rejected_and_repaired(tmp_path):
    bad = copy.deepcopy(V3)
    bad["rules"][-3]["expr"] = {"op": "age_on", "args": [{"fact": "no_such_fact"}, {"fact": "submission_date"}]}
    c = FakeClient(bad, V3)
    text = TEXT + "\nAF-11 Mother's date of birth\nEL-90 EL-91 EL-92 new rules\n"
    assert P.compile_policy(text, client=c, cache_dir=tmp_path).ids() >= {"EL-90", "AF-11"}
    assert c.calls == 2


def test_an_undeclared_document_type_is_rejected():
    bad = copy.deepcopy(V3)
    bad["facts"][-1]["from_docs"] = ["utility_letter"]
    with pytest.raises(ValueError, match="undeclared document types"):
        PolicySpec.model_validate(bad)


def test_a_rule_that_returns_a_number_is_rejected():
    bad = copy.deepcopy(V3)
    bad["rules"][-3]["expr"] = {"op": "mul", "args": [{"fact": "annual_income"}, 2]}
    with pytest.raises(ValueError, match="true/false"):
        PolicySpec.model_validate(bad)


def test_restatement_check_flags_a_rule_that_changed_meaning_and_survives_a_failed_call(tmp_path):
    spec = PolicySpec.model_validate(V3)
    ok = FakeClient({r.id: {"same": True} for r in spec.rules})
    assert all(r.review_note is None for r in P.verify_restatements(copy.deepcopy(spec), P.Ledger(), ok).rules)
    flag = FakeClient({"EL-90": {"same": False, "why": "uses the applicant's own age"}})
    out = P.verify_restatements(copy.deepcopy(spec), P.Ledger(), flag)
    assert [r.id for r in out.rules if r.review_note] == ["EL-90"]
    assert all(r.review_note is None for r in P.verify_restatements(copy.deepcopy(spec), P.Ledger(), FakeClient()).rules)


def test_every_golden_rule_prints_back_in_english():
    spec = PolicySpec.model_validate(GOLD)
    assert all(X.render(r.expr) for r in spec.rules)
    assert X.render(spec.rules[0].expr).startswith("age on")


def test_a_window_other_than_the_required_months():
    """"Average net pay over the 6-month look-back": the window is a number in the rule, not a code path."""
    spec = copy.deepcopy(V3)
    spec["definitions"]["values"]["look_back"] = 6
    spec["rules"][-1]["expr"] = {"op": "gte", "args": [{"agg": "mean", "fact": "net_pay", "window": {"def": "look_back"}}, 1500]}
    spec["rules"][-1]["note"] = None
    spec = PolicySpec.model_validate(spec)
    s = _store()
    for i, m in enumerate(["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]):
        s.add("net_pay", 1000.0 if i < 3 else 2000.0, f"pay_{m}.pdf", 1, m)
    r = {x.rule_id: x for x in run(spec, s)}["EL-92"]
    assert r.result == "satisfied" and "/ 6 = 1500.00" in r.calculation       # (3 x 1000 + 3 x 2000) / 6
    s.facts = [f for f in s.facts if f.period != "2026-04"]
    assert {x.rule_id: x for x in run(spec, s)}["EL-92"].result == "needs_review"   # a month of the window is missing


def test_a_rule_flagged_by_the_restatement_check_waits_for_a_person():
    spec = PolicySpec.model_validate(V3)
    spec.rules[-3].review_note = "uses the applicant's own age"
    r = {x.rule_id: x for x in run(spec, _store())}["EL-90"]
    assert r.result == "needs_review" and "may not match the policy sentence" in r.reason
