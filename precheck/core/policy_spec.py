"""PolicySpec: the machine-readable form of a policy PDF.

The policy is the only source of rules. Changing the policy changes the spec, never the code:
the rules engine (step 8) executes `rules[*].kind` with `params` through generic checkers.
Rule kinds the engine does not know => needs_review (never a guess).
"""
import re
from typing import Literal, Optional, Union

from pydantic import BaseModel, model_validator

DocType = Literal["application_form", "photo_id", "proof_of_address", "payslip",
                  "bank_statement", "employment_letter"]
RuleKind = Literal["age_min", "age_max_at_end", "equals", "months_min", "metric_threshold",
                   "metric_ratio", "no_event", "match", "tolerance"]
Scalar = Union[str, int, float, bool]


class Fact(BaseModel):
    """A value extraction must find. `per_period` facts repeat per required month."""
    id: str                      # e.g. date_of_birth, net_pay (per period => net_pay_2026_07)
    description: str
    from_docs: list[DocType]
    type: Literal["string", "date", "number", "count"] = "string"
    per_period: bool = False


class Metric(BaseModel):
    """Calculated value, reproducible from its inputs (e.g. mean of net_pay over required months)."""
    id: str
    op: Literal["mean", "sum", "min", "max"]
    fact: str
    over: Literal["required_months"] = "required_months"


class FormField(BaseModel):
    id: str
    name: str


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
    only_if: Optional[dict] = None               # {"metric": "months_of_employment", "op": "<", "value": 24}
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
    kind: RuleKind
    params: dict
    facts: list[str]                             # fact ids the rule reads
    mismatch_is_finding: bool = False            # VR: mismatch => not_satisfied, not needs_review


class Definitions(BaseModel):
    submission_date_fact: str = "submission_date"
    required_months: int = 3                     # calendar months before the submission month


class PolicySpec(BaseModel):
    policy_version: str
    effective: Optional[str] = None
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

    @model_validator(mode="after")
    def _consistent(self):
        for kind, items in (("form field", self.form_fields), ("required doc", self.required_documents),
                            ("rule", self.rules), ("fact", self.facts),
                            ("extra field", self.extra_fields), ("extra document", self.extra_documents)):
            ids = [i.id for i in items]
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {kind} ids")
        known = {f.id for f in self.facts} | {m.id for m in self.metrics}
        for m in self.metrics:
            if m.fact not in {f.id for f in self.facts}:
                raise ValueError(f"metric {m.id}: unknown fact {m.fact}")
        for r in self.rules:
            bad = [f for f in r.facts if f not in known]
            if bad:
                raise ValueError(f"rule {r.id}: unknown facts {bad}")
        return self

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
        return {f.id for f in self.facts} & need


ID_PATTERN = re.compile(r"\b(?:AF|RD|EL|VR)-\d{2}\b")


def ids_in_text(text: str) -> set[str]:
    return set(ID_PATTERN.findall(text))
