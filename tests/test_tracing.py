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
