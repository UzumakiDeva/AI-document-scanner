"""Additional fields of one case: what the run found, what the underwriter typed in, what is still proposed.

case folder files: proposed.json (written by every extraction), entered.json (typed values; survives re-runs).
Nothing here calls a model, and nothing here feeds a rule.
"""
import json
from pathlib import Path

from precheck.core import amendments, atomic
from precheck.core.models import AdditionalField, Source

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


def proposals(case_dir: Path, policy_id: str) -> list[dict]:
    """Proposed fields still open for the policy, grouped by (document type, label) with every place they were seen."""
    skip = amendments.known_keys(policy_id)
    groups: dict[str, dict] = {}
    for p in _read(Path(case_dir) / "proposed.json", []):
        if p["key"] in skip:
            continue
        g = groups.setdefault(p["key"], {"key": p["key"], "label": p["label"], "doc_type": p["doc_type"], "seen": []})
        g["seen"].append({"file": p["file"], "page": p["page"], "value": p["value"]})
    return sorted(groups.values(), key=lambda g: (g["doc_type"], g["label"].lower()))
