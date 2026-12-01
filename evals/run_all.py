"""Full pipeline on practice packs (live model for scans), scored with evals.score.
Usage: python -m evals.run_all [PK-01 ...]"""
import json, sys, time
from pathlib import Path
from evals.score import score_case, fmt
from precheck.agents.orchestrator import run_case

KIT = Path("starter_kit")


def main(packs):
    packs = packs or sorted(p.name for p in (KIT / "practice_packs").glob("PK-*"))
    tot, errs, cw, calls = {}, 0, 0, 0
    for pk in packs:
        t = time.time()
        case = run_case(KIT / "practice_packs" / pk, KIT / "policy_v1.pdf", case_id=pk, out=Path("out/eval"))
        r = score_case(json.loads(case.model_dump_json()), json.load(open(KIT / "practice_answer_keys" / f"{pk}.json")))
        st = json.load(open(f"out/eval/{pk}/status.json"))
        calls += st["cost"]["llm_calls"]
        print(fmt(pk, r), f"{time.time() - t:.0f}s calls={st['cost']['llm_calls']}")
        for e in r["errors"]: print("   -", e)
        for s, (a, b) in r["sections"].items():
            x = tot.setdefault(s, [0, 0]); x[0] += a; x[1] += b
        cw += r["confident_wrong"]
    print("TOTAL " + " ".join(f"{s}={a}/{b}" for s, (a, b) in tot.items()), f"confident_wrong={cw} llm_calls={calls}")


if __name__ == "__main__":
    main(sys.argv[1:])
