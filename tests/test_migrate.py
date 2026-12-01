import json
from pathlib import Path

from precheck import migrate
from precheck.agents import policy as policy_agent
from precheck.core import case_store as cs
from precheck.core import policy_library as lib
from precheck.core.policy_spec import PolicySpec

ROOT = Path.cwd()
SPEC_JSON = (ROOT / "evals/golden/policy_v1_spec.json").read_text()
POLICY = ROOT / "starter_kit/policy_v1.pdf"
PACK = ROOT / "starter_kit/practice_packs/PK-03"


def legacy(cid, with_pack=True, state="completed"):
    import shutil
    d = Path("out/cases") / cid
    d.mkdir(parents=True)
    (d / "status.json").write_text(json.dumps({"case_id": cid, "state": state}))
    if with_pack:
        shutil.copytree(PACK, Path("out/uploads") / cid / "pack")
        shutil.copy(POLICY, Path("out/uploads") / cid / "policy.pdf")


def test_migrates_cases_sharing_one_saved_policy(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cache = Path(".cache/policy"); cache.mkdir(parents=True)
    h = policy_agent.policy_hash(policy_agent.policy_text(POLICY))
    (cache / f"{h}.json").write_text(SPEC_JSON)
    legacy("c-aaaaaaaa"); legacy("c-bbbbbbbb")
    ok, bad = migrate.migrate("Harbourline policy")
    assert sorted(ok) == ["c-aaaaaaaa", "c-bbbbbbbb"] and bad == []
    pols = lib.list_policies("published")
    assert len(pols) == 1 and pols[0]["name"] == "Harbourline policy" and pols[0]["in_use"] == 2
    rows = {r["id"]: r for r in cs.list_cases()}
    assert rows["c-aaaaaaaa"]["files"] == 8 and rows["c-aaaaaaaa"]["policy"]["version"] == 1
    assert migrate.migrate() == ([], [])  # idempotent


def test_skips_what_cannot_be_migrated_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    legacy("c-cccccccc", with_pack=False)
    legacy("c-dddddddd")  # policy compiled spec is not cached: no model call is made
    legacy("c-eeeeeeee", state="processing")
    ok, bad = migrate.migrate()
    assert ok == [] and {n for n, _ in bad} == {"c-cccccccc", "c-dddddddd", "c-eeeeeeee"}
    assert not list(Path("out/cases").glob("c-*/case.json")) and lib.list_policies() == []
