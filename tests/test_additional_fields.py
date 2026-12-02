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


def test_standard_content_is_not_offered_as_new_but_extras_are():
    from precheck.agents.extraction import _standard
    for t, l in [("payslip", "Net pay"), ("payslip", "Employee number"), ("bank_statement", "Closing balance"),
                 ("bank_statement", "SALARY COPPERLEAF RETAIL LTD"), ("photo_id", "Date of expiry"), ("application_form", "Loan amount")]:
        assert _standard(t, l), (t, l)
    for t, l in [("payslip", "Overtime pay"), ("payslip", "Tax code"), ("bank_statement", "Average daily balance"),
                 ("bank_statement", "Overdraft limit"), ("application_form", "Number of dependants")]:
        assert not _standard(t, l), (t, l)


def test_a_template_read_application_form_is_still_read_for_new_values(client, monkeypatch):
    """The form is understood without a model; with discovery on it still gets one reading, so extra form lines are found."""
    monkeypatch.setenv("PRECHECK_DISCOVER_FIELDS", "on")
    from precheck.api import app as appmod
    seen = []

    def llm(**kw):
        if kw.get("agent") == "extraction" and '"file_type": "application_form"' in kw.get("user", ""):
            seen.append(1)
            return {"other_fields": [{"label": "Number of dependants", "value": "2", "page": 1}]}
        return {}

    appmod.app.state.runner = lambda pack, *, case_id, spec, out: orchestrator.run_case(
        pack, None, case_id=case_id, spec=spec, out=out, vision=scan, llm=llm)
    cid = new_case(client)
    wait(client, cid)
    p = client.get(f"/api/cases/{cid}/additional-fields").json()["proposed"]
    assert seen and [(x["doc_type"], x["label"]) for x in p] == [("application_form", "Number of dependants")]


def test_label_value_lines_are_read_off_the_page_without_a_model():
    from types import SimpleNamespace as NS

    from precheck.agents.extraction import FactStore, _colon_pairs, _propose
    doc = NS(pages=[NS(number=1, text="Pay period\n01 Jul\nTax code: 1257L\nNet pay transferred to bank account ending 6619.\nNet pay: $2,240.00"),
                    NS(number=2, text="Referral code: HLF-REF-0098\nPage: 2 of 2")])
    assert [(p["label"], p["value"], p["page"]) for p in _colon_pairs(doc)] == [
        ("Tax code", "1257L", 1), ("Net pay", "$2,240.00", 1), ("Referral code", "HLF-REF-0098", 2), ("Page", "2 of 2", 2)]
    store = FactStore()
    _propose(store, {"other_fields": [{"label": "Tax code", "value": "1257L", "page": 2}]}, NS(type="payslip", file="p.pdf"), doc, set())
    assert [(x["label"], x["page"]) for x in store.proposed] == [("Tax code", 1), ("Referral code", 2)]  # page = where it is printed; Net pay, Page filtered
