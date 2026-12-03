import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from precheck.agents.orchestrator import CaseFailed, read_status, run_case
from precheck.core.policy_spec import PolicySpec
from tests.support.model import model

ROOT = Path.cwd()
PACK = ROOT / "starter_kit/practice_packs"
KEY = ROOT / "starter_kit/practice_answer_keys"
POLICY = ROOT / "starter_kit/policy_v1.pdf"
SPEC = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())


def scan(**kw):
    return {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19",
            "issuer": "National Identity Registry", "legible": "yes", "extra": {"date_of_birth": "1990-01-01"}}


def boom(**kw):
    raise RuntimeError("not logged in")


@pytest.fixture(autouse=True)
def in_tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # isolates .cache and out/
    return tmp_path


def test_happy_path_writes_valid_results_and_status(in_tmp):
    af = {f["id"]: f["value"] for f in json.load(open(KEY / "PK-03.json"))["application_form"]["fields"]}
    id_scan = lambda **kw: {**scan(), "person_name": af["AF-01"], "extra": {"date_of_birth": af["AF-02"]}}
    llm, vision = model(id_scan)
    case = run_case(PACK / "PK-03", spec=SPEC, case_id="t1", vision=vision, llm=llm)
    st = read_status("t1")
    assert st["state"] == "completed" and st["error"] is None and "export" in st["stages_done"] + [st["stage"]]
    key = json.load(open(KEY / "PK-03.json"))["summary"]
    assert json.loads(case.summary.model_dump_json()) == key
    assert json.load(open("out/cases/t1/results.json"))["case_id"] == "t1"


def test_policy_that_cannot_be_compiled_fails_the_case():
    junk = NS(messages=NS(create=lambda **kw: NS(content=[NS(type="text", text="{}")],
                                                 usage=NS(input_tokens=1, output_tokens=1, cache_read_input_tokens=0))))
    with pytest.raises(CaseFailed, match="policy could not be read"):
        run_case(PACK / "PK-03", POLICY, case_id="t2", vision=scan, policy_client=junk)
    st = read_status("t2")
    assert st["state"] == "failed" and "policy" in st["error"].lower() and st["finished"]


def test_model_unreachable_fails_loudly_not_silently_empty():
    with pytest.raises(CaseFailed, match="could not be reached"):
        run_case(PACK / "PK-03", spec=SPEC, case_id="t3", vision=boom, llm=boom)
    assert read_status("t3")["state"] == "failed"


def test_budget_exhaustion_degrades_to_review_not_overspend():
    calls = []

    def llm(**kw):
        calls.append(1)
        return {"type": "other", "person_name": "Margaret Ellison", "date_or_period": "2026-09-21",
                "issuer": "Pulse Fitness Club", "legible": "yes", "extra": {}}

    case = run_case(PACK / "PK-02", spec=SPEC, case_id="t4", llm=llm, vision=scan, max_calls=1)
    st = read_status("t4")
    # the one cheap text call was made; the two scans could not be read and are left undetermined
    assert st["state"] == "completed" and any("budget" in w.lower() for w in st["warnings"])
    assert case.summary.documents == 11
    rd = {r.id: r for r in case.required_documents}
    assert rd["RD-02"].status != "present"


def test_empty_pack_fails(tmp_path):
    (tmp_path / "empty").mkdir()
    with pytest.raises(CaseFailed, match="no PDF"):
        run_case(tmp_path / "empty", spec=SPEC, case_id="t5")
    assert read_status("t5")["state"] == "failed"


def test_stage_outputs_saved_for_every_stage(in_tmp):
    run_case(PACK / "PK-03", spec=SPEC, case_id="t2", vision=scan, llm=boom)
    d = json.load(open("out/cases/t2/stages.json"))["stages"]
    assert [s["stage"] for s in d] == ["ingest", "policy", "doc_review", "extraction", "form", "rules", "export", "report"]
    by = {s["stage"]: s for s in d}
    assert by["policy"]["summary"]["how"] == "saved policy" and by["rules"]["summary"]["rules"]
    assert all({"seconds", "model_calls", "tokens_in", "tokens_out", "warnings"} <= set(s) for s in d)
    assert "raw" not in json.dumps(d).lower()  # summaries hold values and sources, never raw model text


def test_failed_run_keeps_finished_stages_and_marks_the_failed_one(in_tmp):
    with pytest.raises(CaseFailed):
        run_case(PACK / "PK-03", spec=SPEC, case_id="t3", vision=boom, llm=boom)
    d = json.load(open("out/cases/t3/stages.json"))["stages"]
    assert [s["status"] for s in d][:2] == ["done", "done"] and d[-1]["status"] == "failed" and d[-1]["error"]
