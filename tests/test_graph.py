"""The LangGraph engine: same results as the legacy loop, stage order, resume after a failure."""
import json
import sqlite3
from pathlib import Path

import pytest

from precheck.agents import orchestrator
from precheck.agents.orchestrator import CaseFailed, read_status, run_case
from precheck.core.policy_spec import PolicySpec
from precheck.graph import build as gbuild
from precheck.graph import nodes

ROOT = Path.cwd()
PACKS = ROOT / "starter_kit/practice_packs"
SPEC = PolicySpec.model_validate_json((ROOT / "evals/golden/policy_v1_spec.json").read_text())
STAGES = ["ingest", "policy", "doc_review", "extraction", "form", "rules", "export", "report"]


def scan(**kw):
    return {"type": "photo_id", "person_name": "Owen Hartley", "date_or_period": "2033-01-19",
            "issuer": "National Identity Registry", "legible": "yes", "extra": {"date_of_birth": "1990-01-01"}}


def empty(**kw):
    return {}


def boom(**kw):
    raise RuntimeError("not logged in")


@pytest.fixture(autouse=True)
def in_tmp(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # isolates .cache and out/
    return tmp_path


def run(pack="PK-03", cid="g1", **kw):
    return run_case(PACKS / pack, spec=SPEC, case_id=cid, vision=kw.pop("vision", scan),
                    llm=kw.pop("llm", empty), **kw)


def checkpoint_rows(cid="g1") -> int:
    p = Path("out/cases") / cid / "checkpoints.sqlite"
    if not p.exists():
        return 0
    with sqlite3.connect(p) as c:
        return c.execute("select count(*) from checkpoints").fetchone()[0]


def test_graph_has_the_pipeline_stages_in_order():
    g = gbuild.build().get_graph()
    order = [n for n in g.nodes if n not in ("__start__", "__end__")]
    assert order == STAGES
    assert [(e.source, e.target) for e in g.edges][0] == ("__start__", "ingest")


@pytest.mark.parametrize("pack", ["PK-01", "PK-03"])
def test_graph_gives_the_same_results_as_the_legacy_engine(pack, tmp_path, monkeypatch):
    outs = {}
    for engine in ("legacy", "graph"):
        d = tmp_path / engine
        d.mkdir()
        monkeypatch.chdir(d)
        monkeypatch.setenv("PRECHECK_ENGINE", engine)
        run(pack, "same")
        outs[engine] = {f: (d / "out/cases/same" / f).read_text() for f in ("results.json", "report.html")}
        assert read_status("same")["state"] == "completed"
        stages = json.loads((d / "out/cases/same/stages.json").read_text())["stages"]
        assert [s["stage"] for s in stages] == STAGES and all(s["status"] == "done" for s in stages)
    assert outs["graph"] == outs["legacy"]


def test_completed_run_leaves_no_checkpoint():
    run()
    assert checkpoint_rows() == 0


def test_a_failed_run_resumes_at_the_failed_stage(monkeypatch):
    seen = {"ingest": 0, "rules": 0}
    real_ingest, real_rules = nodes.ingest.ingest_pack, nodes.rules.run

    def ingest_spy(*a, **k):
        seen["ingest"] += 1
        return real_ingest(*a, **k)

    def rules_once_broken(*a, **k):
        seen["rules"] += 1
        if seen["rules"] == 1:
            raise ValueError("disk hiccup")
        return real_rules(*a, **k)

    monkeypatch.setattr(nodes.ingest, "ingest_pack", ingest_spy)
    monkeypatch.setattr(nodes.rules, "run", rules_once_broken)

    with pytest.raises(ValueError):
        run()
    st = read_status("g1")
    assert st["state"] == "failed" and "disk hiccup" in st["error"]
    assert checkpoint_rows() > 0  # what finished is kept
    first = json.load(open("out/cases/g1/stages.json"))["stages"]
    assert [s["stage"] for s in first][-1] == "rules" and first[-1]["status"] == "failed"

    case = run()  # same pack, same policy: continues at "rules"
    assert seen == {"ingest": 1, "rules": 2}  # ingest was NOT redone
    st = read_status("g1")
    assert st["state"] == "completed" and st["stages_done"][:5] == STAGES[:5]
    stages = json.load(open("out/cases/g1/stages.json"))["stages"]
    assert [s["stage"] for s in stages] == STAGES and all(s["status"] == "done" for s in stages)
    assert case.case_id == "g1" and checkpoint_rows() == 0


def test_a_different_pack_does_not_resume_an_old_checkpoint(monkeypatch):
    calls = []
    real = nodes.ingest.ingest_pack
    monkeypatch.setattr(nodes.ingest, "ingest_pack", lambda *a, **k: (calls.append(a[0]), real(*a, **k))[1])
    real_rules = nodes.rules.run
    state = {"fail": True}

    def flaky(*a, **k):
        if state["fail"]:
            raise ValueError("x")
        return real_rules(*a, **k)

    monkeypatch.setattr(nodes.rules, "run", flaky)
    with pytest.raises(ValueError):
        run("PK-03")
    state["fail"] = False
    run("PK-01")  # same case id, other documents: starts over
    assert [Path(c).name for c in calls] == ["PK-03", "PK-01"]


def test_model_unreachable_is_not_resumed(monkeypatch):
    calls = []
    real = nodes.ingest.ingest_pack
    monkeypatch.setattr(nodes.ingest, "ingest_pack", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    with pytest.raises(CaseFailed, match="could not be reached"):
        run(vision=boom, llm=boom)
    assert checkpoint_rows() == 0  # its earlier readings were empty answers: nothing to continue from
    run()
    assert len(calls) == 2  # the retry started from the beginning
    assert read_status("g1")["state"] == "completed"


def test_failure_modes_keep_their_messages():
    with pytest.raises(CaseFailed, match="No policy supplied"):
        run_case(PACKS / "PK-03", None, case_id="g2", vision=scan, llm=empty)
    assert read_status("g2")["error"] == "No policy supplied"
    empty_dir = Path("empty")
    empty_dir.mkdir()
    with pytest.raises(CaseFailed, match="no PDF"):
        run_case(empty_dir, spec=SPEC, case_id="g3")


def test_legacy_engine_is_still_available(monkeypatch):
    monkeypatch.setenv("PRECHECK_ENGINE", "legacy")
    run()
    assert read_status("g1")["state"] == "completed" and checkpoint_rows() == 0
    assert hasattr(orchestrator, "run_case_legacy")
