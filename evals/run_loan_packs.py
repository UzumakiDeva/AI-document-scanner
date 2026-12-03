"""Run the loan packs against their policies (live model) and compare with expected.json.

    PYTHONPATH=. .venv/bin/python -m evals.run_loan_packs home      # one loan; run the four in parallel processes
The policy is compiled once (cached) and, as when a person saves it in the app, flagged rules are confirmed."""
import json, sys, time
from pathlib import Path
from precheck.agents import policy as pa
from precheck.agents.orchestrator import run_case

ROOT = Path("loan_tests")
POL = {"home": "home_loan_policy_v1.pdf", "education": "education_loan_policy_v2.pdf",
       "gold": "gold_loan_policy_v1.pdf", "business": "business_loan_policy_v1.pdf", "family": "family_loan_policy_v1.pdf"}


def compare(res: dict, exp: dict) -> list[str]:
    miss = []
    s = res["summary"]
    if s["form_complete"] != exp["form_complete"]:
        miss.append(f"form_complete {s['form_complete']} (expected {exp['form_complete']})")
    rd = {r["id"]: r["status"] for r in res["required_documents"]}
    for k, v in exp["rd"].items():
        if rd.get(k) != v:
            miss.append(f"{k} {rd.get(k)} (expected {v})")
    pr = {r["rule_id"]: r["result"] for r in res["policy_results"]}
    for k, v in exp["rules"].items():
        if pr.get(k) != v:
            miss.append(f"{k} {pr.get(k)} (expected {v})")
    if exp.get("not_relevant") is not None and s["not_relevant"] != exp["not_relevant"]:
        miss.append(f"not_relevant {s['not_relevant']} (expected {exp['not_relevant']})")
    return miss


def main(loan: str, only: list[str]):
    spec = pa.compile_policy(pa.policy_text(ROOT / "policies" / POL[loan]), verify=True)
    for r in spec.rules:
        r.review_note = None
    rows = []
    for exp_file in sorted((ROOT / "expected" / loan).glob("*.json")):
        meta = json.loads(exp_file.read_text())
        name = meta["pack"]
        if only and not any(name.startswith(o) for o in only):
            continue
        t = time.time()
        try:
            case = run_case(ROOT / "packs" / loan / name, ROOT / "policies" / POL[loan], case_id=name, spec=spec,
                            out=ROOT / "out" / "cases", max_calls=150)
            res = json.loads(case.model_dump_json())
            st = json.load(open(ROOT / "out" / "cases" / name / "status.json"))
            miss = compare(res, meta["expected"])
            rows.append({"pack": name, "mismatches": miss, "secs": round(time.time() - t), "calls": st["cost"]["llm_calls"],
                         "warnings": st.get("warnings", []), "summary": res["summary"]})
            print(f"{name}: {'OK' if not miss else 'DIFF'} {miss} ({time.time()-t:.0f}s, {st['cost']['llm_calls']} calls)", flush=True)
        except Exception as e:
            rows.append({"pack": name, "error": f"{type(e).__name__}: {e}"})
            print(f"{name}: ERROR {type(e).__name__}: {e}", flush=True)
    (ROOT / "out" / f"run_{loan}.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
