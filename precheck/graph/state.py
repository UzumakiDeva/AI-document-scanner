"""Graph state. Keys must not share a name with a node (ingest, policy, doc_review, extraction, form, rules,
export, report). Values are the existing typed objects, so each node stays a thin call to the stage code."""
import operator
from typing import Annotated, TypedDict

from precheck.agents.extraction import FactStore
from precheck.core.models import ApplicationForm, CaseResults, PolicyResult, RequiredDocument
from precheck.core.policy_spec import PolicySpec


class CaseState(TypedDict, total=False):
    # inputs
    pack_dir: str
    policy_pdf: str | None
    spec: PolicySpec | None
    # intermediates
    docs: list
    reviews: list
    store: FactStore
    application_form: ApplicationForm
    required: list[RequiredDocument]
    policy_results: list[PolicyResult]
    # output
    case: CaseResults
    # what each finished stage produced (appended); lets a resumed run show earlier stages again
    stage_log: Annotated[list, operator.add]
