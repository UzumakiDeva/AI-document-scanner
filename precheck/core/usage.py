"""Token usage, kept per policy and per case (tokens only, no prices).

A case keeps out/cases/<id>/usage.jsonl: one line per model call, tagged with the run it belongs to, so the page
can show the last run and the lifetime total (re-runs add to it). A policy keeps out/policies/<id>/usage.json
(the one-time cost of reading it). Usage lives inside the item's folder, so deleting the item deletes its usage.
"""
import json
import time
from pathlib import Path

KEYS = ("calls", "failed", "input", "output", "cache_read", "cache_creation")


def _empty() -> dict:
    return {k: 0 for k in KEYS}


def _add(t: dict, e: dict) -> None:
    t["calls"] += 1
    t["failed"] += 0 if e.get("ok", True) else 1
    for k in ("input", "output", "cache_read", "cache_creation"):
        t[k] += e.get({"input": "in", "output": "out"}.get(k, k), 0) or 0


def summarize(events: list[dict], reused: int = 0) -> dict:
    """Totals plus the split by model and by stage. `reused` = readings served from the cache (no model call)."""
    total, by_model, by_stage = _empty(), {}, {}
    for e in events:
        _add(total, e)
        _add(by_model.setdefault(e.get("model") or "unknown", _empty()), e)
        _add(by_stage.setdefault(e.get("agent") or "unknown", _empty()), e)
    return {**total, "by_model": by_model, "by_stage": by_stage, "reused": reused}


def merge(a: dict, b: dict) -> dict:
    """Add two summaries (used for the overview)."""
    out = _empty()
    out["by_model"], out["by_stage"], out["reused"] = {}, {}, a.get("reused", 0) + b.get("reused", 0)
    for s in (a, b):
        for k in KEYS:
            out[k] += s.get(k, 0)
        for grp in ("by_model", "by_stage"):
            for name, t in (s.get(grp) or {}).items():
                d = out[grp].setdefault(name, _empty())
                for k in KEYS:
                    d[k] += t.get(k, 0)
    return out


def empty_summary() -> dict:
    return {**_empty(), "by_model": {}, "by_stage": {}, "reused": 0}


# ---- cases ----
def append_case(case_dir: Path, run: float, events: list[dict], reused: dict | None = None) -> None:
    """Always writes the run (a marker if it made no calls), so a fully cached re-run shows as a run that cost 0."""
    with open(case_dir / "usage.jsonl", "a") as f:
        f.write(json.dumps({"marker": True, "run": run, "ts": time.time(), "reused": reused or {}}) + "\n")
        for e in events:
            f.write(json.dumps({**e, "run": run, "ts": time.time()}) + "\n")


def read_case(case_dir: Path) -> dict:
    """{"last_run": summary, "lifetime": summary, "runs": n}; zeros if nothing was spent."""
    p = case_dir / "usage.jsonl"
    rows = []
    if p.exists():
        for line in p.read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    runs = sorted({r["run"] for r in rows})
    calls = [r for r in rows if not r.get("marker")]
    last = [r for r in calls if runs and r["run"] == runs[-1]]
    hits = lambda rs: sum(sum((r.get("reused") or {}).values()) for r in rs if r.get("marker"))
    last_marks = [r for r in rows if runs and r["run"] == runs[-1]]
    return {"last_run": summarize(last, hits(last_marks)), "lifetime": summarize(calls, hits(rows)), "runs": len(runs)}


# ---- policies ----
def write_policy(policy_dir: Path, events: list[dict], reused: dict | None = None) -> None:
    (policy_dir / "usage.json").write_text(json.dumps({"events": events, "reused": reused or {}}, indent=1))


def read_policy(policy_dir: Path) -> dict:
    p = policy_dir / "usage.json"
    try:
        if not p.exists():
            return empty_summary()
        d = json.loads(p.read_text())
        return summarize(d["events"], sum((d.get("reused") or {}).values()))
    except (ValueError, KeyError):
        return empty_summary()
