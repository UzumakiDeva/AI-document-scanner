import io
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from precheck.agents import orchestrator
from precheck.api import app as appmod
from precheck.core.policy_spec import PolicySpec

ROOT = Path.cwd()
PACK = ROOT / "starter_kit/practice_packs/PK-03"
POLICY = ROOT / "starter_kit/policy_v1.pdf"
SPEC = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())


def scan(**kw):
    return {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19",
            "issuer": "National Identity Registry", "legible": "yes", "extra": {"date_of_birth": "1990-01-01"}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(appmod, "UPLOADS", Path("out/uploads"))
    appmod.app.state.runner = lambda pack, policy, case_id: orchestrator.run_case(
        pack, policy, case_id=case_id, spec=SPEC, vision=scan)
    yield TestClient(appmod.app)
    appmod.app.state.runner = orchestrator.run_case


def files():
    return [("pack", (p.name, p.read_bytes(), "application/pdf")) for p in sorted(PACK.glob("*.pdf"))] + \
           [("policy", ("policy.pdf", POLICY.read_bytes(), "application/pdf"))]


def wait(c, cid):
    for _ in range(100):
        s = c.get(f"/api/cases/{cid}/status").json()
        if s["state"] != "processing":
            return s
        time.sleep(0.1)
    raise AssertionError("timeout")


def test_upload_process_results_report_export(client):
    r = client.post("/api/cases", files=files())
    assert r.status_code == 200
    cid = r.json()["case_id"]
    assert wait(client, cid)["state"] == "completed"
    res = client.get(f"/api/cases/{cid}/results").json()
    assert res["summary"]["documents"] == 8 and res["case_id"] == cid
    rep = client.get(f"/api/cases/{cid}/report")
    assert "default-src 'none'" in rep.headers["content-security-policy"] and cid in rep.text
    ex = client.get(f"/api/cases/{cid}/export")
    assert "attachment" in ex.headers["content-disposition"] and ex.json() == res
    assert any(x["case_id"] == cid for x in client.get("/api/cases").json())


def test_rerun_with_revised_policy_makes_new_case_same_pack(client):
    cid = client.post("/api/cases", files=files()).json()["case_id"]
    wait(client, cid)
    r = client.post(f"/api/cases/{cid}/rerun", files=[("policy", ("p.pdf", POLICY.read_bytes(), "application/pdf"))])
    new = r.json()
    assert new["rerun_of"] == cid and new["case_id"] != cid
    assert wait(client, new["case_id"])["state"] == "completed"


def test_rejects_non_pdf_oversize_and_bad_ids(client, monkeypatch):
    bad = [("pack", ("a.pdf", b"hello", "application/pdf")), ("policy", ("p.pdf", POLICY.read_bytes(), "application/pdf"))]
    assert client.post("/api/cases", files=bad).status_code == 400
    monkeypatch.setattr(appmod, "MAX_FILE", 100)
    assert client.post("/api/cases", files=files()).status_code == 413
    assert client.get("/api/cases/../../etc/passwd/status").status_code in (404, 405)
    assert client.get("/api/cases/c-zzzz/status").status_code == 404
    assert client.get("/api/cases/c-00000000/results").status_code == 404
    assert list(Path("out/uploads").glob("*")) == []  # rejected uploads leave nothing behind


def test_filename_sanitised(client):
    assert appmod._safe_name("../../evil name.pdf", set()) == "evil name.pdf"
    u = set()
    assert appmod._safe_name("a.pdf", u) == "a.pdf" and appmod._safe_name("A.pdf", u) == "A_2.pdf"


def test_failed_case_reports_reason(client):
    appmod.app.state.runner = lambda pack, policy, case_id: orchestrator.run_case(
        pack, policy, case_id=case_id, spec=SPEC, vision=lambda **k: (_ for _ in ()).throw(RuntimeError("x")),
        llm=lambda **k: (_ for _ in ()).throw(RuntimeError("x")))
    cid = client.post("/api/cases", files=files()).json()["case_id"]
    s = wait(client, cid)
    assert s["state"] == "failed" and "could not be reached" in s["error"]


def test_index_served(client):
    assert "Start review" in client.get("/").text
