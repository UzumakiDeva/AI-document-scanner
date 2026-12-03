from datetime import date
from pathlib import Path

from precheck.agents import doc_review as D
from precheck.agents.extraction import extract
from precheck.agents.form import run as form_run
from precheck.agents.ingest import ingest_pack
from precheck.core import dates
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec
from tests.support.model import model

PACK = Path("starter_kit/practice_packs")
SPEC = PolicySpec.model_validate_json(Path("evals/golden/policy_v1_spec.json").read_text())


def _no(**kw):
    raise AssertionError("no LLM expected")


def pipeline(pk, monkeypatch, drop=(), vision_dob="1980-01-01", id_expiry="2033-01-01"):
    monkeypatch.setattr(D, "_cache_get", lambda k: None)
    monkeypatch.setattr(D, "_cache_put", lambda k, d: None)
    monkeypatch.setattr(D, "_scan_image", lambda doc, p: "x.png")
    monkeypatch.setattr("precheck.agents.extraction.Path.exists", lambda self: False)
    monkeypatch.setattr("precheck.core.atomic.write", lambda path, data: None)
    docs = [d for d in ingest_pack(PACK / pk) if d.file not in drop]
    name = next(t for d in docs for t in [d.text] if "Full name" in t).split("Full name\n")[1].split("\n")[0] \
        if any("Full name" in d.text for d in docs) else "X"
    scan = lambda **kw: {"type": "photo_id", "person_name": name, "date_or_period": id_expiry,
                         "issuer": "National Identity Registry", "legible": "yes", "extra": {"date_of_birth": vision_dob}}
    llm, vision = model(scan)
    revs = D.review_pack(docs, PACK / pk, Ledger(), types=SPEC.doc_types, llm=llm, vision=vision)
    store = extract(SPEC, revs, docs, PACK / pk, Ledger(), llm=llm, vision=vision)
    return docs, revs, store


def test_date_helpers():
    assert dates.required_months(date(2026, 10, 5)) == ["2026-07", "2026-08", "2026-09"]
    assert dates.required_months(date(2026, 1, 31)) == ["2025-10", "2025-11", "2025-12"]
    assert dates.months_between(date(2019, 6, 3), date(2026, 10, 5)) == 88
    assert dates.months_between(date(2025, 7, 6), date(2026, 10, 5)) == 14
    assert dates.add_months(date(2026, 5, 31), -3) == date(2026, 2, 28)


def test_no_form_gives_missing_rd01_and_no_fields(monkeypatch):
    docs, revs, store = pipeline("PK-01", monkeypatch, drop=("application_form.pdf",))
    form, rds = form_run(SPEC, revs, store, docs)
    assert form.file is None and not form.complete and form.fields == []
    assert next(r for r in rds if r.id == "RD-01").status == "missing"
    # without a form there is no owner or submission date: nothing can be 'present' by guesswork
    assert all(r.status != "present" for r in rds if r.id in ("RD-02", "RD-03", "RD-04", "RD-05"))


def test_id_expiry_and_missing_month(monkeypatch):
    docs, revs, store = pipeline("PK-03", monkeypatch, id_expiry="2026-10-04")  # day before submission 2026-10-05
    form, rds = form_run(SPEC, revs, store, docs)
    r = {x.id: x for x in rds}
    assert r["RD-02"].status == "out_of_date"
    assert r["RD-04"].status == "incomplete" and "2026-08" in r["RD-04"].reason
    assert r["RD-04"].satisfied_by == ["payslip_jul.pdf", "payslip_sep.pdf"]  # duplicate upload not listed
    assert r["RD-03"].status == "missing"


def test_id_expiring_on_submission_date_is_valid(monkeypatch):
    docs, revs, store = pipeline("PK-03", monkeypatch, id_expiry="2026-10-05")
    assert next(x for x in form_run(SPEC, revs, store, docs)[1] if x.id == "RD-02").status == "present"
