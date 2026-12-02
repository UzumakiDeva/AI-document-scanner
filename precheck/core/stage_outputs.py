"""Per-stage output summaries, saved as stages.json so the UI can show what each stage produced.

Only values that the results already show (with file and page) are recorded: no raw model text and no
full document text. Writing is best effort; the orchestrator never lets it change or fail a case.
"""
import json
from pathlib import Path

CAP = 200  # longest list kept per stage; the summary says how many were left out


def _cap(items: list) -> tuple[list, int]:
    return items[:CAP], max(0, len(items) - CAP)


def ingest(docs) -> dict:
    files = []
    for d in docs:
        files.append({"file": d.file, "pages": len(d.pages), "scan_pages": sum(1 for p in d.pages if p.is_scan),
                      "readable": bool(getattr(d, "readable", True)),
                      "pages_missing": bool(d.pages_missing), "gap_reason": d.gap_reason})
    files, more = _cap(files)
    return {"files": files, "not_shown": more}


def policy(spec, how: str) -> dict:
    return {"how": how, "policy_version": spec.policy_version, "effective": spec.effective,
            "counts": {"form_fields": len(spec.form_fields), "required_documents": len(spec.required_documents),
                       "facts": len(spec.facts), "metrics": len(spec.metrics), "rules": len(spec.rules)},
            "unsupported_rules": [r.id for r in spec.rules if r.params.get("unsupported")]}


def doc_review(reviews) -> dict:
    rows = []
    for r in reviews:
        x = r.result
        rows.append({"file": x.file, "type": x.type, "belongs_to": x.belongs_to, "relevant": x.relevant,
                     "date_or_period": x.date_or_period, "issuer": x.issuer, "legible": x.legible,
                     "complete": x.complete, "duplicate_of": x.duplicate_of, "method": r.method})
    rows, more = _cap(rows)
    return {"documents": rows, "not_shown": more}


def extraction(store) -> dict:
    facts = [{"name": f.name, "value": f.value, "file": f.source.file, "page": f.source.page,
              "period": f.period, "confidence": f.confidence} for f in store.facts]
    total = len(facts)
    facts, more = _cap(facts)
    form = [{"id": f.id, "status": f.status, "value": f.value, "page": f.page} for f in store.form.values()]
    return {"facts": facts, "fact_count": total, "not_shown": more, "form_fields": form,
            "read_by_model": list(store.llm_files)}


def form(form_, required) -> dict:
    return {"form_file": form_.file, "form_complete": form_.complete,
            "fields": [{"id": f.id, "status": f.status, "value": f.value, "page": f.source.page} for f in form_.fields],
            "required_documents": [{"id": r.id, "status": r.status, "satisfied_by": list(r.satisfied_by),
                                    "reason": r.reason} for r in required]}


def rules(results) -> dict:
    rows = [{"rule_id": r.rule_id, "result": r.result, "reason": r.reason, "calculation": r.calculation,
             "values": [{"name": v.name, "value": v.value, "file": v.source.file, "page": v.source.page}
                        for v in r.values]} for r in results]
    rows, more = _cap(rows)
    return {"rules": rows, "not_shown": more}


def export(case) -> dict:
    return {"file": "results.json", "schema_valid": True, "summary": case.summary.model_dump()}


def report() -> dict:
    return {"file": "report.html"}


def entry(stage: str, status: str, summary: dict | None, seconds: float, calls: int, tokens_in: int,
          tokens_out: int, warnings: list[str], error: str | None = None) -> dict:
    return {"stage": stage, "status": status, "seconds": round(seconds, 2), "model_calls": calls,
            "tokens_in": tokens_in, "tokens_out": tokens_out, "warnings": list(warnings), "error": error,
            "summary": summary or {}}


def record(case_dir: Path, e: dict) -> None:
    """Add or replace one stage's entry in stages.json (atomic write, so the UI never reads half a file)."""
    p = Path(case_dir) / "stages.json"
    try:
        stages = json.loads(p.read_text()).get("stages", [])
    except Exception:
        stages = []
    stages = [s for s in stages if s.get("stage") != e["stage"]] + [e]
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"stages": stages}, indent=1, default=str))
    tmp.replace(p)
