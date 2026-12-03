"""TEST SUPPORT ONLY: an offline stand-in for the model on the synthetic practice packs.

The application has no templates any more; its tests answer the document-review and extraction prompts with the old regex
readers (tests/support/templates.py), so a modified PDF (a changed name, a missing page) still flows through as before.
`model(scan)` returns (llm, vision): `scan(**kw)` is what a test wants the model to read from an image-only photo ID.
"""
import json
import re
from types import SimpleNamespace as NS

from tests.support import templates as T


def _parse_pages(body: str):
    parts = re.split(r"--- page (\d+) ---\n", body)
    if len(parts) == 1:
        return [NS(number=1, text=body)]
    return [NS(number=int(parts[i]), text=parts[i + 1]) for i in range(1, len(parts), 2)]


def _doc_review(user: str) -> dict:
    text = user.split("DOCUMENT TEXT:\n", 1)[1]
    t0 = T.tier0(text)
    if not t0:
        return {"type": "other", "suggested_kind": None, "person_name": None, "date_or_period": None, "issuer": None, "legible": "yes"}
    return {"type": t0["type"], "person_name": t0["person_name"], "date_or_period": t0["date_or_period"], "issuer": t0["issuer"],
            "legible": "yes" if len(text.split()) >= 15 else "partly", "suggested_kind": None}


def _extract_text(user: str) -> dict:
    q = json.loads(user.split("Extract this:\n", 1)[1].split("\nDOCUMENT TEXT:\n", 1)[0])
    body = user.split("\nDOCUMENT TEXT:\n", 1)[1]
    pages = _parse_pages(body)
    doc = NS(pages=pages, text="\n".join(p.text for p in pages))
    want, ftype, out = q.get("facts_wanted") or {}, q.get("file_type"), {"facts": {}, "form_fields": {}}
    facts: dict = {}
    if ftype == "application_form":
        t = T.tier0_form(doc)
        if t:
            raw, facts = t
            if q.get("form_fields_wanted"):
                out["form_fields"] = {k: {"status": v.status, "value": v.value, "page": v.page} for k, v in raw.items()
                                      if k in q["form_fields_wanted"]}
    else:
        t0 = T.tier0(doc.text) or {}
        rev = NS(result=NS(type=ftype, issuer=t0.get("issuer")), extra=t0.get("extra") or {}, person_name=t0.get("person_name"))
        facts = T.tier0_other(doc, rev)
        if ftype == "payslip":
            m = re.search(r"account ending\s+(\d{4})", doc.text, re.I)
            facts["salary_account_last4"] = (m[1] if m else None, 1)
        if ftype == "bank_statement":
            m = re.search(r"\*+\s*(\d{4})\b", doc.text)
            facts["statement_account_last4"] = (m[1] if m else None, 1)
    for fid, (v, pg) in facts.items():
        if fid in want:
            out["facts"][fid] = {"value": v, "page": pg}
    return out


class _Used:  # what the SDK reports for one call; the same for every call so tests can do arithmetic on it
    input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens = 8, 200, 3000, 0


def _record(kw):
    if kw.get("ledger") is not None:
        kw["ledger"].add(kw.get("agent", "unknown"), _Used, kw.get("model"))


def model(scan=None):
    """-> (llm, vision). `scan` answers the document review of an image-only file (a photo ID unless the test says otherwise)."""
    def llm(*, system, user, **kw):
        if kw.get("agent") == "explain":   # the plain-language explanations are not part of what these tests read
            return {}
        _record(kw)
        return _doc_review(user) if "You review one document" in system else _extract_text(user)

    def vision(*, system, user, **kw):
        if scan is None:
            raise AssertionError("no scan reading expected")
        _record(kw)
        read = scan(system=system, user=user, **kw)
        if "You review one document" in system:
            return read
        q = json.loads(user.split("Extract this:\n", 1)[1])
        dob = (read.get("extra") or {}).get("date_of_birth") or read.get("date_of_birth")
        known = {"name_on_id": read.get("person_name"), "date_of_birth": dob, "date_of_birth_on_id": dob}
        return {"facts": {k: {"value": v, "page": 1} for k, v in known.items() if k in (q.get("facts_wanted") or {})}, "form_fields": {}}
    return llm, vision


def models(scan=None) -> dict:
    """The same as keyword arguments for run_case: llm=..., vision=..."""
    llm, vision = model(scan)
    return {"llm": llm, "vision": vision}
