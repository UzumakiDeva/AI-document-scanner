"""Document kinds the policy does not know: proposed from files the standard types did not place, required by the
underwriter per policy, checked for presence / owner / expiry / age; exported beside, never inside, the standard sections."""
import json
import os
from pathlib import Path

import pytest

from precheck.agents import doc_review
from precheck.agents.orchestrator import run_case
from precheck.core.policy_spec import ExtraDocument, PolicySpec
from tests.support import templates as T
from tests.support.model import model
from tests.test_api import client, new_case, wait  # noqa: F401 (fixtures)

ROOT = Path.cwd()
PACK = ROOT / "starter_kit/practice_packs/PK-02"
BASE = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())


def scan(**kw):
    return {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19",
            "issuer": "National Identity Registry", "legible": "yes", "extra": {"date_of_birth": "1990-01-01"}}


def llm_for(answer):
    """The stand-in model for the practice pack; the one file it cannot place (a gym letter) is read as `answer` says."""
    base, _ = model()

    def llm(**kw):
        if "You review one document" in kw.get("system", "") and T.tier0(kw["user"].split("DOCUMENT TEXT:\n", 1)[1]) is None:
            m = answer.get("match")
            return {"type": m or "other", "suggested_kind": answer.get("suggested_kind"),
                    "person_name": answer.get("person_name"), "date_or_period": answer.get("date_or_period", "2026-05-01"),
                    "issuer": answer.get("issuer", "Revenue Office"), "legible": answer.get("legible", "yes")}
        return base(**kw)
    return llm


@pytest.fixture(autouse=True)
def in_tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PRECHECK_DISCOVER_FIELDS", "on")


N = 0


def go(spec, answer):
    global N
    N += 1
    d = Path(f"run{N}")  # a fresh cache: the same question would otherwise get the first answer back
    d.mkdir()
    os.chdir(d)
    run_case(PACK, spec=spec, case_id="d1", vision=model(scan)[1], llm=llm_for(answer))
    out = Path("out/cases/d1")
    r = json.loads((out / "results.json").read_text())
    return r, out


def test_a_file_the_standard_types_missed_is_offered_as_a_kind():
    r, out = go(BASE.model_copy(update={"discover_fields": True}), {"match": None, "suggested_kind": "Tax return"})
    rows = json.loads((out / "proposed_documents.json").read_text())
    assert [(x["key"], x["kind"], x["file"]) for x in rows] == [("doc|tax return", "Tax return", "document_0611.pdf")]
    assert "additional_documents" not in r  # nothing required: the export is as it always was


def test_a_protected_kind_is_never_offered():
    _, out = go(BASE.model_copy(update={"discover_fields": True}), {"match": None, "suggested_kind": "Religion statement"})
    assert json.loads((out / "proposed_documents.json").read_text()) == []


def test_required_kind_is_matched_and_reported_without_changing_any_verdict():
    base, _ = go(BASE, {})
    spec = BASE.model_copy(update={"extra_documents": [ExtraDocument(id="XD-01", name="Tax return", owner="any")]})
    r, _ = go(spec, {"match": "XD-01", "person_name": "Anyone", "date_or_period": "2026-05-01", "issuer": "Revenue Office",
                     "legible": "yes"})
    assert r["additional_documents"] == [{"id": "XD-01", "name": "Tax return", "status": "present",
                                          "satisfied_by": ["document_0611.pdf"], "reason": None}]
    d = next(x for x in r["documents"] if x["file"] == "document_0611.pdf")
    assert d["type"] == "other" and d["relevant"] == "yes" and d["issuer"] == "Revenue Office"  # schema-valid type
    assert r["policy_results"] == base["policy_results"] and r["required_documents"] == base["required_documents"]
    assert "Additional documents" in Path("out/cases/d1/report.html").read_text()


def test_missing_expired_and_someone_elses_documents_are_flagged():
    def status(doc, answer):
        r, _ = go(BASE.model_copy(update={"extra_documents": [doc]}), answer)
        return r["additional_documents"][0]

    d = ExtraDocument(id="XD-01", name="Tax return", owner="any")
    assert status(d, {"match": None})["status"] == "missing"
    old = {"match": "XD-01", "person_name": "A B", "date_or_period": "2020-01-01", "legible": "yes"}
    assert status(d.model_copy(update={"not_expired": True}), old)["status"] == "out_of_date"
    assert status(d.model_copy(update={"max_age_months": 12}), old)["status"] == "out_of_date"
    other = {"match": "XD-01", "person_name": "Someone Else", "date_or_period": "2026-05-01", "legible": "yes"}
    mine = d.model_copy(update={"owner": "applicant"})
    assert status(mine, other)["status"] == "missing"  # belongs to another person: not usable


def test_api_requires_a_kind_for_every_case_of_the_policy(client):
    cid = new_case(client)
    wait(client, cid)
    r = client.post(f"/api/cases/{cid}/additional-documents", json={"name": "Tax  return", "owner": "any", "max_age_months": 12})
    assert r.status_code == 200 and r.json()["id"] == "XD-01"
    assert client.post(f"/api/cases/{cid}/additional-documents", json={"name": "tax return"}).json()["id"] == "XD-01"
    assert client.get(f"/api/cases/{cid}/additional-documents").json()["approved"][0]["max_age_months"] == 12
    for bad in ({"name": ""}, {"name": "Religion"}, {"name": "X", "owner": "bank"}, {"name": "X", "max_age_months": 0}):
        assert client.post(f"/api/cases/{cid}/additional-documents", json=bad).status_code == 400
    client.post(f"/api/cases/{cid}/rerun")
    res = wait(client, cid) and client.get(f"/api/cases/{cid}/results").json()
    assert res["additional_documents"][0]["status"] == "missing"
