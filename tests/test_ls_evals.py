"""LangSmith eval helpers, tested offline (no network, no model)."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from evals import langsmith_dataset as ds
from evals import langsmith_eval as ev
from tests.support.model import models
from precheck.agents.orchestrator import run_case
from precheck.core.policy_spec import PolicySpec

ROOT = Path.cwd()
KIT = ROOT / "starter_kit"
SPEC = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())
KEY3 = json.loads((KIT / "practice_answer_keys/PK-03.json").read_text())


class FakeClient:
    def __init__(self):
        self.datasets, self.examples, self.n = {}, {}, 0

    def has_dataset(self, *, dataset_name):
        return dataset_name in self.datasets

    def create_dataset(self, name, **kw):
        self.datasets[name] = kw
        self.examples[name] = []

    def list_examples(self, *, dataset_name):
        return list(self.examples[dataset_name])

    def create_examples(self, *, dataset_name, examples):
        for e in examples:
            self.n += 1
            self.examples[dataset_name].append(NS(id=self.n, inputs=e["inputs"], outputs=e["outputs"]))

    def update_example(self, example_id, *, outputs):
        next(x for xs in self.examples.values() for x in xs if x.id == example_id).outputs = outputs


# ---- dataset ---------------------------------------------------------------------------------------
def test_examples_hold_only_pack_names_and_keys():
    ex = ds.build_examples(KIT)
    assert [e["inputs"] for e in ex][:2] == [{"pack": "PK-01"}, {"pack": "PK-02"}] and len(ex) >= 7
    assert all(set(e["inputs"]) == {"pack"} and "documents" in e["outputs"] for e in ex)
    assert all(e["metadata"]["synthetic"] for e in ex)


def test_non_practice_pack_is_refused(tmp_path):
    (tmp_path / "practice_packs/PK-77").mkdir(parents=True)  # a pack with no answer key
    (tmp_path / "practice_answer_keys").mkdir()
    with pytest.raises(SystemExit, match="refusing"):
        ds.build_examples(tmp_path)


def test_sync_is_idempotent_and_updates_changed_keys():
    c, ex = FakeClient(), ds.build_examples(KIT)
    first = ds.sync(c, ex)
    assert first["dataset_created"] and first["examples_created"] == len(ex)
    again = ds.sync(c, ex)
    assert not again["dataset_created"] and again["examples_created"] == 0 and again["examples_unchanged"] == len(ex)
    ex2 = copy.deepcopy(ex)
    ex2[0]["outputs"]["policy_version"] = "changed"
    third = ds.sync(c, ex2)
    assert third["examples_updated"] == 1 and c.examples[ds.DATASET][0].outputs["policy_version"] == "changed"


# ---- feedback --------------------------------------------------------------------------------------
def by_key(rows):
    return {r["key"]: r for r in rows}


def test_a_perfect_case_scores_one_and_carries_cost():
    out = {**KEY3, "_cost": {"llm_calls": 3, "input_tokens": 10, "output_tokens": 4, "reused_readings": 1,
                             "tokens_saved_by_cache": 99}}
    f = by_key(ev.feedback(out, KEY3))
    assert f["accuracy"]["score"] == 1.0 and f["confident_wrong"]["score"] == 0 and f["source_traceability"]["score"] == 1.0
    assert all(f[f"acc_{s}"]["score"] == 1.0 for s in ev.SECTIONS)
    assert (f["llm_calls"]["score"], f["tokens_saved_by_cache"]["score"]) == (3, 99)


def test_a_wrong_definitive_answer_lowers_accuracy_and_counts_as_confident_wrong():
    bad = copy.deepcopy(KEY3)
    rule = next(r for r in bad["policy_results"] if r["result"] == "satisfied")
    rule["result"] = "not_satisfied"
    f = by_key(ev.feedback(bad, KEY3))
    assert f["accuracy"]["score"] < 1.0 and f["confident_wrong"]["score"] == 1
    assert rule["rule_id"] in f["accuracy"]["comment"]
    assert f["acc_policy_results"]["score"] < 1.0 and f["acc_documents"]["score"] == 1.0


def test_another_policy_reports_conclusions_not_accuracy():
    f = by_key(ev.feedback(KEY3, KEY3, with_accuracy=False))
    assert "accuracy" not in f and "rules_needs_review" in f and "llm_calls" in f


def test_evaluator_returns_langsmith_multi_result_shape():
    r = ev.evaluator(KEY3, KEY3)
    assert set(r) == {"results"} and all({"key", "score"} <= set(x) for x in r["results"])


# ---- target, end to end without a model --------------------------------------------------------------
def test_target_runs_a_pack_and_scores_against_its_key(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # isolates .cache
    af = {f["id"]: f["value"] for f in KEY3["application_form"]["fields"]}
    scan = lambda **kw: {"type": "photo_id", "person_name": af["AF-01"], "date_or_period": "2033-01-19",
                         "issuer": "National Identity Registry", "legible": "yes", "extra": {"date_of_birth": af["AF-02"]}}
    runner = lambda pack_dir, **kw: run_case(pack_dir, spec=SPEC, **models(scan), **kw)
    target = ev.make_target(KIT / "policy_v1.pdf", tmp_path / "out", KIT, runner=runner)
    out = target({"pack": "PK-03"})
    assert out["case_id"] == "PK-03" and set(out["_cost"]) >= {"llm_calls", "input_tokens", "reused_readings"}
    f = by_key(ev.feedback(out, KEY3))
    assert f["confident_wrong"]["score"] == 0 and f["accuracy"]["score"] > 0.95


@pytest.mark.parametrize("bad", ["../etc", "PK-1", "customer-9", ""])
def test_target_refuses_anything_but_practice_packs(bad, tmp_path):
    target = ev.make_target(KIT / "policy_v1.pdf", tmp_path, KIT, runner=lambda *a, **k: None)
    with pytest.raises(ValueError, match="practice pack"):
        target({"pack": bad})
