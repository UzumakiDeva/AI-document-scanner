import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.support.model import models
from precheck.agents import orchestrator
from precheck.api import app as appmod
from precheck.core import case_store as cs
from precheck.core import policy_library as lib
from precheck.core.policy_spec import PolicySpec

ROOT = Path.cwd()
PACK = ROOT / "starter_kit/practice_packs/PK-03"
POLICY = ROOT / "starter_kit/policy_v1.pdf"
SPEC = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())


def scan(**kw):
    return {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19",
            "issuer": "National Identity Registry", "legible": "yes", "extra": {"date_of_birth": "1990-01-01"}}


def good_runner(pack, *, case_id, spec, out):
    return orchestrator.run_case(pack, None, case_id=case_id, spec=spec, out=out, **models(scan))


def dead(**k):
    raise RuntimeError("x")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    appmod.app.state.policy_compiler = lambda text, ledger=None: SPEC
    appmod.app.state.runner = good_runner
    c = TestClient(appmod.app)
    r = c.post("/api/policies", data={"name": "Lending"}, files={"file": ("p.pdf", POLICY.read_bytes(), "application/pdf")})
    c.policy_id = r.json()["id"]
    c.post(f"/api/policies/{c.policy_id}/publish")
    yield c
    appmod.app.state.runner = appmod._default_runner
    appmod.app.state.policy_compiler = None


def files(n=None):
    ps = sorted(PACK.glob("*.pdf"))[:n]
    return [("files", (p.name, p.read_bytes(), "application/pdf")) for p in ps]


def new_case(c, name="Hartley loan", n=None):
    r = c.post("/api/cases", data={"name": name, "policy_id": c.policy_id}, files=files(n))
    assert r.status_code == 200, r.text
    return r.json()["id"]


def wait(c, cid):
    for _ in range(100):
        s = c.get(f"/api/cases/{cid}").json()
        if s["state"] != "processing":
            return s
        time.sleep(0.1)
    raise AssertionError("timeout")


def test_create_process_results_report_export(client):
    cid = new_case(client)
    assert wait(client, cid)["state"] == "completed"
    res = client.get(f"/api/cases/{cid}/results").json()
    assert res["summary"]["documents"] == 8 and res["case_id"] == cid
    rep = client.get(f"/api/cases/{cid}/report")
    assert "default-src 'none'" in rep.headers["content-security-policy"] and cid in rep.text
    ex = client.get(f"/api/cases/{cid}/export")
    assert "attachment" in ex.headers["content-disposition"] and ex.json() == res
    d = client.get(f"/api/cases/{cid}").json()
    assert d["name"] == "Hartley loan" and d["policy"]["name"] == "Lending" and d["policy"]["version"] == 1
    assert len(d["documents"]) == 8 and d["summary"]["documents"] == 8


def test_list_search_and_filter(client):
    a, b = new_case(client, "Alpha"), new_case(client, "Beta", n=3)
    wait(client, a), wait(client, b)
    assert {r["id"] for r in client.get("/api/cases").json()} == {a, b}
    assert [r["id"] for r in client.get("/api/cases", params={"q": "alp"}).json()] == [a]
    assert len(client.get("/api/cases", params={"state": "completed"}).json()) == 2
    assert client.get("/api/cases", params={"state": "failed"}).json() == []
    assert client.get("/api/cases", params={"state": "bogus"}).status_code == 400


def test_rename(client):
    cid = new_case(client)
    wait(client, cid)
    assert client.patch(f"/api/cases/{cid}", json={"name": "  New   name "}).json()["name"] == "New name"
    assert client.patch(f"/api/cases/{cid}", json={"name": " "}).status_code == 400


def test_add_and_remove_files_mark_results_stale(client):
    cid = new_case(client, n=3)
    wait(client, cid)
    extra = files()[3:4]
    r = client.post(f"/api/cases/{cid}/files", files=extra)
    assert r.json()["files"] == 4 and r.json()["results_stale"] is True
    name = extra[0][1][0]
    assert client.delete(f"/api/cases/{cid}/files/{name}").json()["files"] == 3
    assert client.delete(f"/api/cases/{cid}/files/nope.pdf").status_code == 404
    assert client.delete(f"/api/cases/{cid}/files/..%2Fcase.json").status_code in (404, 400)
    assert client.post(f"/api/cases/{cid}/rerun").json()["results_stale"] is False
    assert wait(client, cid)["results_stale"] is False


def test_last_file_cannot_be_removed(client):
    cid = new_case(client, n=1)
    wait(client, cid)
    only = client.get(f"/api/cases/{cid}").json()["documents"][0]["name"]
    assert client.delete(f"/api/cases/{cid}/files/{only}").status_code == 400


def test_rerun_replaces_previous_run_and_can_switch_policy(client, monkeypatch):
    cid = new_case(client)
    first = wait(client, cid)["status"]["started"]
    monkeypatch.setattr(lib, "policy_hash", lambda t: "revised")  # a revised policy has a different hash
    p2 = client.post("/api/policies", data={"name": "Lending"}, files={"file": ("p.pdf", POLICY.read_bytes(), "application/pdf")}).json()["id"]
    assert client.post(f"/api/cases/{cid}/rerun", json={"policy_id": p2}).status_code == 400  # draft: not usable
    client.post(f"/api/policies/{p2}/publish")
    assert client.post(f"/api/cases/{cid}/rerun", json={"policy_id": "pl-00000000"}).status_code == 404
    assert client.post(f"/api/cases/{cid}/rerun", json={"policy_id": p2}).json()["id"] == cid
    done = wait(client, cid)
    assert done["status"]["started"] > first and done["state"] == "completed"
    assert done["policy"]["version"] == 2
    assert len(client.get("/api/cases").json()) == 1  # replaced, not a second case


def test_failed_case_can_be_retried(client):
    appmod.app.state.runner = lambda pack, *, case_id, spec, out: orchestrator.run_case(
        pack, None, case_id=case_id, spec=spec, out=out, vision=dead, llm=dead)
    cid = new_case(client)
    s = wait(client, cid)
    assert s["state"] == "failed" and "could not be reached" in s["error"]
    appmod.app.state.runner = good_runner
    client.post(f"/api/cases/{cid}/rerun")
    assert wait(client, cid)["state"] == "completed"


def test_delete_is_permanent_and_blocked_while_running(client):
    cid = new_case(client)
    wait(client, cid)
    pid = client.policy_id
    assert client.delete(f"/api/policies/{pid}").status_code == 409  # still used by the case
    assert client.delete(f"/api/cases/{cid}").status_code == 200
    assert client.get(f"/api/cases/{cid}").status_code == 404
    assert not (Path("out/cases") / cid).exists()
    assert client.delete(f"/api/policies/{pid}").status_code == 200  # now unused
    cs._running.add("c-deadbeef")
    (Path("out/cases/c-deadbeef")).mkdir(parents=True)
    (Path("out/cases/c-deadbeef/case.json")).write_text(json.dumps({"id": "c-deadbeef", "name": "x", "policy_id": pid,
                                                                    "created": 1, "updated": 1}))
    assert client.delete("/api/cases/c-deadbeef").status_code == 409
    cs._running.discard("c-deadbeef")


def test_create_requires_published_policy_and_valid_files(client):
    draft = client.post("/api/policies", data={"name": "Other"},
                        files={"file": ("p.pdf", POLICY.read_bytes() + b" ", "application/pdf")})
    did = draft.json().get("id")
    if did:  # a draft policy cannot be used
        r = client.post("/api/cases", data={"name": "x", "policy_id": did}, files=files(1))
        assert r.status_code == 400
    assert client.post("/api/cases", data={"name": "x", "policy_id": "pl-00000000"}, files=files(1)).status_code == 404
    bad = [("files", ("a.pdf", b"hello", "application/pdf"))]
    assert client.post("/api/cases", data={"name": "x", "policy_id": client.policy_id}, files=bad).status_code == 400
    assert client.post("/api/cases", data={"name": " ", "policy_id": client.policy_id}, files=files(1)).status_code == 400
    assert list(Path("out/cases").glob("c-*")) == []  # rejected uploads leave nothing behind


def test_oversize_and_bad_ids(client, monkeypatch):
    monkeypatch.setattr(cs, "MAX_FILE", 100)
    assert client.post("/api/cases", data={"name": "x", "policy_id": client.policy_id}, files=files(1)).status_code == 413
    assert client.get("/api/cases/../../etc/passwd/status").status_code in (404, 405)
    assert client.get("/api/cases/c-zzzz/status").status_code == 404
    assert client.get("/api/cases/c-00000000/results").status_code == 404


def test_filename_sanitised():
    assert cs.safe_name("../../evil name.pdf", set()) == "evil name.pdf"
    u = set()
    assert cs.safe_name("a.pdf", u) == "a.pdf" and cs.safe_name("A.pdf", u) == "A_2.pdf"


def test_restart_mid_run_shows_failed_and_is_retryable(client):
    cid = new_case(client)
    wait(client, cid)
    st = Path("out/cases") / cid / "status.json"
    d = json.loads(st.read_text())
    d["state"] = "processing"  # as left behind by a server that was stopped mid-run
    st.write_text(json.dumps(d))
    assert client.get(f"/api/cases/{cid}").json()["state"] == "failed"
    client.post(f"/api/cases/{cid}/rerun")
    assert wait(client, cid)["state"] == "completed"


def test_index_served(client):
    assert client.get("/").status_code == 200


def test_documents_list_before_and_after_review(client):
    cid = new_case(client)
    docs = client.get(f"/api/cases/{cid}/documents").json()
    assert len(docs) == 8 and all(d["pages"] >= 1 for d in docs)
    wait(client, cid)
    docs = client.get(f"/api/cases/{cid}/documents").json()
    assert all(d["review"] and d["review"]["file"] == d["name"] for d in docs)
    assert any(d["cited_pages"] for d in docs)
    assert all(p <= d["pages"] for d in docs for p in d["cited_pages"])


def test_view_file_inline_and_path_safe(client):
    cid = new_case(client, n=2)
    name = client.get(f"/api/cases/{cid}/documents").json()[0]["name"]
    r = client.get(f"/api/cases/{cid}/files/{name}")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert r.headers["content-disposition"] == "inline" and "default-src 'none'" in r.headers["content-security-policy"]
    for bad in ("..%2Fcase.json", "nope.pdf", "case.json"):
        assert client.get(f"/api/cases/{cid}/files/{bad}").status_code == 404
    assert client.get(f"/api/cases/c-00000000/files/{name}").status_code == 404


def test_ui_has_every_screen_and_escapes_text():
    html = (ROOT / "precheck/ui/index.html").read_text()
    for marker in ("casesView", "newCaseView", "policiesView", "policyView", "caseView", "openDoc", "Re-run review", "Needs your attention", "Process outputs"):
        assert marker in html
    assert ".innerHTML" not in html and "insertAdjacentHTML" not in html  # text is inserted via textContent only


def test_reset_removes_everything_after_confirmation(client):
    cid = new_case(client)
    wait(client, cid)
    Path(".cache/docs").mkdir(parents=True, exist_ok=True)
    Path(".cache/docs/x.json").write_text("{}")
    assert client.post("/api/reset", json={}).status_code == 400
    assert client.get(f"/api/cases/{cid}").status_code == 200  # nothing removed without the confirmation
    cs._running.add("c-deadbeef")
    assert client.post("/api/reset", json={"confirm": "RESET"}).status_code == 409
    cs._running.discard("c-deadbeef")
    r = client.post("/api/reset", json={"confirm": "RESET"}).json()
    assert r["cases"] == 1 and r["policies"] == 1
    assert client.get("/api/cases").json() == [] and client.get("/api/policies").json() == []
    assert not Path(".cache").exists()
    assert client.get("/api/usage").json()["total"]["calls"] == 0


def test_stage_outputs_endpoint_and_rerun_clears_them(client):
    cid = new_case(client)
    wait(client, cid)
    d = client.get(f"/api/cases/{cid}/stages").json()
    assert [s["stage"] for s in d["stages"]] == ["ingest", "policy", "doc_review", "extraction", "form", "rules", "export", "report"]
    assert all(s["status"] == "done" for s in d["stages"])
    by = {s["stage"]: s["summary"] for s in d["stages"]}
    assert by["policy"]["how"] == "saved policy" and len(by["ingest"]["files"]) == 8
    assert client.get("/api/cases/c-00000000/stages").status_code == 404
    cs.case_dir(cid).joinpath("stages.json").write_text('{"stages": [{"stage": "x"}]}')
    appmod.app.state.runner = dead
    client.post(f"/api/cases/{cid}/rerun")
    wait(client, cid)
    assert "x" not in [s["stage"] for s in client.get(f"/api/cases/{cid}/stages").json()["stages"]]


def test_api_responses_are_always_revalidated(client):
    """A quick re-run replaces results.json in place; a cached copy would show the old review on the case page."""
    cid = new_case(client)
    wait(client, cid)
    for path in (f"/api/cases/{cid}", f"/api/cases/{cid}/results", f"/api/cases/{cid}/stages", "/api/cases"):
        assert client.get(path).headers["cache-control"] == "no-cache", path
