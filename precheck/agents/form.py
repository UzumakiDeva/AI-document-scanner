"""Form / required-documents agent (M2). Deterministic, zero LLM cost.

Consumes the doc-review results and the fact store; everything is driven by the PolicySpec
(`form_fields`, `required_documents` flags), so a revised policy needs no code change.
Rules of thumb: only the applicant's own, non-duplicate documents satisfy a requirement; a document
that is illegible or has missing pages is `incomplete`, never silently accepted; the form is
complete only if every required field is present (an unreadable field is not present).
"""
import re
from datetime import date

from precheck.agents.doc_review import DocReview
from precheck.agents.extraction import FactStore
from precheck.agents.ingest import IngestedDoc
from precheck.core import dates
from precheck.core.models import ApplicationForm, FormField, RequiredDocument, Source
from precheck.core.policy_spec import PolicySpec, RequiredDoc


def _usable(r: DocReview) -> bool:
    return r.result.relevant == "yes" and not r.result.duplicate_of


def _defect(r: DocReview) -> str | None:
    if r.result.complete == "pages_missing":
        return "pages missing"
    if r.result.legible != "yes":
        return f"{'not' if r.result.legible == 'no' else 'only partly'} legible"
    return None


def pick_form(reviews: list[DocReview]) -> DocReview | None:
    forms = sorted((r for r in reviews if r.result.type == "application_form" and _usable(r)),
                   key=lambda r: r.result.file.lower())
    return forms[0] if forms else None


def build_form(spec: PolicySpec, reviews: list[DocReview], store: FactStore) -> ApplicationForm:
    form = pick_form(reviews)
    if not form:
        return ApplicationForm(file=None, complete=False, fields=[])
    fields = []
    for f in spec.form_fields:
        raw = store.form.get(f.id)
        status, value, page = (raw.status, raw.value, raw.page) if raw else ("missing", None, 1)
        fields.append(FormField(id=f.id, status=status, value=value if status == "present" else None,
                                source=Source(file=form.result.file, page=page)))
    return ApplicationForm(file=form.result.file, complete=all(x.status == "present" for x in fields), fields=fields)


def submission_date(store: FactStore, spec: PolicySpec) -> date | None:
    vals = {dates.parse_date(str(f.value)) for f in store.get(spec.definitions.submission_date_fact)}
    vals.discard(None)
    return vals.pop() if len(vals) == 1 else None  # absent or contradictory -> unknown


def _acct(text: str, pat: str) -> str | None:
    m = re.search(pat, text, re.I)
    return m[1] if m else None


def build_required(spec: PolicySpec, reviews: list[DocReview], store: FactStore, form: ApplicationForm,
                   docs: list[IngestedDoc]) -> list[RequiredDocument]:
    sub = submission_date(store, spec)
    by_file = {d.file: d for d in docs}
    months = dates.required_months(sub, spec.definitions.required_months) if sub else []
    out = []
    for rd in spec.required_documents:
        out.append(_one(rd, spec, reviews, store, form, by_file, sub, months))
    return out


def _one(rd: RequiredDoc, spec, reviews, store, form, by_file, sub, months) -> RequiredDocument:
    R = lambda status, by=(), reason=None: RequiredDocument(id=rd.id, status=status, satisfied_by=sorted(by), reason=reason)
    cands = [r for r in reviews if r.result.type == rd.doc_type and _usable(r)]

    if rd.form_complete:
        if not form.file:
            return R("missing", reason="No application form in the pack")
        bad = [f.id for f in form.fields if f.status != "present"]
        return R("incomplete", [form.file], f"Required fields missing or unreadable: {', '.join(bad)}") if bad \
            else R("present", [form.file])

    if rd.only_if:  # e.g. employment letter only if < 24 months of employment
        starts = {dates.parse_date(str(f.value)) for f in store.get("employment_start_date")
                  if f.source.file == (form.file or "")} or {None}
        start = starts.pop() if len(starts) == 1 else None
        if sub and start and rd.only_if.get("metric") == "months_of_employment":
            n = dates.months_between(start, sub)
            limit = rd.only_if["value"]
            if not (n < limit if rd.only_if["op"] == "<" else n <= limit):
                return R("not_required", reason=f"{n} months in employment, so no letter is needed")
            why = f"Only {n} months in employment"
        else:
            why = "Months in employment cannot be established, so the document is treated as required"
        if not cands:
            return R("missing", reason=f"{why} and no {rd.name.lower()}")
        r0 = cands[0]
        d = _defect(r0)
        ex = r0.extra or {}
        gaps = [k for k, lab in (("employment_start_date", "start date"), ("employment_type", "employment type"))
                if not ex.get(k)]
        if d or gaps:
            return R("incomplete", [r0.result.file], f"{why}; letter {d or 'does not state ' + ' and '.join(gaps)}")
        return R("present", [r0.result.file])

    if rd.per_required_month:
        if not months:
            return R("missing", [r.result.file for r in cands],
                     "Submission date unknown, so the required months cannot be established")
        ok, missing, notes = [], [], []
        pay_acct = {}
        if rd.doc_type == "bank_statement":  # statement must be for the account the salary is paid into
            for p in (r for r in reviews if r.result.type == "payslip" and _usable(r)):
                a = _acct(by_file[p.result.file].text, r"account ending\s+(\d{4})")
                if a:
                    pay_acct[p.result.date_or_period] = a
        for m in months:
            c = [r for r in cands if r.result.date_or_period == m]
            if not c:
                missing.append(m)
                continue
            r = c[0]
            d = _defect(r)
            acct = _acct(by_file[r.result.file].text, r"\*+\s*(\d{4})\b") if rd.doc_type == "bank_statement" else None
            if d:
                missing.append(m); notes.append(f"{m}: {d}")
            elif acct and pay_acct.get(m) and acct != pay_acct[m]:
                missing.append(m); notes.append(f"{m}: account ending {acct} is not the salary account {pay_acct[m]}")
            else:
                ok.append(r.result.file)
        if not missing:
            return R("present", ok)
        why = "; ".join(notes) or f"No {rd.name.lower()} for {', '.join(missing)}"
        return R("incomplete" if ok else "missing", ok, why)

    # single document with optional expiry / age checks
    if not cands:
        return R("missing", reason=f"No {rd.name.lower()} in the pack")
    r = sorted(cands, key=lambda x: x.result.date_or_period or "", reverse=True)[0]
    f, dt = r.result.file, dates.parse_date(r.result.date_or_period)
    if rd.not_expired:
        if not sub or not dt:
            return R("incomplete", [f], "Expiry date or submission date could not be established")
        if dt < sub:
            return R("out_of_date", [f], f"ID expired on {dt}, before the submission date {sub}")
    if rd.max_age_months is not None:
        if not sub or not dt:
            return R("incomplete", [f], "Document date or submission date could not be established")
        if dt < dates.add_months(sub, -rd.max_age_months):
            return R("out_of_date", [f], f"Dated {dt}, more than {rd.max_age_months} months before submission")
    d = _defect(r)
    if not d:
        return R("present", [f])
    return R("incomplete", [f], _defect_reason(rd, r, cands, reviews, sub, dt))


def _defect_reason(rd, r, cands, reviews, sub, dt) -> str:
    """Say which file was assessed, what is wrong, what that means for the check, and what else is in the pack."""
    f, d = r.result.file, _defect(r)
    msg = f"{f} is {d}" if d.endswith("legible") else f"{f} has {d}"
    if rd.not_expired and dt:
        msg += f"; its expiry date was read as {dt}, which cannot be relied on" if r.result.legible != "yes" \
            else f"; its expiry date is {dt}"
    others = [c for c in cands if c.result.file != f]
    if len(cands) > 1:
        msg += f". It was assessed because it has the latest {'expiry' if rd.not_expired else 'date'} of {len(cands)} {rd.name} files"
        bits = []
        for c in others:
            cd = dates.parse_date(c.result.date_or_period)
            tag = []
            if c.result.legible == "yes" and c.result.complete != "pages_missing":
                tag.append("clear")
            if cd and rd.not_expired:
                tag.append(f"expiry {cd}" + (" – before the submission date" if sub and cd < sub else ""))
            bits.append(f"{c.result.file} ({', '.join(tag) or _defect(c)})")
        msg += ": also in the pack " + "; ".join(bits)
    dups = [c.result.file for c in reviews
            if c.result.type == rd.doc_type and c.result.duplicate_of == f]
    if dups:
        msg += f". {', '.join(dups)} is a duplicate of it and was not assessed separately"
    return msg + ". Please upload a clear, complete copy" + (" of the current ID" if rd.not_expired else "") + "."


def run(spec, reviews, store, docs):
    form = build_form(spec, reviews, store)
    return form, build_required(spec, reviews, store, form, docs)
