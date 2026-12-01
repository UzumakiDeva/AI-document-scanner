import json
from types import SimpleNamespace as NS

import pytest

from precheck.agents import policy as P
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec, ids_in_text

TEXT = P.policy_text("starter_kit/policy_v1.pdf")
GOLD = json.loads(P.GOLDEN.read_text())


class FakeClient:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0
        self.messages = NS(create=self._create)

    def _create(self, **kw):
        self.calls += 1
        r = self.replies.pop(0)
        return NS(content=[NS(type="text", text=json.dumps(r))],
                  usage=NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0))


def test_golden_matches_policy_ids_exactly():
    spec = PolicySpec.model_validate(GOLD)
    assert spec.ids() == ids_in_text(TEXT)
    assert len(spec.rules) == 10 and len(spec.form_fields) == 10 and len(spec.required_documents) == 6


def test_compile_caches_by_hash_one_call(tmp_path):
    c, led = FakeClient(GOLD), Ledger()
    s1 = P.compile_policy(TEXT, client=c, ledger=led, cache_dir=tmp_path)
    s2 = P.compile_policy(TEXT + "  \n", client=c, ledger=led, cache_dir=tmp_path)  # whitespace-insensitive
    assert s1 == s2 and c.calls == 1 and led.calls == 1


def test_dropped_rule_is_rejected_then_repaired(tmp_path):
    bad = json.loads(json.dumps(GOLD)); bad["rules"] = bad["rules"][1:]
    c = FakeClient(bad, GOLD)
    assert P.compile_policy(TEXT, client=c, cache_dir=tmp_path).ids() == ids_in_text(TEXT)
    assert c.calls == 2


def test_persistent_garbage_fails_loudly(tmp_path):
    bad = json.loads(json.dumps(GOLD)); bad["rules"][0]["facts"] = ["nope"]
    with pytest.raises(P.PolicyCompileError):
        P.compile_policy(TEXT, client=FakeClient(bad, bad), cache_dir=tmp_path)


def test_non_policy_rejected_without_llm_call(tmp_path):
    c = FakeClient()
    with pytest.raises(P.PolicyCompileError):
        P.compile_policy("hello world", client=c, cache_dir=tmp_path)
    assert c.calls == 0


def test_needed_facts_limit_extraction():
    assert "submission_date" in PolicySpec.model_validate(GOLD).fact_ids_needed()
