"""The rule expression language: one small JSON tree that every policy rule is compiled into.

The model writes the tree (it reads the policy sentence); plain Python evaluates it (precheck/agents/rules.py), so a
new kind of rule needs no new code. Nodes:

  literal                      a JSON number / string / bool
  {"fact": id}                 one value of a fact (absent or contradictory -> needs_review)
  {"metric": id}               a metric declared in the policy (an aggregate over the required months)
  {"def": name}                a value declared under `definitions.values`
  {"it": true}                 the current item inside `every` / `any_of` / `count_where`
  {"op": name, "args": [...]}  an operation, see OPS
  {"agg": f, "fact": id}       mean / sum / min / max / count of a per-period fact over the required months
                               (add "window": n, or {"def": name}, for the n calendar months before the submission month instead)
  {"every": id, "test": e}     test holds for the fact's value in every required month   (`it` = that value)
  {"any_of": id, "test": e}    test holds in at least one required month
  {"count_where": id, "test": e}  number of required months where the test holds
  {"same": [a, b], "as": t}    every value of fact a equals every value of fact b (t: text | name | date | number)

A top-level expression must produce true / false; false means "not satisfied".
"""
from typing import Any

# name -> (min args, max args, result type)
OPS: dict[str, tuple[int, int, str]] = {
    "add": (2, 8, "number"), "sub": (2, 2, "number"), "mul": (2, 2, "number"), "div": (2, 2, "number"),
    "age_on": (2, 2, "number"),            # whole years of the first date (date of birth) on the second date
    "add_months": (2, 2, "date"),          # date + n months
    "months_between": (2, 2, "number"),    # completed months from the first date to the second
    "abs_pct_diff": (2, 2, "number"),      # |a - b| / b * 100
    "gte": (2, 2, "bool"), "lte": (2, 2, "bool"), "gt": (2, 2, "bool"), "lt": (2, 2, "bool"),
    "eq": (2, 2, "bool"), "ne": (2, 2, "bool"),
    "and": (1, 12, "bool"), "or": (1, 12, "bool"), "not": (1, 1, "bool"),
}
AGGS = ("mean", "sum", "min", "max", "count")
SAME_AS = ("text", "name", "date", "number")
COMPARE_WORDS = {"gte": "at least", "lte": "at most", "gt": "more than", "lt": "less than", "eq": "equal to",
                 "ne": "different from"}


def _walk(e: Any):
    yield e
    if isinstance(e, dict):
        for k, v in e.items():
            if k in ("args", "same"):
                for a in v:
                    yield from _walk(a)
            elif k in ("test", "window"):
                yield from _walk(v)
    elif isinstance(e, list):
        for a in e:
            yield from _walk(a)


def facts_in(e: Any) -> list[str]:
    """Fact and metric ids an expression reads, in first-use order."""
    out: list[str] = []
    for n in _walk(e):
        if not isinstance(n, dict):
            continue
        ids = []
        if "fact" in n:
            ids.append(n["fact"])
        if "metric" in n:
            ids.append(n["metric"])
        for k in ("every", "any_of", "count_where"):
            if k in n:
                ids.append(n[k])
        if "same" in n:
            ids += [x for x in n["same"] if isinstance(x, str)]
        for i in ids:
            if isinstance(i, str) and i not in out:
                out.append(i)
    return out


def validate(e: Any, *, facts: set[str], metrics: set[str], defs: set[str], in_test: bool = False) -> str:
    """Check shape and ids; return the result type (number | date | text | bool | any). Raises ValueError."""
    if isinstance(e, bool):
        return "bool"
    if isinstance(e, (int, float)):
        return "number"
    if isinstance(e, str):
        return "text"
    if not isinstance(e, dict):
        raise ValueError(f"not an expression: {e!r}")
    if "fact" in e:
        if e["fact"] not in facts:
            raise ValueError(f"unknown fact {e['fact']!r}")
        return "any"
    if "metric" in e:
        if e["metric"] not in metrics:
            raise ValueError(f"unknown metric {e['metric']!r}")
        return "number"
    if "def" in e:
        if e["def"] not in defs:
            raise ValueError(f"unknown definition {e['def']!r}")
        return "any"
    if "it" in e:
        if not in_test:
            raise ValueError("`it` is only valid inside a test")
        return "any"
    if "window" in e:
        if validate(e["window"], facts=facts, metrics=metrics, defs=defs) not in ("number", "any"):
            raise ValueError("a window must be a number of months")
    if "agg" in e:
        if e["agg"] not in AGGS:
            raise ValueError(f"unknown aggregate {e['agg']!r}")
        if e.get("fact") not in facts:
            raise ValueError(f"unknown fact {e.get('fact')!r}")
        return "number"
    for q in ("every", "any_of", "count_where"):
        if q in e:
            if e[q] not in facts:
                raise ValueError(f"unknown fact {e[q]!r}")
            t = validate(e.get("test"), facts=facts, metrics=metrics, defs=defs, in_test=True)
            if t not in ("bool", "any"):
                raise ValueError("a test must be true/false")
            return "number" if q == "count_where" else "bool"
    if "same" in e:
        s = e["same"]
        if not (isinstance(s, list) and len(s) == 2 and all(x in facts for x in s)):
            raise ValueError("`same` needs two known facts")
        if e.get("as", "text") not in SAME_AS:
            raise ValueError(f"unknown comparison type {e.get('as')!r}")
        return "bool"
    if "op" in e:
        op = e["op"]
        if op not in OPS:
            raise ValueError(f"unknown operation {op!r}")
        args = e.get("args")
        lo, hi, res = OPS[op]
        if not isinstance(args, list) or not lo <= len(args) <= hi:
            raise ValueError(f"{op} takes {lo}..{hi} arguments")
        types = [validate(a, facts=facts, metrics=metrics, defs=defs, in_test=in_test) for a in args]
        if op in ("and", "or", "not") and any(t not in ("bool", "any") for t in types):
            raise ValueError(f"{op} needs true/false arguments")
        if op in ("add", "sub", "mul", "div", "abs_pct_diff") and any(t in ("bool", "text", "date") for t in types):
            raise ValueError(f"{op} needs numbers")
        if op in ("age_on", "months_between") and any(t in ("bool", "number") for t in types):
            raise ValueError(f"{op} needs dates")
        return res
    raise ValueError(f"unknown node {sorted(e)}")


def _label(i: str) -> str:
    return i.replace("_", " ")


def render(e: Any) -> str:
    """The expression in plain English (used to compare the compiled rule with the policy sentence)."""
    if isinstance(e, bool):
        return "true" if e else "false"
    if isinstance(e, (int, float)):
        return f"{e:g}"
    if isinstance(e, str):
        return f'"{e}"'
    if "fact" in e:
        return _label(e["fact"])
    if "metric" in e:
        return _label(e["metric"])
    if "def" in e:
        return _label(e["def"])
    if "it" in e:
        return "the value"
    span = f"the {render(e['window'])} months before the submission month" if "window" in e else "the required months"
    if "agg" in e:
        return f"the {e['agg']} of {_label(e['fact'])} over {span}"
    for q, w in (("every", f"in every one of {span}"), ("any_of", f"in at least one of {span}")):
        if q in e:
            return f"{_label(e[q])} {w}: {render(e['test'])}"
    if "count_where" in e:
        return f"the number of months (of {span}) where {_label(e['count_where'])} satisfies ({render(e['test'])})"
    if "same" in e:
        return f"{_label(e['same'][0])} matches {_label(e['same'][1])}"
    op, a = e["op"], [render(x) for x in e["args"]]
    if op in COMPARE_WORDS:
        return f"{a[0]} is {COMPARE_WORDS[op]} {a[1]}"
    if op == "and":
        return " and ".join(f"({x})" if " and " in x or " or " in x else x for x in a)
    if op == "or":
        return " or ".join(f"({x})" if " and " in x or " or " in x else x for x in a)
    if op == "not":
        return f"not ({a[0]})"
    return {"add": lambda: " + ".join(a), "sub": lambda: f"{a[0]} - {a[1]}", "mul": lambda: f"{a[0]} x {a[1]}",
            "div": lambda: f"{a[0]} / {a[1]}", "age_on": lambda: f"age on {a[1]} of {a[0]}",
            "add_months": lambda: f"{a[0]} plus {a[1]} (months)",
            "months_between": lambda: f"completed months from {a[0]} to {a[1]}",
            "abs_pct_diff": lambda: f"percent difference of {a[0]} from {a[1]}"}[op]()


# ----------------------------------------------------------------------------------------------- legacy
def _cmp(op, a, b):
    return {"op": {">=": "gte", "<=": "lte", ">": "gt", "<": "lt", "==": "eq"}[op], "args": [a, b]}


def from_legacy(kind: str, p: dict, metrics=()) -> dict | None:
    """Convert a rule written for the old fixed checkers into an expression (used when a saved spec is loaded)."""
    if p.get("unsupported"):
        return None
    f = lambda i: {"fact": i}
    try:
        if kind == "age_min":
            return _cmp(">=", {"op": "age_on", "args": [f(p["dob"]), f(p["on"])]}, p["min_years"])
        if kind == "age_max_at_end":
            end = {"op": "add_months", "args": [f(p["start"]), f(p["term_months"])]}
            return _cmp("<=", {"op": "age_on", "args": [f(p["dob"]), end]}, p["max_years"])
        if kind == "equals":
            return {"op": "eq", "args": [f(p["fact"]), p["expected"]]}
        if kind == "months_min":
            return _cmp(">=", {"op": "months_between", "args": [f(p["start"]), f(p["end"])]}, p["min_months"])
        if kind == "metric_threshold":
            return _cmp(p["op"], {"metric": p["metric"]}, p["value"])
        if kind == "metric_ratio":
            return _cmp(p["op"], f(p["numerator"]), {"op": "mul", "args": [p["multiplier"], {"metric": p["metric"]}]})
        if kind == "no_event":
            return {"every": p["fact"], "test": _cmp("<=", {"it": True}, p.get("max", 0))}
        if kind == "match":
            pairs = [{"same": [a, b], "as": t} for a, b, t in p["pairs"]]
            return pairs[0] if len(pairs) == 1 else {"op": "and", "args": pairs}
        if kind == "tolerance":
            def side(x):
                return {"metric": x} if x in metrics else f(x)
            return {"op": "lte", "args": [{"op": "abs_pct_diff", "args": [side(p["a"]), side(p["b"])]}, p["pct"]]}
    except (KeyError, TypeError, ValueError):
        return None
    return None
