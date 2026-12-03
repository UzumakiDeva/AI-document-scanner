import json
from pathlib import Path

from precheck.agents import doc_review as D
from precheck.agents.extraction import extract
from precheck.agents.ingest import ingest_pack
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec
from tests.support.model import model

PACK = Path("starter_kit/practice_packs")
ID = {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19", "issuer": "National Identity Registry",
      "legible": "yes", "extra": {"date_of_birth": "1990-01-01"}}
SPEC = PolicySpec.model_validate_json(Path("evals/golden/policy_v1_spec.json").read_text())


def _no_llm(**kw):
    raise AssertionError("no model call expected")


def _read(pk, monkeypatch, spec=SPEC, llm=None, scan=None):
    monkeypatch.setattr(D, "_cache_get", lambda k: None)
    monkeypatch.setattr(D, "_cache_put", lambda k, d: None)
    monkeypatch.setattr(D, "_scan_image", lambda doc, p: "x.png")
    monkeypatch.setattr("precheck.agents.extraction.Path.exists", lambda self: False)
    monkeypatch.setattr("precheck.core.atomic.write", lambda path, data: None)  # no cache files written
    docs = ingest_pack(PACK / pk)
    m_llm, m_vision = model(scan)
    revs = D.review_pack(docs, PACK / pk, Ledger(), types=spec.doc_types, llm=m_llm, vision=m_vision)
    st = extract(spec, revs, docs, PACK / pk, Ledger(), llm=llm or m_llm, vision=m_vision)
    return docs, revs, st


def test_blank_fields_and_signature_detected(monkeypatch):
    _, _, st = _read("PK-04", monkeypatch, scan=lambda **kw: ID)
    raw = st.form
    assert raw["AF-04"].status == "missing" and raw["AF-10"].status == "missing" and raw["AF-10"].page == 2
    assert raw["AF-07"].value == "Permanent" and raw["AF-09"].value == "20000.00 over 60 months"
    assert st.get("submission_date")[0].value == "2026-10-07" and st.get("submission_date")[0].source.page == 2


def test_choice_values_are_written_as_the_policys_own_options():
    from precheck.agents.extraction import _coerce
    f = next(x for x in SPEC.facts if x.id == "employment_type")
    assert _coerce(f, "Permanent, full-time") == "Permanent" and _coerce(f, "fixed-term") == "Fixed-term contract"
    assert _coerce(f, None) is None


def test_extract_pk03_skips_duplicate(monkeypatch):
    docs, revs, st = _read("PK-03", monkeypatch, scan=lambda **kw: ID)
    pay = st.get("net_pay")
    assert {f.source.file for f in pay} == {"payslip_jul.pdf", "payslip_sep.pdf"}  # upload_0417 is a duplicate
    assert {f.period for f in pay} == {"2026-07", "2026-09"}
    assert st.get("returned_items", "2026-08")[0].value == 0
    assert all(f.source.page >= 1 for f in st.facts)
    assert "upload_0417.pdf" not in st.llm_files


def test_new_policy_fact_is_read_with_the_same_call_per_file(monkeypatch, tmp_path):
    """A revised policy may need a fact nothing in the code knows: it rides on the one call per file, page validated."""
    spec = SPEC.model_copy(deep=True)
    spec.facts.append(type(spec.facts[0])(id="pay_date", description="Pay date", from_docs=["payslip"], type="date",
                                          per_period=True))
    spec.rules[4].facts.append("pay_date")
    m_llm, _ = model()
    calls = []

    def fake(**kw):
        if '"file_type": "payslip"' in kw["user"]:
            calls.append(kw["user"])
            assert "pay_date" in kw["user"]
            return {"facts": {"pay_date": {"value": "2026-07-28", "page": 9}}}
        return m_llm(**kw)

    _, _, st = _read("PK-01", monkeypatch, spec=spec, llm=fake, scan=lambda **kw: ID)
    assert len(calls) == 3 and {"payslip_aug.pdf", "payslip_jul.pdf", "payslip_sep.pdf"} <= set(st.llm_files)
    f = st.get("pay_date")[0]
    assert f.value == "2026-07-28" and f.source.page == 1 and f.confidence < 1  # bogus page 9 -> 1
