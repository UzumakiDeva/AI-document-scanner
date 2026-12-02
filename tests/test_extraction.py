import json
from pathlib import Path

from precheck.agents import doc_review as D
from precheck.agents.extraction import canon_type, extract, parse_form_page, tier0_form
from precheck.agents.ingest import ingest_file, ingest_pack
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec

PACK = Path("starter_kit/practice_packs")
SPEC = PolicySpec.model_validate_json(Path("evals/golden/policy_v1_spec.json").read_text())


def _no_llm(**kw):
    raise AssertionError("LLM must not be called for template documents")


def test_blank_fields_and_signature_detected():
    raw, facts = tier0_form(ingest_file(PACK / "PK-04/application_form.pdf"))
    assert raw["AF-04"].status == "missing" and raw["AF-10"].status == "missing" and raw["AF-10"].page == 2
    assert raw["AF-07"].value == "Permanent" and raw["AF-09"].value == "20000.00 over 60 months"
    assert facts["submission_date"] == ("2026-10-07", 2)


def test_checkbox_x_precedes_option():
    raw, _ = tier0_form(ingest_file(PACK / "PK-06/application_form.pdf"))
    assert raw["AF-07"].value == "Fixed-term contract"


def test_canon_type():
    assert canon_type("Permanent, full-time") == "Permanent" and canon_type("fixed-term") == "Fixed-term contract"
    assert canon_type(None) is None


def test_extract_pk03_no_llm_and_skips_duplicate(monkeypatch):
    monkeypatch.setattr(D, "_cache_get", lambda k: None)
    monkeypatch.setattr(D, "_cache_put", lambda k, d: None)
    monkeypatch.setattr(D, "_scan_image", lambda doc, p: "x.png")
    scan = lambda **kw: {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19",
                         "issuer": "National Identity Registry", "legible": "yes",
                         "extra": {"date_of_birth": "1990-01-01"}}
    docs = ingest_pack(PACK / "PK-03")
    revs = D.review_pack(docs, PACK / "PK-03", Ledger(), llm=_no_llm, vision=scan)
    st = extract(SPEC, revs, docs, PACK / "PK-03", Ledger(), llm=_no_llm, vision=_no_llm)
    assert st.llm_files == []
    pay = st.get("net_pay")
    assert {f.source.file for f in pay} == {"payslip_jul.pdf", "payslip_sep.pdf"}  # upload_0417 is a duplicate
    assert {f.period for f in pay} == {"2026-07", "2026-09"}
    assert st.get("returned_items", "2026-08")[0].value == 0
    assert all(f.source.page >= 1 for f in st.facts)


def test_new_policy_fact_goes_to_one_llm_call_per_file(monkeypatch, tmp_path):
    """A revised policy may need a fact no template knows: one cheap call per file, page validated."""
    monkeypatch.chdir(tmp_path.parent) if False else None
    spec = SPEC.model_copy(deep=True)
    spec.facts.append(type(spec.facts[0])(id="pay_date", description="Pay date", from_docs=["payslip"], type="date",
                                          per_period=True))
    spec.rules[4].facts.append("pay_date")
    monkeypatch.setattr(D, "_cache_get", lambda k: None)
    monkeypatch.setattr(D, "_cache_put", lambda k, d: None)
    monkeypatch.setattr("precheck.agents.extraction.Path.exists", lambda self: False)
    monkeypatch.setattr("precheck.core.atomic.write", lambda path, data: None)  # no cache files written
    docs = ingest_pack(PACK / "PK-01")
    scan = lambda **kw: {"type": "photo_id", "person_name": "Daniel Mercer", "date_or_period": "2031-02-10",
                         "issuer": "X", "legible": "yes", "extra": {"date_of_birth": "1989-03-14"}}
    revs = D.review_pack(docs, PACK / "PK-01", Ledger(), llm=_no_llm, vision=scan)
    calls = []

    def fake(**kw):
        calls.append(kw["user"])
        return {"facts": {"pay_date": {"value": "2026-07-28", "page": 9}}}

    st = extract(spec, revs, docs, PACK / "PK-01", Ledger(), llm=fake, vision=_no_llm)
    assert len(calls) == 3 and sorted(st.llm_files) == ["payslip_aug.pdf", "payslip_jul.pdf", "payslip_sep.pdf"]
    f = st.get("pay_date")[0]
    assert f.value == "2026-07-28" and f.source.page == 1 and f.confidence < 1  # bogus page 9 -> 1
