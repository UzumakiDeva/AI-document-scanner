"""Run ingest -> doc review -> extraction on practice packs; compare extracted facts and form
fields with the answer keys (values + page). Usage: python -m evals.run_facts [PK-01 ...]"""
import json, re, sys
from pathlib import Path
from precheck.agents.doc_review import review_pack
from precheck.agents.extraction import extract
from precheck.agents.ingest import ingest_pack
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec

KIT = Path("starter_kit")
SPEC = PolicySpec.model_validate_json(Path("evals/golden/policy_v1_spec.json").read_text())
ALIAS = {"date_of_birth": "date_of_birth", "date_of_birth_on_id": "date_of_birth_on_id"}


def base(name):  # net_pay_2026_07 -> (net_pay, 2026-07)
    m = re.match(r"(.+)_(\d{4})_(\d{2})$", name)
    return (m[1], f"{m[2]}-{m[3]}") if m else (name, None)


def close(a, b):
    try:
        return abs(float(a) - float(b)) < 0.005
    except (TypeError, ValueError):
        return str(a) == str(b)


def main(packs):
    packs = packs or sorted(p.name for p in (KIT / "practice_packs").glob("PK-*"))
    led, ok, tot = Ledger(), 0, 0
    for pk in packs:
        folder = KIT / "practice_packs" / pk
        docs = ingest_pack(folder)
        revs = review_pack(docs, folder, led)
        store = extract(SPEC, revs, docs, folder, led)
        key = json.load(open(KIT / "practice_answer_keys" / f"{pk}.json"))
        for r in key["policy_results"]:
            for v in r["values"]:
                n, per = base(v["name"])
                if n in ("average_net_monthly_pay",):
                    continue
                tot += 1
                hit = [f for f in store.get(n, per) if f.source.file == v["source"]["file"]
                       and f.source.page == v["source"]["page"] and close(f.value, v["value"])]
                if hit:
                    ok += 1
                else:
                    print(f"  {pk} {r['rule_id']} {v['name']}: want {v['value']!r} @{v['source']['file']}:{v['source']['page']}"
                          f" got {[(f.value, f.source.file, f.source.page) for f in store.get(n, per)]}")
        for f in key["application_form"]["fields"]:
            tot += 1
            rf = store.form.get(f["id"])
            if rf and rf.status == f["status"] and close(rf.value, f["value"]) and rf.page == f["source"]["page"]:
                ok += 1
            else:
                print(f"  {pk} {f['id']}: want {f['status']}/{f['value']!r}@{f['source']['page']} got {rf}")
        print(pk, "llm extraction files:", store.llm_files)
    print(f"facts+form {ok}/{tot} llm_calls={led.calls}")


if __name__ == "__main__":
    main(sys.argv[1:])
