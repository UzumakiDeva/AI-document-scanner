import json
from pathlib import Path

from precheck.agents import doc_review as D
from precheck.agents.ingest import ingest_pack
from precheck.core.llm import Ledger

PACK = Path("starter_kit/practice_packs")
KEYS = Path("starter_kit/practice_answer_keys")


def fake_vision(**kw):  # canned answer keyed off the scan's owner, no network
    return {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19",
            "issuer": "National Identity Registry", "legible": "yes", "extra": {}}


def fake_llm(**kw):
    return {"type": "other", "person_name": "Margaret Ellison", "date_or_period": "2026-09-21",
            "issuer": "Pulse Fitness Club", "legible": "yes", "extra": {}}


def review(pk, tmp_path, monkeypatch):
    monkeypatch.chdir(Path.cwd())
    monkeypatch.setattr(D, "_cache_get", lambda k: None)
    monkeypatch.setattr(D, "_cache_put", lambda k, d: None)
    monkeypatch.setattr(D, "_scan_image", lambda doc, p: "unused.png")
    return D.review_pack(ingest_pack(PACK / pk), PACK / pk, Ledger(), llm=fake_llm, vision=fake_vision)


def test_templates_need_no_llm_and_match_key(tmp_path, monkeypatch):
    revs = review("PK-03", tmp_path, monkeypatch)
    key = {d["file"]: d for d in json.load(open(KEYS / "PK-03.json"))["documents"]}
    assert {r.method for r in revs if r.method == "llm_text"} == set()
    for r in revs:
        k = key[r.result.file]
        for f in ("type", "belongs_to", "relevant", "date_or_period", "issuer", "legible", "complete", "duplicate_of"):
            assert getattr(r.result, f) == k[f], (r.result.file, f)


def test_non_template_letter_goes_to_haiku_and_is_not_relevant(tmp_path, monkeypatch):
    revs = {r.result.file: r for r in review("PK-02", tmp_path, monkeypatch)}
    g = revs["document_0611.pdf"]
    assert g.method == "llm_text" and g.result.type == "other"
    assert g.result.belongs_to == "applicant" and g.result.relevant == "no"


def test_invalid_llm_output_degrades_safely():
    c = D._clean({"type": "passport", "date_or_period": "soon", "issuer": "X", "legible": "great"})
    assert c["type"] == "undetermined" and c["date_or_period"] is None and c["issuer"] is None
    assert c["legible"] == "partly"


def test_no_form_means_owner_unknown(tmp_path, monkeypatch):
    revs = review("PK-01", tmp_path, monkeypatch)
    docs = [d for d in ingest_pack(PACK / "PK-01") if d.file != "application_form.pdf"]
    monkeypatch.setattr(D, "_scan_image", lambda doc, p: "unused.png")
    out = D.review_pack(docs, PACK / "PK-01", Ledger(), llm=fake_llm, vision=fake_vision)
    assert all(r.result.belongs_to == "unknown" and r.result.relevant == "unknown" for r in out)
