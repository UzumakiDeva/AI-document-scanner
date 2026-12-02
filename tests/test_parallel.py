"""Parallel per-file stages: same results as sequential, exact accounting under threads, real speed-up."""
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace as U

import pytest

from precheck.agents.orchestrator import read_status, run_case
from precheck.core import parallel
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec

ROOT = Path.cwd()
PACKS = ROOT / "starter_kit/practice_packs"
SPEC0 = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())


def spec_with_pay_date() -> PolicySpec:
    spec = SPEC0.model_copy(deep=True)
    spec.facts.append(type(spec.facts[0])(id="pay_date", description="Pay date", from_docs=["payslip"],
                                          type="date", per_period=True))
    spec.rules[4].facts.append("pay_date")  # forces one model reading per payslip
    return spec


def fakes(delay=0.0, agents=None):
    """Model stand-ins that record usage like the real wrapper and answer from their input only."""
    def done(kw, answer):
        time.sleep(delay)
        if agents is not None:
            agents.append(kw["agent"])
        kw["ledger"].add(kw["agent"], U(input_tokens=len(kw["user"]), output_tokens=5, cache_read_input_tokens=0,
                                        cache_creation_input_tokens=0), kw["model"])
        return answer

    def llm(**kw):
        if kw["agent"] == "extraction":
            return done(kw, {"facts": {"pay_date": {"value": "2026-07-28", "page": 1}}})
        return done(kw, {"type": "other", "person_name": "Someone", "date_or_period": None, "issuer": None,
                         "legible": "yes", "extra": {}})

    def vision(**kw):
        return done(kw, {"type": "photo_id", "person_name": "Daniel Mercer", "date_or_period": "2031-02-10",
                         "issuer": "X", "legible": "yes", "extra": {"date_of_birth": "1989-03-14"}})
    return llm, vision


@pytest.fixture(autouse=True)
def in_tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def run(workers, pack="PK-01", delay=0.0, cid="p1"):
    llm, vision = fakes(delay)
    t = time.time()
    run_case(PACKS / pack, spec=spec_with_pay_date(), case_id=cid, llm=llm, vision=vision, max_calls=None)
    return time.time() - t


# ---- the helper ---------------------------------------------------------------------------------
def test_pmap_keeps_input_order_whatever_finishes_first():
    out = parallel.pmap(lambda i: (time.sleep(0.05 * (5 - i)), i)[1], list(range(5)), workers=5)
    assert out == [0, 1, 2, 3, 4]


def test_pmap_raises_the_first_failure_in_input_order():
    def f(i):
        if i in (1, 3):
            raise ValueError(i)
        return i
    with pytest.raises(ValueError, match="1"):
        parallel.pmap(f, [0, 1, 2, 3], workers=4)


def test_one_worker_means_no_threads():
    seen = set()
    parallel.pmap(lambda i: seen.add(threading.get_ident()), [1, 2, 3], workers=1)
    assert seen == {threading.get_ident()}


def test_worker_cap_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("PRECHECK_MAX_PARALLEL", "2")
    peak, now, lock = [0], [0], threading.Lock()

    def f(_):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(0.05)
        with lock:
            now[0] -= 1
    parallel.pmap(f, list(range(8)))
    assert peak[0] == 2
    monkeypatch.setenv("PRECHECK_MAX_PARALLEL", "junk")
    assert parallel.max_workers() == 4


# ---- the ledger under threads ---------------------------------------------------------------------
def test_ledger_counts_are_exact_and_each_thread_sees_only_its_own_events():
    led, mine = Ledger(), {}

    def work(i):
        with led.collect() as ev:
            for _ in range(50):
                led.add(f"a{i}", U(input_tokens=2, output_tokens=1), "m")
        mine[i] = list(ev)

    parallel.pmap(work, list(range(8)), workers=8)
    assert led.calls == 400 and led.input_tokens == 800 and led.output_tokens == 400 and len(led.events) == 400
    assert all(len(v) == 50 and {e["agent"] for e in v} == {f"a{i}"} for i, v in mine.items())
    assert sum(a["calls"] for a in led.by_agent.values()) == 400


# ---- the pipeline ---------------------------------------------------------------------------------
def snapshot(cid="p1"):
    d = Path("out/cases") / cid
    ev = sorted((json.loads(l) for l in (d / "usage.jsonl").read_text().splitlines() if not json.loads(l).get("marker")),
                key=lambda e: json.dumps({k: v for k, v in e.items() if k not in ("run", "ts")}, sort_keys=True))
    ev = [{k: v for k, v in e.items() if k not in ("run", "ts")} for e in ev]
    side = {p.name: p.read_text() for p in sorted(Path(".cache").rglob("*.usage.json"))}
    return {"results": (d / "results.json").read_text(), "report": (d / "report.html").read_text(),
            "events": ev, "sidecars": side}


@pytest.mark.parametrize("pack", ["PK-01", "PK-02"])
def test_parallel_gives_the_same_case_costs_and_cache_as_sequential(pack, tmp_path, monkeypatch):
    snaps = {}
    for workers in ("1", "4"):
        d = tmp_path / f"w{workers}"
        d.mkdir()
        monkeypatch.chdir(d)
        monkeypatch.setenv("PRECHECK_MAX_PARALLEL", workers)
        run(workers, pack)
        assert read_status("p1")["state"] == "completed"
        snaps[workers] = snapshot()
    assert snaps["1"]["events"], "the fakes were never called: the test would prove nothing"
    assert snaps["4"] == snaps["1"]  # results, report, every call's cost, and each reading's saved cost


def test_parallel_run_is_faster_when_model_calls_are_slow(tmp_path, monkeypatch):
    times = {}
    for workers in ("1", "4"):
        d = tmp_path / f"t{workers}"
        d.mkdir()
        monkeypatch.chdir(d)
        monkeypatch.setenv("PRECHECK_MAX_PARALLEL", workers)
        times[workers] = run(workers, "PK-01", delay=0.25)
    llm_calls = len(snapshot()["events"])
    assert llm_calls >= 4  # enough independent readings for the comparison to mean something
    assert times["4"] < times["1"] * 0.7, times


def test_budget_is_never_exceeded_under_parallel_work(monkeypatch):
    monkeypatch.setenv("PRECHECK_MAX_PARALLEL", "4")
    agents = []
    llm, vision = fakes(0.05, agents)
    run_case(PACKS / "PK-01", spec=spec_with_pay_date(), case_id="b1", llm=llm, vision=vision, max_calls=2)
    st = read_status("b1")
    assert len(agents) == 2 and any("budget" in w.lower() for w in st["warnings"])
