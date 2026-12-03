import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.support.model import models
from precheck.agents import orchestrator
from precheck.api import app as appmod
from precheck.core import usage
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec

ROOT = Path.cwd()
PACK = ROOT / "starter_kit/practice_packs/PK-03"
POLICY = ROOT / "starter_kit/policy_v1.pdf"
SPEC = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())


class U:  # a usage object as the SDK reports it
    def __init__(self, i, o, c=0, cc=0):
        self.input_tokens, self.output_tokens, self.cache_read_input_tokens, self.cache_creation_input_tokens = i, o, c, cc


def test_ledger_records_model_cache_creation_and_failed_calls():
    led = Ledger()
    led.add("doc_review", U(10, 100, 5000, 300), "sonnet")
    led.add("extraction", U(4, 0), "haiku", ok=False)
    s = usage.summarize(led.events)
    assert (s["calls"], s["failed"], s["input"], s["output"], s["cache_read"], s["cache_creation"]) == (2, 1, 14, 100, 5000, 300)
    assert s["by_model"]["sonnet"]["output"] == 100 and s["by_model"]["haiku"]["failed"] == 1
    assert s["by_stage"]["doc_review"]["calls"] == 1


def scan_runner(pack, *, case_id, spec, out):
    def vision(**kw):
        return {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19",
                "issuer": "National Identity Registry", "legible": "yes", "extra": {"date_of_birth": "1990-01-01"}}
    return orchestrator.run_case(pack, None, case_id=case_id, spec=spec, out=out, **models(vision))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def compiler(text, ledger=None):
        ledger.add("policy", U(50, 3000, 0, 7000), "claude-sonnet-5-5")
        return SPEC
    appmod.app.state.policy_compiler = compiler
    appmod.app.state.runner = scan_runner
    c = TestClient(appmod.app)
    yield c
    appmod.app.state.runner = appmod._default_runner
    appmod.app.state.policy_compiler = None


def upload_policy(c):
    r = c.post("/api/policies", data={"name": "P"}, files={"file": ("p.pdf", POLICY.read_bytes(), "application/pdf")})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    c.post(f"/api/policies/{pid}/publish")
    return pid


def make_case(c, pid):
    fs = [("files", (p.name, p.read_bytes(), "application/pdf")) for p in sorted(PACK.glob("*.pdf"))]
    cid = c.post("/api/cases", data={"name": "n", "policy_id": pid}, files=fs).json()["id"]
    wait(c, cid)
    return cid


def wait(c, cid):
    for _ in range(100):
        if c.get(f"/api/cases/{cid}").json()["state"] != "processing":
            return
        time.sleep(0.1)
    raise AssertionError("timeout")


def test_policy_usage_is_recorded_at_upload(client):
    pid = upload_policy(client)
    u = client.get(f"/api/policies/{pid}").json()["usage"]
    assert (u["calls"], u["input"], u["output"], u["cache_creation"]) == (1, 50, 3000, 7000)
    assert u["by_model"] == {"claude-sonnet-5-5": {**u["by_model"]["claude-sonnet-5-5"]}} and u["by_stage"]["policy"]["calls"] == 1
    assert client.get("/api/policies").json()[0]["usage"]["output"] == 3000


def test_case_usage_last_run_and_lifetime_grow_with_reruns(client):
    cid = make_case(client, upload_policy(client))
    u1 = client.get(f"/api/cases/{cid}").json()["usage"]
    assert u1["runs"] == 1 and u1["last_run"]["calls"] > 0 and u1["lifetime"] == u1["last_run"]
    assert sum(m["output"] for m in u1["last_run"]["by_model"].values()) == 200 * u1["last_run"]["calls"]
    client.post(f"/api/cases/{cid}/rerun")
    wait(client, cid)
    u2 = client.get(f"/api/cases/{cid}").json()["usage"]
    assert u2["runs"] == 2
    assert u2["last_run"]["calls"] == 0                                # the re-run was served from cache: cost 0
    assert u2["last_run"]["reused"] > 0                                # ...and the page can say why it was free
    n = u2["last_run"]["reused"]   # every reading served from the cache says what it originally cost (two identical files share one)
    assert (u2["last_run"]["saved"]["output"], u2["last_run"]["saved"]["input"], u2["last_run"]["saved"]["calls"]) == (200 * n, 8 * n, n)
    assert u2["last_run"]["saved"]["unknown"] == 0
    assert {k: u2["lifetime"][k] for k in ("calls", "input", "output")} == {k: u1["lifetime"][k] for k in ("calls", "input", "output")}
    import shutil
    shutil.rmtree(".cache")                                            # forget the readings: the next run pays again
    client.post(f"/api/cases/{cid}/rerun")
    wait(client, cid)
    u3 = client.get(f"/api/cases/{cid}").json()["usage"]
    assert u3["runs"] == 3 and u3["last_run"]["calls"] == u1["last_run"]["calls"]
    assert u3["lifetime"]["calls"] == 2 * u1["last_run"]["calls"]       # lifetime keeps growing


def test_overview_separates_policies_and_cases_and_drops_deleted_items(client):
    pid = upload_policy(client)
    cid = make_case(client, pid)
    o = client.get("/api/usage").json()
    case_calls = o["cases"][0]["usage"]["calls"]
    assert o["policies_total"]["calls"] == 1 and o["cases_total"]["calls"] == case_calls
    assert o["total"]["calls"] == 1 + case_calls and o["total"]["output"] == 3000 + 200 * case_calls
    client.delete(f"/api/cases/{cid}")
    o = client.get("/api/usage").json()
    assert o["cases"] == [] and o["total"]["calls"] == 1  # the case's usage went with the case
    client.delete(f"/api/policies/{pid}")
    assert client.get("/api/usage").json()["total"]["calls"] == 0
    assert not list(Path("out").rglob("usage*"))


def test_failed_run_still_records_its_calls(client):
    def failing(pack, *, case_id, spec, out):
        def vision(**kw):
            kw["ledger"].add(kw["agent"], U(5, 0), kw["model"], ok=False)
            raise RuntimeError("x")
        return orchestrator.run_case(pack, None, case_id=case_id, spec=spec, out=out, vision=vision,
                                     llm=lambda **k: (_ for _ in ()).throw(RuntimeError("x")))
    appmod.app.state.runner = failing
    cid = make_case(client, upload_policy(client))
    u = client.get(f"/api/cases/{cid}").json()
    assert u["state"] == "failed" and u["usage"]["lifetime"]["failed"] > 0


def test_reused_policy_reading_is_reported_not_hidden(client):
    from precheck.agents import policy as policy_agent
    from precheck.core import policy_library as lib
    led = Ledger()
    h = policy_agent.policy_hash(policy_agent.policy_text(POLICY))
    Path(".cache/policy").mkdir(parents=True)
    Path(f".cache/policy/{h}.json").write_text(SPEC.model_dump_json())
    appmod.app.state.policy_compiler = lambda text, ledger=None: policy_agent.compile_policy(text, ledger=ledger)
    pid = upload_policy(client)
    u = client.get(f"/api/policies/{pid}").json()["usage"]
    assert u["calls"] == 0 and u["reused"] == 1


def test_reuse_of_a_reading_without_recorded_cost_is_counted_as_unknown(client):
    cid = make_case(client, upload_policy(client))
    for f in Path(".cache").rglob("*.usage.json"):   # as for readings cached before costs were recorded
        f.unlink()
    client.post(f"/api/cases/{cid}/rerun")
    wait(client, cid)
    u = client.get(f"/api/cases/{cid}").json()["usage"]["last_run"]
    assert u["calls"] == 0 and u["reused"] > 0 and u["saved"]["unknown"] == u["reused"] and u["saved"]["output"] == 0


def test_policy_reuse_reports_original_compile_cost(client):
    from precheck.agents import policy as policy_agent
    def real_cache_compiler(text, ledger=None):
        # first call "compiles" (records 3000 output tokens); later calls hit the cache and report what it cost
        h = policy_agent.policy_hash(text)
        cache = Path(".cache/policy"); cache.mkdir(parents=True, exist_ok=True)
        if (cache / f"{h}.json").exists():
            return policy_agent.compile_policy(text, ledger=ledger)
        n0 = len(ledger.events)
        ledger.add("policy", U(50, 3000, 0, 7000), "claude-sonnet-5-5")
        (cache / f"{h}.json").write_text(SPEC.model_dump_json())
        usage.write_sidecar(cache / f"{h}.usage.json", ledger.events[n0:])
        return SPEC
    appmod.app.state.policy_compiler = real_cache_compiler
    p1 = upload_policy(client)
    assert client.get(f"/api/policies/{p1}").json()["usage"]["output"] == 3000
    client.delete(f"/api/policies/{p1}")
    p2 = upload_policy(client)
    u = client.get(f"/api/policies/{p2}").json()["usage"]
    assert u["calls"] == 0 and u["reused"] == 1 and u["saved"]["output"] == 3000 and u["saved"]["unknown"] == 0
