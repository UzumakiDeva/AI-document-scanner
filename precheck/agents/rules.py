"""Rules agent (M3): deterministic evaluation of every policy rule. ZERO LLM cost.

Every rule is an expression tree (precheck/core/expr.py) written from the policy sentence; one evaluator
runs any tree against the fact store, so a revised policy needs no code change. Decision logic (policy section 5):
  * evidence missing, unreadable or contradictory  -> needs_review (never estimate a value)
  * verification rules (mismatch_is_finding)       -> a mismatch between sources is `not_satisfied`
  * every calculation is returned as a string showing its inputs, so it can be reproduced
  * a rule with no expression / any evaluation error -> needs_review, never a crash or a guess
The system never approves or declines: results only feed the underwriter's decision.
"""
from datetime import date

from precheck.core import expr as X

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


def _fmt(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return str(int(v)) if v == int(v) and abs(v) < 1e15 else f"{v:.2f}"
    return str(v)


def _money(v) -> str:
    return f"{v:.2f}" if isinstance(v, float) else str(v)


_CMP = {"gte": lambda a, b: a >= b, "lte": lambda a, b: a <= b, "gt": lambda a, b: a > b, "lt": lambda a, b: a < b}


class Evaluator:
    """Runs one expression. `calc` collects the arithmetic steps, `fail` the reasons a comparison was false."""

    def __init__(self, spec: PolicySpec, c: Ctx):
        self.spec, self.c = spec, c
        self.calc: list[str] = []
        self.fail: list[str] = []
        self.desc: dict[int, str] = {}
        self.ftype = {f.id: f.type for f in spec.facts}

    # ---- helpers
    def _note(self, text):
        if text not in self.calc:
            self.calc.append(text)

    def _fact(self, fid):
        t = self.ftype.get(fid, "string")
        if t == "date":
            return self.c.date(fid)
        if t in ("number", "count"):
            return self.c.number(fid)
        return self.c.one(fid).value

    def _num(self, v, what="a number"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise NeedsReview(f"Expected {what} but found {v!r}", self.c.used)
        return float(v)

    def _date(self, v):
        if isinstance(v, date):
            return v
        d = dates.parse_date(str(v))
        if not d:
            raise NeedsReview(f"{v!r} is not a readable date", self.c.used)
        return d

    # ---- evaluation
    def ev(self, e, it=None):
        before = len(self.calc)
        v = self._ev(e, it)
        if isinstance(e, dict) and len(self.calc) > before:
            self.desc[id(e)] = self.calc[-1]   # how this value was worked out, for the reason text
        return v

    def _ev(self, e, it=None):
        if isinstance(e, (bool, int, float, str)):
            return e
        if "fact" in e and "agg" not in e:
            return self._fact(e["fact"])
        if "metric" in e:
            val, calc = self.c.metric(e["metric"])
            if calc:
                self._note(calc)
            return val
        if "def" in e:
            v = self.spec.definitions.values[e["def"]]
            return self.ev(v, it) if isinstance(v, dict) else v
        if "it" in e:
            return it
        if "agg" in e:
            return self._agg(e)
        for q in ("every", "any_of", "count_where"):
            if q in e:
                return self._quantify(q, e, it)
        if "same" in e:
            return self._same(e)
        return self._op(e["op"], e["args"], it)

    def _months(self, e):
        if "window" not in e:
            return self.c.months()
        n = int(self._num(self.ev(e["window"])))
        sub = self.c.date(self.spec.definitions.submission_date_fact)
        return dates.required_months(sub, n)

    def _agg(self, e):
        months = self._months(e)
        vals = self.c.per_month(e["fact"], months)
        nums = [float(vals[k].value) for k in months]
        n, op = len(nums), e["agg"]
        res = {"mean": sum(nums) / n, "sum": sum(nums), "min": min(nums), "max": max(nums), "count": float(n)}[op]
        joined = " + ".join(f"{x:.2f}" for x in nums)
        self._note({"mean": f"({joined}) / {n} = {res:.2f}", "sum": f"{joined} = {res:.2f}", "count": f"{n} = {n}",
                    "min": f"min({', '.join(f'{x:.2f}' for x in nums)}) = {res:.2f}",
                    "max": f"max({', '.join(f'{x:.2f}' for x in nums)}) = {res:.2f}"}[op])
        return res

    def _quantify(self, q, e, it):
        fid = e[q]
        months = self._months(e)
        vals = self.c.per_month(fid, months)
        out = {}
        for m in months:
            raw = vals[m].value
            item = float(raw) if self.ftype.get(fid) in ("number", "count") else raw
            before = len(self.fail)
            out[m] = bool(self.ev(e["test"], item))
            if out[m]:
                del self.fail[before:]
        bad = [m for m, ok in out.items() if not ok]
        if q == "count_where":
            return float(len(months) - len(bad))
        ok = not bad if q == "every" else len(bad) < len(months)
        if not ok:
            del self.fail[:]
            self.fail.append(f"{fid.replace('_', ' ').capitalize()} fails the test in "
                             + ", ".join(f"{m} ({vals[m].value})" for m in bad))
        return ok

    def _same(self, e):
        a_id, b_id = e["same"]
        kind = e.get("as", "text")
        A, B = self.c.store.get(a_id), self.c.store.get(b_id)
        self.c.use(*A, *B)
        if not A or not B:
            raise NeedsReview("Cannot compare: " + (a_id if not A else b_id).replace("_", " ") + " not found", self.c.used)

        def same(x, y):
            if kind == "date":
                return dates.iso(str(x)) == dates.iso(str(y))
            if kind == "number":
                try:
                    return float(x) == float(y)
                except (TypeError, ValueError):
                    return False
            return _norm(x) == _norm(y)
        mism = [f"{a_id.replace('_', ' ')} {a.value} ({a.source.file}) vs {b_id.replace('_', ' ')} {b.value} ({b.source.file})"
                for a in A for b in B if not same(a.value, b.value)]
        if mism:
            self.fail.append("Mismatch: " + "; ".join(dict.fromkeys(mism)))
            return False
        return True

    def _op(self, op, args, it):
        if op in ("and", "or"):
            want = op == "or"
            pending, saw = None, False
            for a in args:
                try:
                    r = bool(self.ev(a, it))
                except NeedsReview as err:
                    pending = pending or err
                    continue
                if r == want:
                    saw = True
                    if want:
                        del self.fail[:]
                    break
            if saw:
                return want
            if pending:
                raise pending
            return not want
        if op == "not":
            return not bool(self.ev(args[0], it))
        vals = [self.ev(a, it) for a in args]
        if op in _CMP or op in ("eq", "ne"):
            return self._compare(op, args, vals)
        if op == "age_on":
            dob, on = self._date(vals[0]), self._date(vals[1])
            age = _age(dob, on)
            self._note(f"age on {on} = {age}")
            return float(age)
        if op == "add_months":
            d, n = self._date(vals[0]), int(self._num(vals[1]))
            end = dates.add_months(d, n)
            self._note(f"{d} + {n} months = {end}")
            return end
        if op == "months_between":
            a, b = self._date(vals[0]), self._date(vals[1])
            n = dates.months_between(a, b)
            self._note(f"completed months from {a} to {b} = {n}")
            return float(n)
        nums = [self._num(v) for v in vals]
        for a in args:   # a figure that is only an input to this arithmetic is not shown as a step of its own
            if isinstance(a, dict) and ("metric" in a or "agg" in a) and self.desc.get(id(a)) in self.calc:
                self.calc.remove(self.desc[id(a)])
        if op == "add":
            return sum(nums)
        if op == "sub":
            return nums[0] - nums[1]
        if op == "mul":
            res = nums[0] * nums[1]
            self._note(f"{nums[0]:g} x {nums[1]:.2f} = {res:.2f}")
            return res
        if op == "div":
            if nums[1] == 0:
                raise NeedsReview("Division by zero", self.c.used)
            return nums[0] / nums[1]
        if op == "abs_pct_diff":
            if nums[1] == 0:
                raise NeedsReview("Comparison base is zero", self.c.used)
            pct = abs(nums[0] - nums[1]) / nums[1] * 100
            self._note(f"|{nums[0]:.2f} - {nums[1]:.2f}| / {nums[1]:.2f} = {pct:.1f}%")
            return pct
        raise NeedsReview(f"Unsupported operation {op}", self.c.used)

    def _compare(self, op, args, vals):
        a, b = vals
        if op in ("eq", "ne"):
            if isinstance(a, date) or isinstance(b, date):
                res = self._date(a) == self._date(b)
            elif isinstance(a, (int, float)) and not isinstance(a, bool) and isinstance(b, (int, float)):
                res = float(a) == float(b)
            else:
                res = _norm(a) == _norm(b)
            res = res if op == "eq" else not res
        else:
            if isinstance(a, date) or isinstance(b, date):
                a, b = self._date(a), self._date(b)
            else:
                a, b = self._num(a), self._num(b)
            res = _CMP[op](a, b)
        if not res:
            word = X.COMPARE_WORDS[op]
            left = self.desc.get(id(args[0])) or X.render(args[0]).capitalize()
            show = _fmt
            if op in ("eq", "ne") and isinstance(args[0], dict) and "fact" in args[0]:
                self.fail.append(f"{args[0]['fact'].replace('_', ' ').capitalize()} is {_fmt(a)}")
            else:
                self.fail.append(f"{left}: required {word} {show(b)}" if id(args[0]) in self.desc
                                 else f"{left} is {show(a)}; required {word} {show(b)}")
        return res


def evaluate_rule(spec: PolicySpec, store: FactStore, rule: Rule) -> PolicyResult:
    c = Ctx(spec, store)
    mk = lambda res, calc=None, reason=None: PolicyResult(rule_id=rule.id, result=res, values=c.used,
                                                          calculation=calc, reason=reason)
    if rule.expr is None:
        return mk("needs_review", reason=rule.note or "This rule could not be read by the system; refer for manual review")
    if rule.review_note:   # the compiled rule may not say what the policy sentence says: a person confirms it by saving the policy
        return mk("needs_review", reason=f"The rule may not match the policy sentence ({rule.review_note}); refer for manual review")
    ev = Evaluator(spec, c)
    try:
        ok = ev.ev(rule.expr)
        if not isinstance(ok, bool):
            raise NeedsReview("The rule did not evaluate to true or false", c.used)
        calc = "; ".join(ev.calc) or None
        return mk("satisfied" if ok else "not_satisfied", calc, None if ok else "; ".join(dict.fromkeys(ev.fail)) or None)
    except NeedsReview as e:
        # a partially computed value is not shown; the facts used so far are cited
        return PolicyResult(rule_id=rule.id, result="needs_review", values=e.values or c.used,
                            calculation=None, reason=e.reason)
    except Exception as e:  # never let one rule break the case
        return mk("needs_review", reason=f"Rule could not be evaluated ({type(e).__name__}); refer for review")


def run(spec: PolicySpec, store: FactStore) -> list[PolicyResult]:
    return [evaluate_rule(spec, store, r) for r in spec.rules]
