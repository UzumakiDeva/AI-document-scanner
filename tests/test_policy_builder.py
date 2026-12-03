import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from precheck.agents import policy as P
from precheck.api import app as appmod
from precheck.core import policy_input as PI
from precheck.core import policy_library as lib
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec, ids_in_text
from tests.test_policy import FakeClient, GOLD

SPEC = PolicySpec.model_validate(GOLD)


def v1_input() -> dict:
    """Policy v1 typed as plain items, in the order of the golden spec (no ids: the app assigns them)."""
    return {"header": {"title": "Unsecured Personal Loan Credit Policy", "lender": "Harbourline Finance"},
            "definitions": [{"term": "Required months", "meaning": "The 3 calendar months before the month of the submission date."}],
            "form_fields": [{"label": f["label"]} for f in GOLD["form_fields"]],
            "documents": [{"name": d["name"], "requirement": d["requirement"]} for d in GOLD["required_documents"]],
            "rules": [{"category": r["category"], "text": r["text"]} for r in GOLD["rules"]]}


def test_ids_are_assigned_per_series_in_order():
    p = PI.assign_ids(PI.PolicyInput.model_validate(v1_input()))
    assert [f.id for f in p.form_fields] == [f["id"] for f in GOLD["form_fields"]]
    assert [d.id for d in p.documents] == [d["id"] for d in GOLD["required_documents"]]
    assert [r.id for r in p.rules] == [r["id"] for r in GOLD["rules"]]


def test_existing_ids_never_renumber():
    p = PI.assign_ids(PI.PolicyInput.model_validate(v1_input()))
    p.rules = [r for r in p.rules if r.id != "EL-02"]
    p.rules.append(PI.RuleIn(text="A new rule", category="eligibility"))
    PI.assign_ids(p)
    assert "EL-02" in [r.id for r in p.rules if r.text == "A new rule"] and p.rules[0].id == "EL-01"


def test_typed_ids_and_empty_input_are_refused():
    bad = v1_input(); bad["rules"][0]["text"] = "As EL-05 says, at least 21"
    with pytest.raises(PI.InputError, match="do not type ids"):
        PI.validate(PI.PolicyInput.model_validate(bad))
    with pytest.raises(PI.InputError):
        PI.validate(PI.PolicyInput.model_validate({"header": {"title": "x"}}))
    with pytest.raises(PI.InputError):
        PI.validate(PI.PolicyInput.model_validate({"rules": [{"text": "r"}]}))


def test_text_has_exactly_the_assigned_ids_and_the_users_words():
    p = PI.assign_ids(PI.validate(PI.PolicyInput.model_validate(v1_input())))
    text = PI.to_text(p)
    assert ids_in_text(text) == SPEC.ids()
    assert GOLD["rules"][0]["text"] in text


def test_pdf_has_user_words_verbatim_and_escapes_markup():
    inp = v1_input(); inp["header"]["title"] = "T <script>x</script> & Co"
    p = PI.assign_ids(PI.validate(PI.PolicyInput.model_validate(inp)))
    doc = pymupdf.open(stream=PI.to_pdf(p))
    txt = " ".join(" ".join(pg.get_text().split()) for pg in doc)
    assert "<script>x</script> & Co" in txt and "EL-01" in txt


def test_compile_input_compiles_once_and_guards_ids(tmp_path):
    p = PI.assign_ids(PI.validate(PI.PolicyInput.model_validate(v1_input())))
    text = PI.to_text(p)
    c, led = FakeClient(GOLD), Ledger()
    assert P.compile_policy(text, client=c, ledger=led, cache_dir=tmp_path).ids() == SPEC.ids()
    P.compile_policy(text, client=c, ledger=led, cache_dir=tmp_path)    # the same wording: no second call
    assert c.calls == 1
    bad = json.loads(json.dumps(GOLD)); bad["rules"] = bad["rules"][1:]  # a dropped rule is rejected, then repaired
    assert P.compile_policy(text + " ", client=FakeClient(bad, GOLD), cache_dir=tmp_path / "b").ids() == SPEC.ids()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(lib, "ROOT", Path("out/policies"))
    monkeypatch.setattr(lib, "CASES", Path("out/cases"))
    calls = []
    appmod.app.state.policy_compiler = lambda text, ledger=None: calls.append(text) or SPEC
    c = TestClient(appmod.app)
    c.calls = calls
    yield c
    appmod.app.state.policy_compiler = None


def make(c, name="Written policy", inp=None):
    return c.post("/api/policies/builder", json={"name": name, "input": inp or v1_input()})


def test_build_draft_with_pdf_input_and_source(client):
    r = make(client)
    assert r.status_code == 200
    p = r.json()
    assert p["status"] == "draft" and p["source"] == "builder" and len(p["rules"]) == 10
    assert ids_in_text(client.calls[0]) == SPEC.ids()
    assert client.get(f"/api/policies/{p['id']}/pdf").content.startswith(b"%PDF")
    got = client.get(f"/api/policies/{p['id']}/input").json()["input"]
    assert got["rules"][0]["id"] == "EL-01"


def test_bad_input_is_a_readable_error_and_leaves_nothing(client):
    r = client.post("/api/policies/builder", json={"name": "x", "input": {"header": {"title": ""}}})
    assert r.status_code == 400 and "title" in r.json()["detail"]
    assert client.post("/api/policies/builder", json={"name": "", "input": v1_input()}).status_code == 400
    assert not list(Path("out/policies").glob("pl-*")) if Path("out/policies").exists() else True


def test_compiler_failure_keeps_nothing(client):
    def boom(text, ledger=None):
        raise RuntimeError("no model")
    appmod.app.state.policy_compiler = boom
    assert make(client).status_code == 422
    assert not list(Path("out/policies").glob("pl-*"))


def test_edit_draft_recompiles_and_keeps_ids_and_usage(client):
    pid = make(client).json()["id"]
    inp = client.get(f"/api/policies/{pid}/input").json()["input"]
    inp["rules"].append({"category": "eligibility", "text": "Brand new rule in words"})
    r = client.put(f"/api/policies/{pid}/input", json={"input": inp})
    assert r.status_code == 200 and len(client.calls) == 2
    again = client.get(f"/api/policies/{pid}/input").json()["input"]
    assert [x["id"] for x in again["rules"][:10]] == [x["id"] for x in inp["rules"][:10]] and again["rules"][10]["id"] == "EL-08"


def test_saved_policy_cannot_be_changed_but_can_become_a_new_version(client):
    pid = make(client).json()["id"]
    client.post(f"/api/policies/{pid}/publish")
    inp = client.get(f"/api/policies/{pid}/input").json()["input"]
    assert client.put(f"/api/policies/{pid}/input", json={"input": inp}).status_code == 409
    new = client.post(f"/api/policies/{pid}/edit").json()
    assert new["status"] == "draft" and new["name"] == "Written policy" and new["id"] != pid
    inp["rules"][0]["text"] = "The applicant is at least 25 on the submission date."
    assert client.put(f"/api/policies/{new['id']}/input", json={"input": inp}).status_code == 200
    assert client.post(f"/api/policies/{new['id']}/publish").json()["version"] == 2


def test_same_wording_cannot_be_saved_twice(client):
    pid = make(client).json()["id"]
    client.post(f"/api/policies/{pid}/publish")
    r = make(client, "Copy")
    assert r.status_code == 409 and "already saved" in r.json()["detail"]


def test_uploaded_pdf_policy_cannot_be_edited(client):
    pdf = (Path(__file__).resolve().parents[1] / "starter_kit/policy_v1.pdf").read_bytes()
    pid = client.post("/api/policies", data={"name": "Up"}, files={"file": ("p.pdf", pdf, "application/pdf")}).json()["id"]
    assert client.get(f"/api/policies/{pid}/input").status_code == 409
    assert client.get(f"/api/policies/{pid}").json().get("source") in (None, "upload")


def test_estimate_says_cached_after_first_compile(client, tmp_path, monkeypatch):
    monkeypatch.setattr(P, "CACHE_DIR", tmp_path / "cache")
    e = client.post("/api/policies/builder/estimate", json={"input": v1_input()}).json()
    assert e == {"cached": False, "calls": 2}
    p = PI.assign_ids(PI.validate(PI.PolicyInput.model_validate(v1_input())))
    P.compile_policy(PI.to_text(p), client=FakeClient(GOLD), cache_dir=tmp_path / "cache")
    assert client.post("/api/policies/builder/estimate", json={"input": v1_input()}).json() == {"cached": True, "calls": 0}
