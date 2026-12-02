"""The case graph and its checkpointer.

ingest -> policy -> doc_review -> extraction -> form -> rules -> export -> report

A failing node raises; the SQLite checkpoint keeps the state after the last node that finished, so a retry
of the same pack and policy resumes at the node that failed instead of redoing the earlier stages.
"""
import inspect
import sqlite3
from pathlib import Path

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from precheck.agents import doc_review, extraction, ingest
from precheck.core import models, policy_spec
from precheck.graph.nodes import NODES
from precheck.graph.state import CaseState


def _allowed() -> list[tuple[str, str]]:
    """Our own types may be restored from a checkpoint; nothing else is."""
    out = []
    for mod in (models, policy_spec, extraction, ingest, doc_review):
        for name, cls in inspect.getmembers(mod, inspect.isclass):
            if cls.__module__ == mod.__name__:
                out.append((mod.__name__, name))
    return out


def build(checkpointer=None):
    g = StateGraph(CaseState)
    for name, fn in NODES:
        g.add_node(name, fn)
    g.add_edge(START, NODES[0][0])
    for (a, _), (b, _) in zip(NODES, NODES[1:]):
        g.add_edge(a, b)
    g.add_edge(NODES[-1][0], END)
    return g.compile(checkpointer=checkpointer)


def open_checkpointer(path: Path):
    """(saver, connection). One short-lived connection per run; the caller closes it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    return SqliteSaver(conn, serde=JsonPlusSerializer(allowed_msgpack_modules=_allowed())), conn
