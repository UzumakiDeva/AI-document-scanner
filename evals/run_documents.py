"""Run the doc-review agent on practice packs and score only the `documents` section.
Usage: python -m evals.run_documents [PK-01 PK-02 ...]   (default: all)"""
import json, sys
from pathlib import Path
from evals.score import SECTIONS, _index, _ok
from precheck.agents.doc_review import run
from precheck.core.llm import Ledger

KIT = Path("starter_kit")


def main(packs):
    packs = packs or sorted(p.name for p in (KIT / "practice_packs").glob("PK-*"))
    ok = tot = 0
    led = Ledger()
    for pk in packs:
        reviews = run(KIT / "practice_packs" / pk, led)
        key = _index(json.load(open(KIT / "practice_answer_keys" / f"{pk}.json")), "documents")
        got = {r.result.file: r.result.model_dump() for r in reviews}
        for f, k in key.items():
            for fld in SECTIONS["documents"][1]:
                tot += 1
                if f in got and _ok(fld, got[f][fld], k):
                    ok += 1
                else:
                    print(f"  {pk} {f}.{fld}: got {got.get(f, {}).get(fld)!r} want {k[fld]!r}")
        print(pk, "methods:", {m: sum(r.method == m for r in reviews) for m in ("text", "llm_text", "vision")})
    print(f"documents {ok}/{tot}  llm_calls={led.calls} tokens_in={led.input_tokens} out={led.output_tokens}")


if __name__ == "__main__":
    main(sys.argv[1:])
