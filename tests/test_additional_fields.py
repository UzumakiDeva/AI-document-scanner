"""New values on any document: offered only when they answer a fact the policy's rules use, approved once per policy,
then read as one more source of that fact. Anything no rule could use is never shown."""
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from precheck.agents import orchestrator
from precheck.agents.extraction import FactStore, _careful, _fits, _propose, _standard, _table_rows
from precheck.core.policy_spec import PolicySpec
from tests.support.model import model
from tests.test_api import client, new_case, scan, wait  # noqa: F401 (fixtures)

ROOT = Path.cwd()
SPEC = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())

# what the model says about a payslip that prints three extra lines
PAYSLIP_EXTRAS = [
    {"label": "Date joined", "value": "12 Apr 2021", "page": 1, "fact": "employment_start_date"},   # answers EL-04's fact
    {"label": "Overtime pay", "value": "400", "page": 1, "fact": None},                              # no rule could use it
    {"label": "Gender", "value": "Female", "page": 1, "fact": "employment_type"},                    # protected: never
]


_base, _ = model()


def reader(**kw):
    out = _base(**kw)   # the stand-in model reads everything the policy asks for
    if kw.get("agent") != "extraction":
        return out
    user = kw.get("user", "")
    out["other_fields"] = []
    if '"file_type": "payslip"' in user:
        out["other_fields"] = PAYSLIP_EXTRAS
        if '"employment_start_date"' in user.split("facts_wanted")[1].split("list_other_fields")[0]:  # asked for it: answer
            out["facts"]["employment_start_date"] = {"value": "2021-04-12", "page": 1}
    return out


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


PAYSLIPS = {n: {0: ["Date joined: 12 Apr 2021", "Overtime pay: $400.00", "Gender: Female"]}
            for n in ("payslip_jul.pdf", "upload_0417.pdf", "payslip_sep.pdf")}


def new_printed_case(c, extra=None):
    r = c.post("/api/cases", data={"name": "t", "policy_id": c.policy_id}, files=printed_pack(extra or PAYSLIPS))
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.fixture
def discovering(client, monkeypatch):
    monkeypatch.setenv("PRECHECK_DISCOVER_FIELDS", "on")
    from precheck.api import app as appmod
    appmod.app.state.runner = lambda pack, *, case_id, spec, out: orchestrator.run_case(
        pack, None, case_id=case_id, spec=spec, out=out, vision=model(scan)[1], llm=reader)
    return client


def results(c, cid):
    return c.get(f"/api/cases/{cid}/results").json()


def rule(r, rid):
    return next(p for p in r["policy_results"] if p["rule_id"] == rid)


# ------------------------------------------------------------------------------------------------ end to end
def test_only_a_value_that_answers_a_rule_fact_is_offered(discovering):
    c = discovering
    cid = new_printed_case(c)
    assert wait(c, cid)["state"] == "completed"
    p = c.get(f"/api/cases/{cid}/additional-fields").json()
    assert [(x["doc_type"], x["label"], x["fact"], x["rules"]) for x in p["proposed"]] == [
        ("payslip", "Date joined", "employment_start_date", ["EL-04"])]  # Overtime pay (no rule) and Gender never appear
    assert "Overtime" not in json.dumps(p) and "Gender" not in json.dumps(p)
    assert "additional_fields" not in results(c, cid)


def test_an_approved_value_becomes_another_source_the_rule_reads(discovering):
    c = discovering
    cid = new_printed_case(c)
    wait(c, cid)
    before = rule(results(c, cid), "EL-04")
    assert not any("payslip" in v["source"]["file"] for v in before["values"])
    f = c.post(f"/api/cases/{cid}/additional-fields",
               json={"label": "Date joined", "doc_type": "payslip", "fact_id": "employment_start_date"}).json()
    assert f["id"] == "XF-01" and f["fact_id"] == "employment_start_date"
    assert c.get(f"/api/cases/{cid}/additional-fields").json()["proposed"] == []
    c.post(f"/api/cases/{cid}/rerun")
    assert wait(c, cid)["state"] == "completed"
    r = results(c, cid)
    after = rule(r, "EL-04")
    assert any(v["name"] == "employment_start_date" and v["source"]["file"].startswith(("payslip", "upload")) for v in after["values"])
    assert "additional_fields" not in r  # it feeds a rule, so it shows in the rule's values, not in a side list
    assert c.get(f"/api/cases/{cid}/additional-fields").json()["approved"][0]["rules"] == ["EL-04"]


def test_ignored_unknown_and_protected_are_refused(discovering):
    c = discovering
    cid = new_printed_case(c)
    wait(c, cid)
    key = c.get(f"/api/cases/{cid}/additional-fields").json()["proposed"][0]["key"]
    assert c.post(f"/api/cases/{cid}/additional-fields/ignore", json={"key": key}).status_code == 200
    assert c.get(f"/api/cases/{cid}/additional-fields").json()["proposed"] == []
    post = lambda body: c.post(f"/api/cases/{cid}/additional-fields", json=body).status_code
    assert post({"label": "Religion", "doc_type": "payslip", "fact_id": "employment_type"}) == 400   # protected
    assert post({"label": "Tax code", "doc_type": "payslip", "fact_id": "no_such_fact"}) == 400      # answers no rule fact
    assert post({"label": "X", "doc_type": "nope"}) == 400
    assert c.put(f"/api/cases/{cid}/additional-fields/XF-09/value", json={"value": "1"}).status_code == 404


def test_without_discovery_nothing_is_read_or_offered(client):
    assert os.environ["PRECHECK_DISCOVER_FIELDS"] == "off"
    cid = new_case(client)
    wait(client, cid)
    assert client.get(f"/api/cases/{cid}/additional-fields").json()["proposed"] == []


# ------------------------------------------------------------------------------------------------ the filters
def _doc(pages):
    return NS(pages=[NS(number=i + 1, text=t) for i, t in enumerate(pages)])


FACTS = {f.id: f for f in SPEC.facts}
PAYSLIP_PAGE = ("Pay period\n01 Jul 2026\nDate joined: 12 Apr 2021\nOvertime pay: $400.00\nCost centre\nCR-STORES-04\n"
                "Your overtime for the month was 400 and is paid separately.")


def offered(items, doc_type="payslip", page=PAYSLIP_PAGE, cands=None, known=None):
    store = FactStore()
    _propose(store, {"other_fields": items}, NS(type=doc_type, file="f.pdf"), _doc([page]),
             known or set(), cands if cands is not None else {"employment_start_date": FACTS["employment_start_date"],
                                                              "employment_type": FACTS["employment_type"]})
    return store.proposed


def test_a_value_with_no_fact_or_an_unknown_fact_is_not_offered():
    items = [{"label": "Overtime pay", "value": 400, "fact": None}, {"label": "Cost centre", "value": "CR-STORES-04"},
             {"label": "Date joined", "value": "12 Apr 2021", "fact": "net_pay"}]  # net_pay is not a candidate here
    assert offered(items) == []


def test_the_value_must_look_like_the_fact_it_claims_to_answer():
    assert _fits(FACTS["employment_start_date"], "12 Apr 2021") and not _fits(FACTS["employment_start_date"], "Evenings")
    assert _fits(FACTS["net_pay"], "$2,240.00") and not _fits(FACTS["net_pay"], "n/a")
    assert offered([{"label": "Date joined", "value": "soon", "fact": "employment_start_date"}]) == []


def test_it_must_be_printed_as_a_label_and_may_not_be_protected():
    ok = {"label": "Date joined", "value": "12 Apr 2021", "fact": "employment_start_date"}
    assert [x["label"] for x in offered([ok])] == ["Date joined"]
    assert offered([{**ok, "label": "Joined the company"}]) == []                         # reworded: not printed
    assert offered([{**ok, "label": "Employment type", "value": "Permanent", "fact": "employment_type"}]) == []  # standard label, not printed
    assert offered([{"label": "Religion", "value": "x", "fact": "employment_type"}], page="Religion: x") == []


def test_a_fact_already_read_from_that_type_or_already_linked_is_not_a_candidate():
    items = [{"label": "Date joined", "value": "12 Apr 2021", "fact": "employment_start_date"}]
    assert offered(items, cands={}) == []                                  # no candidate facts for this document type
    assert offered(items, known={"payslip|date joined"}) == []              # approved or ignored before


def test_statement_descriptions_are_never_offered_as_fields():
    stmt = ("Larkfield Bank\nDate\nDescription\nPaid out\nPaid in\nBalance\n"
            "01 Aug 2026\nOPENING BALANCE\n2,619.04\n01 Aug 2026\nSTANDING ORDER RENT - ELMWOOD LETTINGS\n720.00\n1,899.04\n"
            "03 Aug 2026\nCARD PAYMENT GREENLEAF GROCERS\n24.01\n1,875.03\n06 Aug 2026\nDIRECT DEBIT CLEARWAVE ENERGY\n72.35\n1,802.68\n"
            "28 Aug 2026\nSALARY COPPERLEAF RETAIL LTD\n2,240.00\n4,042.68\nEmployer: Copperleaf Retail Ltd")
    rows = ["CARD PAYMENT GREENLEAF GROCERS (03 Aug 2026)", "Card Payment Greenleaf Grocers", "Salary Copperleaf Retail Ltd",
            "Standing order rent - Elmwood Lettings", "Description"]
    cands = {"employer_on_payslip": FACTS["employer_on_payslip"]}
    items = [{"label": r, "value": 24.01, "fact": "employer_on_payslip"} for r in rows]
    items.append({"label": "Employer", "value": "Copperleaf Retail Ltd", "fact": "employer_on_payslip"})
    got = offered(items, "bank_statement", stmt, cands)
    assert [x["label"] for x in got] == ["Employer"]  # the genuine label; every transaction row refused
    assert len(_table_rows(_doc([stmt]))) >= 3


def test_standard_content_and_whole_numbers():
    for t, l in [("payslip", "Net pay"), ("bank_statement", "SALARY COPPERLEAF RETAIL LTD"), ("photo_id", "Date of expiry")]:
        assert _standard(t, l), (t, l)
    for t, l in [("payslip", "Date joined"), ("bank_statement", "Average daily balance")]:
        assert not _standard(t, l), (t, l)
    from precheck.agents.extraction import _coerce
    f = NS(type="string")
    assert [_coerce(f, v) for v in (400.0, 250, "1257L", 12.5, None)] == ["400", "250", "1257L", "12.5", None]
    assert _careful(_doc([PAYSLIP_PAGE]), "payslip", "Date joined", "12 Apr 2021", set()) == 1


def test_a_date_or_number_written_differently_is_still_the_printed_value():
    from precheck.agents.extraction import _same_value
    assert _same_value("12 Apr 2021", "2021-04-12") and _same_value("$400.00", 400) and _same_value("CR-04", "CR-04")
    assert not _same_value("12 Apr 2021", "2021-04-13") and not _same_value("$400.00", 410) and not _same_value("Evenings", "Mornings")
    items = [{"label": "Date joined", "value": "2021-04-12", "fact": "employment_start_date"}]
    assert [x["label"] for x in offered(items)] == ["Date joined"]
