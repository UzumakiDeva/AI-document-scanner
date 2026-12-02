"""Typed models mirroring starter_kit/result_schema.json and the internal fact store."""
from typing import Literal, Optional, Union
from pydantic import BaseModel

Scalar = Union[str, int, float, bool, None]


class Source(BaseModel):
    file: str
    page: int


class Fact(BaseModel):
    """Extracted value; rules consume only facts. No fact -> needs_review."""
    name: str
    value: Scalar
    source: Source
    period: Optional[str] = None  # YYYY-MM for per-period facts (net_pay, returned_items, ...)
    confidence: float = 1.0


class Value(BaseModel):
    """A value a rule used: name, value and the file+page it came from (schema `value`)."""
    name: str
    value: Scalar
    source: Source


class DocumentResult(BaseModel):
    file: str
    type: Literal["application_form", "photo_id", "proof_of_address", "payslip",
                  "bank_statement", "employment_letter", "other", "undetermined"]
    belongs_to: Literal["applicant", "someone_else", "unknown"]
    relevant: Literal["yes", "no", "unknown"]
    date_or_period: Optional[str]
    issuer: Optional[str]
    legible: Literal["yes", "partly", "no"]
    complete: Literal["yes", "pages_missing"]
    duplicate_of: Optional[str]


class FormField(BaseModel):
    id: str
    status: Literal["present", "missing", "unreadable"]
    value: Union[str, int, float, None]
    source: Source


class ApplicationForm(BaseModel):
    file: Optional[str]
    complete: bool
    fields: list[FormField]


class RequiredDocument(BaseModel):
    id: str
    status: Literal["present", "missing", "out_of_date", "incomplete", "not_required"]
    satisfied_by: list[str]
    reason: Optional[str]


class PolicyResult(BaseModel):
    rule_id: str
    result: Literal["satisfied", "not_satisfied", "needs_review"]
    values: list[Value]
    calculation: Optional[str]
    reason: Optional[str]


class Summary(BaseModel):
    documents: int
    not_relevant: int
    form_complete: bool
    required_documents_not_met: int
    rules_not_satisfied: int
    rules_needs_review: int


class AdditionalField(BaseModel):
    """A value collected on an underwriter's request (policy amendment). Shown only; no rule reads it."""
    id: str
    label: str
    document_type: str
    status: Literal["present", "missing"]
    value: Optional[Scalar] = None
    source: Optional[Source] = None          # absent when the underwriter typed the value in
    entered_by_reviewer: bool = False


class AdditionalDocument(BaseModel):
    """A document required at the underwriter's request (policy amendment). Checked for presence only."""
    id: str
    name: str
    status: Literal["present", "missing", "out_of_date", "incomplete"]
    satisfied_by: list[str] = []
    reason: Optional[str] = None


class CaseResults(BaseModel):
    case_id: str
    policy_version: str
    summary: Summary
    documents: list[DocumentResult]
    application_form: ApplicationForm
    required_documents: list[RequiredDocument]
    policy_results: list[PolicyResult]
    additional_fields: list[AdditionalField] = []   # left out of the export when the policy has none
    additional_documents: list[AdditionalDocument] = []   # likewise
