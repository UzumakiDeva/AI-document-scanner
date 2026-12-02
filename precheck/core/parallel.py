"""Bounded parallel map for the per-file stages (document review, extraction).

Order of results always equals order of inputs, so everything built from them is deterministic.
PRECHECK_MAX_PARALLEL sets the cap (default 4); 1 means plain sequential code, no threads.
Each task runs in a copy of the caller's context, so LangSmith spans stay under the case's trace
and keep the masking client.
"""
import contextvars
import os
from concurrent.futures import ThreadPoolExecutor


def max_workers() -> int:
    try:
        return max(1, int(os.getenv("PRECHECK_MAX_PARALLEL", "4")))
    except ValueError:
        return 4


def pmap(fn, items: list, workers: int | None = None) -> list:
    items = list(items)
    n = min(workers or max_workers(), len(items))
    if n <= 1:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=n, thread_name_prefix="precheck") as pool:
        futures = [pool.submit(contextvars.copy_context().run, fn, x) for x in items]
        return [f.result() for f in futures]  # first failure in input order is raised
