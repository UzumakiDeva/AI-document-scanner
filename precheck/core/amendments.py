"""Policy amendments: extra values to collect, added by an underwriter, shared by every case of a policy.

Layout: out/policies/<pl-id>/amendments.json  {"extra_fields": [...], "ignored": ["doc_type|label", ...]}
The compiled policy (spec.json) never changes. An amendment only adds values to COLLECT and show; no rule reads
them, so a verdict can never change because of one. Nothing here calls a model.
"""
import json
import os
import re
import threading

from precheck.core import atomic
from precheck.core import policy_library as lib
from precheck.core.policy_spec import ExtraDocument, ExtraField, PolicySpec

_lock = threading.Lock()
XF_RE = re.compile(r"^XF-[0-9]{2,}$")
DOC_TYPES = ("application_form", "photo_id", "proof_of_address", "payslip", "bank_statement", "employment_letter")
# never offered for collection: protected characteristics (the extraction prompt also forbids reading them)
SENSITIVE = re.compile(r"\b(" +  # personal characteristics
                       r"gender|sex|race|racial|ethnic\w*|religion|religious|nationality|citizenship|" +  # personal characteristics
                       r"disabilit\w*|marital|pregnan\w*|sexual\w*|political|health|age group" +  # personal characteristics
                       r")\b", re.I)


def key(doc_type: str, label: str) -> str:
    return f"{doc_type}|{' '.join(re.sub(r'[^a-z0-9 ]', ' ', str(label).lower()).split())}"


def _path(policy_id: str):
    return lib._dir(policy_id) / "amendments.json"


def load(policy_id: str) -> dict:
    p = _path(policy_id)
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        d = {}
    return {"extra_fields": d.get("extra_fields", []), "extra_documents": d.get("extra_documents", []),
            "ignored": d.get("ignored", []),
            "discover": bool(d.get("discover", True))}


def _save(policy_id: str, d: dict) -> None:
    atomic.write(_path(policy_id), json.dumps(d, indent=1))


def add_field(policy_id: str, label: str, doc_type: str, description: str = "", fact_id: str | None = None) -> dict:
    label = " ".join((label or "").split())[:60]
    if not label:
        raise lib.PolicyError("Give the field a name")
    if doc_type not in DOC_TYPES:
        raise lib.PolicyError("Unknown document type")
    if SENSITIVE.search(label):
        raise lib.PolicyError("This field is a protected characteristic and is not collected")
    with _lock:
        d = load(policy_id)
        for f in d["extra_fields"]:
            if key(f["doc_type"], f["label"]) == key(doc_type, label):
                return f  # already added: idempotent
        n = max([int(f["id"][3:]) for f in d["extra_fields"]] + [0]) + 1
        f = {"id": f"XF-{n:02d}", "label": label, "doc_type": doc_type, "description": (description or "")[:200],
             "fact_id": fact_id or None}
        d["extra_fields"].append(f)
        _save(policy_id, d)
        return f


def doc_key(name: str) -> str:
    return "doc|" + key("doc", name).split("|", 1)[1]


def add_document(policy_id: str, name: str, description: str = "", owner: str = "applicant",
                 not_expired: bool = False, max_age_months=None) -> dict:
    name = " ".join((name or "").split())[:60]
    if not name:
        raise lib.PolicyError("Give the document a name")
    if SENSITIVE.search(name):
        raise lib.PolicyError("This document type is a protected characteristic and is not collected")
    if owner not in ("applicant", "any"):
        raise lib.PolicyError("Owner must be applicant or any")
    if max_age_months is not None:
        if isinstance(max_age_months, bool) or not isinstance(max_age_months, int) or not 1 <= max_age_months <= 120:
            raise lib.PolicyError("Maximum age must be 1 to 120 months")
    with _lock:
        d = load(policy_id)
        for x in d["extra_documents"]:
            if doc_key(x["name"]) == doc_key(name):
                return x  # already required: idempotent
        n = max([int(x["id"][3:]) for x in d["extra_documents"]] + [0]) + 1
        x = {"id": f"XD-{n:02d}", "name": name, "description": (description or "")[:300], "owner": owner,
             "not_expired": bool(not_expired), "max_age_months": max_age_months}
        d["extra_documents"].append(x)
        _save(policy_id, d)
        return x


def discovering(spec) -> bool:
    """Look for new values and document kinds with the model. The spec flag, switchable off for a whole process."""
    return bool(spec.discover_fields) and os.getenv("PRECHECK_DISCOVER_FIELDS", "on").lower() not in ("0", "off", "false", "no")


def ignore(policy_id: str, k: str) -> None:
    with _lock:
        d = load(policy_id)
        if k not in d["ignored"]:
            d["ignored"].append(k)
            _save(policy_id, d)


def known_keys(policy_id: str) -> set[str]:
    d = load(policy_id)
    return (set(d["ignored"]) | {key(f["doc_type"], f["label"]) for f in d["extra_fields"]}
            | {doc_key(x["name"]) for x in d["extra_documents"]})


def apply(spec: PolicySpec, policy_id: str) -> PolicySpec:
    """The spec a run uses: the compiled policy plus this policy's amendments."""
    d = load(policy_id)
    return spec.model_copy(update={"extra_fields": [ExtraField(**f) for f in d["extra_fields"]],
                                   "extra_documents": [ExtraDocument(**x) for x in d["extra_documents"]],
                                   "ignored_fields": list(d["ignored"]), "discover_fields": d["discover"]})
