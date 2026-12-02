from datetime import date

import pytest
from types import SimpleNamespace as NS

from precheck.agents.explain import check_reason, explain
from precheck.core.models import DocumentResult, RequiredDocument

@pytest.fixture(autouse=True)
def _tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the explain cache lives in ./.cache


SHEET = {"id": "RD-02", "satisfied_by": ["photo-1.pdf"], "submission_date": "2026-10-06",
         "files": [{"file": "photo-1.pdf", "date": "2036-06-30"}, {"file": "scan_0611.pdf", "date": "2026-06-30"}]}
GOOD = ("photo-1.pdf was assessed but is only partly legible, so its expiry 2036-06-30 cannot be relied on. "
        "scan_0611.pdf is clear but expired on 2026-06-30. Please upload a clear copy of the current ID.")


def test_good_reason_passes():
    assert check_reason(GOOD, SHEET) is None


def test_guards_reject_invented_or_overreaching_text():
    bad = {
        "invented file": GOOD + " See passport.pdf.",
        "invented date": GOOD.replace("2036-06-30", "2035-01-01"),
        "invented number": GOOD + " The card number is 884213.",
        "verdict": GOOD + " I would reject this application.",
        "claims met": GOOD + " Overall the requirement is met.",
        "not grounded": "The ID is only partly legible and should be replaced by the applicant soon.",
        "markup": GOOD + " <b>now</b>",
        "too short": "Bad ID.",
        "not text": None,
    }
    for name, text in bad.items():
        assert check_reason(text, SHEET) is not None, name


def _case():
    spec = NS(required_documents=[NS(id="RD-02", name="Photo ID", requirement="r", doc_type="photo_id")])
    rev = lambda f, d: NS(result=DocumentResult(file=f, type="photo_id", belongs_to="applicant", relevant="yes",
                                                date_or_period=d, issuer=None, legible="partly", complete="yes", duplicate_of=None))
    reqs = [RequiredDocument(id="RD-02", status="incomplete", satisfied_by=["photo-1.pdf"], reason="Document only partly legible")]
    return spec, [rev("photo-1.pdf", "2036-06-30"), rev("scan_0611.pdf", "2026-06-30")], reqs


def test_explain_uses_good_answer_and_keeps_status():
    spec, revs, reqs = _case()
    out, notes = explain(spec, revs, reqs, date(2026, 10, 6), None, lambda **k: {"reasons": {"RD-02": GOOD}})
    assert out[0].reason == GOOD and out[0].status == "incomplete" and not notes


def test_explain_falls_back_on_bad_answer_or_failure():
    spec, revs, reqs = _case()
    out, notes = explain(spec, revs, reqs, date(2026, 10, 6), None,
                         lambda **k: {"reasons": {"RD-02": GOOD + " It is approved."}})
    assert out[0].reason == "Document only partly legible" and notes
    out, _ = explain(spec, revs, reqs, date(2026, 10, 6), None, lambda **k: {})
    assert out[0].reason == "Document only partly legible"

    def boom(**k):
        raise RuntimeError("down")
    out, notes = explain(spec, revs, reqs, date(2026, 10, 6), None, boom)
    assert out[0].reason == "Document only partly legible" and notes
