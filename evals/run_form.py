"""Run ingest -> review -> extraction -> form agent; score application_form + required_documents.
Usage: python -m evals.run_form [PK-01 ...]"""
import json, sys
from pathlib import Path
from evals.score import _ok
from precheck.agents.doc_review import review_pack
from precheck.agents.extraction import extract
from precheck.agents.form import run as form_run
from precheck.agents.ingest import ingest_pack
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec

KIT = Path("starter_kit")
SPEC = PolicySpec.model_validate_json(Path("evals/golden/policy_v1_spec.json").read_text())


def main(packs):
    packs = packs or sorted(p.name for p in (KIT / "practice_packs").glob("PK-*"))
    ok = tot = 0
    for pk in packs:
        folder = KIT / "practice_packs" / pk
        docs = ingest_pack(folder); led = Ledger()
        revs = review_pack(docs, folder, led)
        store = extract(SPEC, revs, docs, folder, led)
        form, rds = form_run(SPEC, revs, store, docs)
        key = json.load(open(KIT / "practice_answer_keys" / f"{pk}.json"))
        tot += 1; ok += form.complete == key["application_form"]["complete"] and form.file == key["application_form"]["file"]
        for f in key["application_form"]["fields"]:
            g = next(x for x in form.fields if x.id == f["id"]); tot += 1
            good = _ok("status", g.status, f) and g.source.page == f["source"]["page"] and (g.value == f["value"] or isinstance(g.value, float) and abs(g.value - f["value"]) < .005)
            ok += good
            if not good: print(" ", pk, f["id"], g, "want", f)
        for k in key["required_documents"]:
            g = next(x for x in rds if x.id == k["id"])
            for fld in ("status", "satisfied_by"):
                tot += 1
                good = _ok(fld, getattr(g, fld), k); ok += good
                if not good: print(" ", pk, k["id"], fld, getattr(g, fld), "want", k[fld], "|", g.reason)
    print(f"form+required_documents {ok}/{tot}")


if __name__ == "__main__":
    main(sys.argv[1:])
