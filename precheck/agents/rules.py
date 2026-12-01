"""Rules agent (M3): deterministic evaluation of every policy rule. ZERO LLM cost.

Generic checkers keyed by `rule.kind` read facts from the fact store; the policy spec supplies
thresholds, so a revised policy needs no code change. Decision logic (policy section 5):
  * evidence missing, unreadable or contradictory  -> needs_review (never estimate a value)
  * verification rules (mismatch_is_finding)       -> a mismatch between sources is `not_satisfied`
  * every calculation is returned as a string showing its inputs, so it can be reproduced
  * unknown rule kind / any evaluation error       -> needs_review, never a crash or a guess
The system never approves or declines: results only feed the underwriter's decision.
"""
from datetime import date

from precheck.agents.extraction import FactStore
from precheck.core import dates
from precheck.core.models import PolicyResult, Source, Value
from precheck.core.policy_spec import PolicySpec, Rule


class NeedsReview(Exception):
    def __init__(self, reason, values=()):
        super().__init__(reason)
        self.reason, self.values = reason, list(values)


def _norm(s):
    return " ".join(str(s).lower().split())


def _v(f, name=None):
    return Value(name=name or (f"{f.name}_{f.period.replace('-', '_')}" if f.period else f.name),
                 value=f.value, source=Source(file=f.source.file, page=f.source.page))


class Ctx:
    def __init__(self, spec: PolicySpec, store: FactStore):
        self.spec, self.store, self.used = spec, store, []

    def use(self, *facts):
        for f in facts:
            v = _v(f)
            if v not in self.used:
                self.used.append(v)

    # -- single-valued fact: absent or contradictory => needs_review
    def one(self, fact_id, label=None):
        fs = self.store.get(fact_id)
        label = label or fact_id.replace("_", " ")
        if not fs:
            raise NeedsReview(f"{label.capitalize()} not found in the pack", self.used)
        self.use(*fs)
        if len({_norm(f.value) for f in fs}) > 1:
            raise NeedsReview(f"Sources disagree on {label}: " + "; ".join(
                f"{f.value} ({f.source.file} p{f.source.page})" for f in fs), self.used)
        return fs[0]

    def date(self, fact_id) -> date:
        f = self.one(fact_id)
        d = dates.parse_date(str(f.value))
        if not d:
            raise NeedsReview(f"{fact_id.replace('_', ' ').capitalize()} is not a readable date", self.used)
        return d

    def number(self, fact_id) -> float:
        f = self.one(fact_id)
        try:
            return float(f.value)
        except (TypeError, ValueError):
            raise NeedsReview(f"{fact_id.replace('_', ' ').capitalize()} is not a readable number", self.used)

    # -- per required month
    def months(self):
        sub = self.date(self.spec.definitions.submission_date_fact)
        return dates.required_months(sub, self.spec.definitions.required_months)

    def per_month(self, fact_id, months):
        """{month: Fact} for every required month; missing or conflicting month => needs_review."""
        out, missing = {}, []
        for m in months:
            fs = self.store.get(fact_id, m)
            self.use(*fs)
            if not fs:
                missing.append(m)
            elif len({_norm(f.value) for f in fs}) > 1:
                raise NeedsReview(f"Sources disagree on {fact_id.replace('_', ' ')} for {m}", self.used)
            else:
                out[m] = fs[0]
        if missing:
            raise NeedsReview(f"{fact_id.replace('_', ' ').capitalize()} for {', '.join(missing)} not in the pack"
                              if fact_id != "net_pay" else
                              f"Payslips for the {len(months)} required months are not all in the pack, "
                              "so the average cannot be calculated", self.used)
        return out

    def metric(self, metric_id):
        """-> (value, calculation string); inputs are recorded as used values."""
        m = next((x for x in self.spec.metrics if x.id == metric_id), None)
        if not m:
            raise NeedsReview(f"Metric {metric_id} is not defined in the policy", self.used)
        months = self.months()
        vals = self.per_month(m.fact, months)
        nums = [float(vals[k].value) for k in months]
        n = len(nums)
        res = {"mean": sum(nums) / n, "sum": sum(nums), "min": min(nums), "max": max(nums)}[m.op]
        joined = " + ".join(f"{x:.2f}" for x in nums)
        calc = {"mean": f"({joined}) / {n} = {res:.2f}", "sum": f"{joined} = {res:.2f}",
                "min": f"min({', '.join(f'{x:.2f}' for x in nums)}) = {res:.2f}",
                "max": f"max({', '.join(f'{x:.2f}' for x in nums)}) = {res:.2f}"}[m.op]
        return res, calc

    def num_or_metric(self, ref):
        if any(m.id == ref for m in self.spec.metrics):
            return self.metric(ref)
        return self.number(ref), None


def _age(dob: date, on: date) -> int:
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def _cmp(a, op, b):
    return {">=": a >= b, "<=": a <= b, ">": a > b, "<": a < b, "==": a == b}[op]


# ----------------------------------------------------------------------------------- checkers
def k_age_min(r, c, p):
    dob, on = c.date(p["dob"]), c.date(p["on"])
    age = _age(dob, on)
    ok = age >= p["min_years"]
    return ok, f"age on {on} = {age}", None if ok else f"Age {age} on {on}, below {p['min_years']}"


def k_age_max_at_end(r, c, p):
    dob, start, term = c.date(p["dob"]), c.date(p["start"]), c.number(p["term_months"])
    end = dates.add_months(start, int(term))
    age = _age(dob, end)
    ok = age <= p["max_years"]
    return ok, f"{start} + {int(term)} months = {end}; age on {end} = {age}", \
        None if ok else f"Age {age} at end of term, above {p['max_years']}"


def k_equals(r, c, p):
    f = c.one(p["fact"])
    ok = _norm(f.value) == _norm(p["expected"])
    return ok, None, None if ok else f"{p['fact'].replace('_', ' ').capitalize()} is {f.value}"


def k_months_min(r, c, p):
    start, end = c.date(p["start"]), c.date(p["end"])
    n = dates.months_between(start, end)
    ok = n >= p["min_months"]
    return ok, f"completed months from {start} to {end} = {n}", None if ok else f"{n} months, below {p['min_months']}"


def k_metric_threshold(r, c, p):
    val, calc = c.metric(p["metric"])
    ok = _cmp(val, p["op"], p["value"])
    word = {">=": "below", ">": "not above", "<=": "above", "<": "not below"}[p["op"]]
    return ok, calc, None if ok else f"Average {val:.2f} is {word} {p['value']:.2f}"


def k_metric_ratio(r, c, p):
    amount = c.number(p["numerator"])
    val, _ = c.metric(p["metric"])
    limit = p["multiplier"] * val
    ok = _cmp(amount, p["op"], limit)
    return ok, f"{p['multiplier']:g} x {val:.2f} = {limit:.2f}; loan {amount:.2f}", \
        None if ok else f"Loan {amount:.2f} exceeds {limit:.2f}"


def k_no_event(r, c, p):
    months = c.months()
    vals = c.per_month(p["fact"], months)
    bad = {m: f.value for m, f in vals.items() if float(f.value) > p.get("max", 0)}
    return (not bad), None, None if not bad else "Returned or unpaid payment(s) in " + ", ".join(
        f"{m} ({int(n)})" for m, n in bad.items())


def _same(kind, a, b):
    if kind == "date":
        return dates.iso(str(a)) == dates.iso(str(b))
    return _norm(a) == _norm(b)


def k_match(r, c, p):
    mism, missing = [], []
    for a_id, b_id, kind in p["pairs"]:
        A, B = c.store.get(a_id), c.store.get(b_id)
        c.use(*A, *B)
        if not A or not B:
            missing.append(a_id if not A else b_id)
            continue
        for a in A:
            for b in B:
                if not _same(kind, a.value, b.value):
                    mism.append(f"{a_id.replace('_', ' ')} {a.value} ({a.source.file}) vs "
                                f"{b_id.replace('_', ' ')} {b.value} ({b.source.file})")
    if mism:
        return False, None, "Mismatch: " + "; ".join(dict.fromkeys(mism))
    if missing:
        raise NeedsReview("Cannot compare: " + ", ".join(m.replace("_", " ") for m in missing) + " not found", c.used)
    return True, None, None


def k_tolerance(r, c, p):
    a, ca = c.num_or_metric(p["a"])
    b, cb = c.num_or_metric(p["b"])
    if b == 0:
        raise NeedsReview("Comparison base is zero", c.used)
    pct = abs(a - b) / b * 100
    ok = pct <= p["pct"]
    return ok, f"|{a:.2f} - {b:.2f}| / {b:.2f} = {pct:.1f}%", \
        None if ok else f"Declared income differs from payslips by {pct:.0f}%" if "income" in p["a"] else f"Differs by {pct:.0f}%"


CHECKERS = {"age_min": k_age_min, "age_max_at_end": k_age_max_at_end, "equals": k_equals,
            "months_min": k_months_min, "metric_threshold": k_metric_threshold, "metric_ratio": k_metric_ratio,
            "no_event": k_no_event, "match": k_match, "tolerance": k_tolerance}


def evaluate_rule(spec: PolicySpec, store: FactStore, rule: Rule) -> PolicyResult:
    c = Ctx(spec, store)
    mk = lambda res, calc=None, reason=None: PolicyResult(rule_id=rule.id, result=res, values=c.used,
                                                          calculation=calc, reason=reason)
    if rule.params.get("unsupported") or rule.kind not in CHECKERS:
        return mk("needs_review", reason="This rule type is not supported by the system; refer for manual review")
    try:
        ok, calc, reason = CHECKERS[rule.kind](rule, c, rule.params)
        return mk("satisfied" if ok else "not_satisfied", calc, reason)
    except NeedsReview as e:
        # a partially computed value is not shown; the facts used so far are cited
        return PolicyResult(rule_id=rule.id, result="needs_review", values=e.values or c.used,
                            calculation=None, reason=e.reason)
    except Exception as e:  # never let one rule break the case
        return mk("needs_review", reason=f"Rule could not be evaluated ({type(e).__name__}); refer for review")


def run(spec: PolicySpec, store: FactStore) -> list[PolicyResult]:
    return [evaluate_rule(spec, store, r) for r in spec.rules]
