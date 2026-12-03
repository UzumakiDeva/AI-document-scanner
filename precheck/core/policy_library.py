"""Policy library: policies are saved once and picked by cases.

Layout: out/policies/<pl-id>/{meta.json, policy.pdf, spec.json}
Lifecycle: upload -> compiled -> "draft" (shown as readable rules for checking) -> "published".
A published policy never changes; a revision is uploaded as a new policy and becomes the next version
of the same name. A published policy can be deleted only while no case uses it (drafts always can).
"""
import json
import re
import shutil
import time
import uuid
from pathlib import Path

from precheck.agents.policy import policy_hash, policy_text
from precheck.core import expr as X, usage
from precheck.core.llm import Ledger
from precheck.core.policy_spec import PolicySpec

ROOT = Path("out/policies")
CASES = Path("out/cases")
ID_RE = re.compile(r"^pl-[0-9a-f]{8}$")


class PolicyError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _dir(policy_id: str) -> Path:
    if not ID_RE.match(policy_id):
        raise PolicyError("Unknown policy", 404)
    d = ROOT / policy_id
    if not (d / "meta.json").exists():
        raise PolicyError("Unknown policy", 404)
    return d


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def meta(policy_id: str) -> dict:
    return json.loads((_dir(policy_id) / "meta.json").read_text())


def spec(policy_id: str) -> PolicySpec:
    return PolicySpec.model_validate_json((_dir(policy_id) / "spec.json").read_text())


def pdf_path(policy_id: str) -> Path:
    return _dir(policy_id) / "policy.pdf"


def used_by(policy_id: str, cases: Path | None = None) -> list[str]:
    """Ids of cases that run under this policy."""
    out = []
    for f in (cases or CASES).glob("c-*/case.json"):
        try:
            if json.loads(f.read_text()).get("policy_id") == policy_id:
                out.append(f.parent.name)
        except (OSError, ValueError):
            continue
    return sorted(out)


def _summary(m: dict) -> dict:
    return {**m, "in_use": len(used_by(m["id"])), "usage": usage.read_policy(ROOT / m["id"])}


def list_policies(status: str | None = None) -> list[dict]:
    rows = []
    for f in ROOT.glob("pl-*/meta.json"):
        try:
            m = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if status is None or m["status"] == status:
            rows.append(_summary(m))
    return sorted(rows, key=lambda m: (m["name"].lower(), -m["version"] if m["version"] else 0, -m["created"]))


def create(pdf_bytes: bytes, name: str, compile_fn) -> dict:
    """Store an uploaded policy as a draft. `compile_fn(text, ledger) -> PolicySpec` may raise (nothing is kept)."""
    name = " ".join((name or "").split())[:80]
    if not name:
        raise PolicyError("Give the policy a name")
    pid = "pl-" + uuid.uuid4().hex[:8]
    d = ROOT / pid
    d.mkdir(parents=True)
    try:
        (d / "policy.pdf").write_bytes(pdf_bytes)
        try:
            text = policy_text(d / "policy.pdf")
        except Exception:
            raise PolicyError("This file could not be read as a PDF")
        if not text.strip():
            raise PolicyError("The policy has no readable text (a scanned policy is not supported)")
        h = policy_hash(text)
        for m in list_policies("published"):
            if m.get("sha") == h:
                raise PolicyError(f"This policy is already saved as '{m['name']}' version {m['version']}", 409)
        try:
            ledger = Ledger()
            sp = compile_fn(text, ledger)
        except PolicyError:
            raise
        except Exception as e:
            raise PolicyError(f"The policy could not be turned into rules: {e}", 422)
        _write_json(d / "spec.json", json.loads(sp.model_dump_json()))
        usage.write_policy(d, ledger.events, ledger.reused, ledger.saved, ledger.saved_unknown)
        m = {"id": pid, "name": name, "version": None, "policy_version": sp.policy_version,
             "effective": sp.effective, "status": "draft", "sha": h, "created": time.time(),
             "published": None, "rule_count": len(sp.rules)}
        _write_json(d / "meta.json", m)
        return _summary(m)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise


def publish(policy_id: str) -> dict:
    d = _dir(policy_id)
    m = json.loads((d / "meta.json").read_text())
    if m["status"] == "published":
        return _summary(m)
    sp = spec(policy_id)
    if any(r.review_note for r in sp.rules):   # saving is the person's confirmation of the rules flagged for a closer look
        for r in sp.rules:
            r.review_note = None
        _write_json(d / "spec.json", json.loads(sp.model_dump_json()))
    same = [x["version"] for x in list_policies("published") if x["name"].lower() == m["name"].lower()]
    m.update(status="published", version=max(same, default=0) + 1, published=time.time())
    _write_json(d / "meta.json", m)
    return _summary(m)


def delete(policy_id: str) -> None:
    d = _dir(policy_id)
    users = used_by(policy_id)
    if users:
        raise PolicyError(f"{len(users)} case(s) use this policy; remove or re-run them first", 409)
    shutil.rmtree(d)


def _rule_line(r, sp) -> dict:
    return {"id": r.id, "category": r.category, "text": r.text,
            "checkable": r.expr is not None,
            "restatement": X.render(r.expr) if r.expr is not None else None, "expr": r.expr,
            "note": r.note, "review_note": r.review_note, "sensitive": r.sensitive or any(
                f.sensitive for f in sp.facts if f.id in r.facts), "mismatch_is_finding": r.mismatch_is_finding}


def _diff(old, new) -> dict:
    """What a new policy version adds, drops or changes, by id, for the sections that carry ids."""
    out = {}
    for name in ("rules", "form_fields", "required_documents", "facts", "doc_types"):
        a = {x.id: x.model_dump(exclude={"review_note"}) for x in getattr(old, name)}
        b = {x.id: x.model_dump(exclude={"review_note"}) for x in getattr(new, name)}
        row = {"added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
               "changed": sorted(i for i in set(a) & set(b) if a[i] != b[i])}
        if any(row.values()):
            out[name] = row
    if old.definitions != new.definitions:
        out["definitions"] = {"added": [], "removed": [], "changed": ["definitions"]}
    return out


def previous_version(policy_id: str):
    """The latest saved policy of the same name that came before this one (None for the first)."""
    m = meta(policy_id)
    earlier = [x for x in list_policies("published") if x["name"].lower() == m["name"].lower() and x["id"] != policy_id
               and (m.get("version") is None or x["version"] < m["version"])]
    return max(earlier, key=lambda x: x["version"], default=None)


def describe(policy_id: str) -> dict:
    """Readable view for checking a compiled policy before it is saved."""
    sp = spec(policy_id)
    rules = [_rule_line(r, sp) for r in sp.rules]
    return {
        **_summary(meta(policy_id)),
        "required_months": sp.definitions.required_months,
        "doc_types": [{"id": t.id, "name": t.name, "description": t.description} for t in sp.doc_types],
        "facts": [{"id": f.id, "description": f.description, "from_docs": f.from_docs, "subject": f.subject, "sensitive": f.sensitive}
                  for f in sp.facts],
        "form_fields": [{"id": f.id, "name": f.name, "label": f.label or f.name, "type": f.type} for f in sp.form_fields],
        "required_documents": [{"id": d.id, "name": d.name, "requirement": d.requirement}
                               for d in sp.required_documents],
        "rules": rules,
        "manual_review_rules": [r["id"] for r in rules if not r["checkable"]],
        "flagged_rules": [r["id"] for r in rules if r["review_note"] or r["sensitive"]],
        "changes": (lambda prev: {"since_version": prev["version"], "since_id": prev["id"], **{"diff": _diff(spec(prev["id"]), sp)}}
                    if prev else None)(previous_version(policy_id)),
    }
