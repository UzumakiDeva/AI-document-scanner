"""TEST SUPPORT ONLY. The regex readers the application used before it became template-free, kept here so the
offline tests can stand in for the model on the synthetic practice packs (see tests/support/model.py).
Nothing in precheck/ imports this."""
import re
from types import SimpleNamespace as NS

from precheck.agents.extraction import RawField
from precheck.core import dates

def _after(lines: list[str], label: str) -> str | None:
    for i, ln in enumerate(lines):
        if ln.strip().lower() == label.lower() and i + 1 < len(lines):
            return lines[i + 1].strip()
    return None


def _rng_end(s: str | None, which=1) -> str | None:
    parts = re.split(r"\s+[–-]\s+", s or "")
    return parts[0] if which == 0 else parts[-1]


# ---------------------------------------------------------------- Tier 0
def tier0(text: str) -> dict | None:
    """Known templates only. Returns fields, or None if unsure/unparseable (=> LLM)."""
    L = [ln.strip() for ln in text.splitlines() if ln.strip()]
    low = text.lower()
    first = L[0] if L else None
    if "personal loan application form" in low:
        recv = re.search(r"Received on:\s*(\d{1,2} \w{3} \d{4})", text)
        return dict(type="application_form", person_name=_after(L, "Full name"),
                    date_or_period=dates.iso(recv[1]) if recv else None, issuer=first,
                    extra={"date_of_birth": dates.iso(_after(L, "Date of birth")),
                           "employer": _after(L, "Employer name")}) if recv else None
    if "payslip" in [x.lower() for x in L[:6]] and "net pay" in low:
        name, per = _after(L, "Employee name"), dates.month(_rng_end(_after(L, "Pay period"), 0))
        return dict(type="payslip", person_name=name, date_or_period=per, issuer=first,
                    extra={"employer": first}) if name and per else None
    if "current account statement" in low and "statement period" in low:
        name = L[L.index(next(x for x in L if x.lower() == "current account statement")) + 1]
        per = dates.month(_rng_end(_after(L, "Statement period"), 0))
        return dict(type="bank_statement", person_name=name, date_or_period=per, issuer=first,
                    extra={}) if per else None
    if "bill date" in low and ("your energy bill" in low or "billing period" in low):
        bd = dates.iso(_after(L, "Bill date"))
        name = L[1 + next((i for i, x in enumerate(L) if "·" in x and i < 3), 0)] if len(L) > 2 else None
        return dict(type="proof_of_address", person_name=name, date_or_period=bd, issuer=first,
                    extra={}) if bd and name else None
    m = re.search(r"Confirmation of employment:\s*(.+)", text)
    if m and "this letter confirms" in low:
        d = next((dates.iso(x) for x in L[:4] if dates.parse_date(x) and len(x) < 16), None)
        st = re.search(r"since\s+(\d{1,2} \w{3} \d{4})", text)
        ty = re.search(r"on a (permanent|fixed-term|temporary|self-employed)", low)
        return dict(type="employment_letter", person_name=m[1].strip(), date_or_period=d, issuer=first,
                    extra={"employer": first, "employment_start_date": dates.iso(st[1]) if st else None,
                           "employment_type": ty[1] if ty else None}) if d else None
    return None




# ------------------------------------------------------------------ form layout (Harbourline PL-APP-01)
LABELS = {"Full name": "AF-01", "Date of birth": "AF-02", "Current address": "AF-03",
          "Contact phone number": "AF-04", "Employer name": "AF-05", "Employment start date": "AF-06",
          "Employment type (tick one)": "AF-07", "Net monthly income after tax": "AF-08",
          "Loan amount requested": "AF-09a", "Loan term (months)": "AF-09b",
          "Applicant signature": "AF-10a", "Date signed": "AF-10b"}
STOP = set(LABELS) | {"Loan purpose (optional)"}
_STOP_RE = re.compile(r"^(\d\.\s|FOR OFFICE USE|Income must|Harbourline|Received on|Application reference|Channel)", re.I)
TYPES = ["Permanent", "Fixed-term contract", "Self-employed", "Other"]


def canon_type(s):
    """Map free text ('Permanent, full-time', 'fixed-term') to the form's option names; unknown -> as written."""
    if not s:
        return None
    low = s.lower()
    for key, name in (("permanent", "Permanent"), ("fixed", "Fixed-term contract"),
                      ("self", "Self-employed"), ("temporary", "Fixed-term contract")):
        if low.startswith(key) or f" {key}" in f" {low}":
            return name
    return s.strip()


def money(s):
    m = re.search(r"-?[\d,]+(?:\.\d+)?", s or "")
    return float(m.group().replace(",", "")) if m else None


def _lines(t):
    return [x.strip() for x in t.splitlines() if x.strip()]


def _val(lines, label):
    """Value printed after `label`; None when blank (next line is another label/section)."""
    for i, ln in enumerate(lines):
        if ln == label:
            nxt = lines[i + 1] if i + 1 < len(lines) else None
            return None if nxt is None or nxt in STOP or _STOP_RE.match(nxt) else nxt
    return None


def _has(lines, label):
    return label in lines


def parse_form_page(text: str) -> dict:
    """Raw form fields on one page: {AF-id or part: value|None}; keys only for labels on the page."""
    L = _lines(text)
    out = {}
    for label, afid in LABELS.items():
        if not _has(L, label):
            continue
        if afid == "AF-07":
            i = L.index(label)
            seg = []
            for x in L[i + 1:]:
                if _STOP_RE.match(x):
                    break
                seg.append(x)
            pick = next((seg[j + 1] for j, x in enumerate(seg[:-1]) if x.upper() == "X" and seg[j + 1] in TYPES), None)
            out[afid] = pick
        elif afid == "AF-10a":
            i = L.index(label)
            seg = []
            for x in L[i + 1:]:
                if _STOP_RE.match(x):
                    break
                seg.append(x)
            body = [x for x in seg if x != "Date signed"]
            out["AF-10a"] = next((x for x in body if not dates.parse_date(x)), None)
            out["AF-10b"] = next((x for x in body if dates.parse_date(x)), None)
        elif afid == "AF-10b":
            continue
        else:
            out[afid] = _val(L, label)
    m = re.search(r"Received on:\s*(\d{1,2} \w{3} \d{4})", text)
    if m:
        out["received_on"] = m[1]
    return out


def tier0_form(doc: IngestedDoc) -> tuple[dict, dict] | None:
    """-> (raw AF fields {id: RawField}, facts {fact_id: (value, page)}) or None if not the template."""
    parts: dict = {}
    for p in doc.pages:
        for k, v in parse_form_page(p.text).items():
            parts.setdefault(k, (v, p.number))
    if "AF-01" not in parts or "AF-09a" not in parts:
        return None
    g = lambda k: parts.get(k, (None, 1))
    amount, term = money(g("AF-09a")[0]), money(g("AF-09b")[0])
    both = amount is not None and term is not None
    sig, sdate = g("AF-10a")[0], dates.iso(g("AF-10b")[0])
    vals = {
        "AF-01": g("AF-01"), "AF-02": (dates.iso(g("AF-02")[0]), g("AF-02")[1]), "AF-03": g("AF-03"),
        "AF-04": g("AF-04"), "AF-05": g("AF-05"), "AF-06": (dates.iso(g("AF-06")[0]), g("AF-06")[1]),
        "AF-07": g("AF-07"), "AF-08": (money(g("AF-08")[0]), g("AF-08")[1]),
        "AF-09": (f"{amount:.2f} over {int(term)} months" if both else None, g("AF-09a")[1]),
        "AF-10": (sdate if sig and sdate else None, g("AF-10a")[1]),
    }
    raw = {k: RawField(k, "present" if v is not None else "missing", v, pg) for k, (v, pg) in vals.items()}
    facts = {
        "name_on_form": vals["AF-01"], "date_of_birth_on_form": vals["AF-02"], "employer_on_form": vals["AF-05"],
        "employment_start_date": vals["AF-06"], "employment_type": vals["AF-07"],
        "declared_net_monthly_income": vals["AF-08"],
        "loan_amount": (amount, g("AF-09a")[1]), "loan_term_months": (int(term) if term else None, g("AF-09b")[1]),
        "submission_date": (dates.iso(parts["received_on"][0]) if "received_on" in parts else None,
                            parts.get("received_on", (None, 2))[1]),
    }
    return raw, facts


# ------------------------------------------------------------------ other templates
RETURNED = re.compile(r"\b(returned|unpaid|rejected|dishono[u]?red|bounced|insufficient funds|failed payment)\b", re.I)


def tier0_other(doc: IngestedDoc, rev: DocReview) -> dict:
    """{fact_id: (value, page)} for payslip / bank_statement / employment_letter templates."""
    t, out = rev.result.type, {}
    if t == "payslip":
        out["employer_on_payslip"] = (rev.extra.get("employer") or rev.result.issuer, 1)
        for p in doc.pages:
            L = _lines(p.text)
            for i, x in enumerate(L[:-1]):
                if x.lower() == "net pay" and money(L[i + 1]) is not None:
                    out["net_pay"] = (money(L[i + 1]), p.number)
    elif t == "bank_statement" and "current account statement" in doc.text.lower():
        n, page = 0, 1
        for p in doc.pages:
            for x in _lines(p.text):
                if RETURNED.search(x):
                    n, page = n + 1, p.number
        out["returned_items"] = (n, page)
    elif t == "employment_letter":
        out["employment_type"] = (rev.extra.get("employment_type"), 1)
        out["employment_start_date"] = (rev.extra.get("employment_start_date"), 1)
        out["employment_type"] = (canon_type(out["employment_type"][0]), 1)
    elif t == "photo_id":
        out["name_on_id"] = (rev.person_name, 1)
        dob = rev.extra.get("date_of_birth")
        out["date_of_birth"] = (dob, 1)
        out["date_of_birth_on_id"] = (dob, 1)
    return out


