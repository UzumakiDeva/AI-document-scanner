"""New labelled values on any document: proposed by the run, approved once per policy, collected and shown,
typed in by the underwriter; never read by a rule."""
import json
import os

import pytest

from precheck.agents import orchestrator
from tests.test_api import client, files, new_case, scan, wait  # noqa: F401 (fixtures)


def reader(**kw):
    if kw.get("agent") != "extraction" or '"file_type": "payslip"' not in kw.get("user", ""):
        return {}  # only payslips carry the new label in this test
    return {"facts": {"XF-01": {"value": "400", "page": 1}},
            "other_fields": [{"label": "Overtime pay", "value": "400", "page": 1},
                             {"label": "Gender", "value": "x", "page": 1}]}  # never offered


@pytest.fixture
def discovering(client, monkeypatch):
    monkeypatch.setenv("PRECHECK_DISCOVER_FIELDS", "on")
    from precheck.api import app as appmod
    appmod.app.state.runner = lambda pack, *, case_id, spec, out: orchestrator.run_case(
        pack, None, case_id=case_id, spec=spec, out=out, vision=scan, llm=reader)
    return client


def results(c, cid):
    return c.get(f"/api/cases/{cid}/results").json()


def test_a_run_proposes_new_values_and_the_results_file_is_unchanged(discovering):
    c = discovering
    cid = new_case(c)
    assert wait(c, cid)["state"] == "completed"
    p = c.get(f"/api/cases/{cid}/additional-fields").json()
    assert [(x["doc_type"], x["label"]) for x in p["proposed"]] == [("payslip", "Overtime pay")]
    assert p["approved"] == [] and "additional_fields" not in results(c, cid)  # nothing asked for: nothing exported
    assert not any(x["label"] == "Gender" for x in p["proposed"])


def test_approved_field_is_collected_on_the_next_run_with_its_source(discovering):
    c = discovering
    cid = new_case(c)
    wait(c, cid)
    key = c.get(f"/api/cases/{cid}/additional-fields").json()["proposed"][0]["key"]
    before = results(c, cid)["policy_results"]
    f = c.post(f"/api/cases/{cid}/additional-fields", json={"label": "Overtime pay", "doc_type": "payslip"}).json()
    assert f["id"] == "XF-01"
    assert c.post(f"/api/cases/{cid}/additional-fields", json={"label": "overtime  PAY", "doc_type": "payslip"}).json()["id"] == "XF-01"
    p = c.get(f"/api/cases/{cid}/additional-fields").json()
    assert p["proposed"] == [] and key not in json.dumps(p["proposed"])

    assert c.put(f"/api/cases/{cid}/additional-fields/XF-01/value", json={"value": "typed 450"}).status_code == 200
    c.post(f"/api/cases/{cid}/rerun")
    assert wait(c, cid)["state"] == "completed"
    r = results(c, cid)
    rows = r["additional_fields"]
    found = [x for x in rows if not x["entered_by_reviewer"]]
    assert found and all(x["id"] == "XF-01" and x["value"] == "400" and x["source"]["page"] == 1 for x in found)
    assert [x["value"] for x in rows if x["entered_by_reviewer"]] == ["typed 450"]
    assert r["policy_results"] == before  # a collected value never changes a verdict
    assert "Additional fields" in c.get(f"/api/cases/{cid}/report").text


def test_ignored_and_protected_fields_are_not_offered(discovering):
    c = discovering
    cid = new_case(c)
    wait(c, cid)
    key = c.get(f"/api/cases/{cid}/additional-fields").json()["proposed"][0]["key"]
    assert c.post(f"/api/cases/{cid}/additional-fields/ignore", json={"key": key}).status_code == 200
    assert c.get(f"/api/cases/{cid}/additional-fields").json()["proposed"] == []
    assert c.post(f"/api/cases/{cid}/additional-fields", json={"label": "Religion", "doc_type": "payslip"}).status_code == 400
    assert c.post(f"/api/cases/{cid}/additional-fields", json={"label": "X", "doc_type": "nope"}).status_code == 400
    assert c.put(f"/api/cases/{cid}/additional-fields/XF-09/value", json={"value": "1"}).status_code == 404


def test_without_discovery_template_documents_need_no_model_call(client):
    assert os.environ["PRECHECK_DISCOVER_FIELDS"] == "off"
    cid = new_case(client)
    wait(client, cid)
    assert client.get(f"/api/cases/{cid}/additional-fields").json()["proposed"] == []
