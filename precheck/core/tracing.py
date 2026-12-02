"""Optional LangSmith tracing. Off unless LANGSMITH_TRACING=true (and `langsmith` is installed).

Privacy: traces must never carry applicant data (document text, names, dates of birth, addresses).
Masking is an ALLOW-LIST: each traced function declares exactly which safe fields leave the process
(agent, model, sizes, counts, verdict totals); everything else is dropped, never redacted-in-place.
"""
import hashlib
import os
from contextlib import contextmanager

try:
    from langsmith import traceable as _traceable
    from langsmith.run_helpers import get_current_run_tree
except Exception:  # langsmith not installed: tracing is a no-op
    _traceable = None
    get_current_run_tree = None


def enabled() -> bool:
    return _traceable is not None and os.getenv("LANGSMITH_TRACING", "").lower() in ("1", "true", "yes")


def traceable(**kw):
    """langsmith.traceable, or an identity decorator when langsmith is missing."""
    if _traceable is None:
        return lambda fn: fn
    return _traceable(**kw)


def _h(s) -> str:
    return hashlib.sha256(str(s).encode()).hexdigest()[:12]


# ---- allow-list maskers: return ONLY safe metadata -------------------------------------------
def mask_llm_inputs(inputs: dict) -> dict:
    return {"_masked": True, "agent": inputs.get("agent"), "model": inputs.get("model"),
            "system_chars": len(inputs.get("system") or ""), "user_chars": len(inputs.get("user") or ""),
            "user_sha": _h(inputs.get("user") or ""), "images": len(inputs.get("image_paths") or [])}


def mask_llm_outputs(outputs) -> dict:
    d = outputs.get("output", outputs) if isinstance(outputs, dict) else outputs
    return {"_masked": True, "keys": sorted(d) if isinstance(d, dict) else [], "empty": not d}


def mask_case_inputs(inputs: dict) -> dict:
    return {"_masked": True, "case_id": inputs.get("case_id"), "max_calls": inputs.get("max_calls"),
            "policy_given_as": "spec" if inputs.get("spec") is not None else "pdf"}


def mask_case_outputs(outputs) -> dict:
    d = outputs.get("output", outputs) if isinstance(outputs, dict) else outputs
    s = getattr(d, "summary", None)
    return {"_masked": True, "summary": s.model_dump() if s is not None else None,
            "policy_version": getattr(d, "policy_version", None)}


# ---- run-tree helpers (no-ops when not tracing) -------------------------------------------------
def _run():
    if get_current_run_tree is None:
        return None
    try:
        return get_current_run_tree()
    except Exception:
        return None


def record_usage(agent: str, model: str | None, input_tokens: int, output_tokens: int) -> None:
    """Attach token usage to the current LLM span (the Agent SDK does not report it to LangSmith itself)."""
    rt = _run()
    if rt is None:
        return
    try:
        rt.set(usage_metadata={"input_tokens": input_tokens, "output_tokens": output_tokens,
                               "total_tokens": input_tokens + output_tokens})
        rt.add_metadata({"agent": agent, "ls_model_name": model or "unknown", "ls_provider": "anthropic"})
    except Exception:
        pass


def add_metadata(**md) -> None:
    rt = _run()
    if rt is not None:
        try:
            rt.add_metadata({k: v for k, v in md.items() if v is not None})
        except Exception:
            pass


# ---- default-deny filter for EVERY span, including the ones LangGraph creates on its own --------------
def _hide(payload):
    """Only payloads our own maskers produced (marked `_masked`) leave the process; anything else, such as
    the graph state LangGraph records per node, is replaced by a stub."""
    if isinstance(payload, dict) and payload.get("_masked") is True:
        return payload
    return {"redacted": True}


_client = None


def _get_client():
    global _client
    if _client is None:
        from langsmith import Client
        _client = Client(hide_inputs=_hide, hide_outputs=_hide)
    return _client


@contextmanager
def context():
    """Run the body with a LangSmith client that applies `_hide` to all inputs and outputs. No-op when off."""
    if not enabled():
        yield
        return
    from langsmith import tracing_context
    with tracing_context(client=_get_client()):
        yield


def current_run():
    """The run tree of the span we are in (None when not tracing)."""
    return _run()


@contextmanager
def untraced():
    """LangGraph's own spans carry the whole graph state (applicant data) and, when the case runs inside someone
    else's trace (a LangSmith experiment), they use THAT trace's client, so our filter cannot be relied on.
    The graph therefore runs untraced; each stage opens its own masked span instead (`stage_span`)."""
    if not enabled():
        yield
        return
    from langsmith import tracing_context
    with tracing_context(enabled=False):
        yield


@contextmanager
def stage_span(name: str, parent):
    """A masked span for one pipeline stage, a child of the case span `parent`. Model-call spans nest under it.
    Yields a dict: whatever the stage puts there (already reduced to safe counts) becomes the span's output."""
    out: dict = {}
    if not enabled() or parent is None:
        yield out
        return
    from langsmith import tracing_context
    from langsmith.run_helpers import trace
    with tracing_context(enabled=True, parent=parent, client=_get_client()):
        with trace(name=name, run_type="chain", inputs={"_masked": True, "stage": name}) as rt:
            yield out
            rt.end(outputs={"_masked": True, "stage": name, "ok": True, **out})


def _count(items, key) -> dict:
    c: dict = {}
    for i in items or []:
        v = str(i.get(key))
        c[v] = c.get(v, 0) + 1
    return dict(sorted(c.items()))


def stage_metrics(stage: str, summary: dict) -> dict:
    """What a stage may tell LangSmith: counts, categories, rule ids and verdicts. Never a file name, person,
    issuer, date, amount or free text (reasons, calculations, warnings are left out too)."""
    s = summary or {}
    if stage == "ingest":
        f = s.get("files", [])
        return {"files": len(f), "pages": sum(x.get("pages", 0) for x in f), "scan_pages": sum(x.get("scan_pages", 0) for x in f),
                "unreadable": sum(not x.get("readable", True) for x in f), "pages_missing": sum(bool(x.get("pages_missing")) for x in f)}
    if stage == "policy":
        return {"how": s.get("how"), "policy_version": s.get("policy_version"), **(s.get("counts") or {}),
                "unsupported_rules": s.get("unsupported_rules", [])}
    if stage == "doc_review":
        d = s.get("documents", [])
        return {"documents": len(d), "by_type": _count(d, "type"), "by_method": _count(d, "method"),
                "relevant": _count(d, "relevant"), "duplicates": sum(bool(x.get("duplicate_of")) for x in d)}
    if stage == "extraction":
        return {"facts": s.get("fact_count", 0), "form_fields": len(s.get("form_fields", [])),
                "files_read_by_model": len(s.get("read_by_model", []))}
    if stage == "form":
        return {"form_complete": s.get("form_complete"), "form_fields": _count(s.get("fields"), "status"),
                "required_documents": _count(s.get("required_documents"), "status")}
    if stage == "rules":
        r = s.get("rules", [])
        return {"rules": len(r), "by_result": _count(r, "result"),
                "not_satisfied": [x["rule_id"] for x in r if x.get("result") == "not_satisfied"],
                "needs_review": [x["rule_id"] for x in r if x.get("result") == "needs_review"]}
    if stage == "export":
        return {"summary": s.get("summary"), "schema_valid": s.get("schema_valid")}
    return {}
