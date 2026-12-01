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


def summarize(events: list[dict]) -> dict:
    """Totals plus the split by model and by stage."""
    total, by_model, by_stage = _empty(), {}, {}
    for e in events:
        _add(total, e)
        _add(by_model.setdefault(e.get("model") or "unknown", _empty()), e)
        _add(by_stage.setdefault(e.get("agent") or "unknown", _empty()), e)
    return {**total, "by_model": by_model, "by_stage": by_stage}


def merge(a: dict, b: dict) -> dict:
    """Add two summaries (used for the overview)."""
    out = _empty()
    out["by_model"], out["by_stage"] = {}, {}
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
    return {**_empty(), "by_model": {}, "by_stage": {}}


# ---- cases ----
def append_case(case_dir: Path, run: float, events: list[dict]) -> None:
    """Always writes the run (a marker if it made no calls), so a fully cached re-run shows as a run that cost 0."""
    with open(case_dir / "usage.jsonl", "a") as f:
        f.write(json.dumps({"marker": True, "run": run, "ts": time.time()}) + "\n")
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
    return {"last_run": summarize(last), "lifetime": summarize(calls), "runs": len(runs)}


# ---- policies ----
def write_policy(policy_dir: Path, events: list[dict]) -> None:
    (policy_dir / "usage.json").write_text(json.dumps({"events": events}, indent=1))


def read_policy(policy_dir: Path) -> dict:
    p = policy_dir / "usage.json"
    try:
        return summarize(json.loads(p.read_text())["events"]) if p.exists() else empty_summary()
    except (ValueError, KeyError):
        return empty_summary()
