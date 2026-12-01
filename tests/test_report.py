import json
import re
from pathlib import Path

from precheck.agents.report import labels_from_spec, render
from precheck.core.policy_spec import PolicySpec

KEYS = sorted(Path("starter_kit/practice_answer_keys").glob("*.json"))
SPEC = PolicySpec.model_validate_json(Path("evals/golden/policy_v1_spec.json").read_text())


def text(h):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))


def test_report_contains_every_result_and_matches_counts():
    for f in KEYS:
        r = json.load(open(f))
        t = text(render(r, labels_from_spec(SPEC)))
        for p in r["policy_results"]:
            assert p["rule_id"] in t
            for v in p["values"]:
                assert v["source"]["file"] in t and f"page {v['source']['page']}" in t
        for d in r["documents"]:
            assert d["file"] in t
        assert len(re.findall(r"✗ Not satisfied", text(render(r)))) >= 0
        s = r["summary"]
        h = render(r)
        # counts shown on the cards equal the summary; the rule section lists each non-satisfied rule once as a chip
        assert h.count("✗ Not satisfied") == s["rules_not_satisfied"] * 2  # attention table + rule card
        assert h.count("? Needs review") == s["rules_needs_review"] * 2


def test_calculations_reasons_and_no_decision_language():
    r = json.load(open("starter_kit/practice_answer_keys/PK-05.json"))
    h = render(r)
    assert "(1760.00 + 1760.00 + 1760.00) / 3 = 1760.00" in h and "Average 1760.00 is below 2000.00" in h
    assert "does not approve or decline" in h and "recommend" not in h.lower()


def test_html_is_escaped():
    r = json.load(open("starter_kit/practice_answer_keys/PK-01.json"))
    r["documents"][0]["issuer"] = "<script>alert(1)</script>"
    assert "<script>" not in render(r) and "&lt;script&gt;" in render(r)


def test_clean_pack_says_nothing_to_flag():
    r = json.load(open("starter_kit/practice_answer_keys/PK-01.json"))
    assert "Nothing to flag" in render(r)
