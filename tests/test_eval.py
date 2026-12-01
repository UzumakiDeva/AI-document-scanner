import copy, glob, json
from evals.score import score_case

KEYS = sorted(glob.glob("starter_kit/practice_answer_keys/*.json"))


def test_key_scores_perfectly_against_itself():
    assert KEYS
    for f in KEYS:
        k = json.load(open(f))
        r = score_case(k, k)
        assert not r["errors"], (f, r["errors"])
        assert all(a == b for a, b in r["sections"].values())
        assert r["sources"][0] == r["sources"][1] and r["confident_wrong"] == 0


def test_also_acceptable_is_honoured():
    k = json.load(open("starter_kit/practice_answer_keys/PK-07.json"))
    r = copy.deepcopy(k)
    r["policy_results"][0]["result"] = "needs_review"
    assert not [e for e in score_case(r, k)["errors"] if "policy_results" in e]


def test_confident_wrong_and_missing_source_detected():
    k = json.load(open("starter_kit/practice_answer_keys/PK-05.json"))
    r = copy.deepcopy(k)
    for p in r["policy_results"]:
        if p["rule_id"] == "EL-05":
            p["result"] = "satisfied"; p["values"] = []
    s = score_case(r, k)
    assert s["confident_wrong"] == 1 and s["sources"][0] < s["sources"][1]
    assert any("EL-05" in e for e in s["errors"])
