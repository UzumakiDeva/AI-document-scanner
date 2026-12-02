"""New labelled values on any document: proposed by the run, approved once per policy, collected and shown,
typed in by the underwriter; never read by a rule."""
import json
import os
from pathlib import Path

import pytest

from precheck.agents import orchestrator
from tests.test_api import client, files, new_case, scan, wait  # noqa: F401 (fixtures)

ROOT = Path.cwd()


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


def printed_pack(extra_by_file: dict) -> list:
    """PK-03 with 'Label: value' lines really printed on the given pages (as in a real document)."""
    import pymupdf
    out = []
    for p in sorted((ROOT / "starter_kit/practice_packs/PK-03").glob("*.pdf")):
        doc = pymupdf.open(p)
        for pg, rows in extra_by_file.get(p.name, {}).items():
            for i, row in enumerate(rows):
                doc[pg].insert_text((57, 540 + 18 * i), row, fontsize=10.5, fontname="helv")
        out.append(("files", (p.name, doc.tobytes(), "application/pdf")))
    return out


PAYSLIPS = {n: {0: ["Overtime pay: $400.00", "Gender: Female"]} for n in ("payslip_jul.pdf", "upload_0417.pdf", "payslip_sep.pdf")}


def new_printed_case(c, extra=None):
    r = c.post("/api/cases", data={"name": "t", "policy_id": c.policy_id}, files=printed_pack(extra or PAYSLIPS))
    assert r.status_code == 200, r.text
    return r.json()["id"]


def results(c, cid):
    return c.get(f"/api/cases/{cid}/results").json()


def test_a_run_proposes_new_values_and_the_results_file_is_unchanged(discovering):
    c = discovering
    cid = new_printed_case(c)
    assert wait(c, cid)["state"] == "completed"
    p = c.get(f"/api/cases/{cid}/additional-fields").json()
    assert [(x["doc_type"], x["label"]) for x in p["proposed"]] == [("payslip", "Overtime pay")]
    assert p["approved"] == [] and "additional_fields" not in results(c, cid)  # nothing asked for: nothing exported
    assert not any(x["label"] == "Gender" for x in p["proposed"])


def test_approved_field_is_collected_on_the_next_run_with_its_source(discovering):
    c = discovering
    cid = new_printed_case(c)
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
    cid = new_printed_case(c)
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
    cid = new_printed_case(client, {"application_form.pdf": {0: ["Number of dependants: 2"]}})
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


def _doc(pages):
    from types import SimpleNamespace as NS
    return NS(pages=[NS(number=i + 1, text=t) for i, t in enumerate(pages)])


STATEMENT = ("Larkfield Bank\nCurrent account statement\nOwen Hartley\nDate\nDescription\nPaid out\nPaid in\nBalance\n"
             "01 Aug 2026\nOPENING BALANCE\n2,619.04\n01 Aug 2026\nSTANDING ORDER RENT - ELMWOOD LETTINGS\n720.00\n1,899.04\n"
             "03 Aug 2026\nCARD PAYMENT GREENLEAF GROCERS\n24.01\n1,875.03\n06 Aug 2026\nDIRECT DEBIT CLEARWAVE ENERGY\n72.35\n1,802.68\n"
             "28 Aug 2026\nSALARY COPPERLEAF RETAIL LTD\n2,240.00\n4,042.68\nOverdraft limit: $500.00\nPage 1 of 1")


def test_statement_descriptions_are_never_offered_as_fields():
    """The model lists transaction rows as 'fields' (often with the date appended); none may reach the underwriter."""
    from types import SimpleNamespace as NS

    from precheck.agents.extraction import FactStore, _propose
    doc = _doc([STATEMENT])
    model = [{"label": "CARD PAYMENT GREENLEAF GROCERS (03 Aug 2026)", "value": 24.01, "page": 1},
             {"label": "Card Payment Greenleaf Grocers", "value": "24.01", "page": 1},
             {"label": "Standing order rent - Elmwood Lettings", "value": 720.0, "page": 1},
             {"label": "Direct debit Clearwave energy", "value": 72.35, "page": 1},
             {"label": "Salary Copperleaf Retail Ltd", "value": 2240.0, "page": 1},
             {"label": "Description", "value": "x", "page": 1}, {"label": "Overdraft limit", "value": 500, "page": 1}]
    store = FactStore()
    _propose(store, {"other_fields": model}, NS(type="bank_statement", file="s.pdf"), doc, set())
    assert [x["label"] for x in store.proposed] == ["Overdraft limit"]  # the one genuine extra line


def test_a_label_the_model_reworded_or_that_is_not_printed_as_a_label_is_not_offered():
    from types import SimpleNamespace as NS

    from precheck.agents.extraction import FactStore, _propose
    doc = _doc(["Pay period\n01 Jul 2026\nTax code: 1257L\nYour overtime for the month was 400 and is paid separately.\nCost centre\nCR-STORES-04"])
    model = [{"label": "Overtime", "value": 400, "page": 1},                  # only inside a sentence
             {"label": "Monthly overtime amount", "value": 400, "page": 1},   # reworded: not printed
             {"label": "Tax code", "value": "1257L", "page": 1},              # same-line label
             {"label": "Cost centre", "value": "CR-STORES-04", "page": 1},    # label above value
             {"label": "Tax 2026", "value": "x", "page": 1},                  # digit in a label
             {"label": "Cost centre", "value": "WRONG", "page": 1}]           # value not the printed one
    store = FactStore()
    _propose(store, {"other_fields": model}, NS(type="payslip", file="p.pdf"), doc, set())
    assert sorted(x["label"] for x in store.proposed) == ["Cost centre", "Tax code"]


def test_whole_numbers_are_shown_without_a_trailing_zero():
    from types import SimpleNamespace as NS

    from precheck.agents.extraction import _coerce
    f = NS(type="string")
    assert [_coerce(f, v) for v in (400.0, 250, "1257L", 12.5, None)] == ["400", "250", "1257L", "12.5", None]
