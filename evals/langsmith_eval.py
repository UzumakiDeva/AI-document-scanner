"""Run the pipeline over the LangSmith practice-pack dataset and score every pack as an experiment.

Per pack (feedback keys): accuracy overall and per section (documents, form_fields, required_documents,
policy_results, summary), source_traceability, confident_wrong (count; a wrong definitive answer costs more
than needs_review), and cost: llm_calls, input_tokens, output_tokens, reused_readings, tokens_saved_by_cache.
Scores come from evals/score.py, the same code `evals.run_all` uses.

Usage (uses the real model, so it costs tokens; needs your Claude login and LANGSMITH_API_KEY):
  python -m evals.langsmith_eval --prefix baseline
  python -m evals.langsmith_eval --prefix haiku-strong --no-cache     # after PRECHECK_MODEL_STRONG=... to compare tiers
  python -m evals.langsmith_eval --policy-pdf out/policy_v2.pdf --prefix policy-v2   # no accuracy scores (keys are for v1)

Compare experiments in LangSmith (Datasets -> precheck-practice-packs -> Experiments). SYNTHETIC DATA ONLY:
experiment outputs hold the full results.json, so only practice packs are accepted.
"""
import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from evals.langsmith_dataset import DATASET, KIT, PACK_RE
from evals.score import score_case

SECTIONS = ("documents", "form_fields", "required_documents", "policy_results", "summary")


def feedback(outputs: dict, key: dict, with_accuracy: bool = True) -> list[dict]:
    """LangSmith feedback rows ({key, score, comment}) for one pack. Pure: no network."""
    rows = []
    cost = outputs.get("_cost") or {}
    if with_accuracy:
        r = score_case(outputs, key)
        ok = sum(a for a, _ in r["sections"].values())
        total = sum(b for _, b in r["sections"].values())
        for s in SECTIONS:
            a, b = r["sections"].get(s, (0, 0))
            rows.append({"key": f"acc_{s}", "score": a / b if b else 1.0})
        rows.append({"key": "accuracy", "score": ok / total if total else 1.0,
                     "comment": "; ".join(r["errors"][:8]) or "all fields match the key"})
        sa, sb = r["sources"]
        rows.append({"key": "source_traceability", "score": sa / sb if sb else 1.0})
        rows.append({"key": "confident_wrong", "score": r["confident_wrong"]})
    else:  # another policy: the keys do not apply, so report what the case concluded
        s = outputs.get("summary") or {}
        for k in ("rules_not_satisfied", "rules_needs_review", "required_documents_not_met"):
            rows.append({"key": k, "score": s.get(k, 0)})
    for k in ("llm_calls", "input_tokens", "output_tokens", "reused_readings", "tokens_saved_by_cache"):
        rows.append({"key": k, "score": cost.get(k, 0)})
    return rows


def evaluator(outputs: dict, reference_outputs: dict, with_accuracy: bool = True) -> dict:
    return {"results": feedback(outputs, reference_outputs or {}, with_accuracy)}


def make_target(policy_pdf: Path, out_root: Path, kit: Path = KIT, runner=None):
    """The function LangSmith calls per example: run one practice pack, return results.json plus its cost."""
    from precheck.agents.orchestrator import run_case
    from precheck.core import usage
    runner = runner or (lambda pack_dir, **kw: run_case(pack_dir, policy_pdf, **kw))

    def target(inputs: dict) -> dict:
        pack = str(inputs.get("pack", ""))
        pack_dir = kit / "practice_packs" / pack
        if not PACK_RE.match(pack) or not pack_dir.is_dir():
            raise ValueError(f"{pack!r} is not a practice pack; evals run on synthetic data only")
        case = runner(pack_dir, case_id=pack, out=out_root)
        res = json.loads(case.model_dump_json())
        u = usage.read_case(out_root / pack)["last_run"]
        res["_cost"] = {"llm_calls": u["calls"], "input_tokens": u["input"], "output_tokens": u["output"],
                        "reused_readings": u["reused"],
                        "tokens_saved_by_cache": u["saved"]["input"] + u["saved"]["output"]}
        return res
    return target


def _commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except Exception:
        return None


def experiment_metadata(policy_pdf: Path, no_cache: bool) -> dict:
    from precheck.core import llm, parallel
    return {"policy_file": policy_pdf.name, "model_fast": llm.MODEL_FAST, "model_strong": llm.MODEL_STRONG,
            "backend": llm.BACKEND, "engine": os.getenv("PRECHECK_ENGINE", "graph"),
            "max_parallel": parallel.max_workers(), "cache": "off" if no_cache else "on", "commit": _commit()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dataset", default=DATASET)
    ap.add_argument("--prefix", default="precheck", help="experiment name prefix")
    ap.add_argument("--policy-pdf", default=str(KIT / "policy_v1.pdf"))
    ap.add_argument("--packs", nargs="*", help="only these packs, e.g. PK-01 PK-03")
    ap.add_argument("--max-concurrency", type=int, default=1, help="cases run at once (each already reads files in parallel)")
    ap.add_argument("--no-cache", action="store_true", help="start with an empty reading cache so token cost is real")
    a = ap.parse_args(argv)

    policy_pdf = Path(a.policy_pdf).resolve()
    kit, out_root = KIT.resolve(), (Path("out") / "eval-langsmith" / re.sub(r"[^\w.-]", "_", a.prefix)).resolve()
    is_v1 = policy_pdf == (kit / "policy_v1.pdf").resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    if a.no_cache:  # `.cache` is relative to the working directory: use an empty one (paths above are absolute)
        os.chdir(tempfile.mkdtemp(prefix="precheck-evalcache-"))

    from langsmith import Client, evaluate
    client = Client()
    examples = [e for e in client.list_examples(dataset_name=a.dataset)
                if not a.packs or e.inputs.get("pack") in a.packs]
    if not examples:
        raise SystemExit(f"no examples in dataset {a.dataset!r}; run `python -m evals.langsmith_dataset` first")
    res = evaluate(make_target(policy_pdf, out_root, kit), data=examples,
                   evaluators=[lambda outputs, reference_outputs: evaluator(outputs, reference_outputs, is_v1)],
                   experiment_prefix=a.prefix, max_concurrency=a.max_concurrency, client=client,
                   metadata=experiment_metadata(policy_pdf, a.no_cache),
                   description="Precheck practice packs" + ("" if is_v1 else " (non-v1 policy: no accuracy scores)"))
    print("experiment:", getattr(res, "experiment_name", res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
