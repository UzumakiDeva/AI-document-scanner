import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from precheck.api import app as appmod
from precheck.core import policy_library as lib
from precheck.core.policy_spec import PolicySpec

ROOT = Path.cwd()
POLICY = (ROOT / "starter_kit/policy_v1.pdf").read_bytes()
POLICY_V2 = (ROOT / "out/policy_v2.pdf") if (ROOT / "out/policy_v2.pdf").exists() else None
SPEC = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(lib, "ROOT", Path("out/policies"))
    monkeypatch.setattr(lib, "CASES", Path("out/cases"))
    calls = []
    appmod.app.state.policy_compiler = lambda text, ledger=None: calls.append(1) or SPEC
    c = TestClient(appmod.app)
    c.calls = calls
    yield c
    appmod.app.state.policy_compiler = None


def up(c, name="Harbourline lending policy", data=POLICY):
    return c.post("/api/policies", data={"name": name}, files={"file": ("p.pdf", data, "application/pdf")})


def test_upload_shows_readable_rules_as_draft(client):
    r = up(client)
    assert r.status_code == 200
    p = r.json()
    assert p["status"] == "draft" and p["version"] is None
    ids = {x["id"] for x in p["rules"]}
    assert {"EL-01", "VR-01"} <= ids and len(p["form_fields"]) > 0 and len(p["required_documents"]) > 0
    assert all(x["text"] for x in p["rules"]) and p["manual_review_rules"] == []


def test_publish_assigns_versions_per_name(client):
    a = up(client).json()["id"]
    assert client.post(f"/api/policies/{a}/publish").json()["version"] == 1
    assert client.post(f"/api/policies/{a}/publish").json()["version"] == 1  # idempotent
    rows = client.get("/api/policies", params={"status": "published"}).json()
    assert [r["id"] for r in rows] == [a]
    assert client.get("/api/policies", params={"status": "draft"}).json() == []


def test_same_policy_cannot_be_saved_twice(client):
    a = up(client).json()["id"]
    client.post(f"/api/policies/{a}/publish")
    r = up(client, name="Copy")
    assert r.status_code == 409 and "already saved" in r.json()["detail"]
    assert len(list(Path("out/policies").glob("pl-*"))) == 1  # rejected upload leaves nothing


def test_second_version_of_same_name(client, monkeypatch):
    a = up(client).json()["id"]
    client.post(f"/api/policies/{a}/publish")
    # a revised policy: different text hash
    import precheck.core.policy_library as L
    monkeypatch.setattr(L, "policy_hash", lambda t: "other")
    b = up(client).json()["id"]
    assert client.post(f"/api/policies/{b}/publish").json()["version"] == 2


def test_unsupported_rule_is_flagged_for_manual_review(client):
    spec = json.loads(SPEC.model_dump_json())
    spec["rules"][0]["expr"] = None
    appmod.app.state.policy_compiler = lambda text, ledger=None: PolicySpec.model_validate(spec)
    p = up(client).json()
    assert p["manual_review_rules"] == [spec["rules"][0]["id"]]


def test_compile_failure_stores_nothing(client):
    def boom(text, ledger=None):
        raise RuntimeError("model unreachable")
    appmod.app.state.policy_compiler = boom
    r = up(client)
    assert r.status_code == 422 and "could not be turned into rules" in r.json()["detail"]
    assert list(Path("out/policies").glob("pl-*")) == []


def test_rejects_bad_uploads(client):
    assert up(client, data=b"hello").status_code == 400
    assert up(client, name="  ").status_code == 400
    assert client.calls == []


def test_delete_blocked_while_in_use_allowed_after(client):
    pid = up(client).json()["id"]
    client.post(f"/api/policies/{pid}/publish")
    case = Path("out/cases/c-00000001")
    case.mkdir(parents=True)
    (case / "case.json").write_text(json.dumps({"policy_id": pid}))
    assert client.get(f"/api/policies/{pid}").json()["in_use"] == 1
    r = client.delete(f"/api/policies/{pid}")
    assert r.status_code == 409 and "use this policy" in r.json()["detail"]
    (case / "case.json").unlink()
    assert client.delete(f"/api/policies/{pid}").status_code == 200
    assert client.get(f"/api/policies/{pid}").status_code == 404


def test_ids_validated_and_pdf_served(client):
    pid = up(client).json()["id"]
    assert client.get(f"/api/policies/{pid}/pdf").content.startswith(b"%PDF")
    assert client.get("/api/policies/pl-zzzz").status_code == 404
    assert client.get("/api/policies/pl-00000000").status_code == 404
    assert client.get("/api/policies/..%2F..%2Fetc").status_code == 404


def test_flagged_rule_is_listed_for_the_draft_and_cleared_when_the_person_saves(client):
    spec = json.loads(SPEC.model_dump_json())
    spec["rules"][0]["review_note"] = "may use the wrong date"
    appmod.app.state.policy_compiler = lambda text, ledger=None: PolicySpec.model_validate(spec)
    p = up(client).json()
    assert p["flagged_rules"] == [spec["rules"][0]["id"]]
    client.post(f"/api/policies/{p['id']}/publish")
    assert client.get(f"/api/policies/{p['id']}").json()["flagged_rules"] == []


def test_a_new_version_shows_what_it_adds_removes_and_changes(client, monkeypatch):
    import precheck.core.policy_library as L
    a = up(client).json()["id"]
    client.post(f"/api/policies/{a}/publish")
    spec = json.loads(SPEC.model_dump_json())
    spec["rules"][0]["expr"]["args"][1] = 25                      # EL-01 minimum age 21 -> 25
    spec["rules"] = spec["rules"][:-1]                             # VR-03 dropped
    spec["rules"].append({"id": "EL-90", "category": "eligibility", "text": "new", "expr": None, "note": "x"})
    appmod.app.state.policy_compiler = lambda text, ledger=None: PolicySpec.model_validate(spec)
    monkeypatch.setattr(L, "policy_hash", lambda t: "other")
    b = up(client).json()
    assert b["changes"]["since_version"] == 1
    assert b["changes"]["diff"]["rules"] == {"added": ["EL-90"], "removed": ["VR-03"], "changed": ["EL-01"]}
