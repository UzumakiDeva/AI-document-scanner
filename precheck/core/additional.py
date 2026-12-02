"""Additional fields of one case: what the run found, what the underwriter typed in, what is still proposed.

case folder files: proposed.json (written by every extraction), entered.json (typed values; survives re-runs).
Nothing here calls a model, and nothing here feeds a rule.
"""
import json
from pathlib import Path

from precheck.core import amendments, atomic
from precheck.core.models import AdditionalDocument, AdditionalField, Source

MAX_VALUE = 500


def _read(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def entered(case_dir: Path) -> dict:
    d = _read(Path(case_dir) / "entered.json", {})
    return d if isinstance(d, dict) else {}


def set_entered(case_dir: Path, field_id: str, value) -> None:
    d = entered(case_dir)
    v = " ".join(str(value).split()) if value is not None else ""
    if v:
        d[field_id] = v[:MAX_VALUE]
    else:
        d.pop(field_id, None)  # an empty value removes it
    atomic.write(Path(case_dir) / "entered.json", json.dumps(d, indent=1))


def write_proposed(store, case_dir: Path) -> None:
    atomic.write(Path(case_dir) / "proposed.json", json.dumps(store.proposed, indent=1))


def build(spec, store, case_dir: Path) -> list[AdditionalField]:
    """One row per value found in a document, plus the reviewer's typed value; a row 'missing' when neither exists."""
    typed = entered(case_dir)
    out = []
    for x in spec.extra_fields:
        if x.fact_id:  # feeds a policy fact: it appears in the rules' values, not here
            continue
        found = [f for f in store.get(x.id)]
        for f in sorted(found, key=lambda f: (f.source.file, f.source.page)):
            out.append(AdditionalField(id=x.id, label=x.label, document_type=x.doc_type, status="present",
                                       value=f.value, source=Source(file=f.source.file, page=f.source.page)))
        if x.id in typed:
            out.append(AdditionalField(id=x.id, label=x.label, document_type=x.doc_type, status="present",
                                       value=typed[x.id], entered_by_reviewer=True))
        elif not found:
            out.append(AdditionalField(id=x.id, label=x.label, document_type=x.doc_type, status="missing"))
    return out


def write_proposed_documents(reviews, case_dir: Path) -> None:
    rows = [{"key": amendments.doc_key(r.extra["suggested_kind"]), "kind": r.extra["suggested_kind"], "file": r.result.file}
            for r in reviews if r.extra.get("suggested_kind")]
    atomic.write(Path(case_dir) / "proposed_documents.json", json.dumps(rows, indent=1))


def document_proposals(case_dir: Path, policy_id: str) -> list[dict]:
    """Kinds of document the review saw that the policy does not require, with the files that look like them."""
    skip = amendments.known_keys(policy_id)
    groups: dict[str, dict] = {}
    for p in _read(Path(case_dir) / "proposed_documents.json", []):
        if p["key"] in skip:
            continue
        groups.setdefault(p["key"], {"key": p["key"], "kind": p["kind"], "files": []})["files"].append(p["file"])
    return sorted(groups.values(), key=lambda g: g["kind"].lower())


def build_documents(spec, reviews, submission) -> list[AdditionalDocument]:
    """Presence, owner, expiry and age of each document the underwriter asked for. Same wording as the standard checks."""
    from precheck.agents.form import _defect, _usable
    from precheck.core import dates
    out = []
    for x in spec.extra_documents:
        R = lambda status, by=(), reason=None: AdditionalDocument(id=x.id, name=x.name, status=status,
                                                                 satisfied_by=sorted(by), reason=reason)
        cands = [r for r in reviews if r.extra.get("custom_type") == x.id and _usable(r)]
        if not cands:
            out.append(R("missing", reason=f"No {x.name.lower()} in the pack"))
            continue
        r = sorted(cands, key=lambda c: c.result.date_or_period or "", reverse=True)[0]
        f, dt = r.result.file, dates.parse_date(r.result.date_or_period)
        if x.not_expired:
            if not submission or not dt:
                out.append(R("incomplete", [f], "Expiry date or submission date could not be established"))
                continue
            if dt < submission:
                out.append(R("out_of_date", [f], f"Expired on {dt}, before the submission date {submission}"))
                continue
        if x.max_age_months is not None:
            if not submission or not dt:
                out.append(R("incomplete", [f], "Document date or submission date could not be established"))
                continue
            if dt < dates.add_months(submission, -x.max_age_months):
                out.append(R("out_of_date", [f], f"Dated {dt}, more than {x.max_age_months} months before submission"))
                continue
        d = _defect(r)
        out.append(R("present", [f]) if not d else R("incomplete", [f], f"{f} is {d}" if d.endswith("legible") else f"{f} has {d}"))
    return out


def proposals(case_dir: Path, policy_id: str) -> list[dict]:
    """Proposed fields still open for the policy, grouped by (document type, label) with every place they were seen."""
    skip = amendments.known_keys(policy_id)
    groups: dict[str, dict] = {}
    for p in _read(Path(case_dir) / "proposed.json", []):
        if p["key"] in skip:
            continue
        g = groups.setdefault(p["key"], {"key": p["key"], "label": p["label"], "doc_type": p["doc_type"],
                                         "fact": p.get("fact"), "seen": []})
        g["seen"].append({"file": p["file"], "page": p["page"], "value": p["value"]})
    return sorted(groups.values(), key=lambda g: (g["doc_type"], g["label"].lower()))
