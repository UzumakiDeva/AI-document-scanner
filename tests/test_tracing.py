"""Tracing is optional and must never leak applicant data."""
import json

from precheck.core import tracing
from precheck.core.llm import Ledger, complete_json
from precheck.core.models import Summary


class Case:
    policy_version = "v1"
    summary = Summary(documents=3, not_relevant=0, form_complete=True, required_documents_not_met=1,
                      rules_not_satisfied=0, rules_needs_review=2)


def test_llm_inputs_are_allow_listed():
    secret = "Jane Q Applicant, born 1990-01-02, 12 High Street"
    out = tracing.mask_llm_inputs({"agent": "doc_review", "model": "m", "system": "s" * 10, "user": secret,
                                   "image_paths": ["/x/jane.png"], "ledger": object()})
    blob = json.dumps(out)
    assert "Jane" not in blob and "1990" not in blob and "High Street" not in blob and "jane.png" not in blob
    assert out["agent"] == "doc_review" and out["user_chars"] == len(secret) and out["images"] == 1


def test_llm_outputs_keep_only_keys():
    out = tracing.mask_llm_outputs({"person_name": "Jane", "type": "payslip"})
    assert out == {"_masked": True, "keys": ["person_name", "type"], "empty": False}
    assert "Jane" not in json.dumps(out)
    assert tracing.mask_llm_outputs({}) == {"_masked": True, "keys": [], "empty": True}


def test_case_masks_carry_counts_only():
    i = tracing.mask_case_inputs({"case_id": "c-1", "pack_dir": "/p/jane", "spec": object(), "max_calls": 5})
    assert i == {"_masked": True, "case_id": "c-1", "max_calls": 5, "policy_given_as": "spec"}
    o = tracing.mask_case_outputs({"output": Case()})
    assert o["summary"]["rules_needs_review"] == 2 and o["policy_version"] == "v1"


def test_helpers_are_noops_outside_a_trace():
    tracing.record_usage("a", "m", 1, 2)
    tracing.add_metadata(case_id="c-1", none=None)


def test_decorated_llm_call_still_works_and_counts_tokens():
    class U: input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens = 7, 3, 0, 0

    class Msg:
        usage = U()
        content = [type("B", (), {"type": "text", "text": '{"ok": true}'})()]

    class Client:
        class messages:
            @staticmethod
            def create(**kw):
                return Msg()

    led = Ledger()
    r = complete_json(agent="t", model="m", system="s", user="u", ledger=led, client=Client())
    assert r == {"ok": True} and led.input_tokens == 7 and led.output_tokens == 3


def test_hide_is_default_deny():
    ok = tracing.mask_llm_inputs({"agent": "a", "model": "m", "user": "Jane"})
    assert tracing._hide(ok) == ok
    assert tracing._hide({"docs": ["Jane Q Applicant"], "spec": 1}) == {"redacted": True}  # e.g. LangGraph node state
    assert tracing._hide("Jane") == {"redacted": True}


def test_stage_span_and_untraced_are_noops_when_tracing_is_off(monkeypatch):
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    with tracing.untraced():
        with tracing.stage_span("ingest", None):
            ran = True
    assert ran and tracing.current_run() is None


def test_stage_metrics_carry_counts_and_verdicts_but_no_applicant_data():
    from precheck.core import stage_outputs as so
    secret = "Jane Q Applicant"
    docs = {"documents": [{"file": f"{secret}.pdf", "type": "payslip", "method": "text", "relevant": "yes",
                           "issuer": "Acme Ltd", "date_or_period": "2026-07", "duplicate_of": None}]}
    rules = {"rules": [{"rule_id": "EL-01", "result": "needs_review", "reason": f"{secret} born 1990", "calculation": "x", "values": []},
                       {"rule_id": "EL-02", "result": "satisfied", "reason": None, "calculation": None, "values": []}]}
    form = {"form_complete": True, "fields": [{"id": "AF-01", "status": "present", "value": secret}],
            "required_documents": [{"id": "RD-01", "status": "missing", "satisfied_by": [f"{secret}.pdf"], "reason": secret}]}
    out = [tracing.stage_metrics("doc_review", docs), tracing.stage_metrics("rules", rules),
           tracing.stage_metrics("form", form), tracing.stage_metrics("extraction", {"fact_count": 3, "form_fields": [1], "read_by_model": ["a.pdf"]})]
    blob = json.dumps(out)
    assert "Jane" not in blob and "Acme" not in blob and "2026-07" not in blob and "1990" not in blob and ".pdf" not in blob
    assert out[0]["by_type"] == {"payslip": 1} and out[1]["needs_review"] == ["EL-01"] and out[1]["by_result"] == {"needs_review": 1, "satisfied": 1}
    assert out[2]["required_documents"] == {"missing": 1} and out[3]["files_read_by_model"] == 1
    assert tracing.stage_metrics("report", {"file": "report.html"}) == {}


def test_full_mode_sends_everything_and_is_off_by_default(monkeypatch):
    secret = "Jane Q Applicant"
    inp = {"agent": "a", "model": "m", "system": "sys", "user": f"name {secret}", "image_paths": ["/x/j.png"], "ledger": object()}
    monkeypatch.delenv("PRECHECK_TRACE_FULL", raising=False)
    assert secret not in json.dumps(tracing.mask_llm_inputs(inp)) and tracing.stage_payload({"a": 1}, {"b": 2}) == {}
    assert tracing._hide({"docs": secret}) == {"redacted": True}
    monkeypatch.setenv("PRECHECK_TRACE_FULL", "true")
    full = tracing.mask_llm_inputs(inp)
    assert full["user"] == f"name {secret}" and full["image_paths"] == ["/x/j.png"] and "ledger" not in full
    assert tracing.mask_llm_outputs({"person_name": secret})["output"] == {"person_name": secret}
    assert tracing._hide({"docs": secret}) == {"docs": secret}
    assert tracing.stage_payload({"x": Case()}, {"s": secret})["summary"] == {"s": secret}


def test_to_jsonable_handles_models_dataclasses_paths_and_long_text():
    from dataclasses import dataclass
    from pathlib import Path

    @dataclass
    class D:
        p: Path
        c: Summary

    out = tracing.to_jsonable({"d": D(Path("/a/b"), Case.summary), "t": "x" * (tracing.CAP + 5), "f": len})
    assert out["d"]["p"] == "/a/b" and out["d"]["c"]["documents"] == 3
    assert out["t"].endswith("[5 more characters]") and out["f"] == "<function len>"
    json.dumps(out)
