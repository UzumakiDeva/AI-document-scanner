"""PolicySpec: the machine-readable form of a policy PDF.

The policy is the only source of rules. Changing the policy changes the spec, never the code:
every rule is an expression tree (precheck/core/expr.py) that one generic evaluator runs.
A rule that could not be compiled has no expression => needs_review (never a guess).
"""
import json
import re
from pathlib import Path
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, model_validator

from precheck.core import expr as X

DocType = str     # the id of a document type the policy declares (see PolicySpec.doc_types)
Scalar = Union[str, int, float, bool]
DEFAULT_DOC_TYPES = json.loads((Path(__file__).parent / "default_doc_types.json").read_text())


class DocTypeDecl(BaseModel):
    """A kind of document the policy talks about. The model recognises files against these descriptions."""
    id: str
    name: str
    description: str
    date_meaning: str = "the document date, YYYY-MM-DD"   # what `date_or_period` holds for this type
    issuer_meaning: str = "the issuer"
    periodic: bool = False                                # one document per month: facts and checks are per period
    owner: Literal["applicant", "any"] = "applicant"      # whose document counts; "any" = anyone's is acceptable
    subject: str = "applicant"                            # whose document it is: the applicant, or a role the policy names (guarantor, co-borrower)
    same_kind_as: Optional[str] = None                    # this is the same kind of document as that other declared type, for the role person (guarantor_photo_id -> photo_id)
    is_form: bool = False                                 # the application form: carries the form fields, names the applicant


class Fact(BaseModel):
    """A value extraction must find. `per_period` facts repeat per required month."""
    id: str                      # e.g. date_of_birth, net_pay (per period => net_pay_2026_07)
    description: str
    from_docs: list[DocType]
    type: Literal["string", "date", "number", "count"] = "string"
    per_period: bool = False
    options: list[str] = []      # a choice fact: the value is exactly one of these
    subject: str = "applicant"   # whose value this is: applicant, or a role the policy names (mother, guarantor ...)
    sensitive: bool = False      # about a third party or a protected category: shown for confirmation, flagged in the report


class Metric(BaseModel):
    """Calculated value, reproducible from its inputs (e.g. mean of net_pay over required months)."""
    id: str
    op: Literal["mean", "sum", "min", "max"]
    fact: str
    over: Literal["required_months"] = "required_months"


class FormField(BaseModel):
    id: str
    name: str
    label: str = ""              # the text printed next to the field on the form; defaults to `name`
    type: Literal["string", "date", "number", "choice", "signature"] = "string"
    options: list[str] = []
    format: str = ""             # how to write the value when it is not simply what is printed


class RequiredDoc(BaseModel):
    id: str
    name: str
    doc_type: DocType
    requirement: str
    owner: Literal["applicant", "any"] = "applicant"
    not_expired: bool = False                    # expiry (date_or_period) >= submission date
    max_age_months: Optional[int] = None         # document date within N months of submission
    per_required_month: bool = False             # one doc per required month
    form_complete: bool = False                  # RD-01: satisfied if form complete
    only_if: Optional[dict] = None               # expression: the document is required only when it is true
    must_state: list[str] = []                   # fact ids the document itself must state (e.g. start date on a letter)
    agree: list[list[str]] = []                  # [factA, factB]: per month, A on this document equals B on another
    allowed_kinds: list[str] = []


class ExtraField(BaseModel):
    """A value an underwriter asked to be collected from one document type. Not part of the compiled policy:
    it comes from the policy's amendments and is only displayed, never read by a rule."""
    id: str                      # XF-nn
    label: str
    doc_type: DocType
    description: str = ""
    fact_id: Optional[str] = None  # set: this value is one more source of that policy fact, so the rules read it


class ExtraDocument(BaseModel):
    """A document the underwriter asked to be required, of a kind the compiled policy does not know.
    Checked for presence, owner, expiry and age only; no rule reads it."""
    id: str                      # XD-nn
    name: str
    description: str = ""
    owner: Literal["applicant", "any"] = "applicant"
    not_expired: bool = False
    max_age_months: Optional[int] = None


class Rule(BaseModel):
    id: str
    category: Literal["eligibility", "verification"]
    text: str
    expr: Optional[dict] = None                  # see precheck/core/expr.py; None = the system cannot evaluate it
    facts: list[str] = []                        # fact ids the rule reads (derived from expr when empty)
    mismatch_is_finding: bool = False            # VR: mismatch => not_satisfied, not needs_review
    note: Optional[str] = None                   # why the rule could not be compiled, when expr is None
    review_note: Optional[str] = None            # set when the compiled rule may not say what the policy sentence says
    sensitive: bool = False


class Definitions(BaseModel):
    submission_date_fact: str = "submission_date"
    required_months: int = 3                     # calendar months before the submission month
    values: dict[str, Any] = {}                  # other named values the policy defines, usable as {"def": name}


class PolicySpec(BaseModel):
    policy_version: str
    effective: Optional[str] = None
    doc_types: list[DocTypeDecl] = []
    definitions: Definitions
    facts: list[Fact]
    metrics: list[Metric] = []
    form_fields: list[FormField]
    required_documents: list[RequiredDoc]
    rules: list[Rule]
    extra_fields: list[ExtraField] = []          # from amendments (see core/amendments.py)
    extra_documents: list[ExtraDocument] = []    # from amendments
    ignored_fields: list[str] = []               # proposal keys the underwriter declined
    discover_fields: bool = False                # also read template documents with the model to find new labelled values

    @model_validator(mode="before")
    @classmethod
    def _upgrade(cls, d):
        """Specs saved before the expression language: convert `kind`/`params` rules, declare the six
        document types, fill form-field labels. A spec that is already current passes through unchanged."""
        if not isinstance(d, dict):
            return d
        d = dict(d)
        have = {t.get("id") for t in d.get("doc_types", []) if isinstance(t, dict)}
        # the standard catalogue is always recognised, so a file is classified the same under any policy
        d["doc_types"] = [*d.get("doc_types", []), *[t for t in DEFAULT_DOC_TYPES if t["id"] not in have]]
        ids = [t["id"] for t in d["doc_types"] if isinstance(t, dict)]
        d["doc_types"] = [   # a type for another person's copy is the same kind as the type its id ends with (guarantor_payslip -> payslip)
            {**t, "same_kind_as": next((i for i in ids if i != t["id"] and t["id"].endswith("_" + i)), None)}
            if isinstance(t, dict) and t.get("subject", "applicant") != "applicant" and not t.get("same_kind_as") else t
            for t in d["doc_types"]]
        metrics = {m["id"] for m in d.get("metrics", [])}
        rules = []
        for r in d.get("rules", []):
            r = dict(r)
            if "kind" in r:
                kind, params = r.pop("kind"), r.pop("params", {})
                if "expr" not in r:
                    r["expr"] = X.from_legacy(kind, params, metrics)
                    if r["expr"] is None:
                        r["note"] = r.get("note") or "This rule type is not supported by the system"
            r.pop("params", None)
            rules.append(r)
        d["rules"] = rules
        sub = d.get("definitions", {}).get("submission_date_fact", "submission_date")
        d["required_documents"] = [
            {**rd, "only_if": {"op": rd["only_if"]["op"].replace("<=", "lte").replace("<", "lt"), "args": [
                {"op": "months_between", "args": [{"fact": "employment_start_date"}, {"fact": sub}]}, rd["only_if"]["value"]]}}
            if isinstance(rd.get("only_if"), dict) and rd["only_if"].get("metric") == "months_of_employment" else rd
            for rd in d.get("required_documents", [])]
        d["form_fields"] = [{**f, "label": f.get("label") or f.get("name", "")} for f in d.get("form_fields", [])]
        return d

    @model_validator(mode="after")
    def _consistent(self):
        for kind, items in (("form field", self.form_fields), ("required doc", self.required_documents),
                            ("rule", self.rules), ("fact", self.facts), ("document type", self.doc_types),
                            ("extra field", self.extra_fields), ("extra document", self.extra_documents)):
            ids = [i.id for i in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {kind} ids")
        types = {t.id for t in self.doc_types}
        for t in self.doc_types:
            if t.same_kind_as is not None and t.same_kind_as not in types:
                raise ValueError(f"document type {t.id}: same_kind_as names an undeclared type {t.same_kind_as}")
        for f in self.facts:
            bad = [t for t in f.from_docs if t not in types]
            if bad:
                raise ValueError(f"fact {f.id}: undeclared document types {bad}")
        fact_ids = {f.id for f in self.facts}
        by_type: dict[str, set] = {}
        for rd in self.required_documents:
            by_type.setdefault(rd.doc_type, set()).add(rd.owner)
        clash = sorted(t for t, o in by_type.items() if len(o) > 1)
        if clash:
            raise ValueError(f"document type(s) {clash} are used for requirements with different owners; declare a separate "
                             "document type (with its own `subject`) for each person the policy distinguishes")
        metric_ids = {m.id for m in self.metrics}
        for t in self.doc_types:   # a requirement that accepts anyone's copy makes its document type one anyone's copy of counts
            if t.owner == "applicant" and any(rd.doc_type == t.id and rd.owner == "any" for rd in self.required_documents):
                t.owner = "any"
        for rd in self.required_documents:
            if rd.doc_type not in types:
                raise ValueError(f"required document {rd.id}: undeclared document type {rd.doc_type}")
            bad = [x for x in [*rd.must_state, *[i for pair in rd.agree for i in pair]] if x not in fact_ids]
            if bad:
                raise ValueError(f"required document {rd.id}: unknown facts {bad}")
            if rd.only_if is not None:
                try:
                    t = X.validate(rd.only_if, facts=fact_ids, metrics=metric_ids, defs=set(self.definitions.values))
                except ValueError as e:
                    raise ValueError(f"required document {rd.id}: {e}") from None
                if t not in ("bool", "any"):
                    raise ValueError(f"required document {rd.id}: the condition must give true/false")
        for m in self.metrics:
            if m.fact not in fact_ids:
                raise ValueError(f"metric {m.id}: unknown fact {m.fact}")
        defs = set(self.definitions.values)
        for r in self.rules:
            if r.expr is not None:
                try:
                    t = X.validate(r.expr, facts=fact_ids, metrics=metric_ids, defs=defs)
                except ValueError as e:
                    raise ValueError(f"rule {r.id}: {e}") from None
                if t not in ("bool", "any"):
                    raise ValueError(f"rule {r.id}: the expression must give true/false, not {t}")
            if not r.facts:
                r.facts = X.facts_in(r.expr) if r.expr is not None else []
            bad = [f for f in r.facts if f not in fact_ids | metric_ids]
            if bad:
                raise ValueError(f"rule {r.id}: unknown facts {bad}")
        return self

    def all_doc_types(self) -> list[DocTypeDecl]:
        """The policy's document types plus the kinds an underwriter required (each is one more type the review recognises)."""
        have = {t.id for t in self.doc_types}
        return [*self.doc_types, *[DocTypeDecl(id=x.id, name=x.name, description=x.description or x.name, owner=x.owner)
                                   for x in self.extra_documents if x.id not in have]]

    def ids(self) -> set[str]:
        return ({f.id for f in self.form_fields} | {d.id for d in self.required_documents}
                | {r.id for r in self.rules})

    def fact_ids_needed(self) -> set[str]:
        """Only these are extracted (cost control): facts used by rules, metrics, definitions."""
        need = {self.definitions.submission_date_fact}
        for r in self.rules:
            need |= set(r.facts)
        for m in self.metrics:
            need.add(m.fact)
        for rd in self.required_documents:
            need |= set(rd.must_state) | {i for pair in rd.agree for i in pair}
            if rd.only_if is not None:
                need |= set(X.facts_in(rd.only_if))
        return {f.id for f in self.facts} & need


ID_PATTERN = re.compile(r"\b(?:AF|RD|EL|VR)-\d{2}\b")


def ids_in_text(text: str) -> set[str]:
    return set(ID_PATTERN.findall(text))
