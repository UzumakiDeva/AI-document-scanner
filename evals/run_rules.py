"""Full offline-cacheable run through the rules; scores policy_results (result, cited sources) vs keys.
Usage: python -m evals.run_rules [PK-01 ...]"""
import json, sys
from pathlib import Path
from evals.score import _ok
from precheck.agents.doc_review import review_pack
from precheck.agents.extraction import extract
from precheck.agents.ingest import ingest_pack
from precheck.agents.rules import run as rules_run
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec

KIT = Path("starter_kit")
SPEC = PolicySpec.model_validate_json(Path("evals/golden/policy_v1_spec.json").read_text())


def main(packs):
    packs = packs or sorted(p.name for p in (KIT / "practice_packs").glob("PK-*"))
    ok = tot = src_ok = src_tot = wrong = 0
    for pk in packs:
        folder = KIT / "practice_packs" / pk
        docs, led = ingest_pack(folder), Ledger()
        revs = review_pack(docs, folder, led)
        store = extract(SPEC, revs, docs, folder, led)
        got = {r.rule_id: r for r in rules_run(SPEC, store)}
        key = json.load(open(KIT / "practice_answer_keys" / f"{pk}.json"))
        for k in key["policy_results"]:
            g = got[k["rule_id"]]; tot += 1
            good = _ok("result", g.result, k); ok += good
            if not good:
                print(" ", pk, k["rule_id"], g.result, "want", k["result"], "|", g.reason)
                wrong += g.result != "needs_review"
            if good and k["calculation"] and g.calculation != k["calculation"]:
                print("  calc differs", pk, k["rule_id"], repr(g.calculation), "want", repr(k["calculation"]))
            cited = {(v.source.file, v.source.page) for v in g.values}
            for v in k["values"]:
                src_tot += 1; src_ok += (v["source"]["file"], v["source"]["page"]) in cited
                if (v["source"]["file"], v["source"]["page"]) not in cited:
                    print("  source not cited", pk, k["rule_id"], v["name"], v["source"])
    print(f"policy_results {ok}/{tot}  sources cited {src_ok}/{src_tot}  confident_wrong={wrong}")


if __name__ == "__main__":
    main(sys.argv[1:])
